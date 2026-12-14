"""Export the GEX data the website shows.

Reads   GEX_snapshots.txt                 (paste text for the TradingView input)
        gex_history/suite_latest.txt       (newest suite snapshot: ranked levels + tiers)
        gex/output/NASDAQ_NDX_QQQ_levels.json  (spot)
        GEX_Levels.pine                    (the indicator users copy)
Writes  website/data/latest.json, website/data/snapshots.txt, website/data/GEX_Levels.pine

Usage:  python export_site.py
"""
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from suite_levels import session_of   # same session rule as the indicator

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "website" / "data"
PASTE = ROOT / "GEX_snapshots.txt"
SUITE = ROOT / "gex_history" / "suite_latest.txt"
STATUS = ROOT / "gex_history" / "suite_status.json"   # status + capture time (suite_levels.py)
LEVELS = ROOT / "gex" / "output" / "NASDAQ_NDX_QQQ_levels.json"
PINE = ROOT / "GEX_Levels.pine"

NAMES = {"F": "Gamma Flip", "CW": "Call Wall", "PW": "Put Wall",
         "F0": "Gamma Flip", "CW0": "Call Wall", "PW0": "Put Wall"}


def tag(typ: str, info: str, tier: int) -> str:
    if typ in ("F0", "CW0", "PW0"):
        base = f"{NAMES[typ]} {info or '0DTE'}"
    elif typ in NAMES:
        base = NAMES[typ]
    elif typ[:1] in ("G", "L"):
        base = ("λ-" if typ[0] == "L" else "Γ-") + typ[1:]
    else:
        base = typ
    return base + ("" if tier <= 0 else " [" + "+" * tier + "]")


def kind(typ: str) -> str:
    if typ in ("F", "F0"):
        return "flip"
    if typ in ("CW", "CW0"):
        return "call"
    if typ in ("PW", "PW0"):
        return "put"
    return "lambda" if typ.startswith("L") else "gamma"


PASTE_BUDGET = 30000   # TradingView text inputs hold at most 40,960 characters: stay well below


def trim_paste(txt: str, budget: int = PASTE_BUDGET) -> str:
    """Newest snapshots only, oldest first, within the TradingView input limit.

    The history file grows every run; once it passed 40,960 characters TradingView cut off the END of the
    paste, i.e. the newest levels. Only the full 'NDX+QQQ suite' snapshots are kept (they contain every level).
    """
    lines = [ln for ln in txt.splitlines() if ln.startswith("META|")]
    suite = [ln for ln in lines if "|NDX+QQQ suite|" in ln] or lines
    suite.sort(key=lambda ln: int(ln.split("|")[3]) if ln.split("|")[3].isdigit() else 0)
    out, size = [], 0
    for ln in reversed(suite):
        if out and size + len(ln) + 1 > budget:
            break
        out.append(ln)
        size += len(ln) + 1
    return "\n".join(reversed(out))


def write_if_changed(data: dict) -> bool:
    """Write latest.json unless only updated_utc would change (avoids empty uploads every run)."""
    path = SITE / "latest.json"
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            if {k: v for k, v in old.items() if k != "updated_utc"} == {k: v for k, v in data.items() if k != "updated_utc"}:
                return False
        except ValueError:
            pass
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return True


def waiting() -> int:
    """No valid New York snapshot yet: the site says so instead of showing levels."""
    data = {"updated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "WAITING", "asof": None, "asof_epoch_ms": None, "session": None, "captured_et": None,
            "name": "NDX+QQQ suite", "total_gex": None, "regime": None, "source": "YAHOO",
            "spot_ndx": None, "levels": [], "snapshots": 0, "paste_chars": 0}
    changed = write_if_changed(data)
    (SITE / "snapshots.txt").write_text("", encoding="utf-8")
    shutil.copyfile(PINE, SITE / "GEX_Levels.pine")
    print("Website data: WAITING for the first valid New York snapshot" + ("" if changed else " (unchanged)"))
    return 0


def main() -> int:
    SITE.mkdir(parents=True, exist_ok=True)
    paste_txt = PASTE.read_text(encoding="utf-8").strip() if PASTE.exists() else ""
    if not SUITE.exists() or "META|" not in paste_txt:
        return waiting()
    stat = json.loads(STATUS.read_text(encoding="utf-8")) if STATUS.exists() else {}

    line = SUITE.read_text(encoding="utf-8").strip().splitlines()[0]
    toks = line.split(";")
    m = toks[0].split("|")
    ep = int(m[3])
    levels = []
    for tk in toks[1:]:
        f = tk.split("|")
        if len(f) < 4:
            continue
        p, info, typ, tier = float(f[0]), f[1], f[2], int(f[3] or 0)
        levels.append({"price": round(p, 2), "type": typ, "info": info, "tier": tier,
                       "tag": tag(typ, info, tier), "kind": kind(typ), "front": typ.endswith("0")})
    spot = None
    if LEVELS.exists():
        spot = json.loads(LEVELS.read_text()).get("spot")

    paste = trim_paste(paste_txt)
    data = {
        "updated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "asof": m[2], "asof_epoch_ms": ep, "session": session_of(ep).isoformat(),
        "captured_et": stat.get("captured_et") if stat.get("asof_epoch_ms") == ep else None,
        "name": m[1], "total_gex": m[4], "regime": m[5], "source": m[6], "status": m[7],
        "spot_ndx": round(spot, 2) if spot else None,
        "levels": sorted(levels, key=lambda x: -x["price"]),
        "snapshots": sum(1 for ln in paste.splitlines() if ln.startswith("META|")),
        "paste_chars": len(paste),
    }
    write_if_changed(data)
    (SITE / "snapshots.txt").write_text(paste + "\n", encoding="utf-8")
    shutil.copyfile(PINE, SITE / "GEX_Levels.pine")
    print(f"Website data: {len(levels)} levels, session {data['session']}, {data['snapshots']} snapshots -> {SITE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
