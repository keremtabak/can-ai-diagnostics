import os
import time
from typing import Any, Callable, Dict, Optional

try:
    import can  # type: ignore
except Exception:
    can = None


def crc8_sae_j1850(payload: bytes, poly: int = 0x07, init: int = 0xFF) -> int:
    crc = init
    for b in payload:
        crc ^= b
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ poly) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
    return crc


class SocketCanBridge:
    """Bridges real Linux SocketCAN / USB-CAN frames with graceful HIL fallback."""

    def __init__(self, channel: Optional[str] = None, bustype: str = "socketcan") -> None:
        self.channel = channel or os.getenv("CAN_IFACE", "can0")
        self.bustype = bustype
        self.bus: Any = None
        self.connected: bool = False
        self.last_error: str = ""
        self.frames_rx: int = 0

    def connect(self) -> bool:
        if can is None:
            self.last_error = "python-can yüklü değil (HIL simülasyon aktif)"
            self.connected = False
            return False
        try:
            self.bus = can.interface.Bus(channel=self.channel, interface=self.bustype)
            self.connected = True
            self.last_error = ""
            return True
        except Exception as exc:
            self.last_error = f"{self.channel} açılamadı: {exc}"
            self.connected = False
            return False

    def poll_once(self, on_frame: Optional[Callable[[int, bytes, float], None]] = None, timeout: float = 0.02) -> Optional[Dict[str, Any]]:
        if not self.connected or self.bus is None:
            return None
        try:
            msg = self.bus.recv(timeout=timeout)
            if msg is None:
                return None
            data = bytes(msg.data or b"")
            ts = float(getattr(msg, "timestamp", 0.0) or time.time())
            arb_id = int(msg.arbitration_id)
            crc_ok = True
            if len(data) >= 8:
                crc_ok = crc8_sae_j1850(data[:7]) == data[7]
            self.frames_rx += 1
            if on_frame is not None:
                on_frame(arb_id, data, ts)
            return {
                "arb_id": hex(arb_id),
                "dlc": len(data),
                "hex": data.hex(" ").upper(),
                "crc8_ok": crc_ok,
                "ts": ts,
            }
        except Exception as exc:
            self.last_error = str(exc)
            return None

    def status(self) -> Dict[str, Any]:
        return {
            "channel": self.channel,
            "connected": self.connected,
            "python_can_available": can is not None,
            "frames_rx": self.frames_rx,
            "mode": "SOCKETCAN_LIVE" if self.connected else "HIL_SIM_FALLBACK",
            "detail": self.last_error or "Hazır",
        }

    def close(self) -> None:
        if self.bus is not None:
            try:
                self.bus.shutdown()
            except Exception:
                pass
            self.bus = None
        self.connected = False
