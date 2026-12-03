#!/usr/bin/env python3
import time, hmac, hashlib, requests
from pathlib import Path
from datetime import datetime, timezone

env = {}
for line in Path('.env.real').read_text().splitlines():
    if '=' in line and not line.strip().startswith('#'):
        k, v = line.split('=', 1)
        env[k.strip()] = v.strip().strip('"').strip("'")

BASE = "https://fapi.binance.com"
AK = env['BINANCE_REAL_API_KEY']
SK = env['BINANCE_REAL_SECRET_KEY']

def signed(method, path, params=None):
    params = dict(params or {})
    params["timestamp"] = int(time.time() * 1000)
    params.setdefault("recvWindow", 5000)
    q = "&".join(f"{k}={v}" for k, v in params.items())
    sig = hmac.new(SK.encode(), q.encode(), hashlib.sha256).hexdigest()
    return requests.request(method, f"{BASE}{path}?{q}&signature={sig}",
                            headers={"X-MBX-APIKEY": AK}, timeout=15)

SYMBOLS = ["BTCUSDT","ETHUSDT","XRPUSDT","BNBUSDT","LINKUSDT","SOLUSDT","DOGEUSDT","PAXGUSDT"]
start = int((time.time() - 90 * 86400) * 1000)

print("=== Сделки по символам (90 дней) ===")
total_buy = total_sell = 0
for sym in SYMBOLS:
    try:
        r = signed("GET", "/fapi/v1/userTrades", {"symbol": sym, "startTime": start, "limit": 1000})
        if r.status_code != 200:
            print(f"{sym:12} HTTP {r.status_code}: {r.text[:100]}")
            continue
        trades = r.json()
        if not trades:
            continue
        buys = sum(1 for t in trades if t['side'] == 'BUY')
        sells = sum(1 for t in trades if t['side'] == 'SELL')
        total_buy += buys
        total_sell += sells
        print(f"{sym:12} всего={len(trades):3}  BUY={buys:3}  SELL={sells:3}")
    except Exception as e:
        print(f"{sym:12} ошибка: {e}")

print(f"\nИтого: BUY={total_buy}  SELL={total_sell}")

print("\n=== Income (REALIZED_PNL / COMMISSION / FUNDING) ===")
try:
    r = signed("GET", "/fapi/v1/income", {"startTime": start, "limit": 1000})
    if r.status_code == 200:
        items = r.json()
        pnl = sum(float(i['income']) for i in items if i.get('incomeType') == 'REALIZED_PNL')
        comm = sum(float(i['income']) for i in items if i.get('incomeType') == 'COMMISSION')
        fund = sum(float(i['income']) for i in items if i.get('incomeType') == 'FUNDING_FEE')
        print(f"REALIZED_PNL: {pnl:+.4f} USDT")
        print(f"COMMISSION:   {comm:+.4f} USDT")
        print(f"FUNDING_FEE:  {fund:+.4f} USDT")
        print(f"ИТОГО:        {pnl + comm + fund:+.4f} USDT")
    else:
        print(f"HTTP {r.status_code}: {r.text[:200]}")
except Exception as e:
    print(f"ошибка: {e}")
