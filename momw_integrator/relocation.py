"""Managed GENERATED relocation entries in momw-customizations.toml (brief 85).

Effective generated base plugins lose their base position: managed
removeContent entries plus ONE [[Customizations.append]] appendBlock move them
to the absolute cfg tail, in both the simulation and the rebuilt openmw.cfg.
Provenance is a TOML comment marker (markers.py owns the strings): the item
suffix on every managed removeContent line, and a begin/end pair around the
managed appendBlock, so the entries survive a pack-state prune and every
disable-semantics consumer can tell them from the owner's disables. The
legacy marker is still read; the first write upgrades it. Owner entries are
never touched; an empty effective set removes the managed entries and the
block. The append body stays raw content=<name> lines.

Upstream removeContent matches by SUBSTRING, so a managed name that is a
substring of another content line would delete more than the relocated
plugin; wider_hits reports those collisions and the callers block the write.
"""

import re
import tomllib
from pathlib import Path

from . import markers, mlox_sort
from .settings import Settings
from .syntax_schemes import INDENTS
from .text import normalize_path_part

_APPEND_HEAD = re.compile(r"^\[\[Customizations\.append\]\][ \t]*$")
_ITEM_VALUE = re.compile(r"""^\s*("(?:[^"\\]|\\.)*"|'[^']*')""")


def effective_marks_off(settings, pending):
    """The owner's GENERATED overrides plus staged mark/unmark edits.

    A staged mark (add) lifts the name out of off and adds an exact mark; a
    staged unmark (drop) adds a lowered off and drops an equal exact mark.
    The off > manual > built-in precedence of is_pinned_tail is unchanged, so
    the sort, the insert anchors, the preview and the tags share one source.
    """
    marks = list(settings.generative_plugins())
    off = list(settings.generative_off())
    block = pending.edits.get("generated") or {"add": [], "drop": []}
    add, drop = block["add"], block["drop"]
    add_low = {n.lower() for n in add}
    drop_low = {n.lower() for n in drop}
    marks = [m for m in marks if m.lower() not in drop_low]
    off = [o for o in off if o.lower() not in add_low]
    have = {m.lower() for m in marks}
    marks += [n for n in add if n.lower() not in have]
    off_low = {o.lower() for o in off}
    off += [n.lower() for n in drop if n.lower() not in off_low]
    return marks, off


def relocation_names(base_content, marks, off, owner_disabled=()):
    """Effective generated base-content names in base relative order.

    Base-content plugins only: a custom generated plugin keeps the brief-84
    sort-tail behavior with no relocation entry. An owner-disabled plugin is
    never relocated -- its disable wins over the generated tail.
    """
    blocked = {normalize_path_part(n) for n in owner_disabled}
    return [
        n for n in base_content
        if mlox_sort.is_pinned_tail(n, marks, off)
        and normalize_path_part(n) not in blocked
    ]


def wider_hits(names, content_lines):
    """(name, other) pairs where a managed removeContent value hits wider.

    Upstream removeContent matches by substring, so a managed name contained
    in another content line (case-insensitive) would delete that line too.
    Equality with itself is the intended match, not a collision.
    """
    out = []
    lines = [str(n) for n in content_lines]
    for name in names:
        low = name.lower()
        for other in lines:
            ol = other.lower()
            if ol != low and low in ol:
                out.append((name, other))
    return out


def _value(token):
    return tomllib.loads("v = " + token)["v"]


def managed_names(text, list_name):
    """Marked removeContent values in one pack's span, in file order.

    A raw-text scan: the provenance marker is a TOML comment, invisible to a
    parsed document, so it survives tomllib and names the managed entries
    even after a pack-state prune dropped every per-pack file.
    """
    from .toml_edit import _array_span
    from .toml_writer import _blocks, _find_span

    span = _find_span(_blocks(text), list_name)
    if span is None:
        return []
    chunk = text[span[1]:span[2]]
    aspan = _array_span(chunk, "removeContent")
    if aspan is None:
        return []
    out = []
    for line in chunk[aspan[0]:aspan[1]].split("\n"):
        stripped = line.strip()
        if not stripped.endswith(markers.ITEM_SUFFIXES):
            continue
        m = _ITEM_VALUE.match(line)
        if m:
            out.append(_value(m.group(1)))
    return out


def _sync_removes(chunk, names):
    """Rewrite the removeContent array: owner lines verbatim, managed synced."""
    from .toml_edit import _array_span, toml_str, write_array

    indent = INDENTS[Settings().toml_preview()["indent"]]
    managed_lines = [indent + toml_str(n) + ", " + markers.RELOCATION_ITEM
                     for n in names]
    span = _array_span(chunk, "removeContent")
    if span is None:
        if not names:
            return chunk
        chunk = write_array(chunk, "removeContent", [])
        span = _array_span(chunk, "removeContent")
    start, end = span
    lines = chunk[start:end].split("\n")
    has_managed = any(line.strip().endswith(markers.ITEM_SUFFIXES)
                      for line in lines)
    if not names and not has_managed:
        # Nothing to sync: preserve the owner array bytes, inline form included.
        return chunk
    if len(lines) == 1:
        owner = tomllib.loads(lines[0]).get("removeContent", []) or []
        body = "removeContent = [\n"
        body += "".join(indent + toml_str(v) + ",\n" for v in owner)
        body += "".join(line + "\n" for line in managed_lines)
        body += "]"
        return chunk[:start] + body + chunk[end:]
    kept = [line for line in lines
            if not line.strip().endswith(markers.ITEM_SUFFIXES)]
    close = kept[-1]
    body = "\n".join(kept[:-1] + managed_lines + [close])
    return chunk[:start] + body + chunk[end:]


def _append_block(names):
    for name in names:
        if '"""' in name:
            raise ValueError(
                "appendBlock body cannot carry triple quotes: %s" % name)
    lines = [markers.BEGIN_RELOCATION, "[[Customizations.append]]",
             'appendBlock = """']
    lines += ["content=" + n for n in names]
    lines += ['"""', markers.END_RELOCATION]
    return "\n".join(lines)


def _legacy_append_span(lines):
    """Line range of the old marker+heading block, or None.

    The legacy format had no end marker: the block ran to the next [[ heading
    (or the chunk end). Read-only compatibility; the write upgrades it.
    """
    for i, line in enumerate(lines):
        if line.strip() != markers.LEGACY_RELOCATION:
            continue
        j = i + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        if j < len(lines) and _APPEND_HEAD.match(lines[j]):
            end = j + 1
            while end < len(lines) and not lines[end].lstrip().startswith("[["):
                end += 1
            return i, end
    return None


def _sync_append(chunk, names):
    """Sync the ONE managed appendBlock; owner append tables stay untouched.

    A begin/end pair is replaced in place, so owner content after the end
    marker survives and keeps its position. A legacy marker+heading block is
    removed and re-emitted as a pair at the chunk tail.
    """
    span = markers.region_span(
        chunk, markers.BEGIN_RELOCATION, markers.END_RELOCATION)
    if span is not None:
        start, stop = span
        if names:
            return chunk[:start] + _append_block(names) + "\n" + chunk[stop:]
        before, after = chunk[:start], chunk[stop:]
        if before.endswith("\n\n") and after.startswith("\n"):
            before = before.rstrip("\n") + "\n"
        return before + after
    lines = chunk.split("\n")
    legacy = _legacy_append_span(lines)
    if legacy is not None:
        start, end = legacy
        del lines[start:end]
        if (start > 0 and start < len(lines)
                and not lines[start - 1].strip() and not lines[start].strip()):
            del lines[start]
    text = "\n".join(lines)
    if not names:
        return text
    tail = text.rstrip()
    sep = "\n\n" if tail else ""
    return tail + sep + _append_block(names) + "\n"


def sync(text, list_name, names):
    """The ONE relocation emitter: sync managed entries + appendBlock to names.

    Feeds both Apply paths (build_toml and set_removes) so they write identical
    relocation bytes. Owner removeContent lines keep their bytes; consecutive
    generated names share the single appendBlock, never per-plugin appends.
    An empty names list removes the managed entries and the block.
    """
    from .toml_writer import _blocks, _find_span

    span = _find_span(_blocks(text), list_name)
    if span is None:
        if not names:
            return text
        prefix = text.rstrip() + "\n\n" if text.strip() else ""
        chunk = '[[Customizations]]\nlistName = "%s"\n' % list_name
        chunk = _sync_removes(chunk, names)
        return prefix + _sync_append(chunk, names)
    _name, start, end = span
    chunk = _sync_removes(text[start:end], names)
    chunk = _sync_append(chunk, names)
    return text[:start] + chunk + text[end:]


def owner_removed(toml_path, list_name):
    """Removed sets minus managed relocation names (disable semantics).

    The OFF tags, counts and summaries read this instead of read_removed: a
    relocated plugin is active at the tail, never disabled. Duplicate
    detection (preflight) keeps the full read_removed set.
    """
    from .disabled import read_removed

    path = Path(toml_path) if toml_path else None
    text = ""
    if path is not None and path.is_file():
        try:
            text = path.read_text("utf-8")
        except (OSError, UnicodeDecodeError):
            text = ""
    removed = read_removed(toml_path, list_name)
    managed = managed_names(text, list_name)
    if not managed:
        return removed
    return removed.without_plugins(managed)
