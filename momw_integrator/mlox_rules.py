"""Parser for mlox-style rule files: [Order], [NearEnd], wildcards."""

import re
from functools import lru_cache

from .rule_paths import SHARED_RULE_NAMES
from .text import expand_home


# mlox filename expansion (guidelines "Filename Expansion"): '?' matches one
# character, '*' any run, '<VER>' a version-looking substring of the name.
VERSION_RE = r"\d+(?:[_.-]?\d+)*[a-z]?"


@lru_cache(maxsize=512)
def _compiled_pattern(pattern):
    escaped = re.escape(pattern)
    escaped = (escaped.replace(r"\*", ".*")
               .replace(r"\?", ".")
               .replace("<VER>", "(?:%s)" % VERSION_RE))
    return re.compile("^%s$" % escaped, re.IGNORECASE)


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

    Classification only: [NearEnd] from individual (per-pack) mlox files vs
    the shared mlox_base.txt / mlox_user.txt. Both are the standard MLOX tail
    bias (owner 12-16); entries keep the order of the files they came from.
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


def parse_data_path_order_blocks(file_path):
    """[Order]/[NearEnd]/[NearStart] for data paths; [Note] lines are prose.

    Returns (order_blocks, near_end_patterns, near_start_patterns).
    """
    order_blocks = []
    near_end_patterns = []
    near_start_patterns = []
    current_block = []
    current_directive = None
    if not file_path.exists():
        return order_blocks, near_end_patterns, near_start_patterns

    for line in _rule_lines(file_path):
        if line.startswith("["):
            if current_block and current_directive == "order":
                order_blocks.append(current_block)
            current_block = []
            current_directive = line[1:].split("]")[0].strip().lower()
            continue
        if current_directive not in ("order", "nearend", "nearstart"):
            continue
        path = expand_home(line.strip('"').strip("'"))
        if current_directive == "order":
            current_block.append(path)
        elif current_directive == "nearend":
            near_end_patterns.append(path)
        else:
            near_start_patterns.append(path)
    if current_block and current_directive == "order":
        order_blocks.append(current_block)
    return order_blocks, near_end_patterns, near_start_patterns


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


def expand_data_patterns(patterns, available_paths):
    """Resolve bias patterns ([NearEnd]/[NearStart]) against known paths."""
    out = []
    seen = set()
    for pattern in patterns:
        for p in resolve_pattern(pattern, available_paths):
            if p not in seen:
                seen.add(p)
                out.append(p)
    return out
