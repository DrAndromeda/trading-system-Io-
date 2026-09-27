#!/usr/bin/env python3
"""Инструмент для просмотра и очистки algo-ордеров Binance Futures.

Использование:
    python3 algo_tools.py list              # показать все open algo orders
    python3 algo_tools.py positions         # показать открытые позиции
    python3 algo_tools.py clean --dry-run   # показать, что будет отменено
    python3 algo_tools.py clean             # реально отменить stale ордера
"""
import sys
import time
import hmac
import hashlib
import requests
from pathlib import Path

BASE = "https://fapi.binance.com"
ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env.real"


def load_env():
    env = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


ENV = load_env()
API_KEY = ENV["BINANCE_REAL_API_KEY"]
SECRET = ENV["BINANCE_REAL_SECRET_KEY"]


def signed(method, path, params=None):
    params = dict(params or {})
    params["timestamp"] = int(time.time() * 1000)
    params.setdefault("recvWindow", 5000)
    query = "&".join(f"{k}={v}" for k, v in params.items())
    sig = hmac.new(SECRET.encode(), query.encode(), hashlib.sha256).hexdigest()
    headers = {"X-MBX-APIKEY": API_KEY}
    url = f"{BASE}{path}?{query}&signature={sig}"
    return requests.request(method, url, headers=headers, timeout=15)


def get_open_positions():
    r = signed("GET", "/fapi/v2/positionRisk")
    r.raise_for_status()
    out = {}
    for p in r.json():
        amt = float(p["positionAmt"])
        if amt != 0:
            out[p["symbol"]] = {
                "symbol": p["symbol"],
                "amount": amt,
                "entry": float(p["entryPrice"]),
                "mark": float(p["markPrice"]),
                "upnl": float(p["unRealizedProfit"]),
            }
    return out


def get_open_algo_orders():
    r = signed("GET", "/fapi/v1/openAlgoOrders")
    r.raise_for_status()
    return r.json()


def cmd_list():
    orders = get_open_algo_orders()
    print(f"Всего open algo orders: {len(orders)}\n")
    for o in orders:
        print(
            f"  {o['symbol']:12} algoId={o['algoId']:<14} "
            f"orderType={o.get('orderType','?'):<22} "
            f"side={o.get('side','?'):<5} "
            f"trigger={o.get('triggerPrice','-'):<14} "
            f"qty={o.get('quantity','-')}"
        )


def cmd_positions():
    pos = get_open_positions()
    if not pos:
        print("Открытых позиций нет.")
        return
    print(f"Открытых позиций: {len(pos)}\n")
    for sym, p in pos.items():
        print(f"  {sym:12} amt={p['amount']:<12} entry={p['entry']:<12} mark={p['mark']:<12} uPnL={p['upnl']:+.4f}")


def cmd_clean(dry_run=False):
    positions = get_open_positions()
    active_symbols = set(positions.keys())
    orders = get_open_algo_orders()

    stale = [o for o in orders if o["symbol"] not in active_symbols]

    print(f"Открытых позиций: {len(positions)} -> {sorted(active_symbols)}")
    print(f"Всего algo orders: {len(orders)}")
    print(f"Stale (нет позиции): {len(stale)}\n")

    if not stale:
        print("Нечего чистить.")
        return

    for o in stale:
        line = (
            f"  {o['symbol']:12} algoId={o['algoId']} "
            f"type={o.get('orderType','?')} trigger={o.get('triggerPrice','-')} qty={o.get('quantity','-')}"
        )
        if dry_run:
            print(f"[DRY-RUN] {line}")
            continue

        r = signed("DELETE", "/fapi/v1/algoOrder", {"algoId": o["algoId"]})
        print(f"[CANCEL {r.status_code}] {line}  -> {r.text[:120]}")

    if dry_run:
        print("\nDRY-RUN: ничего не отменено. Запусти без --dry-run, чтобы реально отменить.")


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd = args[0]
    if cmd == "list":
        cmd_list()
    elif cmd == "positions":
        cmd_positions()
    elif cmd == "clean":
        dry = "--dry-run" in args
        cmd_clean(dry_run=dry)
    else:
        print(f"Неизвестная команда: {cmd}")
        print(__doc__)


if __name__ == "__main__":
    main()
