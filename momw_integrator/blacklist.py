"""removeData tree model, orphan detection and plugin location index."""

import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .atomic import atomic_write_text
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


def scan_plugin_homes(paths, pack, progress=None, cache=None, root=None):
    """plugin lower-name -> [data dirs containing it]. Root-level scandir only.

    A folder is enumerated only when its mtime moved since the cached entry, so a
    warm run costs one stat per folder instead of a full directory read. Keying on
    the directory mtime is sound here because only names are cached: overwriting a
    file in place leaves the name set unchanged, while adding, removing or renaming
    one moves the mtime.

    The cache is the per-(pack, site) store packs/<pack>/base-cache/<site>.json
    (dir -> {mtime, plugins}) with keys relative to root (brief 54). A pack's
    scan writes only its own file; shared dirs (vanilla Data Files) are cached
    per pack, so two packs may hold different mtimes for one shared dir between
    their scans - each pack's next scan refreshes its own entry (owner 12-11).
    Pack membership is decided at read time by homes_from_cache(base_paths).
    A dir that cannot be stat'd or read is dropped. Written only here (a scan),
    never on a toggle.

    Returns (index, cache, changed).
    """
    import json

    from .custom_scan import RULES_VERSION
    from .text import rel_to_root

    _migrate_monolith()
    store = _base_cache_file(pack)
    if cache is None:
        cache = {}
        try:
            raw = json.loads(store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        if (
            isinstance(raw, dict)
            and raw.get("schema") == BASE_CACHE_SCHEMA
            and raw.get("rules_version") == RULES_VERSION
            and raw.get("root") == root
        ):
            cache = raw.get("dirs") or {}
    cache = dict(cache)
    index = defaultdict(list)
    changed = 0
    total = len(paths)
    for i, d in enumerate(paths):
        key = rel_to_root(os.path.normpath(d), root)
        try:
            mtime = os.stat(d).st_mtime
        except OSError:
            cache.pop(key, None)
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
                cache.pop(key, None)
                continue
            cache[key] = {"mtime": mtime, "plugins": names}
            changed += 1
        for name in names:
            index[name.lower()].append(d)
        if progress and i % 25 == 0:
            progress(i, total)

    if progress:
        progress(total, total)
    try:
        store.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            store,
            json.dumps(
                {
                    "schema": BASE_CACHE_SCHEMA,
                    "rules_version": RULES_VERSION,
                    "root": root,
                    "dirs": cache,
                },
                sort_keys=True,
            ),
        )
    except OSError:
        pass
    return dict(index), cache, changed


def read_base_cache(pack):
    """The pack's base-dir scan cache for homes_from_cache, or {} when stale/absent."""
    import json

    from .custom_scan import RULES_VERSION

    _migrate_monolith()
    try:
        raw = json.loads(_base_cache_file(pack).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if (
        isinstance(raw, dict)
        and raw.get("schema") == BASE_CACHE_SCHEMA
        and raw.get("rules_version") == RULES_VERSION
    ):
        return raw
    return {}


def rename_base_dirs(pack, pairs):
    """Base-cache dir keys follow a point replacement old->new (brief 68).

    Every existing per-(pack, site) store mirrors the move: the cached mtime
    and plugin names ride along under the new key (descendant keys too), so the
    next scan stays warm. A key already present under the new path wins; an
    absent store is not created. Returns the number of stores edited.
    """
    import json

    from . import baseline
    from .text import rel_to_root

    edited = 0
    for site in baseline.SITES:
        store = _base_cache_file(pack, site)
        try:
            raw = json.loads(store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict) or raw.get("schema") != BASE_CACHE_SCHEMA:
            continue
        root = raw.get("root") or ""
        dirs = raw.get("dirs") or {}
        changed = False
        for old, new in pairs:
            old_key = rel_to_root(os.path.normpath(str(old)), root)
            new_key = rel_to_root(os.path.normpath(str(new)), root)
            if old_key == new_key:
                continue
            for key in list(dirs):
                if key == old_key:
                    nk = new_key
                elif key.startswith(old_key + os.sep):
                    nk = new_key + key[len(old_key):]
                else:
                    continue
                dirs.setdefault(nk, dirs.pop(key))
                changed = True
        if not changed:
            continue
        raw["dirs"] = dirs
        atomic_write_text(store, json.dumps(raw, sort_keys=True))
        edited += 1
    return edited


BASE_CACHE_SCHEMA = 1


def _base_cache_file(pack, site=None):
    """Per-(pack, site) scan store; the active site when none is given.

    The site rides in the path because base_paths membership is derived from
    the baseline, and baselines are per (pack, site) (brief 54).
    """
    from .pack_store import pack_path

    return pack_path(pack, "base-cache", site)


def _migrate_monolith():
    """One-time split of the shared base-cache.json into per-(pack, site) files.

    Membership comes from each pack's STORED baseline (never the live cfg):
    base_lists yields the pack's base paths, and the monolith dirs matching
    them are adopted. An existing per-pack file wins over the monolith, so an
    interruption between writes loses nothing - the next run completes the
    remaining packs and removes the monolith once (write-new-then-remove).
    Packs without a baseline get no file; their first scan rebuilds cold.
    """
    import json

    from . import baseline, pack_store
    from .settings import Settings
    from .text import abs_from_root

    monolith = pack_store.state_root() / "base-cache.json"
    if not monolith.is_file():
        return
    try:
        raw = json.loads(monolith.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    dirs = raw.get("dirs") or {}
    mono_root = raw.get("root") or ""
    rules_version = raw.get("rules_version")
    mods_dir = Settings()["mods_dir"] or ""
    complete = True
    # The layout migration must precede the glob: baselines adopted from the
    # monolith are read from their NEW packs/<pack>/baseline/ locations.
    pack_store.migrate()
    for site in baseline.SITES:
        for path in sorted(pack_store.packs_root().glob("*/baseline/%s.json" % site)):
            pack = path.parents[1].name
            target = _base_cache_file(pack, site)
            if target.exists():
                continue
            try:
                snap = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            base_paths, _content = baseline.base_lists(snap, mods_dir)
            allowed = {os.path.normpath(p) for p in base_paths}
            extracted = {
                key: entry
                for key, entry in dirs.items()
                if os.path.normpath(abs_from_root(key, mono_root)) in allowed
            }
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(
                    target,
                    json.dumps(
                        {
                            "schema": BASE_CACHE_SCHEMA,
                            "rules_version": rules_version,
                            "root": mono_root,
                            "dirs": extracted,
                        },
                        sort_keys=True,
                    ),
                )
            except OSError:
                complete = False
    if complete:
        try:
            monolith.unlink()
        except OSError:
            pass
