"""Which custom mods appeared in the latest scan.

A snapshot of the discovered set is kept per pack, stamped with the scan's
scanned_at. Anything present now but absent from the previous snapshot is new.
The batch survives until the next scan replaces the snapshot, so the New group is
temporary by construction. The very first scan flags nothing: there is no earlier
set to compare against.
"""

import json
from pathlib import Path

from .config import STATE_FILE
from .text import norm_key

FRESH_FILE = STATE_FILE.parent / "fresh.json"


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


def sync(pack, stamp, paths, plugins):
    """Return (new_paths, new_plugins) as normalized key sets for this scan."""
    raw = _read()
    block = raw.get(pack or "") or {}
    prev_paths = set(block.get("paths") or [])
    prev_plugins = set(block.get("plugins") or [])
    cur_paths = {norm_key(p) for p in paths}
    cur_plugins = {norm_key(p) for p in plugins}

    if block.get("stamp") == stamp and "new_paths" in block:
        return set(block.get("new_paths") or []), set(block.get("new_plugins") or [])

    new_paths = cur_paths - prev_paths if prev_paths else set()
    new_plugins = cur_plugins - prev_plugins if prev_plugins else set()
    raw[pack or ""] = {
        "stamp": stamp,
        "paths": sorted(cur_paths),
        "plugins": sorted(cur_plugins),
        "new_paths": sorted(new_paths),
        "new_plugins": sorted(new_plugins),
    }
    _write(raw)
    return new_paths, new_plugins
