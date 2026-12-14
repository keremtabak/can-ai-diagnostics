import sqlite3
from pathlib import Path
import pandas as pd
import streamlit as st
from rag_engine.diagnose import diagnose, ask_engineer

DB_PATH = Path("edge_gateway/telemetry.db")
CMD_PATH = Path("edge_gateway/cmd.txt")
SNIFFER_PATH = Path("edge_gateway/sniffer.log")

st.set_page_config(
    page_title="CAN-AI Diagnostics | 14S5P BMS & Tahrik",
    page_icon="⚡",
    layout="wide",
)

st.title("⚡ CAN-AI Gerçek Zamanlı Telemetri ve Yapay Zeka Teşhis Paneli")
st.caption("STM32F4 (Renode) ➔ CAN Bus (CRC-8) ➔ Python Edge Gateway ➔ Offline RAG + Qwen 2.5 7B")


def send_fault_cmd(code: str):
    CMD_PATH.write_text(code, encoding="utf-8")


def load_data():
    if not DB_PATH.exists():
        return pd.DataFrame(), pd.DataFrame()
    conn = sqlite3.connect(DB_PATH, timeout=5)
    tel_df = pd.read_sql_query("SELECT * FROM telemetry ORDER BY ts DESC LIMIT 120", conn)
    flt_df = pd.read_sql_query("SELECT * FROM faults ORDER BY ts DESC LIMIT 200", conn)
    conn.close()

    if not tel_df.empty:
        tel_df = tel_df.iloc[::-1].reset_index(drop=True)
        tel_df["zaman"] = pd.to_datetime(tel_df["ts"], unit="s").dt.strftime("%H:%M:%S")
    if not flt_df.empty:
        flt_df["zaman"] = pd.to_datetime(flt_df["ts"], unit="s").dt.strftime("%H:%M:%S")
        flt_df = flt_df.drop_duplicates(subset=["zaman", "dtc_hex"]).head(12)
    return tel_df, flt_df


with st.sidebar:
    st.header("🎛️ Canlı Arıza Enjeksiyonu")
    st.write("Sanal STM32F4 çipine anlık arıza sinyali gönder:")
    if st.button("✅ 0 - Normal Mod", use_container_width=True):
        send_fault_cmd("0")
        st.success("Normal mod gönderildi.")
    if st.button("🔥 1 - Batarya Aşırı Isınma (0x0101)", use_container_width=True):
        send_fault_cmd("1")
        st.error("0x0101 tetiklendi!")
    if st.button("🔋 2 - Kritik Düşük Voltaj (0x0102)", use_container_width=True):
        send_fault_cmd("2")
        st.error("0x0102 tetiklendi!")
    if st.button("⚡ 3 - Aşırı Akım Çekimi (0x0103)", use_container_width=True):
        send_fault_cmd("3")
        st.warning("0x0103 tetiklendi!")


@st.fragment(run_every=2)
def live_telemetry_section():
    tel_df, flt_df = load_data()
    if tel_df.empty:
        st.info("Telemetri bekleniyor...")
        return

    last = tel_df.iloc[-1]
    state = last["state"]
    state_icon = "🟢" if state == "OK" else ("🟠" if state == "WARNING" else "🔴")

    c1, c2, c3, c4, c5, c6 = st.columns([1, 1, 1, 1, 1, 1.5])
    c1.metric("Paket Voltajı", f"{last['voltage_v']:.2f} V")
    c2.metric("Paket Akımı", f"{last['current_a']:.2f} A")
    c3.metric("Şarj (SoC)", f"%{last['soc_pct']:.1f}")
    c4.metric("Batarya Sıcaklığı", f"{last['batt_temp_c']:.1f} °C")
    c5.metric("Motor Devri", f"{int(last['rpm'])} RPM")
    c6.metric("Sistem Durumu", f"{state_icon} {state}")

    g1, g2 = st.columns(2)
    with g1:
        st.subheader("📈 Voltaj (V) ve Akım (A)")
        st.line_chart(tel_df.set_index("zaman")[["voltage_v", "current_a"]], height=240)
    with g2:
        st.subheader("🌡️ Batarya ve Motor Sıcaklığı (°C)")
        st.line_chart(tel_df.set_index("zaman")[["batt_temp_c", "motor_temp_c", "inv_temp_c"]], height=240)

    b1, b2 = st.columns([1.2, 1])
    with b1:
        st.subheader("🚨 Fast-Path Arıza Kayıtları (Tekrarsız)")
        if flt_df.empty:
            st.success("Aktif veya kayıtlı arıza bulunmuyor.")
        else:
            st.dataframe(
                flt_df[["zaman", "dtc_hex", "dtc_name", "severity", "fault_val", "latency_ms"]],
                use_container_width=True,
                hide_index=True,
                height=220,
            )
    with b2:
        st.subheader("📡 Canlı CAN Bus Hex Sniffer")
        raw_log = SNIFFER_PATH.read_text(encoding="utf-8") if SNIFFER_PATH.exists() else "Paket bekleniyor..."
        st.code(raw_log, language="text")


live_telemetry_section()
st.divider()

tab_diag, tab_chat = st.tabs(["🤖 Otomatik Arıza Teşhisi", "💬 AI Mühendis Sohbeti"])

with tab_diag:
    col_sel, col_btn = st.columns([2, 1])
    with col_sel:
        dtc_choice = st.selectbox(
            "Teşhis edilecek arıza:",
            ["Son Aktif Arıza (Veritabanı)", "0x0101", "0x0102", "0x0103", "0x0201"],
            label_visibility="collapsed",
        )
    with col_btn:
        run_ai = st.button("🔍 Yapay Zeka Teşhisi Başlat", type="primary", use_container_width=True)

    if run_ai:
        override = None if dtc_choice.startswith("Son") else dtc_choice
        with st.spinner("Teknik kılavuz taranıyor ve Qwen 2.5 7B Türkçe rapor üretiyor..."):
            report, rag_ms, llm_s = diagnose(override)
        st.session_state["ai_result"] = (report, rag_ms, llm_s)

    if "ai_result" in st.session_state:
        report, rag_ms, llm_s = st.session_state["ai_result"]
        st.success(f"RAG Arama: {rag_ms:.2f} ms | Qwen 2.5 7B Yanıt: {llm_s:.2f} sn")
        st.markdown(report)

with tab_chat:
    if "chat_history" not in st.session_state:
        st.session_state["chat_history"] = []

    for role, msg in st.session_state["chat_history"]:
        with st.chat_message(role):
            st.markdown(msg)

    user_q = st.chat_input("Canlı telemetri veya BMS arızaları hakkında soru sor (örn: 0x0101 için neyi ölçmeliyim?)")
    if user_q:
        st.session_state["chat_history"].append(("user", user_q))
        with st.chat_message("user"):
            st.markdown(user_q)
        with st.chat_message("assistant"):
            with st.spinner("Qwen 2.5 7B kılavuzu ve canlı telemetriyi inceliyor..."):
                ans, r_ms, l_s = ask_engineer(user_q)
            st.caption(f"RAG: {r_ms:.2f} ms | Yanıt: {l_s:.2f} sn")
            st.markdown(ans)
        st.session_state["chat_history"].append(("assistant", ans))
