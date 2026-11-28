"""Preview the resulting openmw.cfg and write unified diffs."""

import difflib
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
    result = list(base_list)
    for (kind, target), items in grouped.items():
        idx = find_anchor_index(result, target)
        if idx < 0:
            print(f"⚠️ Симуляция: якорь не найден: {target}")
            continue
        at = idx + 1 if kind == "after" else idx
        result[at:at] = items
    return result


def write_diff_file(before, after, path, from_label, to_label):
    lines = list(
        difflib.unified_diff(
            before,
            after,
            fromfile=from_label,
            tofile=to_label,
            lineterm="",
            n=1000000,
        )
    )
    with open(path, "w", encoding="utf-8") as f:
        if lines:
            f.write("\n".join(lines) + "\n")
    added = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
    return added, removed
