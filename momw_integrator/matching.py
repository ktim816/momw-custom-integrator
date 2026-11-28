"""Match a data path against data-path-order.yml entries."""

import os
from pathlib import Path

from .text import get_prefix, normalize_path_part


def component_match(actual, expected):
    """2 = exact, 1 = actual has an extra suffix, 0 = no match."""
    if not expected:
        return 0
    if actual == expected:
        return 2
    if actual.startswith(expected):
        return 1
    return 0


def find_mod_component(parts, mod_norm):
    """Exact component match wins over suffix-tolerant match."""
    if not mod_norm:
        return -1, 0
    best_i = -1
    best_q = 0
    for i, part in enumerate(parts):
        if part == mod_norm:
            return i, 2
        if best_q == 0 and part.startswith(mod_norm):
            best_q = 1
            best_i = i
    return best_i, best_q


def get_data_path_yaml_index(path_str, yaml_order, replace_map):
    """Most specific match among ALL candidate entries."""
    path_clean = os.path.normpath(path_str)

    def find_in_yaml(target_path):
        parts = [normalize_path_part(p) for p in Path(target_path).parts]
        best_score = None
        best_key = None
        for idx, (mod_norm, extra_norms) in enumerate(yaml_order):
            mi, mod_q = find_mod_component(parts, mod_norm)
            if mi == -1:
                continue
            if not extra_norms:
                score = (mod_q, 0, mi, idx)
                key = (idx, -1)
            else:
                search = mi + 1
                matched = 0
                last_pos = mi
                min_q = mod_q
                ok = True
                for en in extra_norms:
                    found_q = 0
                    found_pos = -1
                    while search < len(parts):
                        q = component_match(parts[search], en)
                        if q:
                            found_q = q
                            found_pos = search
                            search += 1
                            break
                        search += 1
                    if not found_q:
                        ok = False
                        break
                    matched += 1
                    last_pos = found_pos
                    min_q = min(min_q, found_q)
                if not ok:
                    continue
                score = (min_q, matched, last_pos, idx)
                key = (idx, matched - 1)
            if best_score is None or score > best_score:
                best_score = score
                best_key = key
        if best_key is not None:
            return best_key

        # Fallback by numeric prefix ("00 Core Files" ~ "00 Epic Plants")
        for idx, (mod_norm, extra_norms) in enumerate(yaml_order):
            mi, _ = find_mod_component(parts, mod_norm)
            if mi == -1:
                continue
            for i in range(mi + 1, len(parts)):
                cp = get_prefix(parts[i])
                if cp:
                    for ei, en in enumerate(extra_norms):
                        if get_prefix(en) == cp:
                            return (idx, ei)
        return None

    res = find_in_yaml(path_clean)
    if res is not None:
        return res
    if path_clean in replace_map:
        return find_in_yaml(replace_map[path_clean])
    return None
