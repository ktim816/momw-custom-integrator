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

Stdlib only, no authentication.
"""

import argparse
import base64
import contextlib
import hashlib
import html
import json
import re
import socket
import ssl
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .atomic import atomic_write_text
from .config import STATE_FILE
import gzip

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
USER_AGENT = "momw-custom-integrator/1.0 (+https://gitlab.com/modding-openmw)"

# Bump when the cached parse shape changes: entries without this key (or with
# an older one) are stale, refetched once and rewritten small. The cache holds
# the parse result, never a page body. Schema 6 (brief 59): cards come from
# the site index; the GitLab list-file parses, their sha-ledger entries and
# the branch+build catalog records are dropped once on the first read.
# Schema 7 (brief 02): changelog identity — the cl/idx/pair records carry the
# mentioning file's blob oid; schema-6 entries refetch once and rewrite.
SCHEMA = 7

# Changelog descent transport (brief 53): the two newest files are fetched as
# one batch; a cold run may top up to the cap in a second batch query.
WINDOW = 2
DESCENT_CAP = 8

# GraphQL transport (brief 53). The tree connection clamps first: to 100, so
# TREE_PAGES aliased offset pages ride ONE flat query; the offset cursors are
# base64 of the entry offset (verified against the live endCursor). Beyond
# TREE_PAGES * TREE_PAGE entries the listing is an explicit error and the
# REST fallback paginates without limit.
GRAPHQL = "https://gitlab.com/api/graphql"
TREE_PAGE = 100
TREE_PAGES = 4
COLD_BUDGET = 3
WARM_BUDGET = 2

CHANGELOG_NAME = re.compile(r"\d+(\.\d+)*\.toml")
# Only the requirement callout may match, never the pack descriptions.
_REQUIRED_OPENMW = re.compile(r"now\s+require\s+OpenMW\s+(\d+)\.(\d+)", re.I)

# The site /lists/ card grid (brief 59, restored from the pre-brief-51 code):
# listtitle anchor href = slug, listdesc = description, listcount = mod count.
_LIST_CARD = re.compile(
    r'<div\s+class="listtitle">\s*<a[^>]*href="/lists/([^"/]+)/?"[^>]*>(.*?)</a>\s*</div>'
    r'\s*<div\s+class="listdesc">(.*?)</div>'
    r'\s*<div\s+class="listcount">\s*(\d+)\s*</div>',
    re.S,
)
_LIST_TITLE = re.compile(
    r'<div\s+class="listtitle">\s*<a[^>]*href="/lists/([^"/]+)/?"', re.I
)


class ApiError(RuntimeError):
    pass


def brief_error(exc):
    """Short human reason for a failed request: no errno, no urlopen wrapper,
    no URL (owner 12-09). Unknown exceptions keep their own message."""
    if isinstance(exc, urllib.error.HTTPError):
        return "HTTP %s" % exc.code
    reason = getattr(exc, "reason", None)
    if isinstance(reason, socket.gaierror) or isinstance(exc, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(reason, ConnectionRefusedError):
        return "connection refused"
    if isinstance(reason, ssl.SSLError):
        return "TLS handshake failed"
    if isinstance(reason, (socket.timeout, TimeoutError)) or isinstance(
        exc, (socket.timeout, TimeoutError)
    ):
        return "timed out"
    if isinstance(reason, OSError):
        return reason.strerror or "network error"
    if isinstance(exc, urllib.error.URLError):
        return str(reason) if reason is not None else "network error"
    return str(exc)


def discard_partial(path):
    """Remove a half-written download so a failed fetch leaves no residue."""
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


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


# getaddrinfo ignores the socket timeout, so the open (DNS + connect + TLS +
# response headers) runs in a daemon thread joined for CONNECT_DEADLINE_S.
# Once it returns, the transfer is bounded only by the per-recv socket timeout:
# a slow download is never cut mid-stream (owner 12-09).
CONNECT_DEADLINE_S = 30


def open_url(req, timeout, connect_s=None):
    """urlopen with a connect-phase deadline; URLError on connect timeout so
    every existing OSError/URLError handler keeps working."""
    if connect_s is None:
        connect_s = CONNECT_DEADLINE_S
    if _ABORT.is_set():
        raise urllib.error.URLError("network connection lost")
    box = []

    def work():
        try:
            box.append(urllib.request.urlopen(req, timeout=timeout))
        except Exception as exc:
            box.append(exc)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    deadline = time.monotonic() + connect_s
    while not box:
        thread.join(0.2)
        if _ABORT.is_set():
            raise urllib.error.URLError("network connection lost")
        if time.monotonic() >= deadline:
            raise urllib.error.URLError("connect timed out after %d s" % connect_s)
    result = box[0]
    if isinstance(result, Exception):
        raise result
    return result


_ABORT = threading.Event()
_LIVE = set()
_LIVE_LOCK = threading.Lock()


def abort_requests():
    """Network lost: interrupt every in-flight connect and read at once.

    shutdown() is what wakes a blocked recv; close() alone leaves the reading
    thread parked until its socket timeout (owner 12-09).
    """
    _ABORT.set()
    with _LIVE_LOCK:
        live = list(_LIVE)
    for resp in live:
        raw = getattr(getattr(resp, "fp", None), "raw", None)
        sock = getattr(raw, "_sock", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def reset_abort():
    """Network restored: new requests fail on their own merits again."""
    _ABORT.clear()


# Above any legitimate catalog response; an unbounded read could exhaust
# the 8 GiB host.
MAX_BODY = 64 * 1024 * 1024


def read_body(resp):
    """resp.read() registered for abort_requests, so a lost network surfaces
    as one short reason instead of an EOF or errno surprise mid-transfer.
    A body over MAX_BODY fails with a short reason instead of being read."""
    with _LIVE_LOCK:
        _LIVE.add(resp)
    try:
        raw = resp.read(MAX_BODY + 1)
    except Exception as exc:
        if _ABORT.is_set():
            raise urllib.error.URLError("network connection lost") from exc
        raise
    finally:
        with _LIVE_LOCK:
            _LIVE.discard(resp)
    if _ABORT.is_set():
        raise urllib.error.URLError("network connection lost")
    if len(raw) > MAX_BODY:
        raise urllib.error.URLError("response too large")
    return raw


def _get(url, timeout=10, accept="application/json"):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Encoding": "gzip",
        },
    )
    with open_url(req, timeout) as resp:
        payload = read_body(resp)
        if resp.headers.get("Content-Encoding") == "gzip":
            payload = gzip.decompress(payload)
        return payload.decode("utf-8", "replace")


def _get_json(url, timeout=10):
    return json.loads(_get(url, timeout=timeout))


_FORCE = threading.local()


def _force_active():
    return getattr(_FORCE, "on", False)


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


def _fetch_text(url):
    """GET one document as text, transparently decompressing gzip."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "gzip",
        },
    )
    with open_url(request, timeout=10) as reply:
        payload = read_body(reply)
        if reply.headers.get("Content-Encoding") == "gzip":
            payload = gzip.decompress(payload)
        return payload.decode("utf-8", "replace")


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


# ---------- transport run state (brief 53) ----------
_RUN = threading.local()


def _run():
    state = getattr(_RUN, "state", None)
    if state is None:
        state = {
            "req": 0, "budget": None, "cold": False, "degraded": False,
            "cl": {}, "cl_oid": {}, "cl_fetched": {}, "cl_errors": {},
        }
        _RUN.state = state
    return state


def _enter_transport(cold):
    """The first transport entry of a run pins its budget: cold <= COLD_BUDGET
    GraphQL queries, warm <= WARM_BUDGET. Later calls in the same run share it."""
    run = _run()
    if run["budget"] is None:
        run["cold"] = bool(cold)
        run["budget"] = COLD_BUDGET if cold else WARM_BUDGET


def degraded_fallback():
    """True when this run engaged the REST fallback for repository data.
    The GUI and the CLI report it explicitly; it is never a silent stale."""
    return _run()["degraded"]


def transport_requests():
    """GraphQL queries issued by this run. The REST fallback is degraded and
    exempt from the GraphQL budget: tree + ledger + raw cannot fit it."""
    return _run()["req"]


def _degrade():
    _run()["degraded"] = True


def _graphql(query, variables):
    """One anonymous GraphQL POST. Counts against the run budget; a breach
    is an explicit error, never an extra request."""
    run = _run()
    if run["budget"] is not None and run["req"] >= run["budget"]:
        raise ApiError(
            "GraphQL transport budget exceeded: %d requests on a %s run"
            % (run["budget"], "cold" if run["cold"] else "warm")
        )
    run["req"] += 1
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL,
        data=payload,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with open_url(req, timeout=30) as resp:
        doc = json.loads(read_body(resp).decode("utf-8", "replace"))
    if doc.get("errors"):
        raise ApiError(
            "GraphQL: %s"
            % "; ".join(str(e.get("message"))[:120] for e in doc["errors"])
        )
    data = doc.get("data")
    if not isinstance(data, dict):
        raise ApiError("GraphQL: empty response")
    return data


def _offset_cursor(offset):
    return base64.b64encode(str(offset).encode("ascii")).decode("ascii")


def _repo_query(ref, groups, tree_path=None, project=PROJECT):
    """The flat query shape: aliased blobs groups + aliased tree pages at one
    repository level. groups = [(alias, paths, content)]; paths travel as
    variables named after their alias. project selects the repository
    (fullPath); the catalog default is the momw.com data repo."""
    var_defs = ["$fullPath: ID!", "$ref: String!"]
    variables = {"fullPath": project, "ref": ref}
    fields = []
    for alias, paths, content in groups:
        if not paths:
            continue
        var_defs.append("$%s: [String!]!" % alias)
        variables[alias] = list(paths)
        node_fields = "path oid rawTextBlob" if content else "path oid"
        fields.append(
            "%s: blobs(paths: $%s, ref: $ref) { nodes { %s } }"
            % (alias, alias, node_fields)
        )
    if tree_path:
        var_defs.append("$treePath: String!")
        variables["treePath"] = tree_path
        for i in range(TREE_PAGES):
            after = "" if i == 0 else ', after: "%s"' % _offset_cursor(i * TREE_PAGE)
            extra = " trees { nodes { name } } lastCommit { sha }" if i == 0 else ""
            fields.append(
                't%d: tree(path: $treePath, ref: $ref) { blobs(first: %d%s) '
                "{ nodes { name } pageInfo { hasNextPage endCursor } }%s }"
                % (i, TREE_PAGE, after, extra)
            )
    query = "query(%s) { project(fullPath: $fullPath) { repository { %s } } }" % (
        ", ".join(var_defs), " ".join(fields),
    )
    return query, variables


def _repo(ref, groups, tree_path=None, project=PROJECT):
    query, variables = _repo_query(ref, groups, tree_path, project=project)
    data = _graphql(query, variables)
    repo = (data.get("project") or {}).get("repository")
    if not isinstance(repo, dict):
        raise ApiError("GraphQL: repository unavailable for %s" % ref)
    return repo


def _tree_from_repo(repo):
    """([(name, type)], tree oid, complete) from the aliased tree pages."""
    entries = []
    oid = None
    for i in range(TREE_PAGES):
        page = repo.get("t%d" % i)
        if not page:
            break
        blobs = page.get("blobs") or {}
        entries.extend((n["name"], "blob") for n in blobs.get("nodes") or [])
        if i == 0:
            entries.extend(
                (n["name"], "tree")
                for n in (page.get("trees") or {}).get("nodes") or []
            )
            oid = (page.get("lastCommit") or {}).get("sha")
        info = blobs.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            return entries, oid, True
        if info.get("endCursor") != _offset_cursor((i + 1) * TREE_PAGE):
            raise ApiError("tree cursor drift at offset %d" % ((i + 1) * TREE_PAGE))
    return entries, oid, False


# ---------- sha-ledger (brief 53) ----------
def _ledger_key(br, path):
    return "oid:%s:%s" % (br, path)


def _ledger_get(br, path):
    entry = _read_cache().get(_ledger_key(br, path)) or {}
    if entry.get("schema") == SCHEMA and entry.get("oid"):
        return entry["oid"]
    return None


def _ledger_put(br, oids):
    """Record branch+path -> oid for every fetched path. REST raw bodies have
    no git oid: their ledger value is the content sha256, so the next GraphQL
    warm check sees one change and rewrites real oids (self-healing)."""
    if not oids:
        return
    raw = _read_cache()
    now = time.time()
    for path, oid in oids.items():
        if oid:
            raw[_ledger_key(br, path)] = {"schema": SCHEMA, "at": now, "oid": oid}
    _write_cache(raw)


# ---------- blob batches ----------
def _blobs_rest(base, paths):
    """REST fallback bodies: one raw GET per path; a missing file is absent
    from the result, exactly like a missing GraphQL node."""
    out = {}
    for path in paths:
        try:
            body = _fetch_text(raw_url(path, base))
        except (urllib.error.URLError, OSError):
            continue
        out[path] = {
            "oid": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "body": body,
        }
    return out


def _fetch_blobs(base, groups):
    """{path: {oid, body}} for the requested groups, GraphQL first, REST
    fallback degraded. Every fetched path lands in the sha-ledger."""
    br = branch_of(base)
    try:
        repo = _repo(br, groups)
        out = {}
        for alias, _paths, _content in groups:
            for node in (repo.get(alias) or {}).get("nodes") or []:
                out[node["path"]] = {
                    "oid": node.get("oid"),
                    "body": node.get("rawTextBlob"),
                }
    except (ApiError, urllib.error.URLError, OSError):
        _degrade()
        out = _blobs_rest(base, [p for _a, paths, _c in groups for p in paths])
    _ledger_put(br, {p: v["oid"] for p, v in out.items()})
    return out


# ---------- GitLab tree listing ----------
# One listing per (base, path) per run: the catalog and every slug's descent
# share it, so a forced job reads the changelog index once, not once per slug.
_TREE_MEMO = {}


def _tree_rest(base, path):
    """REST fallback listing: paginated API v4 tree (gzip via _get_json).
    Returns (entries, composite tree oid, {path: blob oid}); the per-blob ids
    are the ledger, the composite sha stands in for the GraphQL tree oid."""
    br = branch_of(base)
    entries = []
    oids = {}
    page = 1
    while True:
        url = "%s?%s" % (
            TREE_API,
            urllib.parse.urlencode(
                {"ref": br, "path": path, "per_page": 100, "page": page}
            ),
        )
        batch = _get_json(url)
        if not isinstance(batch, list):
            raise ApiError("tree listing: unexpected response for %s" % path)
        for e in batch:
            entries.append([e["name"], e["type"]])
            if e["type"] == "blob" and e.get("id"):
                oids["%s/%s" % (path, e["name"])] = e["id"]
        if len(batch) < 100:
            break
        page += 1
    composite = hashlib.sha256(
        json.dumps(sorted(oids.items())).encode("utf-8")
    ).hexdigest()
    return entries, composite, oids


def _tree(path, base=None, force=False):
    """[(name, type)] of one repo directory; cached parse result. GraphQL
    first (tree oid = lastCommit sha); the REST fallback writes the blob-oid
    ledger and marks the run degraded."""
    base = _base(base)
    br = branch_of(base)
    memo_key = (base, path)
    if memo_key in _TREE_MEMO:
        return _TREE_MEMO[memo_key]
    key = "tree:%s:%s" % (br, path)
    raw = _read_cache()
    entry = raw.get(key) or {}
    valid = entry.get("schema") == SCHEMA and "entries" in entry
    if _cache_fresh(entry, valid, TTL, force):
        _TREE_MEMO[memo_key] = entry["entries"]
        return entry["entries"]
    try:
        repo = _repo(br, [], tree_path=path)
        entries, oid, complete = _tree_from_repo(repo)
        if not complete:
            raise ApiError(
                "tree listing exceeds %d entries: %s"
                % (TREE_PAGE * TREE_PAGES, path)
            )
        _ledger_put(br, {path: oid})
    except (ApiError, urllib.error.URLError, OSError):
        _degrade()
        entries, oid, oids = _tree_rest(base, path)
        _ledger_put(br, dict(oids, **{path: oid}))
    raw = _read_cache()
    raw[key] = {"schema": SCHEMA, "at": time.time(), "entries": entries}
    _write_cache(raw)
    _TREE_MEMO[memo_key] = entries
    return entries


def version_key(text):
    """Numeric order of a dotted version, for comparisons and the descent."""
    return tuple(int(x) for x in re.findall(r"\d+", str(text or "")))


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
def parse_changelog(body):
    """{slug: newest date} over the structured log_entry fields only.

    The prose text and its template tags are never parsed.
    """
    try:
        doc = tomllib.loads(body)
    except tomllib.TOMLDecodeError as exc:
        raise ApiError("changelog: invalid TOML (%s)" % exc) from exc
    out = {}
    for entry in doc.get("log_entry") or []:
        if not isinstance(entry, dict):
            continue
        date = str(entry.get("date") or "")
        for slug in entry.get("modlists") or []:
            if slug and date > out.get(slug, ""):
                out[slug] = date
    return out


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
    force = force or _force_active()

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
def _text(fragment):
    """Strip inline markup and entities from a page fragment."""
    return html.unescape(re.sub(r"<[^>]+>", "", fragment or "")).strip()


def _meta_from_body(body):
    """{slug: {name, description, mod_count}} of the /lists/ card grid.

    Every declared listtitle row must parse as a full card: a partial parse
    means the page format drifted, which is a loud error, never a guess.
    """
    out = {}
    for slug, name, desc, count in _LIST_CARD.findall(body or ""):
        if slug == "add":
            continue
        try:
            number = int(count)
        except (TypeError, ValueError):
            number = 0
        out[slug] = {
            "name": _text(name),
            "description": _text(desc),
            "mod_count": number,
        }
    declared = len([s for s in _LIST_TITLE.findall(body or "") if s != "add"])
    if not out:
        raise ApiError("/lists/: no list rows parsed")
    if len(out) != declared:
        raise ApiError(
            "/lists/: %d rows declared but %d parsed" % (declared, len(out))
        )
    return out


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


def parse_required(body):
    """The engine requirement from the version callout, or None.

    The version is literal text in the template; the {% url %} tag sits in
    the link only and is never parsed.
    """
    m = _REQUIRED_OPENMW.search(body or "")
    return "%s.%s" % (m.group(1), m.group(2)) if m else None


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


def changed(previous, current):
    before = previous or {}
    return {
        "added": sorted(set(current) - set(before)),
        "removed": sorted(set(before) - set(current)),
        "updated": sorted(
            s
            for s in set(current) & set(before)
            if current[s].get("fingerprint") != before[s].get("fingerprint")
        ),
    }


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