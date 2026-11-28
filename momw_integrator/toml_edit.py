"""Edit remove* arrays in momw-customizations.toml, preserving everything else."""

import re
from pathlib import Path


def toml_str(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_array(text, key, values):
    body = key + " = [\n" + "".join(f"    {toml_str(v)},\n" for v in values) + "]"
    for pattern in (
        rf"^{key}\s*=\s*\[[\s\S]*?^\]",
        rf"^{key}\s*=\s*\[[\s\S]*?\]",
    ):
        rx = re.compile(pattern, re.MULTILINE)
        if rx.search(text):
            return rx.sub(lambda _m: body, text, count=1)
    m = re.search(r"^listName\s*=.*$", text, re.MULTILINE)
    if m:
        return text[: m.end()] + "\n\n" + body + text[m.end() :]
    return body + "\n\n" + text


def set_removes(path, remove_data, remove_content, list_name=None):
    """Rewrite removeData / removeContent in one pack's span only.

    Searching the whole text always edited the first block, so changes staged for
    a second pack landed in the first one. With list_name the matching
    [[Customizations]] span is edited (or appended when absent); without it the
    first block is edited, preserving legacy single-pack behaviour.
    """
    from .toml_writer import _blocks

    p = Path(path)
    text = p.read_text("utf-8", errors="replace") if p.is_file() else ""
    data = sorted(set(remove_data), key=str.lower)
    content = sorted(set(remove_content), key=str.lower)

    blocks = _blocks(text)
    span = next((b for b in blocks if b[0] == list_name), None) if list_name else None
    if span is None and not list_name:
        span = blocks[0] if blocks else None

    if span is not None:
        _name, start, end = span
        chunk = write_array(text[start:end], "removeData", data)
        chunk = write_array(chunk, "removeContent", content)
        text = text[:start] + chunk + text[end:]
    elif list_name:
        prefix = text.rstrip() + "\n\n" if text.strip() else ""
        chunk = '[[Customizations]]\nlistName = "%s"\n' % list_name
        chunk = write_array(chunk, "removeData", data)
        chunk = write_array(chunk, "removeContent", content)
        text = prefix + chunk
    else:
        text = write_array(text, "removeData", data)
        text = write_array(text, "removeContent", content)
    p.write_text(text, "utf-8")
    return text


def commit_toml(path, new_text):
    """Back up the live file, then write the generated content."""
    p = Path(path)
    if p.is_file():
        Path(str(p) + ".bak").write_text(
            p.read_text("utf-8", errors="replace"), "utf-8"
        )
    p.write_text(new_text, "utf-8")
