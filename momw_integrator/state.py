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

from . import pack_store
from .config import STATE_FILE
from .custom_scan import PLUGIN_EXT, RULES_VERSION
from .text import abs_from_root, expand_home

VERSION = 3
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
        self._known = None
        self._written = {}
        self.cache = {"scanned_at": 0, "rules_version": 0, "root": "", "mods": {}}
        self._active_pack = None
        self.load()

    @property
    def cache(self):
        return self._cache

    @cache.setter
    def cache(self, value):
        self._cache = value
        self._known = None

    # ---------- persistence ----------
    def load(self):
        raw = self._read_state()
        cache = raw.get("custom_cache") or {}
        if cache.get("rules_version") != RULES_VERSION:
            # Detection rules changed: cached results may miss newly recognized
            # entries, so walk again once.
            cache = {}
        self.cache = {
            "scanned_at": cache.get("scanned_at") or 0,
            "rules_version": cache.get("rules_version") or 0,
            "root": cache.get("root") or "",
            "mods": dict(cache.get("mods") or {}),
        }
        self._load_off(raw)

    @property
    def known(self):
        """Discovered items, derived from the scan cache (never persisted).

        Paths are the union of every mod's data dirs (reconstructed absolute from
        the stored root); plugins are the raw names keying the merged plugins map,
        so display casing survives. Cached: the cache setter, load() and
        set_active_pack() invalidate it.
        """
        if self._known is None:
            root = self.cache.get("root") or ""
            paths, names = set(), set()
            for entry in (self.cache.get("mods") or {}).values():
                paths.update(os.path.normpath(abs_from_root(p, root)) for p in entry.get("paths") or [])
                names.update((entry.get("plugins") or {}).keys())
            self._known = {True: paths, False: names}
        return self._known

    def _read_state(self):
        if not self.path.is_file():
            return {}
        try:
            text = self.path.read_text("utf-8")
            raw = json.loads(text)
        except (OSError, ValueError):
            return {}
        self._written[self.path] = text
        return raw

    def set_active_pack(self, name):
        """Scope the disable preference to one pack; known/cache stay shared."""
        self._active_pack = name or None
        self._known = None
        self._load_off()

    def _load_off(self, raw=None):
        if self._active_pack:
            off_file = pack_store.pack_path(
                self._active_pack, "custom-off", root=self.path.parent
            )
            if off_file.is_file():
                try:
                    text = off_file.read_text("utf-8")
                    raw = json.loads(text)
                except (OSError, ValueError):
                    raw = {}
                else:
                    self._written[off_file] = text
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
        """Write the scan cache to state.json; off goes per-pack.

        state.json is solely CustomState-owned (Pending lives in packs/<pack>/pending.json), so
        this writes the payload directly — a staged toggle never rewrites the cache,
        and any legacy known_*/pending keys are dropped on the first flush.
        A payload byte-identical to the last written text is skipped, each file
        independently: an idle collect must not rewrite state on an SMR disk.
        """
        payload = {
            "version": VERSION,
            "custom_cache": self.cache,
        }
        if self._active_pack:
            off_file = pack_store.pack_path(
                self._active_pack, "custom-off", root=self.path.parent
            )
            self._write_if_changed(
                off_file,
                json.dumps(
                    {
                        "disabled_paths": sorted(self.off[True]),
                        "disabled_plugins": sorted(self.off[False]),
                    },
                    indent=2,
                ),
            )
        else:
            payload["disabled_paths"] = sorted(self.off[True])
            payload["disabled_plugins"] = sorted(self.off[False])
        self._write_if_changed(self.path, json.dumps(payload, indent=2))

    def _write_if_changed(self, path, text):
        if self._written.get(path) == text:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(path) + ".tmp")
        tmp.write_text(text, "utf-8")
        tmp.replace(path)
        self._written[path] = text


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
