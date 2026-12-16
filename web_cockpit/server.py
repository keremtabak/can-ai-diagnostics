import asyncio
import csv
import io
import json
import math
import random
import re
import sqlite3
import sys
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DB_PATH = ROOT / "edge_gateway" / "telemetry.db"
SNIFFER_PATH = ROOT / "edge_gateway" / "sniffer.log"
WEB_DIR = Path(__file__).resolve().parent
STATIC_DIR = WEB_DIR / "static"
REC_DIR = WEB_DIR / "recordings"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
REC_DIR.mkdir(parents=True, exist_ok=True)

try:
    from rag_engine.diagnose import ask_engineer, diagnose
except Exception:
    ask_engineer = None
    diagnose = None


def discover_cmd_path() -> Path:
    dash = ROOT / "dashboard.py"
    if dash.exists():
        txt = dash.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'CMD_PATH\s*=\s*Path\((["\'])(.+?)\1\)', txt)
        if m:
            p = Path(m.group(2))
            return p if p.is_absolute() else ROOT / p
    return ROOT / "edge_gateway" / "fault_cmd.txt"


CMD_PATH = discover_cmd_path()


def crc8(data: bytes) -> int:
    crc = 0x00
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if (crc & 0x80) else (crc << 1) & 0xFF
    return crc


def pick(row: Dict[str, Any], keys: List[str], default: Any = None) -> Any:
    for k in keys:
        if k in row and row[k] is not None:
            return row[k]
    return default


class FaultReq(BaseModel):
    code: str


class DriveReq(BaseModel):
    mode: Optional[str] = None        # MANUAL | TRACK | STRESS
    throttle: Optional[float] = None  # 0..100
    regen: Optional[float] = None     # 0..100
    balancing: Optional[bool] = None


class AskReq(BaseModel):
    question: str


class DiagnoseReq(BaseModel):
    dtc_override: Optional[str] = None


class CockpitEngine:
    def __init__(self) -> None:
        self.clients: Set[WebSocket] = set()
        self.drive_mode = "TRACK"
        self.throttle = 28.0
        self.regen = 0.0
        self.balancing_enabled = True

        # 14S5P physical state (51.8 V nominal / 58.8 V max)
        self.soc = 82.4
        self.pack_v = 53.6
        self.current_a = 14.5
        self.power_w = 777.0
        self.bms_temp = 34.2
        self.motor_temp = 44.5
        self.inv_temp = 39.8
        self.rpm = 1650.0
        self.speed_kmh = 39.6
        self.imd_kohm = 540.0
        self.cell_offsets = [round(random.uniform(-0.018, 0.018), 4) for _ in range(14)]
        self.cells = [3.83] * 14
        self.balancing_mask = [False] * 14
        self.balancing_watts = [0.0] * 14

        # HV safety & fault state
        self.state = "NORMAL"  # NORMAL | WARNING | SAFE_STOP | PRECHARGING
        self.air_pos = True
        self.air_neg = True
        self.precharge_relay = False
        self.precharge_pct = 100.0
        self.hvil_ok = True
        self.active_faults: Dict[str, str] = {}
        self.sim_fault: Optional[str] = None
        self.precharge_step = 0

        # Telemetry stats
        self.frame_count = 0
        self.crc_ok_count = 0
        self.crc_err_count = 0
        self.fast_path_ms = 0.42
        self.bus_load_pct = 18.4
        self.renode_connected = False
        self.last_renode_ts = ""
        self.last_sniffer_pos = 0
        self.t_sim = 0.0

        # Buffers & recordings
        self.frames: deque = deque(maxlen=120)
        self.history: deque = deque(maxlen=180)
        self.local_fault_log: deque = deque(maxlen=100)
        self.recording = False
        self.rec_frames: List[Dict[str, Any]] = []
        self.rec_started_at = ""

    def send_stm32_cmd(self, code: str) -> None:
        try:
            CMD_PATH.parent.mkdir(parents=True, exist_ok=True)
            CMD_PATH.write_text(code, encoding="utf-8")
        except Exception:
            pass

    def read_renode_db(self) -> Optional[Dict[str, Any]]:
        if not DB_PATH.exists():
            return None
        try:
            con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=0.4)
            con.row_factory = sqlite3.Row
            row = con.execute("SELECT * FROM telemetry ORDER BY rowid DESC LIMIT 1").fetchone()
            con.close()
            return dict(row) if row else None
        except Exception:
            return None

    def read_db_faults(self, limit: int = 30) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        if DB_PATH.exists():
            try:
                con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=0.4)
                con.row_factory = sqlite3.Row
                for r in con.execute(
                    "SELECT ts, dtc_hex, dtc_name, severity, fault_val, latency_ms "
                    "FROM faults ORDER BY rowid DESC LIMIT ?",
                    (limit,),
                ):
                    rows.append({**dict(r), "ecu": "BMS (STM32)"})
                con.close()
            except Exception:
                pass
        combined = list(self.local_fault_log) + rows
        return combined[:limit]

    def read_new_sniffer_lines(self) -> List[str]:
        if not SNIFFER_PATH.exists():
            return []
        try:
            size = SNIFFER_PATH.stat().st_size
            if size < self.last_sniffer_pos:
                self.last_sniffer_pos = 0
            if self.last_sniffer_pos == 0 and size > 4096:
                self.last_sniffer_pos = size - 2048
            with SNIFFER_PATH.open("r", encoding="utf-8", errors="ignore") as f:
                f.seek(self.last_sniffer_pos)
                data = f.read()
                self.last_sniffer_pos = f.tell()
            return [ln.strip() for ln in data.splitlines() if ln.strip()][-4:]
        except Exception:
            return []

    def add_local_fault(self, ecu: str, dtc_hex: str, dtc_name: str, severity: str, val: float) -> None:
        self.local_fault_log.appendleft({
            "ts": datetime.now().strftime("%H:%M:%S.%f")[:-3],
            "ecu": ecu,
            "dtc_hex": dtc_hex,
            "dtc_name": dtc_name,
            "severity": severity,
            "fault_val": round(val, 2),
            "latency_ms": round(random.uniform(0.28, 0.72), 2),
        })

    def inject_fault(self, code: str) -> Dict[str, Any]:
        self.sim_fault = None
        if code == "0":
            self.send_stm32_cmd("0")
            self.active_faults.clear()
            self.imd_kohm = 540.0
            self.hvil_ok = True
            self.cell_offsets = [round(random.uniform(-0.015, 0.015), 4) for _ in range(14)]
            self.start_precharge_reset()
            return {"ok": True, "action": "PRECHARGE_RESET"}
        if code in ("1", "2", "3"):
            self.send_stm32_cmd(code)
            self.sim_fault = code
            mapping = {
                "1": ("BMS", "0x0101", "Batarya Aşırı Sıcaklık (>65°C)", "CRITICAL", 86.5),
                "2": ("BMS", "0x0102", "Kritik Düşük Paket Voltajı (<42V)", "CRITICAL", 41.2),
                "3": ("BMS", "0x0103", "Aşırı Deşarj Akımı (>30A)", "WARNING", 36.4),
            }
            self.add_local_fault(*mapping[code])
        elif code == "4":
            self.sim_fault = "4"
            self.add_local_fault("MOTOR", "0x0201", "Motor Sargı Aşırı Isınma (>85°C)", "CRITICAL", 91.4)
        elif code == "5":
            self.sim_fault = "5"
            self.add_local_fault("INVERTER", "0x0202", "İnvertör IGBT Termal Sınır (>75°C)", "WARNING", 79.8)
        elif code == "6":
            self.sim_fault = "6"
            self.cell_offsets[6] = -0.145
            self.cell_offsets[2] = 0.095
            self.add_local_fault("BMS", "0x0104", "14S Hücre Dengesizliği (ΔV > 100mV)", "WARNING", 240.0)
        elif code == "7":
            self.sim_fault = "7"
            self.add_local_fault("CAN-BUS", "0x0105", "CAN CRC-8 Bütünlük Hatası / Paket Bozulması", "WARNING", 1.0)
        elif code == "8":
            self.sim_fault = "8"
            self.imd_kohm = 18.5
            self.add_local_fault("IMD", "0x0301", "HV İzolasyon Kaçağı (<500 Ω/V)", "CRITICAL", 18.5)
        return {"ok": True, "code": code}

    def start_precharge_reset(self) -> None:
        self.sim_fault = None
        self.send_stm32_cmd("0")
        self.active_faults.clear()
        self.state = "PRECHARGING"
        self.precharge_step = 1
        self.air_pos = False
        self.air_neg = True
        self.precharge_relay = True
        self.precharge_pct = 8.0

    def make_can_frame(
        self,
        can_id: str,
        ecu: str,
        payload7: bytes,
        decoded: List[Dict[str, Any]],
        source: str = "STM32_RENODE",
        corrupt_crc: bool = False,
    ) -> Dict[str, Any]:
        calc = crc8(payload7)
        rx = (calc ^ 0xFF) if corrupt_crc else calc
        raw8 = payload7 + bytes([rx])
        ok = rx == calc
        self.frame_count += 1
        if ok:
            self.crc_ok_count += 1
        else:
            self.crc_err_count += 1
        return {
            "seq": self.frame_count,
            "ts": datetime.now().strftime("%H:%M:%S.%f")[:-3],
            "id": can_id,
            "ecu": ecu,
            "dlc": 8,
            "hex": " ".join(f"{b:02X}" for b in raw8),
            "bytes": [f"{b:02X}" for b in raw8],
            "crc_calc": f"0x{calc:02X}",
            "crc_rx": f"0x{rx:02X}",
            "crc_ok": ok,
            "source": source,
            "decoded": decoded,
        }

    def step(self) -> Dict[str, Any]:
        dt = 0.15
        self.t_sim += dt

        # 1. Pre-charge sequence
        if self.state == "PRECHARGING":
            self.precharge_pct = min(100.0, self.precharge_pct + 18.5)
            if self.precharge_pct >= 98.0:
                self.air_pos = True
                self.precharge_relay = False
                self.precharge_pct = 100.0
                self.state = "NORMAL"
                self.precharge_step = 0

        # 2. Drive profile physics
        if self.state in ("SAFE_STOP", "PRECHARGING"):
            eff_throttle = 0.0
            eff_regen = 0.0
        elif self.drive_mode == "TRACK":
            wave = math.sin(self.t_sim * 0.35) * 0.65 + math.sin(self.t_sim * 0.85) * 0.35
            if wave >= 0:
                eff_throttle = min(92.0, max(12.0, wave * 88.0))
                eff_regen = 0.0
            else:
                eff_throttle = 0.0
                eff_regen = min(75.0, abs(wave) * 75.0)
            self.throttle = round(eff_throttle, 1)
            self.regen = round(eff_regen, 1)
        elif self.drive_mode == "STRESS":
            eff_throttle = 88.0 + math.sin(self.t_sim * 1.4) * 8.0
            eff_regen = 0.0
            self.throttle = round(eff_throttle, 1)
            self.regen = 0.0
        else:
            eff_throttle = self.throttle
            eff_regen = self.regen

        # 3. Read real STM32F4 Renode data if available
        renode_row = self.read_renode_db()
        renode_state = None
        if renode_row:
            rts = str(pick(renode_row, ["ts", "timestamp"], ""))
            if rts and rts != self.last_renode_ts:
                self.renode_connected = True
                self.last_renode_ts = rts
            lat = pick(renode_row, ["latency_ms", "fast_path_ms"], None)
            if lat is not None:
                try:
                    self.fast_path_ms = round(float(lat), 2)
                except Exception:
                    pass
            renode_state = str(pick(renode_row, ["state", "status", "bms_state"], "") or "").upper()

        # 4. 14S5P Electrical & Thermal Physics
        ocv = 45.2 + (self.soc / 100.0) * 13.2  # 45.2V .. 58.4V OCV
        r_int = 0.085
        if self.state in ("SAFE_STOP", "PRECHARGING"):
            target_i = 0.0
        elif eff_regen > 0:
            target_i = -(eff_regen / 100.0) * 24.0
        else:
            target_i = 1.4 + (eff_throttle / 100.0) * 48.0

        self.current_a += (target_i - self.current_a) * 0.25 + random.uniform(-0.18, 0.18)
        if self.state in ("SAFE_STOP", "PRECHARGING"):
            self.current_a = 0.0

        self.pack_v = max(38.0, min(58.8, ocv - self.current_a * r_int + random.uniform(-0.04, 0.04)))
        self.soc = max(5.0, min(100.0, self.soc - (self.current_a * dt) / 3600.0 * 18.0))

        # Apply active fault overrides (real STM32 or multi-ECU simulation)
        self.active_faults.clear()
        if self.sim_fault == "1" or (renode_row and float(pick(renode_row, ["temp_c", "temp", "temperature"], 0) or 0) > 65):
            self.bms_temp = 86.5 + random.uniform(-0.3, 0.4)
            self.active_faults["0x0101"] = "Batarya Aşırı Sıcaklık"
        else:
            target_bms_t = 29.0 + abs(self.current_a) * 0.34
            self.bms_temp += (target_bms_t - self.bms_temp) * 0.06 + random.uniform(-0.08, 0.08)

        if self.sim_fault == "2" or (renode_row and 0 < float(pick(renode_row, ["pack_v", "voltage", "volt"], 52) or 52) < 42.5):
            self.pack_v = 41.2 + random.uniform(-0.08, 0.08)
            self.active_faults["0x0102"] = "Kritik Düşük Paket Voltajı"

        if self.sim_fault == "3":
            self.current_a = 36.4 + random.uniform(-0.5, 0.5)
            self.active_faults["0x0103"] = "Aşırı Akım Uyarısı"

        if self.sim_fault == "4":
            self.motor_temp = 91.4 + random.uniform(-0.4, 0.4)
            self.active_faults["0x0201"] = "Motor Sargı Aşırı Isınma"
        else:
            target_m_t = 34.0 + (self.rpm / 4500.0) * 32.0 + abs(self.current_a) * 0.28
            self.motor_temp += (target_m_t - self.motor_temp) * 0.06 + random.uniform(-0.1, 0.1)

        if self.sim_fault == "5":
            self.inv_temp = 79.8 + random.uniform(-0.3, 0.3)
            self.active_faults["0x0202"] = "İnvertör IGBT Aşırı Sıcaklık"
        else:
            target_i_t = 31.0 + abs(self.current_a) * 0.45
            self.inv_temp += (target_i_t - self.inv_temp) * 0.07 + random.uniform(-0.08, 0.08)

        if self.sim_fault == "8":
            self.imd_kohm = 18.5 + random.uniform(-0.4, 0.4)
            self.active_faults["0x0301"] = "HV İzolasyon Kaçağı (IMD)"
        else:
            self.imd_kohm = 538.0 + random.uniform(-3.0, 3.0)

        # Motor RPM & Speed physics
        if self.state in ("SAFE_STOP", "PRECHARGING"):
            target_rpm = 0.0
        else:
            target_rpm = max(0.0, (eff_throttle / 100.0) * 4400.0 - (eff_regen / 100.0) * 1400.0)
        self.rpm += (target_rpm - self.rpm) * 0.14
        self.speed_kmh = max(0.0, self.rpm * 0.0225)
        self.power_w = self.pack_v * self.current_a

        # 5. 14S Cell Matrix & 2x100 Ohm 1W (50 Ohm equiv) Isolated Passive Balancing
        mean_v = self.pack_v / 14.0
        raw_cells = [mean_v + off + random.uniform(-0.002, 0.002) for off in self.cell_offsets]
        drift = mean_v - (sum(raw_cells) / 14.0)
        self.cells = [round(max(2.5, min(4.25, c + drift)), 3) for c in raw_cells]
        vmin = min(self.cells)
        vmax = max(self.cells)
        delta_mv = round((vmax - vmin) * 1000.0, 1)

        if delta_mv > 95.0:
            self.active_faults["0x0104"] = f"Hücre Dengesizliği ({delta_mv:.0f} mV)"

        self.balancing_mask = []
        self.balancing_watts = []
        for idx, cv in enumerate(self.cells):
            active = self.balancing_enabled and self.state != "SAFE_STOP" and (cv - vmin >= 0.014)
            self.balancing_mask.append(active)
            if active:
                # 2x100 Ohm parallel = 50 Ohm bleed resistor -> P = V^2 / 50
                self.balancing_watts.append(round((cv * cv) / 50.0, 3))
                # Slowly equalize offset while balancing is active
                self.cell_offsets[idx] = round(self.cell_offsets[idx] * 0.992, 4)
            else:
                self.balancing_watts.append(0.0)

        # 6. Safety State Machine & HV Contactors
        critical_hit = any(k in self.active_faults for k in ("0x0101", "0x0102", "0x0201", "0x0301")) or renode_state == "SAFE_STOP"
        warning_hit = bool(self.active_faults) or self.sim_fault == "7" or renode_state == "WARNING"
        if self.state != "PRECHARGING":
            if critical_hit:
                self.state = "SAFE_STOP"
                self.air_pos = False
                self.air_neg = False
                self.precharge_relay = False
                self.precharge_pct = 0.0
                self.current_a = 0.0
                self.power_w = 0.0
            elif warning_hit:
                self.state = "WARNING"
                self.air_pos = True
                self.air_neg = True
            else:
                self.state = "NORMAL"
                self.air_pos = True
                self.air_neg = True

        # 7. Build Real / DBC-Decoded Multi-ECU CAN Frames
        new_frames: List[Dict[str, Any]] = []
        corrupt_now = self.sim_fault == "7" and (self.frame_count % 3 == 0)

        # Frame 0x101: BMS Pack Telemetry
        v_raw = int(round(self.pack_v * 100))
        i_raw = int(round((self.current_a + 100.0) * 100))
        t_raw = int(round((self.bms_temp + 40.0) * 10))
        soc_raw = int(round(self.soc))
        p101 = bytes([
            (v_raw >> 8) & 0xFF, v_raw & 0xFF,
            (i_raw >> 8) & 0xFF, i_raw & 0xFF,
            (t_raw >> 8) & 0xFF, t_raw & 0xFF,
            soc_raw & 0xFF,
        ])
        new_frames.append(self.make_can_frame(
            "0x101", "BMS", p101,
            [
                {"name": "Pack_Voltage", "bytes": "B0..B1", "raw": v_raw, "physical": round(self.pack_v, 2), "unit": "V", "formula": "raw * 0.01"},
                {"name": "Pack_Current", "bytes": "B2..B3", "raw": i_raw, "physical": round(self.current_a, 2), "unit": "A", "formula": "(raw * 0.01) - 100"},
                {"name": "BMS_Max_Temp", "bytes": "B4..B5", "raw": t_raw, "physical": round(self.bms_temp, 1), "unit": "°C", "formula": "(raw * 0.1) - 40"},
                {"name": "State_Of_Charge", "bytes": "B6", "raw": soc_raw, "physical": round(self.soc, 1), "unit": "%", "formula": "raw * 1.0"},
            ],
            source="STM32_RENODE" if self.renode_connected else "BMS_ECU",
            corrupt_crc=corrupt_now,
        ))

        # Frame 0x102: 14S Cell Summary & Balancing Bitmask
        vmin_mv = int(round(vmin * 1000))
        vmax_mv = int(round(vmax * 1000))
        bal_bits = sum((1 << i) for i, b in enumerate(self.balancing_mask) if b)
        p102 = bytes([
            (vmin_mv >> 8) & 0xFF, vmin_mv & 0xFF,
            (vmax_mv >> 8) & 0xFF, vmax_mv & 0xFF,
            (bal_bits >> 8) & 0xFF, bal_bits & 0xFF,
            int(min(255, delta_mv)) & 0xFF,
        ])
        new_frames.append(self.make_can_frame(
            "0x102", "CELLS", p102,
            [
                {"name": "Cell_Vmin", "bytes": "B0..B1", "raw": vmin_mv, "physical": round(vmin, 3), "unit": "V", "formula": "raw * 0.001"},
                {"name": "Cell_Vmax", "bytes": "B2..B3", "raw": vmax_mv, "physical": round(vmax, 3), "unit": "V", "formula": "raw * 0.001"},
                {"name": "Passive_Bal_Mask", "bytes": "B4..B5", "raw": bal_bits, "physical": f"0x{bal_bits:04X}", "unit": "14-bit", "formula": "bit[0..13] MOSFET"},
                {"name": "Cell_Delta_V", "bytes": "B6", "raw": int(delta_mv), "physical": delta_mv, "unit": "mV", "formula": "(Vmax - Vmin) * 1000"},
            ],
            source="BMS_SLAVE",
        ))

        # Frame 0x201: Motor & Inverter ECU
        rpm_raw = int(round(self.rpm))
        spd_raw = int(round(self.speed_kmh * 10))
        mt_raw = int(round(self.motor_temp + 40.0))
        it_raw = int(round(self.inv_temp + 40.0))
        thr_raw = int(round(self.throttle))
        p201 = bytes([
            (rpm_raw >> 8) & 0xFF, rpm_raw & 0xFF,
            (spd_raw >> 8) & 0xFF, spd_raw & 0xFF,
            mt_raw & 0xFF, it_raw & 0xFF, thr_raw & 0xFF,
        ])
        new_frames.append(self.make_can_frame(
            "0x201", "MOTOR", p201,
            [
                {"name": "Motor_RPM", "bytes": "B0..B1", "raw": rpm_raw, "physical": rpm_raw, "unit": "RPM", "formula": "raw * 1"},
                {"name": "Vehicle_Speed", "bytes": "B2..B3", "raw": spd_raw, "physical": round(self.speed_kmh, 1), "unit": "km/h", "formula": "raw * 0.1"},
                {"name": "Motor_Temp", "bytes": "B4", "raw": mt_raw, "physical": round(self.motor_temp, 1), "unit": "°C", "formula": "raw - 40"},
                {"name": "Inverter_Temp", "bytes": "B5", "raw": it_raw, "physical": round(self.inv_temp, 1), "unit": "°C", "formula": "raw - 40"},
                {"name": "Throttle_Cmd", "bytes": "B6", "raw": thr_raw, "physical": thr_raw, "unit": "%", "formula": "raw * 1.0"},
            ],
            source="MCU_INV",
        ))

        for fr in new_frames:
            self.frames.appendleft(fr)

        # Drain sniffer log so cursor stays fresh
        _ = self.read_new_sniffer_lines()

        total_crc = self.crc_ok_count + self.crc_err_count
        crc_rate = round((self.crc_ok_count / total_crc) * 100.0, 2) if total_crc else 100.0
        self.bus_load_pct = round(14.5 + (len(new_frames) * 2.1) + random.uniform(-0.8, 0.9), 1)

        ts_short = datetime.now().strftime("%H:%M:%S")
        point = {
            "ts": ts_short,
            "pack_v": round(self.pack_v, 2),
            "current_a": round(self.current_a, 2),
            "power_w": round(self.power_w, 1),
            "bms_temp": round(self.bms_temp, 1),
            "motor_temp": round(self.motor_temp, 1),
            "inv_temp": round(self.inv_temp, 1),
            "rpm": int(round(self.rpm)),
            "speed_kmh": round(self.speed_kmh, 1),
            "soc": round(self.soc, 1),
        }
        self.history.append(point)

        snapshot = {
            "ts": ts_short,
            "state": self.state,
            "renode_connected": self.renode_connected,
            "drive": {
                "mode": self.drive_mode,
                "throttle": round(self.throttle, 1),
                "regen": round(self.regen, 1),
                "balancing_enabled": self.balancing_enabled,
            },
            "bms": {
                "pack_v": round(self.pack_v, 2),
                "current_a": round(self.current_a, 2),
                "power_w": round(self.power_w, 1),
                "bms_temp": round(self.bms_temp, 1),
                "soc": round(self.soc, 1),
                "cells": self.cells,
                "vmin": round(vmin, 3),
                "vmax": round(vmax, 3),
                "vmin_idx": self.cells.index(vmin) + 1,
                "vmax_idx": self.cells.index(vmax) + 1,
                "delta_mv": delta_mv,
                "balancing_mask": self.balancing_mask,
                "balancing_watts": self.balancing_watts,
                "balancing_total_w": round(sum(self.balancing_watts), 2),
                "balancing_active_cnt": sum(1 for b in self.balancing_mask if b),
            },
            "motor": {
                "rpm": int(round(self.rpm)),
                "speed_kmh": round(self.speed_kmh, 1),
                "motor_temp": round(self.motor_temp, 1),
                "inv_temp": round(self.inv_temp, 1),
            },
            "hv": {
                "air_pos": self.air_pos,
                "air_neg": self.air_neg,
                "precharge_relay": self.precharge_relay,
                "precharge_pct": round(self.precharge_pct, 0),
                "imd_kohm": round(self.imd_kohm, 1),
                "hvil_ok": self.hvil_ok,
            },
            "bus": {
                "frame_count": self.frame_count,
                "bus_load_pct": self.bus_load_pct,
                "crc_rate": crc_rate,
                "crc_err_count": self.crc_err_count,
                "fast_path_ms": self.fast_path_ms,
                "hz": 6.7,
            },
            "active_faults": self.active_faults,
            "new_frames": new_frames,
            "fault_log": self.read_db_faults(25),
            "recording": self.recording,
            "rec_count": len(self.rec_frames),
        }

        if self.recording:
            self.rec_frames.append({
                "ts": snapshot["ts"],
                "state": snapshot["state"],
                "bms": snapshot["bms"],
                "motor": snapshot["motor"],
                "hv": snapshot["hv"],
                "bus": snapshot["bus"],
                "active_faults": dict(self.active_faults),
                "frames": new_frames,
            })

        return snapshot


engine = CockpitEngine()


async def telemetry_loop() -> None:
    while True:
        snap = engine.step()
        if engine.clients:
            payload = json.dumps(snap, ensure_ascii=False)
            dead: List[WebSocket] = []
            for ws in list(engine.clients):
                try:
                    await ws.send_text(payload)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                engine.clients.discard(ws)
        await asyncio.sleep(0.15)


@asynccontextmanager
async def lifespan(_: FastAPI):
    task = asyncio.create_task(telemetry_loop())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="EV HV CAN-AI Diagnostics Pro Cockpit", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    html_file = STATIC_DIR / "index.html"
    if html_file.exists():
        return FileResponse(str(html_file))
    return PlainTextResponse("Kokpit arayuzu (Adim 6) henuz yuklenmedi.", status_code=200)


@app.get("/api/bootstrap")
async def bootstrap():
    recs = sorted([p.name for p in REC_DIR.glob("*.json")], reverse=True)
    return {
        "history": list(engine.history),
        "frames": list(engine.frames)[:60],
        "faults": engine.read_db_faults(30),
        "recordings": recs,
        "cmd_path": str(CMD_PATH),
    }


@app.post("/api/fault")
async def trigger_fault(req: FaultReq):
    return engine.inject_fault(req.code)


@app.post("/api/reset")
async def precharge_reset():
    engine.start_precharge_reset()
    return {"ok": True, "state": engine.state}


@app.post("/api/drive")
async def update_drive(req: DriveReq):
    if req.mode in ("MANUAL", "TRACK", "STRESS"):
        engine.drive_mode = req.mode
    if req.throttle is not None:
        engine.throttle = max(0.0, min(100.0, req.throttle))
    if req.regen is not None:
        engine.regen = max(0.0, min(100.0, req.regen))
    if req.balancing is not None:
        engine.balancing_enabled = req.balancing
    return {"ok": True, "drive": engine.drive_mode, "throttle": engine.throttle, "regen": engine.regen}


@app.post("/api/faults/clear")
async def clear_faults():
    engine.local_fault_log.clear()
    if DB_PATH.exists():
        try:
            con = sqlite3.connect(str(DB_PATH), timeout=1.0)
            con.execute("DELETE FROM faults")
            con.commit()
            con.close()
        except Exception:
            pass
    return {"ok": True}


@app.post("/api/record/start")
async def record_start():
    engine.rec_frames = []
    engine.rec_started_at = datetime.now().strftime("%Y%m%d_%H%M%S")
    engine.recording = True
    return {"ok": True, "recording": True}


@app.post("/api/record/stop")
async def record_stop():
    engine.recording = False
    if not engine.rec_frames:
        return {"ok": False, "msg": "Kayıt boş"}
    fname = f"can_session_{engine.rec_started_at}.json"
    out = REC_DIR / fname
    out.write_text(json.dumps(engine.rec_frames, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "file": fname, "count": len(engine.rec_frames)}


@app.get("/api/recordings")
async def list_recordings():
    return {"recordings": sorted([p.name for p in REC_DIR.glob("*.json")], reverse=True)}


@app.get("/api/recordings/{name}")
async def get_recording(name: str):
    p = (REC_DIR / name).resolve()
    if p.parent != REC_DIR.resolve() or not p.exists():
        raise HTTPException(status_code=404, detail="Kayıt bulunamadı")
    return JSONResponse(json.loads(p.read_text(encoding="utf-8")))


@app.get("/api/export/csv")
async def export_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ts", "pack_v", "current_a", "power_w", "bms_temp", "motor_temp", "inv_temp", "rpm", "speed_kmh", "soc"])
    for pt in list(engine.history):
        w.writerow([pt[k] for k in ("ts", "pack_v", "current_a", "power_w", "bms_temp", "motor_temp", "inv_temp", "rpm", "speed_kmh", "soc")])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=ev_can_telemetry.csv"},
    )


@app.post("/api/ai/ask")
async def ai_ask(req: AskReq):
    q = req.question.strip()
    if not q:
        raise HTTPException(status_code=400, detail="Soru boş olamaz")
    live_ctx = (
        f"[ANLIK KOKPİT: Durum={engine.state}, V={engine.pack_v:.2f}V, I={engine.current_a:.2f}A, "
        f"P={engine.power_w:.0f}W, SoC=%{engine.soc:.1f}, BMS_T={engine.bms_temp:.1f}C, "
        f"Motor_T={engine.motor_temp:.1f}C, Inv_T={engine.inv_temp:.1f}C, "
        f"ΔV={(max(engine.cells)-min(engine.cells))*1000:.0f}mV, IMD={engine.imd_kohm:.0f}kOhm, "
        f"AktifArızalar={list(engine.active_faults.values()) or 'Yok'}] "
    )
    if ask_engineer is None:
        return {"answer": live_ctx + "\n(rag_engine modülü yüklü değil)", "rag_ms": 0.0, "llm_s": 0.0}
    ans, rag_ms, llm_s = await asyncio.to_thread(ask_engineer, live_ctx + q)
    return {"answer": ans, "rag_ms": round(rag_ms, 2), "llm_s": round(llm_s, 2)}


@app.post("/api/ai/diagnose")
async def ai_diagnose(req: DiagnoseReq):
    if diagnose is None:
        return {"report": "rag_engine modülü yüklü değil.", "rag_ms": 0.0, "llm_s": 0.0}
    report, rag_ms, llm_s = await asyncio.to_thread(diagnose, req.dtc_override)
    return {"report": report, "rag_ms": round(rag_ms, 2), "llm_s": round(llm_s, 2)}


@app.websocket("/ws/telemetry")
async def ws_telemetry(ws: WebSocket):
    await ws.accept()
    engine.clients.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        engine.clients.discard(ws)
    except Exception:
        engine.clients.discard(ws)

from web_cockpit.vv_runner import build_vv_router
app.include_router(build_vv_router(engine))

from web_cockpit.v3_analytics import attach_v3
attach_v3(app, engine)

from web_cockpit.v4_hardware_core import attach_v4
attach_v4(app, engine)
