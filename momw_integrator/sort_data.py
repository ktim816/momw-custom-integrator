"""Sorting of data paths. The seed keeps base paths in their relative order;
[NearEnd] is a tail bias and [NearStart] a head bias, not absolute ends
(owner 12-16, 12-18): rule edges override them, exactly like the MLOX plugin
bias."""

import heapq

from . import run_log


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

    near_end_set = set(near_end)
    near_start_set = set(near_start)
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

    graph = {p: set() for p in yaml_sorted}
    in_degree = {p: 0 for p in yaml_sorted}
    for block in rules_blocks:
        for i in range(len(block) - 1):
            u, v = block[i], block[i + 1]
            if u in graph and v in graph and v not in graph[u]:
                graph[u].add(v)
                in_degree[v] += 1

    yaml_indices = {p: i for i, p in enumerate(yaml_sorted)}
    # Boosted seed priority pops [NearEnd] paths last and [NearStart] paths
    # first among READY nodes; an explicit rule edge still orders both ways,
    # so the bias never overrules the rules (owner 12-16, 12-18, same
    # semantics as the MLOX plugin bias).
    boost = float(len(yaml_sorted) + 1)
    priority = {}
    for p in yaml_sorted:
        if p in near_end_set:
            bias = boost
        elif p in near_start_set:
            bias = -boost
        else:
            bias = 0.0
        priority[p] = float(yaml_indices[p]) + bias
    heap = [(priority[p], p) for p in yaml_sorted if in_degree[p] == 0]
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

    if len(final_sorted) != len(yaml_sorted):
        run_log.warn(
            "Cycle in data path rules; the remaining paths were appended in "
            "seed order."
        )
        done = set(final_sorted)
        for p in yaml_sorted:
            if p not in done:
                final_sorted.append(p)

    return final_sorted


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
