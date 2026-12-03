#!/usr/bin/env python3
"""Paper-трейдер: Cross-Sectional Momentum Hedge. v2.

Улучшения:
- Внутридневные TP/SL на каждой ноге (проверка каждые 15 мин).
- Закрытие только той ноги, которая достигла TP/SL.
- Ребаланс раз в 4 часа закрывает оставшиеся ноги.
- Комиссия 0.04% на вход и выход.
"""
import json, time, requests
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path("/Users/andromeda/crypto-carry")
LOG = ROOT / "logs" / "paper_momentum.jsonl"
STATE = ROOT / "logs" / "paper_momentum_state.json"

SYMBOLS = ["BTCUSDT", "ETHUSDT", "XRPUSDT", "BNBUSDT", "LINKUSDT", "SOLUSDT"]
LEG_NOTIONAL = 10.0
TP_PCT = 0.06
SL_PCT = 0.02
FEE_PCT = 0.0004
CHECK_SEC = 900
REBALANCE_SEC = 14400

def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)

def fetch_24h(symbol):
    r = requests.get(
        "https://fapi.binance.com/fapi/v1/ticker/24hr",
        params={"symbol": symbol},
        timeout=15,
    )
    r.raise_for_status()
    return r.json()

def fetch_price(symbol):
    r = requests.get(
        "https://fapi.binance.com/fapi/v1/ticker/price",
        params={"symbol": symbol},
        timeout=15,
    )
    r.raise_for_status()
    return float(r.json()["price"])

def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"positions": {}, "closed": [], "cycle": 0, "last_rebalance_ts": None}

def save_state(s):
    if len(s.get("closed", [])) > 500:
        s["closed"] = s["closed"][-500:]
    STATE.write_text(json.dumps(s, indent=2, default=str))

def append_log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec, default=str) + "\n")

def calc_pnl(pos, price):
    entry = pos["entry"]
    pnl_pct = (price - entry) / entry * 100
    if pos["side"] == "SHORT":
        pnl_pct = -pnl_pct
    return pnl_pct - FEE_PCT * 200

def check_exits(state):
    closed_any = False
    for sym, pos in list(state["positions"].items()):
        try:
            price = fetch_price(sym)
            pnl_net = calc_pnl(pos, price)
            log(f"CHECK {sym} {pos['side']} entry={pos['entry']:.4f} price={price:.4f} pnl={pnl_net:+.2f}%")
            hit_tp = pnl_net >= TP_PCT * 100
            hit_sl = pnl_net <= -SL_PCT * 100
            if hit_tp or hit_sl:
                rec = {**pos, "exit": price, "exit_ts": datetime.now(timezone.utc).isoformat(),
                       "pnl_pct": pnl_net, "reason": "TP" if hit_tp else "SL"}
                state["closed"].append(rec)
                append_log(rec)
                log(f"  {'✅' if hit_tp else '🛑'} {sym} {rec['reason']} {pnl_net:+.2f}%")
                del state["positions"][sym]
                closed_any = True
        except Exception as e:
            log(f"CHECK {sym} error: {e}")
    return closed_any

def rebalance(state):
    # 1. Закрыть все оставшиеся
    for sym, pos in list(state["positions"].items()):
        try:
            price = fetch_price(sym)
            pnl_net = calc_pnl(pos, price)
            rec = {**pos, "exit": price, "exit_ts": datetime.now(timezone.utc).isoformat(),
                   "pnl_pct": pnl_net, "reason": "REBALANCE"}
            state["closed"].append(rec)
            append_log(rec)
            log(f"CLOSE {sym} {pos['side']} pnl={pnl_net:+.2f}%")
            del state["positions"][sym]
        except Exception as e:
            log(f"Close {sym} error: {e}")

    # 2. Считаем momentum
    stats = []
    for sym in SYMBOLS:
        try:
            d = fetch_24h(sym)
            stats.append((sym, float(d["priceChangePercent"]), float(d["lastPrice"])))
        except Exception as e:
            log(f"Fetch {sym} error: {e}")

    if len(stats) < 4:
        log("Недостаточно данных для momentum")
        return

    stats.sort(key=lambda x: x[1], reverse=True)
    top2 = stats[:2]
    bot2 = stats[-2:]

    log("Momentum ranking:")
    for s in stats:
        log(f"  {s[0]:10} {s[1]:+6.2f}%")

    # 3. Открываем long top-2, short bot-2
    for sym, chg, price in top2:
        rec = {"symbol": sym, "side": "LONG", "entry": price,
               "entry_ts": datetime.now(timezone.utc).isoformat(),
               "notional": LEG_NOTIONAL,
               "tp": price * (1 + TP_PCT), "sl": price * (1 - SL_PCT)}
        state["positions"][sym] = rec
        append_log({**rec, "event": "OPEN_LONG"})
        log(f"📈 LONG {sym} @ {price:.4f}")

    for sym, chg, price in bot2:
        rec = {"symbol": sym, "side": "SHORT", "entry": price,
               "entry_ts": datetime.now(timezone.utc).isoformat(),
               "notional": LEG_NOTIONAL,
               "tp": price * (1 - TP_PCT), "sl": price * (1 + SL_PCT)}
        state["positions"][sym] = rec
        append_log({**rec, "event": "OPEN_SHORT"})
        log(f"📉 SHORT {sym} @ {price:.4f}")

    state["cycle"] = state.get("cycle", 0) + 1
    state["last_rebalance_ts"] = time.time()

def main():
    log("PAPER MOMENTUM v2 STARTED")
    state = load_state()
    log(f"Positions: {len(state['positions'])}")
    log(f"Closed: {len(state['closed'])}")
    log("=" * 60)

    last_rebalance = state.get("last_rebalance_ts") or 0
    if isinstance(last_rebalance, str):
        from datetime import datetime
        try:
            last_rebalance = datetime.fromisoformat(last_rebalance).timestamp()
        except:
            last_rebalance = 0
    log(f"Last rebalance: {last_rebalance}")
    while True:
        try:
            now = time.time()
            if now - last_rebalance >= REBALANCE_SEC or not state["positions"]:
                log("=== REBALANCE ===")
                rebalance(state)
                save_state(state)
                last_rebalance = now
            else:
                log("=== CHECK TP/SL ===")
                if check_exits(state):
                    save_state(state)
            log(f"Sleep {CHECK_SEC}s...")
            time.sleep(CHECK_SEC)
        except Exception as e:
            log(f"ERROR: {e}")
            time.sleep(60)

if __name__ == "__main__":
    main()
