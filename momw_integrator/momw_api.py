"""Cached catalog of Modding-OpenMW.com lists, plus the per-list version pair.

Verified sources:
  /api/lists/<slug>                     ModDesc[]; entries carry on_lists[], so the
                                        union over one payload yields every slug
  /lists/                               HTML grid: list name, description, mod count
  /lists/<slug>/changelog               HTML release sections; the first one is the
                                        newest published version of THAT list

ONE rule on BOTH sites: the pair (version, item count) of the first changelog
section decides Update and the available badge. GitLab tags are never read.
The site's OpenAPI contract (/api/openapi.json) was checked: no version field
in any schema and no changelog/release route, so HTML is the only source and
that search is closed.

Stamps are keyed by site and hold the pair. A legacy bare version string stays
readable; it never equals a pair, so it yields exactly one Update.

/api/lists.json does not exist. The per-list payload has no name/description
envelope, so those two fields come from the lists page.

Everything is fetched once and persisted. The cache is the source of truth for
enrichment; a slug that disappears upstream is kept with stale=True so a renamed
list still shows its last known title instead of falling back to nothing.

Stdlib only, no authentication.
"""

import argparse
import codecs
import contextlib
import hashlib
import html
import json
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import STATE_FILE
import gzip

# Nothing refreshes on a timer: only Check for updates hits the network.
CACHE_FOREVER = 10**9

BASE = "https://modding-openmw.com"
BETA = "https://beta.modding-openmw.com"
LIST_PATH = "/api/lists/{slug}"
LISTS_PAGE = "/lists/"
CHANGELOG_PATH = "/lists/{slug}/changelog"
CHANGELOG_LIMIT = 256 * 1024
CACHE_FILE = STATE_FILE.parent / "momw_api.json"
TTL = CACHE_FOREVER
VERSION_TTL = CACHE_FOREVER
CATALOG_TTL = CACHE_FOREVER
USER_AGENT = "momw-custom-integrator/1.0 (+https://gitlab.com/modding-openmw)"

# Bump when the cached parse shape changes: entries without this key (or with
# an older one) are stale, refetched once and rewritten small. The cache holds
# the parse result, never a page body.
SCHEMA = 2

_LIST_CARD = re.compile(
    r'<div\s+class="listtitle">\s*<a[^>]*href="/lists/([^"/]+)/?"[^>]*>(.*?)</a>\s*</div>'
    r'\s*<div\s+class="listdesc">(.*?)</div>'
    r'\s*<div\s+class="listcount">\s*(\d+)\s*</div>',
    re.S,
)

_RELEASE_HEAD = re.compile(
    r'<h3[^>]*>\s*Release:\s*<span[^>]*>\s*([0-9][0-9.]*)\s*</span>', re.I | re.S
)
_RELEASE_TOC = re.compile(
    r'<ul\s+id="cltoc">\s*<li>\s*<a[^>]*>\s*([0-9][0-9.]*)\s*</a>', re.I | re.S
)
# &nbsp; is literal text in the source, so \s alone never matches it.
_GAP = r"(?:\s|&nbsp;|&#160;)*"
_RELEASE_ITEMS = re.compile(
    r"<p[^>]*>" + _GAP + r"<span[^>]*>(.*?)</span>" + _GAP + r"Items?" + _GAP + r"</p>",
    re.I | re.S,
)
_CL_DATE = re.compile(
    r'<div\s+class="cl-date[^"]*">\s*([0-9]{4}-[0-9]{2}-[0-9]{2})\s*</div>', re.I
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


def current_base():
    """The one site switch: Settings > Use beta site drives every default base.

    Read fresh from settings.json so a toggle applies without a restart; the
    GUI saves the key before anything re-reads the catalog.
    """
    from .settings import Settings

    return BETA if Settings()["use_beta_site"] else BASE


def _base(base):
    return current_base() if base is None else base


def site_mode():
    """Which site is active. Informational: the pair rule is the same on both."""
    return "beta" if current_base() == BETA else "release"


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
    every existing OSError/URLError handler and stale fallback keeps working."""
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
    """Clear this thread's failed-fetch marker before a network job."""
    _STALE.on = False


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
    """Every fetch inside this block bypasses the cache, in this thread only.

    Check for updates wraps its whole job in this, so the catalog, the list index
    and the shared version are all re-read together. Helpers keep their simple
    signatures instead of each growing a force parameter.
    """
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
            "User-Agent": "momw-custom-integrator",
            "Accept-Encoding": "gzip",
        },
    )
    with open_url(request, timeout=10) as reply:
        payload = read_body(reply)
        if reply.headers.get("Content-Encoding") == "gzip":
            payload = gzip.decompress(payload)
        return payload.decode("utf-8", "replace")


def _pair_result(entry):
    """A cached changelog pair as the list_version result shape."""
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


def fetch(path, base=None, force=False, ttl=TTL):
    """Read through the cache; entries no longer expire on a timer.

    CACHE_FOREVER makes the age test pass for any realistic uptime, so the only
    ways to reach the network are force=True or an active forced() block.
    """
    url = _base(base).rstrip("/") + path
    raw = _read_cache()
    entry = raw.get(url) or {}
    valid = entry.get("schema") == SCHEMA and "data" in entry
    if _cache_fresh(entry, valid, ttl, force):
        return entry["data"]
    try:
        data = _get_json(url)
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError) as exc:
        if valid:
            note_stale()
            return entry["data"]
        raise ApiError(brief_error(exc)) from exc
    raw[url] = {"schema": SCHEMA, "at": time.time(), "data": data}
    _write_cache(raw)
    return data


def list_url(slug, base=None):
    """Human-facing page for a list.

    Neither the per-list payload nor the lists table exposes a URL field, so the
    canonical path is built from the slug the API itself reported. The trailing
    slash matches the site's own hrefs and avoids a redirect hop.
    """
    return "%s/lists/%s/" % (_base(base).rstrip("/"), slug)


# ---------- per-list release pair ----------
def changelog_url(slug, base=None):
    return _base(base).rstrip("/") + CHANGELOG_PATH.format(slug=slug)


def _parse_first_release(text):
    """(version, items, date, error) of the FIRST release section.

    The site orders releases newest-first, so the first <h3>Release: ...</h3> is
    the latest published version. Never the last, never a string maximum.
    Cross-check: the first entry of the Releases index must equal that heading.
    Any disagreement, missing heading or missing item count is a loud failure;
    no value is guessed and no fallback source exists.
    """
    text = text or ""
    m = _RELEASE_HEAD.search(text)
    if not m:
        return "", None, "", "no release heading found in changelog"
    version = m.group(1).strip()
    tail = text[m.end():]
    nxt = _RELEASE_HEAD.search(tail)
    section = tail[: nxt.start()] if nxt else tail
    items = None
    im = _RELEASE_ITEMS.search(section)
    if im:
        num = html.unescape(im.group(1)).strip()
        if re.fullmatch(r"\d+", num):
            items = int(num)
    d = _CL_DATE.search(section)
    date = d.group(1) if d else ""
    toc = _RELEASE_TOC.search(text)
    if not toc:
        return "", None, "", "releases index missing from changelog"
    if toc.group(1).strip() != version:
        return (
            "",
            None,
            "",
            "releases index (%s) disagrees with first release heading (%s)"
            % (toc.group(1).strip(), version),
        )
    if items is None:
        return "", None, "", "no item count in the first release section"
    return version, items, date, ""


def _release_settled(text):
    """True once streaming can stop: the pair is complete or definitively broken.

    Both values sit above the changelog table, so a found item count ends the
    read. A missing count only becomes definitive when the NEXT heading shows
    the first section is over; the index precedes every section, so once a
    heading is here its absence or disagreement is final too.
    """
    text = text or ""
    m = _RELEASE_HEAD.search(text)
    if not m:
        return False
    toc = _RELEASE_TOC.search(text)
    if not toc or toc.group(1).strip() != m.group(1).strip():
        return True
    tail = text[m.end():]
    return bool(_RELEASE_ITEMS.search(tail) or _RELEASE_HEAD.search(tail))


def _read_changelog(url, limit=CHANGELOG_LIMIT):
    """Stream the page in chunks, stopping at the first release or the cap.

    The changelog is large (hundreds of entries); the newest release sits in the
    first kilobytes, so an early stop avoids downloading the whole document.
    """
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html",
            "Accept-Encoding": "identity",
        },
    )
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    text = ""
    read = 0
    with open_url(req, timeout=10) as resp:
        while read < limit:
            chunk = read_body(resp, min(16384, limit - read))
            if not chunk:
                break
            read += len(chunk)
            text += decoder.decode(chunk)
            if _release_settled(text):
                break
    text += decoder.decode(b"", final=True)
    return text


def list_version(slug, force=False, cached_only=False, base=None):
    """Newest release pair of ONE list: {version, items, date, error}.

    version "" / items None mean UNKNOWN; error carries the reason for a
    tooltip. No fallback of any kind: a missing or unparseable page is unknown,
    never a guess and never a number from a different source.
    """
    url = changelog_url(slug, base)
    raw = _read_cache()
    entry = raw.get(url) or {}
    valid = entry.get("schema") == SCHEMA and "version" in entry and "items" in entry
    fresh = entry.get("at", 0) + VERSION_TTL > time.time()
    if cached_only:
        if valid:
            return _pair_result(entry)
        return {"version": "", "items": None, "date": "", "error": "changelog not cached"}
    if not force and not _force_active() and valid and fresh:
        return _pair_result(entry)
    try:
        body = _read_changelog(url)
    except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
        return {"version": "", "items": None, "date": "", "error": brief_error(exc)}
    version, items, date, parse_error = _parse_first_release(body)
    if parse_error:
        # No body is kept, so an unparseable page is never cached: the next
        # read refetches rather than re-parsing a stale body forever.
        return {"version": "", "items": None, "date": "", "error": parse_error}
    raw[url] = {
        "schema": SCHEMA,
        "at": time.time(),
        "version": version,
        "items": items,
        "date": date,
    }
    _write_cache(raw)
    return {"version": version, "items": items, "date": date, "error": ""}


def current_pair(slug):
    """The complete remote pair for one list, or None when unknown."""
    info = list_version(slug)
    if info.get("error") or not info.get("version") or info.get("items") is None:
        return None
    return {"version": info["version"], "items": info["items"]}


def _stamp_book(raw):
    """installed_versions keyed by site; a legacy flat map is release's.

    Each site keeps its own per-pack stamps, so a site switch compares against
    that site's recorded pair and never across. Entries are pairs
    {"version": ..., "items": ...}; a legacy bare version string stays readable
    and is handled explicitly by the comparison.
    """
    versions = raw.get("installed_versions") or {}
    if versions and all(isinstance(v, str) for v in versions.values()):
        return {"release": dict(versions)}
    return versions


def installed_version(pack):
    """Stamp recorded for ONE pack on the ACTIVE site; None when unrecorded.

    The stamp is per pack (brief 21): updating one list must not move another
    list's recorded version. The value is a pair dict, or a legacy bare string
    left over from before the pair rule; callers must handle both forms.
    """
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
    stamps[pack] = {"version": str(pair["version"]), "items": int(pair["items"])}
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


def version_key(text):
    """Numeric order of a dotted version, for the older-than-installed check."""
    return tuple(int(x) for x in re.findall(r"\d+", str(text or "")))


def update_status(pack=None, force=False, cached_only=False):
    """Per-pack verdict under the ONE pair rule, identical on both sites.

    available = the remote pair is complete AND differs from the recorded
    stamp AND is not older than the recorded version; growth and shrinkage of
    the item count both trigger at the same version. An older remote reads Up
    to date: umo only updates, never downgrades (owner 12-08). The version
    comparison uses recorded_version, so a pack stamped only on the other
    site still reads Up to date after a switch to an older branch. No stamp
    means unknown, so Update is offered. A parse or fetch failure is never
    available and never Up to date: error carries the reason for the warn
    state. mode is informational only and decides nothing.
    """
    remote = (
        list_version(pack, force=force, cached_only=cached_only)
        if pack
        else {"version": "", "items": None, "date": "", "error": ""}
    )
    stamp = installed_version(pack) if pack else None
    if isinstance(stamp, dict):
        local = str(stamp.get("version") or "")
    else:
        local = str(stamp or "")
    got = remote.get("version") or ""
    items = remote.get("items")
    error = remote.get("error") or ""
    known = bool(got) and items is not None and not error
    recorded = recorded_version(pack) if pack else ""
    older = known and recorded and version_key(got) < version_key(recorded)
    return {
        "available": (
            known and not older and stamp != {"version": got, "items": items}
        ),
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


# ---------- descriptors and slug discovery ----------
def descriptors(slug, base=None, force=False):
    """ModDesc[] for one list. Returns [] when the list is unknown."""
    try:
        body = fetch(LIST_PATH.format(slug=slug), base=_base(base), force=force)
    except ApiError:
        note_stale()
        return []
    if isinstance(body, dict):
        return body.get("mods") or []
    return body if isinstance(body, list) else []


def _ident(mod):
    return mod.get("slug") or mod.get("dir") or mod.get("name") or ""


def discover(seeds, base=None, force=False, progress=None):
    """Every list slug reachable through on_lists[] of the seed payloads."""
    seen = {str(s) for s in seeds if s}
    frontier = list(seen)
    done = 0
    while frontier:
        slug = frontier.pop()
        if progress:
            progress(done, 0, slug)
        for mod in descriptors(slug, base=base, force=force):
            if not isinstance(mod, dict):
                continue
            for other in mod.get("on_lists") or []:
                if other and other not in seen:
                    seen.add(other)
                    frontier.append(other)
        done += 1
    return sorted(seen)


def _fingerprint(mods):
    pairs = sorted((_ident(m), m.get("date_added") or "") for m in mods)
    payload = "\n".join("%s@%s" % pair for pair in pairs)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# ---------- names and descriptions from the lists page ----------
def _text(fragment):
    """Strip inline markup and entities from a page fragment."""
    return html.unescape(re.sub(r"<[^>]+>", "", fragment or "")).strip()


def _lists_page(base=None, force=False, ttl=CATALOG_TTL):
    """Parsed fields of the /lists/ index: (meta, required_openmw).

    The cache holds the parse result, never the HTML body. A schema-valid
    entry is returned as-is; anything older is refetched once and rewritten
    small. On a network error a schema-valid cached parse is still returned
    (parsed data, not a body); with no usable cache the error propagates.
    """
    url = _base(base).rstrip("/") + LISTS_PAGE
    raw = _read_cache()
    entry = raw.get(url) or {}
    valid = entry.get("schema") == SCHEMA and "meta" in entry
    if _cache_fresh(entry, valid, ttl, force):
        return entry["meta"], entry.get("required_openmw") or ""
    try:
        body = _fetch_text(url)
    except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
        if valid:
            note_stale()
            return entry["meta"], entry.get("required_openmw") or ""
        raise ApiError(brief_error(exc)) from exc
    meta = _meta_from_body(body)
    required = parse_required(body) or ""
    raw[url] = {
        "schema": SCHEMA,
        "at": time.time(),
        "meta": meta,
        "required_openmw": required,
    }
    _write_cache(raw)
    return meta, required


_LIST_TITLE = re.compile(
    r'<div\s+class="listtitle">\s*<a[^>]*href="/lists/([^"/]+)/?"', re.I
)
# Only the requirement banner may match, never the pack descriptions.
_REQUIRED_OPENMW = re.compile(r"now\s+require\s+OpenMW\s+(\d+)\.(\d+)", re.I)


def parse_required(body):
    """The engine requirement from the lists index banner, or None."""
    m = _REQUIRED_OPENMW.search(body or "")
    return "%s.%s" % (m.group(1), m.group(2)) if m else None


def _meta_from_body(body):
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
            "/lists/: %d row(s) declared but %d parsed" % (declared, len(out))
        )
    return out


def refresh_catalog(seeds, base=None, force=False, progress=None):
    """Build the catalog from the index alone; heavy payloads only as a fallback.

    discover() used to walk on_lists[] and download every reachable list in full,
    which is where the wait came from. The index already enumerates the published
    lists, so descriptors are fetched only for a seed that is missing from it -
    in practice an installed pack the site no longer advertises.
    """
    base = _base(base)
    raw = _read_cache()
    key = catalog_key(base)
    entry = raw.get(key) or {}
    previous = entry.get("entries") or {}
    if not force and previous and entry.get("schema") == SCHEMA:
        return previous

    if progress:
        progress(0, 1, "list index")
    # One document read feeds both the catalog and the engine requirement.
    meta, required = _lists_page(base=base, force=force, ttl=CATALOG_TTL)

    entries = {}
    for slug, page in meta.items():
        old = previous.get(slug) or {}
        entries[slug] = {
            "slug": slug,
            "name": page.get("name") or old.get("name") or "",
            "description": page.get("description") or old.get("description") or "",
            "mod_count": page.get("mod_count") or old.get("mod_count") or 0,
            "latest": old.get("latest", ""),
            "fingerprint": old.get("fingerprint", ""),
            "stale": False,
        }

    missing = sorted({str(s) for s in seeds if s} - set(entries))
    total = len(missing)
    for index, slug in enumerate(missing, 1):
        if progress:
            progress(index, total, slug)
        try:
            mods = [
                m
                for m in descriptors(slug, base=base, force=force)
                if isinstance(m, dict)
            ]
        except Exception:
            mods = []
        if not mods:
            continue
        stamps = [m.get("date_added") or "" for m in mods]
        stamps = [s for s in stamps if s]
        old = previous.get(slug) or {}
        entries[slug] = {
            "slug": slug,
            "name": old.get("name") or "",
            "description": old.get("description") or "",
            "mod_count": len(mods),
            "latest": max(stamps) if stamps else old.get("latest", ""),
            "fingerprint": _fingerprint(mods),
            "stale": False,
        }

    for slug, old in previous.items():
        if slug not in entries:
            kept = dict(old)
            kept["stale"] = True
            entries[slug] = kept

    raw[key] = {
        "schema": SCHEMA,
        "at": time.time(),
        "entries": entries,
        "required_openmw": required or "",
    }
    _write_cache(raw)
    return entries


# ---------- the cached catalog ----------
def catalog_key(base=None):
    return "catalog:" + _base(base).rstrip("/")


def catalog(base=None):
    """Cached catalog only, never touches the network."""
    entry = _read_cache().get(catalog_key(base)) or {}
    return entry.get("entries") or {}


def required_version(base=None):
    """The site's OpenMW requirement cached with the catalog; None = unknown.

    Reads the parsed site record only. There is no body to fall back on: a
    catalog written before the field existed carries a stale schema and is
    refetched once by refresh_catalog. Absence is never a verdict.
    """
    base = _base(base)
    raw = _read_cache()
    text = (raw.get(catalog_key(base)) or {}).get("required_openmw")
    return text or None


def requirement_fetched(base=None):
    """True when this site's index was fetched at all (catalog or body cached).

    Lets the GUI tell "not requested yet" (pending) from "fetched but the
    banner did not parse" (failed), the brief-29 badge distinction.
    """
    base = _base(base)
    raw = _read_cache()
    return bool(raw.get(catalog_key(base))) or bool(
        raw.get(base.rstrip("/") + LISTS_PAGE)
    )


def info_for(slug, base=None):
    """One cached entry, or {} when the slug was never seen."""
    return catalog(base).get(slug) or {}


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
    ap = argparse.ArgumentParser(description="Modding-OpenMW.com catalog cache")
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
        "list version: %s, %s item(s) (%s)"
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
        print(
            "%s: %d descriptor(s)" % (args.slug, len(descriptors(args.slug, base=base)))
        )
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
    print(
        "%-32s %5s %-16s %-10s %s" % ("SLUG", "MODS", "FINGERPRINT", "LATEST", "NAME")
    )
    for slug, info in sorted(entries.items()):
        print(
            "%-32s %5d %-16s %-10s %s%s"
            % (
                slug,
                info.get("mod_count", 0),
                info.get("fingerprint", ""),
                (info.get("latest") or "")[:10],
                info.get("name") or "-",
                "  [stale]" if info.get("stale") else "",
            )
        )


if __name__ == "__main__":
    main()
