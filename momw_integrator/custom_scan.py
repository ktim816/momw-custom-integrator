"""Discover custom data paths and plugins under custom/ and custom/umo/.

Scanning is incremental: each top-level mod folder gets a cheap change
signature (its own mtime plus subdirectory mtimes down to depth 2).
Folders whose signature matches the cached one are not walked at all - their
previous result is reused. First run walks everything; later runs
walk only what changed, and nothing when nothing changed.

RULES_VERSION must be bumped whenever detection rules change (new resource
folder names, new plugin extensions). A mismatch invalidates the whole cache,
otherwise unchanged folders would keep returning results produced by the old
rules.
"""

import os
import time
from collections import defaultdict
from pathlib import Path

from . import fresh
from .text import abs_from_root, plural, rel_to_root

RULES_VERSION = 3

RESOURCE_DIRS = {
    "meshes",
    "textures",
    "icons",
    "bookart",
    "sound",
    "music",
    "video",
    "fonts",
    "shaders",
    "l10n",
    "scripts",
    "mwse",
    "splash",
    "grass",
    # OpenMW / S3maphore music playlists: a patch may ship nothing else.
    "playlists",
    # OpenMW UI layouts. A mod may ship nothing else: Larger MiniMap keeps its
    # layout under vfs/mygui, and without this name vfs looks empty, so the whole
    # mod is dropped from the scan.
    "mygui",
}
PLUGIN_EXT = {".esp", ".esm", ".omwaddon", ".omwgame", ".omwscripts"}
IGNORE_DIRS = {"__macosx", ".git", ".svn", ".hg", "dump", "ww"}
MAX_DEPTH = 7


def _subdirs(it):
    """scandir entries that are real directories; a stat failure drops one."""
    for entry in it:
        try:
            if entry.is_dir(follow_symlinks=False):
                yield entry
        except OSError:
            continue


def mod_dirs(mods_dir):
    """Mod folders live at custom/<Mod> and custom/umo/<Mod>."""
    base = Path(mods_dir) / "custom"
    out, seen = [], set()
    for parent in (base, base / "umo"):
        if not parent.is_dir():
            continue
        try:
            with os.scandir(parent) as it:
                for entry in _subdirs(it):
                    if entry.name.lower() in IGNORE_DIRS or entry.name == "umo":
                        continue
                    real = os.path.realpath(entry.path)
                    if real in seen:
                        continue
                    seen.add(real)
                    out.append(entry.path)
        except OSError:
            continue
    return sorted(out)


def roots_status(mods_dir):
    """Classify the custom roots for the empty-state dialog (brief 14).

    Returns (missing, errors): missing lists absent root paths, errors lists
    "path: reason" lines for roots that exist but cannot be opened. The
    scanner tolerates unreadable folders; the dialog must report them.
    """
    base = Path(mods_dir) / "custom"
    missing, errors = [], []
    for root in (base, base / "umo"):
        if not root.is_dir():
            missing.append(str(root))
            continue
        try:
            with os.scandir(root):
                pass
        except OSError as exc:
            errors.append("%s: %s" % (root, exc))
    return missing, errors


def _newest_subdirs(directory, newest):
    """Raise newest to the max mtime of the directory's real subdirs."""
    try:
        with os.scandir(directory) as it:
            for entry in _subdirs(it):
                try:
                    newest = max(newest, entry.stat(follow_symlinks=False).st_mtime)
                except OSError:
                    continue
    except OSError:
        pass
    return newest


def fingerprint(mod_root):
    """Cheap change signature: the mod dir plus subdirs down to depth 2.

    Depth 1 missed a plugin added inside an existing Mod/Sub/Data/: only
    Data's mtime moves. Depth 2 catches it with one extra scandir per
    first-level subdir - no hashing, no full walk (brief 03).
    """
    try:
        newest = os.stat(mod_root).st_mtime
    except OSError:
        return 0.0
    try:
        with os.scandir(mod_root) as it:
            first = list(_subdirs(it))
    except OSError:
        return newest
    for entry in first:
        try:
            newest = max(newest, entry.stat(follow_symlinks=False).st_mtime)
        except OSError:
            continue
        newest = _newest_subdirs(entry.path, newest)
    return newest


def scan_mod(mod_root):
    """Walk one mod folder. Returns (paths, names_by_lower, homes).

    One scandir per directory feeds both the plugin/resource inspection and
    the descent (brief 70); the two-pass walk read every directory twice.
    """
    paths = set()
    homes = defaultdict(list)
    names = {}
    stack = [(mod_root, 0)]
    while stack:
        current, depth = stack.pop()
        plugins, resource, subdirs = [], False, []
        try:
            with os.scandir(current) as it:
                for entry in it:
                    name = entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            low = name.lower()
                            if low in RESOURCE_DIRS:
                                resource = True
                            if (
                                depth < MAX_DEPTH
                                and low not in IGNORE_DIRS
                                and low not in RESOURCE_DIRS
                                and not name.startswith("._")
                            ):
                                subdirs.append((entry.path, depth + 1))
                        elif entry.is_file(follow_symlinks=False):
                            if os.path.splitext(name)[1].lower() in PLUGIN_EXT:
                                plugins.append(name)
                    except OSError:
                        continue
        except OSError:
            pass
        if plugins or resource:
            norm = os.path.normpath(current)
            paths.add(norm)
            for name in plugins:
                low = name.lower()
                homes[low].append(norm)
                names[low] = name
        stack.extend(subdirs)
    return sorted(paths), names, dict(homes)


def scan_incremental(mods_dir, cache=None, progress=None):
    """Walk only changed mod folders.

    Returns (paths, plugins, homes, cache, changed, total).
    """
    old_cache = cache or {}
    cache = dict(cache or {})
    if cache.get("rules_version") != RULES_VERSION or cache.get("root") != mods_dir:
        # Rules changed or the mods folder moved: cached results are stale, so
        # walk everything once.
        cache = {}
    mods = dict(cache.get("mods") or {})
    roots = mod_dirs(mods_dir)
    total = len(roots)
    live, changed = set(), 0
    all_paths, all_names = set(), {}
    all_homes = defaultdict(list)

    for index, root in enumerate(roots):
        key = rel_to_root(os.path.normpath(root), mods_dir)
        live.add(key)
        fp = fingerprint(root)
        entry = mods.get(key)
        if entry and fp and entry.get("fp") == fp:
            paths = [abs_from_root(p, mods_dir) for p in entry.get("paths") or []]
            plugins = entry.get("plugins") or {}
            names = {raw.lower(): raw for raw in plugins}
            homes = {
                raw.lower(): [abs_from_root(d, mods_dir) for d in dirs]
                for raw, dirs in plugins.items()
            }
        else:
            paths, names, homes = scan_mod(root)
            plugins = {
                names.get(low, low): [rel_to_root(d, mods_dir) for d in dirs]
                for low, dirs in homes.items()
            }
            mods[key] = {
                "fp": fp,
                "paths": [rel_to_root(p, mods_dir) for p in paths],
                "plugins": plugins,
            }
            changed += 1
        all_paths.update(paths)
        all_names.update(names)
        for low, dirs in homes.items():
            all_homes[low].extend(dirs)
        if progress:
            progress(index + 1, total)

    for key in list(mods):
        if key not in live:
            del mods[key]

    cache["mods"] = mods
    cache["root"] = mods_dir
    cache["rules_version"] = RULES_VERSION
    # A cache hit keeps scanned_at: the persisted payload must stay
    # byte-identical so an idle collect writes no state (SMR write policy).
    if (
        mods != (old_cache.get("mods") or {})
        or mods_dir != old_cache.get("root")
        or RULES_VERSION != old_cache.get("rules_version")
        or not old_cache.get("scanned_at")
    ):
        cache["scanned_at"] = time.time()
    fresh.record(cache, old_cache)
    return (
        sorted(all_paths),
        sorted(all_names.values()),
        dict(all_homes),
        cache,
        changed,
        total,
    )


def custom_summary(cl):
    """One-line index status built from the persisted custom scan state."""
    stamp = cl.cache.get("scanned_at") or 0
    when = (
        time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp)) if stamp else "never"
    )
    return (
        "%d custom paths, %d plugins (%d disabled), %s cached, last scan: %s."
        % (
            len(cl.all(True)),
            len(cl.all(False)),
            len(cl.off[True]) + len(cl.off[False]),
            plural(len(cl.cache.get("mods") or {}), "mod folder"),
            when,
        )
    )


def reset_cache(cl):
    """Drop the signature cache so every folder is walked again."""
    cl.cache = {"scanned_at": 0, "rules_version": 0, "root": "", "mods": {}}
    cl.flush()


def apply_scan(cl, result, model=None, active_name=None):
    """Apply a scan_incremental result to the custom state and merge plugin homes.

    flush() lands before the homes merge; the caller runs follow_path_blocks after
    this returns (only when merged). Returns (merged, note); the GUI appends the
    fresh-batch suffix from screen state.
    """
    paths, plugins, homes, cache, changed, total = result
    old = cl.cache or {}
    removed = 0
    if old.get("root") == cache.get("root"):
        removed = len(set(old.get("mods") or {}) - set(cache.get("mods") or {}))
    cl.cache = cache
    cl.flush()
    merged = False
    if model and model.get("name") == active_name:
        # Union, never replace: a plugin shipped by a pack folder AND a custom
        # option must keep every home, or follow judges it unreachable and
        # stages a phantom disable on the first scan merge.
        merged_homes = {k: list(v) for k, v in model["plugin_homes"].items()}
        for raw, dirs in homes.items():
            places = merged_homes.setdefault(raw, [])
            for d in dirs:
                if d not in places:
                    places.append(d)
        model["plugin_homes"] = merged_homes
        merged = True
    if changed:
        note = (
            "Custom scan: %d of %s changed, %d paths, %d plugins."
            % (changed, plural(total, "folder"), len(paths), len(plugins))
        )
    else:
        note = (
            "Custom scan: nothing changed in %s, cache reused."
            % plural(total, "folder")
        )
    if removed:
        note += " Removed: %s." % plural(removed, "folder")
    return merged, note
