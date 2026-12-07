"""Render GexResults into one self-contained HTML dashboard (plotly.js via CDN, no Python plotting deps)."""
from __future__ import annotations

import html
import json

import numpy as np

from engine import GexResult

BG, PANEL, GRID, TEXT, MUTED = "#0f1115", "#171a21", "#262a33", "#e6e8ec", "#8b93a1"
CALL, PUT, NET, FLIP, SPOT = "#2fbf71", "#e5484d", "#4c8dff", "#f5a524", "#e6e8ec"


def _bn(x):
    if x is None:
        return "–"
    return f"{x/1e9:+.2f}B" if abs(x) >= 1e8 else f"{x/1e6:+.1f}M"


def _px(x):
    return "–" if x is None else f"{x:,.2f}"


def _l(v):
    return [None if (isinstance(x, float) and np.isnan(x)) else float(x) for x in v]


def _layout(title, height, ytitle, xtitle=None, shapes=(), annotations=()):
    ax = dict(gridcolor=GRID, zerolinecolor="#3a3f4b", color=MUTED)
    return dict(
        title=dict(text=title, font=dict(size=14, color=TEXT), x=0.01),
        paper_bgcolor=PANEL, plot_bgcolor=PANEL, height=height,
        font=dict(color=MUTED, family="Inter, Segoe UI, sans-serif", size=12),
        margin=dict(l=64, r=20, t=44, b=44), hovermode="x unified", barmode="relative", bargap=0.15,
        legend=dict(orientation="h", y=1.04, x=1, xanchor="right", bgcolor="rgba(0,0,0,0)"),
        xaxis={**ax, "title": xtitle}, yaxis={**ax, "title": ytitle},
        shapes=list(shapes), annotations=list(annotations))


def _vlines(items):
    shapes, ann = [], []
    for x, color, label, dash in items:
        if x is None:
            continue
        shapes.append(dict(type="line", x0=x, x1=x, y0=0, y1=1, yref="paper",
                           line=dict(color=color, width=1.5, dash=dash)))
        ann.append(dict(x=x, y=1, yref="paper", text=label, showarrow=False, textangle=-90,
                        xanchor="right", yanchor="top", font=dict(color=color, size=11)))
    return shapes, ann


LEVEL_COLORS = {"F": "#2962FF", "F0": "#7E57C2", "CW": CALL, "CW0": CALL, "PW": PUT, "PW0": PUT,
                "N+": "#4DB6AC", "N-": "#FFA726"}


def _price_fig(res: GexResult, candles, levels, half_pct=0.035):
    """Candles (regular session) with GEX level zones, same look as the Pine indicator."""
    c = candles
    data = [dict(type="candlestick", x=[t.strftime("%Y-%m-%d %H:%M") for t in c.index],
                 open=_l(c["Open"]), high=_l(c["High"]), low=_l(c["Low"]), close=_l(c["Close"]),
                 name=res.symbol, increasing=dict(line=dict(color=CALL)), decreasing=dict(line=dict(color=PUT)),
                 showlegend=False)]
    shapes, ann = [], []
    lo, hi = float(c["Low"].min()), float(c["High"].max())
    pad = (hi - lo) * 0.6
    for p, lab, typ in levels:
        if not (lo - pad <= p <= hi + pad):
            continue
        col = LEVEL_COLORS.get(typ, MUTED)
        hw = p * half_pct / 100
        major = typ in ("F", "F0", "CW", "PW")
        shapes.append(dict(type="rect", xref="paper", x0=0, x1=1, y0=p - hw, y1=p + hw,
                           fillcolor=col, opacity=0.22 if major else 0.12, line=dict(color=col, width=1 if major else 0.5)))
        ann.append(dict(xref="paper", x=1, y=p, xanchor="right", text=f"{lab} | {p:,.2f}", showarrow=False,
                        font=dict(color=col, size=11), bgcolor="rgba(23,26,33,0.6)"))
    lay = _layout(f"{res.symbol} price with GEX levels", 560, None, None, shapes, ann)
    lay["xaxis"].update(type="category", rangeslider=dict(visible=False), nticks=10)
    lay["yaxis"].update(range=[min(lo, *(p for p, *_ in levels if lo - pad <= p)) - 10,
                               max(hi, *(p for p, *_ in levels if p <= hi + pad)) + 10], side="right")
    lay["hovermode"] = "x"
    return dict(data=data, layout=lay)


def _strike_fig(res: GexResult, band=0.06):
    L, S = res.levels, res.spot
    b = res.by_strike
    d = b[(b["strike"] > S * (1 - band)) & (b["strike"] < S * (1 + band))]
    x = _l(d["strike"])
    data = [
        dict(type="bar", x=x, y=_l(d["call_gex"] / 1e6), name="Call GEX", marker=dict(color=CALL),
             hovertemplate="%{y:,.1f}M"),
        dict(type="bar", x=x, y=_l(d["put_gex"] / 1e6), name="Put GEX", marker=dict(color=PUT),
             hovertemplate="%{y:,.1f}M"),
        dict(type="scatter", mode="lines", x=x, y=_l(d["net_gex"] / 1e6), name="Net",
             line=dict(color=NET, width=2), hovertemplate="%{y:,.1f}M"),
    ]
    sh, an = _vlines([(S, SPOT, f"Spot {S:,.2f}", "solid"), (L["zero_gamma"], FLIP, "Zero γ", "dot"),
                      (L["call_wall"], CALL, "Call wall", "dot"), (L["put_wall"], PUT, "Put wall", "dot")])
    return dict(data=data, layout=_layout("Gamma exposure by strike", 460, "$M per 1% move", "Strike", sh, an))


def _profile_fig(res: GexResult):
    p, L = res.profile, res.levels
    data = [
        dict(type="scatter", mode="lines", x=_l(p["spot"]), y=_l(p["gex"] / 1e9), name="Total GEX",
             line=dict(color=NET, width=2.5), fill="tozeroy", fillcolor="rgba(76,141,255,0.10)",
             hovertemplate="%{y:,.2f}B"),
        dict(type="scatter", mode="lines", x=_l(p["spot"]), y=_l(p["gex_ex_front"] / 1e9), name="Ex-front-expiry",
             line=dict(color=MUTED, width=1.5, dash="dash"), hovertemplate="%{y:,.2f}B"),
    ]
    sh, an = _vlines([(res.spot, SPOT, "Spot", "solid"), (L["zero_gamma"], FLIP, "Zero γ", "dot")])
    return dict(data=data, layout=_layout("Gamma profile (full chain re-priced at each hypothetical spot)",
                                          380, "$B per 1% move", "Hypothetical spot", sh, an))


def _expiry_fig(res: GexResult):
    e = res.by_expiry.head(20)
    lab = [f"{x:%b %d} ({d}d)" for x, d in zip(e["expiry"], e["dte"])]
    data = [
        dict(type="bar", x=lab, y=_l(e["call_gex"] / 1e6), name="Call", marker=dict(color=CALL),
             hovertemplate="%{y:,.1f}M"),
        dict(type="bar", x=lab, y=_l(e["put_gex"] / 1e6), name="Put", marker=dict(color=PUT),
             hovertemplate="%{y:,.1f}M"),
        dict(type="scatter", mode="markers", x=lab, y=_l(e["net_gex"] / 1e6), name="Net",
             marker=dict(color=NET, size=8, symbol="diamond"), hovertemplate="%{y:,.1f}M"),
    ]
    return dict(data=data, layout=_layout("Gamma exposure by expiration", 340, "$M per 1% move"))


def _tiles(res: GexResult):
    L = res.levels
    pos = res.total_gex > 0
    rg = CALL if pos else PUT
    fv = L["spot_vs_flip_pct"]
    rel = "no flip in ±10%" if fv is None else f"spot {fv:+.2f}% vs flip"
    tiles = [
        ("Spot", _px(res.spot), f"as of {res.asof:%Y-%m-%d %H:%M} ET", TEXT),
        ("Net GEX", _bn(res.total_gex), "$ per 1% move", rg),
        ("Regime", "Positive γ" if pos else "Negative γ",
         "vol-suppressing / mean-revert" if pos else "vol-amplifying / trend", rg),
        ("Zero gamma", _px(L["zero_gamma"]), rel, FLIP),
        ("Call wall", _px(L["call_wall"]), f"{L['front_label']}: {_px(L['call_wall_front'])}", CALL),
        ("Put wall", _px(L["put_wall"]), f"{L['front_label']}: {_px(L['put_wall_front'])}", PUT),
        ("Abs γ strike", _px(L["abs_gamma_strike"]), "largest |net| strike", TEXT),
        (f"{L['front_label']} share", f"{L['share_front_pct']:.1f}%", "front expiry, of gross |GEX|", TEXT),
    ]
    return "".join(f'<div class="tile"><div class="k">{n}</div><div class="v" style="color:{c}">'
                   f'{html.escape(v)}</div><div class="s">{html.escape(s)}</div></div>'
                   for n, v, s, c in tiles)


def render(results: list[GexResult], refresh_sec: int | None = None, extras: dict | None = None,
           banner: str = "") -> str:
    """extras[symbol] = {"candles": OHLC DataFrame, "levels": [(price, label, type)], "tv": pine string}"""
    meta = f'<meta http-equiv="refresh" content="{refresh_sec}">' if refresh_sec else ""
    extras = extras or {}
    figs, secs = {}, []
    for i, r in enumerate(results):
        ex = extras.get(r.symbol, {})
        named = []
        if ex.get("candles") is not None and len(ex["candles"]) and ex.get("levels"):
            named.append(("price", _price_fig(r, ex["candles"], ex["levels"])))
        named += [("strike", _strike_fig(r)), ("profile", _profile_fig(r)), ("expiry", _expiry_fig(r))]
        ids = []
        for k, fig in named:
            figs[f"f{i}_{k}"] = fig
            ids.append(f"f{i}_{k}")
        tv = ex.get("tv")
        tv_html = (f'<div class="tv"><div class="k">TradingView levels: paste into the indicator\'s "Levels" box'
                   f' (priced in {html.escape(ex.get("ref", ""))})</div>'
                   f'<textarea readonly onclick="this.select()">{html.escape(tv)}</textarea></div>') if tv else ""
        notes = " · ".join(r.notes)
        secs.append(f"""
<section>
  <h2>{html.escape(r.symbol)} <span>r={r.rate*100:.2f}% · q={r.div_yield*100:.2f}% ·
     {len(r.contracts):,} contracts · {r.by_expiry.shape[0]} expiries</span></h2>
  <div class="tiles">{_tiles(r)}</div>
  {tv_html}
  <div class="card">{''.join(f'<div id="{x}"></div>' for x in ids)}</div>
  <div class="note">{html.escape(notes)}</div>
</section>""")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">{meta}
<title>GEX Indicator</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
 body{{background:{BG};color:{TEXT};font-family:Inter,Segoe UI,sans-serif;margin:0;padding:24px 32px}}
 h1{{font-size:20px;margin:0 0 4px}} .sub{{color:{MUTED};font-size:13px;margin-bottom:8px}}
 h2{{font-size:18px;margin:28px 0 12px}} h2 span{{color:{MUTED};font-size:12px;font-weight:400;margin-left:8px}}
 .tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:12px}}
 .tile{{background:{PANEL};border:1px solid {GRID};border-radius:8px;padding:12px 14px}}
 .k{{color:{MUTED};font-size:11px;text-transform:uppercase;letter-spacing:.06em}}
 .v{{font-size:22px;font-weight:600;margin:4px 0 2px;font-variant-numeric:tabular-nums}}
 .s{{color:{MUTED};font-size:11px}}
 .card{{background:{PANEL};border:1px solid {GRID};border-radius:8px;padding:6px}}
 .note{{color:{MUTED};font-size:11px;margin-top:6px}}
 .tv{{margin-bottom:12px}} .tv textarea{{width:100%;box-sizing:border-box;height:58px;margin-top:6px;background:{PANEL};
   color:{TEXT};border:1px solid {GRID};border-radius:6px;font:12px Consolas,monospace;padding:8px;resize:vertical}}
 .banner{{background:{PANEL};border:1px solid {GRID};border-radius:6px;padding:8px 12px;font-size:13px;margin:6px 0 4px}}
 footer{{color:{MUTED};font-size:11px;margin-top:28px;line-height:1.6}}
</style></head><body>
<h1>Dealer Gamma Exposure (GEX)</h1>
<div class="sub">Yahoo Finance chain (unofficial) · BSM gamma from mid-price IV (OTM side) · dealers assumed long calls / short puts</div>
<div class="banner">{html.escape(banner)}</div>
{''.join(secs)}
<footer>GEX = Γ × OI × 100 × S² × 1% (calls +, puts −). Open interest updates once per day (prior close),
so intraday positioning changes are not captured. Quotes may be delayed. The dealer-side sign is a market
convention, not observed positioning. For research/education, not investment advice.</footer>
<script>
const FIGS = {json.dumps(figs)};
for (const [id, f] of Object.entries(FIGS)) Plotly.newPlot(id, f.data, f.layout, {{displaylogo:false, responsive:true}});
</script>
</body></html>"""
