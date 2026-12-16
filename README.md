# EV High-Voltage CAN-AI Diagnostics Pro Cockpit (v4.0)

Gerçek zamanlı **STM32F4 (Renode)** donanım emülasyonu, **14S5P Elektrikli Araç BMS** elektriksel/termal fizik modeli, **SocketCAN / USB-CAN** donanım köprüsü, **Vector `.dbc`** tabanlı çoklu ECU CAN Bus çözümleyici, **otomatik 8 senaryolu V&V güvenlik doğrulama motoru**, **10 saniyelik kara kutu (black-box) snapshot** ve **kelime kelime akan (streaming) çevrimdışı Ollama (`Qwen 2.5 7B`) RAG** mühendis konsolunu birleştiren uçtan uca elektrikli araç teşhis platformu.

## Öne Çıkan Özellikler

* **Hibrit Deterministik Güvenlik + Streaming Yerel AI:** Kritik eşik ihlallerinde milisaniye altı (`<1 ms`, canlı `p50/p95` benchmark) Fast-Path katmanı `SAFE_STOP` kararı verip HV kontaktörlerini (`AIR+` / `AIR-`) açarken, yerel `Qwen 2.5 7B` + servis kılavuzu RAG motoru yanıtları kelime kelime ekrana akıtır.
* **14S5P 2D Batarya Termal Isı Haritası, SoC & Pasif Dengeleme:** 51.8 V nominal / 58.8 V maksimum gerilim, iç direnç kaynaklı voltaj düşümü ($V_{sag} = I \cdot R_{int}$), 14 hücre gerilim/SoC/$R_{int}$ matrisi, **2×100 Ω 1 W** pasif dengeleme MOSFET/Watt/Duty takibi (termal kısma korumalı) ve 2×7 hücre bazlı canlı 2D termal ısı haritası (`Tmin`, `Tmax`, `ΔT`).
* **Gerçek SocketCAN / USB-CAN Köprüsü & Kombine Arıza Enjeksiyonu:** `edge_gateway/socketcan_bridge.py` üzerinden canlı `can0` (`python-can`) veya HIL simülasyon modu; tek tıkla kombine arızalar (`Yüksek Akım + Hücre #6 + IMD Kaçağı`, `Balans Termal Kısma`) ve arıza anı **Son 10 sn Kara Kutu Snapshot → AI** analizi.
* **Menzil, Verimlilik & Pil Sağlığı (SoH) Analitiği:** 777 Wh paket üzerinden canlı kalan enerji (`Wh`), ortalama tüketim (`Wh/km`), tahmini menzil (`km`), rejeneratif fren kazanımı (`+Wh`), iç direnç ($R_{int}$ mΩ) ve `SoH %` takibi.
* **HV Güç Akışı & Interlock Şeması:** Canlı `AIR+`, `AIR-`, `PRE-CHARGE %`, `IMD (kΩ)` ve `HVIL` durumu; rejeneratif frenlemede yön değiştiren animasyonlu güç hattı ve güvenli `Pre-Charge Reset` sekansı.
* **Vector `.dbc` & Tıklanabilir Bit-Seviyesi CAN Sniffer:** `dbc/ev_14s5p.dbc` (3 ECU mesajı: `0x101`, `0x102`, `0x201` — 15 sinyal), CRC-8 (`0x07`) bütünlük doğrulama ve tıklanan herhangi bir HEX paketinin anlık DBC çözümlemesi.
* **Otomatik V&V Doğrulama Motoru (8 Senaryo) & CI:** Aşırı sıcaklık, düşük voltaj, aşırı akım, hücre dengesizliği, motor ısısı, CRC-8 bozulması, HV izolasyon kaçağı ve Pre-Charge kurtarma testlerini otomatik koşar; `PASS/FAIL` tablosu, yazdırılabilir **V&V Doğrulama Sertifikası (PDF)** ve GitHub Actions otomatik testleri sunar.
* **Kayıt, Replay ve Proaktif Sesli Kokpit:** CAN oturumu kaydetme, zaman çizelgeli (scrubber) tekrar oynatma, CSV/PDF mühendislik raporu ve kritik arızalarda otomatik Türkçe sesli uyarı + proaktif RAG analizi.

## Proje Yapısı

```text
can-ai-diagnostics/
├── firmware/           # Bare-metal STM32F4 C firmware & Renode betiği
├── edge_gateway/       # CAN soket okuyucu, SocketCAN köprüsü, CRC-8 Fast-Path & SQLite günlüğü
├── dbc/                # Standart Vector CAN veritabanı (ev_14s5p.dbc)
├── rag_engine/         # Çevrimdışı servis kılavuzu RAG + Ollama Qwen 2.5 7B
├── knowledge_base/     # 14S5P BMS teknik servis kılavuzu
├── web_cockpit/        # FastAPI + WebSocket motoru, V&V test koşucu, v3/v4 donanım & Pro UI
├── tests/              # Otomatik birim & entegrasyon doğrulama testleri
├── .github/workflows/  # GitHub Actions CI boru hattı
└── start_all.sh        # Renode + Edge Gateway + Pro Kokpit tek tık başlatıcı
```

## Kurulum ve Çalıştırma

```bash
./start_all.sh
```

Sistem açıldığında tarayıcıdan **`http://localhost:8501`** adresine gidin.

## Teknoloji Yığını

`C (Bare-Metal STM32F4)` • `Renode` • `SocketCAN / CAN Bus` • `Vector DBC` • `CRC-8` • `Python` • `FastAPI` • `WebSocket` • `SQLite` • `Ollama (Qwen 2.5 7B)` • `RAG` • `GitHub Actions` • `HTML5 / Canvas / SVG`
