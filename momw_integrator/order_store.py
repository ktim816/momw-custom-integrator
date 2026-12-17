"""Per-pack mlox rule-file order, stored as sections in the shared order yml.

The MOMW seed entries (for_mod / file_name ...) stay untouched at the top of
plugin-order.yml / data-path-order.yml. The managed per-pack order lives in a
delimited block appended after them, so the seed parser (which only reads
"- for_mod:" entries) ignores it and no order_dir/<pack>/ dirs or duplicate
yml files are ever created. Reads create nothing; writes replace only the
managed block and never overwrite the seed or an absent file's other packs.
"""

from pathlib import Path

from .atomic import atomic_write_text

BEGIN = "# BEGIN pack_rule_order (managed by momw-integrator)"
END = "# END pack_rule_order"
# Reserved pseudo-pack holding the shared base/user order (not a real pack).
SHARED_KEY = "@shared"


def read_all(path):
    """Return {pack: [file names]} from the managed block, or {} if absent."""
    path = Path(path)
    if not path.is_file():
        return {}
    sections = {}
    pack = None
    inside = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if line == BEGIN:
            inside = True
            continue
        if line == END:
            break
        if not inside:
            continue
        stripped = line.strip()
        if stripped.startswith("- "):
            if pack is not None:
                sections[pack].append(stripped[2:].strip())
        elif stripped.endswith(":") and line.startswith("  "):
            pack = stripped[:-1].strip()
            sections.setdefault(pack, [])
    return sections


def read_pack_order(path, pack):
    if not pack:
        return []
    return read_all(path).get(pack, [])


def write_all(path, sections):
    """Replace only the managed block; keep seed entries and other text."""
    path = Path(path)
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    lines = text.splitlines()
    out = []
    inside = False
    for line in lines:
        if line == BEGIN:
            inside = True
            continue
        if line == END:
            inside = False
            continue
        if not inside:
            out.append(line)
    while out and not out[-1].strip():
        out.pop()
    block = [BEGIN, "pack_rule_order:"]
    for pack in sorted(sections):
        block.append("  %s:" % pack)
        for name in sections[pack]:
            block.append("    - %s" % name)
    block.append(END)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, "\n".join(out + block) + "\n")


def write_pack_order(path, pack, names):
    if not pack:
        return
    sections = read_all(path)
    sections[pack] = list(names)
    write_all(path, sections)
