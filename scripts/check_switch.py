"""Report whether the UI's pack and openmw.cfg agree, and what a switch owes.

Run from the project root:
    python3 scripts/check_switch.py
"""

import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "screens" / "rule_migration.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import baseline, config, pipeline as P
from momw_integrator.openmw_cfg import read_cfg
from momw_integrator.session import evaluate_sync, pack_from_cfg


def show(label, value):
    print("  %-26s %s" % (label, value))


def main():
    state = Path(config.STATE_FILE).parent

    print("=== what openmw.cfg points at")
    cfg_data, cfg_content = read_cfg(config.OPENMW_CFG_PATH)
    name, mods_dir, root = P.active_pack(cfg_data)
    cfg_name = pack_from_cfg(cfg_data, mods_dir) or name
    show("active_pack", name)
    show("cfg pack", cfg_name)
    show("mods_dir", mods_dir)
    show("root", root)
    show("cfg data lines", len(cfg_data))
    show("cfg content lines", len(cfg_content))

    print("\n=== stored selection and debt")
    for file in ("settings.json", "rebuild-debt.json", "fresh.json"):
        path = state / file
        if not path.is_file():
            show(file, "absent")
            continue
        raw = json.loads(path.read_text("utf-8"))
        if file == "settings.json":
            hits = {k: v for k, v in raw.items()
                    if any(t in k.lower() for t in ("list", "pack", "current"))}
            show("settings keys", sorted(raw))
            show("selection-ish keys", hits)
        else:
            show(file, raw)

    print("\n=== per-pack readiness")
    doc = tomllib.loads(Path(config.TOML_PATH).read_text("utf-8"))
    for block in doc.get("Customizations") or []:
        pack = block.get("listName")
        if not pack:
            continue
        installed = (Path(mods_dir or "/nonexistent") / pack).is_dir()
        snap = baseline.load(pack)
        rules = len(block.get("removeData") or []) + len(block.get("removeContent") or [])
        show(pack, "installed=%s baseline=%s rules=%d cfg_active=%s"
             % (installed, bool(snap), rules, pack == cfg_name))
        if pack != cfg_name and rules:
            print("      rules are inert until the cfg is rebuilt for this pack")
    print("\n=== switch verdict")
    sel = json.loads((state / "settings.json").read_text("utf-8")).get("active_list")
    status = evaluate_sync(sel or "", cfg_data)
    if not status.in_sync:
        print("  MISMATCH selected=%s cfg=%s" % (sel, status.cfg_pack))
        print("  rules are read for the selection while the cfg describes another pack")
        print("  Refresh & Rebuild is required before editing or configuring")
    else:
        print("  in sync: %s" % sel)
    configured = json.loads((state / "settings.json").read_text("utf-8")).get(
        "configured_packs") or []
    print("  configured_packs:", configured)
    if sel and sel not in configured:
        print("  selected pack has never been configured - no cfg of its own yet")
    return 0


if __name__ == "__main__":
    sys.exit(main())
