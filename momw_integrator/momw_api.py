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
Descent transport (owner 12-11): lazily for installed/selected packs only, at
most WINDOW=2 newest raw fetches per run, then locally cached older files; a
persistent slug->version index built from already fetched files answers warm
runs; a cold descent fetches deeper with DESCENT_CAP=8, beyond it an explicit
error. Changelog file cache is shared by every slug (key branch+version).

Mod count = the number of entries after merging the sublists mods arrays,
no dedup and no category exclusions (owner 12-11, raw rule; the divergence
vs the site's mod_count_real is accepted debt, see PROJECT_NOTES).

List identity: slug = slugify(title)[:50] exactly like the site's make_slug
(i-heart-vanilla-dc.toml -> i-heart-vanilla-directors-cut); the file stem is
the fetch key. Catalog set = the mod_lists.py seed minus wip=true files.

Cache keys: catalog:<branch>:<build>, list:<branch>:<build>:<stem>,
cl:<branch>:<version>, idx:<branch>, pair:<branch>:<slug>, tree:<branch>:<path>.
A Release cache is never served for Beta; one build's cache is not another's.
The cache holds parse results, never page bodies. Stamps are keyed by site
and hold the pair plus count_rule="raw"; legacy stamps (bare string, flat
map, pair without count_rule) stay readable and rebase once at equal version
so the raw-count switch raises no phantom Update badge.

Stdlib only, no authentication.
"""

import argparse
import ast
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
CATALOG_TTL = CACHE_FOREVER
USER_AGENT = "momw-custom-integrator/1.0 (+https://gitlab.com/modding-openmw)"

# Bump when the cached parse shape changes: entries without this key (or with
# an older one) are stale, refetched once and rewritten small. The cache holds
# the parse result, never a page body.
SCHEMA = 3

# Changelog descent transport (owner 12-11): the two newest files may be
# fetched per run; older files come from the shared cache or the index; a
# cold descent may fetch deeper, never past the cap.
WINDOW = 2
DESCENT_CAP = 8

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
        return json.loads(CACHE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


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
        },
    )
    with open_url(req, timeout) as resp:
        return read_body(resp).decode("utf-8", "replace")


def _get_json(url, timeout=10):
    return json.loads(_get(url, timeout=timeout))


_FORCE = threading.local()


def _force_active():
    return getattr(_FORCE, "on", False)


_STALE = threading.local()


def reset_stale():
    """Clear this thread's failed-fetch marker and the per-run tree memo
    before a network job."""
    _STALE.on = False
    _TREE_MEMO.clear()


def note_stale():
    """Record that a fetch failed and cached or partial data was served."""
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
        "error": "",
    }


def pair_known(info):
    """A usable remote pair: version present, item count parsed, no error."""
    return (
        bool(info.get("remote"))
        and info.get("items") is not None
        and not info.get("error")
    )


# ---------- GitLab tree listing ----------
# One listing per (base, path) per run: the catalog and every slug's descent
# share it, so a forced job reads the changelog index once, not once per slug.
_TREE_MEMO = {}


def _tree(path, base=None, force=False):
    """[(name, type)] of one repo directory, paginated; cached parse result."""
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
    entries = []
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
        entries.extend([e["name"], e["type"]] for e in batch)
        if len(batch) < 100:
            break
        page += 1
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


def _fetch_cl(version, br, base):
    body = _fetch_text(raw_url("%s/%s.toml" % (CHANGELOG_DIR, version), base))
    slugs = parse_changelog(body)
    raw = _read_cache()
    raw[_cl_key(br, version)] = {"schema": SCHEMA, "at": time.time(), "slugs": slugs}
    _write_cache(raw)
    _index_merge(br, version, slugs)
    return slugs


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


def _resolve_version(slug, versions, br, base, force):
    """(version, date) of the newest changelog mentioning the slug.

    Window: at most the two newest files are raw-fetched per run; the descent
    continues through cached older files and the persistent index. A cold
    descent (slug unknown to the index) fetches deeper with the cap; beyond
    it, an explicit error. A file without the slug is simply skipped.
    """
    idx = _index(br).get(slug)
    fetches = 0
    for i, version in enumerate(versions):
        slugs = _cached_cl(br, version)
        if slugs is None or (force and i < WINDOW):
            if i >= WINDOW and idx:
                # Warm budget spent: the index answers, no deeper fetch.
                return idx["version"], idx["date"]
            if fetches >= DESCENT_CAP:
                raise ApiError(
                    "changelog descent cap %d reached: %s not found"
                    % (DESCENT_CAP, slug)
                )
            slugs = _fetch_cl(version, br, base)
            fetches += 1
        if slug in slugs:
            return version, slugs[slug]
        if idx and version_key(version) <= version_key(idx["version"]):
            return idx["version"], idx["date"]
    if idx:
        return idx["version"], idx["date"]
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


def _list_parse(stem, br, base, build):
    """Parsed list file, cached under branch+build+stem.

    A same-build parse is reused even under force (owner 12-11 budget): the
    build key is the invalidation, one build's cache is never another's.
    """
    key = _list_key(br, build, stem)
    entry = _read_cache().get(key) or {}
    if entry.get("schema") == SCHEMA and "mod_count" in entry:
        return entry
    body = _fetch_text(raw_url("%s/%s.toml" % (DATA_DIR, stem), base))
    parsed = parse_list_file(body)
    entry = {"schema": SCHEMA, "at": time.time(), "file": stem, **parsed}
    raw = _read_cache()
    raw[key] = entry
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
        versions = changelog_versions(base, force)
        if not versions:
            raise ApiError("no changelog versions on %s" % br)
        version, date = _resolve_version(slug, versions, br, base, force)
        parsed = _list_parse(list_file_for(slug, base), br, base, versions[0])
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
    calls) minus wip=true files; test fixtures are never seeded. Slugs are
    slugify(title), file stems are fetch keys. Versions are NOT resolved
    here: the changelog descent is lazy, for installed/selected packs only
    (owner 12-11). A slug that disappears upstream is kept with stale=True.
    """
    base = _base(base)
    br = branch_of(base)
    previous = _catalog_entry(br).get("entries") or {}
    # A warm non-forced read answers from the cache alone: no tree listing,
    # no raw fetch (the auto-check stays offline on a warm cache).
    if not force and not _force_active() and previous:
        return previous
    versions = changelog_versions(base, force)
    if not versions:
        raise ApiError("no changelog versions on %s" % br)
    build = versions[0]
    key = catalog_key(base, build)
    raw = _read_cache()
    entry = raw.get(key) or {}
    if _cache_fresh(entry, bool(entry.get("entries")), CATALOG_TTL, force):
        return entry["entries"]

    if progress:
        progress(0, 1, "list index")
    stems = seed_slugs(_fetch_text(raw_url(SEED_SCRIPT, base)))
    present = {
        name[:-5]
        for name, typ in _tree(DATA_DIR, base, force)
        if typ == "blob" and name.endswith(".toml")
    }
    entries = {}
    total = len(stems)
    for index, stem in enumerate(stems, 1):
        if progress:
            progress(index, total, stem)
        if stem not in present:
            continue
        try:
            parsed = _list_parse(stem, br, base, build)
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

    # An installed pack the seed no longer names: try its own file once.
    missing = sorted({str(s) for s in seeds if s} - set(entries))
    for slug in missing:
        try:
            parsed = _list_parse(slug, br, base, build)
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

    required = parse_required(_fetch_text(raw_url(VERSION_PATH, base))) or ""
    # Re-read: _list_parse wrote entries while this call ran.
    raw = _read_cache()
    raw[key] = {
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