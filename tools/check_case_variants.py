"""Read-only regression: case-variant custom plugins must toggle independently.

Two custom plugins whose names differ only by case are distinct content files on
a case-sensitive filesystem. Staging a disable on one must not reset the other's
staged state, and both must be disableable at once. The pending layer used to key
custom_plugins edits by norm_key (case-insensitive), collapsing both names into
one slot. This exercises PendingEdits in memory (persist=False, nothing written)
and fails while that collapse exists.

Run from the project root:
    python3 tools/check_case_variants.py
Exit 0 = independent, 1 = collapsed.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "screens" / "rule_migration.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator.pending import KINDS, PendingEdits


def fresh():
    p = PendingEdits("case-variant-regression")
    p.edits = {k: {"add": [], "drop": []} for k in KINDS}
    return p


def main():
    a, b = "Variant Test.esp", "variant test.esp"
    p = fresh()
    disk = []

    p.set_many("custom_plugins", [a], False, disk, persist=False)
    p.set_many("custom_plugins", [b], False, disk, persist=False)
    both = p.effective("custom_plugins", disk)
    ok_both = a in both and b in both
    print("disable both -> effective: %r" % both)
    print("  both disabled independently: %s" % ok_both)

    p.set_many("custom_plugins", [a], True, both, persist=False)
    after = p.effective("custom_plugins", disk)
    ok_indep = a not in after and b in after
    print("re-enable %r -> effective: %r" % (a, after))
    print("  other stays disabled: %s" % ok_indep)

    if ok_both and ok_indep:
        print("OK: case-variant custom plugins toggle independently")
        return 0
    print("FAIL: case variants collapse into one pending slot")
    return 1


if __name__ == "__main__":
    sys.exit(main())
