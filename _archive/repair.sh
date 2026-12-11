set -uo pipefail
cd "$HOME/crypto-carry" || exit 1
STAMP=$(date +%s); DRY_RUN=${DRY_RUN:-1}; SNAP=".snap/$STAMP"
mkdir -p "$SNAP" logs; export STAMP DRY_RUN SNAP
say(){ printf '\n== %s ==\n' "$*"; }

say "0. deps + stop + snapshot"
.venv/bin/python -c "import ccxt" 2>/dev/null || .venv/bin/pip install -q ccxt
pkill -f place_order_real.py 2>/dev/null || true; sleep 1
pgrep -fl place_order_real.py && { echo "still running"; exit 1; } || echo "bot stopped"
cp -a live_state.json real_dashboard.py place_order_real.py "$SNAP/" 2>/dev/null || true
cp -a logs "$SNAP/logs" 2>/dev/null || true

say "1. env"
set -a; [ -f .env ] && . ./.env; set +a
: "${BINANCE_API_KEY:?BINANCE_API_KEY missing}"; : "${BINANCE_API_SECRET:?BINANCE_API_SECRET missing}"

say "2. exchange truth"
.venv/bin/python - <<'PY'
import os, json
import ccxt
ex=ccxt.binance({'apiKey':os.environ['BINANCE_API_KEY'],'secret':os.environ['BINANCE_API_SECRET'],
                 'enableRateLimit':True,'options':{'defaultType':'future'}})
pos=[p for p in ex.fetch_positions() if float(p.get('contracts') or 0)!=0]
orders=ex.fetch_open_orders()
out={'positions':[{'symbol':p['symbol'],'side':p['side'],'contracts':p['contracts'],
     'notional':p.get('notional'),'entry':p.get('entryPrice'),'mark':p.get('markPrice')} for p in pos],
     'orders':[{'id':o['id'],'symbol':o['symbol'],'type':o['type'],'side':o['side'],
     'amount':o.get('amount'),'stopPrice':o.get('stopPrice'),'reduceOnly':o.get('reduceOnly')} for o in orders]}
json.dump(out, open(f"{os.environ['SNAP']}/exchange.json",'w'), indent=2)
print("POSITIONS",[(p['symbol'],p['side']) for p in out['positions']]); print("ORDERS",len(out['orders']))
PY

say "3. orphan-order cleanup"
.venv/bin/python - <<'PY'
import os, json, sys
snap=os.environ['SNAP']; dry=os.environ['DRY_RUN']!='0'
d=json.load(open(f"{snap}/exchange.json")); held={p['symbol'] for p in d['positions']}
orph=[o for o in d['orders'] if o['symbol'] not in held]
for o in orph: print("ORPHAN:",o['symbol'],o['type'],o['side'],o.get('stopPrice'))
if dry or not orph: print("DRY_RUN or none"); sys.exit(0)
import ccxt
ex=ccxt.binance({'apiKey':os.environ['BINANCE_API_KEY'],'secret':os.environ['BINANCE_API_SECRET'],
                 'enableRateLimit':True,'options':{'defaultType':'future'}})
for o in orph:
    try: ex.cancel_order(o['id'],o['symbol']); print("cancelled",o['symbol'],o['id'])
    except Exception as e: print("fail",o['id'],e)
PY

say "4. duplicate protective orders"
.venv/bin/python - <<'PY'
import os, json, sys
from collections import defaultdict
snap=os.environ['SNAP']; dry=os.environ['DRY_RUN']!='0'
d=json.load(open(f"{snap}/exchange.json"))
PROT={'STOP_MARKET','TAKE_PROFIT_MARKET','STOP','TAKE_PROFIT','TRAILING_STOP_MARKET'}
by=defaultdict(list)
for o in d['orders']:
    if o['type'] in PROT: by[(o['symbol'],o['type'],o['side'])].append(o)
dups={k:v for k,v in by.items() if len(v)>1}
for k,v in dups.items(): print("DUP",k,[x['id'] for x in v])
if dry or not dups: print("DRY_RUN or none"); sys.exit(0)
import ccxt
ex=ccxt.binance({'apiKey':os.environ['BINANCE_API_KEY'],'secret':os.environ['BINANCE_API_SECRET'],
                 'enableRateLimit':True,'options':{'defaultType':'future'}})
for k,v in dups.items():
    for o in v[:-1]:
        try: ex.cancel_order(o['id'],o['symbol']); print("cancelled",o['id'])
        except Exception as e: print("fail",o['id'],e)
PY

say "5. rebuild live_state.json"
.venv/bin/python - <<'PY'
import os, json, time
d=json.load(open(f"{os.environ['SNAP']}/exchange.json"))
json.dump({'positions':d['positions'],'protective':d['orders'],'synced_at':time.time(),
           'source':'exchange'}, open('live_state.json.tmp','w'), indent=2)
os.replace('live_state.json.tmp','live_state.json'); print("rebuilt",len(d['positions']),"positions")
PY

say "6. git hygiene"
if [ -d .git ]; then
  git add -A; git -c user.email=bot@local -c user.name=bot commit -m "repair snapshot $STAMP" || true
  if [ "$DRY_RUN" = "0" ]; then
    mkdir -p research/archive; shopt -s nullglob
    mv -v *.bak *.bak.* research/archive/ 2>/dev/null || true
    mv -v fix_*.py research/ 2>/dev/null || true
    git add -A; git -c user.email=bot@local -c user.name=bot commit -m "archive bak/fix ($STAMP)" || true
  else echo "DRY_RUN: would archive *.bak* and fix_*.py"; fi
else
  git init -q; git add -A; git -c user.email=bot@local -c user.name=bot commit -qm "snapshot $STAMP" || true
fi

say "7. restart"
[ "$DRY_RUN" = "0" ] || { echo "DRY_RUN: skip restart"; exit 0; }
mv -f logs/real.err "logs/real.err.$STAMP" 2>/dev/null || true
nohup .venv/bin/python -u place_order_real.py >> logs/real.log 2> logs/real.err &
echo $! > logs/real.pid; sleep 3
kill -0 "$(cat logs/real.pid)" 2>/dev/null && echo "bot PID $(cat logs/real.pid) OK" \
  || { echo "BOT DIED"; tail -40 logs/real.err; exit 1; }

say "8. watchdog"
PLIST="$HOME/Library/LaunchAgents/com.andromeda.crypto-carry.plist"
cat > "$PLIST" <<EOF
<?xml version="1.0"?><plist version="1.0"><dict>
<key>Label</key><string>com.andromeda.crypto-carry</string>
<key>ProgramArguments</key><array><string>$HOME/crypto-carry/.venv/bin/python</string>
<string>-u</string><string>$HOME/crypto-carry/place_order_real.py</string></array>
<key>WorkingDirectory</key><string>$HOME/crypto-carry</string>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
<key>StandardOutPath</key><string>$HOME/crypto-carry/logs/real.log</string>
<key>StandardErrorPath</key><string>$HOME/crypto-carry/logs/real.err</string>
</dict></plist>
EOF
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
launchctl list | grep crypto-carry && echo "watchdog OK" || echo "watchdog FAIL"
