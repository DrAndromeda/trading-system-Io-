#!/bin/bash
# Simple watchdog for trading bots - run every 5 min from cron
cd /Users/andromeda/crypto-carry || exit 1

# Check and restart live_collector
if ! pgrep -f "live_collector.py" > /dev/null 2>&1; then
    echo "[$(date)] live_collector.py was DOWN, restarting" >> logs/watchdog.log
    nohup .venv/bin/python3 live_collector.py >> logs/live.log 2>&1 &
fi

# Check and restart place_order_real
if ! pgrep -f "place_order_real.py" > /dev/null 2>&1; then
    echo "[$(date)] place_order_real.py was DOWN, restarting" >> logs/watchdog.log
    nohup .venv/bin/python3 place_order_real.py >> logs/real.log 2>&1 &
fi

# Check and restart dashboard updater
if ! pgrep -f "real_dashboard.py" > /dev/null 2>&1; then
    echo "[$(date)] real_dashboard.py was DOWN, restarting" >> logs/watchdog.log
    nohup python3 real_dashboard.py >> logs/dashboard.log 2>&1 &
fi

# Check and restart HTTP server
if ! pgrep -f "http.server 3000" > /dev/null 2>&1; then
    echo "[$(date)] HTTP server was DOWN, restarting" >> logs/watchdog.log
    nohup python3 -m http.server 3000 --directory ~/crypto-carry/dashboard/ > /dev/null 2>&1 &
fi
