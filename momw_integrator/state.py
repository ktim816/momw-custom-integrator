"""Persistent enable/disable state for custom paths and plugins.

Everything lives in ~/.config/momw-custom-integrator/state.json, so the app is
self-contained and safe to ship as a .deb: nothing is written inside the
installed project directory.

Discovery is separate (custom_scan walks custom/ and custom/umo/). This module
only remembers which discovered items exist and which the user turned off.
Disabled items are kept even when they vanish from openmw.cfg, otherwise they
could never be switched back on.

The legacy filters/custom-*.txt files are imported once, then ignored.
"""

import json
import os
from pathlib import Path

from .config import STATE_FILE
from .custom_scan import PLUGIN_EXT
from .text import expand_home

VERSION = 1
LEGACY_PACK = "expanded-vanilla"


def _valid(is_path, value):
    """Reject prose and separator lines that legacy files carried as comments."""
    if not value:
        return False
    if is_path:
        return os.path.isabs(expand_home(value))
    return os.path.splitext(value)[1].lower() in PLUGIN_EXT


class CustomState:
    def __init__(self, path=None):
        self.path = Path(path) if path else STATE_FILE
        self.known = {True: set(), False: set()}
        self.off = {True: set(), False: set()}
        self.cache = {"scanned_at": 0, "rules_version": 0, "mods": {}}
        self._active_pack = None
        self.load()

    # ---------- persistence ----------
    def load(self):
        raw = self._read_state()
        self.known[True] = {os.path.normpath(p) for p in raw.get("known_paths", [])}
        self.known[False] = set(raw.get("known_plugins", []))
        cache = raw.get("custom_cache") or {}
        self.cache = {
            "scanned_at": cache.get("scanned_at") or 0,
            "rules_version": cache.get("rules_version") or 0,
            "mods": dict(cache.get("mods") or {}),
        }
        self._load_off(raw)

    def _read_state(self):
        if not self.path.is_file():
            return {}
        try:
            return json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def set_active_pack(self, name):
        """Scope the disable preference to one pack; known/cache stay shared."""
        self._active_pack = name or None
        self._load_off()

    def _load_off(self, raw=None):
        if self._active_pack:
            off_file = self.path.parent / "custom-off" / ("%s.json" % self._active_pack)
            if off_file.is_file():
                try:
                    raw = json.loads(off_file.read_text("utf-8"))
                except (OSError, ValueError):
                    raw = {}
            elif self._active_pack == LEGACY_PACK:
                # One-time migration: the legacy shared flags belong to the first pack.
                raw = self._read_state() if raw is None else raw
            else:
                raw = {}
        else:
            raw = self._read_state() if raw is None else raw
        self.off[True] = {os.path.normpath(p) for p in raw.get("disabled_paths", [])}
        self.off[False] = set(raw.get("disabled_plugins", []))
        self._sanitize()

    def _sanitize(self):
        """Drop entries that are not real paths or plugin names.

        Early legacy imports turned header comments into entries; this removes
        them in memory, and the next flush persists the cleanup.
        """
        for is_path in (True, False):
            self.known[is_path] = {v for v in self.known[is_path] if _valid(is_path, v)}
            self.off[is_path] = {v for v in self.off[is_path] if _valid(is_path, v)}

    def flush(self, _is_path=None):
        """Merge known/cache into state.json (pending survives); off goes per-pack."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        raw = self._read_state()
        update = {
            "version": VERSION,
            "known_paths": sorted(self.known[True]),
            "known_plugins": sorted(self.known[False]),
            "custom_cache": self.cache,
        }
        if self._active_pack:
            raw.pop("disabled_paths", None)
            raw.pop("disabled_plugins", None)
            off_file = self.path.parent / "custom-off" / ("%s.json" % self._active_pack)
            off_file.parent.mkdir(parents=True, exist_ok=True)
            off_tmp = Path(str(off_file) + ".tmp")
            off_tmp.write_text(
                json.dumps(
                    {
                        "disabled_paths": sorted(self.off[True]),
                        "disabled_plugins": sorted(self.off[False]),
                    },
                    indent=2,
                ),
                "utf-8",
            )
            off_tmp.replace(off_file)
        else:
            update["disabled_paths"] = sorted(self.off[True])
            update["disabled_plugins"] = sorted(self.off[False])
        raw.update(update)
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(json.dumps(raw, indent=2), "utf-8")
        tmp.replace(self.path)


    # ---------- query ----------
    def all(self, is_path):
        return self.known[is_path] | self.off[is_path]

    def enabled(self, is_path, value):
        return value not in self.off[is_path]

    # ---------- mutation ----------
    def ensure(self, is_path, value):
        self.known[is_path].add(value)

    def set_enabled(self, is_path, value, on):
        self.known[is_path].add(value)
        if on:
            self.off[is_path].discard(value)
        else:
            self.off[is_path].add(value)
        self.flush()

    def prune_paths(self, existing):
        """Forget discovered paths that vanished from disk.

        User intent is never pruned: a disabled path keeps its flag even when the
        folder is temporarily absent or was not recognised by the scanner, so a
        rescan can never silently re-enable it.
        """
        existing = {os.path.normpath(p) for p in existing}
        self.known[True] = {p for p in self.known[True] if p in existing}

    def prune_plugins(self, existing):
        """Same rule for plugins: discovery is pruned, the disabled flag is not."""
        existing = {n.lower() for n in existing}
        self.known[False] = {n for n in self.known[False] if n.lower() in existing}
