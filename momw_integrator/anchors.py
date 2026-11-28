"""Choose the after/before anchor for a custom item."""

import os


def get_anchor(
    item, sorted_list, base_set, is_plugin=False, forced=None, unavailable=None
):
    """Choose the after/before anchor for a custom item.

    unavailable: callable(entry) -> True when removeData/removeContent will delete
    that line. Such an entry is still in base_set, because the clean capture sees
    it, but it is gone by the time inserts are applied - anchoring to it makes the
    configurator abort with "target line is not present". Candidates are therefore
    filtered by presence as well as by uniqueness, and the walk moves on to the
    next neighbour instead of failing.
    """

    def is_base(x):
        return (x.lower() in base_set) if is_plugin else (x in base_set)

    def is_unique(candidate):
        if is_plugin:
            return True
        c = os.path.normpath(candidate)
        for other in sorted_list:
            o = os.path.normpath(other)
            if c != o and o.startswith(c + os.sep):
                return False
        return True

    def usable(x):
        if not is_base(x) or not is_unique(x):
            return False
        return not (unavailable(x) if unavailable else False)

    # An explicit "custom BEFORE base" rule takes priority, but a removed target
    # cannot serve as an anchor either, so it falls through to the walk.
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
