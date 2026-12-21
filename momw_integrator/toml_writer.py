"""Generate the insert section of momw-customizations.toml."""

import re

from . import markers
from .config import TOML_PATH
from .toml_edit import toml_str


def format_insert_block(items, kind, target):
    if len(items) == 1:
        return (
            f'[[Customizations.insert]]\ninsert = {toml_str(items[0])}\n'
            f'{kind} = {toml_str(target)}\n'
        )
    for path in items:
        if '"""' in path:
            raise ValueError(
                f"insertBlock body cannot carry triple quotes: {path}")
    body = "\n".join(items)
    return (
        f'[[Customizations.insert]]\ninsertBlock = """\n{body}\n"""\n'
        f'{kind} = {toml_str(target)}\n'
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


def _strip_insert_tables(chunk):
    # Line-anchored lookahead: a "[[" inside a quoted path must not end the
    # strip mid-body; \Z, not $, so re.M does not stop at every line end.
    # A momw marker line also stops the strip: owner content after an end
    # marker must survive the regeneration (owner 12-21, start/end regions).
    return re.sub(
        r"\[\[Customizations\.insert\]\][\s\S]*?(?=^\[\[|^# momw:|\Z)",
        "", chunk, flags=re.M)


def _inserts_section(grouped_data, grouped_plugins):
    """The app-owned insert region, begin/end markers included."""
    blocks = [format_insert_block(items, kind, anchor)
              for (kind, anchor), items in grouped_data.items()]
    blocks += [format_insert_block(items, kind, anchor)
               for (kind, anchor), items in grouped_plugins.items()]
    # Owner 12-13: a blank line separates every insert block from the next.
    body = "".join("\n" + b.rstrip("\n") + "\n" for b in blocks)
    return markers.BEGIN_INSERTS + "\n" + body + markers.END_INSERTS + "\n"


def _find_span(blocks, list_name):
    hits = [b for b in blocks if b[0] == list_name]
    if len(hits) > 1:
        raise ValueError(
            f"duplicate [[Customizations]] blocks for {list_name}")
    return hits[0] if hits else None


_ARRAY_OPEN = re.compile(r"^[A-Za-z0-9_.-]+\s*=\s*\[")


def _normalize_whitespace(text, indent):
    """File-wide whitespace pass: array-item indent and heading separation.

    Owner decision (12-08, lifts the pack-scope invariant for whitespace only):
    the indent select formats the WHOLE file like an editor would - every
    pack's array items, double- or single-quoted. Values, quotes and block
    structure stay untouched; insertBlock bodies are skipped because there
    whitespace would become part of the paths.

    Owner 12-18: every [[...]] heading is preceded by exactly one blank line,
    file-wide (inserted when missing, collapsed when doubled). The 12-13 fix
    separated only the active pack's boundaries, so a stuck heading between
    two preserved packs survived it.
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
        if stripped.startswith("[["):
            while out and not out[-1].strip():
                out.pop()
            if out:
                out.append("")
        if in_array:
            if stripped.startswith("]") or stripped.endswith("]"):
                in_array = False
            elif stripped.startswith(('"', "'")):
                line = indent + stripped
        elif _ARRAY_OPEN.match(stripped) and not stripped.endswith("]"):
            in_array = True
        out.append(line)
    return "\n".join(out)


def build_toml(
    grouped_data, grouped_plugins,
    *, list_name, indent="  ", text=None, relocate=None
):
    """Rewrite one pack's insert section; every other pack's text is untouched.

    removeData/removeContent are the owner's disables: the generator never
    writes them and never re-inserts what they name (owner 12-16). Brief 85
    narrows this for MANAGED relocation entries: relocate, when given, is the
    ordered effective generated set the relocation emitter syncs into managed
    removeContent entries plus one appendBlock; None preserves whatever
    managed entries the text already carries.

    list_name is mandatory: an unnamed write used to guess the first block.
    indent is the whitespace of every multi-line array item in the WHOLE file
    (brief 43 WYSIWYG preview; owner 12-08 lifted the pack-scope invariant for
    whitespace-only normalization). Content edits stay inside the active span;
    insertBlock bodies are never indented: there the whitespace would become
    part of paths. A blank line before every [[...]] heading is likewise
    normalized file-wide (owner 12-18), not only at the active pack's edges.

    text, when given, is the caller's already-read raw TOML (one read per run,
    brief 09); without it the file is read here.
    """
    from . import relocation

    if not list_name:
        raise ValueError("build_toml needs a pack name; refusing to guess a block")
    if text is None:
        if TOML_PATH.exists():
            with open(TOML_PATH, "r", encoding="utf-8") as f:
                text = f.read()
        else:
            text = ""

    blocks = _blocks(text)
    span = _find_span(blocks, list_name)
    section = _inserts_section(grouped_data, grouped_plugins)

    if span is None:
        prefix = text.rstrip() + "\n\n" if text.strip() else ""
        text = prefix
        start = end = len(prefix)
        chunk = '[[Customizations]]\nlistName = "%s"\n\n' % list_name + section
    else:
        _name, start, end = span
        chunk = _strip_insert_tables(text[start:end])
        rspan = markers.region_span(
            chunk, markers.BEGIN_INSERTS, markers.END_INSERTS)
        if rspan is not None:
            # Replace strictly between the markers: owner content after the
            # end marker survives, and the section keeps its position.
            chunk = chunk[:rspan[0]] + section + chunk[rspan[1]:]
        else:
            # Legacy single marker: everything after it was app-owned to the
            # end of the span. Upgrade to the pair on this write.
            chunk = re.sub(
                re.escape(markers.LEGACY_INSERTS) + r"[\s\S]*?\Z", "", chunk)
            chunk = re.sub(
                re.escape(markers.LEGACY_UNRESOLVED) + r"[\s\S]*?\Z", "", chunk)
            chunk = chunk.rstrip() + "\n\n" + section
    # Owner 12-13: also separate the PREVIOUS pack's last insert block from this
    # pack's heading. That boundary lives in the preserved prefix text[:start],
    # which the active-span rewrite otherwise leaves stuck ("слиплись").
    head = text[:start]
    if head.strip():
        head = head.rstrip() + "\n\n"
    merged = head + chunk + text[end:]
    names = (relocation.managed_names(merged, list_name)
             if relocate is None else list(relocate))
    merged = relocation.sync(merged, list_name, names)
    return _normalize_whitespace(merged, indent)
