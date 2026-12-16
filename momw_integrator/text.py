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
