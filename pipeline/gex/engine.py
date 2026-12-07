"""
GEX engine: dealer Gamma Exposure from a live option chain.

Method (per contract):
    gamma   = Black-Scholes-Merton gamma (continuous dividend yield q, rate r)
    GEX     = gamma * OI * 100 * S^2 * 0.01          ($ delta change per 1% move)
    sign    = +1 for calls, -1 for puts              (standard dealer convention:
                                                      dealers long calls / short puts)

Precision choices:
    * IV is re-derived from the bid/ask mid with a vectorised BSM inversion
      (Yahoo's own IV field is noisy). Falls back to Yahoo IV only if the mid is unusable.
    * For each (expiry, strike) the OTM option's IV is used for BOTH call and put,
      which removes early-exercise / parity noise from ITM American quotes.
    * Time to expiry is measured to 16:00 America/New_York in minutes, floored at 15 min
      so 0DTE gamma stays finite.
    * Zero-gamma flip is found by re-pricing the WHOLE chain's gamma across a grid of
      hypothetical spot prices (not by interpolating per-strike bars).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd


class norm:
    """Standard normal pdf/cdf in pure numpy (no scipy).
    cdf uses W. J. Cody-grade erfc rational approximation (|err| < 1.2e-7)."""

    @staticmethod
    def pdf(x):
        return np.exp(-0.5 * np.square(x)) / math.sqrt(2 * math.pi)

    @staticmethod
    def cdf(x):
        x = np.asarray(x, float)
        z = np.abs(x) / math.sqrt(2)
        t = 1.0 / (1.0 + 0.5 * z)
        # Numerical Recipes erfc (Chebyshev fit), fractional error < 1.2e-7 everywhere
        erfc = t * np.exp(-z * z - 1.26551223 + t * (1.00002368 + t * (0.37409196 + t * (0.09678418 + t * (
            -0.18628806 + t * (0.27886807 + t * (-1.13520398 + t * (1.48851587 + t * (
                -0.82215223 + t * 0.17087277)))))))))
        return np.where(x >= 0, 1.0 - 0.5 * erfc, 0.5 * erfc)

NY = ZoneInfo("America/New_York")
MIN_YEARS = 15 / (365 * 24 * 60)  # 15-minute floor
SYMBOL_MAP = {"NDX": "^NDX", "SPX": "^SPX", "RUT": "^RUT", "XSP": "^XSP"}
AM_SETTLED_ROOTS = {"NDX", "SPX", "RUT"}
DEFAULT_DIV_YIELD = {"QQQ": 0.006, "^NDX": 0.007, "SPY": 0.013, "^SPX": 0.013}


# --------------------------------------------------------------------------- math
def bsm_price(S, K, T, r, q, sigma, is_call):
    sqrtT = np.sqrt(T)
    d1 = (np.log(S / K) + (r - q + 0.5 * sigma**2) * T) / (sigma * sqrtT)
    d2 = d1 - sigma * sqrtT
    call = S * np.exp(-q * T) * norm.cdf(d1) - K * np.exp(-r * T) * norm.cdf(d2)
    put = K * np.exp(-r * T) * norm.cdf(-d2) - S * np.exp(-q * T) * norm.cdf(-d1)
    return np.where(is_call, call, put)


def bsm_gamma(S, K, T, r, q, sigma):
    sqrtT = np.sqrt(T)
    d1 = (np.log(S / K) + (r - q + 0.5 * sigma**2) * T) / (sigma * sqrtT)
    return np.exp(-q * T) * norm.pdf(d1) / (S * sigma * sqrtT)


def implied_vol(price, S, K, T, r, q, is_call, lo=0.005, hi=5.0, iters=80):
    """Vectorised bisection. Returns NaN where no solution exists in [lo, hi]."""
    price = np.asarray(price, float)
    lo_v = np.full_like(price, lo)
    hi_v = np.full_like(price, hi)
    p_lo = bsm_price(S, K, T, r, q, lo_v, is_call)
    p_hi = bsm_price(S, K, T, r, q, hi_v, is_call)
    valid = (price > p_lo) & (price < p_hi)
    for _ in range(iters):
        mid = 0.5 * (lo_v + hi_v)
        p = bsm_price(S, K, T, r, q, mid, is_call)
        above = p > price
        hi_v = np.where(above, mid, hi_v)
        lo_v = np.where(above, lo_v, mid)
    out = 0.5 * (lo_v + hi_v)
    return np.where(valid, out, np.nan)


# --------------------------------------------------------------------------- data
@dataclass
class Chain:
    symbol: str
    spot: float
    rate: float
    div_yield: float
    asof: datetime
    options: pd.DataFrame  # columns: expiry, strike, type, oi, volume, bid, ask, yahoo_iv
    notes: list[str] = field(default_factory=list)
    # optional columns: expiry_dt (tz-aware), iv_src (provider vol), gamma_src, mult (contract size)
    source: str = "YAHOO"
    flags: list[str] = field(default_factory=list)
    quote_time: datetime | None = None
    greeks_age_min: float | None = None
    roots: dict = field(default_factory=dict)


def _risk_free_rate(yf) -> float:
    try:
        irx = yf.Ticker("^IRX").history(period="5d")["Close"].dropna()
        return float(irx.iloc[-1]) / 100.0
    except Exception:
        return 0.04


def fetch_chain(symbol: str, max_dte: int = 90, div_yield: float | None = None) -> Chain:
    import yfinance as yf

    ysym = SYMBOL_MAP.get(symbol.upper(), symbol.upper())
    tk = yf.Ticker(ysym)

    hist = tk.history(period="5d", interval="1m", prepost=False)
    if hist.empty:
        hist = tk.history(period="5d")
    closes = hist["Close"].dropna()
    spot = float(closes.iloc[-1])
    spot_time = closes.index[-1].to_pydatetime().astimezone(NY)

    now = datetime.now(NY)
    frames = []
    for exp in tk.options:
        exp_d = datetime.strptime(exp, "%Y-%m-%d").date()
        if (exp_d - now.date()).days > max_dte or exp_d < now.date():
            continue
        oc = tk.option_chain(exp)
        for df, typ in ((oc.calls, "C"), (oc.puts, "P")):
            if df.empty:
                continue
            root = df["contractSymbol"].str.extract(r"^([A-Z]+)\d{6}[CP]", expand=False).fillna(ysym.lstrip("^"))
            # AM-settled standard monthlies (NDX/SPX/RUT root, 3rd Friday) stop at 09:30 ET, others at 16:00
            third_fri = exp_d.weekday() == 4 and 15 <= exp_d.day <= 21
            am = root.isin(AM_SETTLED_ROOTS) & third_fri
            close_t = datetime.combine(exp_d, time(16, 0), tzinfo=NY)
            open_t = datetime.combine(exp_d, time(9, 30), tzinfo=NY)
            frames.append(pd.DataFrame({
                "expiry": exp_d,
                "expiry_dt": [open_t if a else close_t for a in am],
                "root": root,
                "strike": df["strike"].astype(float),
                "type": typ,
                "oi": df["openInterest"].fillna(0).astype(float),
                "volume": df["volume"].fillna(0).astype(float),
                "bid": df["bid"].fillna(0).astype(float),
                "ask": df["ask"].fillna(0).astype(float),
                "yahoo_iv": df["impliedVolatility"].astype(float),
            }))
    if not frames:
        raise RuntimeError(f"No option expirations within {max_dte} days for {ysym}")

    q = div_yield if div_yield is not None else DEFAULT_DIV_YIELD.get(ysym, 0.0)
    opts = pd.concat(frames, ignore_index=True)
    return Chain(ysym, spot, _risk_free_rate(yf), q, now, opts, quote_time=spot_time,
                 roots={str(k): int(v) for k, v in opts["root"].value_counts().items()})


def chain_quality(chain: Chain, band: float = 0.05) -> dict:
    """Is this chain usable? Yahoo blanks open interest and bid/ask outside New York hours
    (seen 2026-12-07 03:00 ET: 0% of contracts had OI or a bid). Checks contracts within +-5% of spot."""
    d = chain.options[(chain.options["strike"] - chain.spot).abs() <= band * chain.spot]
    n = len(d)
    oi = float((d["oi"] > 0).mean()) if n else 0.0
    bid = float((d["bid"] > 0).mean()) if n else 0.0
    return {"n_near": n, "oi_share": round(oi, 3), "bid_share": round(bid, 3),
            "ok": n >= 50 and oi >= 0.30 and bid >= 0.30}


# --------------------------------------------------------------------------- core
def _years_to_expiry(expiry, now: datetime) -> float:
    close = datetime.combine(expiry, time(16, 0), tzinfo=NY)
    return max((close - now).total_seconds() / (365 * 24 * 3600), MIN_YEARS)


def prepare(chain: Chain) -> pd.DataFrame:
    df = chain.options.copy()
    S, r, q = chain.spot, chain.rate, chain.div_yield
    if "expiry_dt" not in df:
        df["expiry_dt"] = df["expiry"].map(lambda e: datetime.combine(e, time(16, 0), tzinfo=NY))
    expired = df["expiry_dt"] <= chain.asof
    if expired.any():
        chain.notes.append(f"{int(expired.sum())} expired contracts excluded")
        df = df[~expired].copy()
    df["T"] = ((df["expiry_dt"] - chain.asof).map(lambda d: d.total_seconds()) / (365.25 * 24 * 3600)).clip(lower=MIN_YEARS)
    df["dte"] = df["expiry"].map(lambda e: (e - chain.asof.date()).days)
    if "mult" not in df:
        df["mult"] = 100.0

    if "iv_src" in df:  # provider (ORATS) vol: use as-is, no re-derivation (SPEC §2.3)
        df["iv"] = df["iv_src"].where((df["iv_src"] > 0.01) & (df["iv_src"] < 5))
        dropped = int(df["iv"].isna().sum())
        if dropped:
            chain.notes.append(f"{dropped} contracts without provider IV excluded")
        df = df[df["iv"].notna() & (df["oi"] > 0)].copy()
        df["sign"] = np.where(df["type"] == "C", 1.0, -1.0)
        return df.reset_index(drop=True)

    is_call = (df["type"] == "C").to_numpy()
    mid = np.where((df["bid"] > 0) & (df["ask"] >= df["bid"]), 0.5 * (df["bid"] + df["ask"]), np.nan)
    iv_mid = implied_vol(mid, S, df["strike"].to_numpy(), df["T"].to_numpy(), r, q, is_call)
    y_iv = df["yahoo_iv"].where((df["yahoo_iv"] > 0.01) & (df["yahoo_iv"] < 5))
    df["iv_raw"] = np.where(np.isnan(iv_mid), y_iv, iv_mid)

    # OTM-side IV for both legs of each (expiry, strike)
    df["otm"] = np.where(is_call, df["strike"] >= S, df["strike"] < S)
    otm_iv = df[df["otm"]].groupby(["expiry", "strike"])["iv_raw"].mean()
    key = pd.MultiIndex.from_frame(df[["expiry", "strike"]])
    df["iv"] = otm_iv.reindex(key).to_numpy()
    df["iv"] = df["iv"].fillna(df["iv_raw"])

    # smooth gaps: interpolate IV across strikes within each expiry
    df = df.sort_values(["expiry", "strike"])
    df["iv"] = df.groupby("expiry")["iv"].transform(
        lambda s: s.interpolate(limit_direction="both"))

    dropped = int(df["iv"].isna().sum())
    if dropped:
        chain.notes.append(f"{dropped} contracts dropped (no usable IV)")
    df = df[df["iv"].notna() & (df["oi"] > 0)].copy()
    df["sign"] = np.where(df["type"] == "C", 1.0, -1.0)
    return df.reset_index(drop=True)




def gex_at(df: pd.DataFrame, S: float, r: float, q: float) -> np.ndarray:
    """Signed $GEX per 1% move for every contract, evaluated at spot S.
    A per-contract 'q' column (used for combined chains) overrides the scalar q."""
    qv = df["q"].to_numpy() if "q" in df else q
    g = bsm_gamma(S, df["strike"].to_numpy(), df["T"].to_numpy(), r, qv, df["iv"].to_numpy())
    return df["sign"].to_numpy() * g * df["oi"].to_numpy() * df["mult"].to_numpy() * S * S * 0.01


@dataclass
class GexResult:
    symbol: str
    spot: float
    asof: datetime
    rate: float
    div_yield: float
    total_gex: float
    by_strike: pd.DataFrame
    by_expiry: pd.DataFrame
    profile: pd.DataFrame
    levels: dict
    contracts: pd.DataFrame
    notes: list[str]


def gamma_check(chain: Chain) -> dict | None:
    """V1: our BSM gamma at spot vs provider gamma (contracts with provider gamma > 1e-4)."""
    df = prepare(chain)
    if "gamma_src" not in df:
        return None
    d = df[df["gamma_src"].notna() & (df["gamma_src"] > 1e-4)]
    if not len(d):
        return None
    ours = bsm_gamma(chain.spot, d["strike"].to_numpy(), d["T"].to_numpy(), chain.rate,
                     chain.div_yield, d["iv"].to_numpy())
    rel = np.abs(ours / d["gamma_src"].to_numpy() - 1)
    return {"n": int(len(d)), "median_rel_err": float(np.median(rel)), "p95_rel_err": float(np.percentile(rel, 95))}


def compute(chain: Chain, **kw) -> GexResult:
    return compute_df(prepare(chain), chain.symbol, chain.spot, chain.asof, chain.rate,
                      chain.div_yield, chain.notes, **kw)


def combine_nasdaq(qqq: Chain, ndx: Chain, **kw) -> GexResult:
    """QQQ + NDX in NDX points. QQQ contracts are rescaled by lam = NDX/QQQ:
    strike*lam, OI/lam. BSM gamma is homogeneous (G(lS,lK) = G(S,K)/l), so each
    contract keeps exactly the same $GEX and the same re-priced profile."""
    lam = ndx.spot / qqq.spot
    dq, dn = prepare(qqq), prepare(ndx)
    dq["strike"] = dq["strike"] * lam
    dq["oi"] = dq["oi"] / lam
    dq["q"], dn["q"] = qqq.div_yield, ndx.div_yield
    dq["src"], dn["src"] = "QQQ", "NDX"
    df = pd.concat([dn, dq], ignore_index=True)
    notes = qqq.notes + ndx.notes + [f"QQQ mapped to NDX points x{lam:.4f}"]
    return compute_df(df, "NASDAQ (NDX+QQQ)", ndx.spot, ndx.asof, ndx.rate, ndx.div_yield,
                      notes, strike_bin=kw.pop("strike_bin", 25.0), **kw)


def compute_df(df: pd.DataFrame, symbol: str, S: float, asof: datetime, r: float, q: float,
               notes: list[str], strike_band: float = 0.12, profile_band: float = 0.10,
               profile_steps: int = 401, strike_bin: float | None = None, n_nodes: int = 5) -> GexResult:
    df = df.copy()
    df["gex"] = gex_at(df, S, r, q)
    total = float(df["gex"].sum())
    df["kbin"] = (np.round(df["strike"] / strike_bin) * strike_bin) if strike_bin else df["strike"]

    front_exp = df["expiry"].min()
    front = (df["expiry"] == front_exp).to_numpy()
    front_dte = int(df.loc[front, "dte"].iloc[0])
    front_label = "0DTE" if front_dte == 0 else f"{front_exp:%b %d}"

    # ---- per strike
    def strike_table(d):
        piv = d.pivot_table(index="kbin", columns="type", values=["gex", "oi"], aggfunc="sum").fillna(0)
        t = pd.DataFrame(index=piv.index)
        t["call_gex"] = piv["gex"]["C"] if ("gex", "C") in piv else 0.0
        t["put_gex"] = piv["gex"]["P"] if ("gex", "P") in piv else 0.0
        t["net_gex"] = t["call_gex"] + t["put_gex"]
        t["call_oi"] = piv["oi"]["C"] if ("oi", "C") in piv else 0.0
        t["put_oi"] = piv["oi"]["P"] if ("oi", "P") in piv else 0.0
        t.index.name = "strike"
        return t.reset_index()

    by_strike = strike_table(df)
    band = lambda t: t[(t["strike"] > S * (1 - strike_band)) & (t["strike"] < S * (1 + strike_band))]
    near, near_f = band(by_strike), band(strike_table(df[front]))

    # ---- per expiry
    by_expiry = df.groupby("expiry").agg(
        dte=("dte", "first"), net_gex=("gex", "sum"),
        call_gex=("gex", lambda s: s[s > 0].sum()), put_gex=("gex", lambda s: s[s < 0].sum()),
        oi=("oi", "sum")).reset_index()

    # ---- profile across hypothetical spot (full re-pricing)
    grid = np.linspace(S * (1 - profile_band), S * (1 + profile_band), profile_steps)
    rows = []
    for x in grid:
        g = gex_at(df, x, r, q)
        rows.append((g.sum(), g[~front].sum(), g[front].sum()))
    profile = pd.DataFrame(rows, columns=["gex", "gex_ex_front", "gex_front"])
    profile.insert(0, "spot", grid)

    def crossings(col):
        """All sign changes of the profile, linearly interpolated (SPEC §2.7)."""
        y = profile[col].to_numpy()
        idx = np.where(np.sign(y[:-1]) * np.sign(y[1:]) < 0)[0]
        return [float(grid[i] - y[i] * (grid[i + 1] - grid[i]) / (y[i + 1] - y[i])) for i in idx]

    def nearest(xs):
        return min(xs, key=lambda v: abs(v - S)) if xs else None

    def pick(t, col, largest=True):
        """Extreme bin; ties -> nearest to spot, then lower strike (SPEC §2.7)."""
        if not len(t):
            return None
        best = t[col].max() if largest else t[col].min()
        if (largest and best <= 0) or (not largest and best >= 0):
            return None
        c = t[np.isclose(t[col], best, rtol=1e-12, atol=0)]
        c = c.assign(_d=(c["strike"] - S).abs()).sort_values(["_d", "strike"])
        return float(c["strike"].iloc[0])

    flips, flips_f = crossings("gex"), crossings("gex_front")
    levels = {
        "spot": S,
        "zero_gamma": nearest(flips), "zero_gamma_all": flips,
        "zero_gamma_front": nearest(flips_f),
        "front_expiry": str(front_exp), "front_label": front_label,
        "call_wall": pick(near, "call_gex", True),
        "put_wall": pick(near, "put_gex", False),
        "call_wall_front": pick(near_f, "call_gex", True),
        "put_wall_front": pick(near_f, "put_gex", False),
        "abs_gamma_strike": float(near.loc[near["net_gex"].abs().idxmax(), "strike"]) if len(near) else None,
    }
    # ranked levels: |net| within ±5% of spot, walls excluded, ties -> nearest spot then lower strike
    walls = {levels["call_wall"], levels["put_wall"]}
    nodes_src = near[(near["strike"] > S * 0.95) & (near["strike"] < S * 1.05) & ~near["strike"].isin(walls)]
    nodes = (nodes_src.assign(_a=-nodes_src["net_gex"].abs(), _d=(nodes_src["strike"] - S).abs())
             .sort_values(["_a", "_d", "strike"]).head(n_nodes))
    levels["nodes"] = [{"strike": float(k), "net_gex": float(v)} for k, v in zip(nodes["strike"], nodes["net_gex"])]

    levels["total_gex"] = total
    levels["regime"] = "POSITIVE" if total > 0 else "NEGATIVE"
    zg = levels["zero_gamma"]
    levels["spot_vs_flip_pct"] = (S / zg - 1) * 100 if zg else None
    levels["share_front_pct"] = float(np.abs(df.loc[front, "gex"]).sum() / np.abs(df["gex"]).sum() * 100)

    return GexResult(symbol, S, asof, r, q, total, by_strike, by_expiry, profile, levels, df, notes)
