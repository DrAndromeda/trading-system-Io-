#!/usr/bin/env python3
"""Точечная отмена algo-ордеров Binance Futures по algoId.

Использование:
    python3 cancel_algo.py <algoId> [<algoId> ...]
    python3 cancel_algo.py --file ids.txt
"""
import sys
import time
import hmac
import hashlib
import requests
from pathlib import Path

BASE = "https://fapi.binance.com"
ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env.real"


def load_env():
    env = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


ENV = load_env()
API_KEY = ENV["BINANCE_REAL_API_KEY"]
SECRET = ENV["BINANCE_REAL_SECRET_KEY"]


def signed(method, path, params=None):
    params = dict(params or {})
    params["timestamp"] = int(time.time() * 1000)
    params.setdefault("recvWindow", 5000)
    query = "&".join(f"{k}={v}" for k, v in params.items())
    sig = hmac.new(SECRET.encode(), query.encode(), hashlib.sha256).hexdigest()
    headers = {"X-MBX-APIKEY": API_KEY}
    url = f"{BASE}{path}?{query}&signature={sig}"
    return requests.request(method, url, headers=headers, timeout=15)


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return

    ids = []
    if args[0] == "--file":
        if len(args) < 2:
            print("Укажи файл со списком algoId")
            return
        ids = [l.strip() for l in Path(args[1]).read_text().splitlines() if l.strip()]
    else:
        ids = args

    for algo_id in ids:
        r = signed("DELETE", "/fapi/v1/algoOrder", {"algoId": algo_id})
        print(f"[{r.status_code}] algoId={algo_id} -> {r.text[:150]}")


if __name__ == "__main__":
    main()
