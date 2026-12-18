"""Per-pack applied-replacement registry (brief 56; brief 68 rework).

A missing base path whose leaf moved inside its mod root is point-replaced
old->new in openmw.cfg AND the pack's baseline snapshots; nothing is written
to the TOML. This registry is the applied-marker: analyze_base skips recorded
paths, so an applied replacement is never re-proposed. The Base Paths tree
reads the edited baseline directly - there is no display overlay.
"""

import json

from .atomic import atomic_write_text


def _file(pack):
    from .pack_store import pack_path

    return pack_path(pack, "base-remap")


def load(pack):
    """{old_abs: new_abs} for the pack, or {} when none recorded."""
    try:
        raw = json.loads(_file(pack).read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items()}


def record(pack, pairs):
    """Merge [(old_abs, new_abs)] into the pack's registry."""
    cur = load(pack)
    for old, new in pairs:
        cur[str(old)] = str(new)
    path = _file(pack)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(cur, indent=2))