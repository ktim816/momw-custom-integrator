"""Site/path constants and the disk cache of the Modding-OpenMW API
(brief 17 split).

Owns the source URLs and repo paths, the schema-versioned momw_api.json
store (the one-time migrations are KEEP), the settings-driven site helpers
and the cache-force policy (_FORCE / forced / _cache_fresh). Imports no
other momw_api layer; the gitlab layer and the core build on it.
"""

import contextlib
import json
import threading
import time

from .atomic import atomic_write_text
from .config import STATE_FILE

__all__ = [
    "CACHE_FOREVER",
    "PROJECT",
    "PROJECT_ID",
    "RAW",
    "BASE",
    "BETA",
    "TREE_API",
    "SITE_RELEASE",
    "SITE_BETA",
    "LISTS_PAGE",
    "DATA_DIR",
    "CHANGELOG_DIR",
    "VERSION_PATH",
    "GITLAB_DATA",
    "CACHE_FILE",
    "TTL",
    "SCHEMA",
    "current_base",
    "_base",
    "branch_of",
    "site_mode",
    "site_base",
    "raw_url",
    "_read_cache",
    "_write_cache",
    "_FORCE",
    "_force_active",
    "forced",
    "_cache_fresh",
]

# Nothing refreshes on a timer: only Check for updates hits the network.
CACHE_FOREVER = 10**9

PROJECT = "modding-openmw/modding-openmw.com"
PROJECT_ID = 33677697
RAW = "https://gitlab.com/%s/-/raw" % PROJECT
BASE = RAW + "/master"
BETA = RAW + "/beta"
TREE_API = "https://gitlab.com/api/v4/projects/%d/repository/tree" % PROJECT_ID
# The card source (brief 59): the site index per source toggle.
SITE_RELEASE = "https://modding-openmw.com"
SITE_BETA = "https://beta.modding-openmw.com"
LISTS_PAGE = "/lists/"
DATA_DIR = "momw/momw/data_seeds/data"
CHANGELOG_DIR = DATA_DIR + "/changelogs"
VERSION_PATH = "momw/momw/templates/shared/_openmw_version.html"
# rules_updater pulls the shared seed YAMLs from the Release data dir.
GITLAB_DATA = BASE + "/" + DATA_DIR

CACHE_FILE = STATE_FILE.parent / "momw_api.json"
TTL = CACHE_FOREVER

# Bump when the cached parse shape changes: entries without this key (or with
# an older one) are stale, refetched once and rewritten small. The cache holds
# the parse result, never a page body. Schema 6 (brief 59): cards come from
# the site index; the GitLab list-file parses, their sha-ledger entries and
# the branch+build catalog records are dropped once on the first read.
# Schema 7 (brief 02): changelog identity — the cl/idx/pair records carry the
# mentioning file's blob oid; schema-6 entries refetch once and rewrite.
SCHEMA = 7


def current_base(settings=None):
    """The one source switch: settings use_beta_site drives every default base.

    Read fresh from settings.json so a toggle applies without a restart; the
    GUI saves the key before anything re-reads the catalog. settings, when
    given, is the caller's single per-run read (brief 09).
    """
    from .settings import Settings

    if settings is None:
        settings = Settings()
    return BETA if settings["use_beta_site"] else BASE


def _base(base):
    return current_base() if base is None else base


def branch_of(base=None):
    return "beta" if _base(base) == BETA else "master"


def site_mode(settings=None):
    """Which source is active. Informational: the pair rule is the same on both."""
    return "beta" if current_base(settings) == BETA else "release"


def site_base(base=None):
    """The card site of the active (or given) GitLab base: the toggle owns it."""
    return SITE_BETA if branch_of(base) == "beta" else SITE_RELEASE


def raw_url(path, base=None):
    return _base(base).rstrip("/") + "/" + path


def _read_cache():
    # Read-once memo measured and rejected (brief 17): a full parse is ~0.1 ms
    # at 20 KB, a deepcopy-preserving memo is ~5x slower, and a shared-dict
    # memo would change the read-modify-write clobber semantics.
    try:
        raw = json.loads(CACHE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    # One-time schema-5 migration (brief 54): the legacy https-keyed entries
    # (tool-flag sources and the dead tags listing) carried page bodies and
    # have no reader left. Drop them and rewrite once; later reads are clean.
    legacy = [k for k in raw if k.startswith("https:")]
    # One-time schema-6 migration (brief 59): the GitLab list-file parses,
    # their sha-ledger oids (wip stems included), the seed-script oid and the
    # branch+build catalog records have no reader left; cards come from the
    # site index keyed by site. The changelog tree/callout oids stay.
    seed_path = "momw/momw/data_seeds/mod_lists.py"
    legacy += [
        k for k in raw
        if k.startswith("list:")
        or k.startswith("catalog:master:")
        or k.startswith("catalog:beta:")
        or (
            k.startswith("oid:")
            and (
                k.split(":", 2)[2] == seed_path
                or (
                    k.split(":", 2)[2].startswith(DATA_DIR + "/")
                    and k.endswith(".toml")
                )
            )
        )
    ]
    if legacy:
        for k in legacy:
            raw.pop(k, None)
        _write_cache(raw)
    return raw


def _write_cache(raw):
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(CACHE_FILE, json.dumps(raw))


_FORCE = threading.local()


def _force_active():
    return getattr(_FORCE, "on", False)


@contextlib.contextmanager
def forced():
    """Every fetch inside this block bypasses the persistent cache, in this
    thread only. Check for updates wraps its whole job in this. The per-run
    tree memo still shares one listing across the job's slugs (budget)."""
    previous = getattr(_FORCE, "on", False)
    _FORCE.on = True
    try:
        yield
    finally:
        _FORCE.on = previous


def _cache_fresh(entry, valid, ttl, force):
    """The shared cache-hit test: schema-valid, young enough, not forced."""
    return (
        not force
        and not _force_active()
        and valid
        and entry.get("at", 0) + ttl > time.time()
    )