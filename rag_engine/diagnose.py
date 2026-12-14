import re
import sqlite3
import subprocess
import time
from pathlib import Path

MANUAL_PATH = Path("knowledge_base/bms_service_manual.md")
DB_PATH = Path("edge_gateway/telemetry.db")
OLLAMA_MODEL = "qwen2.5:7b"

LANG_GUARD = (
    "STRICT SYSTEM RULE: You are a Turkish EV/BMS diagnostics engineer. "
    "Respond ONLY in clean, natural Turkish (Türkçe). "
    "NEVER output any Chinese (中文) characters or words from other languages.\n\n"
)


def load_chunks(path: Path):
    text = path.read_text(encoding="utf-8")
    return [s.strip() for s in re.split(r"\n(?=## )", text) if s.strip()]


def tokenize(text: str):
    return set(re.findall(r"[a-z0-9_]+", text.lower()))


def retrieve(query: str, chunks, top_k: int = 2):
    q_tokens = tokenize(query)
    scored = []
    for ch in chunks:
        overlap = len(q_tokens & tokenize(ch))
        bonus = 10 if any(tok.startswith("0x") and tok in ch.lower() for tok in q_tokens) else 0
        scored.append((overlap + bonus, ch))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for score, c in scored[:top_k] if score > 0]


def get_latest_context():
    if not DB_PATH.exists():
        return None, None
    conn = sqlite3.connect(DB_PATH, timeout=5)
    cur = conn.cursor()
    tel = cur.execute("SELECT * FROM telemetry ORDER BY ts DESC LIMIT 1").fetchone()
    flt = cur.execute("SELECT * FROM faults ORDER BY ts DESC LIMIT 1").fetchone()
    conn.close()
    return tel, flt


def format_telemetry(tel):
    if not tel:
        return "Telemetri verisi yok."
    _, v, a, soc, bt, mt, it, rpm, tq, state = tel
    return (
        f"Voltaj: {v:.2f}V | Akım: {a:.2f}A | SoC: %{soc:.1f} | "
        f"Batarya: {bt:.1f}°C | Motor: {mt:.1f}°C | Devir: {rpm}RPM | Durum: {state}"
    )


def query_ollama_cli(prompt: str):
    try:
        res = subprocess.run(
            ["ollama.exe", "run", OLLAMA_MODEL],
            input=prompt,
            text=True,
            capture_output=True,
            encoding="utf-8",
            timeout=90,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
        return None
    except Exception:
        return None


def diagnose(dtc_override: str = None):
    t0 = time.perf_counter()
    chunks = load_chunks(MANUAL_PATH)
    tel, flt = get_latest_context()

    if dtc_override:
        dtc_hex, dtc_name, fault_val = dtc_override, f"Manuel Test ({dtc_override})", "N/A"
    elif flt:
        _, dtc_hex, dtc_name, sev, fault_val, _ = flt
    else:
        return "Veritabanında kayıtlı arıza bulunamadı.", 0.0, 0.0

    docs = retrieve(f"{dtc_hex} {dtc_name}", chunks, top_k=1)
    rag_ms = (time.perf_counter() - t0) * 1000.0
    ctx = "\n\n".join(docs) if docs else "Kılavuzda eşleşen kayıt bulunamadı."

    prompt = (
        LANG_GUARD
        + "Sadece aşağıdaki teknik kılavuz bilgisine dayanarak kısa, net ve maddeli Türkçe teşhis raporu yaz.\n\n"
        f"CANLI TELEMETRİ: {format_telemetry(tel)}\n"
        f"AKTİF ARIZA: {dtc_hex} - {dtc_name} (Ölçülen Değer: {fault_val})\n\n"
        f"TEKNİK KILAVUZ (RAG):\n{ctx}\n\n"
        "Rapor formatı:\n1) Arıza Özeti\n2) En Olası Kök Nedenler\n3) Acil Müdahale Adımları"
    )

    t_llm = time.perf_counter()
    ans = query_ollama_cli(prompt) or f"[Çevrimdışı Deterministik RAG Modu]\n\n{ctx}"
    return ans, rag_ms, time.perf_counter() - t_llm


def ask_engineer(question: str):
    t0 = time.perf_counter()
    chunks = load_chunks(MANUAL_PATH)
    tel, flt = get_latest_context()
    docs = retrieve(question, chunks, top_k=2)
    rag_ms = (time.perf_counter() - t0) * 1000.0
    ctx = "\n\n".join(docs) if docs else chunks[0]
    flt_text = f"{flt[1]} ({flt[2]}, Değer: {flt[4]})" if flt else "Aktif arıza yok."

    prompt = (
        LANG_GUARD
        + "Kullanıcının elektrikli araç BMS/CAN Bus sorusunu canlı telemetri ve teknik kılavuza dayanarak kısa ve net Türkçe cevapla.\n\n"
        f"CANLI TELEMETRİ: {format_telemetry(tel)}\n"
        f"SON ARIZA: {flt_text}\n\n"
        f"TEKNİK KILAVUZ (RAG):\n{ctx}\n\n"
        f"MÜHENDİS SORUSU: {question}\nCEVAP:"
    )

    t_llm = time.perf_counter()
    ans = query_ollama_cli(prompt) or ("Ollama yanıt vermedi. Kılavuz özeti:\n\n" + ctx)
    return ans, rag_ms, time.perf_counter() - t_llm
