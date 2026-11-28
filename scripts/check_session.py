"""Read-only PackSession smoke: live sync verdict plus hypothetical selections.

Never calls PackSession.select() - that writes settings.json.

Run from the project root:
    python3 scripts/check_session.py
"""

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
from momw_integrator.openmw_cfg import read_cfg
from momw_integrator.session import PackSession, evaluate_sync
from momw_integrator.settings import Settings


def main():
    settings = Settings()
    session = PackSession(settings)
    status = session.sync_status()
    print("=== live session")
    print("  selected:  %s" % (status.selected or "(none)"))
    print("  cfg pack:  %s" % status.cfg_pack)
    print("  in sync:   %s%s" % (
        status.in_sync, "" if status.in_sync else " (%s)" % status.reason))

    print("\n=== hypothetical selections (never written)")
    cfg_path = settings["openmw_cfg"] or str(config.OPENMW_CFG_PATH)
    cfg_data, _content = read_cfg(cfg_path)
    toml_path = Path(config.TOML_PATH)
    doc = tomllib.loads(toml_path.read_text("utf-8")) if toml_path.is_file() else {}
    for block in doc.get("Customizations") or []:
        pack = block.get("listName")
        if not pack:
            continue
        st = evaluate_sync(pack, cfg_data)
        print("  %-26s in_sync=%s reason=%s" % (pack, st.in_sync, st.reason or "-"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
