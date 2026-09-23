"""Real Binance Dashboard v2 - closed trades + stats"""
import json, time, hmac, hashlib, requests
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlencode

ROOT = Path("/Users/andromeda/crypto-carry")
ENV = ROOT / ".env.real"
DASH = ROOT / "dashboard"
PLACED = ROOT / "logs" / "real_placed.json"
BASE = "https://fapi.binance.com"
POLL = 30

_env = {}
for line in ENV.read_text().splitlines():
    if "=" in line:
        k, v = line.split("=", 1)
        _env[k.strip()] = v.strip()
AK = _env["BINANCE_REAL_API_KEY"]
SK = _env["BINANCE_REAL_SECRET_KEY"]

SYMBOLS = ["ETHUSDT","XRPUSDT","LINKUSDT","SOLUSDT","DOGEUSDT","BNBUSDT","BTCUSDT","PAXGUSDT"]

def signed(method, path, params=None):
    params = params or {}
    params["timestamp"] = int(time.time()*1000)
    params["recvWindow"] = 5000
    q = urlencode(params)
    sig = hmac.new(SK.encode(), q.encode(), hashlib.sha256).hexdigest()
    url = BASE + path + "?" + q + "&signature=" + sig
    h = {"X-MBX-APIKEY": AK}
    if method == "GET":
        return requests.get(url, headers=h, timeout=15)
    return requests.post(url, headers=h, timeout=15)

def fp(p):
    if p is None: return "-"
    if p >= 1000: return f"{p:,.2f}"
    if p >= 1: return f"{p:.4f}"
    return f"{p:.6f}"

def get_closed_from_placed():
    """Возвращает closed записи из real_placed.json обогащённые trades из Binance."""
    if not PLACED.exists(): return []
    placed = json.loads(PLACED.read_text())
    closed = []
    for key, rec in placed.items():
        if not rec.get("closed"): continue
        sym = rec.get("symbol")
        entry = rec.get("entry") or 0
        stop = rec.get("stop") or 0
        take = rec.get("take") or 0
        qty = rec.get("qty") or 0
        entry_ts_iso = rec.get("ts", "")
        closed_ts_iso = rec.get("closed_ts", "")
        
        # Try to get actual fill prices from Binance userTrades
        exit_price = None
        pnl_usd = None
        commission = None
        
        if entry_ts_iso and closed_ts_iso and sym:
            try:
                t1 = datetime.fromisoformat(entry_ts_iso.replace("Z","+00:00"))
                t2 = datetime.fromisoformat(closed_ts_iso.replace("Z","+00:00"))
                start_ms = int(t1.timestamp()*1000) - 60_000
                end_ms = int(t2.timestamp()*1000) + 60_000
                r = signed("GET", "/fapi/v1/userTrades", {
                    "symbol": sym, "startTime": start_ms, "endTime": end_ms, "limit": 100
                })
                if r.status_code == 200:
                    trades = r.json()
                    if trades:
                        total_qty = 0
                        total_val = 0
                        total_pnl = 0
                        total_comm = 0
                        for t in trades:
                            total_qty += float(t["qty"])
                            total_val += float(t["qty"]) * float(t["price"])
                            total_pnl += float(t["realizedPnl"])
                            total_comm += float(t["commission"])
                        if total_qty > 0:
                            avg_price = total_val / total_qty
                            # Определяем exit — по стороне отличной от первой
                            first_side = trades[0]["side"]
                            close_trades = [t for t in trades if t["side"] != first_side]
                            if close_trades:
                                cq = sum(float(t["qty"]) for t in close_trades)
                                cv = sum(float(t["qty"])*float(t["price"]) for t in close_trades)
                                exit_price = cv/cq if cq > 0 else None
                            pnl_usd = total_pnl - total_comm
                            commission = total_comm
            except Exception:
                pass
        
        # Fallback: используем entry как exit
        if exit_price is None:
            exit_price = entry
        
        # Причина закрытия — сначала пробуем из JSON
        reason = rec.get("reason")
        if not reason:
            # Fallback: определяем по цене
            reason = "MANUAL"
            if exit_price and take and abs(exit_price - take) / take < 0.005:
                reason = "TAKE"
            elif exit_price and stop and abs(exit_price - stop) / stop < 0.01:
                reason = "STOP"
            elif pnl_usd is not None and pnl_usd > 0:
                reason = "TRAILING"
        
        # PnL %
        pnl_pct = ((exit_price/entry - 1) * 100) if entry > 0 else 0
        
        closed.append({
            "symbol": sym, "entry": entry, "exit": exit_price,
            "qty": qty, "notional": qty * entry if qty else 0,
            "pnl_usd": pnl_usd, "pnl_pct": pnl_pct,
            "reason": reason, "closed_ts": closed_ts_iso,
            "commission": commission,
        })
    
    # Сортировка — сначала новые
    closed.sort(key=lambda x: x.get("closed_ts",""), reverse=True)
    return closed

def render():
    # === POSITIONS ===
    positions = []
    total_unrealized = 0
    r = signed("GET", "/fapi/v2/positionRisk")
    if r.status_code == 200:
        for p in r.json():
            amt = abs(float(p["positionAmt"]))
            if amt > 0:
                entry = float(p["entryPrice"])
                mark = float(p["markPrice"])
                upnl = float(p["unRealizedProfit"])
                notional = amt * mark
                side = "LONG" if float(p["positionAmt"]) > 0 else "SHORT"
                pnl_pct = (mark/entry - 1) * 100 if entry > 0 else 0
                if side == "SHORT": pnl_pct = -pnl_pct
                total_unrealized += upnl
                positions.append({
                    "symbol": p["symbol"], "side": side, "amt": amt,
                    "entry": entry, "mark": mark, "upnl": upnl,
                    "pnl_pct": pnl_pct, "notional": notional,
                })

    # === BALANCE ===
    bal = avail = 0
    r = signed("GET", "/fapi/v2/balance")
    if r.status_code == 200:
        for b in r.json():
            if b["asset"] == "USDT":
                bal = float(b["balance"])
                avail = float(b["availableBalance"])

    # === ALGO ===
    algo = []
    r = signed("GET", "/fapi/v1/openAlgoOrders")
    if r.status_code == 200:
        algo = r.json()

    # === CLOSED TRADES ===
    closed = get_closed_from_placed()
    total_closed = len(closed)
    wins = [c for c in closed if (c["pnl_usd"] or 0) > 0]
    losses = [c for c in closed if (c["pnl_usd"] or 0) <= 0]
    win_rate = (len(wins)/total_closed*100) if total_closed > 0 else 0
    total_pnl = sum(c["pnl_usd"] or 0 for c in closed)
    total_comm = sum(c["commission"] or 0 for c in closed)
    
    today_start = datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    today_pnl = sum(c["pnl_usd"] or 0 for c in closed
                    if c.get("closed_ts","") >= today_start.isoformat())

    # === HTML ROWS ===
    pos_rows = ""
    for p in positions:
        cls = "pos" if p["upnl"] > 0 else "neg" if p["upnl"] < 0 else ""
        sc = "long" if p["side"] == "LONG" else "short"
        pos_rows += (
            "<tr>"
            "<td><b>" + p["symbol"].replace("USDT","") + "</b></td>"
            "<td><span class='badge " + sc + "'>" + p["side"] + "</span></td>"
            "<td>" + fp(p["entry"]) + "</td>"
            "<td>" + fp(p["mark"]) + "</td>"
            "<td>" + f"{p['amt']:.4f}" + "</td>"
            "<td>" + f"${p['notional']:.2f}" + "</td>"
            "<td class='" + cls + "'>" + f"{p['pnl_pct']:+.2f}%" + "</td>"
            "<td class='" + cls + "'><b>" + f"${p['upnl']:+.4f}" + "</b></td>"
            "</tr>"
        )
    if not positions:
        pos_rows = "<tr><td colspan='8' style='text-align:center;color:#8b949e;padding:30px'>нет открытых позиций</td></tr>"

    algo_rows = ""
    for o in algo:
        cb = o.get("callbackRate","-")
        tp = o.get("triggerPrice","-")
        algo_rows += (
            "<tr>"
            "<td><b>" + o["symbol"].replace("USDT","") + "</b></td>"
            "<td>" + o["orderType"] + "</td>"
            "<td>" + o["side"] + "</td>"
            "<td>" + str(tp) + "</td>"
            "<td>" + str(cb) + "</td>"
            "<td>" + str(o.get("quantity","-")) + "</td>"
            "</tr>"
        )
    if not algo:
        algo_rows = "<tr><td colspan='6' style='text-align:center;color:#8b949e;padding:20px'>нет стопов/тейков</td></tr>"

    closed_rows = ""
    for c in closed:
        pnl = c["pnl_usd"] or 0
        cls = "pos" if pnl > 0 else "neg" if pnl < 0 else ""
        reason = c["reason"]
        reason_cls = "pos" if reason in ("TAKE","TRAILING") else "neg" if reason == "STOP" else ""
        ts_short = (c.get("closed_ts","") or "")[:16].replace("T"," ")
        closed_rows += (
            "<tr>"
            "<td><b>" + (c["symbol"] or "?").replace("USDT","") + "</b></td>"
            "<td>" + fp(c["entry"]) + "</td>"
            "<td>" + fp(c["exit"]) + "</td>"
            "<td>" + f"{c['qty']:.4f}" + "</td>"
            "<td>" + f"${c['notional']:.2f}" + "</td>"
            "<td class='" + cls + "'>" + f"{c['pnl_pct']:+.2f}%" + "</td>"
            "<td class='" + cls + "'><b>" + f"${pnl:+.4f}" + "</b></td>"
            "<td class='" + reason_cls + "'>" + reason + "</td>"
            "<td style='font-size:11px;color:#8b949e'>" + ts_short + "</td>"
            "</tr>"
        )
    if not closed_rows:
        closed_rows = "<tr><td colspan='9' style='text-align:center;color:#8b949e;padding:20px'>пока нет закрытых сделок</td></tr>"

    now_ts = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
    total_cls = "pos" if total_unrealized > 0 else "neg" if total_unrealized < 0 else ""
    locked = bal - avail
    total_pnl_cls = "pos" if total_pnl > 0 else "neg" if total_pnl < 0 else ""
    today_cls = "pos" if today_pnl > 0 else "neg" if today_pnl < 0 else ""
    wr_cls = "pos" if win_rate >= 50 else "neg"

    html = """<!DOCTYPE html><html><head><meta charset="utf-8">
<title>Real Binance v2</title><meta http-equiv="refresh" content="30">
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,system-ui,sans-serif;background:#0a0e14;color:#c9d1d9;padding:20px;font-size:14px}
h1{color:#58a6ff;margin-bottom:6px;font-size:22px}
h2{color:#58a6ff;margin:28px 0 12px;font-size:17px}
.time{color:#8b949e;font-size:12px;margin-bottom:20px}
.total-header{background:linear-gradient(135deg,#161b22,#1c2128);border:2px solid #30363d;border-radius:12px;padding:22px;margin-bottom:20px;text-align:center}
.total-label{color:#8b949e;font-size:12px;text-transform:uppercase}
.total-value{font-size:44px;font-weight:800;margin:8px 0;font-family:monospace}
.total-value.pos{color:#3fb950}
.total-value.neg{color:#f85149}
.total-sub{color:#8b949e;font-size:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:20px}
.card{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:16px;text-align:center}
.card .lbl{color:#8b949e;font-size:11px;text-transform:uppercase}
.card .val{font-size:22px;font-weight:700;margin-top:6px}
.pos{color:#3fb950;font-weight:700}.neg{color:#f85149;font-weight:700}
table{width:100%;border-collapse:collapse;margin:12px 0;background:#161b22;border-radius:10px;overflow:hidden;font-size:13px}
th{color:#8b949e;font-size:11px;text-transform:uppercase;background:#1c2128;padding:10px 8px;text-align:right;font-weight:600}
th:first-child,td:first-child{text-align:left}
td{padding:12px 8px;text-align:right;border-bottom:1px solid #21262d}
.badge{padding:3px 10px;border-radius:5px;font-size:11px;font-weight:700}
.badge.long{background:rgba(63,185,80,0.2);color:#3fb950;border:1px solid #3fb950}
.badge.short{background:rgba(248,81,73,0.2);color:#f85149;border:1px solid #f85149}
.info{background:#161b22;border-left:3px solid #58a6ff;padding:12px 16px;border-radius:6px;margin:12px 0;font-size:12px;color:#8b949e}
</style></head><body>
<h1>💎 Real Binance — v2</h1>
<div class="time">Обновлено: __NOW__ | auto-refresh 30s</div>

<div class="total-header">
  <div class="total-label">💰 БАЛАНС СЕЙЧАС</div>
  <div class="total-value">$__BAL__</div>
  <div class="total-sub">Доступно: $__AVAIL__ | В позициях: $__LOCKED__</div>
</div>

<div class="grid">
  <div class="card"><div class="lbl">Позиций</div><div class="val">__N_POS__</div></div>
  <div class="card"><div class="lbl">Нереализ. P&L</div><div class="val __TOTCLS__">$__UPNL__</div></div>
  <div class="card"><div class="lbl">Всего сделок</div><div class="val">__N_CLOSED__</div></div>
  <div class="card"><div class="lbl">Win Rate</div><div class="val __WRCLS__">__WR__%</div></div>
  <div class="card"><div class="lbl">Всего P&L</div><div class="val __TPCLS__">$__TPNL__</div></div>
  <div class="card"><div class="lbl">Сегодня P&L</div><div class="val __TDCLS__">$__TDPNL__</div></div>
  <div class="card"><div class="lbl">Комиссии</div><div class="val">$__COMM__</div></div>
  <div class="card"><div class="lbl">Стопов/тейков</div><div class="val">__N_ALGO__</div></div>
</div>

<h2>📊 Открытые позиции</h2>
<table>
<tr><th>Монета</th><th>Тип</th><th>Вход</th><th>Mark</th><th>Объём</th><th>Notional</th><th>PnL %</th><th>PnL $</th></tr>
__POS__
</table>

<h2>📜 История закрытых сделок (__N_CLOSED__)</h2>
<table>
<tr><th>Монета</th><th>Вход</th><th>Выход</th><th>Объём</th><th>Notional</th><th>PnL %</th><th>PnL $</th><th>Причина</th><th>Закрыто</th></tr>
__CLOSED__
</table>

<h2>🛡 Стопы и тейки</h2>
<table>
<tr><th>Монета</th><th>Тип</th><th>Сторона</th><th>Триггер</th><th>Callback</th><th>Объём</th></tr>
__ALGO__
</table>
</body></html>"""

    html = (html
        .replace("__NOW__", now_ts)
        .replace("__BAL__", f"{bal:.4f}")
        .replace("__AVAIL__", f"{avail:.4f}")
        .replace("__LOCKED__", f"{locked:.4f}")
        .replace("__N_POS__", str(len(positions)))
        .replace("__UPNL__", f"{total_unrealized:+.4f}")
        .replace("__TOTCLS__", total_cls)
        .replace("__N_CLOSED__", str(total_closed))
        .replace("__WR__", f"{win_rate:.1f}")
        .replace("__WRCLS__", wr_cls)
        .replace("__TPNL__", f"{total_pnl:+.4f}")
        .replace("__TPCLS__", total_pnl_cls)
        .replace("__TDPNL__", f"{today_pnl:+.4f}")
        .replace("__TDCLS__", today_cls)
        .replace("__COMM__", f"{total_comm:.4f}")
        .replace("__N_ALGO__", str(len(algo)))
        .replace("__POS__", pos_rows)
        .replace("__CLOSED__", closed_rows)
        .replace("__ALGO__", algo_rows)
    )
    (DASH / "real_binance.html").write_text(html)
    print(f"[{now_ts}] bal=${bal:.4f} pos={len(positions)} upnl=${total_unrealized:+.4f} closed={total_closed} wr={win_rate:.1f}% total_pnl=${total_pnl:+.4f}")

if __name__ == "__main__":
    while True:
        try:
            render()
        except Exception as e:
            print(f"err: {e}")
        time.sleep(POLL)
