"""Sorting of content= plugins. Base skeleton is immutable."""

from collections import defaultdict

from .mlox_rules import resolve_pattern


def sort_plugins(
    plugins,
    base_plugins_set,
    yml_index,
    my_order_blocks,
    standard_near_end_patterns,
    my_near_end_patterns,
):
    """Return (sorted_plugins, forced_before_anchors)."""
    original_indices = {p: i for i, p in enumerate(plugins)}

    standard_ne = set()
    for pat in standard_near_end_patterns:
        for p in resolve_pattern(pat, plugins):
            if p.lower() not in base_plugins_set:
                standard_ne.add(p)
    my_ne = set()
    for pat in my_near_end_patterns:
        for p in resolve_pattern(pat, plugins):
            my_ne.add(p)
    all_ne = standard_ne | my_ne

    normal = [p for p in plugins if p not in all_ne]
    skeleton = [p for p in normal if p.lower() in base_plugins_set]
    customs = [p for p in normal if p.lower() not in base_plugins_set]
    base_yml = [yml_index.get(b.lower()) for b in skeleton]
    base_pos = {b.lower(): i for i, b in enumerate(skeleton)}

    def slot_for(y):
        slot = 0
        for pos, by in enumerate(base_yml):
            if by is not None and by < y:
                slot = pos + 1
        return slot

    after_slots = defaultdict(list)  # s: emit after skeleton[s-1]
    before_slots = defaultdict(list)  # i: emit before skeleton[i]
    end_queue = []
    loc = {}
    forced = {}

    for p in sorted(customs, key=lambda p: (yml_index.get(p.lower(), 10**9), p)):
        y = yml_index.get(p.lower())
        if y is not None:
            s = slot_for(y)
            after_slots[s].append(p)
            loc[p.lower()] = ("after", s)
        else:
            end_queue.append(p)

    def current_pos(p):
        pl = p.lower()
        if pl in base_pos:
            return (base_pos[pl], 1, 0)
        info = loc.get(pl)
        if info:
            kind, idx = info
            if kind == "before":
                lst = before_slots.get(idx, [])
                j = lst.index(p) if p in lst else -1
                return (idx, 0, j)
            lst = after_slots.get(idx, [])
            j = lst.index(p) if p in lst else -1
            return (idx - 1, 2, j)
        if p in end_queue:
            return (len(skeleton), 0, end_queue.index(p))
        return (len(skeleton) + 1, 0, 0)

    def detach(p):
        info = loc.pop(p.lower(), None)
        if info:
            kind, idx = info
            bucket = after_slots if kind == "after" else before_slots
            if p in bucket[idx]:
                bucket[idx].remove(p)
        if p in end_queue:
            end_queue.remove(p)
        forced.pop(p, None)

    for block in my_order_blocks:
        groups = []
        for pat in block:
            m = resolve_pattern(pat, normal)
            if m:
                groups.append(m)
        for gi in range(len(groups) - 1):
            pred_group = groups[gi]
            succ_group = groups[gi + 1]
            # Anchor is the LAST match of the pattern, not the first
            anchor = max(pred_group, key=current_pos)
            for v in sorted(succ_group, key=current_pos):
                vl = v.lower()
                if v == anchor:
                    continue

                # v is base: the custom anchor must go BEFORE v
                if vl in base_plugins_set:
                    al = anchor.lower()
                    if al in base_plugins_set:
                        continue
                    bi = base_pos[vl]
                    detach(anchor)
                    if anchor not in before_slots[bi]:
                        before_slots[bi].append(anchor)
                    loc[al] = ("before", bi)
                    forced[anchor] = ("before", v)
                    continue

                # v is custom: place it right after the anchor
                detach(v)
                al = anchor.lower()
                if al in base_pos:
                    s = base_pos[al] + 1
                    after_slots[s].append(v)
                    loc[vl] = ("after", s)
                elif al in loc:
                    kind_u, idx_u = loc[al]
                    bucket = after_slots if kind_u == "after" else before_slots
                    lst = bucket[idx_u]
                    if anchor in lst:
                        lst.insert(lst.index(anchor) + 1, v)
                    else:
                        lst.append(v)
                    loc[vl] = (kind_u, idx_u)
                    if kind_u == "before":
                        forced[v] = ("before", skeleton[idx_u])
                else:
                    end_queue.append(v)
                anchor = v

    result = []
    result.extend(after_slots.get(0, []))
    for i, b in enumerate(skeleton):
        result.extend(before_slots.get(i, []))
        result.append(b)
        result.extend(after_slots.get(i + 1, []))
    result.extend(end_queue)
    result.extend(sorted(standard_ne, key=lambda p: original_indices[p]))
    result.extend(sorted(my_ne, key=lambda p: original_indices[p]))
    return result, forced
