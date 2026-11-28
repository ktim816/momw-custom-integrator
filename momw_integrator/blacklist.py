"""removeData tree model, orphan detection and plugin location index."""

import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .text import norm_key, normalize_path_part

PLUGIN_EXT = {".esp", ".esm", ".omwaddon", ".omwgame", ".omwscripts"}


@dataclass
class Node:
    name: str
    key: str
    raw: str
    full: str = ""
    is_data: bool = False
    children: dict = field(default_factory=dict)


def build_tree(paths, root):
    rootnode = Node(Path(root).name if root else "data", "", "")
    for p in paths:
        rel = os.path.relpath(p, root) if root else p.lstrip(os.sep)
        if rel.startswith(".."):
            rel = os.path.basename(p)
        node, acc_raw, acc_key = rootnode, [], []
        for part in [x for x in rel.split(os.sep) if x not in (".", "")]:
            acc_raw.append(part)
            acc_key.append(normalize_path_part(part))
            if part not in node.children:
                node.children[part] = Node(part, "/".join(acc_key), "/".join(acc_raw))
            node = node.children[part]
        node.full = p
        node.is_data = True
    return rootnode


def prepare(rules):
    """Normalize once. Re-normalizing per node was the main rebuild cost."""
    out = []
    for rule in rules:
        nr = norm_key(rule)
        if nr:
            out.append((rule, nr))
    return out


def state_pre(key, prepared):
    """Same semantics as rule_state, but with pre-normalized rules."""
    nk = norm_key(key)
    for rule, nr in prepared:
        if nk == nr or nk.endswith("/" + nr):
            return "explicit", rule
    parts = nk.split("/")
    for i in range(1, len(parts)):
        anc = "/".join(parts[:i])
        for rule, nr in prepared:
            if anc == nr or anc.endswith("/" + nr):
                return "inherited", rule
    return None, None


def rule_state(key, rules):
    """Backwards-compatible wrapper."""
    return state_pre(key, prepare(rules))


def scan_plugin_homes(paths, progress=None, cache=None, known=None, pack=None):
    """plugin lower-name -> [data dirs containing it]. Root-level scandir only.

    A folder is enumerated only when its mtime moved since the cached entry, so a
    warm run costs one stat per folder instead of a full directory read. Keying on
    the directory mtime is sound here because only names are cached: overwriting a
    file in place leaves the name set unchanged, while adding, removing or renaming
    one moves the mtime.

    The store carries RULES_VERSION for the same reason custom_scan does: widened
    plugin extensions must invalidate entries produced by the old rules.

    Returns (index, cache, changed).
    """
    import json
    from pathlib import Path

    from . import config
    from .custom_scan import RULES_VERSION

    # Per-pack store mirrors baseline/<pack>.json; without a pack the scan is
    # memory-only so callers never touch another pack's cache.
    store = (
        Path(config.STATE_FILE).parent / "base-plugin-homes" / (pack + ".json")
        if pack
        else None
    )
    if cache is None:
        cache = {}
        if store is not None:
            try:
                raw = json.loads(store.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            if isinstance(raw, dict) and raw.get("rules_version") == RULES_VERSION:
                cache = raw.get("dirs") or {}
    cache = dict(cache)

    index = defaultdict(list)
    for low, dirs in (known or {}).items():
        for d in dirs:
            index[low].append(d)

    live, changed = set(), 0
    total = len(paths)
    for i, d in enumerate(paths):
        key = os.path.normpath(d)
        live.add(key)
        try:
            mtime = os.stat(d).st_mtime
        except OSError:
            continue
        entry = cache.get(key)
        if entry and entry.get("mtime") == mtime:
            names = entry.get("plugins") or []
        else:
            names = []
            try:
                with os.scandir(d) as it:
                    for e in it:
                        try:
                            if (
                                e.is_file()
                                and os.path.splitext(e.name)[1].lower() in PLUGIN_EXT
                            ):
                                names.append(e.name)
                        except OSError:
                            continue
            except OSError:
                continue
            cache[key] = {"mtime": mtime, "plugins": names}
            changed += 1
        for name in names:
            index[name.lower()].append(d)
        if progress and i % 25 == 0:
            progress(i, total)

    for key in list(cache):
        if key not in live:
            del cache[key]
    if progress:
        progress(total, total)
    if store is not None:
        try:
            store.parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(str(store) + ".tmp")
            tmp.write_text(
                json.dumps({"rules_version": RULES_VERSION, "dirs": cache}, sort_keys=True),
                encoding="utf-8",
            )
            tmp.replace(store)
        except OSError:
            pass
    return dict(index), cache, changed
