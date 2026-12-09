"""
BINANCE REAL PLACER — $15 MODE
Только XRP / LINK / DOGE
"""
import json, time, hmac, hashlib, requests
import os as _os

# --- TLS CA bundle fix (crypto-trading-debug): pin to a valid certifi bundle ---
try:
    import certifi as _certifi
    _CA = _certifi.where()
    if not _os.path.exists(_CA):
        raise RuntimeError(f"bad certifi path: {_CA}")
    for _v in ("REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "CURL_CA_BUNDLE"):
        _os.environ[_v] = _CA
except Exception as _e:
    print(f"[TLS] certifi pin failed: {_e}", flush=True)
    _CA = True  # fall back to requests defaults

from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode
import uuid

ROOT = Path("/Users/andromeda/crypto-carry")
ENV_FILE = ROOT / ".env.real"
STATE_FILE = ROOT / "live_state.json"
ORDERS_LOG = ROOT / "logs" / "real_orders.jsonl"
HISTORY_LOG = ROOT / "logs" / "history.jsonl"
PLACED_FILE = ROOT / "logs" / "real_placed.json"
KILL_SWITCH = ROOT / "STOP_TRADING"
BASE_URL = "https://fapi.binance.com"

ALLOWED_SYMBOLS = ["BTCUSDT","ETHUSDT","XRPUSDT","BNBUSDT","LINKUSDT","SOLUSDT"]  # DOGE/PAXG removed 2026-12-09 plus-fix (PAXG 91x0 wins; DOGE never in collector symbols)
LEVERAGE = 3
NOTIONAL_PER_TRADE_BASE = 20
NOTIONAL_PER_TRADE_BIG = 30
# NOTIONAL_PER_TRADE выбирается в рантайме
POLL_SEC = 60
STOP_LOSS_PCT = 0.05
DAILY_STOP_PCT = 0.05
# === Smart Entry ===
PENDING_FILE = ROOT / "logs" / "pending_signals.json"
SMART_ENTRY_ON = True
SMART_ENTRY_TOLERANCE = 0.005   # 0.3% — цена не должна убежать больше
SMART_ENTRY_TIMEOUT_H = 4       # через 4 часа выбросить из очереди
SMART_ENTRY_MIN_CONF = 60
# === Re-entry Guard ===
COOLDOWN_FILE = ROOT / "logs" / "cooldown.json"
REENTRY_COOLDOWN_H = 2     # не переоткрывать символ 1 час после стопа
REENTRY_NO_CHASE = True    # не входить если цена хуже прошлого стопа       # минимальная уверенность для открытия
DAILY_STATE_FILE = ROOT / "logs" / "daily_state.json"
MAX_POSITIONS = 1  # plus-fix 2026-12-09: collector is MAX_POSITIONS=1; real placer must not open 3 on a $21 account

def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)

def load_env():
    env = {}
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"): continue
        if "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env["BINANCE_REAL_API_KEY"], env["BINANCE_REAL_SECRET_KEY"]

def signed(method, path, ak, sk, params=None, retries=3):
    params = dict(params or {})
    params["timestamp"] = int(time.time() * 1000)
    params["recvWindow"] = 5000
    q = urlencode(params)
    sig = hmac.new(sk.encode(), q.encode(), hashlib.sha256).hexdigest()
    url = f"{BASE}{path}?{q}&signature={sig}"
    h = {"X-MBX-APIKEY": ak}
    last_err = None
    for attempt in range(retries):
        try:
            if method == "GET":
                return requests.get(url, headers=h, timeout=10, verify=_CA)
            return requests.post(url, headers=h, timeout=10, verify=_CA)
        except (requests.exceptions.ConnectionError,
                requests.exceptions.Timeout) as e:
            last_err = e
            wait = 2 ** attempt
            print(f"[retry {attempt+1}/{retries}] {path}: {type(e).__name__}, sleep {wait}s", flush=True)
            time.sleep(wait)
    raise last_err

def get_balance(ak, sk):
    r = signed("GET", "/fapi/v2/balance", ak, sk)
    if r.status_code != 200: return None
    for b in r.json():
        if b["asset"] == "USDT": return float(b["balance"])
    return None

def get_open_positions(ak, sk):
    """Возвращает {symbol: amt} для открытых позиций."""
    r = signed("GET", "/fapi/v2/positionRisk", ak, sk)
    if r.status_code != 200: return {}
    out = {}
    for p in r.json():
        amt = abs(float(p.get("positionAmt", 0)))
        if amt > 0:
            out[p["symbol"]] = amt
    return out

def set_leverage(sym, ak, sk):
    signed("POST", "/fapi/v1/leverage", ak, sk, {"symbol": sym, "leverage": LEVERAGE})

def get_symbol_info(sym):
    r = requests.get(f"{BASE_URL}/fapi/v1/exchangeInfo", timeout=10)
    if r.status_code != 200: return None
    for s in r.json()["symbols"]:
        if s["symbol"] == sym:
            step = tick = None
            for f in s["filters"]:
                if f["filterType"] == "LOT_SIZE": step = float(f["stepSize"])
                if f["filterType"] == "PRICE_FILTER": tick = float(f["tickSize"])
            return {"step_size": step or 0.001, "tick_size": tick or 0.01}
    return None

from decimal import Decimal, ROUND_CEILING, ROUND_DOWN
from notifier import send as tg_send

BASE = "https://fapi.binance.com"

def _decimals(s):
    s_str = f"{s:.10f}".rstrip('0')
    return len(s_str.split('.')[1]) if '.' in s_str else 0

def round_step(v, s):
    if s <= 0: return v
    d = Decimal(str(v)) / Decimal(str(s))
    d = d.to_integral_value(rounding=ROUND_DOWN)
    return float(d * Decimal(str(s)))

def round_step_up(v, s):
    if s <= 0: return v
    d = Decimal(str(v)) / Decimal(str(s))
    d = d.to_integral_value(rounding=ROUND_CEILING)
    result = float(d * Decimal(str(s)))
    return round(result, _decimals(s))

def market_order(sym, side, qty, ak, sk):
    # Округляем до 8 знаков максимум
    qty = float(f"{qty:.8f}".rstrip('0').rstrip('.'))
    r = signed("POST", "/fapi/v1/order", ak, sk, {
        "newClientOrderId": f"{sym}_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}",
        "symbol": sym, "side": side, "type": "MARKET", "quantity": qty,
    })
    if r.status_code != 200:
        _txt = r.text
        if '"code":-4015' in _txt or 'Duplicate client order id' in _txt:
            log(f"   market: -4015 duplicate (ордер уже на бирже)")
            return {"orderId": None, "duplicate": True}
        log(f"   market err: {_txt[:150]}"); return None
    return r.json()

def stop_market(sym, side, stop, qty, ak, sk):
    """Жёсткий STOP_MARKET. stop — цена срабатывания (entry * 0.985 для LONG)."""
    stop_price = float(f"{stop:.8f}".rstrip('0').rstrip('.'))
    r = signed("POST", "/fapi/v1/algoOrder", ak, sk, {
        "algoType": "CONDITIONAL",
        "symbol": sym,
        "side": side,
        "type": "STOP_MARKET",
        "triggerPrice": stop_price,
        "quantity": qty,
        "reduceOnly": "true",
        "workingType": "CONTRACT_PRICE",
        "priceProtect": "TRUE",
    })
    if r.status_code != 200:
        log(f"   stop err: {r.text[:200]}"); return None
    return r.json()

def get_open_algo_orders(sym, ak, sk):
    """Возвращает список algo (условных) ордеров по символу."""
    r = signed("GET", "/fapi/v1/openAlgoOrders", ak, sk, {"symbol": sym})
    return r.json() if r.status_code == 200 else []

def take_profit(sym, side, stop, qty, ak, sk):
    """TAKE_PROFIT_MARKET через Algo endpoint."""
    take_price = float(f"{stop:.8f}".rstrip('0').rstrip('.'))
    r = signed("POST", "/fapi/v1/algoOrder", ak, sk, {
        "algoType": "CONDITIONAL",
        "symbol": sym,
        "side": side,
        "type": "TAKE_PROFIT_MARKET",
        "triggerPrice": take_price,
        "quantity": qty,
        "reduceOnly": "true",
        "workingType": "CONTRACT_PRICE",
        "priceProtect": "TRUE",
    })
    if r.status_code != 200:
        log(f"   tp err: {r.text[:200]}"); return None
    return r.json()



def check_daily_stop(balance_now):
    """Стоп при -5% за UTC-день. Пауза 1 час."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    now = datetime.now(timezone.utc)

    state = {}
    if DAILY_STATE_FILE.exists():
        try:
            state = json.loads(DAILY_STATE_FILE.read_text())
        except:
            state = {}

    # Новый день
    if state.get("date") != today:
        state = {"date": today, "start_balance": balance_now, "stopped_until": None}
        DAILY_STATE_FILE.write_text(json.dumps(state))
        return False, 0

    # В паузе?
    su = state.get("stopped_until")
    if su:
        try:
            until = datetime.fromisoformat(su)
            if now < until:
                return True, int((until - now).total_seconds() / 60)
            else:
                state["stopped_until"] = None
                state["start_balance"] = balance_now
                DAILY_STATE_FILE.write_text(json.dumps(state))
                return False, 0
        except:
            state["stopped_until"] = None

    # Проверка просадки
    sb = state.get("start_balance", balance_now)
    if sb > 0:
        drop = (sb - balance_now) / sb
        if drop >= DAILY_STOP_PCT:
            until = now + timedelta(hours=1)
            state["stopped_until"] = until.isoformat()
            DAILY_STATE_FILE.write_text(json.dumps(state))
            return True, 60

    return False, 0



def load_pending():
    if PENDING_FILE.exists():
        try: return json.loads(PENDING_FILE.read_text())
        except: return {}
    return {}

def save_pending(data):
    PENDING_FILE.write_text(json.dumps(data, indent=2, default=str))

def is_ideal_entry(sig, cur_price):
    """Проверка условий идеального входа."""
    sig_price = sig.get("entry") or sig.get("price")
    if not sig_price:
        return False
    # Для LONG — цена НЕ должна убежать вверх
    # Для SHORT — цена НЕ должна убежать вниз
    side = sig.get("signal", "LONG")
    if side in ("LONG","WEAK_LONG"):
        if cur_price > sig_price * (1 + SMART_ENTRY_TOLERANCE):
            return False
    else:
        if cur_price < sig_price * (1 - SMART_ENTRY_TOLERANCE):
            return False
    return True



def load_cooldown():
    if COOLDOWN_FILE.exists():
        try: return json.loads(COOLDOWN_FILE.read_text())
        except: return {}
    return {}

def save_cooldown(data):
    COOLDOWN_FILE.write_text(json.dumps(data, indent=2, default=str))

def cleanup_pending():
    """Удаляет pending старше SMART_ENTRY_TIMEOUT_H."""
    pending = load_pending()
    now = datetime.now(timezone.utc)
    removed = 0
    for key in list(pending.keys()):
        item = pending[key]
        try:
            added = datetime.fromisoformat(item["added_at"])
            if (now - added).total_seconds() / 3600 > SMART_ENTRY_TIMEOUT_H:
                del pending[key]
                removed += 1
        except:
            del pending[key]
            removed += 1
    if removed:
        save_pending(pending)
    return removed



def pick_notional():
    """Возвращает $50 если баланс >= $50, иначе $25."""
    try:
        bal = get_balance(AK, SK) or 0
        return NOTIONAL_PER_TRADE_BIG if bal >= 50 else NOTIONAL_PER_TRADE_BASE
    except Exception:
        return NOTIONAL_PER_TRADE_BASE

def main():
    log("=" * 60)
    log("  BINANCE REAL PLACER — $15 MODE")
    log("=" * 60)

    try:
        ak, sk = load_env()
    except Exception as e:
        log(f"{e}"); return

    bal = get_balance(ak, sk)
    if bal is None:
        log("Не могу получить баланс"); return
    log(f"Баланс: ${bal:.2f}")
    log(f"Символы: {ALLOWED_SYMBOLS}")
    log(f"Notional: ${pick_notional()} | Плечо: {LEVERAGE}x | Max: {MAX_POSITIONS}")
    log(f"Стоп при -{STOP_LOSS_PCT*100:.0f}% (${bal*(1-STOP_LOSS_PCT):.2f})")
    log("")

    start_bal = bal
    placed = json.loads(PLACED_FILE.read_text()) if PLACED_FILE.exists() else {}

    while True:
        cleanup_pending()
        if KILL_SWITCH.exists():
            log("KILL SWITCH — остановка"); return
        try:
    
            try:
                cur_bal = get_balance(ak, sk)
            except Exception as e:
                print(f"[main] balance fail: {e}, sleep 60s", flush=True)
                time.sleep(60)
                continue
            if cur_bal:
                _stopped, _mins = check_daily_stop(cur_bal)
                if _stopped:
                    log(f"   [DAILY STOP] Пауза, осталось {_mins} мин")
                    time.sleep(POLL_SEC)
                    continue
            if cur_bal and (start_bal - cur_bal) / start_bal > STOP_LOSS_PCT:
                log(f"Убыток >{STOP_LOSS_PCT*100:.0f}% — остановка"); return

            if STATE_FILE.exists():
                state = json.loads(STATE_FILE.read_text())
                positions = state.get("positions", {})
                # === SYNC: сверяем placed с реальными позициями на Binance ===
                open_now = get_open_positions(ak, sk)
                _changed = False
                for _key, _rec in placed.items():
                    _sym = _rec.get("symbol")
                    if not _rec.get("closed") and _sym not in open_now:
                        _rec["closed"] = True
                        _rec["closed_ts"] = datetime.now(timezone.utc).isoformat()
                        log(f"   [SYNC] {_sym} закрылся на Binance")
                        _changed = True
                        try:
                            with HISTORY_LOG.open("a") as _f:
                                _hist = {"action": "CLOSE", "ts": _rec["closed_ts"],
                                        "symbol": _sym, "entry": _rec.get("entry"),
                                        "stop": _rec.get("stop"), "take": _rec.get("take")}
                                _f.write(json.dumps(_hist, default=str) + "\n")
                            tg_send("🎯 <b>POSITION CLOSED</b>\n" + str(_sym) + "\nПроверь P&amp;L на Binance")
                            # Cooldown при закрытии
                            try:
                                cd = load_cooldown()
                                cd[_sym] = datetime.now(timezone.utc).isoformat()
                                save_cooldown(cd)
                                log(f"   [COOLDOWN] {_sym} → час паузы")
                            except Exception as _ce:
                                log(f"   cooldown err: {_ce}")
                        except Exception as _e:
                            log(f"   close log err: {_e}")
                        # Удаляем из live_state.json
                        try:
                            _ls = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {"positions": {}}
                            _ls.get("positions", {}).pop(_sym, None)
                            STATE_FILE.write_text(json.dumps(_ls, indent=2, default=str))
                            log(f"   [SYNC] {_sym} удалён из live_state.json")
                        except Exception as _ls_e:
                            log(f"   [SYNC ERR] live_state удаление: {_ls_e}")
                if _changed:
                    PLACED_FILE.write_text(json.dumps(placed, indent=2, default=str))

                # Авто-добавление позиций открытых не через placer
                for _sym in open_now:
                    _exists = any(r.get("symbol") == _sym and not r.get("closed") for r in placed.values())
                    if not _exists:
                        _fk = _sym + "_MANUAL_" + str(datetime.now(timezone.utc).timestamp())
                        placed[_fk] = {"ts": datetime.now(timezone.utc).isoformat(),
                                       "symbol": _sym, "entry": 0, "closed": False, "manual": True}
                        log(f"   [SYNC] {_sym} найдена вне placer — добавлена")
                        PLACED_FILE.write_text(json.dumps(placed, indent=2, default=str))

                active = [k for k in placed if not placed[k].get("closed")]
                log(f"Сигналов: {len(positions)} | Открыто: {len(active)}/{MAX_POSITIONS}")

                # Динамический расчёт: сколько позиций можем открыть
                free_bal = get_balance(ak, sk) or 0
                margin_per_pos = pick_notional() / LEVERAGE
                max_by_balance = int(free_bal * 0.7 / margin_per_pos) if margin_per_pos > 0 else 0
                max_this_cycle = min(MAX_POSITIONS, max_by_balance)
                log(f"   [Бал: ${free_bal:.2f} | Маржа/поз: ${margin_per_pos:.2f} | Можем открыть: {max_this_cycle}]")

                # Получаем открытые позиции ОДИН раз перед циклом
                open_positions = get_open_positions(ak, sk)
                if open_positions:
                    log(f"   [Открыто на Binance: {list(open_positions.keys())}]")

                for sym, pos in positions.items():
                    if sym not in ALLOWED_SYMBOLS: continue
                    # === Фильтр: только LONG с confidence ≥ 70 (plus-fix 2026-12-09) ===
                    _sig_check = pos.get("signal", "LONG")
                    _conf_check = pos.get("confidence", 0)
                    if _sig_check in ("SHORT", "WEAK_SHORT"):
                        log(f"   [SKIP] {sym} {_sig_check} — шорты отключены")
                        continue
                    if _conf_check < 70:
                        log(f"   [SKIP] {sym} confidence={_conf_check} < 70")
                        continue
                    key = f"{sym}_{pos.get('entry_ts') or pos.get('ts') or ''}"
                    if key in placed: continue
                    if sym in open_positions:
                        log(f"{sym}: уже открыта на Binance — пропуск")
                        continue
                    if len(active) >= max_this_cycle:
                        log(f"{sym}: лимит по балансу"); break

                    # === Re-entry Guard ===
                    cooldown = load_cooldown()
                    last_stop_iso = cooldown.get(sym)
                    if last_stop_iso:
                        try:
                            last_stop = datetime.fromisoformat(last_stop_iso)
                            elapsed_h = (datetime.now(timezone.utc) - last_stop).total_seconds() / 3600
                            if elapsed_h < REENTRY_COOLDOWN_H:
                                log(f"   [COOLDOWN] {sym} — стоп {elapsed_h:.1f}ч назад")
                                continue
                        except: pass

                    # === Получаем текущую цену для Smart Entry ===
                    r_price = requests.get(f"{BASE_URL}/fapi/v1/ticker/price?symbol={sym}", timeout=5)
                    if r_price.status_code != 200:
                        log(f"   {sym}: no price"); continue
                    current_price = float(r_price.json()["price"])

                    # === Smart Entry ===
                    if SMART_ENTRY_ON and pos.get("signal") not in ("WEAK_LONG","WEAK_SHORT") and not is_ideal_entry(pos, current_price):
                        pending = load_pending()
                        if key not in pending:
                            pending[key] = {"symbol": sym, "signal": pos,
                                            "added_at": datetime.now(timezone.utc).isoformat()}
                            save_pending(pending)
                            log(f"   [PENDING] {sym} сигнал ${pos.get('entry')} → тек ${current_price}, ждём")
                        else:
                            log(f"   [WATCH] {sym} тек ${current_price}")
                        continue

                    info = get_symbol_info(sym)
                    if not info:
                        log(f"{sym}: no symbol info"); continue

                    # Получаем ТЕКУЩУЮ цену для расчёта qty
                    r_price = requests.get(f"{BASE_URL}/fapi/v1/ticker/price?symbol={sym}", timeout=5)
                    if r_price.status_code == 200:
                        current_price = float(r_price.json()["price"])
                    else:
                        current_price = pos["entry"]
                    # qty с запасом +5% и округление ВВЕРХ
                    target_notional = pick_notional() * 1.05
                    qty = round_step_up(target_notional / current_price, info["step_size"])
                    log(f"   price=${current_price:.4f} qty={qty} notional~${qty * current_price:.2f}")
                    if qty <= 0:
                        log(f"{sym}: qty=0"); continue

                    _sig = pos.get("signal", "LONG")
                    _is_short = _sig in ("SHORT", "WEAK_SHORT")
                    _open_side = "SELL" if _is_short else "BUY"
                    _close_side = "BUY" if _is_short else "SELL"
                    _label = "SHORT" if _is_short else "LONG"

                    log(f"{sym} {_label} @ ${pos['entry']} qty={qty}")
                    set_leverage(sym, ak, sk)
                    time.sleep(0.3)

                    order = market_order(sym, _open_side, qty, ak, sk)
                    if not order: continue
                    log(f"   Market #{order.get('orderId')}")
                    time.sleep(0.5)

                    stop_p = round_step(pos["stop"], info["tick_size"])
                    stop_ord = stop_market(sym, _close_side, stop_p, qty, ak, sk)
                    time.sleep(0.5)

                    take_p = round_step(pos["take"], info["tick_size"])
                    tp_ord = take_profit(sym, _close_side, take_p, qty, ak, sk)

                    rec = {
                        "ts": datetime.now(timezone.utc).isoformat(),
                        "symbol": sym, "entry": pos["entry"],
                        "stop": pos["stop"], "take": pos["take"],
                        "qty": qty, "notional": round(qty * pos["entry"], 2),
                        "market_id": order.get("orderId"),
                        "stop_id": stop_ord.get("orderId") if stop_ord else None,
                        "tp_id": tp_ord.get("orderId") if tp_ord else None,
                        "closed": False,
                    }
                    with ORDERS_LOG.open("a") as f:
                        f.write(json.dumps(rec, default=str) + "\n")
                    # Вечная история
                    with HISTORY_LOG.open("a") as f:
                        hist = {"action": "OPEN", "ts": rec["ts"], "symbol": sym,
                                "entry": cur_price if "cur_price" in dir() else rec.get("entry"),
                                "stop": rec["stop"], "take": rec["take"],
                                "qty": rec["qty"], "notional": rec["notional"]}
                        f.write(json.dumps(hist, default=str) + "\n")
                    placed[key] = rec
                    PLACED_FILE.write_text(json.dumps(placed, indent=2, default=str))
                    active.append(key)
                    log(f"   Orders placed")
                    # Sync to live_state.json for Live Status dashboard
                    try:
                        _ls = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {"positions": {}}
                        _ls.setdefault("positions", {})[sym] = {
                            "symbol": sym, "entry": pos["entry"],
                            "stop": pos["stop"], "take": pos["take"],
                            "size": qty, "signal": _sig,
                            "entry_ts": rec["ts"],
                            "confidence": pos.get("confidence", 70),
                        }
                        STATE_FILE.write_text(json.dumps(_ls, indent=2, default=str))
                        log(f"   [SYNC] {sym} → live_state.json")
                    except Exception as _ls_err:
                        log(f"   [SYNC ERR] {sym}: {_ls_err}")
                    # Telegram уведомление
                    try:
                        msg = ("🚀 <b>NEW POSITION</b>\n"
                               + str(sym) + (" " + _label + "\n")
                               + "Entry: <code>$" + str(pos["entry"]) + "</code>\n"
                               + "Stop:  <code>$" + str(pos["stop"]) + "</code>\n"
                               + "Take:  <code>$" + str(pos["take"]) + "</code>\n"
                               + "Qty:   " + str(qty) + "\n"
                               + "Notional: $" + str(round(qty * pos["entry"], 2)) + "\n"
                               + "Leverage: " + str(LEVERAGE) + "x")
                        tg_send(msg)
                    except Exception as _e:
                        log(f"   tg_send err: {_e}")

            log(f"Sleep {POLL_SEC}s...\n")
            time.sleep(POLL_SEC)
        except Exception as e:
            log(f"CYCLE ERROR: {type(e).__name__}: {e}")
            time.sleep(POLL_SEC)

if __name__ == "__main__":
    main()