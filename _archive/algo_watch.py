#!/usr/bin/env python3
"""Watcher: каждые N секунд отменяет stale algo-ордера Binance Futures.

Использование:
    python3 algo_watch.py             # интервал 30 сек
    python3 algo_watch.py 15          # интервал 15 сек
    python3 algo_watch.py 60 --dry-run

Лог пишется:
    logs/algo_watch.log       (собственный лог скрипта)
    stdout/stderr             (если запущен вручную или через launchd)
"""
import sys
import time
import logging
from pathlib import Path
from algo_tools import get_open_positions, get_open_algo_orders, signed


LOG_FILE = Path(__file__).resolve().parent / "logs" / "algo_watch.log"
LOG_FILE.parent.mkdir(exist_ok=True)


def setup_logging():
    logger = logging.getLogger("algo_watch")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")

    # 1. файл
    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    # 2. stdout (для launchd и ручного запуска)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    return logger


log = setup_logging()


def run_once(dry_run=False):
    positions = get_open_positions()
    active = set(positions.keys())
    orders = get_open_algo_orders()
    stale = [o for o in orders if o["symbol"] not in active]

    if not stale:
        log.info(f"активных: {len(active)} | ордеров: {len(orders)} | stale: 0")
        return 0

    log.info(f"активных: {len(active)} | ордеров: {len(orders)} | stale: {len(stale)}")
    for o in stale:
        line = (
            f"{o['symbol']:12} algoId={o['algoId']} "
            f"type={o.get('orderType','?')} trigger={o.get('triggerPrice','-')} qty={o.get('quantity','-')}"
        )
        if dry_run:
            log.info(f"[DRY-RUN] {line}")
            continue
        r = signed("DELETE", "/fapi/v1/algoOrder", {"algoId": o["algoId"]})
        log.info(f"[CANCEL {r.status_code}] {line}")
    return len(stale)


def main():
    args = sys.argv[1:]
    interval = 30
    dry_run = "--dry-run" in args
    for a in args:
        if a.isdigit():
            interval = int(a)

    log.info(f"[watch] старт, интервал {interval}s, dry_run={dry_run}. Ctrl+C для выхода.")
    try:
        while True:
            try:
                run_once(dry_run=dry_run)
            except Exception as e:
                log.exception(f"[watch] ошибка: {e}")
            time.sleep(interval)
    except KeyboardInterrupt:
        log.info("[watch] остановлено.")


if __name__ == "__main__":
    main()
