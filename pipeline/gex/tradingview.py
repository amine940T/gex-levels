"""Turn a GexResult into the level string the Pine Script indicator reads.

Format (one string, paste into the indicator's "Levels" box):
    META|<name>|<asof>|<net GEX>|<regime>;<price>|<label>|<type>;...
types: F flip, F0 front-expiry flip, CW/PW walls, CW0/PW0 front-expiry walls, N+/N- GEX nodes
"""
from __future__ import annotations

from engine import GexResult


def _bn(x):
    return f"{x/1e9:+.2f}B" if abs(x) >= 1e8 else f"{x/1e6:+.0f}M"


def level_list(res: GexResult, decimals: int = 2) -> list[tuple[float, str, str]]:
    L = res.levels
    fl = L["front_label"]
    out = []

    def add(p, label, typ):
        if p is None:
            return
        p = round(p, decimals)
        for i, (q, lab, t) in enumerate(out):
            if abs(p - q) < 1e-9:  # same price: merge into one zone, keep the first (more important) type
                out[i] = (q, f"{lab} / {label}", t)
                return
        out.append((p, label, typ))

    add(L["zero_gamma"], "Gamma Flip", "F")
    add(L["zero_gamma_front"], f"Gamma Flip {fl}", "F0")
    add(L["call_wall"], "Call Wall", "CW")
    add(L["put_wall"], "Put Wall", "PW")
    add(L["call_wall_front"], f"Call Wall {fl}", "CW0")
    add(L["put_wall_front"], f"Put Wall {fl}", "PW0")
    taken = {p for p, _, _ in out}
    k = 0
    for n in L["nodes"]:
        if round(n["strike"], decimals) in taken:
            continue
        k += 1
        sign = "+" if n["net_gex"] > 0 else "-"
        add(n["strike"], f"G{k} ({sign}) {_bn(n['net_gex'])}", "N" + sign)
    return out


def status_of(flags: list[str]) -> str:
    """SPEC §2.8: OK / DELAYED (only delayed quotes) / CHECK (any other flag)."""
    if not flags:
        return "OK"
    return "DELAYED" if all(f.startswith("DELAYED_QUOTE") for f in flags) else "CHECK"


def level_string(res: GexResult, decimals: int = 2, source: str = "YAHOO", status: str = "RESEARCH",
                 data_time=None) -> str:
    """META|name|data time ET|data epoch ms|net GEX|regime|source|status;price|label|type;...
    data_time = when the option data was captured (defaults to the calculation time)."""
    t = data_time or res.asof
    epoch_ms = int(t.timestamp() * 1000)
    meta = (f"META|{res.symbol}|{t:%Y-%m-%d %H:%M} ET|{epoch_ms}|{_bn(res.total_gex)}|"
            f"{res.levels['regime']}|{source}|{status}")
    body = [f"{p:.{decimals}f}|{lab}|{typ}" for p, lab, typ in level_list(res, decimals)]
    return ";".join([meta] + body)
