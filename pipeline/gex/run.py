"""
GEX indicator CLI.

    python run.py                       # QQQ, NDX and combined NASDAQ (NDX+QQQ) levels
    python run.py QQQ --max-dte 45
    python run.py QQQ NDX --watch 5     # recompute every 5 min, HTML auto-refreshes

Prints the TradingView level strings and saves them to output/tradingview_levels.txt.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from datetime import datetime, timedelta  # noqa: E402
from datetime import time as dtime  # noqa: E402

import snapshots  # noqa: E402
from engine import NY, SYMBOL_MAP, chain_quality, combine_nasdaq, compute, fetch_chain, gamma_check  # noqa: E402
from dashboard import render  # noqa: E402
from tradingview import level_list, level_string, status_of  # noqa: E402


def rate_source(rate):
    """Risk-free rate (SPEC §2.2, A5). Manual value wins; else 13-week T-bill (^IRX) via Yahoo (unofficial,
    used only for r, which barely moves gamma); else 4.0% flagged as a default."""
    if rate is not None:
        return rate, "manual --rate"
    try:
        import yfinance as yf
        v = float(yf.Ticker("^IRX").history(period="5d")["Close"].dropna().iloc[-1]) / 100
        return v, "13-week T-bill ^IRX (Yahoo, unofficial)"
    except Exception:
        return 0.04, "DEFAULT 4.0% (no rate source available)"


def copy_to_clipboard(text: str):
    import subprocess
    subprocess.run(["clip"], input=text.encode("utf-16-le"), check=True)  # Windows clipboard, Unicode-safe

OUT = Path(__file__).parent / "output"
TV_SYMBOL = {"QQQ": "NASDAQ:QQQ", "^NDX": "NASDAQ:NDX", "NASDAQ (NDX+QQQ)": "NASDAQ:NDX",
             "SPY": "AMEX:SPY", "^SPX": "SP:SPX", "IWM": "AMEX:IWM", "^RUT": "TVC:RUT"}
PRICE_SOURCE = {"NASDAQ (NDX+QQQ)": "^NDX"}


def _f(v):
    return "-" if v is None else f"{v:,.2f}"


def summary(res):
    L = res.levels
    fl = L["front_label"]
    nodes = ", ".join(f"{n['strike']:,.0f}({'+' if n['net_gex'] > 0 else '-'})" for n in L["nodes"])
    return (f"\n{res.symbol}  spot {res.spot:,.2f}  |  net GEX {res.total_gex/1e9:+.3f}B/1%  |  {L['regime']} gamma\n"
            f"  Gamma Flip {_f(L['zero_gamma'])}   Gamma Flip {fl} {_f(L['zero_gamma_front'])}\n"
            f"  Call Wall {_f(L['call_wall'])}  Put Wall {_f(L['put_wall'])}   "
            f"{fl} walls: C {_f(L['call_wall_front'])} / P {_f(L['put_wall_front'])}\n"
            f"  Nodes: {nodes}")


def candles(ysym):
    import yfinance as yf
    try:
        h = yf.Ticker(ysym).history(period="5d", interval="5m", prepost=False)
        return h[["Open", "High", "Low", "Close"]].dropna()
    except Exception:
        return None


SNAP = OUT / "snapshots"
STATE = OUT / "auto_state.json"
SESSION_START, SESSION_END = dtime(9, 45), dtime(16, 0)  # NY time; first 15 min skipped while quotes settle


def in_session(now) -> bool:
    return now.weekday() < 5 and SESSION_START <= now.time() <= SESSION_END


def yahoo_chains(symbols, max_dte, now, report):
    """Live chain while New York is open and the data passes chain_quality(); otherwise the latest
    session snapshot. Every live chain that passes is saved as the new snapshot."""
    chains = {}
    live_window = in_session(now)
    for s in symbols:
        ysym = SYMBOL_MAP.get(s.upper(), s.upper())
        info = {}
        try:
            ch = None
            if live_window:
                try:
                    live = fetch_chain(s, max_dte=max_dte)
                    q = chain_quality(live)
                    info["live_quality"] = q
                    if q["ok"]:
                        snapshots.save(live, SNAP)
                        live.captured = live.asof
                        ch, info["data"] = live, "LIVE"
                    else:
                        info["note"] = "live chain blank/incomplete, using last snapshot"
                except Exception as e:  # network/Yahoo failure: fall back to the snapshot
                    info["note"] = f"live fetch failed ({e}), using last snapshot"
            if ch is None:
                # New York closed (or the live chain was bad): if Nasdaq has a newer completed session
                # than our last snapshot, save that official close as the snapshot first.
                try:
                    import nasdaq_source
                    nc = nasdaq_source.fetch_close_chain(s, max_dte=max_dte)
                    m = snapshots.latest_meta(ysym, SNAP)
                    newer = not m or datetime.fromisoformat(m["captured"]) < nc.asof
                    q = chain_quality(nc)
                    if nc.asof <= now and newer and q["ok"]:
                        snapshots.save(nc, SNAP)
                        info["nasdaq_close"] = nc.asof.isoformat()
                    else:
                        info["nasdaq_note"] = f"not used (newer={newer}, quality={q})"
                except Exception as e:
                    info["nasdaq_note"] = f"nasdaq close unavailable ({e})"
                ch = snapshots.load(ysym, SNAP, now)
                if ch is None:
                    raise RuntimeError("no live data (New York closed) and no saved snapshot yet")
                info["data"] = "SNAPSHOT"
            chains[ch.symbol] = ch
            info.update({"spot": ch.spot, "spot_time": str(ch.quote_time), "captured": ch.captured.isoformat(),
                         "roots": ch.roots, "contracts": int(len(ch.options))})
        except Exception as e:
            print(f"[{s}] failed: {e}", file=sys.stderr)
            info["error"] = str(e)
        report["symbols"][ysym] = info
    return chains


def yahoo_status(chains, report) -> str:
    if any("error" in v for v in report["symbols"].values()):
        return "CHECK"
    if all(v.get("data") == "LIVE" for v in report["symbols"].values()):
        return "DELAYED"  # Yahoo quotes run ~15 min behind
    caps = [c.captured for c in chains.values()]
    return "CLOSE" if all(c.time() >= dtime(15, 30) for c in caps) else "SNAPSHOT"


STATUS_TEXT = {"DELAYED": "live New York data (Yahoo, about 15 min delayed)",
               "CLOSE": "from the last New York session close (New York is closed now, this is the newest data)",
               "SNAPSHOT": "from the last saved New York snapshot (not the close; check the time)",
               "CHECK": "a symbol failed, see output/run_report.json", "OK": "live", }


def banner(source, status, data_time, now) -> str:
    times = ", ".join(f"{k}: {v:%a %d %b %H:%M} ET" for k, v in data_time.items() if "+" not in k)
    return (f"{source} · status {status}: {STATUS_TEXT.get(status, status)} · data captured {times} · "
            f"calculated {now:%a %d %b %H:%M} ET")


def auto_due(now) -> tuple[bool, str]:
    """Scheduler gate: in session every 30 min; outside the session only when a newer snapshot
    or a new New York day (expired contracts drop out) needs a recalculation."""
    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if in_session(now):
        last = st.get("last_live")
        if last and now - datetime.fromisoformat(last) < timedelta(minutes=29):
            return False, "live run less than 30 min ago"
        return True, "New York open"
    key = f"{now:%Y-%m-%d}|" + "|".join(
        str((snapshots.latest_meta(s, SNAP) or {}).get("captured")) for s in ("QQQ", "^NDX"))
    if st.get("offline_key") == key:
        return False, "already calculated from the latest snapshot today"
    return True, "recalculate from snapshot"


def save_state(now, report):
    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if any(v.get("data") == "LIVE" for v in report["symbols"].values()):
        st["last_live"] = now.isoformat()
    if not in_session(now):
        st["offline_key"] = f"{now:%Y-%m-%d}|" + "|".join(
            str((snapshots.latest_meta(s, SNAP) or {}).get("captured")) for s in ("QQQ", "^NDX"))
    STATE.write_text(json.dumps(st, indent=2), encoding="utf-8")


def run_once(symbols, max_dte, refresh, combine, source="TRADIER", rate=None, copy=False):
    OUT.mkdir(exist_ok=True)
    chains, results, report = {}, [], {"source": source, "symbols": {}}
    now = datetime.now(NY)
    client = None
    if source == "YAHOO":
        chains = yahoo_chains(symbols, max_dte, now, report)
        results = [compute(c) for c in chains.values()]
    if source == "TRADIER":
        from tradier_client import TradierClient
        from tradier_source import fetch as tradier_fetch
        client = TradierClient(raw_dir=OUT / "raw" / now.strftime("%Y%m%d_%H%M%S"))
        rate_val, rate_src = rate_source(rate)
        report["rate"] = {"value": rate_val, "source": rate_src}
    for s in (symbols if source == "TRADIER" else []):
        try:
            ch = tradier_fetch(client, s, max_dte, rate_val, now)
            ch.captured = ch.quote_time or now
            chains[ch.symbol] = ch
            results.append(compute(ch))
            report["symbols"][ch.symbol] = {
                "spot": ch.spot, "quote_time": str(ch.quote_time), "flags": ch.flags, "roots": ch.roots,
                "greeks_median_age_min": ch.greeks_age_min, "contracts": int(len(ch.options)),
                "V1_gamma_check": gamma_check(ch)}
        except Exception as e:  # keep going with other symbols
            print(f"[{s}] failed: {e}", file=sys.stderr)
            report["symbols"][s] = {"error": str(e)}
    if combine and "QQQ" in chains and "^NDX" in chains:
        results.insert(0, combine_nasdaq(chains["QQQ"], chains["^NDX"]))
    flags = [f"{k}:{f}" for k, v in report["symbols"].items() for f in v.get("flags", [])]
    flags += [f"{k}:ERROR" for k, v in report["symbols"].items() if "error" in v]
    for k, v in report["symbols"].items():
        g = v.get("V1_gamma_check")
        if g and g["median_rel_err"] > 0.05:
            flags.append(f"{k}:GAMMA_MISMATCH({g['median_rel_err']:.1%})")
    status = status_of([f.split(":", 1)[1] for f in flags]) if source == "TRADIER" else yahoo_status(chains, report)
    data_time = {c.symbol: c.captured for c in chains.values()}
    if len(chains) > 1:
        data_time["NASDAQ (NDX+QQQ)"] = min(data_time.values())
    report.update({"asof": now.isoformat(), "status": status, "flags": flags,
                   "requests": client.n_requests if client else None})
    if client:
        (client.raw_dir / "run_report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (OUT / "run_report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    if source == "YAHOO":
        save_state(now, report)
    print(f"\nSource {source} | status {status} | flags: {', '.join(flags) or 'none'}")

    extras, tv_lines = {}, []
    for res in results:
        print(summary(res))
        tag = res.symbol.replace("^", "").replace(" ", "_").replace("(", "").replace(")", "").replace("+", "_")
        res.by_strike.to_csv(OUT / f"{tag}_by_strike.csv", index=False)
        res.contracts.to_csv(OUT / f"{tag}_contracts.csv", index=False)
        (OUT / f"{tag}_levels.json").write_text(json.dumps(
            {**res.levels, "asof": res.asof.isoformat()}, indent=2, default=str), encoding="utf-8")
        tv = level_string(res, source=source, status=status, data_time=data_time.get(res.symbol))
        ref = TV_SYMBOL.get(res.symbol, res.symbol)
        tv_lines.append(f"# {res.symbol}  ->  set 'Levels are priced in' = {ref}\n{tv}\n")
        extras[res.symbol] = {"candles": candles(PRICE_SOURCE.get(res.symbol, res.symbol)),
                              "levels": level_list(res), "tv": tv, "ref": ref}

    if results:
        (OUT / "tradingview_levels.txt").write_text("\n".join(tv_lines), encoding="utf-8")
        # ready-made indicator with the first result's levels (combined NASDAQ if available) as default
        src = (Path(__file__).parent / "gex_levels.pine").read_text(encoding="utf-8")
        first = results[0]
        first_line = level_string(first, source=source, status=status, data_time=data_time.get(first.symbol))
        ready = src.replace('input.text_area("", "Levels', f'input.text_area("{first_line}", "Levels', 1)
        ready = ready.replace('input.symbol("NASDAQ:NDX", "Levels are priced in"',
                              f'input.symbol("{TV_SYMBOL.get(first.symbol, first.symbol)}", "Levels are priced in"', 1)
        (OUT / "gex_levels_READY.pine").write_text(ready, encoding="utf-8")
        (OUT / "latest_line.txt").write_text(first_line, encoding="utf-8")
        if copy:
            copy_to_clipboard(first_line)
            print(f"Copied {first.symbol} level line to clipboard.")
        print("\n=== TradingView strings (also in output/tradingview_levels.txt) ===\n" + "\n".join(tv_lines))
        path = OUT / "gex_dashboard.html"
        path.write_text(render(results, refresh, extras, banner=banner(source, status, data_time, now)),
                        encoding="utf-8")
        print(f"Dashboard: {path}")
        return path
    # nothing valid: say so on the dashboard instead of leaving old numbers up
    import html as _h
    errs = "".join(f"<li>{_h.escape(k)}: {_h.escape(v.get('error', ''))}</li>" for k, v in report["symbols"].items())
    path = OUT / "gex_dashboard.html"
    path.write_text(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="300">
<title>GEX Indicator</title></head><body style="background:#0f1115;color:#e6e6e6;font-family:Segoe UI,sans-serif;padding:32px">
<h1>No valid GEX levels yet</h1><p>Checked {now:%a %d %b %H:%M} ET. The options data is only usable while New York is open
(09:30-16:00 ET). The first levels appear after the first good New York data is saved.</p><ul>{errs}</ul>
<p>This page reloads every 5 minutes.</p></body></html>""", encoding="utf-8")
    for stale in ("latest_line.txt", "tradingview_levels.txt", "gex_levels_READY.pine"):
        (OUT / stale).unlink(missing_ok=True)
    return path


def main():
    ap = argparse.ArgumentParser(description="Dealer Gamma Exposure indicator")
    ap.add_argument("symbols", nargs="*", default=["QQQ", "NDX"])
    ap.add_argument("--max-dte", type=int, default=90, help="include expirations up to N days out")
    ap.add_argument("--no-combine", action="store_true", help="skip the combined NDX+QQQ view")
    ap.add_argument("--watch", type=float, default=0, help="recompute every N minutes")
    ap.add_argument("--open", action="store_true", help="open dashboard in browser")
    ap.add_argument("--source", choices=["tradier", "yahoo"], default="yahoo",
                    help="yahoo (default: free, unofficial, live in NY hours + session snapshots) or tradier")
    ap.add_argument("--rate", type=float, default=None, help="risk-free rate as decimal, e.g. 0.042")
    ap.add_argument("--copy", action="store_true", help="copy the combined level line to the clipboard")
    ap.add_argument("--auto", action="store_true",
                    help="scheduled mode: run only when due, log to output/auto.log, dashboard auto-reloads")
    a = ap.parse_args()

    if a.auto:
        OUT.mkdir(exist_ok=True)
        log = open(OUT / "auto.log", "a", encoding="utf-8")
        sys.stdout = sys.stderr = log
        now = datetime.now(NY)
        due, why = auto_due(now)
        print(f"\n--- {now:%Y-%m-%d %H:%M} ET  due={due} ({why})")
        if due:
            try:
                run_once(a.symbols, a.max_dte, 300, not a.no_combine, source="YAHOO", rate=a.rate)
            except Exception as e:
                print(f"auto run failed: {e!r}")
        log.close()
        return

    kw = dict(source=a.source.upper(), rate=a.rate, copy=a.copy)
    refresh = int(a.watch * 60) if a.watch else 300  # dashboard reloads itself every 5 min
    path = run_once(a.symbols, a.max_dte, refresh, not a.no_combine, **kw)
    if a.open and path:
        webbrowser.open(path.as_uri())
    while a.watch:
        time.sleep(a.watch * 60)
        run_once(a.symbols, a.max_dte, refresh, not a.no_combine, **kw)


if __name__ == "__main__":
    main()
