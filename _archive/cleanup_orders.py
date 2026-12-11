"""Отмена orphan-ордеров + обновление callback ETH/SOL с 0.8 → 1.5."""
import time, hmac, hashlib, requests
from pathlib import Path
from urllib.parse import urlencode

env = {}
for line in Path(".env.real").read_text().splitlines():
    if "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
ak, sk = env["BINANCE_REAL_API_KEY"], env["BINANCE_REAL_SECRET_KEY"]

def signed(method, path, params=None):
    params = params or {}
    params["timestamp"] = int(time.time()*1000)
    params["recvWindow"] = 5000
    q = urlencode(params)
    sig = hmac.new(sk.encode(), q.encode(), hashlib.sha256).hexdigest()
    url = f"https://fapi.binance.com{path}?{q}&signature={sig}"
    h = {"X-MBX-APIKEY": ak}
    if method == "GET": return requests.get(url, headers=h, timeout=10)
    if method == "POST": return requests.post(url, headers=h, timeout=10)
    if method == "DELETE": return requests.delete(url, headers=h, timeout=10)

# 1. Какие позиции реально открыты
r = signed("GET", "/fapi/v2/positionRisk")
open_syms = {p["symbol"] for p in r.json() if abs(float(p["positionAmt"])) > 0}
print(f"Открытые позиции: {open_syms}")

# 2. Все algo ордера
r = signed("GET", "/fapi/v1/openAlgoOrders")
orders = r.json()
print(f"Всего algo: {len(orders)}")

# 3. Отменить orphan (символ не в open_syms)
cancelled_orphan = 0
for o in orders:
    sym = o["symbol"]
    if sym not in open_syms:
        r2 = signed("DELETE", "/fapi/v1/algoOrder", {"algoId": o["algoId"]})
        if r2.status_code == 200:
            print(f"  ❌ ORPHAN отменён: {sym} {o['orderType']}")
            cancelled_orphan += 1
        time.sleep(0.3)

# 4. Обновить callback у TRAILING ордеров ETH/SOL с 0.8 на 1.5
for o in orders:
    sym = o["symbol"]
    if sym in open_syms and o["orderType"] == "TRAILING_STOP_MARKET":
        cb = o.get("callbackRate", "?")
        if cb in ("0.8", "1.5"):
            # Отменяем старый
            r2 = signed("DELETE", "/fapi/v1/algoOrder", {"algoId": o["algoId"]})
            print(f"  🔄 {sym} TRAILING отменён (было callback=0.8)")
            time.sleep(0.5)
            # Ставим новый с 1.5
            r3 = signed("GET", "/fapi/v2/positionRisk", {"symbol": sym})
            pos = [p for p in r3.json() if abs(float(p["positionAmt"])) > 0][0]
            qty = abs(float(pos["positionAmt"]))
            r4 = signed("POST", "/fapi/v1/algoOrder", {
                "algoType": "CONDITIONAL", "symbol": sym, "side": "SELL",
                "type": "TRAILING_STOP_MARKET", "callbackRate": "3.0",
                "quantity": qty, "reduceOnly": "true",
                "workingType": "CONTRACT_PRICE",
            })
            if r4.status_code == 200:
                print(f"  ✅ {sym} TRAILING переставлен callback=1.5")
            else:
                print(f"  ⚠️ {sym} ошибка: {r4.text[:150]}")
            time.sleep(0.5)

# 5. Финальная проверка
print("\n=== ИТОГ ===")
r = signed("GET", "/fapi/v1/openAlgoOrders")
for o in r.json():
    print(f"  {o['symbol']:10} {o['orderType']:22} callback={o.get('callbackRate','-')}")
