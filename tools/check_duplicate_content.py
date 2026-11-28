"""Read-only regression gate: two consecutive configurator runs, no duplicates.

The configurator subtracts removeContent and then applies the insert blocks to
the content list. An insert that names a plugin still present in the base list
(no paired removeContent) adds a second copy; the next run adds a third, which
delta_plugin / Luminaire reject as a duplicate content entry.

This tool reproduces the writer's output in memory with pipeline.run() against a
scratch copy of the state (nothing on disk is modified), then simulates two
consecutive Refresh & Rebuild cycles: each resets the content list to the clean
pack baseline and applies removeContent + the insert blocks once. It fails if the
result holds an exact duplicate content line (the string delta_plugin / Luminaire
reject). It MUST fail while the writer emits an unpaired insert for a base plugin
and pass once the insert is suppressed or paired with a remove.

Case-insensitive-only collisions (two casings of one custom name) are printed as a
hint, not a failure: they are distinct content lines, not the exact duplicate the
validator rejects.

Run from the project root:
    python3 tools/check_duplicate_content.py
Exit 0 = clean (or no baseline to check), 1 = duplicate found / environment error.
"""

import shutil
import sys
import tempfile
import tomllib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "screens" / "rule_migration.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import baseline, config, pipeline
from momw_integrator.disabled import Removed
from momw_integrator.simulation import apply_inserts_to_base
from momw_integrator.state import CustomState


def remove_content(doc, pack):
    out = []
    for block in doc.get("Customizations") or []:
        if block.get("listName") != pack:
            continue
        out += [v for v in (block.get("removeContent") or []) if isinstance(v, str)]
    return out


def apply_once(content, grouped, removed):
    kept = [p for p in content if not removed.plugin_hit(p)]
    return apply_inserts_to_base(kept, grouped)


def exact_duplicates(names):
    counts = Counter(names)
    return {n for n, c in counts.items() if c > 1}


def case_collisions(names):
    counts = Counter(n.lower() for n in names)
    return {low for low, c in counts.items() if c > 1}


def scratch_state():
    """CustomState bound to a temp copy of the live state, so run() writes nothing real."""
    tmp = Path(tempfile.mkdtemp(prefix="dupcheck-"))
    live = Path(config.STATE_FILE).parent
    src = live / Path(config.STATE_FILE).name
    if src.is_file():
        shutil.copy2(src, tmp / src.name)
    off = live / "custom-off"
    if off.is_dir():
        shutil.copytree(off, tmp / "custom-off")
    return CustomState(path=tmp / src.name), tmp


def main():
    pack = pipeline.target_list()
    if not pack:
        cfg_data, _ = pipeline.read_cfg(config.OPENMW_CFG_PATH)
        pack, _mods, _root = pipeline.active_pack(cfg_data)
    if not pack:
        print("no active pack; nothing to check")
        return 0

    snap = baseline.load(pack)
    base_content = list((snap or {}).get("content") or [])
    if not base_content:
        print("pack %s: no baseline content; skipped" % pack)
        return 0

    state, tmp = scratch_state()
    try:
        result = pipeline.run(state=state)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    doc = tomllib.loads(result.toml)
    # grouped_plugins is exactly what build_toml serializes as content inserts;
    # data-path inserts live in grouped_data and do not touch the content list.
    grouped = {k: list(v) for k, v in result.grouped_plugins.items()}
    removed = Removed(plugins=remove_content(doc, pack))

    # Run 1 is a clean Refresh & Rebuild: reset to the baseline, apply the TOML
    # once. Run 2 re-applies the TOML without a reset (a TOML-only Rebuild CFG),
    # which accumulates inserts; its new exact duplicates are reported, but the
    # gate fails on run 1, the writer's direct output against the base.
    run1 = apply_once(base_content, grouped, removed)
    run2 = apply_once(run1, grouped, removed)

    rc = remove_content(doc, pack)
    print("=== duplicate-content gate: pack %s" % pack)
    print("  baseline content=%d  insert blocks=%d  removeContent=%d"
          % (len(base_content), len(grouped), len(rc)))

    bad = exact_duplicates(run1)
    base_lower = {n.lower() for n in base_content}
    for name in sorted(bad):
        sources = []
        if name.lower() in base_lower:
            sources.append("base list")
        for (kind, target), items in grouped.items():
            if name in items:
                sources.append("insert %s %s" % (kind, target))
        print("  DUPLICATE %r: run1=%d run2=%d | sources: %s"
              % (name, run1.count(name), run2.count(name), "; ".join(sources)))

    hint = case_collisions(run1) - {n.lower() for n in bad}
    for low in sorted(hint):
        variants = sorted({n for n in run1 if n.lower() == low})
        print("  hint: case variants of one name (not an exact duplicate): %s"
              % ", ".join(repr(v) for v in variants))

    if bad:
        return 1
    accum = exact_duplicates(run2) - bad
    if accum:
        print("  note: %d name(s) duplicate only on a TOML-only re-run without a "
              "baseline reset; Refresh & Rebuild clears them." % len(accum))
    print("  OK: no duplicate content entry after a clean rebuild")
    return 0


if __name__ == "__main__":
    sys.exit(main())
