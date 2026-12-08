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
from .custom_scan import PLUGIN_EXT, RULES_VERSION
from .text import expand_home

VERSION = 2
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
        self.off = {True: set(), False: set()}
        self.cache = {"scanned_at": 0, "rules_version": 0, "mods": {}, "base": {}}
        self._active_pack = None
        self.load()

    # ---------- persistence ----------
    def load(self):
        raw = self._read_state()
        cache = raw.get("custom_cache") or {}
        if cache.get("rules_version") != RULES_VERSION:
            # Detection rules changed: every cached result (custom mods and base
            # dirs alike) may miss newly recognized entries, so walk again once.
            cache = {}
        self.cache = {
            "scanned_at": cache.get("scanned_at") or 0,
            "rules_version": cache.get("rules_version") or 0,
            "mods": dict(cache.get("mods") or {}),
            "base": dict(cache.get("base") or {}),
        }
        self._load_off(raw)

    @property
    def known(self):
        """Discovered items, derived from the scan cache (never persisted).

        Paths are the union of every mod's data dirs; plugins are the raw names
        (names.values()), not the lower-case keys, so display casing survives.
        """
        paths, names = set(), set()
        for entry in (self.cache.get("mods") or {}).values():
            paths.update(os.path.normpath(p) for p in entry.get("paths") or [])
            names.update((entry.get("names") or {}).values())
        return {True: paths, False: names}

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
            self.off[is_path] = {v for v in self.off[is_path] if _valid(is_path, v)}

    def flush(self, _is_path=None):
        """Merge the scan cache into state.json (pending survives); off goes per-pack."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        raw = self._read_state()
        raw.pop("known_paths", None)
        raw.pop("known_plugins", None)
        update = {
            "version": VERSION,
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
    def set_enabled(self, is_path, value, on):
        """Record user intent only; discovery lives in the scan cache.

        A disabled item keeps its flag even when the folder is temporarily absent
        or was not recognized by the scanner, so a rescan can never silently
        re-enable it (all() unions the flag back into the visible set).
        """
        if on:
            self.off[is_path].discard(value)
        else:
            self.off[is_path].add(value)
        self.flush()
