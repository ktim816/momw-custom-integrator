"""Locate config files, the MOMW tools pack and installed mod lists.

Slugs and card metadata come only from the site index (momw_api: a fresh cache
or a fetch) plus names the user adds by hand. There is no local list constant.
A pack counts as installed when its folder exists - the tree is never walked.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path

from . import config, sandbox

HOME = Path.home()

FLATPAK_OPENMW_CONFIG = HOME / ".var/app/org.openmw.OpenMW/config/openmw"
PORTABLE_OPENMW_DIRS = (
    HOME / "games/OpenMW",
    HOME / "Games/OpenMW",
    Path("/opt/openmw"),
)


def _cfg_candidates():
    """openmw.cfg locations, best evidence first.

    XDG_CONFIG_HOME is OpenMW's config root when set, but inside our Flatpak
    it points at our own app dir, not OpenMW's - skip it there. No snap
    candidate: the Snap Store carries no openmw snap.
    """
    cands = []
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and not sandbox.is_flatpak():
        cands.append(Path(xdg) / "openmw/openmw.cfg")
    cands += [
        HOME / ".config/openmw/openmw.cfg",
        FLATPAK_OPENMW_CONFIG / "openmw.cfg",
        HOME / ".local/share/openmw/openmw.cfg",
    ]
    for d in PORTABLE_OPENMW_DIRS:
        cands += [d / "openmw.cfg", d / "config/openmw.cfg"]
    return cands


CFG_CANDIDATES = _cfg_candidates()
TOML_CANDIDATES = [
    config.TOML_PATH,
    FLATPAK_OPENMW_CONFIG / "momw-customizations.toml",
]
TOOLS_NAMES = ("momw-tools-pack-linux", "momw-tools-pack", "momw-tools")
SEARCH_ROOTS = [
    HOME / "Modding",
    HOME / "Games",
    HOME / "games",
    HOME / "Downloads",
    HOME / "Desktop",
    HOME / ".local/share",
    Path("/opt"),
]
MODS_CANDIDATES = [
    HOME / "Modding/mwmods",
    HOME / "Games/mwmods",
    HOME / "mwmods",
    HOME / "games/OpenMWMods",
    HOME / "OpenMWMods",
]
CACHE_CANDIDATES = [
    HOME / "Modding/mwcache",
    HOME / "Games/mwcache",
    HOME / "mwcache",
    HOME / ".cache/umomwd",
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


def umo_config():
    """umo's config.json, read-only; UMO_CONF_FILE / UMO_CONF_DIR honored.

    The dict may hold NEXUS_API_KEY: it stays in memory, never logged.
    """
    path = os.environ.get("UMO_CONF_FILE")
    if not path:
        conf_dir = os.environ.get("UMO_CONF_DIR")
        if not conf_dir:
            xdg = os.environ.get("XDG_CONFIG_HOME")
            conf_dir = str(Path(xdg) / "umomwd") if xdg else str(HOME / ".config/umomwd")
        path = os.path.join(conf_dir, "config.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _umo_dir(value):
    """An existing absolute directory named by a umo config value.

    Relative values resolve against umo's own working directory, which the
    app cannot know - they are not candidates.
    """
    if not value:
        return None
    p = Path(os.path.expanduser(str(value)))
    if p.is_absolute() and p.is_dir():
        return p
    return None


def find_file(candidates):
    for c in candidates:
        if c.is_file():
            return str(c)
    return ""


def find_mods_dir():
    base = _umo_dir(umo_config().get("BASEPATH"))
    if base:
        return str(base)
    for cand in MODS_CANDIDATES:
        if cand.is_dir():
            return str(cand)
    return ""


def find_cache_dir():
    """An EXISTING umo cache folder only.

    Auto-detect never invents a new cache location: pointing umo at a fresh
    directory would re-download every archive without the owner's consent.
    """
    cache = _umo_dir(umo_config().get("CACHE_DIR"))
    if cache:
        return str(cache)
    for cand in CACHE_CANDIDATES:
        if cand.is_dir():
            return str(cand)
    return ""


def find_tools_pack():
    tes3cmd = umo_config().get("TES3CMD")
    if tes3cmd:
        tools = _umo_dir(Path(str(tes3cmd)).parent)
        if tools:
            return str(tools)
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


def guess_mwmods(cfg_data):
    for p in cfg_data:
        parts = Path(p).parts
        for marker in ("mwmods", "OpenMWMods"):
            if marker in parts:
                return Path(*parts[: parts.index(marker) + 1])
    base = _umo_dir(umo_config().get("BASEPATH"))
    if base:
        return base
    for cand in MODS_CANDIDATES:
        if cand.is_dir():
            return cand
    return None


def discover_lists(cfg_data, mods_dir="", extra_names=(), base=None):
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

    catalog = momw_api.catalog(base) or {}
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


def apply_catalog(packs, base=None):
    """Overlay cached API data onto discovered packs; installed/root stay local."""
    from . import momw_api

    applied = 0
    for ml in packs or []:
        info = momw_api.info_for(ml.name, base)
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


def packs_from_catalog(mods_dir, custom_packs, base=None):
    """Build ModList objects for the cached site slugs plus hand-added packs.

    base, when given, is the caller's resolved site base (one settings read
    per run, brief 09); without it momw_api resolves the active site itself.
    """
    from . import momw_api

    names = sorted(momw_api.catalog(base) or {})
    for extra in custom_packs:
        name = extra.get("name") if isinstance(extra, dict) else str(extra)
        if name and name not in names:
            names.append(extra)
    packs = discover_lists((), mods_dir, names, base=base)
    apply_catalog(packs, base)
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
