"""Edit remove* arrays in momw-customizations.toml, preserving everything else."""

import re
from pathlib import Path

from .atomic import atomic_write_text
from .settings import Settings
from .syntax_schemes import INDENTS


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


def set_removes(path, remove_data, remove_content, list_name):
    """Rewrite removeData / removeContent in one pack's span only.

    list_name is mandatory: the matching [[Customizations]] span is edited, or
    appended when absent. An unnamed write used to fall back to the first block
    (or to bare arrays over the whole text), guessing a pack the caller never
    chose; it is refused instead.

    Brief 66: the result is normalized with the PERSISTED indent select, the
    same file-wide whitespace policy build_toml applies, so direct writes and
    the preview stop diverging on indent.
    """
    from .toml_writer import _blocks, _find_span, _normalize_whitespace

    if not list_name:
        raise ValueError("set_removes needs a pack name; refusing to guess a block")
    p = Path(path)
    text = p.read_text("utf-8", errors="replace") if p.is_file() else ""
    data = sorted(set(remove_data), key=str.lower)
    content = sorted(set(remove_content), key=str.lower)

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


def commit_toml(path, new_text):
    """Back up the live file, then write the generated content."""
    p = Path(path)
    if p.is_file():
        atomic_write_text(
            Path(str(p) + ".bak"), p.read_text("utf-8", errors="replace")
        )
    atomic_write_text(p, new_text)
