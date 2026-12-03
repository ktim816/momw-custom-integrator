"""Locate config files, the MOMW tools pack and installed mod lists.

Slugs and card metadata come only from the site index (momw_api: a fresh cache
or a fetch) plus names the user adds by hand. There is no local list constant.
A pack counts as installed when its folder exists - the tree is never walked.
"""

import os
from dataclasses import dataclass
from pathlib import Path

HOME = Path.home()

CFG_CANDIDATES = [
    HOME / ".config/openmw/openmw.cfg",
    HOME / ".var/app/org.openmw.OpenMW/config/openmw/openmw.cfg",
    HOME / "snap/openmw/current/.config/openmw/openmw.cfg",
    HOME / ".local/share/openmw/openmw.cfg",
]
TOOLS_NAMES = ("momw-tools-pack-linux", "momw-tools-pack", "momw-tools")
SEARCH_ROOTS = [
    HOME / "Modding",
    HOME / "Games",
    HOME / "Downloads",
    HOME / "Desktop",
    HOME / ".local/share",
    Path("/opt"),
]
MODS_CANDIDATES = [
    HOME / "Modding/mwmods",
    HOME / "Games/mwmods",
    HOME / "mwmods",
]
CACHE_CANDIDATES = [
    HOME / "Modding/mwcache",
    HOME / "Games/mwcache",
    HOME / "mwcache",
]

@dataclass
class ModList:
    name: str
    title: str
    blurb: str
    mods: int = 0
    root: str = ""
    installed: bool = False
    custom: bool = False


def find_file(candidates):
    for c in candidates:
        if c.is_file():
            return str(c)
    return ""


def find_mods_dir():
    for cand in MODS_CANDIDATES:
        if cand.is_dir():
            return str(cand)
    return ""


def find_cache_dir():
    """An EXISTING umo cache folder only.

    Auto-detect never invents a new cache location: pointing umo at a fresh
    directory would re-download every archive without the owner's consent.
    """
    for cand in CACHE_CANDIDATES:
        if cand.is_dir():
            return str(cand)
    return ""


def find_tools_pack():
    for root in SEARCH_ROOTS:
        if not root.is_dir():
            continue
        for name in TOOLS_NAMES:
            if (root / name).is_dir():
                return str(root / name)
        try:
            for child in root.iterdir():
                if not child.is_dir():
                    continue
                if child.name.lower().startswith("momw-tools"):
                    return str(child)
                for name in TOOLS_NAMES:
                    if (child / name).is_dir():
                        return str(child / name)
        except OSError:
            continue
    return ""


def locate_binary(tools_dir, *names):
    """Search the tools pack only. Never falls back to PATH."""
    if tools_dir and Path(tools_dir).is_dir():
        root = Path(tools_dir)
        for name in names:
            for cand in (root / name, root / "bin" / name):
                if cand.is_file() and os.access(cand, os.X_OK):
                    return str(cand)
        for dirpath, dirnames, filenames in os.walk(root):
            if len(Path(dirpath).relative_to(root).parts) > 3:
                dirnames[:] = []
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in names:
                if name in filenames:
                    p = Path(dirpath) / name
                    if os.access(p, os.X_OK):
                        return str(p)
    return ""


def guess_mwmods(cfg_data):
    for p in cfg_data:
        parts = Path(p).parts
        if "mwmods" in parts:
            return Path(*parts[: parts.index("mwmods") + 1])
    for cand in MODS_CANDIDATES:
        if cand.is_dir():
            return cand
    return None


def discover_lists(cfg_data, mods_dir="", extra_names=()):
    """Build cards from the given slugs; installed-ness comes from disk.

    extra_names are the site catalog slugs plus hand-added custom packs (dicts
    with name/title, or bare strings). No local list constant is consulted: the
    caller sources slugs from momw_api. A slug present in the cached catalog is
    a published list; anything else is a manual entry. Installed packs float up.
    """
    from . import momw_api

    if mods_dir and Path(mods_dir).is_dir():
        base = Path(mods_dir)
    else:
        base = guess_mwmods(cfg_data)

    catalog = momw_api.catalog() or {}
    names = []
    extra_titles = {}
    for item in extra_names:
        name = item.get("name") if isinstance(item, dict) else str(item)
        if not name or name in names:
            continue
        names.append(name)
        extra_titles[name] = (item.get("title") or "") if isinstance(item, dict) else ""

    out = []
    for name in names:
        custom = name not in catalog
        title = extra_titles.get(name) or name.replace("-", " ").title()
        blurb = "Added manually." if custom else ""
        ml = ModList(name, title, blurb, mods=0, custom=custom)
        if base and (base / name).is_dir():
            ml.root = str(base / name)
            ml.installed = True
        out.append(ml)

    rank = {n: i for i, n in enumerate(names)}
    out.sort(key=lambda m: (0 if m.installed else 1, rank.get(m.name, 9999)))
    return out


def mru_order(packs, last_built):
    """Built packs first, newest build on top; the rest keep catalog order.

    Stable, so a successful run moves only its own pack to the front and packs
    without a stamp keep the deterministic discover_lists order.
    """
    stamps = last_built or {}
    return sorted(
        packs,
        key=lambda ml: (0, -stamps[ml.name]) if ml.name in stamps else (1, 0),
    )


def apply_catalog(packs):
    """Overlay cached API data onto discovered packs; installed/root stay local."""
    from . import momw_api

    applied = 0
    for ml in packs or []:
        info = momw_api.info_for(ml.name)
        if not info:
            continue
        for field, key in (
            ("title", "name"),
            ("blurb", "description"),
            ("mods", "mod_count"),
        ):
            value = info.get(key)
            if not value:
                continue
            if key == "mod_count":
                value = int(value)
            try:
                object.__setattr__(ml, field, value)
            except (AttributeError, TypeError):
                continue
        applied += 1
    return applied


def packs_from_catalog(mods_dir, custom_packs):
    """Build ModList objects for the cached site slugs plus hand-added packs."""
    from . import momw_api

    names = sorted(momw_api.catalog() or {})
    for extra in custom_packs:
        name = extra.get("name") if isinstance(extra, dict) else str(extra)
        if name and name not in names:
            names.append(extra)
    packs = discover_lists((), mods_dir, names)
    apply_catalog(packs)
    return packs


def configured_packs(packs, cfg_data, mods_dir, active, existing):
    """Packs whose root prefix appears in openmw.cfg, plus the active selection."""
    known = set(existing or [])
    for ml in packs:
        if ml.root and any(p.startswith(ml.root + os.sep) for p in cfg_data):
            known.add(ml.name)
    if active and not any(m.name == active for m in packs):
        root = os.path.join(mods_dir, active) if mods_dir else ""
        if root and any(p.startswith(root + os.sep) for p in cfg_data):
            known.add(active)
    return sorted(known)
