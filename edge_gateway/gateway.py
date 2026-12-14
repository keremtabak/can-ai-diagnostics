from pathlib import Path
from collections import deque
import os
import socket
import struct
import sqlite3
import time
import sys

HOST = "127.0.0.1"
PORT = 3456
DB_PATH = "edge_gateway/telemetry.db"

DTC_NAMES = {
    0x0101: "DTC_OVERTEMP_BATT (Batarya Asiri Isinma)",
    0x0102: "DTC_UNDERVOLTAGE (Kritik Dusuk Voltaj)",
    0x0103: "DTC_OVERCURRENT (Asiri Akim Cekimi)",
    0x0201: "DTC_MOTOR_OVERTEMP (Motor Asiri Isinma)",
}

STATE_NAMES = {0: "OK", 1: "WARNING", 2: "SAFE_STOP"}


def crc8(data: bytes) -> int:
    crc = 0x00
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
    return crc


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS telemetry (
            ts REAL,
            voltage_v REAL,
            current_a REAL,
            soc_pct REAL,
            batt_temp_c REAL,
            motor_temp_c REAL,
            inv_temp_c REAL,
            rpm INTEGER,
            torque_nm REAL,
            state TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS faults (
            ts REAL,
            dtc_hex TEXT,
            dtc_name TEXT,
            severity INTEGER,
            fault_val REAL,
            latency_ms REAL
        )
    """)
    conn.commit()
    return conn


def main():
    conn = init_db()
    cur = conn.cursor()
    latest = {
        "v": 0.0, "a": 0.0, "soc": 0.0,
        "bt": 0.0, "mt": 0.0, "it": 0.0,
        "rpm": 0, "tq": 0.0, "state": "OK"
    }
    crc_errors = 0
    pkt_count = 0

    print(f"[GATEWAY] Renode CAN soketine baglaniliyor ({HOST}:{PORT})...")
    while True:
        try:
            sock = socket.create_connection((HOST, PORT), timeout=5)
            break
        except OSError:
            time.sleep(0.5)

    print("[GATEWAY] Baglanti kuruldu! Canli telemetri dinleniyor... (Cikis: Ctrl+C)\n")
    buf = ""
    last_print = 0.0
    sniffer_buf = deque(maxlen=18)
    last_sniff = 0.0

    try:
        while True:
            if os.path.exists("edge_gateway/cmd.txt"):
                with open("edge_gateway/cmd.txt", "r", encoding="utf-8") as cf:
                    c = cf.read().strip()
                os.remove("edge_gateway/cmd.txt")
                if c in ("0", "1", "2", "3"):
                    sock.sendall(c.encode("ascii"))
            chunk = sock.recv(1024).decode("ascii", errors="ignore")
            if not chunk:
                break
            buf += chunk
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                line = line.strip()
                if not line.startswith("CAN:"):
                    continue

                t0 = time.perf_counter()
                parts = line.split(":")
                if len(parts) != 3 or len(parts[2]) != 16:
                    continue

                can_id = int(parts[1], 16)
                raw = bytes.fromhex(parts[2])

                if crc8(raw[:7]) != raw[7]:
                    crc_errors += 1
                    continue

                pkt_count += 1
                sniffer_buf.append(f"{time.strftime('%H:%M:%S')} | ID:0x{can_id:03X} | DATA:{parts[2][:14]} | CRC:{parts[2][14:]} [OK]")
                now_s = time.time()
                if now_s - last_sniff >= 0.5 or can_id == 0x200:
                    Path('edge_gateway/sniffer.log').write_text('\n'.join(sniffer_buf), encoding='utf-8')
                    last_sniff = now_s

                if can_id == 0x100:
                    v_mv, i_ma, soc_x10, _, _ = struct.unpack("<HhHBB", raw)
                    latest["v"] = v_mv / 1000.0
                    latest["a"] = i_ma / 1000.0
                    latest["soc"] = soc_x10 / 10.0

                elif can_id == 0x101:
                    bt, mt, it, _, _ = struct.unpack("<hhhBB", raw)
                    latest["bt"] = bt / 10.0
                    latest["mt"] = mt / 10.0
                    latest["it"] = it / 10.0

                elif can_id == 0x102:
                    rpm, tq, state, _, _, _ = struct.unpack("<HhBBBB", raw)
                    latest["rpm"] = rpm
                    latest["tq"] = tq / 10.0
                    latest["state"] = STATE_NAMES.get(state, "UNKNOWN")

                    now = time.time()
                    cur.execute(
                        "INSERT INTO telemetry VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (now, latest["v"], latest["a"], latest["soc"],
                         latest["bt"], latest["mt"], latest["it"],
                         latest["rpm"], latest["tq"], latest["state"])
                    )
                    conn.commit()

                    if now - last_print >= 1.0:
                        dt_ms = (time.perf_counter() - t0) * 1000.0
                        print(
                            f"[TELEMETRI] {latest['v']:.2f}V | {latest['a']:.2f}A | "
                            f"SoC:{latest['soc']:.1f}% | Bat:{latest['bt']:.1f}C | "
                            f"Mot:{latest['mt']:.1f}C | {latest['rpm']}RPM | "
                            f"Durum:{latest['state']} | Pkt:{pkt_count} | CRC_Err:{crc_errors} | {dt_ms:.3f}ms"
                        )
                        last_print = now

                elif can_id == 0x200:
                    dtc, sev, fval, _, _, _ = struct.unpack("<HBhBBB", raw)
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    dtc_hex = f"0x{dtc:04X}"
                    dtc_name = DTC_NAMES.get(dtc, "BILINMEYEN_ARIZA")
                    cur.execute(
                        "INSERT INTO faults VALUES (?,?,?,?,?,?)",
                        (time.time(), dtc_hex, dtc_name, sev, (fval / 1000.0 if dtc == 0x0103 else (fval / 100.0 if dtc == 0x0102 else fval / 10.0)), dt_ms)
                    )
                    conn.commit()
                    print(
                        f"\033[91m[ALARM - FAST PATH {dt_ms:.3f}ms] {dtc_hex} -> {dtc_name} "
                        f"| Siddet:{sev} | Deger:{fval/10.0:.1f}\033[0m"
                    )

    except KeyboardInterrupt:
        print("\n[GATEWAY] Kapatildi.")
    finally:
        sock.close()
        conn.close()


if __name__ == "__main__":
    main()
