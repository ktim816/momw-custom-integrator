"""Edit remove* arrays in momw-customizations.toml, preserving everything else."""

import os
import re
from pathlib import Path

from . import snapshots
from .atomic import atomic_write_text
from .settings import Settings
from .syntax_schemes import INDENTS
from .text import expand_home, remap_ref


def toml_str(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _array_span(text, key):
    """(start, end) offsets of the WHOLE lines carrying `key = [ ... ]`.

    Quote-aware scan: a ']' inside a quoted path never closes the array, so
    an inline or indented closing bracket is found without truncating values
    (the old first-']' regex cut arrays like ["Old]Path"] mid-string).
    None when the key has no array or the array never closes.
    """
    m = re.search(rf"^{re.escape(key)}\s*=\s*\[", text, re.MULTILINE)
    if m is None:
        return None
    start = text.rfind("\n", 0, m.start()) + 1
    quote = ""
    depth = 1
    i = m.end()
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 2
                continue
            if c == quote:
                quote = ""
        elif c in "\"'":
            quote = c
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                end = text.find("\n", i)
                return start, len(text) if end == -1 else end
        i += 1
    return None


def write_array(text, key, values):
    body = key + " = [\n" + "".join(f"    {toml_str(v)},\n" for v in values) + "]"
    span = _array_span(text, key)
    if span is not None:
        start, end = span
        return text[:start] + body + text[end:]
    m = re.search(r"^listName\s*=.*$", text, re.MULTILINE)
    if m:
        return text[: m.end()] + "\n\n" + body + text[m.end() :]
    return body + "\n\n" + text


def set_removes(path, remove_data, remove_content, list_name, relocate=None):
    """Rewrite removeData / removeContent in one pack's span only.

    list_name is mandatory: the matching [[Customizations]] span is edited, or
    appended when absent. An unnamed write used to fall back to the first block
    (or to bare arrays over the whole text), guessing a pack the caller never
    chose; it is refused instead.

    Brief 66: the result is normalized with the PERSISTED indent select, the
    same file-wide whitespace policy build_toml applies, so direct writes and
    the preview stop diverging on indent.

    Brief 85: managed relocation entries are not owner disables. The passed
    remove_content is the owner set; existing managed names are filtered out
    of it and re-emitted by the relocation emitter. relocate, when given, is
    the ordered effective generated set to sync; None preserves the managed
    entries already in the file.
    """
    from . import relocation
    from .toml_writer import _blocks, _find_span, _normalize_whitespace

    if not list_name:
        raise ValueError("set_removes needs a pack name; refusing to guess a block")
    p = Path(path)
    text = p.read_text("utf-8", errors="replace") if p.is_file() else ""
    managed = relocation.managed_names(text, list_name)
    names = managed if relocate is None else list(relocate)
    managed_low = {m.lower() for m in managed} | {n.lower() for n in names}
    data = sorted(set(remove_data), key=str.lower)
    content = sorted(
        {v for v in remove_content if v.lower() not in managed_low},
        key=str.lower,
    )

    blocks = _blocks(text)
    span = _find_span(blocks, list_name)

    if span is not None:
        _name, start, end = span
        chunk = write_array(text[start:end], "removeData", data)
        chunk = write_array(chunk, "removeContent", content)
        text = text[:start] + chunk + text[end:]
    else:
        prefix = text.rstrip() + "\n\n" if text.strip() else ""
        chunk = '[[Customizations]]\nlistName = "%s"\n' % list_name
        chunk = write_array(chunk, "removeData", data)
        chunk = write_array(chunk, "removeContent", content)
        text = prefix + chunk
    text = relocation.sync(text, list_name, names)
    indent = INDENTS[Settings().toml_preview()["indent"]]
    text = _normalize_whitespace(text, indent)
    commit_toml(path, text)
    return text


def edit_inserts(text, list_name, tables, removals):
    """Remove chosen insert lines inside one pack's span; None = refuse.

    tables is insert_tables(doc, list_name) parsed from the SAME text: the
    ordinal, form and line-count guards keep the regex enumeration aligned
    with the parse, and any drift refuses the whole edit. A single-item table
    chosen at line 0, or a block whose body becomes whitespace-only, is deleted
    whole (anchor and trailing blanks included). Every surviving byte is
    preserved; insertBlock bodies are never re-indented.
    """
    from .toml_writer import _blocks

    span = next((b for b in _blocks(text) if b[0] == list_name), None)
    if span is None:
        return None
    _name, start, end = span
    chunk = text[start:end]
    heads = list(
        re.finditer(
            r"^\[\[Customizations\.(insert|replace|append)\]\][ \t]*$",
            chunk,
            re.M,
        )
    )
    insert_heads = [m for m in heads if m.group(1) == "insert"]
    if len(insert_heads) != len(tables):
        return None
    edits = []
    for ordinal, chosen in removals.items():
        if ordinal >= len(insert_heads):
            return None
        table = tables[ordinal]
        m = insert_heads[ordinal]
        region_start = m.start()
        region_end = next(
            (h.start() for h in heads if h.start() > m.start()), len(chunk)
        )
        region = chunk[region_start:region_end]
        if table["form"] == "single":
            if 0 in chosen:
                edits.append((region_start, region_end, ""))
            continue
        if table["form"] != "block":
            continue
        open_m = re.search(r'^insertBlock[ \t]*=[ \t]*"""[ \t]*\n', region, re.M)
        if open_m is None:
            return None
        close_m = re.search(r'^"""', region[open_m.end() :], re.M)
        if close_m is None:
            return None
        body_start = open_m.end()
        body_end = body_start + close_m.start()
        body = region[body_start:body_end]
        if body.splitlines() != table["lines"]:
            return None
        keepends = body.splitlines(keepends=True)
        new_body = "".join(
            line for i, line in enumerate(keepends) if i not in chosen
        )
        if not new_body.strip():
            edits.append((region_start, region_end, ""))
        else:
            edits.append(
                (region_start + body_start, region_start + body_end, new_body)
            )
    edits.sort(key=lambda e: e[0], reverse=True)
    prev_start = len(chunk)
    for s, e, repl in edits:
        if e > prev_start:
            return None
        chunk = chunk[:s] + repl + chunk[e:]
        prev_start = s
    return text[:start] + chunk + text[end:]


def rewrite_refs(path, list_name, pairs):
    """Point-replace references to moved folders inside one pack's span.

    Brief 68 addendum: every record naming the old path follows the replacement
    old->new - removeData/removeContent values, insert lines, insertBlock body
    lines, after/before anchors and replace source/dest. No entry is added or
    removed; insertBlock bodies keep their indentation and every other byte is
    preserved. removeData/removeContent rewrites ride the canonical set_removes
    policy (sorted, deduped, persisted indent). Returns the number of references
    rewritten; 0 leaves the file byte-identical.
    """
    from . import customizations
    from .openmw_cfg import _format_like
    from .toml_writer import _blocks, _find_span, _normalize_whitespace

    p = Path(path)
    if not p.is_file() or not pairs:
        return 0
    text = p.read_text("utf-8", errors="replace")
    doc, err = customizations.read_toml(text)
    if err:
        return 0
    span = _find_span(_blocks(text), list_name)
    if span is None:
        return 0
    _name, start, end = span
    changed = 0

    def map_token(token):
        nonlocal changed
        quote = token[:1] if token[:1] in ('"', "'") else ""
        inner = token[1:-1] if quote and token[-1:] == quote else token
        for old, new in pairs:
            mapped = remap_ref(inner, old, new)
            if mapped is None or mapped == inner:
                continue
            changed += 1
            expanded = os.path.normpath(os.path.expanduser(expand_home(inner)))
            if os.path.isabs(expanded):
                mapped = _format_like(inner, mapped)
            return quote + mapped + quote
        return token

    def map_line(token):
        if token.startswith("data="):
            return "data=" + map_token(token[5:].strip())
        return map_token(token)

    out = []
    sub = None
    in_body = False
    for raw in text[start:end].splitlines(keepends=True):
        body = raw.rstrip("\r\n")
        newline = raw[len(body):]
        stripped = body.strip()
        head = re.match(
            r"^\[\[Customizations\.(insert|replace|append)\]\]$", stripped
        )
        if head:
            sub, in_body = head.group(1), False
            out.append(raw)
            continue
        if stripped.startswith("[["):
            sub, in_body = None, False
            out.append(raw)
            continue
        if sub == "insert" and in_body:
            if stripped.startswith('"""'):
                in_body = False
                out.append(raw)
                continue
            indent = body[: len(body) - len(body.lstrip())]
            out.append(indent + map_line(stripped) + newline)
            continue
        if sub == "insert" and re.match(r'^insertBlock\s*=\s*"""', stripped):
            in_body = True
            out.append(raw)
            continue
        if sub == "insert":
            m = re.match(r"^(\s*(?:insert|after|before)\s*=\s*)(.*)$", body)
            if m:
                out.append(m.group(1) + map_line(m.group(2).strip()) + newline)
                continue
        elif sub == "replace":
            m = re.match(r"^(\s*(?:source|dest)\s*=\s*)(.*)$", body)
            if m:
                out.append(m.group(1) + map_token(m.group(2).strip()) + newline)
                continue
        out.append(raw)
    new_chunk = "".join(out)

    rd, rc, _rg, _rf = customizations.collect_removes(doc, list_name)
    # Managed relocation entries (brief 85) keep their exact plugin names and
    # their marker: a point replacement never remaps them, and write_array
    # would drop the marker, so the emitter re-syncs them after the rewrite.
    from . import relocation

    managed = relocation.managed_names(text, list_name)
    managed_low = {m.lower() for m in managed}
    rc_owner = [v for v in rc if v.lower() not in managed_low]
    new_rd = [map_token(v) for v in rd]
    new_rc = [map_token(v) for v in rc_owner]
    removes_changed = new_rd != rd or new_rc != rc_owner
    if removes_changed:
        new_chunk = write_array(
            new_chunk, "removeData", sorted(set(new_rd), key=str.lower)
        )
        new_chunk = write_array(
            new_chunk, "removeContent", sorted(set(new_rc), key=str.lower)
        )
        new_chunk = relocation.sync(new_chunk, list_name, managed)
    if not changed:
        return 0
    text = text[:start] + new_chunk + text[end:]
    if removes_changed:
        text = _normalize_whitespace(
            text, INDENTS[Settings().toml_preview()["indent"]]
        )
    commit_toml(path, text)
    return changed


def commit_toml(path, new_text):
    """Snapshot the live file byte-faithfully into the ring, then write.

    The snapshot copies raw bytes: an errors="replace" text read would
    silently corrupt invalid UTF-8 (brief 71). The ring keeps the newest 5
    under the app state dir (brief 87). The generated write is text.
    """
    snapshots.capture("customizations", path)
    atomic_write_text(Path(path), new_text)
