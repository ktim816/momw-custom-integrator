"""Pure parsers of the Modding-OpenMW data plane (brief 17 split).

The lowest momw_api layer: the shared ApiError type, the compiled patterns
and the stateless parsers (changelog TOML, site card grid, OpenMW callout,
catalog diff). No transport, no cache, no settings — stdlib only.
"""

import html
import re
import tomllib

__all__ = [
    "ApiError",
    "CHANGELOG_NAME",
    "_REQUIRED_OPENMW",
    "_LIST_CARD",
    "_LIST_TITLE",
    "version_key",
    "parse_changelog",
    "_text",
    "_meta_from_body",
    "parse_required",
    "changed",
]


class ApiError(RuntimeError):
    pass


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


def version_key(text):
    """Numeric order of a dotted version, for comparisons and the descent."""
    return tuple(int(x) for x in re.findall(r"\d+", str(text or "")))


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


def parse_required(body):
    """The engine requirement from the version callout, or None.

    The version is literal text in the template; the {% url %} tag sits in
    the link only and is never parsed.
    """
    m = _REQUIRED_OPENMW.search(body or "")
    return "%s.%s" % (m.group(1), m.group(2)) if m else None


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