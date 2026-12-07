"""Does Yahoo Finance answer from this machine, or block it?

Fetches the same data the GEX engine uses (quotes + option chains of QQQ and ^NDX, plus ^IRX) with yfinance,
and prints a verdict:
  OK       - every request returned data (open interest may be 0 outside New York hours: that is normal)
  PARTIAL  - some requests failed (rate limit / flaky)
  BLOCKED  - nothing came back (401 / 403 / 429 / empty)
Exit code: 0 = OK, 1 = PARTIAL, 2 = BLOCKED. Writes the details to yahoo_access_result.json.
Usage: python yahoo_access_test.py
"""
import json
import platform
import sys
import time
import traceback
from datetime import datetime, timezone

import yfinance as yf

SYMBOLS = ["QQQ", "^NDX"]
results = {"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "host": platform.node(),
           "yfinance": yf.__version__, "checks": []}


def check(name, fn):
    t0 = time.time()
    try:
        info = fn()
        results["checks"].append({"check": name, "ok": True, "secs": round(time.time() - t0, 1), **info})
        print(f"OK    {name:28s} {info}")
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"[:300]
        results["checks"].append({"check": name, "ok": False, "secs": round(time.time() - t0, 1), "error": err})
        print(f"FAIL  {name:28s} {err}")
        traceback.print_exc(limit=1)


def price(sym):
    def f():
        h = yf.Ticker(sym).history(period="5d")
        if h.empty:
            raise RuntimeError("empty price history")
        return {"last_close": round(float(h["Close"].iloc[-1]), 2), "rows": len(h)}
    return f


def chain(sym):
    def f():
        tk = yf.Ticker(sym)
        exps = tk.options
        if not exps:
            raise RuntimeError("no expirations returned")
        out = {"expirations": len(exps), "first": exps[0]}
        rows = oi = bid = 0
        for e in exps[:2]:
            oc = tk.option_chain(e)
            for df in (oc.calls, oc.puts):
                rows += len(df)
                oi += int((df["openInterest"].fillna(0) > 0).sum())
                bid += int((df["bid"].fillna(0) > 0).sum())
        if rows == 0:
            raise RuntimeError("option chain empty")
        out.update({"contracts_2_expiries": rows, "with_open_interest": oi, "with_bid": bid})
        return out
    return f


for s in SYMBOLS:
    check(f"price {s}", price(s))
    check(f"options {s}", chain(s))
check("price ^IRX (rate)", price("^IRX"))

ok = sum(c["ok"] for c in results["checks"])
n = len(results["checks"])
verdict = "OK" if ok == n else "BLOCKED" if ok == 0 else "PARTIAL"
results["verdict"] = verdict
tot = sum(c.get("contracts_2_expiries", 0) for c in results["checks"])
oi_any = tot > 0 and sum(c.get("with_open_interest", 0) for c in results["checks"]) / tot > 0.2
results["note"] = ("Open interest present." if oi_any else
                   "Open interest is 0: normal outside New York hours (Yahoo blanks it); access itself works.")
print(f"\nVERDICT: {verdict}  ({ok}/{n} requests returned data)  {results['note'] if verdict != 'BLOCKED' else ''}")
with open("yahoo_access_result.json", "w", encoding="utf-8") as fh:
    json.dump(results, fh, indent=1)
sys.exit({"OK": 0, "PARTIAL": 1, "BLOCKED": 2}[verdict])
