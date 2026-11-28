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


def expand_home(path_str):
    return os.path.normpath(str(path_str).replace("$HOME", str(Path.home())))
