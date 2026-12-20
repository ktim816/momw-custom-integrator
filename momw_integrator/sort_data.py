"""Sorting of data paths. The seed keeps base paths in their relative order;
[NearEnd] is a tail bias and [NearStart] a head bias, not absolute ends
(owner 12-16, 12-18): rule edges override them, exactly like the MLOX plugin
bias."""

import heapq

from . import run_log


def topo_bias_sort(seq, blocks, near_end, near_start, cycle_warning):
    """Topological order over seq with seed priorities and NearEnd/NearStart bias.

    Consecutive [Order] pairs are edges; the boosted seed priority pops
    [NearEnd] nodes last and [NearStart] nodes first among READY nodes, so an
    explicit edge still orders both ways (the bias never overrules the rules).
    A violated edge perturbs the successor by a monotonic micro-step (minimal
    seed disturbance). A cycle records cycle_warning and appends the remainder
    in seed order. Shared by the data-path sort and the .omwscripts pass
    (brief 83).
    """
    near_end_set = set(near_end)
    near_start_set = set(near_start)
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
        for v in graph[u]:
            in_degree[v] -= 1
            if in_degree[v] == 0:
                # Perturb the seed only when it VIOLATES the u-before-v edge
                # (v's seed priority is at or before u's). A monotonic micro-step
                # keeps v just after u without colliding with other adjusted
                # nodes or jumping the next seed rank: minimal perturbation.
                if priority[v] <= priority[u]:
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

    return topo_bias_sort(
        yaml_sorted, rules_blocks, near_end, near_start,
        "Cycle in data path rules; the remaining paths were appended in "
        "seed order.",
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
