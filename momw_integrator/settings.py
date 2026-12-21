"""Application settings persisted as JSON."""

import json
import re
import time
from pathlib import Path

from .atomic import atomic_write_text
from .syntax_schemes import DEFAULT_INDENT, DEFAULT_SCHEME, INDENTS, SCHEMES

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
    "no-umo": False,
    "no-customizations": False,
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
UMO_DEFAULT_VALUES = {
    "threads": "",
    "limit-speed": "",
    "subset": "",
    "skip": "",
    "skip-tags": "",
    "momw-url": "",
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
            "generative_plugins": [],
            "generative_off": [],
            "list_flags": {},
            "list_extra": {},
            "umo_flags": {},
            "umo_values": {},
            "window": {},
            "toml_preview": {},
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
        atomic_write_text(SETTINGS_FILE, json.dumps(self.data, indent=2))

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

    # --- generated plugin marks (brief 84) ---
    def generative_plugins(self):
        """Manual GENERATED marks: exact names or * ? globs, case-insensitive."""
        return [
            m for m in self.data.get("generative_plugins", [])
            if isinstance(m, str) and m.strip()
        ]

    def generative_off(self):
        """Lowered exact names switched off the generated tail."""
        return [
            n for n in self.data.get("generative_off", [])
            if isinstance(n, str) and n.strip()
        ]

    def set_generated(self, name, generated):
        """Toggle one plugin's effective GENERATED state (off > manual > builtin).

        generated -> off: the lowered exact name joins generative_off and any
        equal manual mark is dropped. not generated -> on: the name leaves off;
        a manual mark is added only when no built-in pattern or existing mark
        already covers it.
        """
        from . import mlox_sort

        low = name.lower()
        off = self.data.setdefault("generative_off", [])
        marks = self.data.setdefault("generative_plugins", [])
        if not generated:
            if low not in {o.lower() for o in off}:
                off.append(low)
            self.data["generative_plugins"] = [
                m for m in marks if m.lower() != low
            ]
        else:
            self.data["generative_off"] = [o for o in off if o.lower() != low]
            covered = mlox_sort.builtin_generated(name) or mlox_sort.is_pinned_tail(
                name, marks, ())
            if not covered and low not in {m.lower() for m in marks}:
                marks.append(name)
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

    # --- TOML preview (brief 43) ---
    def toml_preview(self):
        saved = self.data.get("toml_preview") or {}
        indent = saved.get("indent")
        scheme = saved.get("scheme")
        return {
            "indent": indent if indent in INDENTS else DEFAULT_INDENT,
            "scheme": scheme if scheme in SCHEMES else DEFAULT_SCHEME,
        }

    def set_toml_preview(self, key, value):
        if key == "indent" and value in INDENTS:
            self.data.setdefault("toml_preview", {})[key] = value
        elif key == "scheme" and value in SCHEMES:
            self.data.setdefault("toml_preview", {})[key] = value
        else:
            return
        self.save()
