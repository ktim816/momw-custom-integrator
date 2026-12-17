"""GitLab repository access of the Modding-OpenMW API (brief 17 split).

ONE anonymous GraphQL client (flat aliased blobs/tree query), the REST
fallback (API v4 tree + raw bodies, explicitly degraded), the sha-ledger
and the per-run tree memo. Builds on the store (cache, site helpers) and
http (transport, budget) layers; the core drives it, never the reverse.
"""

import base64
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import momw_api_http as http
from . import momw_api_store as store
from .momw_api_parse import ApiError

__all__ = [
    "GRAPHQL",
    "TREE_PAGE",
    "TREE_PAGES",
    "_graphql",
    "_offset_cursor",
    "_repo_query",
    "_repo",
    "_tree_from_repo",
    "_ledger_key",
    "_ledger_get",
    "_ledger_put",
    "_blobs_rest",
    "_fetch_blobs",
    "_TREE_MEMO",
    "_tree_rest",
    "_tree",
]

# GraphQL transport (brief 53). The tree connection clamps first: to 100, so
# TREE_PAGES aliased offset pages ride ONE flat query; the offset cursors are
# base64 of the entry offset (verified against the live endCursor). Beyond
# TREE_PAGES * TREE_PAGE entries the listing is an explicit error and the
# REST fallback paginates without limit.
GRAPHQL = "https://gitlab.com/api/graphql"
TREE_PAGE = 100
TREE_PAGES = 4


def _graphql(query, variables):
    """One anonymous GraphQL POST. Counts against the run budget; a breach
    is an explicit error, never an extra request."""
    run = http._run()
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
            "User-Agent": http.USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with http.open_url(req, timeout=30) as resp:
        doc = json.loads(http.read_body(resp).decode("utf-8", "replace"))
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


def _repo_query(ref, groups, tree_path=None, project=store.PROJECT):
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


def _repo(ref, groups, tree_path=None, project=store.PROJECT):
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
    entry = store._read_cache().get(_ledger_key(br, path)) or {}
    if entry.get("schema") == store.SCHEMA and entry.get("oid"):
        return entry["oid"]
    return None


def _ledger_put(br, oids):
    """Record branch+path -> oid for every fetched path. REST raw bodies have
    no git oid: their ledger value is the content sha256, so the next GraphQL
    warm check sees one change and rewrites real oids (self-healing)."""
    if not oids:
        return
    raw = store._read_cache()
    now = time.time()
    for path, oid in oids.items():
        if oid:
            raw[_ledger_key(br, path)] = {"schema": store.SCHEMA, "at": now, "oid": oid}
    store._write_cache(raw)


# ---------- blob batches ----------
def _blobs_rest(base, paths):
    """REST fallback bodies: one raw GET per path; a missing file is absent
    from the result, exactly like a missing GraphQL node."""
    out = {}
    for path in paths:
        try:
            body = http._fetch_text(store.raw_url(path, base))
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
    br = store.branch_of(base)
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
        http._degrade()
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
    br = store.branch_of(base)
    entries = []
    oids = {}
    page = 1
    while True:
        url = "%s?%s" % (
            store.TREE_API,
            urllib.parse.urlencode(
                {"ref": br, "path": path, "per_page": 100, "page": page}
            ),
        )
        batch = http._get_json(url)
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
    base = store._base(base)
    br = store.branch_of(base)
    memo_key = (base, path)
    if memo_key in _TREE_MEMO:
        return _TREE_MEMO[memo_key]
    key = "tree:%s:%s" % (br, path)
    raw = store._read_cache()
    entry = raw.get(key) or {}
    valid = entry.get("schema") == store.SCHEMA and "entries" in entry
    if store._cache_fresh(entry, valid, store.TTL, force):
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
        http._degrade()
        entries, oid, oids = _tree_rest(base, path)
        _ledger_put(br, dict(oids, **{path: oid}))
    raw = store._read_cache()
    raw[key] = {"schema": store.SCHEMA, "at": time.time(), "entries": entries}
    store._write_cache(raw)
    _TREE_MEMO[memo_key] = entries
    return entries