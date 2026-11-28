"""Repo hygiene: clear __pycache__, flag .bak violations, report dead symbols.

Git is the backup now (AGENTS.md Git workflow), so this tool no longer moves
.bak files into backups/. A stray .bak/.orig/.old is a workflow violation: undo
with `git restore <path>`, not a copy. Only __pycache__ (a regenerable cache, not
a backup) is removed. Everything else is a read-only report.

    python3 scripts/tidy.py            # clean cache + report
    python3 scripts/tidy.py --check    # exit 1 if any .bak copies exist (lint)
"""
import argparse
import ast
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_DIRS = [ROOT / "gui", ROOT / "momw_integrator", ROOT / "scripts"]
NOISE = ("backups", "__pycache__", ".git")
BAK = re.compile(r"\.bak\d*$|\.orig$|\.old$|~$")


def is_noise(p):
    return any(part in NOISE for part in p.parts)


def sources():
    for d in SRC_DIRS:
        for p in d.rglob("*.py"):
            if not is_noise(p) and not BAK.search(p.name):
                yield p


def clean_cache():
    removed = 0
    for d in SRC_DIRS:
        for p in sorted(d.rglob("__pycache__"), reverse=True):
            shutil.rmtree(p, ignore_errors=True)
            removed += 1
    print("pycache dirs removed:", removed)


def bak_violations():
    hits = []
    for d in SRC_DIRS:
        for p in d.rglob("*"):
            if p.is_file() and not is_noise(p) and BAK.search(p.name):
                hits.append(p.relative_to(ROOT))
    if hits:
        print("\n.bak violations (git is the backup; undo with git restore):")
        for h in hits:
            print("  " + str(h))
    else:
        print("\n.bak violations: none")
    return hits


def dead_report():
    files = list(sources())
    trees = {}
    for p in files:
        try:
            trees[p] = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
    corpus = "\n".join(p.read_text(encoding="utf-8") for p in files)

    print("\nlikely-dead private helpers / constants (0 external uses):")
    hits = 0
    for p, tree in trees.items():
        for node in tree.body:
            names = []
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names = [node.name]
            elif isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            for n in names:
                if not (n.startswith("_") or n.isupper()):
                    continue
                if len(re.findall(r"\b%s\b" % re.escape(n), corpus)) <= 1:
                    print("  %s: %s" % (p.relative_to(ROOT), n))
                    hits += 1
    if not hits:
        print("  (none)")

    # Write-only self attributes: several stores, zero reads anywhere. The
    # single-occurrence check above misses these (e.g. _custom_scanned). Private
    # names only, to keep framework-managed public attributes out of the report.
    stores, loads = set(), set()
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                base = node.value
                if isinstance(base, ast.Name) and base.id == "self":
                    (stores if isinstance(node.ctx, ast.Store) else loads).add(node.attr)
    writeonly = sorted(n for n in stores - loads if n.startswith("_"))
    print("\nwrite-only self attributes (written, never read; verify then drop):")
    if writeonly:
        for n in writeonly:
            print("  self." + n)
    else:
        print("  (none)")
    print("\ncandidates only: verify each with grep (getattr / string use).")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if any .bak copies exist; do not clean")
    args = ap.parse_args()
    if args.check:
        return 1 if bak_violations() else 0
    clean_cache()
    bak_violations()
    dead_report()
    return 0


if __name__ == "__main__":
    sys.exit(main())
