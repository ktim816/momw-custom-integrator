"""Single entry point used by both the CLI and the GUI.

Base lists come from openmw.cfg, custom lists from scanning custom/ and
custom/umo/ plus the persisted enable/disable state. No filters/*.txt is read.

[NearEnd] for data paths is enforced twice: sort_data_paths puts those paths at
the tail, and the grouping stage pins them after the LAST base element so the
generated insert block cannot drift back into the middle of the load order.
A base path listed in [NearEnd] cannot be moved by insert blocks at all - it is
reported in stats instead of being silently ignored.
"""

import os
from collections import defaultdict
from dataclasses import dataclass, field

from . import baseline as baseline_store
from . import discovery, model, rule_paths
from .anchors import get_anchor
from .config import OPENMW_CFG_PATH
from .custom_scan import scan_incremental
from .customizations import (
    apply_replacements,
    customizations,
    load_replace_map,
    read_toml,
)
from .mlox_rules import (
    expand_data_near_end,
    expand_data_rule_blocks,
    parse_data_path_order_blocks,
    parse_mlox_rules,
    resolve_pattern,
)
from .openmw_cfg import read_cfg
from .seed_yaml import parse_data_rules_yaml, parse_plugin_order_yml, plugin_index
from .settings import Settings
from .simulation import apply_inserts_to_base
from .sort_data import build_data_before_anchors, sort_data_paths
from .sort_plugins import sort_plugins
from .state import CustomState
from .toml_writer import build_toml


@dataclass
class SortResult:
    grouped_data: dict = field(default_factory=dict)
    grouped_plugins: dict = field(default_factory=dict)
    unresolved: list = field(default_factory=list)
    toml: str = ""
    sorted_data: list = field(default_factory=list)
    sorted_plugins: list = field(default_factory=list)
    base_data_raw: list = field(default_factory=list)
    base_plugins: list = field(default_factory=list)
    sim_data: list = field(default_factory=list)
    sim_plugins: list = field(default_factory=list)
    data_forced: dict = field(default_factory=dict)
    plugin_forced: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    data_hard: set = field(default_factory=set)
    plugin_hard: set = field(default_factory=set)
    # Generator inputs carried for the WYSIWYG preview (brief 43): the TOML tab
    # regenerates result.toml with the selected indent through the SAME
    # build_toml call, so it needs exactly what the first call received.
    remove_data: list = field(default_factory=list)
    remove_content: list = field(default_factory=list)
    list_name: str = ""


def active_pack(cfg_data):
    """Return (pack_name, mods_dir, pack_root) for the list being customized."""
    settings = Settings()
    name = ""
    doc, _err = read_toml()
    for c in customizations(doc):
        if c.get("listName"):
            name = c["listName"]
            break
    if not name:
        name = settings["active_list"] or ""
    mods_dir = settings["mods_dir"] or str(discovery.guess_mwmods(cfg_data) or "")
    root = os.path.join(mods_dir, name) if mods_dir else ""
    return name, mods_dir, root


def collect_lists(state=None, progress=None):
    """Base skeleton from the baseline snapshot; custom lists from an
    incremental scan plus the persisted enable/disable state."""
    cfg_data, cfg_content = read_cfg(OPENMW_CFG_PATH)
    name, mods_dir, root = active_pack(cfg_data)
    # Resolve the base by the SELECTED list - the same source the writer uses for
    # list_name. The first TOML block's pack must not leak into another's sort.
    name = target_list() or name
    root = os.path.join(mods_dir, name) if mods_dir else root
    state = state if state is not None else CustomState()
    state.set_active_pack(name)

    if mods_dir:

        def report(done, total):
            if progress:
                progress(
                    0.05 + 0.30 * (done / max(1, total)),
                    "Checking custom mods %d/%d" % (done, total),
                )

        paths, plugins, _homes, cache, _changed, _total = scan_incremental(
            mods_dir, state.cache, report
        )
        state.cache = cache
        for p in paths:
            state.ensure(True, p)
        for n in plugins:
            state.ensure(False, n)
        state.prune_paths(set(paths))
    state.flush()

    packs = discovery.packs_from_catalog(mods_dir, Settings().custom_packs())
    root, _snap, base_paths, base_content = model.base_paths_for(
        packs, mods_dir, name, cfg_data, cfg_content
    )

    mods_prefix = (mods_dir + os.sep) if mods_dir else None
    pack_prefix = (root + os.sep) if root else None
    # Only common user dirs (custom/) are custom; another pack's paths in the cfg
    # are foreign data, not custom mods of the selected list.
    pack_names = {m.name for m in packs if m.installed}
    # The active pack's own root on disk is never custom, even when the site
    # catalog cache is empty and the pack is absent from packs.
    if root and os.path.isdir(root):
        pack_names.add(name)
    cfg_custom = [
        p
        for p in cfg_data
        if mods_prefix
        and p.startswith(mods_prefix)
        and p[len(mods_prefix):].split(os.sep)[0] not in pack_names
    ]
    custom_paths = sorted(set(cfg_custom) | state.all(True))
    custom_paths = [p for p in custom_paths if state.enabled(True, p)]

    custom_names = {n.lower() for n in state.all(False)}
    base_plugins = [n for n in base_content if n.lower() not in custom_names]
    custom_plugins = sorted(
        {n for n in cfg_content if n.lower() in custom_names} | state.all(False)
    )
    custom_plugins = [n for n in custom_plugins if state.enabled(False, n)]

    # base_content is the clean snapshot before the custom-name reclassification
    # above; the configurator still loads every name in it, so an insert naming
    # one of them duplicates it unless a removeContent cancels the base entry.
    return base_plugins, base_paths, custom_plugins, custom_paths, base_content


def target_list():
    """The list the app intends to configure, from the persisted selection.

    active_pack() describes whichever pack the current cfg happens to contain. The
    configurator is invoked for the selected list, so the TOML block must be that
    list's, otherwise a switch writes one pack's rules into another's block.
    """
    import json
    from pathlib import Path

    from .config import STATE_FILE

    path = Path(STATE_FILE).parent / "settings.json"
    try:
        return json.loads(path.read_text("utf-8")).get("active_list") or ""
    except (OSError, ValueError):
        return ""


def run(progress=None, state=None):
    """Load lists and rules, sort, group inserts, build TOML, simulate."""

    def report(fraction, label):
        if progress:
            progress(fraction, label)

    report(0.03, "Reading lists")
    # Same single source as the writer: the selected list, cfg fallback only.
    _cfg_data, _cfg_content = read_cfg(OPENMW_CFG_PATH)
    rule_pack = target_list() or active_pack(_cfg_data)[0]
    replace_map = load_replace_map(rule_pack)
    (base_plugins_list, base_data_raw, custom_plugins_list, custom_data_list,
     base_content_raw) = collect_lists(state=state, progress=progress)
    return simulate_order(
        rule_pack, replace_map, base_plugins_list, base_data_raw,
        custom_plugins_list, custom_data_list, base_content_raw,
        progress=progress,
    )


def hard_nearend(rule_pack, all_data, all_plugins):
    """The generator's hard [NearEnd] source, shared with the MOVED labeling.

    Hard [NearEnd] comes from every individual per-pack mlox file (my_rules and
    the pack's other rules) and from mlox_*.d.txt. In mlox_base.txt /
    mlox_user.txt the rule merely biases an entry toward the end ("move this
    plugin closer to the end, where possible"), so those files never trigger
    the relocation. Returns (data_near_end, plugin_hard_order, standard_ne,
    my_ne, data_patterns).
    """
    _order_blocks, standard_ne, my_ne = parse_mlox_rules(
        rule_paths.plugin_rule_files(pack=rule_pack)
    )
    data_patterns, near_end_patterns = [], []
    for file in rule_paths.data_path_rule_files(pack=rule_pack):
        blocks, near = parse_data_path_order_blocks(file)
        data_patterns.extend(blocks)
        near_end_patterns.extend(near)
    data_near_end = expand_data_near_end(near_end_patterns, all_data)
    plugin_hard_order = []
    for pattern in my_ne:
        for name in resolve_pattern(pattern, all_plugins):
            if name not in plugin_hard_order:
                plugin_hard_order.append(name)
    return data_near_end, plugin_hard_order, standard_ne, my_ne, data_patterns


def absent_predicates(data_hard, plugin_hard_lower, removed, pack_root):
    """Presence filters for anchors: what inserts will no longer find in place.

    Entries listed in removeData/removeContent are part of the clean snapshot,
    so they sit in base_*_set, yet they are gone when inserts are applied.
    Anchors must be filtered by presence as well as by uniqueness; base_*_set
    itself stays complete so the walk still knows where the vanished entries
    were and can pick the closest surviving neighbour.
    """

    def data_absent(entry):
        # A hard [NearEnd] entry is removed and written back at the tail, so it is
        # gone before inserts run - exactly like a removeData entry. Anything
        # anchored to it must move to the nearest surviving neighbour.
        if entry in data_hard:
            return True
        if not removed:
            return False
        if removed.data_hit(entry):
            return True
        # removeData rules are pack-relative fragments while sorted entries are
        # absolute; relativize against the pack root so the fragment matches.
        if pack_root:
            rel = os.path.relpath(entry, pack_root)
            if not rel.startswith(".."):
                return removed.data_hit(rel)
        return False

    def plugin_absent(entry):
        if entry.lower() in plugin_hard_lower:
            return True
        return bool(removed and removed.plugin_hit(entry))

    return data_absent, plugin_absent


def tail_anchor(base_list, base_set, absent, lower=False):
    """The last base entry as it stands in openmw.cfg, skipping absent ones.

    The only anchor that guarantees a tail position; taking it from sorted_*
    would pick a relocated entry that sits mid-file in the real config.
    """
    last = None
    for p in base_list:
        if (p.lower() if lower else p) in base_set and not absent(p):
            last = p
    return last


def _sim_tail_grouped(grouped, last_anchor, sim_base):
    """Preview-only: trailing OFF rows render before the tail insert group."""
    if last_anchor is None or not sim_base or sim_base[-1] == last_anchor:
        return grouped
    items = grouped.get(("after", last_anchor))
    if not items:
        return grouped
    retargeted = dict(grouped)
    del retargeted[("after", last_anchor)]
    retargeted.setdefault(("after", sim_base[-1]), []).extend(items)
    return retargeted


def simulate_order(rule_pack, replace_map, base_plugins_list, base_data_raw,
                   custom_plugins_list, custom_data_list, base_content_raw,
                   progress=None):
    """The pure part of run(): sort, group inserts, build TOML, simulate.

    The caller supplies the lists, so the MOVED labeling can reuse the GUI
    model's lists with the exact simulation the generator runs.
    """

    def report(fraction, label):
        if progress:
            progress(fraction, label)

    _cfg_data, _cfg_content = read_cfg(OPENMW_CFG_PATH)
    base_plugins_set = {p.lower() for p in base_plugins_list}
    # The configurator's content list is the clean snapshot, not the reclassified
    # base_plugins_list: a custom mod sharing a base plugin's name does not remove
    # that name from the base order. Inserts must be checked against this set.
    base_content_lower = {n.lower() for n in base_content_raw}
    base_data_list, replaced_dests = apply_replacements(base_data_raw, replace_map)
    base_data_set = set(base_data_list)
    custom_plugins_set = set(custom_plugins_list)
    custom_data_set = set(custom_data_list) - replaced_dests

    report(0.40, "Parsing rules")
    my_order_blocks, _, _ = parse_mlox_rules(
        [rule_paths.my_rules_file(pack=rule_pack)]
    )
    yml_index = plugin_index(parse_plugin_order_yml(rule_paths.plugin_order_file()))
    yaml_order = parse_data_rules_yaml(rule_paths.data_rules_file())

    all_data = list(base_data_list)
    for p in sorted(custom_data_set):
        if p not in all_data:
            all_data.append(p)
    all_plugins = list(base_plugins_list)
    for p in sorted(custom_plugins_set):
        if p.lower() not in base_plugins_set:
            all_plugins.append(p)

    data_near_end, plugin_hard_order, standard_ne, my_ne, data_patterns = (
        hard_nearend(rule_pack, all_data, all_plugins)
    )
    near_end_set = set(data_near_end)
    data_rules_blocks = expand_data_rule_blocks(data_patterns, all_data)

    report(0.55, "Sorting paths and plugins")
    sorted_data = sort_data_paths(
        all_data,
        base_data_set,
        yaml_order,
        replace_map,
        data_rules_blocks,
        data_near_end,
    )
    sorted_plugins, plugin_forced = sort_plugins(
        all_plugins, base_plugins_set, yml_index, my_order_blocks, standard_ne, my_ne
    )
    data_forced = build_data_before_anchors(
        data_rules_blocks, custom_data_set, base_data_set
    )

    report(0.70, "Grouping insert blocks")

    from . import config
    from .disabled import read_removed

    plugin_hard_lower = {n.lower() for n in plugin_hard_order}
    plugin_rank = {n.lower(): i for i, n in enumerate(plugin_hard_order)}
    data_hard = set(near_end_set)

    toml_path = getattr(config, "TOML_PATH", "") or ""
    _pack_name, _mods_dir, pack_root = active_pack(_cfg_data)
    # Same override as collect_lists: the absence filters must relativize
    # against the SELECTED pack root, not the cfg pack's, when they disagree.
    _pack_name = target_list() or _pack_name
    pack_root = os.path.join(_mods_dir, _pack_name) if _mods_dir else pack_root
    removed = read_removed(toml_path, _pack_name) if toml_path else None
    data_absent, plugin_absent = absent_predicates(
        data_hard, plugin_hard_lower, removed, pack_root
    )

    # Base entries caught by a hard rule are the exception: an insert block cannot
    # move them, so their lines are removed and re-inserted last.
    data_relocate = [p for p in base_data_list if p in data_hard]
    plugin_relocate = [p for p in base_content_raw if p.lower() in plugin_hard_lower]

    # Tail anchors come from the base order as it stands in openmw.cfg, skipping
    # everything that will be absent. Taking them from sorted_* would pick a
    # relocated entry that sits mid-file in the real config.
    last_base = tail_anchor(base_data_list, base_data_set, data_absent)
    last_plugin = tail_anchor(
        base_plugins_list, base_plugins_set, plugin_absent, lower=True
    )

    grouped_data = defaultdict(list)
    grouped_plugins = defaultdict(list)
    unresolved = []

    for path in sorted_data:
        if path not in custom_data_set and path not in data_hard:
            continue
        if path in near_end_set and last_base is not None:
            anchor = ("after", last_base)
        else:
            anchor = get_anchor(
                path, sorted_data, base_data_set, is_plugin=False,
                forced=data_forced, unavailable=data_absent,
            )
        if anchor:
            kind, target = anchor
            target_norm = os.path.normpath(target)
            if target_norm in replace_map:
                target = replace_map[target_norm]
            grouped_data[(kind, target)].append(path)
        else:
            unresolved.append(
                f'[[Customizations.insert]]\ninsert = "{path}"\n# after/before = "?"\n'
            )

    # Inside the tail block, [NearEnd] entries come after everything else, in the
    # order the rule file lists them.
    if last_base is not None:
        key = ("after", last_base)
        if key in grouped_data:
            items = grouped_data[key]
            grouped_data[key] = [p for p in items if p not in near_end_set] + [
                p for p in data_near_end if p in items
            ]

    for plugin in sorted_plugins:
        hard = plugin.lower() in plugin_hard_lower
        # An insert may name a base entry only with a paired removeContent (the
        # hard [NearEnd] relocation writes one). A custom mod sharing a base
        # plugin's name is resolved by data= priority, not a second content line;
        # an insert here would duplicate the base entry on every configurator run.
        if plugin.lower() in base_content_lower and not hard:
            continue
        if plugin not in custom_plugins_set and not hard:
            continue
        if hard and last_plugin is not None:
            anchor = ("after", last_plugin)
        else:
            anchor = get_anchor(
                plugin, sorted_plugins, base_plugins_set, is_plugin=True,
                forced=plugin_forced, unavailable=plugin_absent,
            )
        if anchor:
            kind, target = anchor
            if target in replace_map:
                target = replace_map[target]
            grouped_plugins[(kind, target)].append(plugin)
        else:
            unresolved.append(
                f'[[Customizations.insert]]\ninsert = "{plugin}"\n# after/before = "?"\n'
            )

    if last_plugin is not None:
        key = ("after", last_plugin)
        if key in grouped_plugins:
            items = grouped_plugins[key]
            tail = sorted(
                (p for p in items if p.lower() in plugin_hard_lower),
                key=lambda p: plugin_rank.get(p.lower(), len(plugin_rank)),
            )
            grouped_plugins[key] = [
                p for p in items if p.lower() not in plugin_hard_lower
            ] + tail

    report(0.85, "Building TOML")
    # Name the target block explicitly: with several lists in the file, guessing
    # from the first block would write one pack's inserts into another.
    _cfg_data, _cfg_content = read_cfg(OPENMW_CFG_PATH)
    _cfg_pack, _mods_dir, _root = active_pack(_cfg_data)
    pack_name = target_list() or _cfg_pack
    if not pack_name:
        raise ValueError(
            "No pack selected: cannot write customizations without a list name"
        )
    # removeData is a pack-relative fragment; write generated removals relative
    # to the SELECTED pack root, not as absolute cfg paths (data_relocate debt).
    pack_root = os.path.join(_mods_dir, pack_name) if _mods_dir else _root
    prefix = pack_root + os.sep
    remove_data_rel = [
        os.path.relpath(p, pack_root) if p.startswith(prefix) else p
        for p in data_relocate
    ]
    toml = build_toml(grouped_data, grouped_plugins, unresolved,
                      remove_data=remove_data_rel, remove_content=plugin_relocate,
                      list_name=pack_name)

    report(0.93, "Simulating result")
    # The preview keeps removed entries visible (MergeDialog labels them OFF); only
    # hard [NearEnd] entries are stripped here and re-added by the insert groups.
    sim_base_data = [p for p in base_data_raw if p not in data_hard]
    sim_base_plugins = [
        p for p in base_content_raw if p.lower() not in plugin_hard_lower
    ]
    sim_data = apply_inserts_to_base(
        sim_base_data, _sim_tail_grouped(grouped_data, last_base, sim_base_data)
    )
    sim_data, _ = apply_replacements(sim_data, replace_map)
    sim_plugins = apply_inserts_to_base(
        sim_base_plugins,
        _sim_tail_grouped(grouped_plugins, last_plugin, sim_base_plugins),
    )

    total = sum(len(v) for v in grouped_data.values()) + sum(
        len(v) for v in grouped_plugins.values()
    )
    stats = {
        "total": total,
        "blocks": len(grouped_data) + len(grouped_plugins),
        "data_blocks": len(grouped_data),
        "plugin_blocks": len(grouped_plugins),
        "unresolved": len(unresolved),
        "nearend_paths": len(near_end_set),
        # Base paths cannot be reordered by insert blocks; surface them.
        "nearend_base": sorted(p for p in near_end_set if p in base_data_set),
    }

    report(1.0, "Dry-run complete")
    return SortResult(
        grouped_data=dict(grouped_data),
        grouped_plugins=dict(grouped_plugins),
        unresolved=unresolved,
        toml=toml,
        sorted_data=sorted_data,
        sorted_plugins=sorted_plugins,
        base_data_raw=base_data_raw,
        base_plugins=base_content_raw,
        sim_data=sim_data,
        sim_plugins=sim_plugins,
        data_forced=data_forced,
        plugin_forced=plugin_forced,
        stats=stats,
        data_hard=set(data_hard),
        plugin_hard=set(plugin_hard_lower),
        remove_data=list(remove_data_rel),
        remove_content=list(plugin_relocate),
        list_name=pack_name,
    )


def moved_base_entries(rule_pack, base_data, base_content, base_plugins,
                       custom_data, custom_plugins):
    """Base entries a hard [NearEnd] relocates to the tail: path/name -> rule file.

    MOVED means the generator strips the entry from its base position AND
    re-inserts it into the final order; an owner-disabled entry the order does
    not restore stays OFF. With a surviving tail anchor every hard base entry
    is re-inserted unconditionally, so the cheap path mirrors the generator's
    own relocation decision; without an anchor the full simulation decides.
    Returns ({abs path: file name}, {lower plugin name: file name}).
    """
    if not base_data and not base_content:
        return {}, {}
    from . import config
    from .disabled import read_removed

    replace_map = load_replace_map(rule_pack)
    base_data_list, replaced_dests = apply_replacements(list(base_data), replace_map)
    base_data_set = set(base_data_list)
    base_plugins_set = {p.lower() for p in base_plugins}
    custom_data_set = set(custom_data) - replaced_dests
    all_data = list(base_data_list)
    for p in sorted(custom_data_set):
        if p not in all_data:
            all_data.append(p)
    all_plugins = list(base_plugins)
    for p in sorted(set(custom_plugins)):
        if p.lower() not in base_plugins_set:
            all_plugins.append(p)
    data_near_end, plugin_hard_order, _std, _my, _patterns = hard_nearend(
        rule_pack, all_data, all_plugins
    )
    data_hard = set(data_near_end)
    plugin_hard_lower = {n.lower() for n in plugin_hard_order}

    toml_path = getattr(config, "TOML_PATH", "") or ""
    _cfg_data, _cfg_content = read_cfg(OPENMW_CFG_PATH)
    _pack_name, _mods_dir, _root = active_pack(_cfg_data)
    pack_name = target_list() or _pack_name
    pack_root = os.path.join(_mods_dir, pack_name) if _mods_dir else _root
    removed = read_removed(toml_path, pack_name) if toml_path else None
    data_absent, plugin_absent = absent_predicates(
        data_hard, plugin_hard_lower, removed, pack_root
    )
    last_base = tail_anchor(base_data_list, base_data_set, data_absent)
    last_plugin = tail_anchor(
        base_plugins, base_plugins_set, plugin_absent, lower=True
    )

    sim_data = sim_plugins = None
    if last_base is None or last_plugin is None:
        result = simulate_order(
            rule_pack, replace_map, list(base_plugins), list(base_data),
            list(custom_plugins), list(custom_data), list(base_content),
        )
        sim_data, sim_plugins = set(result.sim_data), set(result.sim_plugins)
    moved_data = {
        p for p in base_data_list
        if p in data_hard and (last_base is not None or p in sim_data)
    }
    moved_plugins = {
        n.lower() for n in base_content
        if n.lower() in plugin_hard_lower
        and (last_plugin is not None or n in sim_plugins)
    }
    # Attribute each moved entry to the individual rule file that names it.
    data_files = {}
    for file in rule_paths.data_path_rule_files(pack=rule_pack):
        _blocks, near = parse_data_path_order_blocks(file)
        for p in expand_data_near_end(near, all_data):
            if p in moved_data:
                data_files.setdefault(p, file.name)
    plugin_files = {}
    for file in rule_paths.plugin_rule_files(pack=rule_pack):
        if file.name in rule_paths.SHARED_RULE_NAMES:
            continue
        _ob, _std, my_ne = parse_mlox_rules([file])
        for pattern in my_ne:
            for n in resolve_pattern(pattern, all_plugins):
                if n.lower() in moved_plugins:
                    plugin_files.setdefault(n.lower(), file.name)
    return data_files, plugin_files
