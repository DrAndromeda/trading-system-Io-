#!/bin/bash
cd /Users/andromeda/crypto-carry
pkill -f run_all.sh 2>/dev/null
sleep 1
nohup ./run_all.sh >> logs/watchdog.log 2>&1 &
echo "Watchdog started: $!"
