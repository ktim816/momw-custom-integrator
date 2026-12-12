"""Installed mods of a list, read from `umo cache query momw <pack>.mods`.

Brief 61: the installed-mods metadata (identity, display name, Nexus url) is
supplied by umo's own cache, not a disk walk. The query returns a JSON array of
mod objects; the app keys identity/display by the raw `name` field and does disk
operations and rule/baseline/scan matching by the `dir` folder field.

Field projection (owner rework 12-13): only the fields the readers consume are
kept — name, dir, url, and download_info[].extract_to/file_name. The BBCode
description, tags, dates and every other upstream field are never consumed.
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
Session-only cache keyed by pack; nothing is written to disk. Every run goes
through sandbox.host_command (the Flatpak host shim).
"""

import json
import os
import subprocess
from collections import Counter

from . import sandbox

_SESSION = {}

# Owner-mandated projection inventory (brief 61 rework 12-13). The gate asserts
# parse_mods keeps exactly these fields and no others (no dead upstream data).
ENTRY_FIELDS = ("name", "dir", "url", "download_info")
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
        })
    return entries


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


def query(binary, pack, force=False):
    """The installed-mods index of one pack (or 'custom'), session-cached.

    A warm session answers without running anything; a cold one (or force) runs
    `umo cache query momw <pack>.mods` once. A null/empty body (list not synced)
    is the NAMED state empty_cache ("cache empty, run umo sync"), not a silent
    empty index. Failures raise RuntimeError with the short reason.
    """
    if not force and pack in _SESSION:
        return _SESSION[pack]
    if not binary:
        raise RuntimeError("umo binary is not resolved from the tools pack")
    argv = sandbox.host_command(
        [binary, "cache", "query", "momw", pack + ".mods"],
        cwd=os.path.dirname(binary),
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
    _SESSION[pack] = result
    return result


def cached(pack):
    """Session index only; None until a query has stored it."""
    return _SESSION.get(pack)