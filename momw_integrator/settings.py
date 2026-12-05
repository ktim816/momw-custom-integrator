"""Application settings persisted as JSON."""

import json
import re
import time
from pathlib import Path

APP_DIR = Path.home() / ".config" / "momw-custom-integrator"
SETTINGS_FILE = APP_DIR / "settings.json"

DEFAULT_FLAGS = {
    "verbose": True,
    "run-validator": True,
    "run-navmeshtool": True,
    "dev": False,
    "no-gocoverify": False,
    "no-settings-cfg": False,
    "no-shaders-yaml": False,
    "no-delta-plugin": False,
    "no-lightfixes": False,
    "enlightened-flames": False,
    "skip-enlightened-flames": False,
    "only-tools": False,
}
FLAG_HELP = {
    "verbose": "Detailed configurator output",
    "run-validator": "Run openmw-validator after writing the config",
    "run-navmeshtool": "Build the navmesh cache (slow, but faster loading)",
    "dev": "Target an OpenMW 0.52 dev build instead of 0.51 release",
    "no-gocoverify": "Skip the groundcover verification pass",
    "no-settings-cfg": "Leave settings.cfg untouched",
    "no-shaders-yaml": "Leave shaders.yaml untouched",
    "no-delta-plugin": "Do not build delta-merged.omwaddon",
    "no-lightfixes": "Skip light fixes",
    "enlightened-flames": "Force Enlightened Flames textures on",
    "skip-enlightened-flames": "Force Enlightened Flames textures off",
    "only-tools": "Only set up the tools, skip the mod list",
}

# Refresh layer over DEFAULT_FLAGS: the baseline capture skips the navmesh build.
REFRESH_DEFAULT_FLAGS = {
    "verbose": True,
    "run-validator": True,
    "run-navmeshtool": False,
}

UMO_DEFAULT_FLAGS = {
    "sync": True,
    "verbose": False,
    "no-notifications": True,
    "beta": False,
    "no-presynced": False,
    "use-dev-mods": False,
    "skip-momw": False,
    "keep-nexus-cache": False,
    "nexus-premium": False,
    "no-nexus-premium": False,
    "no-gui": False,
    "download-only": False,
}
UMO_FLAG_HELP = {
    "sync": "Do a sync prior to the install",
    "verbose": "Print more stuff",
    "no-notifications": "Don't use desktop notifications",
    "beta": "Use beta.modding-openmw.com (needs sync)",
    "no-presynced": "Don't use presynced data (needs sync)",
    "use-dev-mods": "Use dev versions of mods (needs sync)",
    "skip-momw": "Don't update momw data (needs sync)",
    "keep-nexus-cache": "Don't clean the nexus cache before syncing",
    "nexus-premium": "Force nexus-premium handling",
    "no-nexus-premium": "Force non nexus-premium handling",
    "no-gui": "Don't call anything that breaks in a non-GUI env",
    "download-only": "Only download archives, don't extract",
}
UMO_DEFAULT_VALUES = {
    "threads": "",
    "limit-speed": "",
    "subset": "",
    "skip": "",
    "skip-tags": "",
    "momw-url": "",
}
UMO_VALUE_HELP = {
    "threads": "Max threads for download and extraction (umo default: 10)",
    "limit-speed": "Limit download speed in MiB/s",
    "subset": "Only install this subset of mods (comma separated)",
    "skip": "Skip this subset of mods (comma separated)",
    "skip-tags": "Skip mods with these tags",
    "momw-url": "URL to another running MOMW app (needs sync)",
}
UMO_EXCLUSIVE = ("nexus-premium", "no-nexus-premium")

PACK_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class Settings:
    def __init__(self):
        self.data = {
            "openmw_cfg": "",
            "customizations": "",
            "tools_pack": "",
            "mods_dir": "",
            "momw_cache_dir": "",
            "mlox_dir": "",
            "order_dir": "",
            "active_list": "",
            "last_built": {},
            "umo_ready": False,
            "umo_remove_delete_from_disk": False,
            "use_beta_site": False,
            "custom_packs": [],
            "list_flags": {},
            "refresh_flags": {},
            "list_extra": {},
            "umo_flags": {},
            "umo_values": {},
            "window": {},
        }
        self.load()

    def load(self):
        if SETTINGS_FILE.exists():
            try:
                self.data.update(json.loads(SETTINGS_FILE.read_text("utf-8")))
            except (OSError, ValueError):
                pass

    def save(self):
        APP_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(self.data, indent=2), "utf-8")

    def __getitem__(self, key):
        return self.data.get(key, "")

    def __setitem__(self, key, value):
        self.data[key] = value

    def ready(self):
        return all(Path(self[k]).is_file() for k in ("openmw_cfg", "customizations"))

    # --- manually maintained pack list ---
    def custom_packs(self):
        out = []
        for item in self.data.get("custom_packs", []):
            if isinstance(item, dict) and item.get("name"):
                out.append({"name": item["name"], "title": item.get("title", "")})
        return out

    def add_custom_pack(self, name, title=""):
        name = name.strip()
        if not PACK_NAME_RE.match(name):
            return False
        bucket = self.data.setdefault("custom_packs", [])
        for item in bucket:
            if isinstance(item, dict) and item.get("name") == name:
                item["title"] = title.strip()
                self.save()
                return True
        bucket.append({"name": name, "title": title.strip()})
        self.save()
        return True

    def forget_custom_pack(self, name):
        bucket = self.data.get("custom_packs", [])
        self.data["custom_packs"] = [
            item
            for item in bucket
            if not (isinstance(item, dict) and item.get("name") == name)
        ]
        self.save()

    # --- configurator ---
    def flags(self, pack):
        merged = dict(DEFAULT_FLAGS)
        saved = self.data.get("list_flags", {}).get(pack, {})
        merged.update({k: v for k, v in saved.items() if k in DEFAULT_FLAGS})
        return merged

    def set_flag(self, pack, flag, value):
        if flag not in DEFAULT_FLAGS:
            return
        self.data.setdefault("list_flags", {}).setdefault(pack, {})[flag] = value
        self.save()

    def refresh_defaults(self):
        merged = dict(DEFAULT_FLAGS)
        merged.update(REFRESH_DEFAULT_FLAGS)
        return merged

    def refresh_flags(self, pack):
        merged = self.refresh_defaults()
        saved = self.data.get("refresh_flags", {}).get(pack, {})
        merged.update({k: v for k, v in saved.items() if k in DEFAULT_FLAGS})
        return merged

    def set_refresh_flag(self, pack, flag, value):
        if flag not in DEFAULT_FLAGS:
            return
        self.data.setdefault("refresh_flags", {}).setdefault(pack, {})[flag] = value
        self.save()

    def extra(self, pack):
        return self.data.get("list_extra", {}).get(pack, "")

    def mark_built(self, pack):
        """Epoch of the last successful configurator run; step 2 derives MRU order."""
        if not pack:
            return
        self.data.setdefault("last_built", {})[pack] = time.time()
        self.save()

    # --- umo ---
    def umo_flags(self, pack):
        merged = dict(UMO_DEFAULT_FLAGS)
        saved = self.data.get("umo_flags", {}).get(pack, {})
        merged.update({k: bool(v) for k, v in saved.items() if k in UMO_DEFAULT_FLAGS})
        return merged

    def set_umo_flag(self, pack, flag, value):
        if flag not in UMO_DEFAULT_FLAGS:
            return
        bucket = self.data.setdefault("umo_flags", {}).setdefault(pack, {})
        bucket[flag] = bool(value)
        if value and flag in UMO_EXCLUSIVE:
            other = UMO_EXCLUSIVE[1] if flag == UMO_EXCLUSIVE[0] else UMO_EXCLUSIVE[0]
            bucket[other] = False
        self.save()

    def umo_values(self, pack):
        merged = dict(UMO_DEFAULT_VALUES)
        saved = self.data.get("umo_values", {}).get(pack, {})
        merged.update({k: str(v) for k, v in saved.items() if k in UMO_DEFAULT_VALUES})
        return merged

    def set_umo_value(self, pack, key, value):
        if key not in UMO_DEFAULT_VALUES:
            return
        self.data.setdefault("umo_values", {}).setdefault(pack, {})[key] = str(value)
        self.save()
