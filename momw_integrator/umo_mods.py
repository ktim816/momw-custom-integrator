"""Installed mods of a list, read from `umo cache query momw <pack>.mods`.

Brief 61: the installed-mods metadata (identity, display name, Nexus url) is
supplied by umo's own cache, not a disk walk. The query returns a JSON array of
mod objects; the app keys identity/display by the raw `name` field and does disk
operations and rule/baseline/scan matching by the `dir` folder field.

Field projection (owner rework 12-13, brief 82): only the fields the readers
consume are kept — name, dir, url, download_info[].extract_to/file_name, and
the date_added/date_updated stamps feeding the Last updated column. The BBCode
description, tags and every other upstream field are never consumed.
Subfolder children are derived from download_info[].extract_to and displayed by
file_name (see the GUI name/child overlay); an empty download_info falls back to
the disk scan.

`name` is a display string (spaces, apostrophes); it is never normalized or
slugified for the identity key. Duplicate names are disambiguated explicitly by
appending the folder. An output that is not the expected JSON array of name/dir
objects is an explicit error, never a guess. A `null`/empty body means the list
is not synced into umo's cache: the NAMED state empty_cache ("cache empty, run
umo sync"), not a silent empty index.

Parsing is data-plane: callers print compact summaries, never the raw body.
The index is cached PER PACK (and custom separately) in two layers: a session
dict over a persisted packs/<pack>/umo-index.json (owner 12-16). The disk
cache lives until an Update, Update custom mods or Remove with umo invalidates
it; a restart answers from disk without launching umo. The extracted AppImage
tree is the other disk write. Every run goes through sandbox.host_command (the
Flatpak host shim).
"""

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
from collections import Counter
from datetime import datetime

from . import sandbox
from .atomic import atomic_write_text

_SESSION = {}
# Per-pack query locks (brief 01): a slow query of pack A never delays pack B.
# Concurrent callers of the SAME pack wait for the in-flight answer instead of
# launching a duplicate umo process. The guard only creates locks and bumps
# generations; it is never held across a subprocess or a file read.
_PACK_LOCKS = {}
_LOCKS_GUARD = threading.Lock()
# invalidate() bumps a pack's generation instead of waiting for its lock, so
# the UI thread never blocks; an in-flight query of a stale generation returns
# its answer but never stores it (the cache lives exactly until invalidate).
_GEN = {}
# Extraction stays single-flight GLOBALLY: one AppImage tree at a time.
_EXTRACT_LOCK = threading.Lock()


def _pack_lock(pack):
    with _LOCKS_GUARD:
        lock = _PACK_LOCKS.get(pack)
        if lock is None:
            lock = _PACK_LOCKS[pack] = threading.Lock()
        return lock

# Owner-mandated projection inventory (brief 61 rework 12-13). The gate asserts
# parse_mods keeps exactly these fields and no others (no dead upstream data).
ENTRY_FIELDS = ("name", "dir", "url", "download_info", "date_added", "date_updated")
DOWNLOAD_FIELDS = ("extract_to", "file_name")


def parse_mods(text):
    """[entry] from the query body; entry keeps only ENTRY_FIELDS.

    The expected form is a JSON array of objects each carrying a non-empty
    `name` and `dir`. Anything else is an explicit error (the form drifted).
    `url` is optional: an absent url is valid and disables the browser item.
    `download_info` is projected to extract_to/file_name per archive; an absent
    or empty list is valid (the GUI falls back to the disk scan for children).
    """
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise RuntimeError("cache query output is not JSON: %s" % exc)
    return _project(data)


def _project(data):
    """Validate and project a decoded entry list (query body or disk cache)."""
    if not isinstance(data, list):
        raise RuntimeError("cache query output is not a JSON array")
    entries = []
    for item in data:
        if not isinstance(item, dict):
            raise RuntimeError("cache query entry is not an object")
        name, dir_ = item.get("name"), item.get("dir")
        if not name or not dir_:
            raise RuntimeError("cache query entry lacks a name or dir")
        downloads = []
        for d in item.get("download_info") or []:
            if not isinstance(d, dict):
                raise RuntimeError("cache query download_info entry is not an object")
            downloads.append({
                "extract_to": d.get("extract_to") or "",
                "file_name": d.get("file_name") or "",
            })
        entries.append({
            "name": name,
            "dir": dir_,
            "url": item.get("url") or "",
            "download_info": downloads,
            "date_added": item.get("date_added"),
            "date_updated": item.get("date_updated"),
        })
    return entries


def entry_date(entry):
    """Epoch seconds of the mod's last update, or None when unknown.

    date_updated wins over date_added (brief 82). The stamps are ISO 8601:
    upstream list dates carry a Z (UTC), local install/update stamps are naive
    with microseconds (local time). An unparseable or absent stamp is None,
    never an error: the column shows "-" for it.
    """
    raw = entry.get("date_updated") or entry.get("date_added")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return None


def build_index(entries):
    """{entries, by_dir, by_name}: identity by name, matching by folder.

    A repeated folder is an explicit error (folders are unique on disk). A
    repeated display name is disambiguated by appending the folder, so two
    same-named mods stay distinct instead of silently collapsing.
    """
    by_dir, by_name = {}, {}
    counts = Counter(e["name"] for e in entries)
    for entry in entries:
        folder = entry["dir"]
        if folder in by_dir:
            raise RuntimeError("duplicate mod folder in cache query: %s" % folder)
        by_dir[folder] = entry
        key = entry["name"]
        if counts[key] > 1:
            key = "%s (%s)" % (entry["name"], folder)
        by_name[key] = entry
    return {"entries": entries, "by_dir": by_dir, "by_name": by_name,
            "empty_cache": False}


def _empty(empty_cache=False):
    return {"entries": [], "by_dir": {}, "by_name": {}, "empty_cache": empty_cache}


def changed_dirs(before, after):
    """Dirs added, removed or changed between two by_dir maps (brief 86).

    The Update custom mods invalidation diff: an entry changed when any
    content-bearing field differs (date_updated, date_added, url,
    download_info). A display-name change alone touches no disk content.
    An empty `before` names every `after` dir as added: the caller cannot
    target and falls back to the whole-cache reset.
    """
    fields = tuple(f for f in ENTRY_FIELDS if f not in ("name", "dir"))
    out = set()
    for folder in set(before) | set(after):
        a, b = before.get(folder), after.get(folder)
        if a is None or b is None or any(a.get(f) != b.get(f) for f in fields):
            out.add(folder)
    return out


def child_map(entry):
    """{subfolder_path: file_name} from download_info, matched on disk by extract_to.

    The key is extract_to relative to the mod `dir` (the on-disk child path); the
    value is the display file_name. An extract_to equal to dir or empty adds no
    child. An empty map means the GUI falls back to the disk scan for children.
    Children are NEVER derived by normalizing `dir` (owner negative leg).
    """
    dir_ = entry.get("dir") or ""
    out = {}
    for d in entry.get("download_info") or []:
        ext = d.get("extract_to") or ""
        if not ext or ext == dir_:
            continue
        if ext.startswith(dir_ + "/"):
            key = ext[len(dir_) + 1:]
        else:
            key = ext.split("/")[-1]
        if key:
            out[key] = d.get("file_name") or key
    return out


def display_parts(parts, mi, index):
    """Substitute cache display names into a folder chain (Sort result Entry).

    Owner 12-13: the Sort result tables show names like the step-3 tables. The
    mod-folder component (index mi) becomes the cache `name`; the next component
    becomes the download_info child file_name when it matches an extract_to key.
    Display-only — the real paths (and the verbatim TOML) are untouched.
    """
    parts = list(parts)
    by_dir = (index or {}).get("by_dir") or {}
    entry = by_dir.get(parts[mi]) if mi < len(parts) else None
    if entry:
        parts[mi] = entry["name"]
        cmap = child_map(entry)
        if mi + 1 < len(parts) and parts[mi + 1] in cmap:
            parts[mi + 1] = cmap[parts[mi + 1]]
    return parts


def _prune_extracted(parent, keep):
    """Drop sibling extraction trees whose source binary is gone (owner 12-15).

    A tree without a readable stamp never completed (a crashed extraction),
    so it is safe to drop too. Runs under _EXTRACT_LOCK: no sibling is
    mid-extraction.
    """
    try:
        entries = list(parent.iterdir())
    except OSError:
        return
    for tree in entries:
        if tree == keep or not tree.is_dir():
            continue
        try:
            path = json.loads((tree / "stamp.json").read_text())["path"]
        except (OSError, ValueError, KeyError, TypeError):
            path = None
        if path is None or not os.path.exists(path):
            shutil.rmtree(tree, ignore_errors=True)


def _tree(binary):
    """(base, stamp, appr, want) for an AppImage binary, or None when it is not
    an AppImage. Reads only the header and stat; never extracts."""
    from . import config

    with open(binary, "rb") as fh:
        head = fh.read(16)
    if head[:4] != b"\x7fELF" or head[8:11] != b"AI\x02":
        return None
    st = os.stat(binary)
    parent = config.APP_STATE_DIR / "umo-extracted"
    base = parent / hashlib.sha1(binary.encode()).hexdigest()
    want = {"path": binary, "mtime_ns": st.st_mtime_ns, "size": st.st_size}
    return base, base / "stamp.json", base / "root" / "AppRun", want


def _tree_ready(stamp, appr, want):
    """A matching stamp means the atomic rename completed: the tree is whole."""
    try:
        return json.loads(stamp.read_text()) == want and os.access(appr, os.X_OK)
    except (OSError, ValueError):
        return False


def extracted_binary(binary):
    """AppRun of a one-time AppImage extraction, or the binary itself.

    umo ships as a ~200 MB AppImage (a bundled Python app): every invocation
    mounts its squashfs payload through FUSE, and that dominates the run cost
    (measured 6-10 s per cold cache query vs ~1 s from the extracted tree,
    byte-identical output). Extract once under the app state dir (host-visible,
    so the Flatpak host-spawn sees it), keyed by path+mtime+size: a Tools Pack
    update re-extracts, and trees of vanished binaries are pruned. Callers:
    app startup (a background thread alongside the catalog/engine load), the
    cache query, and the flag-catalog help fetch (owner 12-15). Best-effort:
    any failure answers with the original binary.
    """
    with _EXTRACT_LOCK:
        try:
            tree = _tree(binary)
            if tree is None:
                return binary
            base, stamp, appr, want = tree
            _prune_extracted(base.parent, base)
            if _tree_ready(stamp, appr, want):
                return str(appr)
            shutil.rmtree(base, ignore_errors=True)
            base.mkdir(parents=True)
            # cwd twice: host_command's --directory only reaches the host
            # process inside Flatpak; on the host Popen needs its own cwd or
            # the tree lands in the app's working directory.
            run = subprocess.run(
                sandbox.host_command([binary, "--appimage-extract"], cwd=str(base)),
                capture_output=True, text=True, timeout=180, cwd=str(base),
            )
            extracted = base / "squashfs-root"
            if run.returncode != 0 or not (extracted / "AppRun").exists():
                raise RuntimeError("appimage extract failed")
            extracted.rename(base / "root")
            atomic_write_text(stamp, json.dumps(want))
            return str(appr)
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            return binary


def extracted_now(binary):
    """The extracted AppRun when a valid tree already exists, else the binary.

    Non-blocking: never extracts and never takes _EXTRACT_LOCK, so a command
    builder may call it on the UI thread. The startup background extraction
    builds the tree; until it lands this answers with the original binary and
    the command runs the AppImage. A matching stamp means the rename completed,
    so a half-extracted tree is never served.
    """
    try:
        tree = _tree(binary)
        if tree is not None:
            _base, stamp, appr, want = tree
            if _tree_ready(stamp, appr, want):
                return str(appr)
    except OSError:
        pass
    return binary


def display_binary(binary):
    """The extracted AppRun path abbreviated for display, or the binary itself
    when no tree is ready. The home prefix becomes ~, the app state dir name
    becomes ... and the identity hash becomes <sha1> (owner 12-23). Display
    only: a run always uses the real path."""
    exe = extracted_now(binary)
    if exe == binary:
        return binary
    from . import config

    shown = exe.replace(os.path.expanduser("~") + os.sep, "~" + os.sep, 1)
    shown = shown.replace(
        os.sep + config.APP_STATE_DIR.name + os.sep, os.sep + "..." + os.sep, 1
    )
    sha = hashlib.sha1(binary.encode()).hexdigest()
    return shown.replace(os.sep + sha + os.sep, os.sep + "<sha1>" + os.sep, 1)


def _disk_path(pack):
    from . import pack_store

    return pack_store.pack_path(pack, "umo-index")


def _load_disk(pack):
    """The persisted index, or None when absent/unreadable/drifted.

    The disk cache lives until an Update, Update custom mods or Remove with
    umo invalidates it (owner 12-16); a corrupt file is simply re-queried,
    never guessed from.
    """
    try:
        doc = json.loads(_disk_path(pack).read_text())
        entries = doc["entries"]
        # A pre-brief-82 cache carries no date stamps: drifted schema, re-query
        # once instead of serving a column of dashes until the next Update.
        if any("date_added" not in e or "date_updated" not in e for e in entries):
            return None
        result = build_index(_project(entries))
        result["empty_cache"] = False
        return result
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return None


def _save_disk(pack, result):
    """Persist the projected entries best-effort; the session still answers
    when the write fails. An empty cache is a NAMED state (list not synced),
    not a cache worth keeping: the next query retries it."""
    if result["empty_cache"]:
        return
    doc = {"pack": pack, "captured": int(time.time()),
           "entries": result["entries"]}
    try:
        path = _disk_path(pack)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(doc))
    except OSError:
        pass


def query(binary, pack, force=False, observer=None):
    """The installed-mods index of one pack (or 'custom'), cached per pack.

    Two layers (owner 12-16): the session dict over the persisted
    packs/<pack>/umo-index.json. A warm session or a fresh disk cache answers
    without running anything — a restart owes no umo launch. A cold one (or
    force) runs `umo cache query momw <pack>.mods` once, from the extracted
    AppImage tree when available, and persists the projected result. The disk
    cache lives until invalidate() (Update / Update custom mods / Remove).
    Concurrent callers of the SAME pack wait for the in-flight query instead
    of launching a second process; other packs query in parallel (brief 01).
    A null/empty body (list not synced) is the NAMED state
    empty_cache ("cache empty, run umo sync"), not a silent empty index.
    Failures raise RuntimeError with the short reason.

    observer(pack, running), when given, marks ONLY the actual run (extraction
    included), never a cache answer: the GUI indicator shows real work, not
    warm reads (owner 12-16).
    """
    with _pack_lock(pack):
        if not force and pack in _SESSION:
            return _SESSION[pack]
        if not force:
            disk = _load_disk(pack)
            if disk is not None:
                _SESSION[pack] = disk
                return disk
        if not binary:
            raise RuntimeError("umo binary is not resolved from the tools pack")
        with _LOCKS_GUARD:
            gen = _GEN.get(pack, 0)
        if observer:
            observer(pack, True)
        try:
            exe = extracted_binary(binary)
            argv = sandbox.host_command(
                [exe, "cache", "query", "momw", pack + ".mods"],
                cwd=os.path.dirname(exe),
            )
            try:
                run = subprocess.run(argv, capture_output=True, text=True, timeout=60)
            except FileNotFoundError:
                raise RuntimeError("umo not found: %s" % binary)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise RuntimeError("umo cache query failed: %s" % exc)
            if run.returncode != 0:
                raise RuntimeError("umo cache query exited with code %d" % run.returncode)
            body = (run.stdout or "").strip()
            if not body or body == "null":
                result = _empty(empty_cache=True)
            else:
                result = build_index(parse_mods(body))
                result["empty_cache"] = False
            with _LOCKS_GUARD:
                # An invalidate() during the run dropped the cache: the answer
                # still serves this one caller, but never resurrects the cache.
                if _GEN.get(pack, 0) == gen:
                    _SESSION[pack] = result
                    _save_disk(pack, result)
            return result
        finally:
            if observer:
                observer(pack, False)


def invalidate(pack):
    """Drop one pack's session AND disk index; the next query re-reads umo.

    Called after a mutation of the modlist — Update, Update custom mods,
    Remove with umo (owner 12-16) — so no reader keeps serving entries the
    list no longer contains. The cache lives exactly until then.

    Non-blocking (brief 01): never waits for an in-flight query of the pack.
    The generation bump makes that query's result unstorable, so the drop
    cannot be undone by a run that started before the mutation.
    """
    with _LOCKS_GUARD:
        _GEN[pack] = _GEN.get(pack, 0) + 1
        _SESSION.pop(pack, None)
    try:
        _disk_path(pack).unlink()
    except OSError:
        pass


def cached(pack):
    """Session index only; None until a query has stored it."""
    return _SESSION.get(pack)