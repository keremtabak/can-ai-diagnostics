#!/usr/bin/env bash
set -e
cleanup() {
    echo ""
    echo "[SISTEM] Kapatiliyor..."
    pkill -9 -f "renode" 2>/dev/null || true
    pkill -9 -f "edge_gateway/gateway.py" 2>/dev/null || true
    pkill -9 -f "web_cockpit.server" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

pkill -9 -f "renode" 2>/dev/null || true
pkill -9 -f "edge_gateway/gateway.py" 2>/dev/null || true
pkill -9 -f "web_cockpit.server" 2>/dev/null || true

echo "[1/3] Sanal STM32F4 (Renode) baslatiliyor..."
renode --disable-xwt --port 1234 firmware/run_node.resc > /tmp/renode.log 2>&1 &
sleep 4

echo "[2/3] Python Edge Gateway baslatiliyor..."
python3 edge_gateway/gateway.py > /tmp/gateway.log 2>&1 &
sleep 2

echo "[3/3] EV HV CAN-AI Pro Kokpit aciliyor (http://localhost:8501)..."
.venv/bin/uvicorn web_cockpit.server:app --host 0.0.0.0 --port 8501
