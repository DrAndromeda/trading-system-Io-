#!/bin/bash
cd /Users/andromeda/crypto-carry
source .venv/bin/activate
while true; do
  if ! pgrep -f carry_trader.py > /dev/null; then
    nohup python3 carry_trader.py >> logs/carry.log 2>&1 &
  fi
  if ! pgrep -f real_dashboard.py > /dev/null; then
    nohup python3 real_dashboard.py >> logs/real_dashboard.log 2>&1 &
  fi
  sleep 30
done
