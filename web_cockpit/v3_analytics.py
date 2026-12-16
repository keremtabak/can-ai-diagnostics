import asyncio
import json
import random
import re
import subprocess
import threading
import time
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

try:
    import rag_engine.diagnose as rd
except Exception:
    rd = None

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|[\u2800-\u28ff]")


class StreamAskReq(BaseModel):
    question: str


class V3PhysicsAnalytics:
    def __init__(self) -> None:
        # 14S5P 18650 (3000mAh x 5P = 15Ah, 51.8V nom => 777 Wh)
        self.capacity_wh = 777.0
        self.cell_temps: List[float] = [33.5 + random.uniform(-0.4, 0.4) for _ in range(14)]
        # Center cells (C3..C5, C10..C12) retain slightly more heat than edge cells
        self.pos_bias = [0.0, 0.4, 0.9, 1.3, 0.9, 0.4, 0.0, 0.1, 0.5, 1.0, 1.4, 1.0, 0.5, 0.1]
        self.avg_wh_km = 21.5
        self.regen_wh = 0.0
        self.r_int_mohm = 85.0
        self.soh_pct = 96.8
        self.lat_hist: deque = deque(maxlen=120)

    def enrich(self, engine: Any, snap: Dict[str, Any]) -> Dict[str, Any]:
        dt = 0.15
        bms = snap["bms"]
        motor = snap["motor"]
        base_t = float(bms["bms_temp"])
        curr = float(bms["current_a"])
        power_w = float(bms["power_w"])
        speed = float(motor["speed_kmh"])
        soc = float(bms["soc"])
        bal_mask = bms["balancing_mask"]
        bal_w = bms["balancing_watts"]

        # 1. Per-cell 14S thermal model (convection + I^2*R + 2x100 Ohm passive balancing heat)
        joule_heat = min(3.8, (curr * curr) * 0.0012)
        for i in range(14):
            bal_heat = (bal_w[i] * 11.5) if bal_mask[i] else 0.0
            target = base_t + self.pos_bias[i] + joule_heat + bal_heat
            self.cell_temps[i] += (target - self.cell_temps[i]) * 0.12 + random.uniform(-0.06, 0.06)
        temps_r = [round(t, 1) for t in self.cell_temps]
        tmin = min(temps_r)
        tmax = max(temps_r)

        # 2. Range, Wh/km efficiency, regen recovery & R_int / SoH estimation
        if power_w < -5.0:
            self.regen_wh += (abs(power_w) * dt) / 3600.0
        if speed > 4.0 and power_w > 15.0:
            inst_wh_km = max(10.0, min(55.0, power_w / speed))
            self.avg_wh_km = self.avg_wh_km * 0.94 + inst_wh_km * 0.06

        remaining_wh = max(0.0, self.capacity_wh * (soc / 100.0))
        est_range_km = remaining_wh / max(self.avg_wh_km, 10.0)

        # Internal resistance increases at low SoC or extreme temps
        target_r = 82.0 + max(0.0, (25.0 - soc) * 0.35) + max(0.0, (base_t - 50.0) * 0.25)
        self.r_int_mohm += (target_r - self.r_int_mohm) * 0.08 + random.uniform(-0.15, 0.15)
        self.soh_pct = max(80.0, min(99.5, 100.0 - (self.r_int_mohm - 74.0) * 0.28))

        # 3. Fast-Path latency percentiles
        lat = float(snap["bus"].get("fast_path_ms", 0.42)) + random.uniform(-0.04, 0.05)
        lat = max(0.18, round(lat, 2))
        self.lat_hist.append(lat)
        s_lat = sorted(self.lat_hist)
        p50 = s_lat[len(s_lat) // 2]
        p95 = s_lat[min(len(s_lat) - 1, int(len(s_lat) * 0.95))]

        thermal_obj = {
            "cell_temps": temps_r,
            "tmin": tmin,
            "tmax": tmax,
            "tmin_idx": temps_r.index(tmin) + 1,
            "tmax_idx": temps_r.index(tmax) + 1,
            "tdelta": round(tmax - tmin, 1),
        }
        analytics_obj = {
            "capacity_wh": self.capacity_wh,
            "remaining_wh": round(remaining_wh, 1),
            "wh_per_km": round(self.avg_wh_km, 1),
            "est_range_km": round(est_range_km, 1),
            "regen_wh": round(self.regen_wh, 2),
            "r_int_mohm": round(self.r_int_mohm, 1),
            "soh_pct": round(self.soh_pct, 1),
            "p50_ms": p50,
            "p95_ms": p95,
        }
        snap["thermal"] = thermal_obj
        snap["analytics"] = analytics_obj
        if getattr(engine, "recording", False) and getattr(engine, "rec_frames", None):
            engine.rec_frames[-1]["thermal"] = thermal_obj
            engine.rec_frames[-1]["analytics"] = analytics_obj
        return snap


def build_rag_prompt(engine: Any, question: str) -> tuple[str, float, str]:
    t0 = time.perf_counter()
    ctx = ""
    lang_guard = ""
    if rd is not None:
        try:
            manual_path = getattr(rd, "MANUAL_PATH", Path("knowledge_base/bms_service_manual.md"))
            chunks = rd.load_chunks(manual_path)
            docs = rd.retrieve(question, chunks, top_k=2)
            ctx = "\n\n".join(docs) if docs else (chunks[0] if chunks else "")
            lang_guard = getattr(rd, "LANG_GUARD", "")
        except Exception:
            ctx = ""
    rag_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    delta_mv = (max(engine.cells) - min(engine.cells)) * 1000.0
    live_ctx = (
        f"Durum={engine.state}, V={engine.pack_v:.2f}V, I={engine.current_a:.2f}A, "
        f"P={engine.power_w:.0f}W, SoC=%{engine.soc:.1f}, BMS_T={engine.bms_temp:.1f}C, "
        f"Motor_T={engine.motor_temp:.1f}C, Inv_T={engine.inv_temp:.1f}C, "
        f"DeltaV={delta_mv:.0f}mV, IMD={engine.imd_kohm:.0f}kOhm, "
        f"AktifArizalar={list(engine.active_faults.values()) or 'Yok'}"
    )
    prompt = (
        f"{lang_guard}"
        "Elektrikli arac 14S5P BMS / CAN Bus muhendisi olarak canli telemetri ve teknik kilavuza "
        "dayanarak kisa, net ve maddeli Turkce cevap ver.\n\n"
        f"CANLI TELEMETRI: {live_ctx}\n"
        f"TEKNIK KILAVUZ (RAG):\n{ctx}\n\n"
        f"MUHENDIS SORUSU: {question}\nCEVAP:"
    )
    return prompt, rag_ms, ctx


def attach_v3(app: Any, engine: Any) -> None:
    if getattr(engine, "_v3_attached", False):
        return
    engine._v3_attached = True
    tracker = V3PhysicsAnalytics()
    orig_step = engine.step

    def v3_step() -> Dict[str, Any]:
        snap = orig_step()
        return tracker.enrich(engine, snap)

    engine.step = v3_step

    router = APIRouter()

    @router.post("/api/ai/ask_stream")
    async def ai_ask_stream(req: StreamAskReq):
        q = req.question.strip()
        if not q:
            raise HTTPException(status_code=400, detail="Soru boş olamaz")

        prompt, rag_ms, ctx = build_rag_prompt(engine, q)
        model = getattr(rd, "OLLAMA_MODEL", "qwen2.5:7b") if rd else "qwen2.5:7b"

        async def event_gen():
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue = asyncio.Queue()
            t_llm = time.perf_counter()

            yield json.dumps({"type": "meta", "rag_ms": rag_ms, "model": model}, ensure_ascii=False) + "\n"

            def worker():
                got_any = False
                # 1. Try local Ollama HTTP streaming API first
                try:
                    payload = json.dumps({"model": model, "prompt": prompt, "stream": True}).encode("utf-8")
                    http_req = urllib.request.Request(
                        "http://127.0.0.1:11434/api/generate",
                        data=payload,
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(http_req, timeout=3.0) as resp:
                        for raw_line in resp:
                            line = raw_line.decode("utf-8", errors="ignore").strip()
                            if not line:
                                continue
                            obj = json.loads(line)
                            tok = obj.get("response", "")
                            if tok:
                                got_any = True
                                loop.call_soon_threadsafe(queue.put_nowait, ("chunk", tok))
                            if obj.get("done"):
                                break
                except Exception:
                    pass

                # 2. Fallback: stream directly from ollama.exe CLI (WSL2 host)
                if not got_any:
                    for bin_name in ("ollama.exe", "ollama"):
                        try:
                            proc = subprocess.Popen(
                                [bin_name, "run", model],
                                stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL,
                            )
                            if proc.stdin:
                                proc.stdin.write(prompt.encode("utf-8"))
                                proc.stdin.close()
                            if proc.stdout:
                                while True:
                                    data = proc.stdout.read(24)
                                    if not data:
                                        break
                                    clean = ANSI_RE.sub("", data.decode("utf-8", errors="ignore"))
                                    if clean:
                                        got_any = True
                                        loop.call_soon_threadsafe(queue.put_nowait, ("chunk", clean))
                            proc.wait(timeout=5)
                            if got_any:
                                break
                        except Exception:
                            continue

                if not got_any:
                    fallback = "Ollama yanit vermedi. Kilavuz ozeti:\n\n" + (ctx or "Kilavuz bulunamadi.")
                    loop.call_soon_threadsafe(queue.put_nowait, ("chunk", fallback))

                loop.call_soon_threadsafe(queue.put_nowait, ("done", round(time.perf_counter() - t_llm, 2)))

            threading.Thread(target=worker, daemon=True).start()

            while True:
                kind, val = await queue.get()
                if kind == "chunk":
                    yield json.dumps({"type": "chunk", "text": val}, ensure_ascii=False) + "\n"
                else:
                    yield json.dumps({"type": "done", "llm_s": val}, ensure_ascii=False) + "\n"
                    break

        return StreamingResponse(event_gen(), media_type="application/x-ndjson")

    app.include_router(router)
