"""Per-pack mlox rule scope gate (brief 13).

Synthetic only: every case runs inside a tempfile tree; live settings and rule
dirs are never written. Asserts the per-pack resolve contract:
  * mlox_my_rules.txt and EVERY mlox_*.d.txt resolve to mlox_dir/<pack>/;
  * mlox_base.txt / mlox_user.txt stay shared in the mlox_dir root;
  * ensure_pack_rules is an explicit write side that never overwrites a file;
  * read paths create nothing when the pack dir or file is absent;
  * the legacy data-file rename runs once per directory, without doubling.

Red before the per-pack fix (missing pack= kwarg / ensure symbol is caught and
reported as FAIL, not a crash), green after. Run from the project root:
    python3 tools/check_rule_scope.py
"""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "app.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import rule_paths  # noqa: E402
from momw_integrator.mlox_rules import (  # noqa: E402
    parse_data_path_order_blocks,
    parse_mlox_rules,
)

FAILURES = []
MISSING = object()


def check(label, ok, detail=""):
    print("%s %s%s" % ("PASS" if ok else "FAIL", label,
                       (" - " + detail) if detail and not ok else ""))
    if not ok:
        FAILURES.append(label)


def try_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except TypeError as exc:
        print("     (unsupported call: %s)" % exc)
        return MISSING


class StubSettings:
    """Isolate ordering from the owner's live mlox_order preferences."""

    data = {"mlox_order": [], "mlox_data_order": []}

    def __getitem__(self, key):
        return ""


def build_tree(root):
    (root / "mlox_base.txt").write_text("[Order]\nbase.esp\n", encoding="utf-8")
    (root / "mlox_user.txt").write_text("[Order]\nuser.esp\n", encoding="utf-8")
    (root / "mlox_my_rules.txt").write_text(
        "[NearEnd]\nRootLegacy.omwaddon\n", encoding="utf-8")
    (root / "mlox_data_path.d.txt").write_text(
        "[NearEnd]\nroot/legacy\n", encoding="utf-8")
    ev = root / "ev-pack"
    ev.mkdir()
    (ev / "mlox_my_rules.txt").write_text(
        "[NearEnd]\nEVOnly.omwaddon\n", encoding="utf-8")
    (ev / "mlox_data_path.d.txt").write_text("[Order]\nev/data\n", encoding="utf-8")
    (ev / "mlox_extra.d.txt").write_text("[NearEnd]\nev/extra\n", encoding="utf-8")
    ihv = root / "ihv-pack"
    ihv.mkdir()
    (ihv / "mlox_my_rules.txt").write_text(
        "[NearEnd]\nIHVOnly.omwaddon\n", encoding="utf-8")
    (ihv / "mlox_data_path.d.txt").write_text("", encoding="utf-8")
    return ev, ihv


def resolve_checks(root, ev, ihv):
    pf_ev = try_call(rule_paths.plugin_rule_files, root, pack="ev-pack")
    check("ev plugin files resolve", pf_ev is not MISSING)
    if pf_ev is not MISSING:
        check("ev plugin order base/user/my_rules",
              [p.name for p in pf_ev]
              == ["mlox_base.txt", "mlox_user.txt", "mlox_my_rules.txt"],
              str([p.name for p in pf_ev]))
        check("ev base/user stay in root",
              pf_ev[0].parent == root and pf_ev[1].parent == root)
        check("ev my_rules lives in pack dir", pf_ev[2].parent == ev)

    pf_ihv = try_call(rule_paths.plugin_rule_files, root, pack="ihv-pack")
    check("ihv plugin files resolve", pf_ihv is not MISSING)
    if pf_ihv is not MISSING and pf_ev is not MISSING:
        check("ihv my_rules lives in pack dir",
              pf_ihv[-1].parent == ihv and pf_ihv[-1].name == "mlox_my_rules.txt")
        check("base/user shared across packs",
              pf_ev[0] == pf_ihv[0] and pf_ev[1] == pf_ihv[1])
        check("no ev path leaks into ihv plugin rules",
              not any(ev in p.parents for p in pf_ihv))

    df_ev = try_call(rule_paths.data_path_rule_files, root, pack="ev-pack")
    check("ev data files resolve", df_ev is not MISSING)
    if df_ev is not MISSING:
        check("ev reads ALL pack .d.txt incl. unseeded glob",
              [p.name for p in df_ev]
              == ["mlox_data_path.d.txt", "mlox_extra.d.txt"],
              str([p.name for p in df_ev]))
        check("ev data files live in pack dir",
              all(p.parent == ev for p in df_ev))

    df_ihv = try_call(rule_paths.data_path_rule_files, root, pack="ihv-pack")
    check("ihv data files resolve", df_ihv is not MISSING)
    if df_ihv is not MISSING:
        check("ihv data scoped to own pack dir",
              [p.name for p in df_ihv] == ["mlox_data_path.d.txt"]
              and all(p.parent == ihv for p in df_ihv))

    my = try_call(rule_paths.my_rules_file, root, pack="ihv-pack")
    check("my_rules_file(pack) points into pack dir",
          my is not MISSING and my == ihv / "mlox_my_rules.txt")

    st = try_call(rule_paths.status, mlox=root, pack="ev-pack")
    check("status(pack) counts pack data rules",
          st is not MISSING and st["data_rule_count"] == 2)


def ensure_checks(root, ev, ihv):
    ensure = getattr(rule_paths, "ensure_pack_rules", None)
    check("ensure_pack_rules exists (write side)", ensure is not None)
    if ensure is None:
        return
    ensure("fresh-pack", mlox=root)
    fresh = root / "fresh-pack"
    check("ensure creates pack dir + empty seeds",
          fresh.is_dir()
          and (fresh / "mlox_my_rules.txt").read_text(encoding="utf-8") == ""
          and (fresh / "mlox_data_path.d.txt").read_text(encoding="utf-8") == "")

    marker = "; MARKER - must survive re-seeding\n[NearEnd]\nEVOnly.omwaddon\n"
    (ev / "mlox_my_rules.txt").write_text(marker, encoding="utf-8")
    ensure("ev-pack", mlox=root)
    check("ensure never overwrites a marked file",
          (ev / "mlox_my_rules.txt").read_text(encoding="utf-8") == marker)
    ensure("ihv-pack", mlox=root)
    check("ensure keeps an empty seed empty (no truncate/rewrite)",
          (ihv / "mlox_data_path.d.txt").read_text(encoding="utf-8") == "")

    before = {p.name for p in root.iterdir()}
    ensure("", mlox=root)
    check("ensure('') is a no-op", {p.name for p in root.iterdir()} == before)


def purity_checks(tmp):
    readers = (
        rule_paths.discover,
        rule_paths.discover_data,
        rule_paths.ordered_names,
        rule_paths.ordered_data_names,
        rule_paths.plugin_rule_files,
        rule_paths.data_path_rule_files,
        rule_paths.my_rules_file,
        rule_paths.data_path_rules_file,
    )
    empty = tmp / "empty-root"
    empty.mkdir()
    results = [try_call(fn, empty, pack="ghost") for fn in readers]
    results.append(try_call(rule_paths.status, mlox=empty, pack="ghost"))
    check("readers accept pack= without error",
          all(r is not MISSING for r in results))
    check("reading a missing pack dir creates nothing",
          not list(empty.iterdir()), str(list(empty.iterdir())))

    absent = tmp / "absent-root"
    results = [try_call(fn, absent, pack="ghost") for fn in readers]
    check("reading a missing mlox root creates nothing",
          all(r is not MISSING for r in results) and not absent.exists())


def legacy_checks(root, tmp):
    leg = root / "leg-pack"
    leg.mkdir()
    (leg / "mlox_data_path_rules.txt").write_text(
        "[Order]\nleg/data\n", encoding="utf-8")
    first = try_call(rule_paths.discover_data, root, pack="leg-pack")
    second = try_call(rule_paths.discover_data, root, pack="leg-pack")
    check("legacy rename in pack dir happens once, no doubling",
          first is not MISSING and first == ["mlox_data_path.d.txt"]
          and second == first
          and not (leg / "mlox_data_path_rules.txt").exists()
          and (leg / "mlox_data_path.d.txt").read_text(encoding="utf-8")
          == "[Order]\nleg/data\n")

    root2 = tmp / "legacy-root"
    root2.mkdir()
    (root2 / "mlox_data_path_rules.txt").write_text("x\n", encoding="utf-8")
    names = rule_paths.discover_data(root2)
    check("root legacy rename still works (no pack)",
          names == ["mlox_data_path.d.txt"]
          and not (root2 / "mlox_data_path_rules.txt").exists())


def parser_checks(tmp):
    check("missing plugin rule file parses as no rules",
          parse_mlox_rules([tmp / "missing.txt"]) == ([], [], []))
    empty = tmp / "empty.txt"
    empty.write_text("", encoding="utf-8")
    check("empty plugin rule file parses as no rules",
          parse_mlox_rules([empty]) == ([], [], []))
    check("missing data rule file parses as no rules",
          parse_data_path_order_blocks(tmp / "missing.txt") == ([], []))


def main():
    rule_paths.Settings = StubSettings
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        root = tmp / "mlox"
        root.mkdir()
        ev, ihv = build_tree(root)
        resolve_checks(root, ev, ihv)
        ensure_checks(root, ev, ihv)
        purity_checks(tmp)
        legacy_checks(root, tmp)
        parser_checks(tmp)
    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all rule-scope checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
