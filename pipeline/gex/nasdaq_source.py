"""
Closing option chain from nasdaq.com (free, public, no key).

Why: Yahoo blanks open interest and bid/ask outside New York hours, so a missed in-session run used to
mean no close snapshot at all. Nasdaq keeps serving the last session's full chain (closing bid/ask and
open interest) all evening and night, so the close can always be captured afterwards.

The chain is dated at 16:00 ET of the session it comes from (its "AS OF" date). IV is solved from the
bid/ask mids by engine.prepare(), exactly as for Yahoo chains.
"""
from __future__ import annotations

import json
import re
import urllib.request
from datetime import datetime, time

import numpy as np
import pandas as pd

from engine import AM_SETTLED_ROOTS, DEFAULT_DIV_YIELD, NY, SYMBOL_MAP, Chain

URL = ("https://api.nasdaq.com/api/quote/{sym}/option-chain?assetclass={cls}&limit=20000&fromdate=all"
       "&excode=oprac&callput=callput&money=all&type=all")
CLASS = {"QQQ": "etf", "SPY": "etf", "NDX": "index", "SPX": "index"}
UA = "gex-levels/1.0 (personal GEX calculator)"


def _num(v) -> float:
    if v in (None, "", "--", "N/A"):
        return 0.0
    try:
        return float(str(v).replace(",", "").replace("$", ""))
    except ValueError:
        return 0.0


def _get(sym: str, cls: str) -> dict:
    req = urllib.request.Request(URL.format(sym=sym, cls=cls), headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def _rate() -> float:
    try:
        import yfinance as yf
        irx = yf.Ticker("^IRX").history(period="5d")["Close"].dropna()
        return float(irx.iloc[-1]) / 100.0
    except Exception:
        return 0.04


def fetch_close_chain(symbol: str, max_dte: int = 90) -> Chain:
    """Last completed session's chain for QQQ / NDX, dated 16:00 ET of that session."""
    base = symbol.upper().lstrip("^")
    cls = CLASS.get(base)
    if not cls:
        raise ValueError(f"nasdaq source: unsupported symbol {symbol}")
    data = (_get(base, cls) or {}).get("data") or {}
    last = data.get("lastTrade") or ""
    m = re.search(r"([\d,]+\.\d+)\s*\(AS OF ([A-Z]{3}) (\d{1,2}), (\d{4})\)", last.upper())
    if not m:
        raise RuntimeError(f"nasdaq source: cannot read spot/date from {last!r}")
    spot = _num(m.group(1))
    day = datetime.strptime(f"{m.group(2).title()} {m.group(3)} {m.group(4)}", "%b %d %Y").date()
    asof = datetime.combine(day, time(16, 0), tzinfo=NY)

    rows, group = [], None
    for r in (data.get("table") or {}).get("rows") or []:
        if r.get("expirygroup"):
            group = datetime.strptime(r["expirygroup"], "%B %d, %Y").date()
        if not r.get("strike") or group is None:
            continue
        exp = group
        if (exp - day).days > max_dte or exp < day:
            continue
        mm = re.search(r"/([a-z]+)-*\d{6}[cp]\d+$", r.get("drillDownURL") or "")
        root = mm.group(1).upper() if mm else base
        third_fri = exp.weekday() == 4 and 15 <= exp.day <= 21
        exp_dt = datetime.combine(exp, time(9, 30) if (root in AM_SETTLED_ROOTS and third_fri) else time(16, 0), tzinfo=NY)
        k = _num(r["strike"])
        for side, typ in (("c_", "C"), ("p_", "P")):
            rows.append({"expiry": exp, "expiry_dt": exp_dt, "root": root, "strike": k, "type": typ,
                         "oi": _num(r.get(side + "Openinterest")), "volume": _num(r.get(side + "Volume")),
                         "bid": _num(r.get(side + "Bid")), "ask": _num(r.get(side + "Ask")), "yahoo_iv": np.nan})
    if not rows:
        raise RuntimeError("nasdaq source: empty chain")
    opts = pd.DataFrame(rows)
    ysym = SYMBOL_MAP.get(base, base)
    ch = Chain(ysym, spot, _rate(), DEFAULT_DIV_YIELD.get(ysym, 0.0), asof, opts, source="NASDAQ",
               quote_time=asof, roots={str(a): int(b) for a, b in opts["root"].value_counts().items()})
    ch.captured = asof
    return ch


if __name__ == "__main__":
    from engine import chain_quality
    for s in ("QQQ", "NDX"):
        c = fetch_close_chain(s)
        print(s, c.spot, c.asof, len(c.options), c.roots, chain_quality(c))
