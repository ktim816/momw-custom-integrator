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


def set_removes(path, remove_data, remove_content, list_name):
    """Rewrite removeData / removeContent in one pack's span only.

    list_name is mandatory: the matching [[Customizations]] span is edited, or
    appended when absent. An unnamed write used to fall back to the first block
    (or to bare arrays over the whole text), guessing a pack the caller never
    chose; it is refused instead.
    """
    from .toml_writer import _blocks

    if not list_name:
        raise ValueError("set_removes needs a pack name; refusing to guess a block")
    p = Path(path)
    text = p.read_text("utf-8", errors="replace") if p.is_file() else ""
    data = sorted(set(remove_data), key=str.lower)
    content = sorted(set(remove_content), key=str.lower)

    blocks = _blocks(text)
    span = next((b for b in blocks if b[0] == list_name), None)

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
    commit_toml(path, text)
    return text


def commit_toml(path, new_text):
    """Back up the live file, then write the generated content."""
    p = Path(path)
    if p.is_file():
        Path(str(p) + ".bak").write_text(
            p.read_text("utf-8", errors="replace"), "utf-8"
        )
    p.write_text(new_text, "utf-8")
