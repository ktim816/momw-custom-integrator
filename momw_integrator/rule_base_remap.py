"""Base-path point replacement analysis and writer (brief 56; brief 68 rework).
"""
import os

from .baseline import covering_keys
from .baseline import norm_rel

from .rule_fields import BASE_FIELD
from .rule_repair import _dir_is_empty, _evidence_choice, _walk_dirs
from .text import normalize_path_part, rel_to_root


def _cached_base_plugins(base_cache, full):
    """The old path's plugin names from the per-pack base cache, lowercase."""
    if not base_cache:
        return set()
    root = base_cache.get("root") or ""
    key = rel_to_root(os.path.normpath(full), root)
    entry = (base_cache.get("dirs") or {}).get(key) or {}
    return {str(n).lower() for n in entry.get("plugins") or []}


def analyze_base(base_paths, root, remove_data, walk_cache=None, applied=None,
                 base_cache=None):
    """Missing base paths whose leaf moved inside the same mod root (brief 56).

    momw-configurator owns the base tree, so a stale base entry is never pruned
    from state. The replacement point-edits openmw.cfg and the pack's baseline
    snapshots (brief 68); no NEW TOML rule is created - existing references to
    the old path follow the move. A candidate is a real folder under the mod
    anchor (category/mod) whose leaf matches the old one case/spacing-insensitively
    (brief 69); it need NOT be base-covered - the load order still names the old
    path while disk moved. Empty candidates are excluded and one candidate feeds
    at most one decision per run. The auto-proposal owes plugin-name overlap with
    the old path's cached base-cache set; without overlap the row keeps its
    candidates but demands an explicit choice, a cold cache keeps the name-only
    verdict. Zero candidates emit nothing (the tree keeps its Missing on disk row).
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
    consumed = set()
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
        leaf = normalize_path_part(parts[-1])
        cands = [
            d for d in _walk_dirs(anchor, walk_cache)
            if normalize_path_part(os.path.basename(d)) == leaf
            and d != full and d not in consumed and not _dir_is_empty(d)
        ]
        if not cands:
            continue
        cands.sort(key=lambda c: (len(c.split(os.sep)), c))
        proposal, needs_choice = _evidence_choice(
            _cached_base_plugins(base_cache, full), cands
        )
        if proposal:
            consumed.add(proposal)
        record = {
            "field": BASE_FIELD,
            "rule": full,
            "status": "moved",
            "proposal": proposal,
            "candidates": cands,
            "counts": {},
            "matches": [c for c in cands if c in base_set],
        }
        if needs_choice:
            record["needs_choice"] = True
        out.append(record)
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