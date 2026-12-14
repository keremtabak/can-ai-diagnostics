# CAN-AI Diagnostics: 14S5P EV BMS & Local LLM Engine

Gercek zamanli **STM32F4 (Renode)** simulasyonu, **CRC-8 CAN Bus** veri akisi, **Python Edge Gateway** ve cevrimdisi **RAG + Qwen 2.5 7B (Ollama)** teshis motorunu birlestiren EV BMS ariza tespit platformu.

## Mimari
- **STM32F4 (C / Renode):** `0x100`-`0x200` CAN paketleri + CRC-8.
- **Edge Gateway:** Fast-Path DTC cozucu, SQLite DB, Hex Sniffer ve ariza enjeksiyonu (`0`-`3`).
- **Streamlit UI (`@st.fragment`):** Canli telemetri, Hex Sniffer, Otomatik Teshis ve AI Sohbet.

## Benchmark (10.000 Paket | %5 Bozuk CRC)
- **Hiz:** 251,025 paket/sn (0.040 sn) | **CRC Reddi:** 529/529 (%100)
- **Gecikme (p50 / p95 / p99):** 1.89 us / 2.11 us / 2.93 us

## Calistirma
`./start_all.sh` ardindan `http://localhost:8501`
