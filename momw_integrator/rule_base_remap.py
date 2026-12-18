"""Base-path point replacement analysis and writer (brief 56; brief 68 rework).
"""
import os

from .baseline import covering_keys
from .baseline import norm_rel

from .rule_fields import BASE_FIELD
from .rule_repair import _walk_dirs


def analyze_base(base_paths, root, remove_data, walk_cache=None, applied=None):
    """Missing base paths whose leaf moved inside the same mod root (brief 56).

    momw-configurator owns the base tree, so a stale base entry is never pruned
    from state. The replacement point-edits openmw.cfg and the pack's baseline
    snapshots (brief 68); no NEW TOML rule is created - existing references to
    the old path follow the move. A candidate is a real
    same-basename folder under the mod anchor (category/mod); it need NOT be
    base-covered - the load order still names the old path while disk moved.
    Zero candidates emit nothing (the tree keeps its Missing on disk row).
    A path already recorded in the applied registry or named by a removeData
    rule is skipped, so an applied replacement is never re-proposed. The
    bounded walk and its per-root cache are shared with the brief-55 rule
    search.
    """
    if not base_paths:
        return []
    if walk_cache is None:
        walk_cache = {}
    applied = applied or {}
    covered = set()
    for rule in remove_data:
        src = os.path.relpath(rule, root) if os.path.isabs(rule) else rule
        covered |= covering_keys(norm_rel(src))
    base_set = set(base_paths)
    out = []
    for full in base_paths:
        if os.path.isdir(full):
            continue
        if full in applied:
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


def apply_base_remap(decisions, list_name):
    """Point-replace moved base folders in every record naming the old path.

    decisions: [(old_abs, new_abs)]. The cfg data= lines are point-edited
    old->new (quoting/~ style preserved) and every existing per-site baseline
    snapshot mirrors the edit, schema and stamps intact; content names are
    untouched by a folder move. An absent site baseline is not created - its
    next capture reads the edited cfg. Base-cache dir keys, existing TOML
    references (removeData, insert lines/anchors, replace) and staged pending
    edits follow the same move (brief 68 addendum); no NEW TOML rule is created.
    The registry records the applied pairs so analyze never re-proposes them.
    """
    if not decisions:
        return 0
    from . import base_remap, baseline, blacklist, config, pending, toml_edit
    from .openmw_cfg import replace_data

    for old, new in decisions:
        replace_data(config.OPENMW_CFG_PATH, old, new)
    baseline.replace_paths(list_name, decisions)
    blacklist.rename_base_dirs(list_name, decisions)
    toml_edit.rewrite_refs(config.TOML_PATH, list_name, decisions)
    pending.replace_paths(list_name, decisions)
    base_remap.record(list_name, decisions)
    return len(decisions)