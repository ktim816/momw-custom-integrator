"""Pre-flight guard: block a configurator job whose TOML duplicates content.

The configurator subtracts removeContent and applies the insert blocks to the
pack's base content list. An insert naming a plugin still present in the base
(no paired removeContent) yields two identical content= lines, which delta_plugin
and Luminaire reject. This rebuilds that final list with the same simulator the
MergeDialog preview uses and reports exact duplicates with their sources, so the
GUI can block the job before the configurator starts.
"""

import tomllib
from collections import Counter
from pathlib import Path

from . import run_log
from .disabled import read_removed
from .simulation import apply_inserts_to_base


def _is_data_path(item):
    """Data inserts are directories; content inserts are bare plugin file names."""
    return "/" in item or "\\" in item or item.startswith("~") or item.startswith("{{")


def content_inserts(doc, list_name):
    """{(kind, target): [plugin names]} from one pack's insert tables, data skipped."""
    grouped = {}
    for block in doc.get("Customizations") or []:
        if block.get("listName") != list_name:
            continue
        for ins in block.get("insert") or []:
            kind = "after" if "after" in ins else "before"
            target = ins.get(kind)
            if not target:
                continue
            if "insertBlock" in ins:
                items = [x.strip() for x in str(ins["insertBlock"]).splitlines() if x.strip()]
            elif isinstance(ins.get("insert"), str):
                items = [ins["insert"]]
            else:
                continue
            items = [it for it in items if not _is_data_path(it)]
            if items:
                grouped.setdefault((kind, target), []).extend(items)
    return grouped


def duplicate_content(base_content, toml_path, list_name):
    """[(name, [sources])] for exact duplicate content lines after a clean rebuild.

    Empty when the TOML is safe to apply (or cannot be read). Sources name the
    base list and every insert block that contributes the duplicated line.
    """
    path = Path(toml_path) if toml_path else None
    if path is None or not path.is_file():
        return []
    try:
        doc = tomllib.loads(path.read_text("utf-8"))
    except (OSError, tomllib.TOMLDecodeError, ValueError):
        return []
    grouped = content_inserts(doc, list_name)
    removed = read_removed(toml_path, list_name)
    kept = [p for p in base_content if not removed.plugin_hit(p)]
    final = apply_inserts_to_base(kept, grouped)
    # Anchor warnings belong to a sort run's Problems tab, not to this guard;
    # drain so they never leak into the next dry-run.
    run_log.pop_warnings()
    base_set = set(base_content)
    out = []
    for name, count in sorted(Counter(final).items()):
        if count < 2:
            continue
        sources = []
        if name in base_set:
            sources.append("base list")
        for (kind, target), items in grouped.items():
            if name in items:
                sources.append("insert %s %s" % (kind, target))
        out.append((name, sources))
    return out


def data_collisions(plugin_homes, mods_dir):
    """Plugin names homed in two distinct mod folders: a likely unfinished swap.

    Not an OpenMW error (data= priority resolves it), just a hint. Returns
    {name: [folder, ...]} for names whose homes span more than one top-level mod
    directory under mods_dir.
    """
    if not mods_dir:
        return {}
    prefix = mods_dir.rstrip("/") + "/"
    out = {}
    for name, dirs in (plugin_homes or {}).items():
        tops = set()
        for d in dirs:
            if d.startswith(prefix):
                tops.add(d[len(prefix):].split("/", 1)[0])
        if len(tops) > 1:
            out[name] = sorted(tops)
    return out
