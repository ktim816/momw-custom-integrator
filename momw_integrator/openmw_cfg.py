"""Read data= and content= entries from openmw.cfg, preserving order."""

from pathlib import Path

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
