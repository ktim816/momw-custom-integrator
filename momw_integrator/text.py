"""String and path normalization helpers."""

import os
import re
from pathlib import Path


def normalize_path_part(name):
    """Strip everything except letters and digits, lowercase."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def norm_key(raw):
    """Normalize each path component but keep the separators.

    Rule matching must use this, not normalize_path_part on the whole string:
    'OAABData/HD' has to stay 'oaabdata/hd' to match a node key.
    """
    parts = [normalize_path_part(p) for p in str(raw).split(os.sep)]
    return "/".join(p for p in parts if p)


def get_prefix(name):
    match = re.match(r"^(\d+)", str(name))
    return match.group(1) if match else None


def unquote(value):
    return str(value).strip().strip('"').strip("'")


def plural(n, singular, plural_form=None):
    """Count + noun for status lines: '1 entry', '3 entries'."""
    word = singular if n == 1 else (plural_form or singular + "s")
    return "%d %s" % (n, word)


def expand_home(path_str):
    return os.path.normpath(str(path_str).replace("$HOME", str(Path.home())))


def rel_to_root(path, root):
    """Store a path relative to root when it lives under it; keep absolute otherwise.

    Scan caches relativize against mods_dir to cut the repeated prefix weight; a
    path outside the root (vanilla Data Files) stays absolute.
    """
    if root:
        prefix = root.rstrip(os.sep) + os.sep
        if path.startswith(prefix):
            return path[len(prefix):]
    return path


def abs_from_root(path, root):
    """Reconstruct an absolute path from a stored relative-or-absolute key."""
    if os.path.isabs(path):
        return path
    return os.path.normpath(os.path.join(root, path)) if root else path


def remap_ref(value, old, new):
    """New spelling for a reference naming the folder moved old->new, else None.

    Brief 68 addendum: every record naming the old path follows the replacement.
    Absolute values match old exactly or as a descendant and keep the unmatched
    tail. Relative values match a contiguous component range of old (removeData
    suffix semantics). A range inside the stable prefix or suffix still names
    the new path and is left alone; a range touching the moved span follows it,
    keeping its stable head/tail components and their spelling. A longer value
    carries its unmatched descendant tail along.
    """
    old = os.path.normpath(str(old))
    new = os.path.normpath(str(new))
    raw = str(value)
    expanded = os.path.normpath(os.path.expanduser(expand_home(raw)))
    if os.path.isabs(expanded):
        if expanded == old:
            return new
        if expanded.startswith(old + os.sep):
            return new + expanded[len(old):]
        return None
    op = [p for p in old.split(os.sep) if p]
    np = [p for p in new.split(os.sep) if p]
    vp = [p for p in raw.replace("\\", "/").split("/") if p]
    if not vp:
        return None
    c = 0
    while c < min(len(op), len(np)) and (
        normalize_path_part(op[c]) == normalize_path_part(np[c])
    ):
        c += 1
    t = 0
    while t < min(len(op), len(np)) - c and (
        normalize_path_part(op[len(op) - 1 - t])
        == normalize_path_part(np[len(np) - 1 - t])
    ):
        t += 1
    moved_end = len(op) - t
    for m in range(min(len(vp), len(op)), 0, -1):
        kv = norm_key("/".join(vp[:m]))
        for i in range(len(op) - m + 1):
            if norm_key(os.sep.join(op[i:i + m])) != kv:
                continue
            if i + m <= c or i >= moved_end:
                continue
            head = op[i:c] if i < c else []
            tail = op[moved_end:i + m] if i + m > moved_end else []
            return "/".join(head + np[c:len(np) - t] + tail + vp[m:])
    return None
