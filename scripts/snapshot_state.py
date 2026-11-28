"""Snapshot out-of-repo state that git cannot protect.

Config state lives in ~/.config, and the MLOX/order rule dirs may live outside
the project too (settings mlox_dir/order_dir). Git backs up repo files only, so
everything outside gets one timestamped snapshot instead of scattered copies.
In-repo rule dirs are skipped: git already covers them.

    python3 scripts/snapshot_state.py
    python3 scripts/snapshot_state.py --list
    python3 scripts/snapshot_state.py --restore 20261128-025406-pre-relocate
"""
import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "backups" / "state"
KEEP = 10
CONFIG = Path.home() / ".config"


def targets():
    """Config state plus rule dirs the app points at outside the repository."""
    out = [
        CONFIG / "openmw" / "momw-customizations.toml",
        CONFIG / "momw-custom-integrator",
    ]
    try:
        raw = json.loads(
            (CONFIG / "momw-custom-integrator" / "settings.json").read_text("utf-8"))
    except (OSError, ValueError):
        raw = {}
    for key in ("mlox_dir", "order_dir"):
        value = raw.get(key)
        if not value:
            continue
        path = Path(value)
        if path.is_dir() and ROOT not in path.parents and path != ROOT:
            out.append(path)
    return out


def snapshot(tag=""):
    stamp = time.strftime("%Y%m%d-%H%M%S") + ("-" + tag if tag else "")
    dest = STORE / stamp
    dest.mkdir(parents=True, exist_ok=True)
    for src in targets():
        if not src.exists():
            print("absent:", src)
            continue
        target = dest / src.name
        if src.is_dir():
            # run/ holds host-visible terminal scripts and logs, not state.
            ignore = (shutil.ignore_patterns("run")
                      if src == CONFIG / "momw-custom-integrator" else None)
            shutil.copytree(src, target, dirs_exist_ok=True, ignore=ignore)
        else:
            shutil.copy2(src, target)
        print("saved:", src)
    old = sorted(p for p in STORE.iterdir() if p.is_dir())[:-KEEP]
    for p in old:
        shutil.rmtree(p, ignore_errors=True)
        print("pruned:", p.name)
    print("snapshot:", dest)
    return dest


def restore(stamp):
    src = STORE / stamp
    if not src.is_dir():
        raise SystemExit("no such snapshot: %s" % stamp)
    snapshot("pre-restore")
    for target in targets():
        saved = src / target.name
        if not saved.exists():
            continue
        if saved.is_dir():
            shutil.copytree(saved, target, dirs_exist_ok=True)
        else:
            shutil.copy2(saved, target)
        print("restored:", target)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--restore", metavar="STAMP")
    ap.add_argument("--tag", default="")
    args = ap.parse_args()
    if args.list:
        for p in sorted(STORE.iterdir() if STORE.is_dir() else []):
            print(p.name)
        return 0
    if args.restore:
        restore(args.restore)
        return 0
    snapshot(args.tag)
    return 0


if __name__ == "__main__":
    sys.exit(main())
