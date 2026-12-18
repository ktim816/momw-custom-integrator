"""Pack model helpers: base path resolution and plugin-home cache reads. GTK-free."""

import os

from . import baseline, base_remap, blacklist, replacements


def base_paths_for(packs, mods_dir, name, cfg_data, cfg_content, site=None):
    """Root and base lists for one pack: baseline first, cfg prefix fallback.

    site, when given, is the caller's resolved active site (brief 09).
    """
    ml = next((m for m in packs if m.name == name), None)
    root_dir = ml.root if ml and ml.root else (
        os.path.join(mods_dir, name) if mods_dir and name else "")
    snap = baseline.load(name, site)
    if not (root_dir and os.path.isdir(root_dir)):
        # Pack not on disk: empty base, no rules. Installed-ness is disk data,
        # never catalog membership: an empty site cache must not strip the base
        # of a pack whose folder exists. Falling back to mods_dir made the
        # prefix match every pack, borrowing a foreign cfg into this block.
        return root_dir, snap, [], []
    prefix = root_dir + os.sep
    mods_prefix = (mods_dir + os.sep) if mods_dir else None
    base_paths, base_content = baseline.base_lists(snap, mods_dir)
    if not base_paths:
        seen_base = set()
        for p in cfg_data:
            if p.startswith(prefix):
                if p not in seen_base:
                    seen_base.add(p)
                    base_paths.append(p)
            elif mods_prefix and not p.startswith(mods_prefix):
                if p not in seen_base:
                    seen_base.add(p)
                    base_paths.insert(0, p)
        base_content = list(cfg_content)
    # Ownership guard: a base carrying another pack's paths is foreign data;
    # refuse it so analyze sees an empty base instead of contaminating a block.
    if mods_prefix:
        for p in base_paths:
            if p.startswith(mods_prefix):
                if p[len(mods_prefix):].split(os.sep)[0] != name:
                    return root_dir, snap, [], []
    return root_dir, snap, base_paths, base_content


def homes_from_cache(custom_cache, base_cache, base_paths):
    """Rebuild plugin locations from the two scan caches. Pure, no file IO.

    Custom mods contribute their homes (the plugins map keyed by raw name); base
    dirs contribute only when in this pack's base_paths (the baseline-derived
    membership set), so the per-pack base cache (brief 54) never leaks another
    pack's folders even through a shared dir.
    Stored keys are relative to each cache's root and reconstructed here. Reading
    just the custom side once left base plugins without homes, so blocking a base
    path could not find the plugins living inside it.
    """
    from .text import abs_from_root

    homes = {}
    croot = custom_cache.get("root") or ""
    for entry in (custom_cache.get("mods") or {}).values():
        for raw, dirs in (entry.get("plugins") or {}).items():
            homes.setdefault(raw.lower(), []).extend(abs_from_root(d, croot) for d in dirs)

    allowed = {os.path.normpath(p) for p in (base_paths or [])}
    broot = (base_cache or {}).get("root") or ""
    for folder, entry in ((base_cache or {}).get("dirs") or {}).items():
        abs_folder = os.path.normpath(abs_from_root(folder, broot))
        if abs_folder not in allowed:
            continue
        for name in entry.get("plugins") or []:
            homes.setdefault(name.lower(), []).append(abs_folder)
    return homes


def build_model(name, packs, mods_dir, settings_data, cfg_data, cfg_content,
                remove_data, remove_content, replace_pairs, custom_lists,
                old_model, pending):
    """Assemble the pack model dict: base skeleton + custom + effective blacklists.

    Returns (root_dir, replace_index, model). plugin_homes is reused by reference
    out of old_model when the pack matches, otherwise rebuilt from the scan cache.
    """
    root_dir, snap, base_paths, base_content = base_paths_for(
        packs, mods_dir, name, cfg_data, cfg_content
    )
    prefix = root_dir + os.sep
    mods_prefix = (mods_dir + os.sep) if mods_dir else None
    replace_index = replacements.build_index(replace_pairs)

    # Another pack's cfg paths are not this pack's custom mods: skip every
    # known pack root so an out-of-sync cfg cannot mix packs into the model.
    other = set()
    if mods_dir:
        names = {m.name for m in packs} | set(
            settings_data.get("configured_packs") or []
        )
        other = {
            os.path.join(mods_dir, n) + os.sep
            for n in names
            if n not in (name, "custom", "umo")
        }
    custom_paths, seen_custom = [], set()
    for p in cfg_data:
        if p.startswith(prefix):
            continue
        if mods_prefix and not p.startswith(mods_prefix):
            continue
        if any(p.startswith(pp) for pp in other):
            continue
        if p not in seen_custom:
            seen_custom.add(p)
            custom_paths.append(p)
    custom_paths.extend(sorted(custom_lists.all(True) - seen_custom))

    base_cache = blacklist.read_base_cache(name)
    homes = (
        old_model["plugin_homes"]
        if old_model and old_model.get("name") == name
        else {}
    )
    if not homes:
        homes = homes_from_cache(custom_lists.cache, base_cache, base_paths)
    custom_names = {n.lower() for n in custom_lists.all(False)}
    for plugin, dirs in homes.items():
        # plugin_homes covers base folders as well now, the vanilla Data Files
        # among them. Only a home inside the modding tree but outside this
        # pack's prefix makes a plugin custom; testing the prefix alone moved
        # Morrowind.esm, Tribunal.esm and Bloodmoon.esm out of Base Plugins.
        if any(
            (not mods_prefix or d.startswith(mods_prefix))
            and not d.startswith(prefix)
            for d in dirs
        ):
            custom_names.add(plugin)

    base_plugins, custom_plugins = [], []
    for n in base_content:
        (custom_plugins if n.lower() in custom_names else base_plugins).append(n)
    for n in cfg_content:
        if n.lower() in custom_names and n not in custom_plugins:
            custom_plugins.append(n)
    custom_plugins = sorted(set(custom_plugins) | custom_lists.all(False))

    disk_data = list(remove_data)
    disk_content = list(remove_content)
    disk_off_paths = sorted(custom_lists.off[True])
    disk_off_plugins = sorted(custom_lists.off[False])

    model = {
        "name": name,
        "root_dir": root_dir,
        "baseline": snap,
        "base_content": base_content,
        "base_paths": base_paths,
        "custom_paths": custom_paths,
        "base_plugins": base_plugins,
        "custom_plugins": custom_plugins,
        "remove_data": pending.effective("remove_data", disk_data),
        "remove_content": pending.effective("remove_content", disk_content),
        "disk_remove_data": disk_data,
        "disk_remove_content": disk_content,
        "custom_off_paths": set(pending.effective("custom_paths", disk_off_paths)),
        "custom_off_plugins": set(
            pending.effective("custom_plugins", disk_off_plugins)
        ),
        "disk_off_paths": disk_off_paths,
        "disk_off_plugins": disk_off_plugins,
        "plugin_homes": homes,
        # Applied-replacement registry (brief 68): analyze_base skips recorded
        # paths; loaded here so the report path stays disk-free.
        "base_remap": base_remap.load(name),
        # Scan caches for the moved detectors' content evidence (brief 69);
        # loaded here so the report path stays disk-free.
        "base_cache": base_cache,
        "custom_cache": custom_lists.cache,
    }
    return root_dir, replace_index, model
