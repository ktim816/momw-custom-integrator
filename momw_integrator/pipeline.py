"""Single entry point used by both the CLI and the GUI.

Base lists come from openmw.cfg, custom lists from scanning custom/ and
custom/umo/ plus the persisted enable/disable state. No filters/*.txt is read.

[NearEnd] is a tail bias everywhere (owner 12-16): sort_data_paths boosts those
paths last among ready nodes and the grouping stage anchors custom [NearEnd]
paths after the LAST base element. [NearStart] is the symmetric head
bias (owner 12-18): first among ready nodes, custom paths anchored before the
FIRST base element. Rule edges override the bias;
base lines are never relocated, and removeData/removeContent stay the owner's
disables - nothing re-inserts what they name.
"""

import os
from collections import defaultdict
from dataclasses import dataclass, field

from . import discovery, model, mlox_sort, momw_api, relocation, rule_paths, run_log
from .anchors import get_anchor, non_unique_paths
from .config import OPENMW_CFG_PATH
from .custom_scan import scan_incremental
from .customizations import (
    apply_replacements,
    collect_removes,
    customizations,
    load_replace_map,
    read_toml,
    read_toml_text,
)
from .mlox_rules import (
    expand_data_patterns,
    expand_data_rule_blocks,
    parse_data_path_order_blocks,
    resolve_pattern,
)
from .openmw_cfg import read_cfg
from .pending import PendingEdits
from .seed_yaml import parse_data_rules_yaml, parse_plugin_order_yml, plugin_index
from .settings import Settings
from .simulation import apply_inserts_to_base
from .sort_data import build_data_before_anchors, sort_data_paths
from .state import CustomState
from .toml_writer import build_toml


@dataclass
class SortResult:
    grouped_data: dict = field(default_factory=dict)
    grouped_plugins: dict = field(default_factory=dict)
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
    warnings: list = field(default_factory=list)
    # Blocking sort failures (owner 12-16): the dry-run dialog shows them on
    # the Problems tab and disables Apply; warnings stay non-blocking.
    errors: list = field(default_factory=list)
    # Generator inputs carried for the WYSIWYG preview (brief 43): the TOML tab
    # regenerates result.toml with the selected indent through the SAME
    # build_toml call, so it needs exactly what the first call received.
    list_name: str = ""
    # The run's single TOML read (brief 65): the preview diffs against this
    # snapshot and Apply compares live disk against it before commit_toml,
    # so an external edit between run and Apply is refused, never overwritten.
    base_text: str = ""
    # Brief 85: the ordered effective generated relocation set and the
    # effective GENERATED overrides (settings + staged marks) the run read.
    # The TOML preview regenerates with the same relocation set; the dialog
    # tags and the mark menu read the same membership.
    relocate_names: list = field(default_factory=list)
    gen_marks: list = field(default_factory=list)
    gen_off: list = field(default_factory=list)


def active_pack(cfg_data, settings=None, doc=None):
    """Return (pack_name, mods_dir, pack_root) for the list being customized.

    settings/doc, when given, are the caller's single per-run read of
    settings.json and the TOML; without them each call reads fresh.
    """
    if settings is None:
        settings = Settings()
    if doc is None:
        doc, _err = read_toml()
    name = ""
    for c in customizations(doc):
        if c.get("listName"):
            name = c["listName"]
            break
    if not name:
        name = settings["active_list"] or ""
    mods_dir = settings["mods_dir"] or str(discovery.guess_mwmods(cfg_data) or "")
    root = os.path.join(mods_dir, name) if mods_dir else ""
    return name, mods_dir, root


def collect_lists(state=None, progress=None, cfg=None, settings=None, doc=None):
    """Base skeleton from the baseline snapshot; custom lists from an
    incremental scan plus the persisted enable/disable state.

    cfg/settings/doc, when given, are the caller's single per-run reads;
    without them this call reads fresh (direct GUI/gate callers).
    """
    cfg_data, cfg_content = cfg if cfg is not None else read_cfg(OPENMW_CFG_PATH)
    if settings is None:
        settings = Settings()
    name, mods_dir, root = active_pack(cfg_data, settings, doc)
    # Resolve the base by the SELECTED list - the same source the writer uses for
    # list_name. The first TOML block's pack must not leak into another's sort.
    name = target_list(settings) or name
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

        _paths, _plugins, _homes, cache, _changed, _total = scan_incremental(
            mods_dir, state.cache, report
        )
        state.cache = cache
    state.flush()

    packs = discovery.packs_from_catalog(mods_dir, settings.custom_packs(),
                                         base=momw_api.current_base(settings))
    root, _snap, base_paths, base_content = model.base_paths_for(
        packs, mods_dir, name,
        site=momw_api.site_mode(settings),
    )

    mods_prefix = (mods_dir + os.sep) if mods_dir else None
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


def target_list(settings=None):
    """The list the app intends to configure, from the persisted selection.

    active_pack() describes whichever pack the current cfg happens to contain. The
    configurator is invoked for the selected list, so the TOML block must be that
    list's, otherwise a switch writes one pack's rules into another's block.
    settings, when given, is the caller's single per-run read of settings.json.
    """
    if settings is None:
        settings = Settings()
    return settings["active_list"] or ""


def run(progress=None, state=None):
    """Load lists and rules, sort, group inserts, build TOML, simulate."""

    def report(fraction, label):
        if progress:
            progress(fraction, label)

    report(0.03, "Reading lists")
    # One read per run (brief 09): cfg, settings and TOML are loaded here and
    # passed down. Nothing is cached between runs; a fresh run re-reads.
    cfg_data, cfg_content = read_cfg(OPENMW_CFG_PATH)
    settings = Settings()
    toml_text, text_err = read_toml_text()
    doc, _err = read_toml(toml_text)
    # Same single source as the writer: the selected list, cfg fallback only.
    rule_pack = target_list(settings) or active_pack(cfg_data, settings, doc)[0]
    replace_map = load_replace_map(rule_pack, doc=doc)
    (base_plugins_list, base_data_raw, custom_plugins_list, custom_data_list,
     base_content_raw) = collect_lists(state=state, progress=progress,
                                       cfg=(cfg_data, cfg_content),
                                       settings=settings, doc=doc)
    return simulate_order(
        rule_pack, replace_map, base_plugins_list, base_data_raw,
        custom_plugins_list, custom_data_list, base_content_raw,
        progress=progress, cfg=(cfg_data, cfg_content),
        settings=settings, doc=doc,
        # A failed raw read stays None so build_toml's own read raises on an
        # unreadable file exactly as it did before the single-read refactor.
        toml_text=toml_text if text_err is None else None,
    )


def data_path_bias_rules(rule_pack, all_data, mlox=None, order=None):
    """The data-path [NearEnd]/[NearStart] bias sources (owner 12-16, 12-18).

    Both biases in every mlox_*.d.txt act in the internal engine exactly like
    the MLOX plugin bias: rule edges override them, base lines are never
    relocated. Returns (data_near_end, data_near_start, data_patterns).
    """
    data_patterns, near_end_patterns, near_start_patterns = [], [], []
    unresolved = []
    for file in rule_paths.data_path_rule_files(mlox=mlox, pack=rule_pack,
                                                order=order):
        blocks, near_end, near_start = parse_data_path_order_blocks(file)
        data_patterns.extend(blocks)
        near_end_patterns.extend(near_end)
        near_start_patterns.extend(near_start)
        for pat in [p for b in blocks for p in b] + near_end + near_start:
            if not resolve_pattern(pat, all_data):
                unresolved.append("%s [%s]" % (pat, file.name))
    if unresolved:
        # A data rule naming no known path is inert (a typo, an absent mod, or
        # a pre-Replace name): surface it instead of dropping it silently
        # (owner 12-22). Non-blocking; rides the Problems tab.
        run_log.warn(
            "%d data rule pattern(s) name no known path (inert): %s"
            % (len(unresolved), "; ".join(unresolved[:6])))
    data_near_end = expand_data_patterns(near_end_patterns, all_data)
    data_near_start = expand_data_patterns(near_start_patterns, all_data)
    return data_near_end, data_near_start, data_patterns


def warn_nonunique_rule_bases(rules_blocks, base_set, non_unique):
    """Warn when a rule names a base path that cannot serve as an anchor.

    A base line that is a parent directory of another data path is non-unique
    (the anchor predicate skips it), so an insert ordered against it anchors
    at the nearest unique base instead. Surface the deviation instead of
    letting it ride silently (owner 12-22, same class as the inert-pattern
    warning). Non-blocking; rides the Problems tab.
    """
    named = {p for block in rules_blocks for p in block if p in base_set}
    bad = sorted(p for p in named if os.path.normpath(p) in non_unique)
    if bad:
        run_log.warn(
            "%d data rule base path(s) are parent directories of other data "
            "paths (non-unique anchor); their inserts fall back to the walk: "
            "%s" % (len(bad), "; ".join(bad[:6])))


def tail_anchor(base_list, base_set, lower=False, non_unique=frozenset()):
    """The last base entry as it stands in openmw.cfg.

    The only anchor that guarantees a tail position; taking it from sorted_*
    would pick a relocated entry that sits mid-file in the real config.
    Data candidates also pass the uniqueness predicate (brief 67): a parent
    directory of other entries matches multiple cfg lines, and the
    configurator refuses an ambiguous after/before value. Plugins (lower)
    have no directory structure, exactly like get_anchor(is_plugin=True).
    A line the removals will later delete is still a valid anchor: inserts
    are applied first (owner 12-19).
    """
    last = None
    for p in base_list:
        if (p.lower() if lower else p) not in base_set:
            continue
        if not lower and os.path.normpath(p) in non_unique:
            continue
        last = p
    return last


def head_anchor(base_list, base_set, non_unique=frozenset()):
    """The first base entry as it stands in openmw.cfg.

    The head counterpart of tail_anchor: the only anchor that guarantees a
    start position for custom [NearStart] inserts. Same usability predicate
    as tail_anchor (base AND unique).
    """
    for p in base_list:
        if p in base_set and os.path.normpath(p) not in non_unique:
            return p
    return None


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


def _run_reads(cfg, settings, toml_text, doc):
    """Resolve the caller's single per-run reads, reading fresh when absent."""
    cfg_data, _cfg_content = cfg if cfg is not None else read_cfg(OPENMW_CFG_PATH)
    if settings is None:
        settings = Settings()
    if toml_text is None:
        toml_text, text_err = read_toml_text()
    else:
        text_err = None
    if doc is None:
        doc, _err = read_toml(toml_text)
    mlox = rule_paths.mlox_dir(settings)
    order = rule_paths.order_dir(settings)
    return cfg_data, settings, toml_text, text_err, doc, mlox, order


def _match_sets(base_plugins_list, base_content_raw, base_data_raw,
                replace_map, custom_plugins_list, custom_data_list):
    """Matching indexes shared by the sort and grouping stages."""
    base_plugins_set = {p.lower() for p in base_plugins_list}
    # The configurator's content list is the clean snapshot, not the reclassified
    # base_plugins_list: a custom mod sharing a base plugin's name does not remove
    # that name from the base order. Inserts must be checked against this set.
    base_content_lower = {n.lower() for n in base_content_raw}
    base_data_list, replaced_dests = apply_replacements(base_data_raw, replace_map)
    base_data_set = set(base_data_list)
    custom_plugins_set = set(custom_plugins_list)
    custom_data_set = set(custom_data_list) - replaced_dests
    return (base_plugins_set, base_content_lower, base_data_list,
            base_data_set, custom_plugins_set, custom_data_set)


def _plugin_sort_leg(rule_pack, base_plugins_list, custom_plugins_list,
                     yml_index, mlox, order, report, marks=(), off=()):
    """The external MLOX leg; a failed sort keeps the unsorted seed visible."""
    errors = []
    try:
        sorted_plugins = mlox_sort.plugin_sort(
            rule_pack, base_plugins_list, custom_plugins_list, yml_index,
            mlox=mlox, order=order,
            progress=lambda label: report(0.60, label),
            marks=marks, off=off,
        )
    except (OSError, ValueError) as exc:
        # Keep a failed sort debuggable (owner 12-16): the dry-run still shows
        # the data sort and the unsorted plugin seed; the error rides the
        # Plugins tab and Apply stays disabled.
        errors.append(str(exc))
        sorted_plugins = [
            p for p in mlox_sort.build_seed_input(
                base_plugins_list, custom_plugins_list, yml_index, marks, off)
            if mlox_sort.map_plugin_name(p) is not None
        ]
    return sorted_plugins, errors


def _group_data_inserts(sorted_data, custom_data_set, near_end_set, last_base,
                        base_data_set, data_forced, replace_map,
                        near_start_set=frozenset(), first_base=None,
                        non_unique=frozenset(), ruled=frozenset()):
    """Anchor custom data paths; the biases ride the base ends.

    A custom named by an [Order] rule (ruled) anchors by the rule/walk even
    when it also carries a [NearEnd]/[NearStart] bias: rule edges override the
    bias in the grouping as they do in the sort (owner 12-22). The bias only
    places customs no rule names.
    """
    grouped = defaultdict(list)
    tail = []
    for path in sorted_data:
        if path not in custom_data_set:
            continue
        if path not in ruled and path in near_end_set and last_base is not None:
            anchor = ("after", last_base)
        elif (path not in ruled and path in near_start_set
              and first_base is not None):
            anchor = ("before", first_base)
        else:
            anchor = get_anchor(
                path, sorted_data, base_data_set, is_plugin=False,
                forced=data_forced, non_unique=non_unique,
            )
        if anchor:
            kind, target = anchor
            target_norm = os.path.normpath(target)
            if target_norm in replace_map:
                target = replace_map[target_norm]
            grouped[(kind, target)].append(path)
        else:
            tail.append(path)
    return grouped, tail


def _group_plugin_inserts(sorted_plugins, custom_plugins_set, base_content_lower,
                          base_plugins_set, plugin_forced, replace_map,
                          marks=(), off=()):
    """Anchor custom plugins; the owner's removeContent disables win.

    Effective generated artifacts are never anchor candidates (brief 77,
    overrides brief 84): an insert lands before the generated tail, never
    inside it.
    """
    grouped = defaultdict(list)
    tail = []
    walkable = [
        p for p in sorted_plugins if not mlox_sort.is_pinned_tail(p, marks, off)
    ]
    for plugin in sorted_plugins:
        # A custom mod sharing a base plugin's name is resolved by data=
        # priority, not a second content line; an insert here would duplicate
        # the base entry on every configurator run. removeContent names stay
        # removed: the owner's disable wins over any leftover insert block.
        if plugin.lower() in base_content_lower:
            continue
        if plugin not in custom_plugins_set:
            continue
        anchor = get_anchor(
            plugin, walkable, base_plugins_set, is_plugin=True,
            forced=plugin_forced,
        )
        if anchor:
            kind, target = anchor
            if target in replace_map:
                target = replace_map[target]
            grouped[(kind, target)].append(plugin)
        else:
            tail.append(plugin)
    return grouped, tail


def _append_tail(grouped, tail, last_base, replace_map, lower=False):
    """Owner 12-18: anchor-less inserts ride the tail, never commented out.

    Anchor = the last base line in cfg order; with no base line at all,
    the last line of the pack's preceding insert block (document order makes
    it present when this block applies). With neither, the inserts cannot be
    placed at all: a loud Problems warning, never inert comments.
    """
    if not tail:
        return
    target = last_base
    if target is None and grouped:
        target = next(reversed(grouped.values()))[-1]
    if target is None:
        run_log.warn(
            "No usable anchor for %d insert(s); review the pack's base order"
            % len(tail))
        return
    if not lower:
        target = replace_map.get(os.path.normpath(target), target)
    else:
        target = replace_map.get(target, target)
    key = ("after", target)
    while key in grouped:
        key = ("after", grouped[key][-1])
    grouped[key] = list(tail)


def _simulate_preview(base_data_raw, base_content_raw, grouped_data,
                      grouped_plugins, last_base, last_plugin, replace_map,
                      marks=(), off=(), relo_names=()):
    """Removed entries stay visible so MergeDialog can label them OFF.

    Brief 85: managed relocation mirrors the configurator's removals->appends
    on the plugin leg. Inserts and replacements apply first (a relocated name
    is still a valid insert anchor), then the managed rows leave their base
    position and ride the absolute tail in base relative order, tagged
    GENERATED, never OFF. Owner disables keep their in-place OFF rows.
    """
    sim_base_data = list(base_data_raw)
    sim_base_plugins = list(base_content_raw)
    sim_data, data_misses = apply_inserts_to_base(
        sim_base_data, _sim_tail_grouped(grouped_data, last_base, sim_base_data)
    )
    sim_data, _ = apply_replacements(sim_data, replace_map)
    # The tail-group retarget must not jump the generated tail (brief 77,
    # overrides brief 84): the preview keeps anchorless inserts before it,
    # like the TOML.
    sim_plugins, plugin_misses = apply_inserts_to_base(
        sim_base_plugins,
        _sim_tail_grouped(
            grouped_plugins, last_plugin,
            [p for p in sim_base_plugins
             if not mlox_sort.is_pinned_tail(p, marks, off)]),
    )
    # Same insert -> replace order as the data leg and the configurator.
    sim_plugins, _ = apply_replacements(sim_plugins, replace_map)
    if relo_names:
        low = [n.lower() for n in relo_names]
        sim_plugins = [
            p for p in sim_plugins if not any(m in p.lower() for m in low)
        ]
        sim_plugins.extend(relo_names)
    return sim_data, sim_plugins, data_misses + plugin_misses


def simulate_order(rule_pack, replace_map, base_plugins_list, base_data_raw,
                   custom_plugins_list, custom_data_list, base_content_raw,
                   progress=None, cfg=None, settings=None, doc=None,
                   toml_text=None):
    """The pure part of run(): sort, group inserts, build TOML, simulate.

    The caller supplies the lists, so the GUI preview runs the exact same
    simulation the generator runs. cfg/settings/doc/toml_text, when given, are
    the caller's single per-run reads; without them this call reads fresh.
    """

    def report(fraction, label):
        if progress:
            progress(fraction, label)

    cfg_data, settings, toml_text, text_err, doc, mlox, order = _run_reads(
        cfg, settings, toml_text, doc)
    (base_plugins_set, base_content_lower, base_data_list, base_data_set,
     custom_plugins_set, custom_data_set) = _match_sets(
        base_plugins_list, base_content_raw, base_data_raw, replace_map,
        custom_plugins_list, custom_data_list)
    # Same override as collect_lists: name the SELECTED pack, not the cfg
    # pack's, when they disagree.
    pack_name = target_list(settings) or active_pack(cfg_data, settings, doc)[0]
    # Brief 85: staged GENERATED marks drive the dry run (Pending wins); the
    # other staged kinds still do not sort (owner). One per-run read of the
    # effective overrides feeds the sort, the insert anchors and the preview.
    pending = PendingEdits(pack_name or rule_pack)
    gen_marks, gen_off = relocation.effective_marks_off(settings, pending)
    # Owner disables exclude managed relocation names; a disabled plugin is
    # never relocated -- its disable wins over the generated tail.
    _rd, rc_disk, _rg, _rf = collect_removes(doc, pack_name)
    managed_low = {
        n.lower() for n in relocation.managed_names(toml_text, pack_name)
    }
    owner_rc = [n for n in rc_disk if n.lower() not in managed_low]
    owner_disabled = pending.effective("remove_content", owner_rc)
    relo_names = relocation.relocation_names(
        base_content_raw, gen_marks, gen_off, owner_disabled)

    report(0.40, "Parsing rules")
    # Measured 12-17 (expanded-vanilla: 1121 paths, 2844 yml entries): seed
    # parse + index ~54 ms, matching ~58 ms per run -- ~0.1 s against the mlox
    # subprocess's seconds. No seed cache, no umo-index fast path: umo carries
    # names, not order, and a second matching semantics buys a few percent.
    yml_index = plugin_index(parse_plugin_order_yml(rule_paths.plugin_order_file(order)))
    yaml_order = parse_data_rules_yaml(rule_paths.data_rules_file(order))

    all_data = list(base_data_list)
    all_data_set = set(base_data_list)
    for p in sorted(custom_data_set):
        if p not in all_data_set:
            all_data.append(p)
            all_data_set.add(p)

    data_near_end, data_near_start, data_patterns = data_path_bias_rules(
        rule_pack, all_data, mlox=mlox, order=order)
    near_end_set = set(data_near_end)
    near_start_set = set(data_near_start)
    data_rules_blocks = expand_data_rule_blocks(data_patterns, all_data)

    report(0.55, "Sorting paths and plugins")
    sorted_data = sort_data_paths(
        all_data,
        base_data_set,
        yaml_order,
        replace_map,
        data_rules_blocks,
        data_near_end,
        data_near_start,
    )
    sorted_plugins, errors = _plugin_sort_leg(
        rule_pack, base_plugins_list, custom_plugins_list, yml_index,
        mlox, order, report, gen_marks, gen_off)
    plugin_forced = {}
    data_forced = build_data_before_anchors(
        data_rules_blocks, custom_data_set, base_data_set
    )

    report(0.70, "Grouping insert blocks")

    # Tail anchors come from the base order as it stands in openmw.cfg. Taking
    # them from sorted_* would pick a relocated entry that sits mid-file in the
    # real config. Uniqueness is one precomputed pass per run (brief 67), shared
    # by the walks and the ends.
    non_unique = non_unique_paths(sorted_data)
    warn_nonunique_rule_bases(data_rules_blocks, base_data_set, non_unique)
    last_base = tail_anchor(base_data_list, base_data_set,
                            non_unique=non_unique)
    first_base = head_anchor(base_data_list, base_data_set,
                             non_unique=non_unique)
    # Effective generated artifacts are never the tail insert anchor
    # (brief 77, overrides brief 84): anchorless inserts land before the tail.
    last_plugin = tail_anchor(
        [p for p in base_plugins_list
         if not mlox_sort.is_pinned_tail(p, gen_marks, gen_off)],
        base_plugins_set, lower=True)

    ruled_customs = {
        p for block in data_rules_blocks for p in block if p in custom_data_set
    }
    grouped_data, tail_data = _group_data_inserts(
        sorted_data, custom_data_set, near_end_set, last_base,
        base_data_set, data_forced, replace_map,
        near_start_set, first_base, non_unique=non_unique, ruled=ruled_customs)
    grouped_plugins, tail_plugins = _group_plugin_inserts(
        sorted_plugins, custom_plugins_set, base_content_lower,
        base_plugins_set, plugin_forced, replace_map, gen_marks, gen_off)
    _append_tail(grouped_data, tail_data, last_base, replace_map)
    _append_tail(grouped_plugins, tail_plugins, last_plugin, replace_map,
                 lower=True)

    report(0.85, "Building TOML")
    # Name the target block explicitly: with several lists in the file, guessing
    # from the first block would write one pack's inserts into another.
    if not pack_name:
        raise ValueError(
            "No pack selected: cannot write customizations without a list name"
        )
    # Brief 85: upstream removeContent matches by substring, so a managed name
    # contained in another content line would delete that line too. A wider
    # hit is a blocking error: Apply stays disabled until it is resolved.
    content_lines = list(base_content_raw) + [
        n for items in grouped_plugins.values() for n in items
    ]
    for name, other in relocation.wider_hits(relo_names, content_lines):
        errors.append(
            "Relocation removeContent %r would also remove %r (substring "
            "match); unmark it or rename the colliding plugin" % (name, other)
        )
    toml = build_toml(grouped_data, grouped_plugins,
                      list_name=pack_name,
                      text=toml_text if text_err is None else None,
                      relocate=relo_names)

    report(0.93, "Simulating result")
    sim_data, sim_plugins, anchor_misses = _simulate_preview(
        base_data_raw, base_content_raw, grouped_data, grouped_plugins,
        last_base, last_plugin, replace_map, gen_marks, gen_off, relo_names)
    # Brief 65 (owner-confirmed narrowing): an absent insert anchor aborts the
    # configurator, so the prediction is a blocking error, not a warning.
    for target in dict.fromkeys(anchor_misses):
        errors.append(
            "Insert anchor not found: %s - the configurator aborts on a "
            "missing anchor" % target)

    total = sum(len(v) for v in grouped_data.values()) + sum(
        len(v) for v in grouped_plugins.values()
    )
    stats = {
        "total": total,
        "blocks": len(grouped_data) + len(grouped_plugins),
        "data_blocks": len(grouped_data),
        "plugin_blocks": len(grouped_plugins),
        "nearend_paths": len(near_end_set),
    }

    # Drained after the simulation so seed-parse, data-sort and mlox stderr
    # warnings all ride along in this run's Problems tab.
    data_warnings = run_log.pop_warnings()

    report(1.0, "Dry-run complete")
    return SortResult(
        grouped_data=dict(grouped_data),
        grouped_plugins=dict(grouped_plugins),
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
        warnings=data_warnings,
        errors=errors,
        list_name=pack_name,
        base_text=toml_text,
        relocate_names=relo_names,
        gen_marks=gen_marks,
        gen_off=gen_off,
    )


