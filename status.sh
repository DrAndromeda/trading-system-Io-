#!/bin/zsh
cd ~/crypto-carry
date -u
echo "--- procs ---"
pgrep -fl 'live_collector.py'
pgrep -fl 'place_order_real.py'
echo "--- cycle ---"
python3 -c "import json;print(json.load(open('live_state.json')).get('cycle'))"
echo "--- tail ---"
tail -n 12 logs/live.log
echo "--- last CYCLE ERROR (any time) ---"
grep 'CYCLE ERROR' logs/live.log | tail -3
echo "--- CYCLE ERROR today ---"
grep "CYCLE ERROR" logs/live.log | grep "$(date -u +%H:)" | tail -3
