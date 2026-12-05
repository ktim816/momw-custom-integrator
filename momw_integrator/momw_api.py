"""Cached catalog of Modding-OpenMW.com lists, plus version sources by site mode.

Verified sources:
  /api/lists/<slug>                     ModDesc[]; entries carry on_lists[], so the
                                        union over one payload yields every slug
  /lists/                               HTML table: list name, description, mod count
  /lists/<slug>/changelog               HTML release sections; the first one is the
                                        newest published version of THAT list
  GitLab repository tags                the release site's shared version, full tag
                                        name including any -N packaging revision

The site's OpenAPI contract (/openapi.json) carries no version field in any schema
and no changelog/release route, so the BETA version can only come from the changelog
HTML, per list. The release changelog lags the tags (packaging revisions -N never
appear there), so RELEASE reads GitLab tags instead. Stamps are keyed by site: a
changelog version is never compared against a tag.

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
import threading
import time
import urllib.error
import urllib.parse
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
GITLAB_PROJECT = "modding-openmw/modding-openmw.com"
GITLAB_TAGS = "https://gitlab.com/api/v4/projects/{project}/repository/tags"
CHANGELOG_PATH = "/lists/{slug}/changelog"
CHANGELOG_LIMIT = 256 * 1024
CACHE_FILE = STATE_FILE.parent / "momw_api.json"
TTL = CACHE_FOREVER
VERSION_TTL = CACHE_FOREVER
CATALOG_TTL = CACHE_FOREVER
USER_AGENT = "momw-custom-integrator/1.0 (+https://gitlab.com/modding-openmw)"

_LIST_CARD = re.compile(
    r'<div\s+class="listtitle">\s*<a[^>]*href="/lists/([^"/]+)/?"[^>]*>(.*?)</a>\s*</div>'
    r'\s*<div\s+class="listdesc">(.*?)</div>'
    r'\s*<div\s+class="listcount">\s*(\d+)\s*</div>',
    re.S,
)

_RELEASE_HEAD = re.compile(
    r'<h3[^>]*>\s*Release:\s*<span[^>]*>\s*([0-9][0-9.]*)\s*</span>', re.I | re.S
)
_CL_DATE = re.compile(
    r'<div\s+class="cl-date[^"]*">\s*([0-9]{4}-[0-9]{2}-[0-9]{2})\s*</div>', re.I
)


class ApiError(RuntimeError):
    pass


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
    """Which version space is active: beta changelogs or release tags."""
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


def _get(url, timeout=25, accept="application/json"):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def _get_json(url, timeout=25):
    return json.loads(_get(url, timeout=timeout))


_FORCE = threading.local()


def _force_active():
    return getattr(_FORCE, "on", False)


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


def fetch(path, base=None, force=False, ttl=TTL):
    """Read through the cache; entries no longer expire on a timer.

    CACHE_FOREVER makes the age test pass for any realistic uptime, so the only
    ways to reach the network are force=True or an active forced() block.
    """
    url = _base(base).rstrip("/") + path
    raw = _read_cache()
    entry = raw.get(url) or {}
    if (
        not force
        and not _force_active()
        and "body" in entry
        and entry.get("at", 0) + ttl > time.time()
    ):
        return entry["body"]
    try:
        body = _get_json(url)
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError) as exc:
        if "body" in entry:
            return entry["body"]
        raise ApiError("%s: %s" % (url, exc)) from exc
    raw[url] = {"at": time.time(), "body": body}
    _write_cache(raw)
    return body


def list_url(slug, base=None):
    """Human-facing page for a list.

    Neither the per-list payload nor the lists table exposes a URL field, so the
    canonical path is built from the slug the API itself reported. The trailing
    slash matches the site's own hrefs and avoids a redirect hop.
    """
    return "%s/lists/%s/" % (_base(base).rstrip("/"), slug)


# ---------- per-list release version ----------
def _version_key(text):
    parts = re.findall(r"\d+", str(text or ""))
    return tuple(int(p) for p in parts) if parts else (0,)


def changelog_url(slug, base=None):
    return _base(base).rstrip("/") + CHANGELOG_PATH.format(slug=slug)


def _parse_first_release(text):
    """(version, date) of the FIRST release section; ("", "") when none.

    The site orders releases newest-first, so the first <h3>Release: ...</h3> is
    the latest published version. Never the last, never a string maximum.
    """
    m = _RELEASE_HEAD.search(text or "")
    if not m:
        return "", ""
    d = _CL_DATE.search(text, m.end())
    return m.group(1).strip(), (d.group(1) if d else "")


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
    with urllib.request.urlopen(req, timeout=30) as resp:
        while read < limit:
            chunk = resp.read(min(16384, limit - read))
            if not chunk:
                break
            read += len(chunk)
            text += decoder.decode(chunk)
            if _parse_first_release(text)[0]:
                break
    text += decoder.decode(b"", final=True)
    return text


def list_version(slug, force=False, cached_only=False, base=None):
    """Newest published version of ONE list: {version, date, error}.

    version "" means UNKNOWN; error carries the reason for a tooltip.
    No fallback to GitLab tags: a missing or unparseable page is unknown, not a
    lagging number from a different source.
    """
    url = changelog_url(slug, base)
    raw = _read_cache()
    entry = raw.get(url) or {}
    fresh = entry.get("at", 0) + VERSION_TTL > time.time()
    if cached_only or (not force and not _force_active() and "body" in entry and fresh):
        body = entry.get("body") or ""
        error = "" if "body" in entry else "changelog not cached"
    else:
        try:
            body = _read_changelog(url)
        except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
            return {"version": "", "date": "", "error": "%s: %s" % (url, exc)}
        raw[url] = {"at": time.time(), "body": body}
        _write_cache(raw)
        error = ""
    version, date = _parse_first_release(body)
    if not version and not error:
        error = "no release entry found in changelog"
    return {"version": version, "date": date, "error": error}


# ---------- shared release tag ----------
def _tags_url():
    return (
        GITLAB_TAGS.format(project=urllib.parse.quote(GITLAB_PROJECT, safe=""))
        + "?order_by=updated&sort=desc&per_page=20"
    )


def site_version(force=False, cached_only=False):
    """Newest release tag: {version, tag, date}, full name with any -N revision.

    Release only: the beta site never reads tags. Empty version on failure.
    """
    url = _tags_url()
    raw = _read_cache()
    entry = raw.get(url) or {}
    fresh = entry.get("at", 0) + VERSION_TTL > time.time()
    if cached_only or (
        not force and not _force_active() and fresh and "body" in entry
    ):
        tags = entry.get("body") or []
    else:
        try:
            tags = _get_json(url)
        except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError):
            tags = entry.get("body") or []
        else:
            raw[url] = {"at": time.time(), "body": tags}
            _write_cache(raw)
    best = None
    for tag in tags if isinstance(tags, list) else []:
        name = tag.get("name") or ""
        if not re.fullmatch(r"\d+(\.\d+)*(-\d+)?", name):
            continue
        date = (tag.get("commit") or {}).get("created_at") or ""
        rank = (_version_key(name), date)
        if best is None or rank > best[0]:
            best = (rank, {"version": name, "tag": name, "date": date})
    return best[1] if best else {"version": "", "tag": "", "date": ""}


def _stamp_book(raw):
    """installed_versions keyed by site; a legacy flat map is release's.

    Beta changelog versions and release tags are different namespaces, so each
    site keeps its own per-pack stamps and a site switch never compares across.
    """
    versions = raw.get("installed_versions") or {}
    if versions and all(isinstance(v, str) for v in versions.values()):
        return {"release": dict(versions)}
    return versions


def installed_version(pack):
    """Version stamped onto ONE pack for the ACTIVE site; empty when unrecorded.

    The stamp is per pack (brief 21): updating one list must not move another
    list's recorded version, so each pack carries its own entry.
    """
    book = _stamp_book(_read_cache())
    return str((book.get(site_mode()) or {}).get(pack) or "")


def mark_installed(pack, version=None):
    """Record the active site's version for one pack, leaving others alone."""
    raw = _read_cache()
    book = _stamp_book(raw)
    site = site_mode()
    stamps = book.get(site) or {}
    if version is None:
        remote = list_version(pack) if site == "beta" else site_version()
        version = remote.get("version")
    stamps[pack] = str(version or "")
    book[site] = stamps
    raw["installed_versions"] = book
    _write_cache(raw)
    return stamps[pack]


def update_status(pack=None, force=False, cached_only=False):
    """Per-pack verdict in the ACTIVE site's version space, with its mode.

    Release: the remote is the shared GitLab tag, full name including -N; the
    stamp equals it only after an Update at that exact tag. Beta: the remote is
    THAT list's changelog version; available keeps its honest comparison but
    the UI draws the beta badge unconditionally, so it never decides the label
    there. With no pack, beta has no single version and reports unknown.
    """
    mode = site_mode()
    if mode == "beta":
        remote = (
            list_version(pack, force=force, cached_only=cached_only)
            if pack
            else {"version": "", "date": "", "error": ""}
        )
    else:
        remote = site_version(force=force, cached_only=cached_only)
    local = installed_version(pack) if pack else ""
    got = remote.get("version") or ""
    return {
        "available": bool(got) and _version_key(got) > _version_key(local),
        "local": local,
        "remote": got,
        "date": remote.get("date") or "",
        "error": remote.get("error") or "",
        "mode": mode,
    }


# ---------- descriptors and slug discovery ----------
def descriptors(slug, base=None, force=False):
    """ModDesc[] for one list. Returns [] when the list is unknown."""
    try:
        body = fetch(LIST_PATH.format(slug=slug), base=_base(base), force=force)
    except ApiError:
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
def _cells(row_html):
    out = []
    for cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row_html, re.S | re.I):
        text = html.unescape(re.sub(r"<[^>]+>", " ", cell))
        out.append(" ".join(text.split()))
    return out


def _text(fragment):
    """Strip inline markup and entities from a page fragment."""
    return html.unescape(re.sub(r"<[^>]+>", "", fragment or "")).strip()


def fetch_text(path, base=None, force=False, ttl=TTL):
    """Read a document as text, skipping the JSON parse that fetch() applies.

    /lists/ is HTML: _get_json raises ValueError on it, and with an empty cache
    fetch() turns that into ApiError. Caching, TTL and the forced() block behave
    exactly as in fetch(), so Check for updates still re-reads it.
    """
    url = _base(base).rstrip("/") + path
    raw = _read_cache()
    entry = raw.get(url) or {}
    if (
        not force
        and not _force_active()
        and "body" in entry
        and entry.get("at", 0) + ttl > time.time()
    ):
        return entry["body"]
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "momw-custom-integrator",
            "Accept-Encoding": "gzip",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            payload = reply.read()
            if reply.headers.get("Content-Encoding") == "gzip":
                payload = gzip.decompress(payload)
            body = payload.decode("utf-8", "replace")
    except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
        if "body" in entry:
            return entry["body"]
        raise ApiError("%s: %s" % (url, exc)) from exc
    raw[url] = {"at": time.time(), "body": body}
    _write_cache(raw)
    return body


def page_meta(base=None, force=False):
    """slug -> {name, description, mod_count} from the lists index.

    One 11 KB document carries every field the pack cards show. It is read as
    text, and a failure is raised rather than swallowed: an empty dict here used
    to surface as a blank screen with no explanation.
    """
    body = fetch_text("/lists/", base=_base(base), force=force, ttl=CATALOG_TTL)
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
    if not force and previous:
        return previous

    if progress:
        progress(0, 1, "list index")
    meta = page_meta(base=base, force=force)
    if not meta:
        return previous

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

    raw[key] = {"at": time.time(), "entries": entries}
    _write_cache(raw)
    return entries


# ---------- the cached catalog ----------
def catalog_key(base=None):
    return "catalog:" + _base(base).rstrip("/")


def catalog(base=None):
    """Cached catalog only, never touches the network."""
    entry = _read_cache().get(catalog_key(base)) or {}
    return entry.get("entries") or {}


def catalog_age(base=None):
    entry = _read_cache().get(catalog_key(base)) or {}
    return time.time() - entry.get("at", 0) if entry.get("at") else None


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
        "list version: %s (%s)"
        % (status["remote"] or "?", status["date"][:10] or "unknown")
    )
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
        seeds = args.seed or list(before) or ["expanded-vanilla"]
        after = refresh_catalog(seeds, base=base, force=True)
        diff = changed(before, after)
        for kind in ("added", "updated", "removed"):
            if diff[kind]:
                print("%s: %s" % (kind, ", ".join(diff[kind])))
    entries = catalog(base)
    if not entries:
        print("catalog empty - run with --refresh --seed expanded-vanilla")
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
