"""
Session snapshots of the option chain (Yahoo path).

Why: Yahoo blanks open interest and bid/ask outside New York hours, so a chain fetched during the
London session is unusable. While New York is open we save each good chain together with the IV we
solved from its bid/ask mids. Outside New York hours the levels are recomputed from the latest saved
chain: same open interest and IV, contracts that have expired since are dropped, time to expiry is
measured from now. The levels are labelled with the time the data was captured, never with "now".

Files: output/snapshots/<NY date>/<SYM>_<HHMM>.csv.gz + .json (meta), output/snapshots/latest_<SYM>.json
"""
from __future__ import annotations

import copy
import json
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from engine import NY, Chain, prepare

KEEP_DAYS = 30
COLS = ["expiry", "expiry_dt", "root", "strike", "type", "oi", "volume", "bid", "ask", "yahoo_iv", "iv"]


def _tag(symbol: str) -> str:
    return symbol.replace("^", "")


def save(chain: Chain, base: Path) -> Path:
    """Save a good live chain plus its solved IV (from the same prepare() the levels use)."""
    c = copy.copy(chain)
    c.notes = []  # keep the live chain's notes free of duplicates
    df = prepare(c)  # drops expired / OI=0 / no-IV contracts; adds iv
    day = base / f"{chain.asof:%Y-%m-%d}"
    day.mkdir(parents=True, exist_ok=True)
    stem = day / f"{_tag(chain.symbol)}_{chain.asof:%H%M}"
    df[[c for c in COLS if c in df]].to_csv(stem.with_suffix(".csv.gz"), index=False, compression="gzip")
    meta = {"symbol": chain.symbol, "spot": chain.spot, "rate": chain.rate, "div_yield": chain.div_yield,
            "captured": chain.asof.isoformat(),
            "spot_time": chain.quote_time.isoformat() if chain.quote_time else None,
            "contracts": int(len(df)), "roots": chain.roots, "file": stem.with_suffix(".csv.gz").name}
    stem.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (base / f"latest_{_tag(chain.symbol)}.json").write_text(
        json.dumps({**meta, "dir": day.name}, indent=2), encoding="utf-8")
    _prune(base)
    return stem


def latest_meta(symbol: str, base: Path) -> dict | None:
    p = base / f"latest_{_tag(symbol)}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def load(symbol: str, base: Path, now: datetime) -> Chain | None:
    """Latest snapshot as a Chain priced at `now` (IV kept from capture time, sticky-strike)."""
    m = latest_meta(symbol, base)
    if not m:
        return None
    df = pd.read_csv(base / m["dir"] / m["file"])
    df["expiry"] = pd.to_datetime(df["expiry"]).dt.date
    df["expiry_dt"] = pd.to_datetime(df["expiry_dt"], utc=True).dt.tz_convert(NY)
    df["iv_src"] = df.pop("iv")
    captured = datetime.fromisoformat(m["captured"])
    ch = Chain(m["symbol"], float(m["spot"]), float(m["rate"]), float(m["div_yield"]), now, df,
               source="YAHOO", quote_time=datetime.fromisoformat(m["spot_time"]) if m.get("spot_time") else captured,
               roots=m.get("roots", {}))
    ch.notes.append(f"data captured {captured:%a %Y-%m-%d %H:%M} ET (snapshot)")
    ch.captured = captured
    return ch


def _prune(base: Path):
    cutoff = date.today() - timedelta(days=KEEP_DAYS)
    for d in base.iterdir():
        if d.is_dir():
            try:
                if datetime.strptime(d.name, "%Y-%m-%d").date() < cutoff:
                    shutil.rmtree(d)
            except ValueError:
                pass
