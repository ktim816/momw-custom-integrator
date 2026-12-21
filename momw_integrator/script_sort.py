"""Internal .omwscripts placement complementing the MLOX CLI sort (brief 83).

mlox only understands .esp/.esm and crashes on a .omwscripts name in [Order];
the CLI rule copies drop those names (mlox_sort.strip_script_names) and this
pass places the script files by the SAME rules afterwards, the way sort_data
complements the configurator. The mlox-sorted plugin backbone (plus the
deferred duplicates) is never reordered: scripts insert into its gaps. BASE
scripts join that immutable skeleton first (spliced in at their seed gaps), so
only the custom scripts float and a rule moves a custom script to a base
script's fixed position, never the reverse (the pre-CLI sorter's semantics).
The custom scripts then place under

  * [Order] edges - script/script pairs order the scripts among themselves
    (the shared topo/bias core), script/backbone pairs bound the gap;
  * [NearEnd]/[NearStart] bias - data-sort semantics, edges override;
  * seed placement for a script no rule names: right after the nearest
    preceding seed plugin present in the backbone, mutual seed order kept,
    no predecessor -> head.

A cycle or an impossible gap window warns (Problems tab) and falls back to
seed placement, parity with sort_data_paths. Reads create nothing.
"""

import os
from collections import defaultdict

from . import mlox_rules, rule_paths, run_log
from .sort_data import topo_bias_sort

_SCRIPT_EXT = ".omwscripts"
_CYCLE_WARNING = (
    "Cycle in .omwscripts rules; the script files were placed in seed order."
)
_CONFLICT_WARNING = (
    "Conflicting .omwscripts rules; the script files were placed in seed order."
)


def script_names(full_seed, is_pinned_tail):
    """The non-pinned .omwscripts of a seed, in seed order (pinned ride tail)."""
    return [
        p for p in full_seed
        if os.path.splitext(p)[1].lower() == _SCRIPT_EXT and not is_pinned_tail(p)
    ]


def _seed_gaps(full_seed, scripts, b_index):
    """Gap after the nearest preceding backbone plugin in seed order (0 = head)."""
    script_set = {s.lower() for s in scripts}
    gaps = {}
    last = -1
    for p in full_seed:
        low = p.lower()
        if low in b_index:
            last = b_index[low]
        elif low in script_set:
            gaps[low] = last + 1
    return gaps


def _insert(backbone, scripts, gaps, order_low):
    """Splice scripts into the backbone gaps, keeping order_low within a gap."""
    orig = {s.lower(): s for s in scripts}
    buckets = defaultdict(list)
    for low in order_low:
        buckets[gaps[low]].append(orig[low])
    out = []
    for i in range(len(backbone) + 1):
        out.extend(buckets.get(i, []))
        if i < len(backbone):
            out.append(backbone[i])
    return out


def _relocate_custom_addons(backbone, blocks, base_set):
    """Move a custom addon adjacent to its base-script [Order] anchor.

    A base script spliced into the backbone and a custom addon are both
    backbone entries, so the script-placement pass (which only floats custom
    scripts) cannot order them. The pre-CLI sorter moved the CUSTOM side of the
    pair to the base anchor: addon after the script for script->addon, before
    it for addon->script. Base plugins and base scripts never move. An addon
    chain rides its anchor in BOTH directions (y/x/m moves x before m, then y
    before x); unrelated addon/addon pairs stay mlox's business.
    """
    out = list(backbone)
    moved = set()

    def find(low):
        return next((i for i, p in enumerate(out) if p.lower() == low), None)

    def is_base_script(low):
        return low in base_set and low.endswith(_SCRIPT_EXT)

    def is_custom_addon(low):
        return low not in base_set and not low.endswith(_SCRIPT_EXT)

    def ride(item_low, anchor_low, after):
        # Each addon rides once (first rule wins): `moved` only grows, so the
        # fixpoint below terminates and a conflicting pair cannot oscillate.
        if item_low in moved or find(item_low) is None or find(anchor_low) is None:
            return False
        item = out.pop(find(item_low))
        out.insert(find(anchor_low) + (1 if after else 0), item)
        moved.add(item_low)
        return True

    pairs = [
        (block[i].lower(), block[i + 1].lower())
        for block in blocks for i in range(len(block) - 1)
    ]
    changed = True
    while changed:
        changed = False
        for u, v in pairs:
            if is_base_script(u) and is_custom_addon(v):
                changed |= ride(v, u, after=True)
            elif is_custom_addon(u) and is_base_script(v):
                changed |= ride(u, v, after=False)
            elif is_custom_addon(u) and is_custom_addon(v):
                if u in moved:
                    changed |= ride(v, u, after=True)
                elif v in moved:
                    changed |= ride(u, v, after=False)
    return out


def place_scripts(backbone, scripts, full_seed, rule_pack, mlox=None, order=None,
                  base_set=frozenset()):
    """Insert the non-pinned .omwscripts into the mlox-sorted backbone.

    backbone is the final plugin order (mlox result + deferred duplicates) in
    original names; scripts are the non-pinned .omwscripts in seed order. The
    backbone relative order is preserved by construction: scripts only occupy
    gaps between its entries. Returns a new list; an empty scripts list returns
    the backbone unchanged.

    base_set (lowered names) marks the BASE scripts: like the backbone plugins
    they are an immutable skeleton, so they are spliced into the backbone at
    their seed gaps FIRST and only the custom scripts float afterwards. A rule
    ordering a custom script before/after a base script therefore moves the
    custom one to the base script's fixed position, never drags the base script
    to the custom's seed slot (the pre-CLI internal sorter's semantics). A base
    script ordered with a custom addon moves the addon instead (mlox cannot see
    scripts), via _relocate_custom_addons.
    """
    if not scripts:
        return list(backbone)

    order_blocks, near_end_pat, near_start_pat = [], [], []
    for file in rule_paths.plugin_rule_files(mlox, rule_pack, order):
        blocks, near_end, near_start = mlox_rules.parse_data_path_order_blocks(file)
        order_blocks.extend(blocks)
        near_end_pat.extend(near_end)
        near_start_pat.extend(near_start)
    expanded = mlox_rules.expand_data_rule_blocks(order_blocks, list(full_seed))

    base_scripts = [s for s in scripts if s.lower() in base_set]
    if base_scripts:
        b0 = {p.lower(): i for i, p in enumerate(backbone)}
        base_gaps = _seed_gaps(full_seed, base_scripts, b0)
        backbone = _insert(
            backbone, base_scripts, base_gaps, [s.lower() for s in base_scripts])
        backbone = _relocate_custom_addons(backbone, expanded, base_set)
        scripts = [s for s in scripts if s.lower() not in base_set]
        if not scripts:
            return list(backbone)

    b_index = {p.lower(): i for i, p in enumerate(backbone)}
    script_set = {s.lower() for s in scripts}
    scripts_low = [s.lower() for s in scripts]
    seed_gap = _seed_gaps(full_seed, scripts, b_index)
    n = len(backbone)

    near_end = {p.lower() for p in mlox_rules.expand_data_patterns(near_end_pat, scripts)}
    near_start = {
        p.lower() for p in mlox_rules.expand_data_patterns(near_start_pat, scripts)
    }

    # Script/script edges feed the shared core; script/backbone edges bound the
    # gap (before backbone@i -> gap <= i; after backbone@i -> gap >= i + 1).
    ss_edges = []
    lo = {s: 0 for s in script_set}
    hi = {s: n for s in script_set}
    for block in expanded:
        for i in range(len(block) - 1):
            u, v = block[i].lower(), block[i + 1].lower()
            u_script, v_script = u in script_set, v in script_set
            if u_script and v_script:
                ss_edges.append((u, v))
            elif u_script and v in b_index:
                hi[u] = min(hi[u], b_index[v])
            elif v_script and u in b_index:
                lo[v] = max(lo[v], b_index[u] + 1)

    script_order = topo_bias_sort(
        scripts_low, [[u, v] for u, v in ss_edges], near_end, near_start,
        _CYCLE_WARNING,
    )
    pos = {s: i for i, s in enumerate(script_order)}
    if any(pos[u] >= pos[v] for u, v in ss_edges):
        # The core hit a cycle and already warned: fall back to seed placement.
        return _insert(backbone, scripts, seed_gap, scripts_low)

    # Propagate the cross-edge bounds through the script/script edges so a
    # chain ending before a backbone entry pulls its predecessors back too.
    succ = defaultdict(list)
    pred = defaultdict(list)
    for u, v in ss_edges:
        succ[u].append(v)
        pred[v].append(u)
    for s in script_order:
        for p in pred[s]:
            lo[s] = max(lo[s], lo[p])
    for s in reversed(script_order):
        for q in succ[s]:
            hi[s] = min(hi[s], hi[q])
    if any(lo[s] > hi[s] for s in scripts_low):
        run_log.warn(_CONFLICT_WARNING)
        return _insert(backbone, scripts, seed_gap, scripts_low)

    # A script only has to ride after its own [Order] predecessors, not after
    # every earlier script in the topo order: a global monotonic cursor would
    # drag a late-seeded script past an early base anchor it is ordered before
    # (ZModUtils before MaxYari) and trip a false conflict. The lower bound is
    # the max gap of its ss-edge predecessors (already placed: topo order).
    gaps = {}
    for s in script_order:
        lower_bound = max([lo[s]] + [gaps[p] for p in pred[s]])
        if lower_bound > hi[s]:
            run_log.warn(_CONFLICT_WARNING)
            return _insert(backbone, scripts, seed_gap, scripts_low)
        if s in near_end:
            desired = n
        elif s in near_start:
            desired = 0
        elif lo[s] > 0 and hi[s] < n:
            # A genuine window between two anchors: the seed is the tiebreak.
            desired = min(max(seed_gap[s], lo[s]), hi[s])
        elif lo[s] > 0:
            # "after anchor" pulls the script right up to the anchor, even when
            # its seed slot is later (the pre-CLI sorter placed it adjacent).
            desired = lo[s]
        elif hi[s] < n:
            desired = hi[s]
        else:
            desired = seed_gap[s]
        gaps[s] = max(lower_bound, min(desired, hi[s]))
    return _insert(backbone, scripts, gaps, script_order)