"""Generate the insert section of momw-customizations.toml."""

import re

from .config import TOML_PATH

AUTO_MARKER = "# --- AUTO-GENERATED INSERTS ---"
UNRESOLVED_MARKER = "# --- UNRESOLVED INSERTS (MANUAL REVIEW REQUIRED) ---"


def format_insert_block(items, kind, target):
    if len(items) == 1:
        return (
            f'[[Customizations.insert]]\ninsert = "{items[0]}"\n{kind} = "{target}"\n'
        )
    body = "\n".join(items)
    return (
        f'[[Customizations.insert]]\ninsertBlock = """\n{body}\n"""\n'
        f'{kind} = "{target}"\n'
    )


def _blocks(text):
    """(listName, start, end) for every top-level [[Customizations]] span.

    Sub-tables belong to the heading above them, so a span runs to the next plain
    heading. Editing outside the active span would rewrite another pack's rules.
    """
    heads = [m.start() for m in
             re.finditer(r"^\[\[Customizations\]\][ \t]*$", text, re.M)]
    out = []
    for i, start in enumerate(heads):
        end = heads[i + 1] if i + 1 < len(heads) else len(text)
        found = re.search(r'^\s*listName\s*=\s*["\']([^"\']+)["\']',
                          text[start:end], re.M)
        out.append((found.group(1) if found else None, start, end))
    return out


def _pick_span(blocks, list_name):
    if list_name:
        hit = next((b for b in blocks if b[0] == list_name), None)
        if hit is not None:
            return hit
    return blocks[0] if blocks else None


def _strip_chunk(chunk):
    chunk = re.sub(r"\[\[Customizations\.insert\]\][\s\S]*?(?=\[\[|$)", "", chunk)
    chunk = re.sub(r"# --- AUTO-GENERATED INSERTS ---[\s\S]*?$", "", chunk)
    chunk = re.sub(
        r"# --- UNRESOLVED INSERTS \(MANUAL REVIEW REQUIRED\) ---[\s\S]*?$", "", chunk)
    return chunk.rstrip() + "\n"


def strip_inserts(text, list_name=None):
    """Remove generated insert blocks from one pack's span only.

    The whole-file version deleted every pack's inserts and re-appended only the
    active one's at the tail, where they bound to whichever list came last.
    """
    blocks = _blocks(text)
    span = _pick_span(blocks, list_name)
    if span is None:
        return _strip_chunk(text).strip()
    _name, start, end = span
    return (text[:start] + _strip_chunk(text[start:end]) + text[end:]).strip()


def _merge_chunk(chunk, key, values):
    if not values:
        return chunk
    head = re.search(r"^\s*" + key + r"\s*=\s*\[", chunk, re.M)
    if head:
        close = chunk.find("]", head.end())
        if close == -1:
            return chunk
        body = chunk[head.end():close]
        existing = {v.strip().strip('"') for v in body.split(",") if v.strip()}
        add = [v for v in values if v not in existing]
        if not add:
            return chunk
        extra = "".join('  "%s",\n' % v for v in add)
        if body.strip() and not body.rstrip().endswith(","):
            extra = ",\n" + extra
        return chunk[:close] + extra + chunk[close:]
    name = re.search(r"^\s*listName\s*=.*$", chunk, re.M)
    if not name:
        return chunk
    block = "\n" + key + " = [\n" + "".join('  "%s",\n' % v for v in values) + "]\n"
    return chunk[:name.end()] + block + chunk[name.end():]


def _merge_removals(text, key, values, list_name=None):
    """Merge generated removals into one pack's array, leaving other packs alone.

    Searching the whole text always found the first array, so rules staged for a
    second pack were written into the first one.
    """
    span = _pick_span(_blocks(text), list_name)
    if span is None:
        return _merge_chunk(text, key, values)
    _name, start, end = span
    return text[:start] + _merge_chunk(text[start:end], key, values) + text[end:]


def _infer_list(grouped_data, grouped_plugins, blocks):
    """Pick the pack the generated inserts belong to.

    run() does not pass a pack name, and defaulting to the first block would write
    one pack's inserts into another once a second list exists. Insert values carry
    absolute paths, so the pack folder in them identifies the target.
    """
    names = [b[0] for b in blocks if b[0]]
    if len(names) <= 1:
        return names[0] if names else None
    scores = {n: 0 for n in names}
    for items in list(grouped_data.values()) + list(grouped_plugins.values()):
        for item in items:
            text = str(item).replace("\\", "/")
            for n in names:
                if "/" + n + "/" in text:
                    scores[n] += 1
    best = max(names, key=lambda n: scores[n])
    return best if scores[best] else names[0]


def build_toml(
    grouped_data, grouped_plugins, unresolved, remove_data=(), remove_content=(),
    list_name=None
):
    """Rewrite one pack's insert section; every other pack's text is untouched.

    Hard [NearEnd] base entries cannot be moved by an insert block, so they are
    removed and written back at the tail. Those removals merge into that pack's
    existing arrays; everything the user wrote stays.
    """
    if TOML_PATH.exists():
        with open(TOML_PATH, "r", encoding="utf-8") as f:
            text = f.read()
    else:
        text = ""

    blocks = _blocks(text)
    if not list_name:
        list_name = _infer_list(grouped_data, grouped_plugins, blocks)
    span = next((b for b in blocks if b[0] == list_name), None) if list_name else None
    if span is None and not list_name:
        span = _pick_span(blocks, None)

    if span is None:
        prefix = text.rstrip() + "\n\n" if text.strip() else ""
        text = prefix
        start = end = len(prefix)
        chunk = '[[Customizations]]\nlistName = "%s"\n' % (
            list_name or "expanded-vanilla")
    else:
        _name, start, end = span
        chunk = _strip_chunk(text[start:end])

    chunk = _merge_chunk(chunk, "removeData", list(remove_data))
    chunk = _merge_chunk(chunk, "removeContent", list(remove_content))
    chunk = chunk.rstrip() + "\n\n" + AUTO_MARKER + "\n"
    for (kind, anchor), items in grouped_data.items():
        chunk += format_insert_block(items, kind, anchor) + "\n"
    for (kind, anchor), items in grouped_plugins.items():
        chunk += format_insert_block(items, kind, anchor) + "\n"
    if unresolved:
        chunk += "\n" + UNRESOLVED_MARKER + "\n"
        for block in unresolved:
            for line in block.strip().split("\n"):
                chunk += f"# {line}\n"
    return text[:start] + chunk + text[end:]
