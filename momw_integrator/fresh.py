"""Which custom mods appeared in the latest scan.

The New batch is computed once per scan from the discovered (cache) key sets,
old vs new, and persisted as just the batch plus the scan stamp. The full
discovered set already lives in custom_cache, so it is not duplicated here. The
batch survives until the next scan replaces it, so the New group is temporary by
construction. The very first scan flags nothing: there is no earlier set to
compare against.
"""

import json
from pathlib import Path

from .config import STATE_FILE
from .text import abs_from_root, norm_key

FRESH_FILE = STATE_FILE.parent / "fresh.json"
KEY = "__custom__"


def _read():
    try:
        return json.loads(FRESH_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _write(raw):
    FRESH_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(FRESH_FILE) + ".tmp")
    tmp.write_text(json.dumps(raw, indent=2), "utf-8")
    tmp.replace(FRESH_FILE)


def _keys(cache):
    """Normalized discovered path/plugin key sets of one scan cache."""
    cache = cache or {}
    root = cache.get("root") or ""
    paths, plugins = set(), set()
    for entry in (cache.get("mods") or {}).values():
        paths.update(norm_key(abs_from_root(p, root)) for p in entry.get("paths") or [])
        plugins.update(norm_key(name) for name in (entry.get("plugins") or {}))
    return paths, plugins


def record(new_cache, old_cache):
    """Compute and persist the New batch for this scan (discovered-set diff)."""
    cur_paths, cur_plugins = _keys(new_cache)
    prev_paths, prev_plugins = _keys(old_cache)
    new_paths = cur_paths - prev_paths if prev_paths else set()
    new_plugins = cur_plugins - prev_plugins if prev_plugins else set()
    raw = _read()
    raw[KEY] = {
        "stamp": (new_cache or {}).get("scanned_at") or 0,
        "new_paths": sorted(new_paths),
        "new_plugins": sorted(new_plugins),
    }
    _write(raw)


def batch(stamp):
    """The persisted New batch for this scan stamp, or empty sets."""
    block = _read().get(KEY) or {}
    if block.get("stamp") != stamp:
        return set(), set()
    return set(block.get("new_paths") or []), set(block.get("new_plugins") or [])
