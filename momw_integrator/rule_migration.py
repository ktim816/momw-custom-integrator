"""Canonicalize removeData rules and prune removeContent entries.

removeData: a hand-written TOML often carries bare mod names
('OAAB_Foyada_Mamaea_Lava_Patch'). They match, but cannot be resolved to a folder
for display or for opening in a file manager. The proposal is the
category-qualified form taken from the real path on disk.

removeContent: entries are plugin file names. One whose file no longer exists
anywhere in the pack is dead weight and is offered for removal; one whose
on-disk spelling differs only in case is offered the exact spelling.

Both kinds are reported together and written back in a single pass, so the
confirmation dialog covers the whole Customizations section at once.
"""

import os
from pathlib import Path

from .baseline import covering_keys, norm_rel, rel_keys
from .custom_scan import PLUGIN_EXT
from .customizations import collect_removes, insert_tables, read_toml
from .text import expand_home, norm_key, normalize_path_part
from .toml_edit import commit_toml, edit_inserts, set_removes

DATA_FIELD = "removeData"
CONTENT_FIELD = "removeContent"
PATH_FIELD = "data"
INSERT_FIELD = "insert"
BASE_FIELD = "base"


def _repair_candidate(path):
    """A single renamed level is safe to guess; anything deeper is not.

    Walks up to the nearest existing ancestor and looks for a sibling whose
    normalized name matches the vanished component, which catches case and
    spacing changes such as 'Data Files' -> 'Data files'.
    """
    missing = []
    current = path
    while current and not os.path.isdir(current):
        parent = os.path.dirname(current)
        if parent == current:
            return ""
        missing.append(os.path.basename(current))
        current = parent
    if not missing:
        return path
    if len(missing) != 1:
        return ""
    want = normalize_path_part(missing[0])
    try:
        with os.scandir(current) as it:
            for entry in it:
                if normalize_path_part(entry.name) != want:
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        return entry.path
                except OSError:
                    continue
    except OSError:
        pass
    return ""


# Bounded candidate search for moved folders (brief 55). The walk stays inside
# ONE mod root; a full pack walk (measured 8636 scandirs on expanded-vanilla)
# is never the fallback for a vanished mod.
SEARCH_MAX_DEPTH = 7
SEARCH_MAX_SCANDIRS = 512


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
    """Same-basename folders under the custom mod root (brief 55).

    The sibling repair (_repair_candidate) only sees a renamed level next to
    the vanished one; this catches a leaf that moved deeper inside its mod.
    A vanished mod root leaves the legacy missing verdict untouched.
    """
    root = _custom_mod_root(path)
    if not root or not os.path.isdir(root):
        return []
    leaf = os.path.basename(path)
    out = [p for p in _walk_dirs(root, cache) if os.path.basename(p) == leaf]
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
    mod root gets the moved verdict with the same-basename candidates.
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
        repair = "" if exists else _repair_candidate(path)
        candidates = [repair] if repair else []
        if not exists and not repair:
            moved = _moved_path_candidates(path, walk_cache)
            if moved:
                repair, candidates = moved[0], moved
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


def analyze_inserts(inserts, index):
    """Insert lines naming a folder or plugin that is gone from disk.

    Path lines are checked against the disk, plugin lines against the same
    index analyze_content uses. Blank, comment and template lines are skipped
    but keep their ordinals, so apply can address the exact physical line.
    """
    from .preflight import _is_data_path

    out = []
    for table in inserts:
        for line_ord, raw in enumerate(table["lines"]):
            line = raw.strip()
            if not line or line.startswith("#") or "{{" in line:
                continue
            if _is_data_path(line):
                if os.path.isdir(expand_home(line)):
                    continue
            elif line.lower() in index:
                continue
            display = _display_path(line)
            out.append(
                {
                    "field": INSERT_FIELD,
                    "rule": "%d:%d:%s" % (table["ordinal"], line_ord, raw),
                    "value": raw,
                    "display": display,
                    "status": "missing",
                    "proposal": "",
                    "candidates": [],
                    "counts": {},
                    "matches": [],
                }
            )
    return out


def apply_paths(custom_lists, decisions):
    """Re-point or forget custom data paths in the scan cache. Base paths untouched.

    Discovery lives in custom_cache.mods (paths relative to the cache root, plugins
    keyed by raw name), so the re-point reconstructs absolute, edits, and stores
    relative again; the off flag (user intent) moves with the path. The next rescan
    reconciles the mod roots themselves.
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
    if touched:
        custom_lists.flush()
    return touched


def analyze_base(base_paths, root, remove_data, walk_cache=None):
    """Missing base paths whose leaf moved inside the same mod root (brief 56).

    momw-configurator owns the base tree, so a stale base entry is never pruned
    from state; the only non-cfg expression of a remap is removeData old plus an
    insert of the new folder. A candidate is a real same-basename folder under
    the mod anchor (category/mod); unlike a removeData remap it need NOT be
    base-covered - the whole point is that the load order still names the old
    path while disk moved. Zero candidates emit nothing (the tree keeps its
    Missing on disk row); a path already named by a removeData rule is skipped,
    so an applied remap is never re-proposed. The bounded walk and its per-root
    cache are shared with the brief-55 rule search.
    """
    if not base_paths:
        return []
    if walk_cache is None:
        walk_cache = {}
    covered = set()
    for rule in remove_data:
        src = os.path.relpath(rule, root) if os.path.isabs(rule) else rule
        covered |= covering_keys(norm_rel(src))
    base_set = set(base_paths)
    out = []
    for full in base_paths:
        if os.path.isdir(full):
            continue
        rel = os.path.relpath(full, root)
        if norm_rel(rel) in covered:
            continue
        parts = [p for p in rel.split(os.sep) if p]
        if ".." in parts or len(parts) < 2:
            continue
        n = 2 if len(parts) >= 3 else 1
        anchor = os.path.join(root, *parts[:n])
        if not os.path.isdir(anchor):
            continue
        leaf = parts[-1]
        cands = [
            d for d in _walk_dirs(anchor, walk_cache)
            if os.path.basename(d) == leaf and d != full
        ]
        if not cands:
            continue
        cands.sort(key=lambda c: (len(c.split(os.sep)), c))
        out.append(
            {
                "field": BASE_FIELD,
                "rule": full,
                "status": "moved",
                "proposal": cands[0],
                "candidates": cands,
                "counts": {},
                "matches": [c for c in cands if c in base_set],
            }
        )
    return out


def apply_base_remap(toml_path, decisions, list_name, base_paths, root):
    """Write base remaps through the existing writers plus immediate consistency.

    decisions: [(old_abs, new_abs)]. The stale old line is added to removeData
    (pack-relative) via set_removes; the new folder is inserted anchored to the
    nearest SURVIVING base neighbour - never the removed old path itself, which
    the configurator rejects with "target line is not present". A new folder
    already in the base order needs no insert. The insert section is generator-
    owned: a later Sort Apply regenerates it and drops this insert (removeData
    survives); Rebuild Config, which only reads the TOML, preserves the remap.
    The remap is also recorded per-pack and point-edited into the live openmw.cfg
    (owner 12-12) so the config and the Base Paths tree are consistent at once.
    """
    from .anchors import get_anchor
    from .disabled import read_removed
    from .pipeline import absent_predicates, hard_nearend
    from .toml_writer import _blocks, format_insert_block

    if not decisions:
        return 0
    doc, _err = read_toml()
    data, content, _groups, _flags = collect_removes(doc, list_name)
    base_set = set(base_paths)
    removed = read_removed(toml_path, list_name)
    data_near_end, _ph, _std, _my, _patterns = hard_nearend(
        list_name, list(base_paths), []
    )
    data_absent, _plugin_absent = absent_predicates(
        set(data_near_end), set(), removed, root
    )
    olds = {old for old, _new in decisions}

    def absent(entry):
        return entry in olds or data_absent(entry)

    blocks = []
    new_data = list(data)
    for old, new in decisions:
        old_rel = os.path.relpath(old, root)
        if old_rel not in new_data:
            new_data.append(old_rel)
        if new in base_set:
            continue
        sorted_list = [new if p == old else p for p in base_paths]
        anchor = get_anchor(
            new, sorted_list, base_set, is_plugin=False, unavailable=absent
        )
        if anchor:
            kind, target = anchor
            blocks.append(format_insert_block([new], kind, target))
    set_removes(toml_path, new_data, content, list_name)
    if blocks:
        p = Path(toml_path)
        text = p.read_text("utf-8", errors="replace") if p.is_file() else ""
        span = next((b for b in _blocks(text) if b[0] == list_name), None)
        if span is not None:
            _name, _start, end = span
            text = text[:end] + "\n" + "\n".join(blocks) + text[end:]
            commit_toml(toml_path, text)
    # Immediate consistency (owner 12-12): record the remap for the display
    # overlay and point-edit the live cfg; the TOML above is the durable record
    # Rebuild Config reproduces.
    from . import base_remap, config
    from .openmw_cfg import replace_data

    base_remap.record(list_name, decisions)
    for old, new in decisions:
        replace_data(config.OPENMW_CFG_PATH, old, new)
    return len(decisions)


def plugin_index(paths):
    """lowercase plugin file name -> [(actual name, containing folder), ...].

    Plugins sit at the top level of a data directory, so one scandir per path is
    enough; no recursion is needed.
    """
    index = {}
    for folder in paths:
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    if os.path.splitext(entry.name)[1].lower() in PLUGIN_EXT:
                        index.setdefault(entry.name.lower(), []).append(
                            (entry.name, folder)
                        )
        except OSError:
            continue
    return index


def _canonical(full, root, nr):
    """Real relative prefix ending where the rule's component range ends."""
    rel = os.path.relpath(full, root)
    parts = [p for p in rel.split(os.sep) if p not in (".", "")]
    norms = [norm_rel(p) for p in parts]
    for i in range(len(parts)):
        for j in range(i + 1, len(parts) + 1):
            if "/".join(norms[i:j]) == nr:
                return os.path.join(*parts[:j])
    return ""


def analyze(rules, base_paths, root, walk_cache=None):
    """removeData records: status ok | needs_prefix | ambiguous | moved | missing.

    Candidates are ranked shallowest first: a bare mod name denotes the mod
    root, not a same-named option nested inside a different mod. A rule with
    no base match searches its mod root for the vanished leaf (brief 55);
    a hit becomes the non-destructive moved verdict, no hit keeps missing.
    """
    # Nothing on disk to compare against: an uninstalled pack must not turn
    # every rule into 'missing' and offer to delete the user's whole file.
    if not base_paths:
        return []
    if walk_cache is None:
        walk_cache = {}
    pairs = rel_keys(base_paths, root)
    info = [(key, full, covering_keys(key)) for key, full in pairs]
    keys = [key for key, _full, _cov in info]
    out = []
    for rule in rules:
        # Rules are stored relative to the pack, but data_relocate writes an
        # absolute path. An absolute rule normalised as-is starts with "home/..."
        # and can never appear in covering keys built from root-relative paths, so
        # a folder that exists was reported missing and offered for deletion.
        source = os.path.relpath(rule, root) if os.path.isabs(rule) else rule
        nr = norm_rel(source)
        if not nr:
            continue
        hits = [full for key, full, cov in info if nr in cov]
        counts = {}
        for full in hits:
            canonical = _canonical(full, root, nr)
            if canonical:
                counts[canonical] = counts.get(canonical, 0) + 1
        candidates = sorted(counts, key=lambda c: (len(c.split(os.sep)), c))
        if not candidates:
            moved = _moved_data_candidates(source, root, keys, walk_cache)
            if moved:
                status, proposal = "moved", moved[0]
                candidates = moved
                counts = {}
                for cand in moved:
                    nc = norm_rel(cand)
                    counts[cand] = sum(
                        1 for key in keys if key == nc or key.startswith(nc + "/")
                    )
                np = norm_rel(proposal)
                hits = [
                    full for key, full, _cov in info
                    if key == np or key.startswith(np + "/")
                ]
            else:
                status, proposal = "missing", ""
        elif len(candidates) > 1:
            status, proposal = "ambiguous", candidates[0]
        elif norm_rel(candidates[0]) == nr:
            status, proposal = "ok", candidates[0]
        else:
            status, proposal = "needs_prefix", candidates[0]
        out.append(
            {
                "field": DATA_FIELD,
                "rule": rule,
                "status": status,
                "proposal": proposal,
                "candidates": candidates,
                "counts": counts,
                "matches": hits,
            }
        )
    return out


def analyze_content(rules, index):
    """removeContent records: status ok | case | missing."""
    # Nothing on disk to compare against: an uninstalled pack must not turn
    # every rule into 'missing' and offer to delete the user's whole file.
    if not index:
        return []
    out = []
    for rule in rules:
        name = str(rule)
        if not name:
            continue
        hits = index.get(name.lower()) or []
        spellings = sorted({actual for actual, _folder in hits})
        counts = {}
        for actual, folder in hits:
            counts[actual] = counts.get(actual, 0) + 1
        if not hits:
            status, proposal = "missing", ""
        elif len(spellings) == 1 and spellings[0] != name:
            status, proposal = "case", spellings[0]
        else:
            status, proposal = "ok", name
        out.append(
            {
                "field": CONTENT_FIELD,
                "rule": name,
                "status": status,
                "proposal": proposal,
                "candidates": spellings,
                "counts": counts,
                "matches": [folder for _actual, folder in hits],
            }
        )
    return out


def _rewrite(items, mapping):
    out, seen = [], set()
    for item in items:
        key = norm_key(item)
        if key in mapping:
            replacement = mapping[key]
            if replacement is None:
                continue
            item = replacement
        nk = norm_key(item)
        if nk and nk not in seen:
            seen.add(nk)
            out.append(item)
    return out


def apply(toml_path, decisions, list_name=None):
    """decisions: [(field, old_value, new_value_or_None)]. None drops the entry."""
    doc, _err = read_toml()
    data, content, _groups, _flags = collect_removes(doc, list_name)
    maps = {DATA_FIELD: {}, CONTENT_FIELD: {}}
    for field, old, new in decisions:
        maps.setdefault(field, {})[norm_key(old)] = new
    new_data = _rewrite(data, maps[DATA_FIELD])
    new_content = _rewrite(content, maps[CONTENT_FIELD])
    set_removes(toml_path, new_data, new_content, list_name)
    return new_data, new_content


def apply_inserts(toml_path, decisions, list_name):
    """Drop decided insert lines; a table left empty is deleted whole.

    Each decision's rule is "block:line:raw text"; the text is re-verified
    against a fresh parse, so a file that drifted since the report is left
    untouched rather than edited at a guessed position.
    """
    doc, _err = read_toml()
    tables = insert_tables(doc, list_name)
    by_ord = {t["ordinal"]: t for t in tables}
    removals = {}
    for field, rule, new in decisions:
        if field != INSERT_FIELD or new is not None:
            continue
        parts = str(rule).split(":", 2)
        if len(parts) != 3:
            continue
        try:
            block_ord, line_ord = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        table = by_ord.get(block_ord)
        if table is None or line_ord >= len(table["lines"]):
            continue
        if table["lines"][line_ord] != parts[2]:
            continue
        removals.setdefault(block_ord, set()).add(line_ord)
    if not removals:
        return 0
    p = Path(toml_path)
    text = p.read_text("utf-8", errors="replace") if p.is_file() else ""
    new_text = edit_inserts(text, list_name, tables, removals)
    if new_text is None or new_text == text:
        return 0
    commit_toml(toml_path, new_text)
    return sum(len(lines) for lines in removals.values())


def survey_packs(doc, mods_dir):
    """Per-pack rule report: installed packs are analysed, the rest are skipped.

    A pack that is not on disk has nothing to compare rules against. Reporting its
    rules as missing would offer to delete a file the user is keeping for a setup
    they have not installed yet, so those blocks are left untouched and reported
    with a reason instead.
    """
    from . import baseline

    out = []
    for block in doc.get("Customizations") or []:
        pack = block.get("listName")
        if not pack:
            continue
        root = os.path.join(mods_dir, pack)
        installed = os.path.isdir(root)
        snapshot = baseline.load(pack) if installed else None
        entry = {
            "pack": pack,
            "installed": installed,
            "baseline": bool(snapshot),
            "problems": [],
            "note": "",
        }
        if not installed:
            entry["note"] = "not installed, rules left untouched"
            out.append(entry)
            continue
        if not snapshot:
            entry["note"] = "installed, no baseline yet - configure it first"
            out.append(entry)
            continue
        paths = snapshot.get("data") or []
        data_rules = list(block.get("removeData") or [])
        content_rules = list(block.get("removeContent") or [])
        problems = analyze(data_rules, paths, root)
        problems += analyze_content(content_rules, plugin_index(paths))
        entry["problems"] = [r for r in problems if r.get("status") != "ok"]
        entry["note"] = "%d rule(s) need attention" % len(entry["problems"])
        out.append(entry)
    return out
