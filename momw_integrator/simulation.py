"""Preview the resulting openmw.cfg: anchor lookup and insert application."""

import os

from .text import expand_home


def find_anchor_index(base_list, target):
    """Exact match first, then path suffix (replace uses short source names)."""
    if target in base_list:
        return base_list.index(target)
    t_norm = expand_home(target)
    for i, p in enumerate(base_list):
        p_norm = os.path.normpath(p)
        if p_norm == t_norm or p_norm.endswith(os.sep + t_norm):
            return i
    return -1


def apply_inserts_to_base(base_list, grouped):
    """(result, misses): inserts applied, absent anchors collected.

    A miss is a blocking prediction (brief 65): the configurator aborts on an
    absent anchor, so the pipeline turns misses into SortResult.errors and
    Apply stays disabled. The simulation still continues to preview the rest.
    """
    result = list(base_list)
    misses = []
    for (kind, target), items in grouped.items():
        idx = find_anchor_index(result, target)
        if idx < 0:
            misses.append(target)
            continue
        at = idx + 1 if kind == "after" else idx
        result[at:at] = items
    return result, misses
