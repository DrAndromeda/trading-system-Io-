#!/bin/bash
# Crypto Trading Auto-Start
# Launches live_collector.py + place_order_real.py
set -e

cd /Users/andromeda/crypto-carry || exit 1

# Activate venv
source .venv/bin/activate 2>/dev/null || source /Library/Frameworks/Python.framework/Versions/3.13/bin/virtualenv .venv

# Kill any stale processes
pkill -f "live_collector.py" 2>/dev/null || true
pkill -f "place_order_real.py" 2>/dev/null || true
sleep 2

# Start signal generator
nohup python3 live_collector.py >> logs/live.log 2>&1 &
LIVE_PID=$!
echo "live_collector PID: $LIVE_PID"

# Wait for first signals (3 min), then start real placer
sleep 210

# Start order placer
nohup python3 place_order_real.py >> logs/real.log 2>&1 &
REAL_PID=$!
echo "place_order_real PID: $REAL_PID"

echo "Trading system started at $(date)" >> logs/autostart.log
