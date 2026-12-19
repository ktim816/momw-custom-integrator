"""Choose the after/before anchor for a custom item."""

import os


def non_unique_paths(entries):
    """Normpaths of entries that are parent directories of other entries.

    One O(n*depth) pass replaces the per-candidate O(n) scan: an entry is
    non-unique exactly when it is a proper directory ancestor of another
    entry, so walking each entry's ancestors marks every non-unique one.
    The root never marks: uniqueness compares startswith(c + os.sep), and
    no normalized path starts with "//".
    """
    norms = {os.path.normpath(p) for p in entries}
    non_unique = set()
    for p in norms:
        parent = os.path.dirname(p)
        while parent and parent != p:
            if parent in norms and parent != os.sep:
                non_unique.add(parent)
            p, parent = parent, os.path.dirname(parent)
    return non_unique


def get_anchor(
    item, sorted_list, base_set, is_plugin=False, forced=None, non_unique=None,
):
    """Choose the after/before anchor for a custom item.

    Usable anchor = base AND unique. A line that removeData/removeContent will
    later delete is still a valid anchor: the configurator applies inserts
    BEFORE removals (cfg/custom.go), so the line is present at insert time and
    the insert survives its removal (owner 12-19).

    non_unique: the run's precomputed non_unique_paths(sorted_list). Computed
    here when absent, so a lone caller pays one pass instead of one scan per
    candidate. Plugins have no directory structure and stay always unique.
    """

    def is_base(x):
        return (x.lower() in base_set) if is_plugin else (x in base_set)

    if not is_plugin and non_unique is None:
        non_unique = non_unique_paths(sorted_list)

    def is_unique(candidate):
        if is_plugin:
            return True
        return os.path.normpath(candidate) not in non_unique

    def usable(x):
        return is_base(x) and is_unique(x)

    # An explicit "custom BEFORE base" rule takes priority over the walk.
    if forced and item in forced:
        kind, target = forced[item]
        if usable(target):
            return (kind, target)

    if item not in sorted_list:
        return None
    idx = sorted_list.index(item)
    for i in range(idx - 1, -1, -1):
        if usable(sorted_list[i]):
            return ("after", sorted_list[i])
    for i in range(idx + 1, len(sorted_list)):
        if usable(sorted_list[i]):
            return ("before", sorted_list[i])
    return None
