"""Cached rule-coverage indexes for one pack model: relative keys, plugin homes,
validation reports. GTK-free; the GUI keeps thin delegates over a Caches instance.
"""

import os
from dataclasses import dataclass, field

from . import baseline, config, rule_migration
from .customizations import insert_tables, read_toml
from .disabled import read_removed


@dataclass
class Caches:
    isdir: dict = field(default_factory=dict)
    rel: tuple | None = None
    rule_index: tuple | None = None
    rule_report: tuple | None = None
    plugin_index: tuple | None = None
    plugin_raw: dict = field(default_factory=dict)


def isdir(path, caches):
    """Cached stat. Toggling a checkbox must not hit the disk again."""
    hit = caches.isdir.get(path)
    if hit is None:
        hit = os.path.isdir(path)
        caches.isdir[path] = hit
    return hit


def _base_key(base_paths, root):
    """Cheap identity of a base-path list: root, count, first and last."""
    return (
        root,
        len(base_paths),
        base_paths[0] if base_paths else "",
        base_paths[-1] if base_paths else "",
    )


def base_rel_keys(base_paths, root, caches):
    key = _base_key(base_paths, root)
    cache = caches.rel
    if cache is not None and cache[0] == key:
        return cache[1]
    pairs = baseline.rel_keys(base_paths, root)
    caches.rel = (key, pairs)
    return pairs


def base_rule_index(base_paths, root, caches):
    """Covering-key index, cached alongside the relative keys."""
    key = _base_key(base_paths, root)
    cache = caches.rule_index
    if cache is not None and cache[0] == key:
        return cache[1]
    index = baseline.rule_index(
        base_paths, root, rel=base_rel_keys(base_paths, root, caches)
    )
    caches.rule_index = (key, index)
    return index


def invalidate(caches):
    # plugin_raw survives: it is rebuilt by plugin_locations, not by invalidate.
    caches.isdir = {}
    caches.rel = None
    caches.rule_index = None
    caches.rule_report = None
    caches.plugin_index = None


def plugin_locations(model, root, caches):
    """lowercase plugin name -> [containing folders], across the whole pack.

    Built lazily on first need and cached: plugins sit at the top level of a
    data directory, so this is one scandir per known path, no recursion.
    """
    m = model
    if not m:
        return {}
    base = m.get("base_paths") or []
    custom = m.get("custom_paths") or []
    key = (
        root,
        len(base),
        len(custom),
        base[0] if base else "",
        base[-1] if base else "",
        custom[0] if custom else "",
        custom[-1] if custom else "",
    )
    cache = caches.plugin_index
    if cache is not None and cache[0] == key:
        return cache[1]
    index = rule_migration.plugin_index(list(base) + list(custom))
    locations = {}
    for name, hits in index.items():
        seen, folders = set(), []
        for _actual, folder in hits:
            if folder not in seen:
                seen.add(folder)
                folders.append(folder)
        locations[name] = folders
    caches.plugin_index = (key, locations)
    caches.plugin_raw = index
    return locations


def rule_report(model, root, caches, force=False):
    """Validation snapshot for both rule lists and the custom data paths."""
    m = model
    if not m:
        return []
    base = m.get("base_paths") or []
    custom = m.get("custom_paths") or []
    doc, _err = read_toml()
    inserts = insert_tables(doc, m.get("name"))
    base_content = _base_content(m.get("name"))
    key = (
        root,
        len(base),
        len(custom),
        tuple(m["disk_remove_data"]),
        tuple(m["disk_remove_content"]),
        tuple(base_content),
        tuple(
            (t["form"], t["kind"], t["anchor"], tuple(t["lines"]))
            for t in inserts
        ),
    )
    cache = caches.rule_report
    if not force and cache is not None and cache[0] == key:
        return cache[1]
    walks = {}
    report = rule_migration.analyze(
        m["disk_remove_data"], base, root, walk_cache=walks
    )
    plugin_locations(model, root, caches)
    index = caches.plugin_raw or {}
    report += rule_migration.analyze_content(m["disk_remove_content"], index)
    report += rule_migration.analyze_paths(
        custom, walk_cache=walks, custom_cache=m.get("custom_cache")
    )
    if base:
        report += rule_migration.analyze_inserts(
            inserts,
            index,
            base_content=base_content,
            removed=read_removed(config.TOML_PATH, m.get("name")),
        )
        report += rule_migration.analyze_base(
            base, root, m["disk_remove_data"], walk_cache=walks,
            applied=m.get("base_remap"), base_cache=m.get("base_cache"),
        )
    caches.rule_report = (key, report)
    return report


def _base_content(pack):
    """The clean content snapshot of the pack; [] without a baseline.

    No baseline means the duplicate class is UNKNOWN, never guessed: the
    preflight blocks Rebuild on a missing baseline the same way (brief 23).
    """
    if not pack:
        return []
    snap = baseline.load(pack)
    return list(snap.get("content") or []) if snap else []
