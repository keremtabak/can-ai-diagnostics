import time
from collections import deque
from typing import Any, Dict, List

from fastapi import APIRouter
from pydantic import BaseModel


class ComboFaultReq(BaseModel):
    scenario: str


class V4HardwareCore:
    """Per-cell SoC/IR/balancing strategy + combined fault injection + 10s black-box snapshot."""

    def __init__(self) -> None:
        self.cell_soc: List[float] = [78.0 - i * 0.18 for i in range(14)]
        self.cell_ir_mohm: List[float] = [82.0 + (i % 3) * 1.4 for i in range(14)]
        self.bal_duty_pct: List[int] = [0 for _ in range(14)]
        self.bal_est_sec: List[int] = [0 for _ in range(14)]
        self.auto_balance_enabled: bool = True
        self.combo_mode: str = "NONE"
        self.history: deque = deque(maxlen=120)  # ~18s at 150ms tick
        self.blackbox_snapshots: List[Dict[str, Any]] = []

    def trigger_combo_fault(self, engine: Any, scenario: str) -> Dict[str, Any]:
        key = (scenario or "").strip().upper()
        self.combo_mode = key
        if key == "LOAD_SAG_IMD":
            # High discharge current + Cell #6 voltage sag + HV isolation drop
            engine.current_a = -48.0
            engine.cells[5] = max(2.85, engine.cells[5] - 0.52)
            engine.imd_kohm = 65.0
            engine.active_faults["COMBO_SAG_IMD"] = "Yüksek Akımda Hücre #6 Çökmesi + IMD Kaçağı"
        elif key == "BAL_THERMAL_RUNAWAY":
            # Imbalanced cell + resistor thermal derating test
            engine.cells[2] = 4.18
            engine.cells[10] = 3.58
            engine.bms_temp = max(engine.bms_temp, 61.5)
            self.bal_duty_pct[2] = 45
            engine.active_faults["COMBO_BAL_THERM"] = "Dengeleme Termal Sınır Kısma (Derating)"
        elif key == "CLEAR":
            self.combo_mode = "NONE"
            for k in [k for k in engine.active_faults if k.startswith("COMBO_")]:
                del engine.active_faults[k]
            engine.imd_kohm = max(engine.imd_kohm, 500.0)
        self.capture_blackbox(engine, reason=f"COMBO:{key}")
        return {"ok": True, "combo_mode": self.combo_mode, "snapshots": len(self.blackbox_snapshots)}

    def capture_blackbox(self, engine: Any, reason: str = "MANUAL_SNAPSHOT") -> Dict[str, Any]:
        # Last ~10 seconds of frames (~67 frames at 0.15s)
        win = list(self.history)[-67:]
        snap_item = {
            "id": len(self.blackbox_snapshots) + 1,
            "ts": round(time.time(), 2),
            "reason": reason,
            "state": getattr(engine, "state", "RUN"),
            "active_faults": dict(getattr(engine, "active_faults", {})),
            "frame_count": len(win),
            "window": win,
        }
        self.blackbox_snapshots.append(snap_item)
        self.blackbox_snapshots = self.blackbox_snapshots[-15:]
        return snap_item

    def enrich(self, engine: Any, snap: Dict[str, Any]) -> Dict[str, Any]:
        dt = 0.15
        bms = snap["bms"]
        cells = list(bms["cells"])
        bal_mask = list(bms["balancing_mask"])
        pack_temp = float(bms["bms_temp"])
        curr = float(bms["current_a"])

        if self.combo_mode == "LOAD_SAG_IMD":
            engine.current_a = -46.0
            engine.cells[5] = 2.92
            engine.imd_kohm = min(engine.imd_kohm, 70.0)
        elif self.combo_mode == "BAL_THERMAL_RUNAWAY":
            engine.cells[2] = 4.16
            engine.cells[10] = 3.56

        vmin = min(cells)
        for i in range(14):
            # Per-cell IR & SoC update
            d_soc = (curr * dt) / (15.0 * 36.0)
            self.cell_soc[i] = max(0.0, min(100.0, self.cell_soc[i] + d_soc))
            self.cell_ir_mohm[i] = round(
                80.0 + (i % 4) * 1.1 + max(0.0, 20.0 - self.cell_soc[i]) * 0.25, 1
            )

            # Passive balancing duty & thermal derating (2x100 Ohm parallel/series strategy)
            diff_mv = (cells[i] - vmin) * 1000.0
            active_bal = bool(bal_mask[i]) or (self.auto_balance_enabled and diff_mv > 35.0)
            if active_bal:
                # Thermal derating above 55C pack temp
                duty = 100 if pack_temp < 52.0 else (45 if pack_temp < 62.0 else 0)
                self.bal_duty_pct[i] = duty
                self.bal_est_sec[i] = max(5, int(diff_mv * 4.5)) if duty > 0 else 0
            else:
                self.bal_duty_pct[i] = 0
                self.bal_est_sec[i] = 0

        # Auto-capture black-box on new fault entry
        faults_now = tuple(sorted(getattr(engine, "active_faults", {}).keys()))
        prev_faults = getattr(self, "_prev_faults", ())
        if faults_now and faults_now != prev_faults:
            self.capture_blackbox(engine, reason="AUTO_FAULT:" + ",".join(faults_now))
        self._prev_faults = faults_now

        v4_obj = {
            "auto_balance": self.auto_balance_enabled,
            "combo_mode": self.combo_mode,
            "cell_soc": [round(x, 1) for x in self.cell_soc],
            "cell_ir_mohm": self.cell_ir_mohm,
            "bal_duty_pct": self.bal_duty_pct,
            "bal_est_sec": self.bal_est_sec,
            "blackbox_count": len(self.blackbox_snapshots),
        }
        snap["v4"] = v4_obj
        self.history.append({
            "t": snap.get("t", 0.0),
            "state": snap.get("state", ""),
            "pack_v": bms.get("pack_v", 0.0),
            "current_a": bms.get("current_a", 0.0),
            "bms_temp": bms.get("bms_temp", 0.0),
            "imd_kohm": snap.get("hv", {}).get("imd_kohm", 0.0),
            "faults": list(getattr(engine, "active_faults", {}).values()),
        })
        return snap


def attach_v4(app: Any, engine: Any) -> None:
    if getattr(engine, "_v4_attached", False):
        return
    engine._v4_attached = True
    core = V4HardwareCore()
    engine.v4_core = core
    prev_step = engine.step

    def v4_step() -> Dict[str, Any]:
        snap = prev_step()
        return core.enrich(engine, snap)

    engine.step = v4_step

    router = APIRouter()

    @router.post("/api/v4/combo_fault")
    def api_combo_fault(req: ComboFaultReq):
        return core.trigger_combo_fault(engine, req.scenario)

    @router.post("/api/v4/blackbox_snapshot")
    def api_blackbox_snap():
        item = core.capture_blackbox(engine, reason="ENGINEER_SNAPSHOT")
        return {
            "id": item["id"],
            "reason": item["reason"],
            "frame_count": item["frame_count"],
            "active_faults": item["active_faults"],
            "latest_frames": item["window"][-10:],
        }

    @router.get("/api/v4/blackbox_list")
    def api_blackbox_list():
        return [
            {
                "id": s["id"],
                "reason": s["reason"],
                "state": s["state"],
                "frame_count": s["frame_count"],
                "active_faults": s["active_faults"],
            }
            for s in core.blackbox_snapshots
        ]

    app.include_router(router)
