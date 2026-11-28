"""Read-only cross-pack contamination gate (brief 12).

Parses the live TOML with tomllib (never regex) and classifies every path value
in each block into three classes: own pack (absolute-path debt, NOT contamination),
common user dirs such as custom/ (legal from any block), and a FOREIGN pack
(contamination, red). A removeContent name absent from the pack's baseline is a
false removal (red) - bare names carry no directory prefix so the path counter
cannot see them. Common dirs come from disk/discovery, never hardcoded and never
"dir != listName" (that false-alarmed on clean expanded-vanilla).

Also runs a synthetic case independent of live state: resolve base paths and
capture a baseline for a pack that is NOT on disk while the cfg describes another
pack; no foreign entry may appear. Red before the ownership fix, green after.

Run from the project root:
    python3 tools/check_cross_pack.py
"""

import os
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "app.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import baseline, config, discovery  # noqa: E402
from momw_integrator.model import base_paths_for  # noqa: E402
from momw_integrator.openmw_cfg import read_cfg  # noqa: E402
from momw_integrator.settings import Settings  # noqa: E402

FAILURES = []


def check(label, ok):
    print("  %s %s" % ("PASS" if ok else "FAIL", label))
    if not ok:
        FAILURES.append(label)


def path_values(block):
    for v in block.get("removeData") or []:
        yield "removeData", str(v)
    for v in block.get("removeContent") or []:
        yield "removeContent", str(v)
    for ins in block.get("insert") or []:
        for key in ("insert", "after", "dest"):
            if ins.get(key):
                yield "insert." + key, str(ins[key])
        for line in (ins.get("insertBlock") or "").splitlines():
            line = line.strip()
            if line:
                yield "insert.insertBlock", line


def classify(value, list_name, mods_dir, pack_names):
    if not os.path.isabs(value):
        return "name"
    mp = mods_dir + os.sep
    if value.startswith(mp):
        seg = value[len(mp):].split(os.sep)[0]
        if seg == list_name:
            return "own_absolute"
        if seg in pack_names:
            return "foreign"
        return "common"
    return "outside"


def live_checks():
    settings = Settings()
    mods_dir = settings["mods_dir"] or ""
    cfg_data, _content = read_cfg(config.OPENMW_CFG_PATH)
    packs = discovery.discover_lists(cfg_data, mods_dir)
    pack_names = {m.name for m in packs if m.installed}
    print("=== live TOML blocks (packs=%s)" % sorted(pack_names))
    with open(config.TOML_PATH, "rb") as f:
        doc = tomllib.load(f)
    for block in doc.get("Customizations") or []:
        list_name = block.get("listName") or ""
        snap = baseline.load(list_name)
        # Content names differ in extension case between cfg (.ESP) and rules
        # (.esp); OpenMW matches them case-insensitively.
        base_content = {str(x).casefold() for x in (snap or {}).get("content") or []}
        foreign, false_rem, own_abs, common = [], [], 0, 0
        for field, value in path_values(block):
            kind = classify(value, list_name, mods_dir, pack_names)
            if kind == "foreign":
                foreign.append((field, value))
            elif kind == "own_absolute":
                own_abs += 1
            elif kind == "common":
                common += 1
            elif kind == "name" and field == "removeContent":
                if value.casefold() not in base_content:
                    false_rem.append(value)
        check("%s: no foreign-pack path" % list_name, not foreign)
        for field, value in foreign[:5]:
            print("      foreign %s: %s" % (field, value))
        check("%s: no false removeContent" % list_name, not false_rem)
        for value in false_rem[:5]:
            print("      false removal: %s" % value)
        print("      %s: own_absolute=%d common=%d (debt/legal, not red)"
              % (list_name, own_abs, common))


def synthetic_checks():
    settings = Settings()
    mods_dir = settings["mods_dir"] or ""
    cfg_data, cfg_content = read_cfg(config.OPENMW_CFG_PATH)
    # A pack that is not on disk and has no baseline; the live cfg describes
    # whichever pack is currently built. Resolving/capturing for the absent pack
    # must never borrow the cfg's pack data.
    absent = "synthetic-absent-pack"
    print("=== synthetic: absent pack vs live cfg")
    _root, _snap, base_paths, base_content = base_paths_for(
        [], mods_dir, absent, cfg_data, cfg_content
    )
    mp = mods_dir + os.sep
    foreign = [p for p in base_paths
               if p.startswith(mp) and p[len(mp):].split(os.sep)[0] != absent]
    check("base_paths_for(absent) yields no foreign path", not foreign)
    check("base_paths_for(absent) yields empty base", not base_paths)

    with tempfile.TemporaryDirectory(prefix="momw-crosspack-") as tmp:
        orig_file = baseline._file
        baseline._file = lambda pack: Path(tmp) / (pack + ".json")
        try:
            payload = baseline.capture(absent, mods_dir)
        finally:
            baseline._file = orig_file
    check("capture(absent) refuses mismatched cfg", payload is None)

    # The sort's own base resolver: collect_lists for the absent pack against the
    # live cfg must not borrow the cfg pack's paths as base or as custom.
    from momw_integrator import pipeline

    class StubState:
        cache = {}

        def set_active_pack(self, name):
            pass

        def ensure(self, kind, value):
            pass

        def prune_paths(self, paths):
            pass

        def flush(self):
            pass

        def all(self, kind):
            return set()

        def enabled(self, kind, value):
            return True

    orig_target = pipeline.target_list
    pipeline.target_list = lambda: absent
    try:
        _bp, base_paths, _cp, custom_paths, _bc = pipeline.collect_lists(
            state=StubState()
        )
    finally:
        pipeline.target_list = orig_target
    mp = mods_dir + os.sep
    packs = discovery.discover_lists(cfg_data, mods_dir)
    pack_names = {m.name for m in packs if m.installed}

    def foreign(paths):
        return [p for p in paths if p.startswith(mp)
                and p[len(mp):].split(os.sep)[0] in pack_names
                and p[len(mp):].split(os.sep)[0] != absent]

    check("collect_lists(absent) base has no foreign pack", not foreign(base_paths))
    check("collect_lists(absent) custom has no foreign pack", not foreign(custom_paths))


def main():
    live_checks()
    synthetic_checks()
    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all cross-pack checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
