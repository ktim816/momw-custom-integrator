"""Parser for mlox-style rule files: [Order], [NearEnd], wildcards."""

import re
from functools import lru_cache

from .rule_paths import SHARED_RULE_NAMES
from .text import expand_home


@lru_cache(maxsize=512)
def _compiled_pattern(pattern):
    return re.compile(f"^{re.escape(pattern).replace(r'\*', '.*')}$", re.IGNORECASE)


def resolve_pattern(pattern, available):
    """Expand a mlox wildcard pattern against a list of names/paths."""
    regex = _compiled_pattern(pattern)
    return [p for p in available if regex.match(p)]


def _rule_lines(file_path):
    """Stripped non-blank, non-comment lines; directive markers kept."""
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith(";") or line.startswith("@"):
                continue
            yield line


def parse_mlox_rules(rule_files):
    """Return (order_blocks, standard_near_end, my_near_end).

    [NearEnd] from any individual (per-pack) mlox file means 'absolute end';
    only the shared mlox_base.txt / mlox_user.txt follow the mlox guidelines.
    Entries keep the order of the files they came from.
    """
    order_blocks = []
    standard_near_end = []
    my_near_end = []
    current_block = []
    current_directive = None

    for file_path in rule_files:
        if not file_path.exists():
            continue
        is_individual = file_path.name not in SHARED_RULE_NAMES
        for line in _rule_lines(file_path):
            if line.startswith("["):
                if current_block:
                    order_blocks.append(current_block)
                current_block = []
                current_directive = line[1:].split("]")[0].strip().lower()
                continue
            if current_directive == "order":
                current_block.append(line)
            elif current_directive == "nearend":
                if is_individual:
                    my_near_end.append(line)
                else:
                    standard_near_end.append(line)
    if current_block:
        order_blocks.append(current_block)
    return order_blocks, standard_near_end, my_near_end


def plugin_hard_order(rule_files, all_plugins):
    """Individual-file [NearEnd] resolved against the sort input, file order.

    The absolute-tail source shared by Sort and the MOVED labeling (owner
    12-13): entries keep the order of the rule files they came from,
    deduplicated. Shared base/user [NearEnd] is a bias and never enters here.
    """
    _order_blocks, _standard, my_near_end = parse_mlox_rules(rule_files)
    order = []
    for pattern in my_near_end:
        for name in resolve_pattern(pattern, all_plugins):
            if name not in order:
                order.append(name)
    return order


def parse_data_path_order_blocks(file_path):
    """[Order]/[NearEnd] for data paths. Accepts bare paths or data= prefix."""
    order_blocks = []
    near_end_patterns = []
    current_block = []
    current_directive = None
    if not file_path.exists():
        return order_blocks, near_end_patterns

    for line in _rule_lines(file_path):
        if line.startswith("["):
            if current_block and current_directive == "order":
                order_blocks.append(current_block)
            current_block = []
            current_directive = line[1:].split("]")[0].strip().lower()
            continue
        if current_directive in ("order", "nearend"):
            path = line.strip('"').strip("'")
            if path.startswith("data="):
                path = path[5:].strip().strip('"').strip("'")
            path = expand_home(path)
            if current_directive == "order":
                current_block.append(path)
            else:
                near_end_patterns.append(path)
    if current_block and current_directive == "order":
        order_blocks.append(current_block)
    return order_blocks, near_end_patterns


def expand_data_rule_blocks(blocks, available_paths):
    expanded = []
    for block in blocks:
        resolved = []
        seen = set()
        for pattern in block:
            for p in resolve_pattern(pattern, available_paths):
                if p not in seen:
                    seen.add(p)
                    resolved.append(p)
        if resolved:
            expanded.append(resolved)
    return expanded


def expand_data_near_end(patterns, available_paths):
    out = []
    seen = set()
    for pattern in patterns:
        for p in resolve_pattern(pattern, available_paths):
            if p not in seen:
                seen.add(p)
                out.append(p)
    return out
