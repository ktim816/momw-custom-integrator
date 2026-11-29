"""Read momw-customizations.toml: replace rules and remove* lists."""

import os
import tomllib

from .config import TOML_PATH
from .text import expand_home


def read_toml():
    """Return (document, error). Never raises."""
    if not TOML_PATH.exists():
        return {}, None
    try:
        with open(TOML_PATH, "rb") as f:
            return tomllib.load(f), None
    except Exception as exc:
        return {}, str(exc)


def customizations(doc):
    return doc.get("Customizations", []) or []


def collect_removes(doc, list_name=None):
    """Return (removeData, removeContent, removeGroundcover, removeFallback)."""
    rd, rc, rg, rf = [], [], [], []
    for c in customizations(doc):
        if list_name and c.get("listName") != list_name:
            continue
        rd += list(c.get("removeData", []) or [])
        rc += list(c.get("removeContent", []) or [])
        rg += list(c.get("removeGroundcover", []) or [])
        rf += list(c.get("removeFallback", []) or [])
    return rd, rc, rg, rf


def load_replace_map(list_name):
    """Map normalized dest path -> source name for one pack's block."""
    doc, _err = read_toml()
    replace_map = {}
    for c in customizations(doc):
        if c.get("listName") != list_name:
            continue
        for rep in c.get("replace", []) or []:
            source, dest = rep.get("source"), rep.get("dest")
            if source and dest:
                replace_map[expand_home(dest)] = source
    return replace_map


def apply_replacements(paths, replace_map):
    """Simulate replace: source becomes dest at the same position."""
    result = []
    replaced = set()
    for p in paths:
        p_norm = os.path.normpath(p)
        new_path = p
        for dest, source in replace_map.items():
            src_norm = expand_home(source)
            if p_norm == src_norm or p_norm.endswith(os.sep + src_norm):
                new_path = dest
                replaced.add(os.path.normpath(dest))
                break
        result.append(new_path)
    return result, replaced
