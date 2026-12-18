"""Missing-path repair: moved-folder candidates and insert anchors (brief 01 B).

Split out of rule_migration.py.
"""
import os

from .baseline import norm_rel
from .custom_scan import PLUGIN_EXT
from .text import expand_home
from .text import normalize_path_part

from .rule_fields import INSERT_FIELD, PATH_FIELD, SEARCH_MAX_DEPTH, SEARCH_MAX_SCANDIRS


def _plugin_names(path):
    """Actual plugin file names at the top level of one data directory.

    One scandir, no recursion: plugins sit at the top level. Shared by
    plugin_index and the moved detectors' content evidence (brief 69).
    """
    out = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if os.path.splitext(entry.name)[1].lower() in PLUGIN_EXT:
                    out.append(entry.name)
    except OSError:
        pass
    return out


def _walk_dirs(root, cache):
    """Directory listing under one search root, cached per rule_report cycle.

    Several missing lines can share a search root (the mod folder, or the
    shared vanilla Data Files dir), so the walk runs once per root per cycle,
    never once per line. The depth and scandir budgets cap the worst case.
    """
    if root in cache:
        return cache[root]
    out = []
    stack = [(root, 0)]
    calls = 0
    while stack and calls < SEARCH_MAX_SCANDIRS:
        current, depth = stack.pop()
        calls += 1
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    out.append(entry.path)
                    if depth + 1 < SEARCH_MAX_DEPTH:
                        stack.append((entry.path, depth + 1))
        except OSError:
            continue
    cache[root] = out
    return out


def _moved_data_candidates(source, root, keys, cache):
    """Same-basename folders under the rule's mod root, covered by the base.

    The leaf moved inside its mod: the search root is the mod anchor
    (category/mod for a qualified rule, the bare mod name for a two-component
    one). A vanished anchor means the mod itself is gone - no same-mod search
    exists, and the rule keeps the legacy missing verdict. Candidates must be
    covered by a base path, so a remap never points at a folder the load order
    does not know.
    """
    parts = [p for p in source.split(os.sep) if p]
    if ".." in parts or len(parts) < 2:
        return []
    n = 2 if len(parts) >= 3 else 1
    anchor = os.path.join(root, *parts[:n])
    if not os.path.isdir(anchor):
        return []
    leaf = parts[-1]
    out = []
    for path in _walk_dirs(anchor, cache):
        if os.path.basename(path) != leaf:
            continue
        rel = os.path.relpath(path, root)
        nr = norm_rel(rel)
        if any(k == nr or k.startswith(nr + "/") for k in keys):
            out.append(rel)
    return sorted(out, key=lambda c: (len(c.split(os.sep)), c))


def _custom_mod_root(path):
    """The custom/[umo/]<Mod> prefix of a custom data path, or '' at/above it."""
    parts = str(path).split(os.sep)
    if "custom" not in parts:
        return ""
    i = parts.index("custom")
    end = i + 2
    if parts[i + 1 : i + 2] == ["umo"]:
        end = i + 3
    if end >= len(parts):
        return ""
    return os.sep.join(parts[:end])


def _moved_path_candidates(path, cache):
    """Normalized-leaf folders under the custom mod root (briefs 55, 69).

    One predicate covers the deep move and the single-level sibling repair:
    a renamed level next to the vanished one is a depth-1 hit of the same
    walk, so case and spacing changes ('Data Files' -> 'Data files') match
    too. At/above the mod root only the depth-1 sibling scan applies; a
    vanished mod root otherwise keeps the legacy missing verdict.
    """
    leaf = normalize_path_part(os.path.basename(path))
    root = _custom_mod_root(path)
    if root and os.path.isdir(root):
        out = [
            p for p in _walk_dirs(root, cache)
            if normalize_path_part(os.path.basename(p)) == leaf
        ]
    else:
        parent = os.path.dirname(path)
        if not os.path.isdir(parent):
            return []
        out = []
        try:
            with os.scandir(parent) as it:
                for entry in it:
                    if normalize_path_part(entry.name) != leaf:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            out.append(entry.path)
                    except OSError:
                        continue
        except OSError:
            pass
    return sorted(out, key=lambda c: (len(c.split(os.sep)), c))


def _dir_is_empty(path):
    """True only for a directory with no entries at all.

    This is what OpenMW-Validator means by 'Empty paths were configured'. A folder
    holding presets, nested wrappers or any other payload is not empty and must
    not be flagged.
    """
    try:
        with os.scandir(path) as it:
            for _entry in it:
                return False
    except OSError:
        return True
    return True


def _display_path(text):
    """Trim a rule path to the part under umo/ or custom/ for display."""
    parts = [p for p in str(text).split(os.sep) if p]
    display = str(text)
    for marker in ("umo", "custom"):
        if marker in parts:
            rest = parts[parts.index(marker) + 1 :]
            if rest:
                display = os.path.join(*rest)
            break
    return display


def analyze_paths(custom_paths, walk_cache=None):
    """Validate custom data= directories: existence and non-emptiness.

    Only custom paths are checked. momw-configurator owns the pack tree and prunes
    unused folders itself, so base entries are its business. Folders under
    custom/ and custom/umo/ are unmanaged, and their records live in state.json,
    which we may re-point or prune. A missing path whose leaf moved inside its
    mod root gets the moved verdict with the normalized-leaf candidates.
    """
    if walk_cache is None:
        walk_cache = {}
    out = []
    seen = set()
    for path in custom_paths:
        if not path or path in seen:
            continue
        seen.add(path)
        exists = os.path.isdir(path)
        if exists and not _dir_is_empty(path):
            continue
        candidates = [] if exists else _moved_path_candidates(path, walk_cache)
        repair = candidates[0] if candidates else ""
        if exists:
            status = "empty"
        else:
            status = "moved" if repair else "missing"
        display = _display_path(path)
        out.append(
            {
                "field": PATH_FIELD,
                "rule": str(path),
                "display": display,
                "status": status,
                "proposal": repair,
                "candidates": candidates,
                "counts": {c: 1 for c in candidates},
                "matches": list(candidates),
            }
        )
    return out


def analyze_inserts(inserts, index, base_content=(), removed=None):
    """Insert lines naming a folder or plugin that is gone from disk, plus
    stale plugin inserts that duplicate the base content list.

    Path lines are checked against the disk, plugin lines against the same
    index analyze_content uses. Blank, comment and template lines are skipped
    but keep their ordinals, so apply can address the exact physical line.

    A plugin line still on disk is stale when the clean base list carries the
    same name and no removeContent deletes it: the configurator would write
    two identical content= lines (owner 12-16, the preflight duplicate class).
    The proposal is removal of the line; an insert whose base line IS removed
    stays legitimate and is never offered.
    """
    from .preflight import _is_data_path

    base_lower = {str(n).lower() for n in base_content}
    out = []
    for table in inserts:
        for line_ord, raw in enumerate(table["lines"]):
            line = raw.strip()
            if not line or line.startswith("#") or "{{" in line:
                continue
            if _is_data_path(line):
                if os.path.isdir(expand_home(line)):
                    continue
                status = "missing"
            elif line.lower() in index:
                if (
                    line.lower() in base_lower
                    and not (removed and removed.plugin_hit(line))
                ):
                    status = "duplicate"
                else:
                    continue
            else:
                status = "missing"
            display = _display_path(line)
            out.append(
                {
                    "field": INSERT_FIELD,
                    "rule": "%d:%d:%s" % (table["ordinal"], line_ord, raw),
                    "value": raw,
                    "display": display,
                    "status": status,
                    "proposal": "",
                    "candidates": [],
                    "counts": {},
                    "matches": [],
                }
            )
    return out


def apply_paths(custom_lists, decisions, list_name):
    """Re-point or forget custom data paths in the scan cache. Base paths untouched.

    Discovery lives in custom_cache.mods (paths relative to the cache root, plugins
    keyed by raw name), so the re-point reconstructs absolute, edits, and stores
    relative again; the off flag (user intent) moves with the path. The next rescan
    reconciles the mod roots themselves. Existing TOML references and staged
    pending edits naming a re-pointed path follow the move (brief 68 addendum).
    """
    from .text import abs_from_root, rel_to_root

    off = custom_lists.off[True]
    root = custom_lists.cache.get("root") or ""
    mods = custom_lists.cache.get("mods") or {}
    touched = 0
    for _field, old, new in decisions:
        key = os.path.normpath(old)
        target = os.path.normpath(new) if new else None
        was_off = key in off
        in_cache = False
        for entry in mods.values():
            paths = [os.path.normpath(abs_from_root(p, root)) for p in entry.get("paths") or []]
            if key in paths:
                in_cache = True
                newpaths = (
                    [(target if p == key else p) for p in paths]
                    if target
                    else [p for p in paths if p != key]
                )
                entry["paths"] = [rel_to_root(p, root) for p in newpaths]
            plugins = entry.get("plugins") or {}
            for raw, dirs in list(plugins.items()):
                adirs = [os.path.normpath(abs_from_root(d, root)) for d in dirs]
                if key not in adirs:
                    continue
                in_cache = True
                nd = (
                    [(target if d == key else d) for d in adirs]
                    if target
                    else [d for d in adirs if d != key]
                )
                if nd:
                    plugins[raw] = [rel_to_root(d, root) for d in nd]
                else:
                    plugins.pop(raw)
        if not (in_cache or was_off):
            continue
        off.discard(key)
        if target and was_off:
            off.add(target)
        touched += 1
    pairs = [(old, new) for _field, old, new in decisions if new]
    if pairs:
        from . import config, pending, toml_edit

        toml_edit.rewrite_refs(config.TOML_PATH, list_name, pairs)
        pending.replace_paths(list_name, pairs)
    if touched:
        custom_lists.flush()
    return touched

