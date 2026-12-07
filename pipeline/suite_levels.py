"""GEX Suite-style levels from the GEX session's output (NDX+QQQ, priced in NDX points).

Reads   gex/output/NASDAQ_NDX_QQQ_levels.json, *_by_strike.csv (combined, NDX, QQQ),
        gex/output/NASDAQ_NDX_QQQ_contracts.csv (front expiry, OI + volume)
        gex_history/otex_gex_history.txt (persistence over past sessions)
Writes  gex_history/suite_latest.txt  -> one META line, read by log_gex_history.py

Levels (types, as read by GEX_Levels.pine)
  F  / CW  / PW      Gamma Flip, Call Wall (>= spot), Put Wall (<= spot)    all expiries
  F0 / CW0 / PW0     same for the front expiry; label "0DTE" when it expires on the session
                     the snapshot is made for. Weighted by OI + today's volume.
  G1..G10            ranked |net GEX| strikes of the combined NDX+QQQ chain within +-8% of
                     spot, walls and flip excluded                          (GEX Suite "GEX Levels 1-10")
  L1..L5             same ranking on a second, independent chain (default: NDX only)
                                                                            (GEX Suite "Secondary Levels")
Tier (4th field, 0-3 -> "", [+], [++], [+++]): how many independent sources agree on the price
  (NDX-only, QQQ-only, front expiry, persistence in >= 3 of the last 5 sessions);
  2 sources -> 1, 3 -> 2, 4 -> 3. GEX Suite's own thresholds are not published: this is our rule.

Token format:  price|info|type|tier     (info = signed GEX, or the front-expiry label)
Usage:  python suite_levels.py [--secondary ndx|qqq] [--window 8] [--n 10]
Does not modify anything inside gex/.
"""
import argparse
import json
import math
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "gex" / "output"
HIST = ROOT / "gex_history" / "otex_gex_history.txt"
DEST = ROOT / "gex_history" / "suite_latest.txt"
STATUS = ROOT / "gex_history" / "suite_status.json"   # status + capture time, read by export_site.py
REPORT = OUT / "run_report.json"
# Statuses written by run.py whose data is usable. Yahoo blanks open interest outside New York hours,
# so run.py only keeps chains captured while New York is open:
#   DELAYED  = live New York data (~15 min behind)   CLOSE = last New York close   SNAPSHOT = older saved NY data
GOOD = {"DELAYED", "CLOSE", "SNAPSHOT", "OK", "LIVE"}
NY = ZoneInfo("America/New_York")
BIN = 25.0
RATE = 0.04


def session_of(ep_ms: int) -> date:
    """Session a snapshot is for: before 16:00 ET on a weekday -> that day, else next weekday."""
    t = datetime.fromtimestamp(ep_ms / 1000, NY)
    d = t.date() + (timedelta(days=1) if t.hour >= 16 else timedelta(0))
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def fmt_gex(v: float) -> str:
    a = abs(v)
    s = f"{a / 1e9:.2f}B" if a >= 1e9 * 0.995 or a >= 1e8 else f"{a / 1e6:.0f}M"
    return ("+" if v >= 0 else "-") + s


def binned(t: pd.DataFrame, scale: float = 1.0) -> pd.DataFrame:
    """Strike table -> 25-point NDX bins (after scaling QQQ strikes by scale)."""
    t = t.copy()
    t["strike"] = np.round(t["strike"] * scale / BIN) * BIN
    return t.groupby("strike", as_index=False)[["call_gex", "put_gex", "net_gex"]].sum()


def walls(t: pd.DataFrame, S: float, band: float = 0.12):
    """Call wall: largest call GEX at/above spot. Put wall: largest put GEX at/below spot."""
    n = t[(t["strike"] > S * (1 - band)) & (t["strike"] < S * (1 + band))]
    up, dn = n[n["strike"] >= S], n[n["strike"] <= S]
    cw = float(up.loc[up["call_gex"].idxmax(), "strike"]) if len(up) and up["call_gex"].max() > 0 else None
    pw = float(dn.loc[dn["put_gex"].idxmin(), "strike"]) if len(dn) and dn["put_gex"].min() < 0 else None
    return cw, pw


def ranked(t: pd.DataFrame, S: float, window_pct: float, n: int, exclude):
    """Top-n bins by |net GEX| within +-window of spot, skipping bins near the excluded prices."""
    w = t[(t["strike"] > S * (1 - window_pct / 100)) & (t["strike"] < S * (1 + window_pct / 100))].copy()
    ex = [x for x in exclude if x is not None]
    if ex:
        w = w[~w["strike"].apply(lambda k: any(abs(k - x) < BIN * 0.99 for x in ex))]
    w["abs"] = w["net_gex"].abs()
    w["dist"] = (w["strike"] - S).abs()
    w = w[w["abs"] > 0].sort_values(["abs", "dist"], ascending=[False, True]).head(n)
    return [(float(r.strike), float(r.net_gex)) for r in w.itertuples()]


def bs_gamma(S, K, T, sig, q):
    sq = sig * np.sqrt(T)
    d1 = (np.log(S / K) + (RATE - q + 0.5 * sig * sig) * T) / sq
    return np.exp(-q * T) * np.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi) / (S * sq)


def front_levels(S: float, lam: float, target: date):
    """Front-expiry flip / walls / top-5 with weight = OI + volume (QQQ volume / lam, like its OI)."""
    c = pd.read_csv(OUT / "NASDAQ_NDX_QQQ_contracts.csv")
    c["expiry"] = pd.to_datetime(c["expiry"]).dt.date
    fe = c["expiry"].min()
    f = c[c["expiry"] == fe].copy()
    f = f[(f["iv"] > 0) & (f["T"] > 0)]
    vol = f["volume"].fillna(0).to_numpy() * np.where(f["src"] == "QQQ", 1 / lam, 1.0)
    w = f["oi"].fillna(0).to_numpy() + vol
    K, T, sig, q = (f[k].to_numpy(dtype=float) for k in ("strike", "T", "iv", "q"))
    sign, mult = f["sign"].to_numpy(dtype=float), f["mult"].to_numpy(dtype=float)

    def gex(x):
        return sign * bs_gamma(x, K, T, sig, q) * w * mult * x * x * 0.01

    f["gexw"] = gex(S)
    f["strike"] = f["kbin"]
    t = f.assign(call_gex=np.where(f["sign"] > 0, f["gexw"], 0.0), put_gex=np.where(f["sign"] < 0, f["gexw"], 0.0),
                 net_gex=f["gexw"]).groupby("strike", as_index=False)[["call_gex", "put_gex", "net_gex"]].sum()
    grid = np.linspace(S * 0.97, S * 1.03, 241)
    y = np.array([gex(x).sum() for x in grid])
    idx = np.where(np.sign(y[:-1]) * np.sign(y[1:]) < 0)[0]
    flips = [grid[i] - y[i] * (grid[i + 1] - grid[i]) / (y[i + 1] - y[i]) for i in idx]
    flip = float(min(flips, key=lambda v: abs(v - S))) if flips else None
    cw, pw = walls(t, S, band=0.05)
    top = ranked(t, S, 3.0, 5, [cw, pw, flip])
    label = "0DTE" if fe == target else fe.strftime("%b%d")
    return {"flip": flip, "cw": cw, "pw": pw, "top": top, "label": label, "table": t}


def persistent_prices(target: date, sessions: int = 5, need: int = 3, tol: float = BIN):
    """Prices among the combined G/N/CW/PW levels of >= need of the last `sessions` sessions before target."""
    if not HIST.exists():
        return []
    by = {}
    for line in HIST.read_text(encoding="utf-8").splitlines():
        if not line.startswith("META|"):
            continue
        toks = line.strip().split(";")
        m = toks[0].split("|")
        if len(m) < 8 or "NDX+QQQ" not in m[1] or not m[3].isdigit():
            continue
        ep = int(m[3])
        d = session_of(ep)
        if d >= target:
            continue
        by.setdefault(d, []).append((ep, toks[1:]))
    days = sorted(by)[-sessions:]
    sets = []
    for d in days:
        snaps = sorted(by[d])
        open_ms = datetime.combine(d, time(9, 30), tzinfo=NY).timestamp() * 1000
        pre = [s for s in snaps if s[0] <= open_ms]
        toks = (pre[-1] if pre else snaps[0])[1]
        ps = set()
        for tk in toks:
            f = tk.split("|")
            if len(f) >= 3 and (f[2][:1] in ("G", "N") or f[2] in ("CW", "PW")):
                try:
                    ps.add(round(float(f[0]) / BIN) * BIN)
                except ValueError:
                    pass
        sets.append(ps)
    allp = set().union(*sets) if sets else set()
    return [p for p in allp if sum(any(abs(p - x) <= tol for x in s) for s in sets) >= need]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--secondary", choices=["ndx", "qqq"], default="ndx", help="chain for the λ levels")
    ap.add_argument("--window", type=float, default=8.0, help="ranked levels within +-this %% of spot")
    ap.add_argument("--n", type=int, default=10, help="number of Γ levels")
    a = ap.parse_args()

    rep = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    run_status = str(rep.get("status", "")).upper()
    if run_status not in GOOD or not (OUT / "NASDAQ_NDX_QQQ_levels.json").exists():
        print(f"NO VALID DATA (run status {run_status or 'missing'}) - suite levels not written. "
              "Valid levels need New York data (09:30-16:00 ET).")
        return 2
    caps = [v.get("captured") for v in rep.get("symbols", {}).values() if v.get("captured")]
    captured = min(datetime.fromisoformat(c) for c in caps).astimezone(NY) if caps else None

    lv = json.loads((OUT / "NASDAQ_NDX_QQQ_levels.json").read_text())
    ndx_j = json.loads((OUT / "NDX_levels.json").read_text())
    qqq_j = json.loads((OUT / "QQQ_levels.json").read_text())
    S = float(lv["spot"])
    lam = S / float(qqq_j["spot"])
    asof = datetime.fromisoformat(lv["asof"]).astimezone(NY)
    ep = int(asof.timestamp() * 1000)
    target = session_of(ep)
    tol = max(BIN, S * 0.001)

    comb = binned(pd.read_csv(OUT / "NASDAQ_NDX_QQQ_by_strike.csv"))
    ndx = binned(pd.read_csv(OUT / "NDX_by_strike.csv"))
    qqq = binned(pd.read_csv(OUT / "QQQ_by_strike.csv"), lam)

    flip = lv.get("zero_gamma")
    cw, pw = walls(comb, S)
    G = ranked(comb, S, a.window, a.n, [cw, pw, flip])

    def source(t, fl):
        c, p = walls(t, S)
        return [x for x in [c, p, fl] if x is not None] + [k for k, _ in ranked(t, S, a.window, 10, [c, p, fl])]

    ndx_flip = ndx_j.get("zero_gamma")
    qqq_flip = qqq_j["zero_gamma"] * lam if qqq_j.get("zero_gamma") else None
    src_ndx, src_qqq = source(ndx, ndx_flip), source(qqq, qqq_flip)
    sec_t, sec_flip = (ndx, ndx_flip) if a.secondary == "ndx" else (qqq, qqq_flip)
    sc, sp = walls(sec_t, S)
    L = ranked(sec_t, S, a.window, 5, [sc, sp, sec_flip])

    fr = front_levels(S, lam, target)
    src_front = [x for x in [fr["flip"], fr["cw"], fr["pw"]] if x is not None] + [k for k, _ in fr["top"]]
    src_pers = persistent_prices(target)
    # The combined chain is ~90% QQQ, so it is not counted as a source of its own.
    sources = [src_ndx, src_qqq, src_front, src_pers]

    def tier(p):
        n = sum(any(abs(p - x) <= tol for x in s) for s in sources)
        return max(0, min(3, n - 1))

    gex_at = dict(zip(comb["strike"], comb["net_gex"]))
    sec_at = dict(zip(sec_t["strike"], sec_t["net_gex"]))
    toks = []

    def add(p, info, typ):
        if p is not None:
            toks.append(f"{p:.2f}|{info}|{typ}|{tier(p)}")

    add(flip, "", "F")
    add(cw, fmt_gex(gex_at.get(cw, 0.0)), "CW")
    add(pw, fmt_gex(gex_at.get(pw, 0.0)), "PW")
    add(fr["flip"], fr["label"], "F0")
    add(fr["cw"], fr["label"], "CW0")
    add(fr["pw"], fr["label"], "PW0")
    for i, (k, g) in enumerate(G, 1):
        add(k, fmt_gex(g), f"G{i}")
    for i, (k, g) in enumerate(L, 1):
        add(k, fmt_gex(sec_at.get(k, g)), f"L{i}")

    status = run_status
    src = str(rep.get("source", "YAHOO")).upper()
    meta = (f"META|NDX+QQQ suite|{asof:%Y-%m-%d %H:%M} ET|{ep}|{fmt_gex(lv['total_gex'])}|{lv['regime']}"
            f"|{src}|{status}")
    line = ";".join([meta] + toks)
    DEST.parent.mkdir(exist_ok=True)
    DEST.write_text(line + "\n", encoding="utf-8")
    STATUS.write_text(json.dumps({
        "status": status, "source": src, "asof_epoch_ms": ep,
        "captured": captured.isoformat() if captured else None,
        "captured_et": f"{captured:%a %Y-%m-%d %H:%M} ET" if captured else None,
    }, indent=1), encoding="utf-8")

    print(f"Suite levels for session {target} (spot {S:.0f}, λ {lam:.4f}, {status}, front {fr['label']}):")
    for tk in toks:
        p, info, typ, t = tk.split("|")
        print(f"  {typ:4s} {float(p):10.2f}  {info:8s} {'[' + '+' * int(t) + ']' if int(t) else ''}")
    print(f"Persistent prices from history: {len(src_pers)}   -> {DEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
