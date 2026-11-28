"""Audit the customizations TOML and app state for multi-list readiness.

Run from the project root:
    python3 scripts/audit_lists.py
    python3 scripts/audit_lists.py --mods ~/Modding/mwmods
"""

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "screens" / "rule_migration.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import config
from _paths import mods_dir, require_mods

HEADING = re.compile(r"^\s*\[\[Customizations(\.[a-z]+)?\]\]\s*$")


def audit_toml(path):
    print("=== TOML:", path)
    if not path.is_file():
        print("  missing")
        return []
    text = path.read_text(encoding="utf-8")
    doc = tomllib.loads(text)
    blocks = doc.get("Customizations") or []
    names = []
    for block in blocks:
        name = block.get("listName")
        names.append(name)
        counts = {k: len(block.get(k) or []) for k in
                  ("removeData", "removeContent", "removeFallback", "removeGroundcover")}
        subs = {k: len(block.get(k) or []) for k in ("insert", "replace", "append")}
        print("  %-20s removals=%s subtables=%s" % (name, counts, subs))
    dupes = {n for n in names if names.count(n) > 1}
    print("  duplicate listName:", sorted(dupes) or "none")
    print("  blocks without listName:",
          [i for i, b in enumerate(blocks) if not b.get("listName")] or "none")

    # A sub-table binds to the most recent plain [[Customizations]] heading, so it
    # is orphaned only when it precedes any such heading.
    seen_parent = False
    orphan = []
    for number, line in enumerate(text.splitlines(), 1):
        head = HEADING.match(line)
        if not head:
            continue
        if head.group(1):
            if not seen_parent:
                orphan.append((number, line.strip()))
        else:
            seen_parent = True
    print("  sub-tables before the first [[Customizations]]:", orphan or "none")
    return names


def audit_state(names):
    print("\n=== state directory")
    state = Path(config.STATE_FILE).parent
    print(" ", state)
    known = {n for n in names if n}
    for path in sorted(state.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print("  %-32s unreadable" % path.name)
            continue
        if isinstance(raw, dict):
            verdict = "per-list" if known & set(raw) else "shared"
            print("  %-32s %-9s keys=%s" % (path.name, verdict, list(raw)[:3]))
        elif isinstance(raw, list):
            print("  %-32s %-9s items=%d" % (path.name, "LEGACY", len(raw)))
        else:
            print("  %-32s %s" % (path.name, type(raw).__name__))
    for folder in sorted(p for p in state.iterdir() if p.is_dir()):
        files = sorted(folder.glob("*.json"))
        print("  %-32s per-list  packs=%s"
              % (folder.name + "/", [f.stem for f in files] or "empty"))


def audit_follow(names):
    print("\n=== plugin_follow registries")
    try:
        from momw_integrator import plugin_follow as F
    except ImportError as exc:
        print("  not importable:", exc)
        return
    setter = getattr(F, "set_active_list", None)
    if setter is None:
        print("  set_active_list absent: registries are still shared between packs")
        return
    seen = {}
    for name in names:
        if not name:
            continue
        setter(name)
        auto, optout = F.load_auto(), F.load_optout()
        seen[name] = set(auto) | set(optout)
        print("  %-20s auto=%-4d optout=%d" % (name, len(auto), len(optout)))
    packs = list(seen)
    for i, first in enumerate(packs):
        for second in packs[i + 1:]:
            shared = seen[first] & seen[second]
            print("  tags shared by %s and %s: %d" % (first, second, len(shared)))
    setter(None)


def audit_baselines(names, mods):
    print("\n=== baseline snapshots")
    try:
        from momw_integrator import baseline as B
    except ImportError as exc:
        print("  not importable:", exc)
        return
    for name in names:
        if not name:
            continue
        snap = B.load(name)
        installed = (Path(mods) / name).is_dir()
        if snap is None:
            print("  %-20s none   (installed: %s)" % (name, "yes" if installed else "no"))
        else:
            print("  %-20s data=%-4d content=%-4d captured=%s"
                  % (name, len(snap["data"]), len(snap["content"]),
                     snap.get("captured")))


def audit_installed(mods, names):
    print("\n=== installed packs under", mods)
    base = Path(mods)
    if not base.is_dir():
        print("  directory missing")
        return
    for child in sorted(p for p in base.iterdir() if p.is_dir()):
        if child.name in ("umo", "custom", "Tools"):
            continue
        print("  %-24s TOML block: %s"
              % (child.name, "yes" if child.name in names else "no"))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mods", default=mods_dir())
    args = ap.parse_args()
    args.mods = require_mods(args.mods)
    names = audit_toml(Path(config.TOML_PATH))
    audit_state(names)
    audit_follow(names)
    audit_baselines(names, args.mods)
    audit_installed(args.mods, names)
    return 0


if __name__ == "__main__":
    sys.exit(main())
