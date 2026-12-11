from pathlib import Path
import time, hmac, hashlib, requests
from urllib.parse import urlencode
from decimal import Decimal, ROUND_DOWN

ROOT = Path("/Users/andromeda/crypto-carry")
env = {}
for line in (ROOT / ".env.real").read_text().splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line: continue
    k, v = line.split("=", 1)
    env[k.strip()] = v.strip().strip('"').strip("'")
ak, sk = env["BINANCE_REAL_API_KEY"], env["BINANCE_REAL_SECRET_KEY"]
BASE = "https://fapi.binance.com"

def signed(method, path, params=None):
    p = dict(params or {})
    p["timestamp"] = int(time.time() * 1000)
    p["recvWindow"] = 5000
    q = urlencode(p)
    sig = hmac.new(sk.encode(), q.encode(), hashlib.sha256).hexdigest()
    r = requests.request(method, f"{BASE}{path}?{q}&signature={sig}",
                         headers={"X-MBX-APIKEY": ak}, timeout=10)
    if not r.ok:
        print("ERR", r.status_code, r.text); r.raise_for_status()
    return r.json() if r.text else {}

info = requests.get(f"{BASE}/fapi/v1/exchangeInfo", timeout=10).json()
step, tick = {}, {}
for s in info["symbols"]:
    for f in s["filters"]:
        if f["filterType"] == "LOT_SIZE":
            step[s["symbol"]] = f["stepSize"]
        if f["filterType"] == "PRICE_FILTER":
            tick[s["symbol"]] = f["tickSize"]

def q_price(sym, p):
    return str(Decimal(str(p)).quantize(Decimal(tick[sym]), rounding=ROUND_DOWN))
def q_qty(sym, q):
    return str(Decimal(str(q)).quantize(Decimal(step[sym]), rounding=ROUND_DOWN))

SL_PCT = 0.02
TP_PCT = 0.025

pos = signed("GET", "/fapi/v2/positionRisk")
live = [p for p in pos if float(p["positionAmt"]) != 0]
if not live:
    print("Нет открытых позиций — нечего защищать"); raise SystemExit

# проверяем существующие АЛГО-ордера, а не обычные
existing = signed("GET", "/fapi/v1/openAlgoOrders")
have = {(o["symbol"], o["orderType"], o["side"]) for o in existing}
print("existing algo orders:", have)

for p in live:
    sym = p["symbol"]
    amt = float(p["positionAmt"])
    entry = float(p["entryPrice"])
    if amt < 0:
        print(f"{sym} SHORT — пропуск"); continue
    qty = q_qty(sym, abs(amt))
    sl = q_price(sym, entry * (1 - SL_PCT))
    tp = q_price(sym, entry * (1 + TP_PCT))
    print(f"\n{sym} LONG amt={qty} entry={entry} -> SL={sl} TP={tp}")
    for label, typ, px in [("SL","STOP_MARKET",sl), ("TP","TAKE_PROFIT_MARKET",tp)]:
        key = (sym, typ, "SELL")
        if key in have:
            print(f"  {label} уже есть — пропуск"); continue
        params = {
            "algoType": "CONDITIONAL",
            "symbol": sym, "side": "SELL", "type": typ,
            "quantity": qty, "triggerPrice": px,
            "reduceOnly": "true", "workingType": "MARK_PRICE",
            "timeInForce": "GTC",
        }
        try:
            r = signed("POST", "/fapi/v1/algoOrder", params)
            print(f"  OK {label} {typ} @ {px} qty={qty} algoId={r.get('algoId')}")
        except Exception as e:
            print(f"  FAIL {label}: {e}")
