"""Report which packs are installed and which of their rules need adapting.

Run from the project root:
    python3 scripts/survey_packs.py
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "screens" / "rule_migration.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import customizations, rule_migration as R
from _paths import mods_dir, require_mods


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mods", default=mods_dir())
    args = ap.parse_args()
    args.mods = require_mods(args.mods)

    doc, err = customizations.read_toml()
    if err:
        print("TOML error:", err)
        return 1
    report = R.survey_packs(doc, args.mods)
    if not report:
        print("no Customizations blocks")
        return 0
    actionable = 0
    for entry in report:
        print("%-20s installed=%-5s baseline=%-5s  %s"
              % (entry["pack"], entry["installed"], entry["baseline"], entry["note"]))
        tally = {}
        for rec in entry["problems"]:
            key = (rec.get("field"), rec.get("status"))
            tally[key] = tally.get(key, 0) + 1
        for (field, status), count in sorted(tally.items()):
            print("    %-14s %-14s %d" % (field, status, count))
        actionable += len(entry["problems"])
    print("total actionable:", actionable)
    return 0


if __name__ == "__main__":
    sys.exit(main())
