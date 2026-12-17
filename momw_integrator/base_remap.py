"""Per-pack base-path remap decisions (brief 56, owner decision 12-12).

A missing base path whose leaf moved inside its mod root is re-pointed old->new.
The durable expression is the TOML removeData old + insert new, which Rebuild
Config reproduces from the list data. This registry is the immediate-consistency
layer: the live openmw.cfg is point-edited old->new and the Base Paths tree
overlays the new folder for display. The baseline snapshot stays the clean
configurator capture; the overlay is display-only and never feeds rule
validation, so the removeData old rule keeps resolving against the clean base.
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


def forget(pack, olds):
    cur = load(pack)
    for old in olds:
        cur.pop(str(old), None)
    path = _file(pack)
    if cur:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(cur, indent=2))
    else:
        try:
            path.unlink()
        except OSError:
            pass


def overlay(paths, pack, remap=None):
    """Display-only old->new substitution for the Base Paths tree.

    A remapped target already present in the list is not duplicated: the old
    entry drops out instead. Rule validation never sees this mapping.
    A caller that already holds the registry (the model build) passes it in
    so the render path stays disk-free.
    """
    if remap is None:
        if not pack:
            return list(paths)
        remap = load(pack)
    if not remap:
        return list(paths)
    out, seen = [], set()
    for p in paths:
        q = remap.get(p, p)
        if q not in seen:
            seen.add(q)
            out.append(q)
    return out