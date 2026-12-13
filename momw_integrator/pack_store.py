"""Per-pack state layout: packs/<pack>/ paths and their migration (brief 62).

Every per-pack store lives under packs/<pack>/: the flat registries
(custom-off, auto-off-plugins, plugin-follow-optout, pending, base-remap) and
the per-site stores (baseline, base-cache, rebuild-debt). Shared files
(settings.json, state.json, momw_api.json, fresh.json, rules/, order/) stay
in the state root. This module is the ONE owner of packs/<pack>/ paths:
other modules ask pack_path() instead of joining their own.

The old layout (custom-off/<pack>.json, baseline/<site>/<pack>.json, ...)
migrates once on first access: rename per file, a file present in both
locations is an explicit error, empty old directories are removed. A legacy
unscoped baseline/<pack>.json is never moved and never read: it proves no
site, so it owes a re-capture (baseline.load keeps refusing it).
"""

from pathlib import Path

FLAT_KINDS = (
    "custom-off",
    "auto-off-plugins",
    "plugin-follow-optout",
    "pending",
    "base-remap",
)
SITE_KINDS = ("baseline", "base-cache", "rebuild-debt")


class LayoutCollision(RuntimeError):
    """The same pack file exists in both layouts; never silently overwritten."""


def state_root():
    from . import config

    return Path(config.STATE_FILE).parent


def packs_root(root=None):
    return (Path(root) if root else state_root()) / "packs"


def pack_dir(pack, root=None):
    return packs_root(root) / pack


def pack_path(pack, kind, site=None, root=None):
    """The one builder of packs/<pack>/ paths.

    Site kinds (baseline, base-cache, rebuild-debt) resolve the active site
    when none is given; flat kinds ignore site. The layout migration runs
    first, so a read never sees a file still sitting in the old location.
    """
    migrate(root)
    base = pack_dir(pack, root)
    if kind in SITE_KINDS:
        if site is None:
            from .momw_api import site_mode

            site = site_mode()
        return base / kind / ("%s.json" % site)
    if kind in FLAT_KINDS:
        return base / ("%s.json" % kind)
    raise ValueError("unknown per-pack kind: %r" % kind)


def migrate(root=None):
    """One-time move of the old per-pack layout into packs/<pack>/.

    Idempotent: with no old files left this is a handful of failed stats.
    A file present in BOTH locations raises LayoutCollision - never a silent
    overwrite. Empty old directories are removed; a non-empty one (a legacy
    unscoped baseline) stays untouched.
    """
    base = Path(root) if root else state_root()
    for kind in FLAT_KINDS:
        old = base / kind
        if not old.is_dir():
            continue
        for src in sorted(old.glob("*.json")):
            _move(src, pack_dir(src.stem, base) / ("%s.json" % kind))
        _rmdir_empty(old)
    for kind in SITE_KINDS:
        old = base / kind
        if not old.is_dir():
            continue
        for site_dir in sorted(p for p in old.iterdir() if p.is_dir()):
            for src in sorted(site_dir.glob("*.json")):
                _move(
                    src,
                    pack_dir(src.stem, base) / kind / ("%s.json" % site_dir.name),
                )
            _rmdir_empty(site_dir)
        _rmdir_empty(old)


def _move(src, dest):
    if dest.exists():
        raise LayoutCollision(
            "%s exists in both layouts: %s and %s" % (src.name, src, dest)
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dest)


def _rmdir_empty(directory):
    try:
        directory.rmdir()
    except OSError:
        pass