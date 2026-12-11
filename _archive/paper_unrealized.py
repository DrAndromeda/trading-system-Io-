#!/usr/bin/env python3
"""Показывает unrealized PnL для открытых paper-позиций."""
import json, requests
from pathlib import Path

ROOT = Path("/Users/andromeda/crypto-carry")
FILES = {
    "BB": ROOT / "logs" / "paper_bb_state.json",
    "MOMENTUM": ROOT / "logs" / "paper_momentum_state.json",
}

def get_price(sym):
    r = requests.get("https://fapi.binance.com/fapi/v1/ticker/price", params={"symbol": sym}, timeout=10)
    return float(r.json()["price"])

for name, path in FILES.items():
    if not path.exists():
        print(f"\n=== {name} ===\nstate нет")
        continue
    s = json.loads(path.read_text())
    print(f"\n=== {name} ===")
    if s.get("open"):
        pos = s["open"]
        price = get_price(pos["symbol"])
        pnl = (price - pos["entry"]) / pos["entry"] * 100
        print(f"  {pos['symbol']:10} LONG  entry={pos['entry']:.4f} price={price:.4f} unrealized={pnl:+.2f}%")
    for sym, pos in s.get("positions", {}).items():
        try:
            price = get_price(sym)
            pnl = (price - pos["entry"]) / pos["entry"] * 100
            if pos["side"] == "SHORT":
                pnl = -pnl
            print(f"  {sym:10} {pos['side']:5} entry={pos['entry']:.4f} price={price:.4f} unrealized={pnl:+.2f}%")
        except Exception as e:
            print(f"  {sym}: {e}")
