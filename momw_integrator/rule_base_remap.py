"""Base-path remap analysis and writer (brief 56; split brief 01 B).
"""
from pathlib import Path
import os

from .baseline import covering_keys
from .baseline import norm_rel
from .customizations import collect_removes
from .customizations import read_toml
from .toml_edit import commit_toml
from .toml_edit import set_removes

from .rule_fields import BASE_FIELD, SEARCH_MAX_DEPTH, SEARCH_MAX_SCANDIRS
from .rule_repair import _walk_dirs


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
    from .pipeline import absent_predicates, data_hard_rules
    from .toml_writer import _blocks, format_insert_block

    if not decisions:
        return 0
    doc, _err = read_toml()
    data, content, _groups, _flags = collect_removes(doc, list_name)
    base_set = set(base_paths)
    removed = read_removed(toml_path, list_name)
    data_near_end, _patterns = data_hard_rules(list_name, list(base_paths))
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

