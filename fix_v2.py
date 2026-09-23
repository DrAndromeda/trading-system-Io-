import json
from pathlib import Path
from datetime import datetime, timezone

PLACED = Path("logs/real_placed.json")
HISTORY = Path("logs/history.jsonl")

placed = json.loads(PLACED.read_text())

# Реальные PnL из Binance API (проверено вручную)
fixes = {
    "XRPUSDT":  {"entry": 1.5685, "exit": 1.5705, "pnl": +0.0039},
    "BTCUSDT":  {"entry": 86237.74, "exit": 87006.90, "pnl": +0.8930},
    "ETHUSDT":  {"entry": 2746.12, "exit": 2703.60, "pnl": -0.4252},
    "SOLUSDT":  {"entry": 117.70, "exit": 116.08, "pnl": -0.3726},
}

fixed = 0
removed = 0

for key in list(placed.keys()):
    rec = placed[key]
    sym = rec.get("symbol")
    
    # Удаляем LINK-артефакт (entry=0)
    if sym == "LINKUSDT" and (rec.get("entry") == 0 or rec.get("entry") is None):
        del placed[key]
        removed += 1
        print(f"  - Удалён LINK артефакт")
        continue
    
    # Обновляем PnL для closed
    if sym in fixes and rec.get("closed"):
        fix = fixes[sym]
        rec["entry"] = fix["entry"] if not rec.get("entry") else rec["entry"]
        rec["exit_price"] = fix["exit"]
        rec["pnl_usd"] = fix["pnl"]
        if not rec.get("closed_ts"):
            rec["closed_ts"] = datetime.now(timezone.utc).isoformat()
        fixed += 1
        print(f"  + {sym} PnL=${fix['pnl']:+.4f}")

PLACED.write_text(json.dumps(placed, indent=2, default=str))
print(f"\nОбновлено: {fixed}, удалено: {removed}")

# Итог
closed = [(k,v) for k,v in placed.items() if v.get("closed")]
total = sum(v.get("pnl_usd", 0) or 0 for k,v in closed)
wins = sum(1 for k,v in closed if (v.get("pnl_usd", 0) or 0) > 0)
print(f"\n=== ИТОГ ===")
for k, v in closed:
    pnl = v.get("pnl_usd", 0) or 0
    print(f"  {v.get('symbol'):10} ${pnl:+.4f}")
print(f"Закрытых: {len(closed)}  Win: {wins}  WR: {wins/len(closed)*100:.0f}%  Total: ${total:+.4f}")
