"""Snapshot of the clean base load order.

momw-configurator --no-customizations writes openmw.cfg without applying
removeData, removeContent, replace or insert. That result is the authoritative
base skeleton: no custom entries can leak into it, and every base path reflects
the folder layout currently on disk.

The snapshot is stored next to the other user state so it survives restarts and
travels with a .deb install.
"""

import json
import os
import time
from pathlib import Path

from .atomic import atomic_write_text
from .config import OPENMW_CFG_PATH
from .openmw_cfg import read_cfg
from .pack_store import pack_path
from .text import normalize_path_part

VERSION = 1


SITES = ("release", "beta")


def _site():
    from .momw_api import site_mode

    return site_mode()


def _file(pack, site=None):
    """Per-(pack, site) snapshot path; the active site when none is given.

    The two sites' snapshots coexist, so a site switch SELECTS this site's base
    and leaving/returning never owes a re-capture (brief 35). A legacy unscoped
    baseline/<pack>.json is never read: it proves no site, so it owes a capture.
    """
    return pack_path(pack, "baseline", site)


def _read(path):
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if raw.get("version") != VERSION:
        return None
    return raw


def norm_rel(raw):
    parts = [normalize_path_part(p) for p in str(raw).split(os.sep)]
    return "/".join(p for p in parts if p)


def capture(pack, mods_dir, cfg_path=None):
    """Snapshot the current openmw.cfg as the baseline for one pack."""
    source = Path(cfg_path) if cfg_path else OPENMW_CFG_PATH
    data, content = read_cfg(source)
    # Tagging another pack's cfg under this name is how cross-pack contamination
    # entered baselines; refuse unless the cfg's dominant pack matches.
    from . import session

    if not session.evaluate_sync(pack, data).in_sync:
        return None
    root = os.path.join(mods_dir, pack) if mods_dir and pack else ""
    payload = {
        "version": VERSION,
        "pack": pack,
        "site": _site(),
        "root": root,
        "captured": int(time.time()),
        "source": str(source),
        "data": data,
        "content": content,
    }
    # One file per (pack, site): a second site's capture must not overwrite the
    # first's baseline, which is what drift detection is measured against.
    target = _file(pack)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, json.dumps(payload, indent=2))
    return payload


def load(pack, site=None):
    """Return the ACTIVE site's snapshot for the pack, or None when missing.

    Never falls back to another site or to a legacy unscoped file: absence owes
    a re-capture on this site, so a legacy baseline cannot falsely clear debt.
    site, when given, is the caller's resolved active site (brief 09).
    """
    return _read(_file(pack, site))


def exists(pack):
    """The ACTIVE site's snapshot file is present (existence only, no parse).

    Lets a caller decide whether baseline cards are available without reading
    the snapshot itself (the flags dialog blocks --subset/--skip on absence).
    """
    return _file(pack).is_file()


def invalidate(pack):
    """Content changed (Update/Remove): drop EVERY site's baseline.

    The disk moved, so no site's captured base order can be trusted. A site
    switch never calls this; only a content change does (brief 35).
    """
    for site in SITES:
        try:
            _file(pack, site).unlink()
        except OSError:
            pass


def replace_paths(pack, pairs):
    """Point-edit every existing site snapshot's data list old->new (brief 68).

    Schema and stamps are preserved; content names never change on a folder
    move. An absent site baseline is not created: its next capture reads the
    edited cfg. A target already present drops the old entry, never duplicates.
    Returns the number of site files edited.
    """
    mapping = {str(old): str(new) for old, new in pairs}
    edited = 0
    for site in SITES:
        path = _file(pack, site)
        raw = _read(path)
        if raw is None:
            continue
        out, seen, changed = [], set(), False
        for p in raw.get("data") or []:
            q = mapping.get(p, p)
            if q != p:
                changed = True
            if q not in seen:
                seen.add(q)
                out.append(q)
        if not changed:
            continue
        raw["data"] = out
        atomic_write_text(path, json.dumps(raw, indent=2))
        edited += 1
    return edited


def base_lists(baseline, mods_dir):
    """Split a snapshot into base paths and base content names."""
    if not baseline:
        return [], []
    root = baseline.get("root") or ""
    prefix = (root + os.sep) if root else None
    mods_prefix = (mods_dir + os.sep) if mods_dir else None
    paths, seen = [], set()
    for p in baseline.get("data", []):
        if prefix and p.startswith(prefix):
            if p not in seen:
                seen.add(p)
                paths.append(p)
        elif mods_prefix and not p.startswith(mods_prefix):
            # Vanilla Morrowind Data Files: base, and first in the cfg.
            if p not in seen:
                seen.add(p)
                paths.insert(0, p)
    return paths, list(baseline.get("content", []))


def stale_paths(baseline):
    """Baseline entries whose folder no longer exists on disk."""
    if not baseline:
        return []
    return [p for p in baseline.get("data", []) if not os.path.isdir(p)]


def rel_keys(base_paths, root):
    """Precomputed (normalized relative key, full path) pairs.

    Building this is the expensive half of rule validation; the caller caches it
    so a checkbox toggle does not re-normalize a thousand paths.
    """
    out = []
    for p in base_paths:
        key = norm_rel(os.path.relpath(p, root)) if root else norm_rel(p)
        out.append((key, p))
    return out


def covering_keys(key):
    """Every contiguous component range of a normalized relative key.

    A removeData rule covers a path when it names any such range: the whole
    path, a leading prefix, or a bare mod folder without its category.
    """
    parts = [p for p in key.split("/") if p]
    out = set()
    for i in range(len(parts)):
        for j in range(i + 1, len(parts) + 1):
            out.add("/".join(parts[i:j]))
    return out


def rule_index(base_paths, root, rel=None):
    """Map every covering key to the paths it covers. Built once, then O(1)."""
    pairs = rel if rel is not None else rel_keys(base_paths, root)
    index = {}
    for key, full in pairs:
        for ck in covering_keys(key):
            index.setdefault(ck, []).append(full)
    return index


def validate_rules(rules, base_paths, root, rel=None, index=None):
    """Resolve removeData rules against the baseline using suffix semantics."""
    prefix = (root + os.sep) if root else ""
    if index is None:
        index = rule_index(base_paths, root, rel)
    out = []
    for rule in rules:
        nr = norm_rel(rule)
        if not nr:
            continue
        matches = index.get(nr, [])
        out.append(
            {
                "rule": rule,
                "key": nr,
                "matches": matches,
                "stale": not matches,
                "resolved": matches[0] if matches else (prefix + str(rule)),
            }
        )
    return out
