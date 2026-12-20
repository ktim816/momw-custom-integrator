"""Cached catalog of Modding-OpenMW lists: cards from the site, versions from
GitLab.

Cards (brief 59, owner 12-12): the /lists/ HTML index of
modding-openmw.com (Release) / beta.modding-openmw.com (Beta) is the source
of every card's slug, name, description and mod count. One HTML fetch per
site per forced refresh; the cache holds the parse result, never the page
body. A site refusal with a valid cached catalog is an explicit degraded
fallback (stale_fallback), never a silent stale; without a cache it is a
loud error. The "sites are gone as sources" rule (brief 51) is cancelled
for cards ONLY.

GitLab keeps the changelogs and the OpenMW callout:
gitlab.com/modding-openmw/modding-openmw.com, branch master (Release) or
beta (Beta), repo prefix momw/momw/:
  data_seeds/data/changelogs/<v>.toml    [[log_entry]] with date, modlists,
                                         kind; the prose text is never parsed
  templates/shared/_openmw_version.html  literal "require OpenMW X.Y" callout

Build version of ONE list = the numerically greatest changelog version whose
modlists contain its slug (max by numeric components, never by addition time).
Descent transport (brief 53): the WINDOW=2 newest changelogs are fetched as
ONE flat GraphQL batch; a cold run (empty sha-ledger) whose slug is absent
and whose index is empty tops up to DESCENT_CAP=8 files in a second batch
query; beyond the cap an explicit error. A persistent slug->version index
built from already fetched files answers warm runs. Changelog file cache is
shared by every slug (key branch+version).

Transport (brief 53): ONE anonymous GraphQL client — the callout blob, the
changelog tree (names + lastCommit sha) and changelog blob batches. Flat
query shape: aliased blobs/tree fields at one repository level, paths as
variables. The sha-ledger (oid:<branch>:<path>, the changelog dir keyed by
its tree lastCommit sha) makes a warm forced refresh ONE oid query plus at
most ONE content query for changed paths; versions then come from the
cache. Request budget per run: cold <= COLD_BUDGET=3 GraphQL queries, warm
<= WARM_BUDGET=2; a breach is an explicit error. The site card fetch is HTML
outside the GraphQL budget. GraphQL refusal falls back to REST (tree listing
with gzip + blob oids as the ledger + raw bodies) and the run is reported
DEGRADED, never silently stale. The tree connection pages at 100 entries;
TREE_PAGES=4 aliased offset pages ride one query, beyond that an explicit
error (REST paginates without limit).

Mod count = the site card's published count (brief 59 cancels the raw
merged-sublist rule and its accepted divergence debt). List identity: the
slug is the site's /lists/<slug>/ href; the changelog modlists use the same
slug. The catalog is the site's published set; a slug that disappears
upstream is kept with stale=True.

Cache keys: catalog:<site>, cl:<branch>:<version>, idx:<branch>,
pair:<branch>:<slug>, tree:<branch>:<path>, oid:<branch>:<path> (the
sha-ledger; the changelog dir holds its tree oid). Per-list list:/oid keys
are gone (brief 59). A Release cache is never served for Beta. The cache
holds parse results, never page bodies. Tool flags are NOT stored here
(brief 54): they live in a session-only store in tool_flags, fetched lazily
when a flags dialog opens. Stamps are keyed by site and hold the triple
(version, items, cl_oid) plus count_rule="site"; cl_oid is the git blob oid
of the changelog file that MENTIONS the slug (brief 02), so an in-place
edit without a version bump still raises Update. Legacy stamps (bare
string, flat map, rule-less, raw-rule or oid-less pair) stay readable and
rebase once at equal (version, items) so the schema switches raise no
phantom Update badge.

Layers (brief 17): momw_api_parse (ApiError + pure parsers), momw_api_store
(site/path constants, disk cache, force policy), momw_api_http (transport,
abort, request budget), momw_api_gitlab (GraphQL/REST repository access).
This module keeps the stateful core — stale policy, changelog cache and
descent, stamps, catalog, CLI — and re-exports every moved name below.
Facade assignments propagate to the owning layer, so the monkeypatch seam
(momw_api.open_url = ..., momw_api._read_cache = ...) keeps working exactly
as before the split.

Stdlib only, no authentication.
"""

import argparse
import hashlib
import sys
import threading
import time
import types
import urllib.error
from pathlib import Path

from . import momw_api_gitlab as _gitlab
from . import momw_api_http as _http
from . import momw_api_parse as _parse
from . import momw_api_store as _store

# The facade: every name the pre-split module defined, re-exported under its
# original name so existing importers and attribute users work unchanged.
from .momw_api_parse import ApiError as ApiError
from .momw_api_parse import CHANGELOG_NAME as CHANGELOG_NAME
from .momw_api_parse import _REQUIRED_OPENMW as _REQUIRED_OPENMW
from .momw_api_parse import _LIST_CARD as _LIST_CARD
from .momw_api_parse import _LIST_TITLE as _LIST_TITLE
from .momw_api_parse import version_key as version_key
from .momw_api_parse import parse_changelog as parse_changelog
from .momw_api_parse import _text as _text
from .momw_api_parse import _meta_from_body as _meta_from_body
from .momw_api_parse import parse_required as parse_required
from .momw_api_parse import changed as changed

from .momw_api_store import CACHE_FOREVER as CACHE_FOREVER
from .momw_api_store import PROJECT as PROJECT
from .momw_api_store import PROJECT_ID as PROJECT_ID
from .momw_api_store import RAW as RAW
from .momw_api_store import BASE as BASE
from .momw_api_store import BETA as BETA
from .momw_api_store import TREE_API as TREE_API
from .momw_api_store import SITE_RELEASE as SITE_RELEASE
from .momw_api_store import SITE_BETA as SITE_BETA
from .momw_api_store import LISTS_PAGE as LISTS_PAGE
from .momw_api_store import DATA_DIR as DATA_DIR
from .momw_api_store import CHANGELOG_DIR as CHANGELOG_DIR
from .momw_api_store import VERSION_PATH as VERSION_PATH
from .momw_api_store import GITLAB_DATA as GITLAB_DATA
from .momw_api_store import CACHE_FILE as CACHE_FILE
from .momw_api_store import TTL as TTL
from .momw_api_store import SCHEMA as SCHEMA
from .momw_api_store import current_base as current_base
from .momw_api_store import _base as _base
from .momw_api_store import branch_of as branch_of
from .momw_api_store import site_mode as site_mode
from .momw_api_store import site_base as site_base
from .momw_api_store import raw_url as raw_url
from .momw_api_store import _read_cache as _read_cache
from .momw_api_store import _write_cache as _write_cache
from .momw_api_store import _FORCE as _FORCE
from .momw_api_store import _force_active as _force_active
from .momw_api_store import forced as forced
from .momw_api_store import _cache_fresh as _cache_fresh

from .momw_api_http import USER_AGENT as USER_AGENT
from .momw_api_http import brief_error as brief_error
from .momw_api_http import CONNECT_DEADLINE_S as CONNECT_DEADLINE_S
from .momw_api_http import open_url as open_url
from .momw_api_http import _ABORT as _ABORT
from .momw_api_http import _LIVE as _LIVE
from .momw_api_http import _LIVE_LOCK as _LIVE_LOCK
from .momw_api_http import abort_requests as abort_requests
from .momw_api_http import reset_abort as reset_abort
from .momw_api_http import MAX_BODY as MAX_BODY
from .momw_api_http import read_body as read_body
from .momw_api_http import _get as _get
from .momw_api_http import _get_json as _get_json
from .momw_api_http import _fetch_text as _fetch_text
from .momw_api_http import COLD_BUDGET as COLD_BUDGET
from .momw_api_http import WARM_BUDGET as WARM_BUDGET
from .momw_api_http import _RUN as _RUN
from .momw_api_http import _run as _run
from .momw_api_http import _enter_transport as _enter_transport
from .momw_api_http import degraded_fallback as degraded_fallback
from .momw_api_http import transport_requests as transport_requests
from .momw_api_http import _degrade as _degrade

from .momw_api_gitlab import GRAPHQL as GRAPHQL
from .momw_api_gitlab import TREE_PAGE as TREE_PAGE
from .momw_api_gitlab import TREE_PAGES as TREE_PAGES
from .momw_api_gitlab import _graphql as _graphql
from .momw_api_gitlab import _offset_cursor as _offset_cursor
from .momw_api_gitlab import _repo_query as _repo_query
from .momw_api_gitlab import _repo as _repo
from .momw_api_gitlab import _tree_from_repo as _tree_from_repo
from .momw_api_gitlab import _ledger_key as _ledger_key
from .momw_api_gitlab import _ledger_get as _ledger_get
from .momw_api_gitlab import _ledger_put as _ledger_put
from .momw_api_gitlab import _blobs_rest as _blobs_rest
from .momw_api_gitlab import _fetch_blobs as _fetch_blobs
from .momw_api_gitlab import _TREE_MEMO as _TREE_MEMO
from .momw_api_gitlab import _tree_rest as _tree_rest
from .momw_api_gitlab import _tree as _tree

# Gates and drivers stub momw_api.<name> (open_url, _graphql, _read_cache,
# CACHE_FILE, ...). A plain re-export would leave the layers calling the
# original, so every facade assignment propagates to the layer that owns
# the name; cross-layer calls go through module attributes for the same
# reason. Each layer's __all__ lists the names it owes the facade.
_OWNERS = {}
for _mod in (_parse, _store, _http, _gitlab):
    for _name in _mod.__all__:
        _OWNERS[_name] = _mod


class _FacadeModule(types.ModuleType):
    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        owner = _OWNERS.get(name)
        if owner is not None:
            setattr(owner, name, value)


sys.modules[__name__].__class__ = _FacadeModule

# Changelog descent transport (brief 53): the two newest files are fetched as
# one batch; a cold run may top up to the cap in a second batch query.
WINDOW = 2
DESCENT_CAP = 8


def discard_partial(path):
    """Remove a half-written download so a failed fetch leaves no residue."""
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


_STALE = threading.local()


def reset_stale():
    """Clear this thread's failed-fetch marker, the per-run tree memo and the
    transport run state (request budget, batch memo, degraded flag) before a
    network job."""
    _STALE.on = False
    _TREE_MEMO.clear()
    _RUN.state = None


def note_stale():
    """Mark this thread's job as serving cached data after a failed fetch
    (brief 59: the site refusal is an explicit degraded, never silent)."""
    _STALE.on = True


def stale_fallback():
    """True when this thread served cached or partial data after a failed fetch.

    The GUI reads it at the end of a job so a silent cache fallback reads as
    a warning instead of a clean refresh.
    """
    return getattr(_STALE, "on", False)


def _pair_result(entry):
    """A cached pair as the list_version result shape."""
    return {
        "version": entry["version"],
        "items": entry["items"],
        "date": entry.get("date", ""),
        "cl_oid": entry.get("cl_oid") or "",
        "error": "",
    }


def pair_known(info):
    """A usable remote pair: version present, item count parsed, no error."""
    return (
        bool(info.get("remote"))
        and info.get("items") is not None
        and not info.get("error")
    )


def changelog_versions(base=None, force=False):
    """Changelog versions, newest first by NUMERIC components.

    Only ^\\d+(\\.\\d+)*\\.toml$ blobs participate: release_notes/ (a tree)
    and .hold files never do.
    """
    names = [
        name[:-5]
        for name, typ in _tree(CHANGELOG_DIR, base, force)
        if typ == "blob" and CHANGELOG_NAME.fullmatch(name)
    ]
    return sorted(names, key=version_key, reverse=True)


# ---------- changelog parses, index and the descent ----------
def _cl_key(br, version):
    return "cl:%s:%s" % (br, version)


def _cached_cl(br, version):
    entry = _read_cache().get(_cl_key(br, version)) or {}
    if entry.get("schema") == SCHEMA and "slugs" in entry:
        return entry["slugs"]
    return None


def _cl_oid(br, version):
    """The mentioning file's blob oid stored beside the parse (brief 02)."""
    entry = _read_cache().get(_cl_key(br, version)) or {}
    if entry.get("schema") == SCHEMA:
        return entry.get("oid") or ""
    return ""


def _cl_cache_put(br, version, slugs, oid):
    raw = _read_cache()
    raw[_cl_key(br, version)] = {
        "schema": SCHEMA, "at": time.time(), "slugs": slugs, "oid": oid,
    }
    _write_cache(raw)


def _cl_path(version):
    return "%s/%s.toml" % (CHANGELOG_DIR, version)


def _index(br):
    entry = _read_cache().get("idx:%s" % br) or {}
    if entry.get("schema") == SCHEMA and "slugs" in entry:
        return entry["slugs"]
    return {}


def _index_merge(br, version, slugs, oid):
    """The persistent slug->version index: a numerically newer mention moves
    an entry; an EQUAL version refreshes date+oid when the fresh parse differs
    (brief 02: an in-place edit keeps the version but moves the file oid).
    Built from already fetched files, it survives runs."""
    raw = _read_cache()
    key = "idx:%s" % br
    book = (raw.get(key) or {}).get("slugs") or {}
    changed = False
    for slug, date in slugs.items():
        old = book.get(slug) or {}
        old_key = version_key(old.get("version"))
        new_key = version_key(version)
        if not old or new_key > old_key or (
            new_key == old_key
            and (date != old.get("date") or oid != old.get("oid"))
        ):
            book[slug] = {"version": version, "date": date, "oid": oid}
            changed = True
    if changed:
        raw[key] = {"schema": SCHEMA, "at": time.time(), "slugs": book}
        _write_cache(raw)


def _resolve_version(slug, versions, br, base, force):
    """(version, date, cl_oid) of the newest changelog mentioning the slug,
    by BATCH descent (brief 53). cl_oid is the blob oid of the file that
    MENTIONS the slug — the descent-resolved file, never the newest window
    file by default (brief 02); it comes from the fetched node, the cl cache
    or the index, wherever the answer came from.

    The WINDOW=2 newest files are fetched as one flat batch query. A cold run
    whose slug is absent and whose index is empty tops up to DESCENT_CAP=8
    files in a second batch query; beyond the cap, an explicit error. A warm
    run never fetches past the window: the persistent index answers. A file
    without the slug is simply skipped.
    """
    idx = _index(br).get(slug)
    run = _run()
    run_cl = run["cl"].setdefault(br, {})
    run_oid = run["cl_oid"].setdefault(br, {})
    # `force` IS the refetch decision: list_version already folded the forced
    # context AND the tree-moved proof into it (brief 78). Re-applying
    # _force_active() here would refetch the window on an unchanged tree.

    def batch(need):
        groups = [("changelogs", [_cl_path(v) for v in need], True)]
        blobs = _fetch_blobs(base, groups)
        for v in need:
            node = blobs.get(_cl_path(v))
            if node is None or node.get("body") is None:
                raise ApiError("changelog missing on %s: %s" % (br, v))
            slugs = parse_changelog(node["body"])
            oid = node.get("oid") or ""
            _cl_cache_put(br, v, slugs, oid)
            _index_merge(br, v, slugs, oid)
            run_cl[v] = slugs
            run_oid[v] = oid
        run["cl_fetched"][br] = run["cl_fetched"].get(br, 0) + len(need)

    def oid_of(version):
        return run_oid.get(version) or _cl_oid(br, version)

    cl_errors = run["cl_errors"].setdefault(br, {})
    want = [
        v
        for v in versions[:WINDOW]
        if v not in run_cl and v not in cl_errors
        and (force or _cached_cl(br, v) is None)
    ]
    if want:
        batch(want)
    for version in versions:
        if version in cl_errors:
            raise ApiError(cl_errors[version])
        slugs = run_cl.get(version)
        if slugs is None:
            slugs = _cached_cl(br, version)
        if slugs is None:
            if idx:
                # Warm budget spent: the index answers, no deeper fetch.
                return idx["version"], idx["date"], idx.get("oid") or ""
            fetched = run["cl_fetched"].get(br, 0)
            if not run["cold"] or fetched >= DESCENT_CAP:
                raise ApiError(
                    "changelog descent cap %d reached: %s not found"
                    % (DESCENT_CAP, slug)
                )
            top = [
                v
                for v in versions[WINDOW:DESCENT_CAP]
                if v not in run_cl and _cached_cl(br, v) is None
            ]
            if not top:
                raise ApiError("slug not found in %s changelogs: %s" % (br, slug))
            batch(top)
            slugs = run_cl.get(version) or _cached_cl(br, version)
            if slugs is None:
                raise ApiError("changelog missing on %s: %s" % (br, version))
        if slug in slugs:
            return version, slugs[slug], oid_of(version)
        if idx and version_key(version) <= version_key(idx["version"]):
            return idx["version"], idx["date"], idx.get("oid") or ""
    if idx:
        return idx["version"], idx["date"], idx.get("oid") or ""
    raise ApiError("slug not found in %s changelogs: %s" % (br, slug))


# ---------- the site card index (brief 59) ----------
def _lists_page(base=None):
    """Fetch and parse the site /lists/ index: one HTML document per refresh.

    The parsed cards are cached by refresh_catalog under the site-keyed
    catalog record; this helper never stores a page body.
    """
    url = site_base(base).rstrip("/") + LISTS_PAGE
    return _meta_from_body(_fetch_text(url))


def list_version(slug, force=False, cached_only=False, base=None):
    """Newest build pair of ONE list: {version, items, date, cl_oid, error}.

    version "" / items None mean UNKNOWN; error carries the reason for a
    tooltip. The version comes from the GitLab changelog descent, the item
    count from the site card cached with the catalog (brief 59), cl_oid is
    the mentioning file's blob oid (brief 02). No fallback of any kind: a
    missing slug, an uncached card or the descent cap is an explicit error,
    never a guess.
    """
    base = _base(base)
    br = branch_of(base)
    key = "pair:%s:%s" % (br, slug)
    raw = _read_cache()
    entry = raw.get(key) or {}
    valid = entry.get("schema") == SCHEMA and "version" in entry and "items" in entry
    if cached_only:
        if valid:
            return _pair_result(entry)
        return {
            "version": "", "items": None, "date": "", "cl_oid": "",
            "error": "changelog not cached",
        }
    if not force and not _force_active() and valid:
        return _pair_result(entry)
    try:
        old_tree_oid = _ledger_get(br, CHANGELOG_DIR)
        _enter_transport(old_tree_oid is None)
        versions = changelog_versions(base, force)
        if not versions:
            raise ApiError("no changelog versions on %s" % br)
        # The tree oid proves changelog freshness: a forced run refetches the
        # window only when the tree actually moved (brief 53).
        refetch = (force or _force_active()) and (
            _ledger_get(br, CHANGELOG_DIR) != old_tree_oid
        )
        version, date, cl_oid = _resolve_version(slug, versions, br, base, refetch)
        card = info_for(slug, base)
        if not card:
            raise ApiError("site card not cached: %s" % slug)
        items = card.get("mod_count")
        if items is None:
            raise ApiError("site card carries no mod count: %s" % slug)
    except ApiError as exc:
        return {
            "version": "", "items": None, "date": "", "cl_oid": "",
            "error": str(exc),
        }
    except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
        return {
            "version": "", "items": None, "date": "", "cl_oid": "",
            "error": brief_error(exc),
        }
    pair = {
        "schema": SCHEMA,
        "at": time.time(),
        "version": version,
        "items": items,
        "date": date,
        "cl_oid": cl_oid,
    }
    # Re-read: the descent wrote changelog parses and the index while this
    # call ran; a stale snapshot would clobber them.
    raw = _read_cache()
    raw[key] = pair
    _write_cache(raw)
    return _pair_result(pair)


def current_pair(slug):
    """The complete remote triple for one list, or None when unknown."""
    info = list_version(slug)
    if info.get("error") or not info.get("version") or info.get("items") is None:
        return None
    return {
        "version": info["version"],
        "items": info["items"],
        "cl_oid": info.get("cl_oid") or "",
    }


def list_url(slug, base=None):
    """Human-facing site page of the list; the site follows the source toggle
    (brief 59 restores the pre-brief-51 link: the slug is the site's own)."""
    return "%s/lists/%s/" % (site_base(base).rstrip("/"), slug)


# ---------- stamps ----------
def _stamp_book(raw):
    """installed_versions keyed by site; a legacy flat map is release's.

    Each site keeps its own per-pack stamps, so a site switch compares against
    that site's recorded pair; the one cross-site read is the synced-pair
    adoption in update_status (owner 12-14). Entries are triples
    {"version": ..., "items": ..., "cl_oid": ..., "count_rule": "site"};
    legacy bare strings, rule-less, raw-rule and oid-less pairs stay readable
    (KEEP list) and rebase once.
    """
    versions = raw.get("installed_versions") or {}
    if versions and all(isinstance(v, str) for v in versions.values()):
        return {"release": dict(versions)}
    return versions


def installed_version(pack):
    """Stamp recorded for ONE pack on the ACTIVE site; None when unrecorded."""
    book = _stamp_book(_read_cache())
    return (book.get(site_mode()) or {}).get(pack)


def mark_installed(pack, pair=None):
    """Record the active site's (version, items, cl_oid) triple for one pack.

    Only a complete pair is written. An unknown remote leaves the old stamp
    alone: a failed parse never records a guess. The caller passes the pair
    captured at the START of the update run (brief 27), oid included.
    """
    if pair is None:
        pair = current_pair(pack)
    if not pair or not pair.get("version") or pair.get("items") is None:
        return installed_version(pack)
    raw = _read_cache()
    book = _stamp_book(raw)
    site = site_mode()
    stamps = book.get(site) or {}
    stamps[pack] = {
        "version": str(pair["version"]),
        "items": int(pair["items"]),
        "cl_oid": str(pair.get("cl_oid") or ""),
        "count_rule": "site",
    }
    book[site] = stamps
    raw["installed_versions"] = book
    _write_cache(raw)
    return stamps[pack]


def recorded_version(pack):
    """The version the older-than-installed check ranks the site against.

    The active site's stamp wins; a pack stamped only on the other site
    compares against that stamp, so a switch to an older branch still reads
    Up to date. The pair rule keeps deciding everything else.
    """
    stamp = installed_version(pack)
    if stamp is None:
        book = _stamp_book(_read_cache())
        other = "release" if site_mode() == "beta" else "beta"
        stamp = (book.get(other) or {}).get(pack)
    if isinstance(stamp, dict):
        return str(stamp.get("version") or "")
    return str(stamp or "")


def _legacy_stamp(stamp):
    """A stamp predating the site count rule (brief 59; the brief-51 raw-rule
    stamps rebase the same way the rule-less ones did)."""
    return stamp is not None and (
        not isinstance(stamp, dict) or stamp.get("count_rule") != "site"
    )


def _pair_equal(stamp, version, items, cl_oid):
    """A stamp holding exactly this (version, items, cl_oid) triple.

    An oid-less stamp never proves identity (brief 02): the one-time rebase
    in update_status adopts the remote oid first, the cross-site adoption
    refuses such a stamp outright.
    """
    return (
        isinstance(stamp, dict)
        and str(stamp.get("version") or "") == version
        and stamp.get("items") == items
        and bool(stamp.get("cl_oid"))
        and stamp.get("cl_oid") == cl_oid
    )


def update_status(pack=None, force=False, cached_only=False):
    """Per-pack verdict under the ONE pair rule, identical on both sources.

    available = the remote triple (version, items, cl_oid) is complete AND
    differs from the recorded stamp AND is not older than the recorded
    version; growth and shrinkage of the item count both trigger at the same
    version, and so does an in-place changelog edit that only moves the
    mentioning file's blob oid (brief 02). An older remote reads Up to date:
    umo only updates, never downgrades (owner 12-08). No stamp means unknown,
    so Update is offered. A parse or fetch failure is never available and
    never Up to date: error carries the reason for the warn state.

    One-time rebase (brief 51 pattern, brief 59 site rule, brief 02 oid): a
    legacy stamp at the SAME version adopts the site items silently, and an
    oid-less site-rule stamp at the SAME (version, items) adopts the remote
    oid once, so the schema switches raise no phantom Update badge; a
    differing version keeps the normal verdict, so real updates are never
    suppressed.

    Cross-site sync (owner 12-14): a remote triple equal to the OTHER site's
    site-rule stamp (oid included) means the branches carry the same data, so
    the triple is adopted as the active site's stamp and the pack reads Up to
    date. An oid-less other-site stamp cannot prove identity: no adoption.
    """
    remote = (
        list_version(pack, force=force, cached_only=cached_only)
        if pack
        else {"version": "", "items": None, "date": "", "cl_oid": "", "error": ""}
    )
    stamp = installed_version(pack) if pack else None
    got = remote.get("version") or ""
    items = remote.get("items")
    cl_oid = remote.get("cl_oid") or ""
    error = remote.get("error") or ""
    known = bool(got) and items is not None and not error
    if pack and known and _legacy_stamp(stamp):
        local_version = (
            str(stamp.get("version") or "") if isinstance(stamp, dict) else str(stamp)
        )
        if local_version == got:
            stamp = mark_installed(
                pack, {"version": got, "items": items, "cl_oid": cl_oid}
            )
    if (
        pack and known and isinstance(stamp, dict)
        and stamp.get("count_rule") == "site" and not stamp.get("cl_oid")
        and str(stamp.get("version") or "") == got and stamp.get("items") == items
    ):
        # One-time oid rebase (brief 02): the stamp predates changelog
        # identity; at an equal (version, items) it adopts the remote oid
        # silently instead of raising a phantom Update badge.
        stamp = mark_installed(
            pack, {"version": got, "items": items, "cl_oid": cl_oid}
        )
    same = _pair_equal(stamp, got, items, cl_oid)
    if pack and known and not same:
        book = _stamp_book(_read_cache())
        other = "release" if site_mode() == "beta" else "beta"
        other_stamp = (book.get(other) or {}).get(pack)
        if (
            _pair_equal(other_stamp, got, items, cl_oid)
            and other_stamp.get("count_rule") == "site"
        ):
            # The branches synced: the installed content already matches this
            # site's offer, so record it here instead of offering Update.
            stamp = mark_installed(
                pack, {"version": got, "items": items, "cl_oid": cl_oid}
            )
            same = True
    if isinstance(stamp, dict):
        local = str(stamp.get("version") or "")
    else:
        local = str(stamp or "")
    recorded = recorded_version(pack) if pack else ""
    older = known and recorded and version_key(got) < version_key(recorded)
    return {
        "available": known and not older and not same,
        "local": local,
        "remote": got,
        "items": items,
        "date": remote.get("date") or "",
        "error": error,
        "mode": site_mode(),
    }


def version_verdict(pack):
    """Up-to-date precondition for navigation and every configurator run.

    clean = the known remote pair equals the stamp, or the remote version is
    older than the recorded one (umo never downgrades); debt = the pair
    inequality fires otherwise; unknown = no valid cached pair at all. The
    cached-only read decides by the cache even when a fresh fetch failed: a
    network failure never erases a valid pair, and UNKNOWN means absence, not
    a failed attempt over good data.
    """
    if not pack:
        return "clean"
    # The gate applies only to INSTALLED packs, judged from disk exactly like
    # the cards (mods_dir/<pack>): an uninstalled pack has no stamp and would
    # otherwise read debt and block Next with "update" while its card offers
    # Install. Configurator runs for a missing folder fail on their own.
    from .settings import Settings

    mods_dir = Settings()["mods_dir"] or ""
    if not mods_dir or not (Path(mods_dir) / pack).is_dir():
        return "clean"
    info = update_status(pack, cached_only=True)
    known = pair_known(info)
    if not known:
        return "unknown"
    return "debt" if info.get("available") else "clean"


# ---------- the catalog ----------
def catalog_key(base=None):
    """The card cache is keyed by SITE (brief 59): the site index is the
    source, the GitLab build number does not invalidate a card."""
    return "catalog:" + site_base(base).rstrip("/")


def _catalog_entry(base=None):
    """The schema-valid catalog record of one site, or {}."""
    entry = _read_cache().get(catalog_key(base)) or {}
    if entry.get("schema") != SCHEMA:
        return {}
    return entry


def catalog(base=None):
    """Cached catalog only, never touches the network."""
    return _catalog_entry(base).get("entries") or {}


def required_version(base=None):
    """The source's OpenMW requirement cached with the catalog; None = unknown."""
    return _catalog_entry(base).get("required_openmw") or None


def requirement_fetched(base=None):
    """True when this site's index was fetched at all (catalog cached).

    Lets the GUI tell "not requested yet" (pending) from "fetched but the
    callout did not parse" (failed), the brief-29 badge distinction.
    """
    return bool(_catalog_entry(base))


def info_for(slug, base=None):
    """One cached entry, or {} when the slug was never seen."""
    return catalog(base).get(slug) or {}


def refresh_catalog(base=None, force=False, progress=None):
    """Build the catalog from the site /lists/ index (brief 59).

    Cards (slug/name/description/mod_count) come from ONE HTML fetch of the
    active site's index; the published set is what the site advertises (wip
    lists are not published there). GitLab provides only the OpenMW callout
    and the changelog tree + window batch for the lazy version descent. A
    slug that disappears upstream is kept with stale=True.

    Transport: the site HTML fetch runs in a worker PARALLEL to the first
    GraphQL query (its cold DNS+TLS hides under the query). Cold = one
    combined GraphQL query (callout + tree) then one batch query (the K=2
    newest changelogs). Warm forced = one query (callout content + tree oid)
    plus at most one content query when the tree moved or a window parse is
    missing. A warm non-forced read answers from the cache alone: the
    auto-check stays offline. A site refusal with a valid cached catalog is
    an explicit degraded (note_stale); without one, a loud error.
    """
    base = _base(base)
    br = branch_of(base)
    previous = _catalog_entry(base).get("entries") or {}
    if not force and not _force_active() and previous:
        return previous
    if progress:
        progress(0, 1, "list index")
    # The site index and GraphQL q1 are independent: the cards fetch runs in
    # a worker while q1 flies, so the site's cold DNS+TLS handshake hides
    # under the query instead of adding a serial round-trip. open_url and
    # read_body are abort-safe from any thread; the result (or its exception)
    # is re-raised HERE so note_stale marks the job's own thread.
    box = {}

    def site_work():
        try:
            box["meta"] = _lists_page(base)
        except Exception as exc:
            box["error"] = exc

    worker = threading.Thread(target=site_work, daemon=True)
    worker.start()
    old_tree_oid = _ledger_get(br, CHANGELOG_DIR)
    cold = old_tree_oid is None
    _enter_transport(cold)
    groups = [("docs", [VERSION_PATH], True)]
    try:
        try:
            repo = _repo(br, groups, tree_path=CHANGELOG_DIR)
            tree_entries, tree_oid, complete = _tree_from_repo(repo)
            if not complete:
                raise ApiError(
                    "tree listing exceeds %d entries: %s"
                    % (TREE_PAGE * TREE_PAGES, CHANGELOG_DIR)
                )
            docs = {
                n["path"]: n for n in (repo.get("docs") or {}).get("nodes") or []
            }
            callout_body = (docs.get(VERSION_PATH) or {}).get("rawTextBlob")
            _ledger_put(
                br,
                dict(
                    {CHANGELOG_DIR: tree_oid},
                    **{p: n.get("oid") for p, n in docs.items()},
                ),
            )
        except (ApiError, urllib.error.URLError, OSError):
            _degrade()
            tree_entries, tree_oid, oids = _tree_rest(base, CHANGELOG_DIR)
            _ledger_put(br, dict(oids, **{CHANGELOG_DIR: tree_oid}))
            callout_body = _fetch_text(raw_url(VERSION_PATH, base))
    finally:
        worker.join()
    if "error" in box:
        exc = box["error"]
        if previous and isinstance(exc, (urllib.error.URLError, OSError)):
            note_stale()
            return previous
        if isinstance(exc, ApiError):
            raise exc
        raise ApiError(brief_error(exc)) from exc
    meta = box["meta"]
    raw = _read_cache()
    raw["tree:%s:%s" % (br, CHANGELOG_DIR)] = {
        "schema": SCHEMA, "at": time.time(), "entries": tree_entries,
    }
    _write_cache(raw)
    _TREE_MEMO[(base, CHANGELOG_DIR)] = tree_entries

    versions = changelog_versions(base)
    if not versions:
        raise ApiError("no changelog versions on %s" % br)
    batch_needed = cold or tree_oid != old_tree_oid or any(
        _cached_cl(br, v) is None for v in versions[:WINDOW]
    )
    if batch_needed:
        blobs = _fetch_blobs(
            base, [("changelogs", [_cl_path(v) for v in versions[:WINDOW]], True)]
        )
        run_cl = _run()["cl"].setdefault(br, {})
        run_oid = _run()["cl_oid"].setdefault(br, {})
        for v in versions[:WINDOW]:
            node = blobs.get(_cl_path(v))
            if node is None or node.get("body") is None:
                continue
            try:
                slugs = parse_changelog(node["body"])
            except ApiError as exc:
                # A broken changelog must not kill the catalog refresh: the
                # per-slug descent re-raises this reason for its own warn.
                _run()["cl_errors"].setdefault(br, {})[v] = str(exc)
                continue
            oid = node.get("oid") or ""
            _cl_cache_put(br, v, slugs, oid)
            _index_merge(br, v, slugs, oid)
            run_cl[v] = slugs
            run_oid[v] = oid
        _run()["cl_fetched"][br] = _run()["cl_fetched"].get(br, 0) + sum(
            1 for v in versions[:WINDOW] if _cl_path(v) in blobs
        )

    entries = {}
    for slug, page in meta.items():
        payload = "%s\n%s\n%d" % (
            page["name"], page["description"], page["mod_count"]
        )
        entries[slug] = {
            "slug": slug,
            "name": page["name"],
            "description": page["description"],
            "mod_count": page["mod_count"],
            "fingerprint": hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16],
            "stale": False,
        }
    for slug, old in previous.items():
        if slug not in entries:
            kept = dict(old)
            kept["stale"] = True
            entries[slug] = kept

    required = parse_required(callout_body) or ""
    # Re-read: the batch wrote changelog parses and the index while this call
    # ran; a stale snapshot would clobber them.
    raw = _read_cache()
    raw[catalog_key(base)] = {
        "schema": SCHEMA,
        "at": time.time(),
        "entries": entries,
        "required_openmw": required,
    }
    _write_cache(raw)
    return entries


def main():
    ap = argparse.ArgumentParser(
        description="MOMW catalog cache (site cards + GitLab changelogs)"
    )
    ap.add_argument("--beta", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--slug")
    ap.add_argument("--mark", action="store_true")
    ap.add_argument("--refresh", action="store_true", help="rebuild the catalog cache")
    args = ap.parse_args()
    base = BETA if args.beta else current_base()
    if args.mark:
        if not args.slug:
            ap.error("--mark needs --slug <pack>")
        print("installed version recorded:", mark_installed(args.slug))
        return
    status = update_status(args.slug, force=args.force)
    print(
        "list version: %s, %s mod(s) (%s)"
        % (
            status["remote"] or "?",
            status["items"] if status["items"] is not None else "?",
            status["date"][:10] or "unknown",
        )
    )
    if status["error"]:
        print("version unknown:", status["error"])
    print(
        "local version: %s -> update available: %s"
        % (status["local"] or "unknown", status["available"])
    )
    print(
        "transport: %s, %d GraphQL request(s)"
        % (
            "REST fallback (degraded)" if degraded_fallback() else "GraphQL",
            transport_requests(),
        )
    )
    if args.slug:
        print("cached:", info_for(args.slug, base=base))
        return
    if args.refresh:
        before = catalog(base)
        after = refresh_catalog(base=base, force=True)
        diff = changed(before, after)
        for kind in ("added", "updated", "removed"):
            if diff[kind]:
                print("%s: %s" % (kind, ", ".join(diff[kind])))
    entries = catalog(base)
    if not entries:
        print("catalog empty - run with --refresh")
        return
    print("%-32s %5s %-16s %s" % ("SLUG", "MODS", "FINGERPRINT", "NAME"))
    for slug, info in sorted(entries.items()):
        print(
            "%-32s %5d %-16s %s%s"
            % (
                slug,
                info.get("mod_count", 0),
                info.get("fingerprint", ""),
                info.get("name") or "-",
                "  [stale]" if info.get("stale") else "",
            )
        )


if __name__ == "__main__":
    main()