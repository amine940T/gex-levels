"""Cloud update of the GEX website (runs in GitHub Actions; same steps as OTEX_daily.ps1 on the PC).

  1. gex/run.py           Yahoo chains. Live only while New York is open and the chain passes the quality
                          check (each good one is saved as a snapshot); otherwise the last New York snapshot,
                          re-priced to now. Status DELAYED / CLOSE / SNAPSHOT, or CHECK when nothing valid.
  2. suite_levels.py      ranked Γ/λ levels, tiers, 0DTE            (only with a valid status)
  3. log_gex_history.py   history + paste text                       (only with a valid status)
  4. export_site.py       website data: last valid snapshot, or "waiting" if there has never been one
  5. copies data/latest.json + data/snapshots.txt to the site root (the workflow commits them)

State that must survive between runs (New York snapshots, history) lives in --state and is saved by the
workflow on the "gex-state" branch.
Usage:  python pipeline/cloud_run.py --state <dir> --site <repo root>
"""
import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
GOOD = {"DELAYED", "CLOSE", "SNAPSHOT", "OK", "LIVE"}
# state dir  <->  location inside pipeline/
STATE_MAP = {"snapshots": HERE / "gex" / "output" / "snapshots",
             "gex_history": HERE / "gex_history",
             "GEX_snapshots.txt": HERE / "GEX_snapshots.txt"}
DATA_FILES = ("latest.json", "snapshots.txt")


def copy_any(src: Path, dst: Path):
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)
    elif src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def run(args, cwd=HERE) -> int:
    print("$", " ".join(args), flush=True)
    return subprocess.run([sys.executable, *args], cwd=cwd).returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True, type=Path)
    ap.add_argument("--site", required=True, type=Path)
    a = ap.parse_args()
    a.state.mkdir(parents=True, exist_ok=True)
    et = datetime.now(ZoneInfo("America/New_York"))

    # restore state + the site's current data (export_site compares with it)
    for name, here in STATE_MAP.items():
        copy_any(a.state / name, here)
    for f in DATA_FILES:
        copy_any(a.site / "data" / f, HERE / "website" / "data" / f)

    rc = run(["run.py", "--source", "yahoo"], cwd=HERE / "gex")
    rep = HERE / "gex" / "output" / "run_report.json"
    status = json.loads(rep.read_text(encoding="utf-8")).get("status", "") if rep.exists() else ""
    valid = rc == 0 and str(status).upper() in GOOD
    if valid:
        if run(["suite_levels.py"]) != 0:
            print("WARNING: suite_levels.py failed - plain levels only")
        if run(["log_gex_history.py"]) != 0:
            print("FAILED: history logger")
            return 1
        shutil.copy2(HERE / "gex_history" / "otex_history_paste.txt", HERE / "GEX_snapshots.txt")
    if run(["export_site.py"]) != 0:
        return 1
    for f in DATA_FILES:
        copy_any(HERE / "website" / "data" / f, a.site / "data" / f)

    # save state back
    for name, here in STATE_MAP.items():
        copy_any(here, a.state / name)
    line = (f"{et:%Y-%m-%d %H:%M} ET  status {status or 'none'}  "
            + ("OK - levels updated" if valid else "WAITING - no valid New York data, site keeps the last valid snapshot"))
    (a.state / "gex_history").mkdir(exist_ok=True)
    with open(a.state / "gex_history" / "cloud_log.txt", "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
