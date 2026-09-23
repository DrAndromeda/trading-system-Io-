#!/bin/bash
cd /Users/andromeda/crypto-carry
source .venv/bin/activate
while true; do
  if ! pgrep -f live_collector.py > /dev/null; then
    nohup python3 live_collector.py >> logs/live.log 2>&1 &
  fi
  if ! pgrep -f place_order_real.py > /dev/null; then
    nohup python3 place_order_real.py >> logs/real.log 2>&1 &
  fi
  if ! pgrep -f real_dashboard.py > /dev/null; then
    nohup python3 real_dashboard.py >> logs/real_dashboard.log 2>&1 &
  fi
  sleep 30
done
