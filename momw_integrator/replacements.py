"""Resolve Customizations.replace pairs.

Semantics are fixed by the format: `source` is always a BASE path or plugin,
`dest` is what replaces it (usually a custom path). Pairs are read verbatim from
the TOML instead of relying on a pre-normalized map whose orientation is not
guaranteed, and matching is offered for base entries only - a custom entry can
never be marked as replaced.
"""

import os

from .text import norm_key


def pairs_from_doc(doc, list_name):
    """[(source, dest), ...] from one pack's block, verbatim from the TOML."""
    out = []
    root = (doc or {}).get("Customizations")

    def emit(block):
        if not isinstance(block, dict):
            return
        source, dest = block.get("source"), block.get("dest")
        if source and dest:
            out.append((str(source), str(dest)))

    def emit_list(blocks):
        if isinstance(blocks, dict):
            emit(blocks)
        elif isinstance(blocks, list):
            for block in blocks:
                emit(block)

    if isinstance(root, dict):
        if root.get("listName") == list_name:
            emit_list(root.get("replace"))
            emit(root)
    elif isinstance(root, list):
        for item in root:
            if isinstance(item, dict) and item.get("listName") == list_name:
                emit_list(item.get("replace"))
                emit(item)
    return out


def build_index(pairs):
    """[(normalized_source, raw_source, dest), ...]"""
    out = []
    for source, dest in pairs or ():
        ns = norm_key(source)
        if ns:
            out.append((ns, str(source), str(dest)))
    return out


def match_base(value, root, index):
    """Return (original, dest) when this BASE path or plugin is replaced.

    `source` may be a pack-relative suffix ('HDIntroCinematicEnglish') or an
    absolute path; both forms resolve. Never call this for custom entries.
    """
    nv = norm_key(value)
    if not nv or not index:
        return None
    rel = norm_key(os.path.relpath(value, root)) if root else nv
    for ns, _source, dest in index:
        if nv == ns or rel == ns:
            return value, dest
        if rel.endswith("/" + ns) or nv.endswith("/" + ns):
            return value, dest
    return None
