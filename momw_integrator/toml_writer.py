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


def _strip_chunk(chunk):
    chunk = re.sub(r"\[\[Customizations\.insert\]\][\s\S]*?(?=\[\[|$)", "", chunk)
    chunk = re.sub(r"# --- AUTO-GENERATED INSERTS ---[\s\S]*?$", "", chunk)
    chunk = re.sub(
        r"# --- UNRESOLVED INSERTS \(MANUAL REVIEW REQUIRED\) ---[\s\S]*?$", "", chunk)
    return chunk.rstrip() + "\n"


def _merge_chunk(chunk, key, values):
    if not values:
        return chunk
    head = re.search(r"^\s*" + key + r"\s*=\s*\[", chunk, re.M)
    if head:
        close = chunk.find("]", head.end())
        if close == -1:
            return chunk
        body = chunk[head.end():close]
        existing = {v.strip().strip('"\'') for v in body.split(",") if v.strip()}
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


_ARRAY_OPEN = re.compile(r"^[A-Za-z0-9_.-]+\s*=\s*\[")


def _reindent_arrays(text, indent):
    """Normalize every multi-line array item's leading whitespace to indent.

    Owner decision (12-08, lifts the pack-scope invariant for whitespace only):
    the indent select formats the WHOLE file like an editor would - every
    pack's array items, double- or single-quoted. Values, quotes and block
    structure stay untouched; insertBlock bodies are skipped because there
    whitespace would become part of the paths.
    """
    out = []
    in_array = False
    in_block = False
    for line in text.split("\n"):
        stripped = line.strip()
        if in_block:
            if '"""' in stripped:
                in_block = False
            out.append(line)
            continue
        if stripped.count('"""') == 1:
            in_block = True
            out.append(line)
            continue
        if in_array:
            if stripped.startswith("]"):
                in_array = False
            elif stripped.startswith(('"', "'")):
                line = indent + stripped
        elif _ARRAY_OPEN.match(stripped) and not stripped.endswith("]"):
            in_array = True
        out.append(line)
    return "\n".join(out)


def build_toml(
    grouped_data, grouped_plugins, unresolved, remove_data=(), remove_content=(),
    *, list_name, indent="  "
):
    """Rewrite one pack's insert section; every other pack's text is untouched.

    Hard [NearEnd] base entries cannot be moved by an insert block, so they are
    removed and written back at the tail. Those removals merge into that pack's
    existing arrays; everything the user wrote stays.

    list_name is mandatory: an unnamed write used to guess the first block.
    indent is the whitespace of every multi-line array item in the WHOLE file
    (brief 43 WYSIWYG preview; owner 12-08 lifted the pack-scope invariant for
    whitespace-only normalization). Content edits stay inside the active span;
    insertBlock bodies are never indented: there the whitespace would become
    part of paths.
    """
    if not list_name:
        raise ValueError("build_toml needs a pack name; refusing to guess a block")
    if TOML_PATH.exists():
        with open(TOML_PATH, "r", encoding="utf-8") as f:
            text = f.read()
    else:
        text = ""

    blocks = _blocks(text)
    span = next((b for b in blocks if b[0] == list_name), None)

    if span is None:
        prefix = text.rstrip() + "\n\n" if text.strip() else ""
        text = prefix
        start = end = len(prefix)
        chunk = '[[Customizations]]\nlistName = "%s"\n' % list_name
    else:
        _name, start, end = span
        chunk = _strip_chunk(text[start:end])

    chunk = _merge_chunk(chunk, "removeData", list(remove_data))
    chunk = _merge_chunk(chunk, "removeContent", list(remove_content))
    chunk = chunk.rstrip() + "\n\n" + AUTO_MARKER + "\n"
    blocks = [format_insert_block(items, kind, anchor)
              for (kind, anchor), items in grouped_data.items()]
    blocks += [format_insert_block(items, kind, anchor)
               for (kind, anchor), items in grouped_plugins.items()]
    # Owner 12-13: a blank line separates every insert block from the next and
    # the insert section from the following pack heading - blocks must not run
    # together ("слиплись").
    for block in blocks:
        chunk += "\n" + block.rstrip("\n") + "\n"
    if unresolved:
        chunk += "\n" + UNRESOLVED_MARKER + "\n"
        for block in unresolved:
            for line in block.strip().split("\n"):
                chunk += f"# {line}\n"
    chunk = chunk.rstrip() + "\n\n"
    # Owner 12-13: also separate the PREVIOUS pack's last insert block from this
    # pack's heading. That boundary lives in the preserved prefix text[:start],
    # which the active-span rewrite otherwise leaves stuck ("слиплись").
    head = text[:start]
    if head.strip():
        head = head.rstrip() + "\n\n"
    return _reindent_arrays(head + chunk + text[end:], indent)
