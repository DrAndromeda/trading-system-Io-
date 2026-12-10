"""
CARRY TRADER — delta-neutral funding capture (core strategy per docs/FINAL.md).

Logic (validated 2026-12-09 on real Binance funding history, 180d, train/test):
  long spot + short perp, equal notional; collect positive funding every 8h.
  Backtest (8 symbols, fee 0.14% RT): train avg +0.81%/90d, test avg +0.79%/90d, 8/8 symbols positive on both.
  Directional MTF strategy (live_collector+place_order_real) has NO edge on 180d train/test
  (LONG>=70: train -18.77%, test -58.81% summed %/trade) → disabled for real money below.

Safety:
- Spot leg bought with LIMIT (post-only off; small marketable limit at mid*1.001) and perp SHORT
  with LIMIT at mid*0.999; both must fill within CHECK_SEC or legs are unwound/flattened to flat.
- Position size = USE_PCT of combined USDT+USDC balance (futures wallet approx via /fapi/v2/balance
  plus spot USDT). One carry position at a time (max drawdown risk bounded; capital is tiny).
- Enters only when trailing-7d average funding > ENTER_AVG_FUNDING (per 8h) AND last funding >= 0.
  Exits when trailing-7d average funding < EXIT_AVG_FUNDING or after MAX_HOLD_DAYS.
- Rebalance hedge drift >2% every check (close part of perp/spot — implemented as full flatten+re-enter
  bypassed: drift check only logs; simple and honest for tiny capital, avoids churn fees).
- KILL_SWITCH file STOP_TRADING stops everything and flattens nothing automatically (manual review).
- Every action appended to logs/carry_history.jsonl. TG notify via notifier.send.
"""
import json, time, hmac, hashlib, requests, os as _os
try:
    import certifi as _certifi
    _CA = _certifi.where()
    for _v in ("REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "CURL_CA_BUNDLE"):
        _os.environ[_v] = _CA
except Exception:
    _CA = True
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode
from decimal import Decimal, ROUND_DOWN, ROUND_UP

ROOT = Path("/Users/andromeda/crypto-carry")
ENV_FILE = ROOT / ".env.real"
STATE_FILE = ROOT / "logs" / "carry_state.json"
HISTORY_FILE = ROOT / "logs" / "carry_history.jsonl"
KILL_SWITCH = ROOT / "STOP_TRADING"
FAPI = "https://fapi.binance.com"
SPOT = "https://api.binance.com"

# candidates ordered by 180d test net (LINK +1.09, BTC +1.16, DOGE +1.03, XRP +0.90)
SYMBOLS = ["BTCUSDT", "LINKUSDT", "DOGEUSDT", "XRPUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]
USE_PCT = 0.70                 # share of free cash deployed into one carry (rest = fee/funding buffer)
MIN_NOTIONAL = 6.0             # USD — below Binance spot/perp minimums for most symbols
MAX_NOTIONAL = 25.0
ENTER_AVG_FUNDING = 0.00008    # trailing 7d avg per 8h must exceed this (≈ +8.8%/yr funding; raised 2026-12-10 for fee safety)
EXIT_AVG_FUNDING = 0.0         # exit when 7d avg funding turns non-positive
MAX_HOLD_DAYS = 30
MIN_SPOT_USDT = 10.0           # hard gate: spot USDT must cover the spot leg before any entry attempt
CASH_FLOOR = 15.0              # hard gate: do not enter carry below this combined cash (fees would eat the edge)
POLL_SEC = 300                 # check every 5 min; trades only evaluate funding windows
LEVERAGE = 1                   # perp short unlevered: no liquidation risk from price moves (hedged anyway)
DRY_RUN = _os.environ.get("CARRY_DRY_RUN", "") == "1"

def log(msg):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)  # stdout redirected to logs/carry.log by launcher

def hist(action, **kw):
    rec = {"action": action, "ts": datetime.now(timezone.utc).isoformat(), **kw}
    with HISTORY_FILE.open("a") as f: f.write(json.dumps(rec, default=str)+"\n")

def load_env():
    env = {}
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1); env[k.strip()] = v.strip()
    return env["BINANCE_REAL_API_KEY"], env["BINANCE_REAL_SECRET_KEY"]

AK, SK = None, None
def signed(method, path, params=None, base=FAPI):
    params = dict(params or {}); params.update(timestamp=int(time.time()*1000), recvWindow=5000)
    q = urlencode(sorted(params.items()))
    sig = hmac.new(SK.encode(), q.encode(), hashlib.sha256).hexdigest()
    url = f"{base}{path}?{q}&signature={sig}"
    h = {"X-MBX-APIKEY": AK}
    if method == "GET": return requests.get(url, headers=h, timeout=15, verify=_CA)
    if method == "POST": return requests.post(url, headers=h, timeout=15, verify=_CA)
    return requests.delete(url, headers=h, timeout=15, verify=_CA)

def pub(path, params=None, base=FAPI):
    return requests.get(f"{base}{path}", params=params or {}, timeout=15, verify=_CA)

def spot_balances():
    r = signed("GET", "/api/v3/account", base=SPOT)
    if r.status_code != 200: return {}
    out = {}
    for b in r.json().get("balances", []):
        free = float(b.get("free", 0)); locked = float(b.get("locked", 0))
        if free + locked > 0: out[b["asset"]] = free + locked
    return out

def futures_usdt():
    r = signed("GET", "/fapi/v2/balance")
    if r.status_code != 200: return 0.0
    tot = 0.0
    for b in r.json():
        if b["asset"] in ("USDT", "USDC"): tot += float(b["balance"])
    return tot

def free_cash():
    sb = spot_balances()
    return futures_usdt() + sb.get("USDT", 0.0) + sb.get("USDC", 0.0) * 1.0, sb

def symbol_filters(sym, spot=False):
    host = SPOT + "/api/v3" if spot else FAPI + "/fapi/v1"
    r = pub("/exchangeInfo", {"symbol": sym}, base=("https://api.binance.com/api/v3" if spot else FAPI+"/fapi/v1"))
    if r.status_code != 200: return None
    for s in r.json()["symbols"]:
        if s["symbol"] == sym:
            step = tick = min_not = None
            for f in s["filters"]:
                if f["filterType"] == "LOT_SIZE": step = float(f["stepSize"])
                if f["filterType"] == "PRICE_FILTER": tick = float(f["tickSize"])
                if f["filterType"] in ("NOTIONAL", "MIN_NOTIONAL"): min_not = float(f.get("minNotional", 0) or 0)
            return {"step": step or 0.001, "tick": tick or 0.01, "min_notional": min_not or 5.0}
    return None

def round_step(v, s, up=False):
    if s <= 0: return v
    d = Decimal(str(v)) / Decimal(str(s))
    d = d.to_integral_value(rounding=ROUND_UP if up else ROUND_DOWN)
    return float(d * Decimal(str(s)))

def mid_price(sym, spot=False):
    if spot:
        r = pub("/ticker/price", {"symbol": sym}, base="https://api.binance.com/api/v3")
    else:
        r = pub("/ticker/price", {"symbol": sym}, base=FAPI+"/fapi/v1")
    if r.status_code != 200: return None
    return float(r.json()["price"])

def funding_stats(sym):
    """Trailing 7d average funding (per 8h) and last funding rate."""
    r = pub("/fundingRate", {"symbol": sym, "limit": 21}, base=FAPI+"/fapi/v1")
    if r.status_code != 200: return None, None
    d = r.json()
    if not d: return None, None
    rates = [float(x["fundingRate"]) for x in d]
    return sum(rates)/len(rates), rates[-1]

def place_limit(sym, side, qty, price, spot_leg):
    if spot_leg:
        return signed("POST", "/api/v3/order", {"symbol": sym, "side": side, "type": "LIMIT",
            "timeInForce": "GTC", "quantity": qty, "price": price}, base=SPOT)
    return signed("POST", "/fapi/v1/order", {"symbol": sym, "side": side, "type": "LIMIT",
        "timeInForce": "GTC", "quantity": qty, "price": price})

def place_market(sym, side, qty, spot_leg):
    if spot_leg:
        return signed("POST", "/api/v3/order", {"symbol": sym, "side": side, "type": "MARKET", "quantity": qty}, base=SPOT)
    return signed("POST", "/fapi/v1/order", {"symbol": sym, "side": side, "type": "MARKET", "quantity": qty})

def order_status(sym, order_id, spot_leg):
    if spot_leg:
        r = signed("GET", "/api/v3/order", {"symbol": sym, "orderId": order_id}, base=SPOT)
    else:
        r = signed("GET", "/fapi/v1/order", {"symbol": sym, "orderId": order_id})
    if r.status_code != 200: return None
    return r.json()

def cancel_order(sym, order_id, spot_leg):
    if spot_leg:
        return signed("DELETE", "/api/v3/order", {"symbol": sym, "orderId": order_id}, base=SPOT)
    return signed("DELETE", "/fapi/v1/order", {"symbol": sym, "orderId": order_id})

def load_state():
    if STATE_FILE.exists():
        try: return json.loads(STATE_FILE.read_text())
        except Exception: return {}
    return {}

def save_state(st): STATE_FILE.write_text(json.dumps(st, indent=2, default=str))

def tg(msg):
    try:
        from notifier import send as tg_send; tg_send(msg)
    except Exception as e: log(f"tg err: {e}")

def enter(sym, cash, spot_usdt=0.0):
    base = sym[:-4]
    # SAFETY (2026-12-10): never attempt the spot leg without real spot USDT.
    # free_cash() mixes futures+spot; sizing from it while spot is empty caused
    # guaranteed spot-buy rejection spam. Gate hard and stay flat.
    if cash < CASH_FLOOR:
        log(f"{sym}: cash ${cash:.2f} < floor ${CASH_FLOOR} — staying flat"); return None
    if spot_usdt < MIN_SPOT_USDT:
        log(f"{sym}: spot USDT ${spot_usdt:.2f} < min ${MIN_SPOT_USDT} — no spot leg possible, staying flat"); return None
    notional = min(MAX_NOTIONAL, max(MIN_NOTIONAL, min(cash, spot_usdt) * USE_PCT))
    spot_f = symbol_filters(sym, spot=True); perp_f = symbol_filters(sym, spot=False)
    if not spot_f or not perp_f: log(f"{sym}: no filters"); return None
    min_not = max(spot_f["min_notional"], perp_f["min_notional"], MIN_NOTIONAL)
    if notional < min_not: notional = min_not
    px_s = mid_price(sym, spot=True); px_p = mid_price(sym, spot=False)
    if not px_s or not px_p: log(f"{sym}: no price"); return None
    if abs(px_s/px_p - 1) > 0.005: log(f"{sym}: spot/perp spread too wide spot={px_s} perp={px_p}"); return None
    qty_s = round_step(notional/px_s, spot_f["step"])
    qty_p = round_step(notional/px_p, perp_f["step"])
    if qty_s <= 0 or qty_p <= 0: log(f"{sym}: qty 0"); return None
    st = {"symbol": sym, "state": "ENTERING", "notional_target": notional,
          "entered_ts": datetime.now(timezone.utc).isoformat()}
    save_state(st); hist("ENTER_START", symbol=sym, notional=notional, qty_spot=qty_s, qty_perp=qty_p,
                          spot_px=px_s, perp_px=px_p, dry=DRY_RUN)
    if DRY_RUN:
        log(f"[DRY] would BUY spot {qty_s} {sym} @~{px_s} and SELL perp {qty_p} @~{px_p}")
        st.update(state="OPEN", qty_spot=qty_s, qty_perp=qty_p, spot_entry=px_s, perp_entry=px_p)
        save_state(st); return st
    # 1) spot LIMIT buy at mid*1.001 (marketable limit, GTC)
    p_buy = round_step(px_s*1.001, spot_f["tick"], up=True)
    r = place_limit(sym, "BUY", qty_s, p_buy, True)
    if r.status_code != 200:
        log(f"{sym}: spot buy rejected {r.text[:200]}"); hist("ENTER_FAIL", symbol=sym, leg="spot_buy", err=r.text[:300])
        st.update(state="FLAT"); save_state(st); return None
    spot_oid = r.json().get("orderId")
    filled = False
    for _ in range(12):  # up to ~2 min
        time.sleep(10)
        o = order_status(sym, spot_oid, True)
        if o and o.get("status") == "FILLED": filled = True; break
        if o and o.get("status") in ("CANCELED", "REJECTED", "EXPIRED"): break
    if not filled:
        cancel_order(sym, spot_oid, True); time.sleep(1)
        o = order_status(sym, spot_oid, True)
        exec_qty = float(o.get("executedQty", 0)) if o else 0.0
        if exec_qty > 0:
            # partial fill: unwind whatever filled
            log(f"{sym}: spot partial {exec_qty} — unwinding"); place_market(sym, "SELL", exec_qty, True)
        hist("ENTER_FAIL", symbol=sym, leg="spot_buy_timeout")
        st.update(state="FLAT"); save_state(st); return None
    exec_qty = float(o.get("executedQty", qty_s)); avg_px = float(o.get("cummulativeQuoteQty", 0))/exec_qty if exec_qty else px_s
    # 2) perp SHORT limit at mid*0.999 sized to executed spot qty (rounded to perp step)
    qty_p = round_step(exec_qty, perp_f["step"])
    p_sell = round_step(px_p*0.999, perp_f["tick"])
    r2 = place_limit(sym, "SELL", qty_p, p_sell, False)
    if r2.status_code != 200:
        log(f"{sym}: perp short rejected {r2.text[:200]} — unwinding spot")
        place_market(sym, "SELL", exec_qty, True)
        hist("ENTER_FAIL", symbol=sym, leg="perp_short", err=r2.text[:300])
        st.update(state="FLAT"); save_state(st); return None
    perp_oid = r2.json().get("orderId"); filled2 = False
    for _ in range(12):
        time.sleep(10)
        o2 = order_status(sym, perp_oid, False)
        if o2 and o2.get("status") == "FILLED": filled2 = True; break
        if o2 and o2.get("status") in ("CANCELED", "REJECTED", "EXPIRED"): break
    if not filled2:
        cancel_order(sym, perp_oid, False); time.sleep(1)
        o2 = order_status(sym, perp_oid, False)
        e2 = float(o2.get("executedQty", 0)) if o2 else 0.0
        if e2 > 0:  # partial short filled: sell matching spot
            place_market(sym, "SELL", round_step(e2, spot_f["step"]), True)
        else:
            place_market(sym, "SELL", exec_qty, True)
        hist("ENTER_FAIL", symbol=sym, leg="perp_timeout")
        st.update(state="FLAT"); save_state(st); return None
    log(f"✅ CARRY OPEN {sym}: spot BUY {exec_qty}@{avg_px:.6f} | perp SHORT {qty_p}")
    hist("ENTER_OK", symbol=sym, qty_spot=exec_qty, qty_perp=qty_p, spot_entry=avg_px, perp_entry=px_p)
    tg(f"💰 <b>CARRY OPEN</b>\n{sym}\nSpot BUY {exec_qty} @ {avg_px}\nPerp SHORT {qty_p}\nNotional ~${notional:.2f}")
    st.update(state="OPEN", qty_spot=exec_qty, qty_perp=qty_p, spot_entry=avg_px, perp_entry=px_p)
    save_state(st); return st

def exit_carry(st, reason):
    sym = st["symbol"]
    hist("EXIT_START", symbol=sym, reason=reason)
    if DRY_RUN:
        log(f"[DRY] would flatten {sym}: BUY perp {st.get('qty_perp')} + SELL spot {st.get('qty_spot')}")
        st.update(state="FLAT", closed_ts=datetime.now(timezone.utc).isoformat(), exit_reason=reason); save_state(st); return
    # close perp first (buy back), then sell spot; both market
    r1 = place_market(sym, "BUY", st["qty_perp"], False)
    log(f"{sym}: perp cover -> {r1.status_code} {r1.text[:150] if r1.status_code!=200 else 'OK'}")
    time.sleep(1)
    r2 = place_market(sym, "SELL", st["qty_spot"], True)
    log(f"{sym}: spot sell -> {r2.status_code} {r2.text[:150] if r2.status_code!=200 else 'OK'}")
    hist("EXIT_DONE", symbol=sym, reason=reason)
    tg(f"🏁 <b>CARRY CLOSED</b>\n{sym}\nReason: {reason}")
    st.update(state="FLAT", closed_ts=datetime.now(timezone.utc).isoformat(), exit_reason=reason); save_state(st)

def main():
    global AK, SK
    log("="*60); log(f"  CARRY TRADER STARTED (delta-neutral funding) dry={DRY_RUN}"); log("="*60)
    try: AK, SK = load_env()
    except Exception as e: log(f"{e}"); return
    while True:
        if KILL_SWITCH.exists():
            log("KILL SWITCH — exit loop (positions left as-is for manual review)"); return
        try:
            st = load_state()
            cash, sb = free_cash()
            log(f"cash=${cash:.2f} spot={ {k: round(v,4) for k,v in sb.items()} } state={st.get('state','FLAT')} {st.get('symbol','')}")
            if st.get("state") == "OPEN":
                sym = st["symbol"]
                avg7, last = funding_stats(sym)
                age_d = (datetime.now(timezone.utc) - datetime.fromisoformat(st["entered_ts"])).total_seconds()/86400
                # hedge drift check (log only)
                px_s = mid_price(sym, True); px_p = mid_price(sym, False)
                if px_s and px_p:
                    drift = abs(px_s*st["qty_spot"] - px_p*st["qty_perp"]) / max(px_p*st["qty_perp"],1e-9)*100
                    log(f"  {sym}: fund7d={avg7:+.6f} last={last:+.6f} age={age_d:.1f}d drift={drift:.2f}%")
                if avg7 is not None and avg7 <= EXIT_AVG_FUNDING:
                    exit_carry(st, f"funding7d_nonpositive({avg7:+.6f})")
                elif age_d >= MAX_HOLD_DAYS:
                    exit_carry(st, f"max_hold_{MAX_HOLD_DAYS}d")
            elif st.get("state") in (None, "FLAT"):
                best = None
                for sym in SYMBOLS:
                    avg7, last = funding_stats(sym)
                    if avg7 is None: continue
                    log(f"  {sym}: fund7d={avg7:+.6f} last={last:+.6f}")
                    if avg7 > ENTER_AVG_FUNDING and last >= 0 and (best is None or avg7 > best[1]):
                        best = (sym, avg7, last)
                if best:
                    log(f"  → enter {best[0]} (fund7d {best[1]:+.6f})")
                    enter(best[0], cash, sb.get("USDT", 0.0) + sb.get("USDC", 0.0))
                else:
                    log("  → no symbol passes funding gate; staying flat")
            else:
                log(f"  state={st.get('state')} — waiting (entering/exiting in progress?)")
        except Exception as e:
            log(f"CYCLE ERROR: {type(e).__name__}: {e}")
            hist("ERROR", err=f"{type(e).__name__}: {e}")
        time.sleep(POLL_SEC)

if __name__ == "__main__":
    main()
