#!/usr/bin/env python3
"""Статистика по paper-трейдерам v2: закрытые + открытые + PF + DD."""
import json
from pathlib import Path

ROOT = Path("/Users/andromeda/crypto-carry")
CONFIGS = {
    "BB": {"log": ROOT / "logs" / "paper_bb.jsonl", "state": ROOT / "logs" / "paper_bb_state.json"},
    "MOMENTUM": {"log": ROOT / "logs" / "paper_momentum.jsonl", "state": ROOT / "logs" / "paper_momentum_state.json"},
}

def load_closed(path):
    if not path.exists():
        return []
    out = []
    for line in path.read_text().strip().split("\n"):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
            if "exit" in rec and "pnl_pct" in rec:
                out.append(rec)
        except:
            pass
    return out

def load_open(state_path):
    if not state_path.exists():
        return []
    try:
        s = json.loads(state_path.read_text())
        return list(s.get("positions", {}).values()) + ([s["open"]] if s.get("open") else [])
    except:
        return []

def stats(name, closed, open_positions):
    print(f"\n=== {name} ===")
    print(f"  Открытых: {len(open_positions)}")
    for p in open_positions:
        print(f"    {p.get('symbol','?'):10} {p.get('side','?'):5} entry={p.get('entry'):.4f}")
    if not closed:
        print("  Закрытых сделок нет")
        return
    wins = [r for r in closed if r["pnl_pct"] > 0]
    losses = [r for r in closed if r["pnl_pct"] <= 0]
    wr = len(wins) / len(closed) * 100
    avg_win = sum(r["pnl_pct"] for r in wins) / len(wins) if wins else 0
    avg_loss = sum(r["pnl_pct"] for r in losses) / len(losses) if losses else 0
    total = sum(r["pnl_pct"] for r in closed)
    gross_profit = sum(r["pnl_pct"] for r in wins)
    gross_loss = abs(sum(r["pnl_pct"] for r in losses))
    pf = gross_profit / gross_loss if gross_loss > 0 else float("inf")
    # max drawdown by cumulative pnl
    cum = 0
    peak = 0
    dd = 0
    for r in closed:
        cum += r["pnl_pct"]
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    print(f"  Сделок: {len(closed)}")
    print(f"  Win Rate: {wr:.1f}%")
    print(f"  Средний выигрыш: {avg_win:+.2f}%")
    print(f"  Средний проигрыш: {avg_loss:+.2f}%")
    print(f"  Profit Factor: {pf:.2f}")
    print(f"  Max Drawdown: {dd:.2f}%")
    print(f"  Суммарный PnL: {total:+.2f}%")
    print(f"  Последние 5:")
    for r in closed[-5:]:
        print(f"    {r.get('symbol','?'):10} {r.get('side','?'):5} {r['pnl_pct']:+.2f}% [{r.get('reason','?')}]")

for name, cfg in CONFIGS.items():
    closed = load_closed(cfg["log"])
    open_positions = load_open(cfg["state"])
    stats(name, closed, open_positions)
