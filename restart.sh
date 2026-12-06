#!/bin/zsh
cd ~/crypto-carry
echo "[stop]"
pkill -f 'live_collector.py' 2>/dev/null
pkill -f 'place_order_real.py' 2>/dev/null
sleep 2
pgrep -fl 'live_collector|place_order_real' && { echo "STILL RUNNING — abort"; exit 1; }
echo "[start]"
nohup caffeinate -i .venv/bin/python3 -u live_collector.py  >> logs/live.log 2>&1 & disown
nohup caffeinate -i .venv/bin/python3 -u place_order_real.py >> logs/place_order.log 2>&1 & disown
sleep 3
echo "[status]"
pgrep -fl 'live_collector.py'
pgrep -fl 'place_order_real.py'
