"""Удаляет orphan-ордера + восстанавливает ETH/SOL закрытия в real_placed.json."""
import json, time, hmac, hashlib, requests
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlencode

ROOT = Path("/Users/andromeda/crypto-carry")
ENV = ROOT / ".env.real"
PLACED = ROOT / "logs" / "real_placed.json"
HISTORY = ROOT / "logs" / "history.jsonl"

_env = {}
for line in ENV.read_text().splitlines():
    if "=" in line:
        k, v = line.split("=", 1)
        _env[k.strip()] = v.strip()
AK = _env["BINANCE_REAL_API_KEY"]
SK = _env["BINANCE_REAL_SECRET_KEY"]
BASE = "https://fapi.binance.com"

def signed(method, path, params=None):
    params = params or {}
    params["timestamp"] = int(time.time()*1000)
    params["recvWindow"] = 5000
    q = urlencode(params)
    sig = hmac.new(SK.encode(), q.encode(), hashlib.sha256).hexdigest()
    url = BASE + path + "?" + q + "&signature=" + sig
    h = {"X-MBX-APIKEY": AK}
    if method == "GET": return requests.get(url, headers=h, timeout=10)
    if method == "DELETE": return requests.delete(url, headers=h, timeout=10)

# 1. Удаляем orphan-ордера (символ не в открытых позициях)
r = signed("GET", "/fapi/v2/positionRisk")
open_syms = {p["symbol"] for p in r.json() if abs(float(p["positionAmt"])) > 0}
print(f"Открыто позиций: {open_syms}")

r = signed("GET", "/fapi/v1/openAlgoOrders")
for o in r.json():
    sym = o["symbol"]
    if sym not in open_syms:
        r2 = signed("DELETE", "/fapi/v1/algoOrder", {"algoId": o["algoId"]})
        print(f"  ORPHAN отменён: {sym} {o['orderType']} → {r2.status_code}")
        time.sleep(0.3)

# 2. Восстанавливаем ETH и SOL в real_placed.json
placed = json.loads(PLACED.read_text())

# ETH: закрылся на $2703.60, PnL -$0.4252
# SOL: закрылся на $116.08, PnL -$0.3726
fixes = {
    "ETHUSDT": {"exit": 2703.60, "pnl": -0.4252},
    "SOLUSDT": {"exit": 116.08, "pnl": -0.3726},
}

for key, rec in placed.items():
    sym = rec.get("symbol")
    if sym in fixes and not rec.get("closed"):
        fix = fixes[sym]
        rec["closed"] = True
        rec["closed_ts"] = datetime.now(timezone.utc).isoformat()
        rec["exit_price"] = fix["exit"]
        rec["pnl_usd"] = fix["pnl"]
        # В history
        with HISTORY.open("a") as f:
            hist = {"action": "CLOSE", "ts": rec["closed_ts"],
                    "symbol": sym, "entry": rec.get("entry"),
                    "exit": fix["exit"], "pnl_usd": fix["pnl"],
                    "reason": "STOP", "source": "manual_recovery"}
            f.write(json.dumps(hist, default=str) + "\n")
        print(f"  Восстановлен: {sym} закрыт @ ${fix['exit']} PnL=${fix['pnl']}")

PLACED.write_text(json.dumps(placed, indent=2, default=str))

# 3. Итоговый статус
print("\n=== ВСЕ ЗАКРЫТЫЕ В PLACED ===")
total = 0
for key, rec in placed.items():
    if rec.get("closed"):
        sym = rec.get("symbol","?")
        pnl = rec.get("pnl_usd", 0) or 0
        total += pnl
        print(f"  {sym:10} pnl=${pnl:+.4f}")
print(f"\nИТОГО P&L: ${total:+.4f}")

# 4. Удаляем LINK артефакт (entry=0)
print("\n=== Удаление LINK артефакта ===")
to_remove = [k for k,v in placed.items() if v.get("symbol")=="LINKUSDT" and v.get("entry")==0]
for k in to_remove:
    del placed[k]
    print(f"  Удалён: {k}")
PLACED.write_text(json.dumps(placed, indent=2, default=str))
