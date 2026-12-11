#!/usr/bin/env python3
"""Paper-трейдер: Bollinger Bands Mean Reversion на BTC 1H. v2.

Улучшения:
- Cooldown после SL (30 минут не входить).
- Логирование unrealized PnL каждые 5 минут.
- Учёт комиссии 0.04% на вход и выход.
- Запись в logs/paper_bb.jsonl.
"""
import json, time, requests
from pathlib import Path
from datetime import datetime, timezone, timedelta

ROOT = Path("/Users/andromeda/crypto-carry")
LOG = ROOT / "logs" / "paper_bb.jsonl"
STATE = ROOT / "logs" / "paper_bb_state.json"

SYMBOL = "BTCUSDT"
TF = "1h"
BB_PERIOD = 200
BB_STD = 1.0
TP_PCT = 0.06
SL_PCT = 0.02
FEE_PCT = 0.0004
POLL_SEC = 300
COOLDOWN_MIN = 30

def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)

def fetch_klines(symbol, interval, limit=250):
    r = requests.get(
        "https://fapi.binance.com/fapi/v1/klines",
        params={"symbol": symbol, "interval": interval, "limit": limit},
        timeout=15,
    )
    r.raise_for_status()
    return r.json()

def compute_bb(closes, period, std_mult):
    if len(closes) < period:
        return None, None, None
    window = closes[-period:]
    sma = sum(window) / period
    var = sum((x - sma) ** 2 for x in window) / period
    std = var ** 0.5
    return sma - std_mult * std, sma, sma + std_mult * std

def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"open": None, "closed": [], "cycle": 0, "last_sl_ts": None}

def save_state(s):
    if len(s.get("closed", [])) > 500:
        s["closed"] = s["closed"][-500:]
    STATE.write_text(json.dumps(s, indent=2, default=str))

def append_log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec, default=str) + "\n")

def in_cooldown(state):
    last_sl = state.get("last_sl_ts")
    if not last_sl:
        return False
    try:
        last = datetime.fromisoformat(last_sl)
        now = datetime.now(timezone.utc)
        return (now - last) < timedelta(minutes=COOLDOWN_MIN)
    except:
        return False

def main():
    log("PAPER BB v2 STARTED")
    state = load_state()
    log(f"Open: {state['open']}")
    log(f"Closed: {len(state['closed'])}")
    log(f"Cooldown: {COOLDOWN_MIN}min")
    log("=" * 60)

    while True:
        try:
            klines = fetch_klines(SYMBOL, TF, BB_PERIOD + 10)
            closes = [float(k[4]) for k in klines]
            price = closes[-1]
            lower, mid, upper = compute_bb(closes, BB_PERIOD, BB_STD)
            if lower is None:
                log("Недостаточно данных для BB")
                time.sleep(POLL_SEC)
                continue

            state["cycle"] = state.get("cycle", 0) + 1

            if state["open"]:
                entry = state["open"]["entry"]
                tp = entry * (1 + TP_PCT)
                sl = entry * (1 - SL_PCT)
                pnl_pct = (price - entry) / entry * 100
                pnl_net = pnl_pct - FEE_PCT * 200
                log(f"OPEN LONG entry={entry:.2f} price={price:.2f} pnl={pnl_pct:+.2f}% (net {pnl_net:+.2f}%) | TP={tp:.2f} SL={sl:.2f}")

                if price >= tp:
                    rec = {**state["open"], "exit": price, "exit_ts": datetime.now(timezone.utc).isoformat(),
                           "pnl_pct": pnl_net, "reason": "TP"}
                    state["closed"].append(rec)
                    append_log(rec)
                    log(f"✅ TP hit: +{pnl_net:.2f}%")
                    state["open"] = None
                elif price <= sl:
                    rec = {**state["open"], "exit": price, "exit_ts": datetime.now(timezone.utc).isoformat(),
                           "pnl_pct": pnl_net, "reason": "SL"}
                    state["closed"].append(rec)
                    append_log(rec)
                    log(f"🛑 SL hit: {pnl_net:.2f}%")
                    state["open"] = None
                    state["last_sl_ts"] = datetime.now(timezone.utc).isoformat()
                else:
                    log("Ждём...")
            else:
                log(f"BB: lower={lower:.2f} mid={mid:.2f} upper={upper:.2f} price={price:.2f}")
                if in_cooldown(state):
                    log(f"Cooldown после SL — ждём {COOLDOWN_MIN}мин")
                elif price < lower:
                    rec = {"symbol": SYMBOL, "side": "LONG", "entry": price,
                           "entry_ts": datetime.now(timezone.utc).isoformat(),
                           "tp": price * (1 + TP_PCT), "sl": price * (1 - SL_PCT)}
                    state["open"] = rec
                    append_log({**rec, "event": "OPEN"})
                    log(f"📈 VIRTUAL LONG @ {price:.2f} | TP={rec['tp']:.2f} SL={rec['sl']:.2f}")
                else:
                    log("Цена не у нижней BB — ждём")

            save_state(state)
            time.sleep(POLL_SEC)
        except Exception as e:
            log(f"ERROR: {e}")
            time.sleep(60)

if __name__ == "__main__":
    main()
