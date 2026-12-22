"""Match a data path against data-path-order.yml entries."""

import os
from pathlib import Path

from . import run_log
from .text import get_prefix, normalize_path_part


def _version_suffix(actual, expected):
    """A suffix-tolerant match needs a version boundary, not a longer word.

    normalize_path_part strips separators, so 'Pelagiad 1.2' -> 'pelagiad12':
    the remainder after the expected name must start with a digit (or a 'v'
    version marker followed by a digit). 'pelagiadredux' is a different mod,
    not a version of 'pelagiad', and must not ride its yaml seat.
    """
    rest = actual[len(expected):]
    return rest[:1].isdigit() or (rest[:1] == "v" and rest[1:2].isdigit())


def component_match(actual, expected):
    """2 = exact, 1 = actual carries a version suffix, 0 = no match."""
    if not expected:
        return 0
    if actual == expected:
        return 2
    if actual.startswith(expected) and _version_suffix(actual, expected):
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
        if best_q == 0 and part.startswith(mod_norm) \
                and _version_suffix(part, mod_norm):
            best_q = 1
            best_i = i
    return best_i, best_q


def build_data_path_index(yaml_order):
    """mod_norm -> [(idx, extra_norms)]; an empty component never matches."""
    index = {}
    for idx, (mod_norm, extra_norms) in enumerate(yaml_order):
        if mod_norm:
            index.setdefault(mod_norm, []).append((idx, extra_norms))
    return index


def _candidates(parts, index):
    """Entries whose mod component prefixes some path part, in yaml order.

    find_mod_component accepts a part equal to mod_norm or carrying a version
    suffix of it, so enumerating every part prefix finds exactly the entries a
    full scan would keep; ascending idx preserves the strict > tie-break
    (brief 08).
    """
    found = {}
    for part in parts:
        for k in range(1, len(part) + 1):
            mod_norm = part[:k]
            for idx, extra_norms in index.get(mod_norm, ()):
                found[idx] = (mod_norm, extra_norms)
    return [(idx, *found[idx]) for idx in sorted(found)]


def get_data_path_yaml_index(path_str, index, replace_map):
    """Most specific match among the candidate entries of a prebuilt index."""
    path_clean = os.path.normpath(path_str)

    def find_in_yaml(target_path):
        parts = [normalize_path_part(p) for p in Path(target_path).parts]
        candidates = _candidates(parts, index)
        best_score = None
        best_key = None
        for idx, mod_norm, extra_norms in candidates:
            mi, mod_q = find_mod_component(parts, mod_norm)
            if not mod_q:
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

        # Fallback by numeric prefix ("00 Core Files" ~ "00 Epic Plants").
        # Last resort only: the extra component shares a number, not a name,
        # so the seat can be a different mod -- warn, never silent.
        for idx, mod_norm, extra_norms in candidates:
            mi, mod_q = find_mod_component(parts, mod_norm)
            if not mod_q:
                continue
            for i in range(mi + 1, len(parts)):
                cp = get_prefix(parts[i])
                if cp:
                    for ei, en in enumerate(extra_norms):
                        if get_prefix(en) == cp:
                            run_log.warn(
                                "Data path '%s' matched data-path-order.yml "
                                "entry '%s / %s' by numeric prefix only; "
                                "check the placement" % (path_str, mod_norm, en)
                            )
                            return (idx, ei)
        return None

    res = find_in_yaml(path_clean)
    if res is not None:
        return res
    if path_clean in replace_map:
        return find_in_yaml(replace_map[path_clean])
    return None
