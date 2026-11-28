"""Read-only regression: the configurator must apply the TOML exactly once.

momw-configurator auto-loads <openmw cfg dir>/momw-customizations.toml. Passing
--customization-files with that same path loads it a second time and applies every
insert twice (duplicate content lines). configurator_command must therefore omit
the flag for the auto-discovered default and pass it only for a different path.

Run from the project root:
    python3 tools/check_single_apply.py
Exit 0 = single apply, 1 = double load.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "screens" / "rule_migration.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import commands, config


class StubSettings:
    def __init__(self, customizations):
        self._d = {
            "openmw_cfg": str(config.OPENMW_CFG_PATH),
            "customizations": customizations,
        }
        self.data = self._d

    def __getitem__(self, key):
        return self._d.get(key, "")

    def flags(self, pack):
        return {}

    def extra(self, pack):
        return ""


def cmd(customizations, baseline_refresh=False):
    return commands.configurator_command(
        {}, StubSettings(customizations), "/mods", "expanded-vanilla",
        baseline_refresh=baseline_refresh,
    )


def main():
    ok = True

    default = cmd(str(config.TOML_PATH))
    hit = "--customization-files" in default
    print("default path: --customization-files present = %s (want False)" % hit)
    ok &= not hit

    other = cmd("/tmp/other-customizations.toml")
    hit = "--customization-files" in other
    print("other path:   --customization-files present = %s (want True)" % hit)
    ok &= hit

    refresh = cmd(str(config.TOML_PATH), baseline_refresh=True)
    clean = "--no-customizations" in refresh and "--customization-files" not in refresh
    print("baseline refresh: --no-customizations and no flag = %s (want True)" % clean)
    ok &= clean

    if ok:
        print("OK: customization file applied exactly once")
        return 0
    print("FAIL: customization file would be loaded twice")
    return 1


if __name__ == "__main__":
    sys.exit(main())
