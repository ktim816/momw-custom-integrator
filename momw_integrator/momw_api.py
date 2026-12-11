"""Cached catalog of Modding-OpenMW lists, read from the GitLab repository.

Single source module (brief 51): the raw tree of
gitlab.com/modding-openmw/modding-openmw.com, branch master (Release) or
beta (Beta). The websites are gone as data sources; every address, branch
and path lives here.

Verified raw layout (repo prefix momw/momw/):
  data_seeds/data/<file>.toml            one list: title, short_description,
                                         [[sublists]] with mods arrays
  data_seeds/data/changelogs/<v>.toml    [[log_entry]] with date, modlists,
                                         kind; the prose text is never parsed
  data_seeds/mod_lists.py                the published seed: read_and_generate
                                         calls name the list files
  templates/shared/_openmw_version.html  literal "require OpenMW X.Y" callout

Build version of ONE list = the numerically greatest changelog version whose
modlists contain its slug (max by numeric components, never by addition time).
Descent transport (brief 53): the WINDOW=2 newest changelogs are fetched as
ONE flat GraphQL batch; a cold run (empty sha-ledger) whose slug is absent
and whose index is empty tops up to DESCENT_CAP=8 files in a second batch
query; beyond the cap an explicit error. A persistent slug->version index
built from already fetched files answers warm runs. Changelog file cache is
shared by every slug (key branch+version).

Transport (brief 53): ONE anonymous GraphQL client for every repository
path — seed + callout blobs, the changelog tree (names + lastCommit sha) and
blob batches (list files, changelogs). Flat query shape: aliased blobs/tree
fields at one repository level, paths as variables. The sha-ledger
(oid:<branch>:<path>, the changelog dir keyed by its tree lastCommit sha)
makes a warm forced refresh ONE oid query plus at most ONE content query
for changed paths; counts and versions then come from the cache. Request
budget per run: cold <= COLD_BUDGET=3 GraphQL queries, warm <= WARM_BUDGET=2;
a breach is an explicit error. GraphQL refusal falls back to REST
(tree listing with gzip + blob oids as the ledger + raw bodies) and the run
is reported DEGRADED, never silently stale. The tree connection pages at
100 entries; TREE_PAGES=4 aliased offset pages ride one query, beyond that
an explicit error (REST paginates without limit).

Mod count = the number of entries after merging the sublists mods arrays,
no dedup and no category exclusions (owner 12-11, raw rule; the divergence
vs the site's mod_count_real is accepted debt, see PROJECT_NOTES).

List identity: slug = slugify(title)[:50] exactly like the site's make_slug
(i-heart-vanilla-dc.toml -> i-heart-vanilla-directors-cut); the file stem is
the fetch key. Catalog set = the mod_lists.py seed minus wip=true files.

Cache keys: catalog:<branch>:<build>, list:<branch>:<build>:<stem>,
cl:<branch>:<version>, idx:<branch>, pair:<branch>:<slug>, tree:<branch>:<path>,
oid:<branch>:<path> (the sha-ledger; the changelog dir holds its tree oid).
A Release cache is never served for Beta; one build's cache is not another's.
The cache holds parse results, never page bodies. Tool flags are NOT stored
here (brief 54): they live in a session-only store in tool_flags, fetched
lazily when a flags dialog opens. Stamps are keyed by site
and hold the pair plus count_rule="raw"; legacy stamps (bare string, flat
map, pair without count_rule) stay readable and rebase once at equal version
so the raw-count switch raises no phantom Update badge.

Stdlib only, no authentication.
"""

import argparse
import ast
import base64
import contextlib
import hashlib
import json
import re
import socket
import ssl
import threading
import time
import tomllib
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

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
DATA_DIR = "momw/momw/data_seeds/data"
CHANGELOG_DIR = DATA_DIR + "/changelogs"
SEED_SCRIPT = "momw/momw/data_seeds/mod_lists.py"
VERSION_PATH = "momw/momw/templates/shared/_openmw_version.html"
# rules_updater pulls the shared seed YAMLs from the Release data dir.
GITLAB_DATA = BASE + "/" + DATA_DIR

CACHE_FILE = STATE_FILE.parent / "momw_api.json"
TTL = CACHE_FOREVER
USER_AGENT = "momw-custom-integrator/1.0 (+https://gitlab.com/modding-openmw)"

# Bump when the cached parse shape changes: entries without this key (or with
# an older one) are stale, refetched once and rewritten small. The cache holds
# the parse result, never a page body. Schema 5 (brief 54): tool flags left
# this file for a session-only store; legacy https-keyed body entries are
# dropped once on the first read.
SCHEMA = 5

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
# Tool-flags fetch (brief 54): one query per open/refresh, on its OWN budget,
# never borrowed from the catalog run's.
FLAGS_BUDGET = 1

CHANGELOG_NAME = re.compile(r"\d+(\.\d+)*\.toml")
# Only the requirement callout may match, never the pack descriptions.
_REQUIRED_OPENMW = re.compile(r"now\s+require\s+OpenMW\s+(\d+)\.(\d+)", re.I)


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


def current_base():
    """The one source switch: settings use_beta_site drives every default base.

    Read fresh from settings.json so a toggle applies without a restart; the
    GUI saves the key before anything re-reads the catalog.
    """
    from .settings import Settings

    return BETA if Settings()["use_beta_site"] else BASE


def _base(base):
    return current_base() if base is None else base


def branch_of(base=None):
    return "beta" if _base(base) == BETA else "master"


def site_mode():
    """Which source is active. Informational: the pair rule is the same on both."""
    return "beta" if current_base() == BETA else "release"


def raw_url(path, base=None):
    return _base(base).rstrip("/") + "/" + path


def slugify(text):
    """The site's make_slug: django slugify limited to 50 characters."""
    s = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^\w\s-]", "", s.lower().strip())
    return re.sub(r"[-\s]+", "-", s).strip("-_")[:50]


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
    if legacy:
        for k in legacy:
            raw.pop(k)
        _write_cache(raw)
    return raw


def _write_cache(raw):
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(CACHE_FILE) + ".tmp")
    tmp.write_text(json.dumps(raw), "utf-8")
    tmp.replace(CACHE_FILE)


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


def read_body(resp, size=None):
    """resp.read() registered for abort_requests, so a lost network surfaces
    as one short reason instead of an EOF or errno surprise mid-transfer."""
    with _LIVE_LOCK:
        _LIVE.add(resp)
    try:
        raw = resp.read() if size is None else resp.read(size)
    except Exception as exc:
        if _ABORT.is_set():
            raise urllib.error.URLError("network connection lost") from exc
        raise
    finally:
        with _LIVE_LOCK:
            _LIVE.discard(resp)
    if _ABORT.is_set():
        raise urllib.error.URLError("network connection lost")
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


@contextlib.contextmanager
def flags_budget():
    """The flags fetch runs on a separate one-query budget (brief 54): it
    never spends the catalog run's COLD/WARM allowance, and a catalog job in
    flight on this thread keeps its own state across the fetch."""
    previous = getattr(_RUN, "state", None)
    _RUN.state = {
        "req": 0, "budget": FLAGS_BUDGET, "cold": False, "degraded": False,
        "cl": {}, "cl_fetched": {}, "cl_errors": {},
    }
    try:
        yield
    finally:
        _RUN.state = previous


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
            "cl": {}, "cl_fetched": {}, "cl_errors": {},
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


def _cl_cache_put(br, version, slugs):
    raw = _read_cache()
    raw[_cl_key(br, version)] = {"schema": SCHEMA, "at": time.time(), "slugs": slugs}
    _write_cache(raw)


def _cl_path(version):
    return "%s/%s.toml" % (CHANGELOG_DIR, version)


def _index(br):
    entry = _read_cache().get("idx:%s" % br) or {}
    if entry.get("schema") == SCHEMA and "slugs" in entry:
        return entry["slugs"]
    return {}


def _index_merge(br, version, slugs):
    """The persistent slug->version index: only a numerically newer mention
    moves an entry; it is built from already fetched files and survives runs."""
    raw = _read_cache()
    key = "idx:%s" % br
    book = (raw.get(key) or {}).get("slugs") or {}
    changed = False
    for slug, date in slugs.items():
        old = book.get(slug)
        if not old or version_key(version) > version_key(old.get("version")):
            book[slug] = {"version": version, "date": date}
            changed = True
    if changed:
        raw[key] = {"schema": SCHEMA, "at": time.time(), "slugs": book}
        _write_cache(raw)


def _resolve_version(slug, versions, br, base, force, list_path=None):
    """(version, date, list body or None) of the newest changelog mentioning
    the slug, by BATCH descent (brief 53).

    The WINDOW=2 newest files are fetched as one flat batch query (the list
    file rides along when its parse is missing). A cold run whose slug is
    absent and whose index is empty tops up to DESCENT_CAP=8 files in a
    second batch query; beyond the cap, an explicit error. A warm run never
    fetches past the window: the persistent index answers. A file without
    the slug is simply skipped.
    """
    idx = _index(br).get(slug)
    run = _run()
    run_cl = run["cl"].setdefault(br, {})
    force = force or _force_active()
    body = None

    def batch(need, extra=()):
        nonlocal body
        groups = [("changelogs", [_cl_path(v) for v in need], True)]
        if extra:
            groups.append(("lists", list(extra), True))
        blobs = _fetch_blobs(base, groups)
        for v in need:
            node = blobs.get(_cl_path(v))
            if node is None or node.get("body") is None:
                raise ApiError("changelog missing on %s: %s" % (br, v))
            slugs = parse_changelog(node["body"])
            _cl_cache_put(br, v, slugs)
            _index_merge(br, v, slugs)
            run_cl[v] = slugs
        run["cl_fetched"][br] = run["cl_fetched"].get(br, 0) + len(need)
        for path in extra:
            node = blobs.get(path)
            if node is not None and node.get("body") is not None:
                body = node["body"]

    cl_errors = run["cl_errors"].setdefault(br, {})
    want = [
        v
        for v in versions[:WINDOW]
        if v not in run_cl and v not in cl_errors
        and (force or _cached_cl(br, v) is None)
    ]
    # The list file rides the FIRST batch that runs (window or top-up); a
    # slug answered from cache leaves it to _list_parse's own fetch.
    pending = [list_path] if list_path else []
    if want:
        batch(want, pending)
        pending = []
    for version in versions:
        if version in cl_errors:
            raise ApiError(cl_errors[version])
        slugs = run_cl.get(version)
        if slugs is None:
            slugs = _cached_cl(br, version)
        if slugs is None:
            if idx:
                # Warm budget spent: the index answers, no deeper fetch.
                return idx["version"], idx["date"], body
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
            batch(top, pending)
            pending = []
            slugs = run_cl.get(version) or _cached_cl(br, version)
            if slugs is None:
                raise ApiError("changelog missing on %s: %s" % (br, version))
        if slug in slugs:
            return version, slugs[slug], body
        if idx and version_key(version) <= version_key(idx["version"]):
            return idx["version"], idx["date"], body
    if idx:
        return idx["version"], idx["date"], body
    raise ApiError("slug not found in %s changelogs: %s" % (br, slug))


# ---------- list files ----------
def parse_list_file(body):
    """Title, short_description and the RAW mod count of one list file.

    Count = entries after merging the sublists mods arrays, no dedup and no
    category exclusions (owner 12-11). The description prose and template
    tags are never parsed.
    """
    try:
        doc = tomllib.loads(body)
    except tomllib.TOMLDecodeError as exc:
        raise ApiError("list file: invalid TOML (%s)" % exc) from exc
    title = doc.get("title")
    sublists = doc.get("sublists")
    if not title or not isinstance(sublists, list) or not sublists:
        raise ApiError("not a list file (no title/sublists)")
    mods = [m for s in sublists if isinstance(s, dict) for m in (s.get("mods") or [])]
    payload = "\n".join(str(m) for m in mods)
    return {
        "title": str(title),
        "short_description": str(doc.get("short_description") or ""),
        "mod_count": len(mods),
        "wip": bool(doc.get("wip")),
        "fingerprint": hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16],
    }


def seed_slugs(body):
    """File stems named by read_and_generate("...") calls in mod_lists.py.

    The seed script is the published set: test fixtures never appear here.
    Read with ast, like tool_flags reads umo's args.py.
    """
    out = []
    for node in ast.walk(ast.parse(body)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "read_and_generate"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            stem = node.args[0].value
            if stem not in out:
                out.append(stem)
    if not out:
        raise ApiError("mod_lists.py: no read_and_generate calls found")
    return out


def _list_key(br, build, stem):
    return "list:%s:%s:%s" % (br, build, stem)


def _list_path(stem):
    return "%s/%s.toml" % (DATA_DIR, stem)


def _list_cached(stem, br, build):
    entry = _read_cache().get(_list_key(br, build, stem)) or {}
    if entry.get("schema") == SCHEMA and "mod_count" in entry:
        return entry
    return None


def _list_parse(stem, br, base, build, body=None):
    """Parsed list file, cached under branch+build+stem.

    A same-build parse is reused even under force (owner 12-11 budget): the
    build key is the invalidation, one build's cache is never another's. A
    passed body was freshly fetched by the transport (the oid proved a
    change), so it always rewrites the parse. A missing file is an explicit
    error, never a guess.
    """
    if body is None:
        entry = _list_cached(stem, br, build)
        if entry is not None:
            return entry
        blobs = _fetch_blobs(base, [("lists", [_list_path(stem)], True)])
        node = blobs.get(_list_path(stem))
        if node is None or node.get("body") is None:
            raise ApiError("list file missing on %s: %s" % (br, stem))
        body = node["body"]
    parsed = parse_list_file(body)
    entry = {"schema": SCHEMA, "at": time.time(), "file": stem, **parsed}
    raw = _read_cache()
    raw[_list_key(br, build, stem)] = entry
    _write_cache(raw)
    return entry


def list_file_for(slug, base=None):
    """The catalog's file stem for a slug, or the slug itself as a fallback."""
    return info_for(slug, base).get("file") or slug


def list_version(slug, force=False, cached_only=False, base=None):
    """Newest build pair of ONE list: {version, items, date, error}.

    version "" / items None mean UNKNOWN; error carries the reason for a
    tooltip. No fallback of any kind: a missing slug, an unparseable file or
    the descent cap is an explicit error, never a guess.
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
        return {"version": "", "items": None, "date": "", "error": "changelog not cached"}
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
        stem = list_file_for(slug, base)
        list_path = None if _list_cached(stem, br, versions[0]) else _list_path(stem)
        version, date, body = _resolve_version(
            slug, versions, br, base, refetch, list_path
        )
        parsed = _list_parse(stem, br, base, versions[0], body=body)
    except ApiError as exc:
        return {"version": "", "items": None, "date": "", "error": str(exc)}
    except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
        return {"version": "", "items": None, "date": "", "error": brief_error(exc)}
    pair = {
        "schema": SCHEMA,
        "at": time.time(),
        "version": version,
        "items": parsed["mod_count"],
        "date": date,
    }
    # Re-read: the descent wrote changelog parses, the index and the list
    # parse while this call ran; a stale snapshot would clobber them.
    raw = _read_cache()
    raw[key] = pair
    _write_cache(raw)
    return _pair_result(pair)


def current_pair(slug):
    """The complete remote pair for one list, or None when unknown."""
    info = list_version(slug)
    if info.get("error") or not info.get("version") or info.get("items") is None:
        return None
    return {"version": info["version"], "items": info["items"]}


def list_url(slug, base=None):
    """Human-facing GitLab blob page of the list file; the branch follows
    the source toggle. The websites are no longer linked from the code."""
    base = _base(base)
    return "https://gitlab.com/%s/-/blob/%s/%s/%s.toml" % (
        PROJECT,
        branch_of(base),
        DATA_DIR,
        list_file_for(slug, base),
    )


# ---------- stamps ----------
def _stamp_book(raw):
    """installed_versions keyed by site; a legacy flat map is release's.

    Each site keeps its own per-pack stamps, so a site switch compares against
    that site's recorded pair and never across. Entries are pairs
    {"version": ..., "items": ..., "count_rule": "raw"}; legacy bare strings
    and rule-less pairs stay readable (KEEP list) and rebase once.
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
    """Record the active site's (version, items) pair for one pack.

    Only a complete pair is written. An unknown remote leaves the old stamp
    alone: a failed parse never records a guess. The caller passes the pair
    captured at the START of the update run (brief 27).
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
        "count_rule": "raw",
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
    """A stamp predating the raw count rule (owner 12-11 rebase)."""
    return stamp is not None and (
        not isinstance(stamp, dict) or "count_rule" not in stamp
    )


def update_status(pack=None, force=False, cached_only=False):
    """Per-pack verdict under the ONE pair rule, identical on both sources.

    available = the remote pair is complete AND differs from the recorded
    stamp AND is not older than the recorded version; growth and shrinkage of
    the item count both trigger at the same version. An older remote reads Up
    to date: umo only updates, never downgrades (owner 12-08). No stamp means
    unknown, so Update is offered. A parse or fetch failure is never available
    and never Up to date: error carries the reason for the warn state.

    One-time rebase (owner 12-11): a legacy stamp at the SAME version adopts
    the raw items silently, so the count-rule switch raises no phantom Update
    badge; a differing version keeps the normal verdict, so real updates are
    never suppressed.
    """
    remote = (
        list_version(pack, force=force, cached_only=cached_only)
        if pack
        else {"version": "", "items": None, "date": "", "error": ""}
    )
    stamp = installed_version(pack) if pack else None
    got = remote.get("version") or ""
    items = remote.get("items")
    error = remote.get("error") or ""
    known = bool(got) and items is not None and not error
    if pack and known and _legacy_stamp(stamp):
        local_version = (
            str(stamp.get("version") or "") if isinstance(stamp, dict) else str(stamp)
        )
        if local_version == got:
            stamp = mark_installed(pack, {"version": got, "items": items})
    if isinstance(stamp, dict):
        local = str(stamp.get("version") or "")
    else:
        local = str(stamp or "")
    recorded = recorded_version(pack) if pack else ""
    older = known and recorded and version_key(got) < version_key(recorded)
    same = (
        isinstance(stamp, dict)
        and str(stamp.get("version") or "") == got
        and stamp.get("items") == items
    )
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
def catalog_key(base=None, build=""):
    return "catalog:%s:%s" % (branch_of(base), build)


def _catalog_entry(br):
    """The newest-build catalog record of one branch, or {}."""
    prefix = "catalog:%s:" % br
    best = None
    for key, entry in _read_cache().items():
        if not key.startswith(prefix) or entry.get("schema") != SCHEMA:
            continue
        build = key[len(prefix):]
        if best is None or version_key(build) > version_key(best[0]):
            best = (build, entry)
    return best[1] if best else {}


def catalog(base=None):
    """Cached catalog only, never touches the network."""
    return _catalog_entry(branch_of(base)).get("entries") or {}


def required_version(base=None):
    """The source's OpenMW requirement cached with the catalog; None = unknown."""
    return _catalog_entry(branch_of(base)).get("required_openmw") or None


def requirement_fetched(base=None):
    """True when this branch's index was fetched at all (catalog cached).

    Lets the GUI tell "not requested yet" (pending) from "fetched but the
    callout did not parse" (failed), the brief-29 badge distinction.
    """
    return bool(_catalog_entry(branch_of(base)))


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


def refresh_catalog(seeds, base=None, force=False, progress=None):
    """Build the catalog from the GitLab seed script and the list files.

    The published set is the mod_lists.py seed (ast-read read_and_generate
    calls) minus wip=true files filtered LOCALLY; test fixtures are never
    seeded. Slugs are slugify(title), file stems are fetch keys. Versions are
    NOT resolved here: the changelog descent is lazy, for installed/selected
    packs only (owner 12-11). A slug that disappears upstream is kept with
    stale=True.

    Transport (brief 53): cold = one combined query (seed + callout + tree)
    then one batch query (every seed stem + the K=2 newest changelogs). Warm
    forced = one oid query (seed/callout content, stem oids, tree oid) plus
    at most one content query for changed paths; unchanged counts and
    versions come from the cache. A warm non-forced read answers from the
    cache alone: the auto-check stays offline.
    """
    base = _base(base)
    br = branch_of(base)
    previous = _catalog_entry(br).get("entries") or {}
    if not force and not _force_active() and previous:
        return previous
    old_tree_oid = _ledger_get(br, CHANGELOG_DIR)
    cold = old_tree_oid is None
    _enter_transport(cold)
    if progress:
        progress(0, 1, "list index")

    # Every ledger-known list stem plus the catalog's files: wip/test stems
    # are filtered from the catalog but their oids still prove freshness.
    ledger_prefix = _ledger_key(br, DATA_DIR + "/")
    stems_known = sorted(
        {e.get("file") or s for s, e in previous.items()}
        | {
            k[len(ledger_prefix):-5]
            for k in _read_cache()
            if k.startswith(ledger_prefix) and k.endswith(".toml")
        }
    )
    groups = [("docs", [SEED_SCRIPT, VERSION_PATH], True)]
    if not cold and stems_known:
        groups.append(("stemOids", [_list_path(s) for s in stems_known], False))
    tree_entries, tree_oid, seed_body, callout_body, stem_oids = (
        None, None, None, None, {}
    )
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
        seed_body = (docs.get(SEED_SCRIPT) or {}).get("rawTextBlob")
        callout_body = (docs.get(VERSION_PATH) or {}).get("rawTextBlob")
        if seed_body is None:
            raise ApiError("seed script missing on %s" % br)
        for node in (repo.get("stemOids") or {}).get("nodes") or []:
            stem_oids[node["path"]] = node.get("oid")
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
        seed_body = _fetch_text(raw_url(SEED_SCRIPT, base))
        callout_body = _fetch_text(raw_url(VERSION_PATH, base))
    raw = _read_cache()
    raw["tree:%s:%s" % (br, CHANGELOG_DIR)] = {
        "schema": SCHEMA, "at": time.time(), "entries": tree_entries,
    }
    _write_cache(raw)
    _TREE_MEMO[(base, CHANGELOG_DIR)] = tree_entries

    stems = seed_slugs(seed_body)
    versions = changelog_versions(base)
    if not versions:
        raise ApiError("no changelog versions on %s" % br)
    build = versions[0]

    # Which list files need content: cold (or a degraded q1 without stem
    # oids) fetches every stem; warm fetches only changed oids and parses
    # missing under the current build. Installed-pack slugs ride the same
    # batch, so a pack the seed no longer names costs no extra request.
    seed_stems = sorted({str(s) for s in seeds if s})
    want = []
    for stem in sorted(set(stems) | set(seed_stems)):
        if cold or not stem_oids:
            want.append(stem)
            continue
        oid = stem_oids.get(_list_path(stem))
        if oid != _ledger_get(br, _list_path(stem)) or not _list_cached(stem, br, build):
            want.append(stem)
    batch_needed = cold or tree_oid != old_tree_oid or any(
        _cached_cl(br, v) is None for v in versions[:WINDOW]
    )
    blobs = {}
    listed = bool(want)
    if want or batch_needed:
        groups2 = [("lists", [_list_path(s) for s in want], True)]
        if batch_needed:
            groups2.append(("changelogs", [_cl_path(v) for v in versions[:WINDOW]], True))
        blobs = _fetch_blobs(base, groups2)
        run_cl = _run()["cl"].setdefault(br, {})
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
            _cl_cache_put(br, v, slugs)
            _index_merge(br, v, slugs)
            run_cl[v] = slugs
        _run()["cl_fetched"][br] = _run()["cl_fetched"].get(br, 0) + sum(
            1 for v in versions[:WINDOW] if _cl_path(v) in blobs
        )

    entries = {}
    total = len(stems)
    for index, stem in enumerate(stems, 1):
        if progress:
            progress(index, total, stem)
        if listed and _list_path(stem) not in blobs:
            continue  # absent upstream: the batch already proved it
        node = blobs.get(_list_path(stem))
        try:
            parsed = _list_parse(
                stem, br, base, build,
                body=(node or {}).get("body"),
            )
        except (ApiError, urllib.error.URLError, urllib.error.HTTPError, OSError):
            continue
        if parsed.get("wip"):
            continue
        slug = slugify(parsed["title"])
        entries[slug] = {
            "slug": slug,
            "name": parsed["title"],
            "description": parsed["short_description"],
            "mod_count": parsed["mod_count"],
            "file": stem,
            "fingerprint": parsed["fingerprint"],
            "stale": False,
        }

    # An installed pack the seed no longer names: its file rode the batch.
    missing = sorted({str(s) for s in seeds if s} - set(entries))
    for slug in missing:
        if listed and _list_path(slug) not in blobs:
            continue
        node = blobs.get(_list_path(slug))
        try:
            parsed = _list_parse(
                slug, br, base, build, body=(node or {}).get("body")
            )
        except (ApiError, urllib.error.URLError, urllib.error.HTTPError, OSError):
            continue
        if parsed.get("wip"):
            continue
        entries[slug] = {
            "slug": slug,
            "name": parsed["title"],
            "description": parsed["short_description"],
            "mod_count": parsed["mod_count"],
            "file": slug,
            "fingerprint": parsed["fingerprint"],
            "stale": False,
        }

    for slug, old in previous.items():
        if slug not in entries:
            kept = dict(old)
            kept["stale"] = True
            entries[slug] = kept

    required = parse_required(callout_body) or ""
    # Re-read: the batch wrote changelog parses, the index and list parses
    # while this call ran; a stale snapshot would clobber them.
    raw = _read_cache()
    raw[catalog_key(base, build)] = {
        "schema": SCHEMA,
        "at": time.time(),
        "entries": entries,
        "required_openmw": required,
        "build": build,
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
    ap = argparse.ArgumentParser(description="MOMW GitLab catalog cache")
    ap.add_argument("--beta", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--seed", action="append", default=None)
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
        seeds = args.seed or list(before)
        after = refresh_catalog(seeds, base=base, force=True)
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