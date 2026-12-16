import asyncio
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

ROOT = Path(__file__).resolve().parent.parent
DBC_PATH = ROOT / "dbc" / "ev_14s5p.dbc"

_latest_vv_report: Dict[str, Any] = {}
_vv_running = False


def parse_dbc_summary() -> Dict[str, Any]:
    if not DBC_PATH.exists():
        return {"exists": False, "messages": []}
    txt = DBC_PATH.read_text(encoding="utf-8", errors="ignore")
    nodes_m = re.search(r"^BU_:\s*(.+)$", txt, re.M)
    nodes = nodes_m.group(1).split() if nodes_m else []
    msgs = []
    for m in re.finditer(r"^BO_\s+(\d+)\s+(\w+):\s+(\d+)\s+(\w+)", txt, re.M):
        msgs.append({
            "id_dec": int(m.group(1)),
            "id_hex": f"0x{int(m.group(1)):03X}",
            "name": m.group(2),
            "dlc": int(m.group(3)),
            "tx_node": m.group(4),
        })
    sigs = re.findall(r"^\s+SG_\s+(\w+)\s*:", txt, re.M)
    return {
        "exists": True,
        "file": DBC_PATH.name,
        "nodes": nodes,
        "messages": msgs,
        "signal_count": len(sigs),
    }


def build_vv_router(engine: Any) -> APIRouter:
    router = APIRouter()

    @router.get("/api/dbc/info")
    async def dbc_info():
        return parse_dbc_summary()

    @router.get("/api/dbc/download")
    async def dbc_download():
        if not DBC_PATH.exists():
            raise HTTPException(status_code=404, detail="DBC dosyası bulunamadı")
        return FileResponse(str(DBC_PATH), filename="ev_14s5p.dbc", media_type="text/plain")

    @router.get("/api/vv/latest")
    async def vv_latest():
        return {"running": _vv_running, "report": _latest_vv_report}

    @router.post("/api/vv/run")
    async def vv_run():
        global _vv_running, _latest_vv_report
        if _vv_running:
            raise HTTPException(status_code=409, detail="Doğrulama testi zaten çalışıyor")

        _vv_running = True
        started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        t_all = time.perf_counter()
        results: List[Dict[str, Any]] = []
        prev_mode = engine.drive_mode
        prev_bal = engine.balancing_enabled

        try:
            engine.balancing_enabled = True
            engine.send_stm32_cmd("0")
            engine.start_precharge_reset()
            for _ in range(15):
                if engine.state == "NORMAL":
                    break
                await asyncio.sleep(0.15)

            async def run_case(tc_id: str, name: str, dtc: str, code: str, expected: str, check_fn, wait_s: float = 0.55):
                t0 = time.perf_counter()
                crc_before = engine.crc_err_count
                engine.inject_fault(code)
                await asyncio.sleep(wait_s)
                ok, measured = check_fn(crc_before)
                dur_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                results.append({
                    "id": tc_id,
                    "name": name,
                    "dtc": dtc,
                    "expected": expected,
                    "measured": measured,
                    "fast_path_ms": engine.fast_path_ms,
                    "duration_ms": dur_ms,
                    "status": "PASS" if ok else "FAIL",
                })

            # 1-3: WARNING & Balancing & CRC-8 integrity cases
            await run_case(
                "TC-01", "Aşırı Deşarj Akımı Uyarısı", "0x0103", "3",
                "I > 30A ve WARNING durumu",
                lambda _: (
                    engine.current_a > 30.0 and engine.state in ("WARNING", "SAFE_STOP"),
                    f"I={engine.current_a:.1f}A, Durum={engine.state}",
                ),
            )
            await run_case(
                "TC-02", "14S Hücre Dengesizliği & Pasif Dengeleme", "0x0104", "6",
                "ΔV > 95mV ve MOSFET Dengeleme Aktif",
                lambda _: (
                    (max(engine.cells) - min(engine.cells)) * 1000.0 > 95.0 and any(engine.balancing_mask),
                    f"ΔV={(max(engine.cells)-min(engine.cells))*1000:.0f}mV, Aktif={sum(engine.balancing_mask)}/14 ({sum(engine.balancing_watts):.2f}W)",
                ),
            )
            await run_case(
                "TC-03", "CAN Bus CRC-8 Bütünlük Yakalama", "0x0105", "7",
                "CRC-8 hata sayacı artışı ve uyarı",
                lambda crc_before: (
                    engine.crc_err_count > crc_before,
                    f"Yakalanan CRC Hata: +{engine.crc_err_count - crc_before}",
                ),
                wait_s=0.65,
            )

            # 4-7: CRITICAL SAFE_STOP HV Contactor Cutoff cases
            await run_case(
                "TC-04", "Batarya Aşırı Sıcaklık Kesmesi", "0x0101", "1",
                "T > 65°C, SAFE_STOP, AIR+/AIR- AÇIK",
                lambda _: (
                    engine.bms_temp > 65.0 and engine.state == "SAFE_STOP" and not engine.air_pos and not engine.air_neg,
                    f"T={engine.bms_temp:.1f}°C, AIR+={engine.air_pos}, AIR-={engine.air_neg}",
                ),
            )
            await run_case(
                "TC-05", "Kritik Düşük Paket Voltajı Kesmesi", "0x0102", "2",
                "V < 42.5V, SAFE_STOP, AIR+ AÇIK",
                lambda _: (
                    engine.pack_v < 42.5 and engine.state == "SAFE_STOP" and not engine.air_pos,
                    f"V={engine.pack_v:.2f}V, Durum={engine.state}, AIR+={engine.air_pos}",
                ),
            )
            await run_case(
                "TC-06", "Motor Sargı Aşırı Isınma Kesmesi", "0x0201", "4",
                "Motor > 85°C, SAFE_STOP, AIR+ AÇIK",
                lambda _: (
                    engine.motor_temp > 85.0 and engine.state == "SAFE_STOP" and not engine.air_pos,
                    f"Motor={engine.motor_temp:.1f}°C, Durum={engine.state}",
                ),
            )
            await run_case(
                "TC-07", "HV İzolasyon Kaçağı (IMD) Kesmesi", "0x0301", "8",
                "IMD < 50kΩ, SAFE_STOP, Kontaktör AÇIK",
                lambda _: (
                    engine.imd_kohm < 50.0 and engine.state == "SAFE_STOP" and not engine.air_pos,
                    f"IMD={engine.imd_kohm:.1f}kΩ, Durum={engine.state}",
                ),
            )

            # 8: Pre-Charge Recovery Verification
            t0 = time.perf_counter()
            engine.send_stm32_cmd("0")
            await asyncio.sleep(0.35)
            engine.inject_fault("0")
            recovered = False
            for _ in range(20):
                await asyncio.sleep(0.15)
                if engine.state == "NORMAL" and engine.air_pos and engine.air_neg:
                    recovered = True
                    break
            results.append({
                "id": "TC-08",
                "name": "Pre-Charge Güvenli Kurtarma Sekansı",
                "dtc": "RESET",
                "expected": "PRE-CHARGE %100 -> NORMAL & AIR+/AIR- KAPALI",
                "measured": f"Durum={engine.state}, PreChg=%{engine.precharge_pct:.0f}, AIR+={engine.air_pos}",
                "fast_path_ms": engine.fast_path_ms,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "status": "PASS" if recovered else "FAIL",
            })

            passed = sum(1 for r in results if r["status"] == "PASS")
            _latest_vv_report = {
                "timestamp": started,
                "total": len(results),
                "passed": passed,
                "failed": len(results) - passed,
                "all_passed": passed == len(results),
                "total_s": round(time.perf_counter() - t_all, 2),
                "dbc": parse_dbc_summary(),
                "results": results,
            }
            return _latest_vv_report
        finally:
            engine.drive_mode = prev_mode
            engine.balancing_enabled = prev_bal
            _vv_running = False

    return router
