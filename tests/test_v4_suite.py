from pathlib import Path
from edge_gateway.socketcan_bridge import SocketCanBridge, crc8_sae_j1850
from web_cockpit.v4_hardware_core import V4HardwareCore


def test_crc8_and_dbc_exists():
    payload = bytes([0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC, 0xDE])
    c1 = crc8_sae_j1850(payload)
    c2 = crc8_sae_j1850(payload)
    assert isinstance(c1, int) and 0 <= c1 <= 255
    assert c1 == c2
    assert Path("dbc/ev_14s5p.dbc").exists()


def test_socketcan_fallback():
    bridge = SocketCanBridge(channel="can0")
    st = bridge.status()
    assert st["channel"] == "can0"
    assert st["mode"] in ("SOCKETCAN_LIVE", "HIL_SIM_FALLBACK")
    assert bridge.poll_once(timeout=0.001) is None


def test_v4_blackbox_and_balancing():
    core = V4HardwareCore()
    core.history.append({"t": 1.0, "state": "RUN", "pack_v": 51.8, "current_a": -12.0, "bms_temp": 35.0, "imd_kohm": 950.0, "faults": []})
    snap = core.capture_blackbox(engine=None, reason="UNIT_TEST")
    assert snap["frame_count"] == 1
    assert len(core.cell_soc) == 14
    assert len(core.cell_ir_mohm) == 14
