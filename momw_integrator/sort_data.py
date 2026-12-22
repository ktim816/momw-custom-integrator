"""Sorting of data paths. The seed keeps base paths in their relative order;
[NearEnd] is a tail bias and [NearStart] a head bias, not absolute ends
(owner 12-16, 12-18): rule edges override them, exactly like the MLOX plugin
bias. A rule edge also pulls a CUSTOM successor adjacent to its predecessor
even when the seed already satisfies it (owner 12-22): the anchor walk then
finds the rule's base, not the last base before the seed tail. Base successors
keep the minimal seed perturbation."""

import heapq

from . import run_log


def topo_bias_sort(seq, blocks, near_end, near_start, cycle_warning, pull=()):
    """Topological order over seq with seed priorities and NearEnd/NearStart bias.

    Consecutive [Order] pairs are edges; the boosted seed priority pops
    [NearEnd] nodes last and [NearStart] nodes first among READY nodes, so an
    explicit edge still orders both ways (the bias never overrules the rules).
    A violated edge perturbs the successor by a monotonic micro-step (minimal
    seed disturbance). A successor in pull is pulled adjacent to its
    predecessor even when the seed satisfies the edge: the data sort passes
    its custom paths so a rule anchors them at the rule's base, while the
    .omwscripts pass (brief 83) passes nothing and keeps the minimal behavior.
    A cycle records cycle_warning and appends the remainder in seed order.
    """
    near_end_set = set(near_end)
    near_start_set = set(near_start)
    pull_set = set(pull)
    graph = {p: set() for p in seq}
    in_degree = {p: 0 for p in seq}
    for block in blocks:
        for i in range(len(block) - 1):
            u, v = block[i], block[i + 1]
            if u in graph and v in graph and v not in graph[u]:
                graph[u].add(v)
                in_degree[v] += 1

    indices = {p: i for i, p in enumerate(seq)}
    boost = float(len(seq) + 1)
    priority = {}
    for p in seq:
        if p in near_end_set:
            bias = boost
        elif p in near_start_set:
            bias = -boost
        else:
            bias = 0.0
        priority[p] = float(indices[p]) + bias
    heap = [(priority[p], p) for p in seq if in_degree[p] == 0]
    heapq.heapify(heap)

    final_sorted = []
    adjust_seq = 0
    while heap:
        _, u = heapq.heappop(heap)
        final_sorted.append(u)
        # Seed order, not set order: the pull assigns micro-steps in iteration
        # order, so a hash-randomized set would reorder unconstrained customs
        # sharing one base across runs (owner 12-22 determinism probe).
        for v in sorted(graph[u], key=indices.get):
            in_degree[v] -= 1
            if in_degree[v] == 0:
                # Perturb on a VIOLATED u-before-v edge (v's seed priority at
                # or before u's), or when v is a pull node: a satisfied rule
                # edge still rides a custom successor adjacent to u, so the
                # anchor walk finds the rule's base instead of the seed tail
                # (owner 12-22; brief 01's minimal perturbation alone dropped
                # that adjacency). One monotonic micro-step per perturbation:
                # no collisions, no jumping the next seed rank.
                if priority[v] <= priority[u] or v in pull_set:
                    adjust_seq += 1
                    priority[v] = priority[u] + adjust_seq * 1e-9
                heapq.heappush(heap, (priority[v], v))

    if len(final_sorted) != len(seq):
        run_log.warn(cycle_warning)
        done = set(final_sorted)
        for p in seq:
            if p not in done:
                final_sorted.append(p)

    return final_sorted


def sort_data_paths(
    paths, base_paths_set, yaml_order, replace_map, rules_blocks, near_end,
    near_start=(),
):
    from .matching import build_data_path_index, get_data_path_yaml_index

    original_indices = {p: i for i, p in enumerate(paths)}
    index = build_data_path_index(yaml_order)
    path_to_yaml = {
        p: get_data_path_yaml_index(p, index, replace_map) for p in paths
    }

    fixed = [p for p in paths if p in base_paths_set or path_to_yaml[p] is None]
    managed = [
        p for p in paths if p not in base_paths_set and path_to_yaml[p] is not None
    ]
    managed.sort(key=lambda p: (path_to_yaml[p] or (9999, 9999), original_indices[p]))

    fixed_with_y = []
    last_y = (-1, -1)
    for p in fixed:
        y = path_to_yaml[p]
        if y is not None:
            last_y = y
        fixed_with_y.append((last_y, p))

    yaml_sorted = []
    mi = 0
    for y_F, F in fixed_with_y:
        while mi < len(managed) and (path_to_yaml[managed[mi]] or (9999, 9999)) < y_F:
            yaml_sorted.append(managed[mi])
            mi += 1
        yaml_sorted.append(F)
    while mi < len(managed):
        yaml_sorted.append(managed[mi])
        mi += 1

    # Custom successors ride their rule predecessor even on a satisfied edge;
    # base successors keep the seed order (base lines are never relocated).
    return topo_bias_sort(
        yaml_sorted, rules_blocks, near_end, near_start,
        "Cycle in data path rules; the remaining paths were appended in "
        "seed order.",
        pull=[p for p in paths if p not in base_paths_set],
    )


def build_data_before_anchors(rules_blocks, custom_set, base_set):
    """Custom path BEFORE a base path -> explicit before anchor (walk backwards)."""
    forced = {}
    for block in rules_blocks:
        for i in range(len(block) - 2, -1, -1):
            u, v = block[i], block[i + 1]
            if u not in custom_set:
                continue
            if v in base_set:
                forced[u] = ("before", v)
            elif v in forced:
                forced[u] = forced[v]
    return forced
