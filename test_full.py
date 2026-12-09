"""Полные тесты системы."""
import json, sys, tempfile
from pathlib import Path
from datetime import datetime, timezone, timedelta

ROOT = Path("/Users/andromeda/crypto-carry")

passed = 0
failed = 0

def check(name, cond, extra=""):
    global passed, failed
    if cond:
        print(f"  ✅ {name}")
        passed += 1
    else:
        print(f"  ❌ {name}  {extra}")
        failed += 1

print("=" * 70)
print("  ПОЛНЫЕ ТЕСТЫ СИСТЕМЫ")
print("=" * 70)

# ─── 1. Файлы ───
print("\n[1] Файлы проекта")
for f in ["live_collector.py","place_order_real.py","notifier.py","run_real.sh"]:
    check(f, (ROOT/f).exists())

# ─── 2. Секреты ───
print("\n[2] Секреты и права")
for env in [".env.real", ".env.telegram"]:
    p = ROOT/env
    if p.exists():
        check(f"{env} chmod 600", oct(p.stat().st_mode)[-3:] == "600")

# ─── 3. Синтаксис ───
print("\n[3] Синтаксис Python")
import ast
for f in ["live_collector.py", "place_order_real.py", "notifier.py"]:
    try:
        ast.parse((ROOT/f).read_text())
        check(f"{f} syntax", True)
    except SyntaxError as e:
        check(f"{f} syntax", False, str(e)[:60])

# ─── 4. SHORT detection ───
print("\n[4] SHORT detection")
lc = (ROOT/"live_collector.py").read_text()
check("all_bearish переменная", "all_bearish" in lc)
check("signal = SHORT", 'signal = "SHORT"' in lc)
check("signal = WEAK_SHORT", 'signal = "WEAK_SHORT"' in lc)
check("SHORT в stop/take", '("SHORT","WEAK_SHORT")' in lc)
check("mark = L/S/W", '"L" if' in lc or "'L' if" in lc)

# ─── 5. Direction-aware orders ───
print("\n[5] Направление ордеров")
por = (ROOT/"place_order_real.py").read_text()
check("_is_short переменная", "_is_short" in por)
check("_open_side", "_open_side" in por)
check("_close_side", "_close_side" in por)
check("SELL для SHORT", '"SELL" if _is_short' in por or "'SELL' if _is_short" in por)

# ─── 6. TRAILING ───
print("\n[6] TRAILING stop")
_uts = (ROOT/"update_trailing_stops.py").read_text()
check("trailing updater: STOP_MARKET", "STOP_MARKET" in _uts)
check("trailing updater: activate 0.5%", "TRAIL_ACTIVATE_PCT = 0.5" in _uts)
check("Algo TP endpoint", "/fapi/v1/algoOrder" in por)

# ─── 7. Telegram ───
print("\n[7] Telegram уведомления")
check("notifier импорт", "from notifier import" in por)
check("tg_send вызов", "tg_send(" in por)
check("NEW POSITION", "NEW POSITION" in por)
check("POSITION CLOSED", "POSITION CLOSED" in por)

# ─── 8. History ───
print("\n[8] History.jsonl")
check("HISTORY_LOG определён", "HISTORY_LOG = " in por)
check("OPEN запись", '"action": "OPEN"' in por or "'action': 'OPEN'" in por)
check("CLOSE запись", '"action": "CLOSE"' in por or "'action': 'CLOSE'" in por)

# ─── 9. Daily Stop ───
print("\n[9] Daily Stop")
check("DAILY_STOP_PCT", "DAILY_STOP_PCT" in por)
check("check_daily_stop функция", "def check_daily_stop" in por)
check("вызов в цикле", "check_daily_stop(cur_bal)" in por or "check_daily_stop(_cur" in por)

# ─── 10. SYNC ───
print("\n[10] SYNC с Binance")
check("get_open_positions", "def get_open_positions" in por)
check("SYNC вызов", "[SYNC]" in por)

# ─── 11. Duplicate guard ───
print("\n[11] Duplicate Guard")
check("already_open", "already_open" in lc or "sym in state.get" in lc)

# ─── 12. Endpoints Binance ───
print("\n[12] Binance API endpoints")
check("algoOrder endpoint", "/fapi/v1/algoOrder" in por)
check("openAlgoOrders", "/fapi/v1/openAlgoOrders" in por)
check("positionRisk", "/fapi/v2/positionRisk" in por)

# ─── 13. Gitignore ───
print("\n[13] Gitignore")
gi = ROOT/".gitignore"
if gi.exists():
    g = gi.read_text()
    for pat in [".env.real", ".env.telegram", ".venv/"]:
        check(f"gitignore: {pat}", pat in g)

# ─── 14. State files ───
print("\n[14] State файлы")
check("live_state.json", (ROOT/"live_state.json").exists())
check("real_placed.json", (ROOT/"logs/real_placed.json").exists())
check("history.jsonl", (ROOT/"logs/history.jsonl").exists())

# ─── 15. Логика Smart Entry (изолированный тест) ───
print("\n[15] Smart Entry (функция изолированно)")
def is_ideal_entry_test(sig, cur_price, tol=0.003):
    sp = sig.get("entry") or sig.get("price")
    if not sp: return False
    side = sig.get("signal", "LONG")
    if side in ("LONG","WEAK_LONG"):
        if cur_price > sp * (1 + tol): return False
    else:
        if cur_price < sp * (1 - tol): return False
    return True

long_sig = {"entry": 100, "signal": "LONG"}
check("LONG: цена ниже сигнала ОК", is_ideal_entry_test(long_sig, 99.5))
check("LONG: цена равно сигналу ОК", is_ideal_entry_test(long_sig, 100.0))
check("LONG: цена +0.2% ОК", is_ideal_entry_test(long_sig, 100.2))
check("LONG: цена +0.5% отказ", not is_ideal_entry_test(long_sig, 100.5))

short_sig = {"entry": 100, "signal": "SHORT"}
check("SHORT: цена выше сигнала ОК", is_ideal_entry_test(short_sig, 100.5))
check("SHORT: цена −0.5% отказ", not is_ideal_entry_test(short_sig, 99.5))

# ─── 16. Re-entry Guard (изолированный) ───
print("\n[16] Re-entry Guard (изолированный)")
def should_block_reentry(sym, last_stop_ts, cooldown_h=1):
    if not last_stop_ts: return False
    elapsed = (datetime.now(timezone.utc) - last_stop_ts).total_seconds() / 3600
    return elapsed < cooldown_h

now = datetime.now(timezone.utc)
check("Re-entry: только что стоп → блок", should_block_reentry("XRP", now))
check("Re-entry: 2 часа назад → ОК", not should_block_reentry("XRP", now - timedelta(hours=2)))
check("Re-entry: нет стопа → ОК", not should_block_reentry("XRP", None))

# ─── ИТОГ ───
print("\n" + "=" * 70)
print(f"  РЕЗУЛЬТАТ: PASSED {passed} / FAILED {failed}")
print("=" * 70)
if failed == 0:
    print("  🟢 ВСЁ ОТЛИЧНО")
else:
    print(f"  ⚠️ ПРОВЕРЬ: {failed} тестов упало")
sys.exit(0 if failed == 0 else 1)
