"""Explain why one removeData rule is reported as missing while its folder exists.

Run from the project root:
    python3 scripts/diagnose_rule.py
    python3 scripts/diagnose_rule.py --rule "ModPatches/MonosMinorModdities/..."
"""

import argparse
import inspect
import os
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "screens" / "rule_migration.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import baseline, config, rule_migration as R
from _paths import mods_dir, require_mods

DEFAULT = ("ModPatches/"
           "MonosMinorModdities/UpscaledJournalandBookmarkBGReplacement/"
           "01 2x Resolution Textures")
MODS = mods_dir()


def _stored_paths(list_name):
    """Read the snapshot; a diagnostic must never re-capture and overwrite it."""
    snap = baseline.load(list_name)
    if snap is None:
        raise SystemExit("no baseline for %s - configure it first" % list_name)
    return snap["data"]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rule", default=DEFAULT)
    ap.add_argument("--list", default="expanded-vanilla")
    ap.add_argument("--root", default=None,
                    help="root the rules are relative to (default: mods/<list>)")
    ap.add_argument("--sweep", action="store_true",
                    help="check every removeData rule; exit 1 on a false missing")
    ap.add_argument("--source", action="store_true", help="also print analyze()")
    args = ap.parse_args()
    global MODS
    MODS = require_mods(MODS)

    if args.sweep:
        # The pack directory is the root removeData fragments are written against.
        # Passing the mods directory instead marks every rule needs_prefix and
        # hides the case this check exists for.
        root = args.root or os.path.join(MODS, args.list)
        paths = _stored_paths(args.list)
        doc = tomllib.loads(Path(config.TOML_PATH).read_text(encoding="utf-8"))
        rules = [x for g in doc.get("Customizations", [])
                 for x in (g.get("removeData") or [])]
        report = R.analyze(rules, paths, root)
        tally = {}
        for rec in report:
            tally[rec["status"]] = tally.get(rec["status"], 0) + 1
        print("root:", root)
        print("rules:", len(rules), "statuses:", tally)
        keys = {os.path.normpath(os.path.relpath(p, root)).lower(): p for p in paths}
        bad = []
        for rec in report:
            if rec["status"] != "missing":
                continue
            key = os.path.normpath(rec["rule"]).lower()
            hit = keys.get(key) or next(
                (v for k, v in keys.items() if k.endswith("/" + key)), None)
            if hit or os.path.isdir(os.path.join(root, rec["rule"])):
                bad.append((rec["rule"], hit))
        print("false 'missing' (folder exists):", len(bad))
        for rule, hit in bad:
            print("   ", rule)
            if hit:
                print("      ->", hit)
        return 1 if bad else 0

    rule = args.rule
    print("rule:", rule)
    print("isabs:", os.path.isabs(rule))
    print("isdir:", os.path.isdir(rule))

    # removeData fragments are pack-relative, so the pack directory is the root
    # analyze() expects; using the mods directory marks every rule needs_prefix.
    root = args.root or os.path.join(MODS, args.list)
    rel = os.path.relpath(rule, root) if os.path.isabs(rule) else rule
    print("rel to mods root:", rel)

    paths = _stored_paths(args.list)
    print("base paths:", len(paths))

    exact = [p for p in paths if os.path.normpath(p) == os.path.normpath(rule)]
    print("exact absolute match in base paths:", exact)

    tail = os.path.normpath(rel).lower()
    near = [p for p in paths
            if os.path.normpath(p).lower().endswith(tail)
            or tail.endswith(os.path.normpath(os.path.relpath(p, root)).lower())]
    print("relative-tail matches:", near[:5])

    parent = os.path.dirname(rule)
    print("parent isdir:", os.path.isdir(parent))
    print("parent in base paths:",
          [p for p in paths if os.path.normpath(p) == os.path.normpath(parent)])

    doc = tomllib.loads(Path(config.TOML_PATH).read_text(encoding="utf-8"))
    rules = [x for g in doc.get("Customizations", [])
             for x in (g.get("removeData") or [])]
    absolute = [r for r in rules if os.path.isabs(r)]
    print("removeData total:", len(rules), "absolute:", len(absolute))
    for r in absolute[:6]:
        print("   abs:", r)

    norm_rel = getattr(R, "norm_rel", None)
    if norm_rel is None:
        print("norm_rel is imported, not defined here:",
              [n for n in dir(R) if "norm" in n.lower()])
    else:
        print("norm_rel(rule):", norm_rel(rule))
        if near:
            print("norm_rel(candidate):", norm_rel(near[0]))

    try:
        report = R.analyze(rules, paths, root)
    except TypeError as exc:
        print("analyze signature:", inspect.signature(R.analyze), "error:", exc)
        report = []
    for rec in report:
        if rec.get("rule") == rule:
            print("VERDICT:", {k: rec[k] for k in
                               ("status", "proposal", "candidates")})
            break
    else:
        print("VERDICT: rule not present in analyze() output")

    if args.source:
        print("\n--- analyze ---")
        print(inspect.getsource(R.analyze))
        print("\n--- _canonical ---")
        print(inspect.getsource(R._canonical))


if __name__ == "__main__":
    main()
