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
from .customizations import collect_removes, insert_tables, read_toml
from .text import norm_key, plural
from .toml_edit import commit_toml, edit_inserts, set_removes


# Bounded candidate search for moved folders (brief 55). The walk stays inside
# ONE mod root; a full pack walk (measured 8636 scandirs on expanded-vanilla)
# is never the fallback for a vanished mod.
from .rule_fields import (
    BASE_FIELD as BASE_FIELD,
    CONTENT_FIELD,
    DATA_FIELD,
    INSERT_FIELD,
    PATH_FIELD as PATH_FIELD,
    SEARCH_MAX_SCANDIRS as SEARCH_MAX_SCANDIRS,
)
from .rule_repair import _moved_data_candidates, _moved_path_candidates as _moved_path_candidates
from .rule_repair import _plugin_names
from .rule_repair import (
    analyze_inserts as analyze_inserts,
    analyze_paths as analyze_paths,
    apply_paths as apply_paths,
)
from .rule_base_remap import analyze_base as analyze_base, apply_base_remap as apply_base_remap


def plugin_index(paths):
    """lowercase plugin file name -> [(actual name, containing folder), ...].

    Plugins sit at the top level of a data directory, so one scandir per path is
    enough; no recursion is needed.
    """
    index = {}
    for folder in paths:
        for name in _plugin_names(folder):
            index.setdefault(name.lower(), []).append((name, folder))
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
    """decisions: [(field, old_value, new_value_or_None)]. None drops the entry.

    Managed relocation entries (brief 85) are not owner disables: they are
    excluded from the rewrite and set_removes preserves their markers, so an
    Adapt decision never orphans them as owner entries.
    """
    from . import relocation
    from .customizations import read_toml_text

    text, _terr = read_toml_text()
    doc, _err = read_toml(text)
    data, content, _groups, _flags = collect_removes(doc, list_name)
    managed_low = {n.lower() for n in relocation.managed_names(text, list_name)}
    content = [v for v in content if v.lower() not in managed_low]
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
        n = len(entry["problems"])
        entry["note"] = "%s %s attention" % (
            plural(n, "rule"), "needs" if n == 1 else "need"
        )
        out.append(entry)
    return out
