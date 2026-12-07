"""Append today's GEX snapshot to a history file for the OTEX Auto backtest.

Reads   gex/output/tradingview_levels.txt   (written by the GEX session's run.py)
        gex_history/suite_latest.txt        (written by suite_levels.py; preferred for the same run)
Keeps   gex_history/otex_gex_history.txt    (every snapshot, full META lines, never trimmed)
Writes  gex_history/otex_history_paste.txt  (compact, newest N snapshots -> paste into OTEX Auto)

Usage:  python log_gex_history.py [--name "NDX+QQQ"] [--max 150] [--copy]
Does not modify anything inside gex/.
"""
import argparse
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "gex" / "output" / "tradingview_levels.txt"
HIST_DIR = ROOT / "gex_history"
HIST = HIST_DIR / "otex_gex_history.txt"
PASTE = HIST_DIR / "otex_history_paste.txt"
# Only data captured while New York is open is kept (Yahoo blanks open interest outside NY hours).
GOOD = {"DELAYED", "CLOSE", "SNAPSHOT", "OK", "LIVE"}
SUITE = HIST_DIR / "suite_latest.txt"        # written by suite_levels.py (ranked Γ/λ levels + tiers)


def meta_lines(text: str, name_filter: str):
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("META|"):
            continue
        f = line.split(";", 1)[0].split("|")
        if len(f) < 8 or not f[3].isdigit():
            continue
        if name_filter and name_filter not in f[1]:
            continue
        if f[7].strip().upper() not in GOOD:
            continue        # RESEARCH / WEEKEND / CHECK: not captured while New York was open
        yield int(f[3]), f[1], line


def compact(line: str) -> str:
    """Shorten tokens to fit TradingView's input size. Suite tokens (price|info|type|tier) keep all
    four fields; old tokens (price|long label|type) become price|type|type."""
    toks = line.split(";")
    out = [toks[0]]
    for tok in toks[1:]:
        f = tok.split("|")
        if len(f) >= 3:
            try:
                p = float(f[0])
            except ValueError:
                continue
            t = f[2].strip()
            if len(f) >= 4:
                out.append(f"{p:.2f}|{f[1].strip()}|{t}|{f[3].strip()}")
            else:
                out.append(f"{p:.2f}|{t}|{t}")
    return ";".join(out)


def prefer_suite(rows):
    """rows: [(epoch_ms, name, line)]. When a run has a 'suite' snapshot, drop the plain one of the same run."""
    suite_eps = {ep for ep, name, _ in rows if "suite" in name}
    return [(ep, line) for ep, name, line in rows if "suite" in name or ep not in suite_eps]


NY = ZoneInfo("America/New_York")


def session_of(ep_ms: int) -> date:
    """Session a snapshot prepares (same rule as the Pine scripts): before 16:00 ET on a weekday -> that day,
    otherwise the next weekday."""
    t = datetime.fromtimestamp(ep_ms / 1000, NY)
    d = t.date() + (timedelta(days=1) if t.hour >= 16 else timedelta(0))
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def thin(rows, intraday_days: int):
    """rows: [(epoch_ms, line)] sorted by time. Older sessions keep one snapshot: the latest taken before
    09:30 ET of that session (what was known at the open), else the earliest of the session."""
    by = {}
    for ep, line in rows:
        by.setdefault(session_of(ep), []).append((ep, line))
    days = sorted(by)
    recent = set(days[-intraday_days:]) if intraday_days > 0 else set()
    out = []
    for d in days:
        snaps = by[d]
        if d in recent:
            out.extend(snaps)
            continue
        open_ms = datetime.combine(d, time(9, 30), tzinfo=NY).timestamp() * 1000
        pre = [s for s in snaps if s[0] <= open_ms]
        out.append(pre[-1] if pre else snaps[0])
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="NDX+QQQ", help="only META lines whose name contains this ('' = all)")
    ap.add_argument("--max", type=int, default=150, help="newest snapshots kept in the paste file")
    ap.add_argument("--copy", action="store_true", help="copy the paste file to the clipboard")
    ap.add_argument("--intraday-days", type=int, default=5,
                    help="keep every intraday refresh for the newest N sessions; older sessions keep only "
                         "the snapshot that was valid at the 09:30 ET open (the full history file keeps all)")
    a = ap.parse_args()

    if not SRC.exists():
        print(f"Not found: {SRC} - run the GEX refresh first.")
        return 1
    HIST_DIR.mkdir(exist_ok=True)

    hist = {}
    if HIST.exists():
        for ep, name, line in meta_lines(HIST.read_text(encoding="utf-8"), ""):
            hist[(ep, name)] = line

    added = 0
    for src in (SRC, SUITE):
        if not src.exists():
            continue
        for ep, name, line in meta_lines(src.read_text(encoding="utf-8"), a.name):
            if (ep, name) not in hist:
                hist[(ep, name)] = line
                added += 1

    rows = [hist[k] for k in sorted(hist)]
    HIST.write_text("\n".join(rows) + "\n", encoding="utf-8")

    sel = prefer_suite([(ep, name, r) for (ep, name), r in sorted(hist.items()) if not a.name or a.name in name])
    keep = [compact(r) for ep, r in thin(sel, a.intraday_days)][-a.max:]
    paste = "\n".join(keep)
    PASTE.write_text(paste + "\n", encoding="utf-8")

    print(f"History: {len(rows)} snapshots ({added} new). Paste file: {len(keep)} snapshots, {len(paste):,} chars")
    if len(paste) > 40000:
        print("WARNING: over ~40k characters - lower --max if TradingView refuses the paste.")
    if a.copy:
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "$t = [Console]::In.ReadToEnd(); Set-Clipboard -Value $t"],
                       input=paste, text=True, check=False)
        print("Copied. TradingView: OTEX Auto > Settings > Inputs > GEX snapshots > select all > paste > OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
