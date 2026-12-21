"""Read data= and content= entries from openmw.cfg, preserving order."""

import os
from pathlib import Path

from .atomic import atomic_write_text
from .snapshots import capture
from .text import expand_home, unquote


def read_cfg(path):
    """Return (data_paths, content_names). Read-only, never modifies the file."""
    data, content = [], []
    p = Path(path)
    if not p.is_file():
        return data, content
    for raw in p.read_text("utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line.startswith("data="):
            data.append(expand_home(unquote(line[5:])))
        elif line.startswith("content="):
            content.append(unquote(line[8:]))
    return data, content


def _format_like(old_value, new):
    """Render new in the quoting and ~ style of the data= value it replaces."""
    quote = old_value[:1] if old_value[:1] in ('"', "'") else ""
    raw = unquote(old_value)
    disp = os.path.normpath(new)
    if raw.startswith("~"):
        home = str(Path.home())
        if disp.startswith(home + os.sep):
            disp = "~" + disp[len(home):]
    return quote + disp + quote if quote else disp


def replace_data(path, old, new):
    """Point-edit the data= line naming old to new, in place (brief 56).

    Matches the expanded, unquoted path; every other byte of the file is
    preserved. The replacement keeps the replaced line's quoting and ~ style.
    Returns the number of data lines rewritten. Together with the baseline
    point edit this IS the durable record (brief 68): no NEW TOML rule is
    created; existing TOML references follow the move (toml_edit.rewrite_refs).
    """
    p = Path(path)
    if not p.is_file():
        return 0

    def _abs(value):
        return os.path.normpath(os.path.expanduser(expand_home(value)))

    target = _abs(old)
    lines = p.read_text("utf-8", errors="replace").splitlines(keepends=True)
    changed = 0
    for i, raw in enumerate(lines):
        body = raw.rstrip("\r\n")
        newline = raw[len(body):]
        stripped = body.lstrip()
        if not stripped.startswith("data="):
            continue
        indent = body[: len(body) - len(stripped)]
        value = stripped[5:].strip()
        if _abs(unquote(value)) != target:
            continue
        lines[i] = indent + "data=" + _format_like(value, new) + newline
        changed += 1
    if changed:
        capture("cfg", p)
        atomic_write_text(p, "".join(lines))
    return changed
