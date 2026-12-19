"""Download external rule files into a caller-chosen directory.

Two independent groups so the UI can pull mlox rules and MOMW seeds separately.
Progress is reported through a callback; nothing is printed here.
"""

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

from . import momw_api
from .atomic import atomic_write_text
from .config import APP_STATE_DIR
from .momw_api import GITLAB_DATA

MLOX_SOURCES = (
    (
        "mlox_base.txt",
        "https://raw.githubusercontent.com/DanaePlays/mlox-rules/main/mlox_base.txt",
    ),
    (
        "mlox_user.txt",
        "https://raw.githubusercontent.com/DanaePlays/mlox-rules/main/mlox_user.txt",
    ),
)
SEED_SOURCES = (
    ("data-path-order.yml", GITLAB_DATA + "/data-path-order.yml"),
    ("plugin-order.yml", GITLAB_DATA + "/plugin-order.yml"),
)
GROUPS = {"mlox": MLOX_SOURCES, "seeds": SEED_SOURCES}
LABELS = {"mlox": "mlox rules", "seeds": "MOMW seed YAMLs"}

# Shared stamp book at the state root (not per-pack): each source's upstream
# ETag, recorded on a SUCCESSFUL pull only. Local mtime/content are NOT the
# signal - the app writes managed order sections into the seed YAMLs.
STAMP_FILE = APP_STATE_DIR / "pull-stamps.json"
# Session cache of the upstream stamps: group -> {name: ETag or None}.
# None = unknown (offline/drift); a known group answers warm, an unknown
# source re-asks. Mirrors mlox_cli/tools_pack fetch_latest semantics.
_LATEST = {}


def _read_book():
    try:
        data = json.loads(STAMP_FILE.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _record_stamps(stamps):
    """Merge successful-pull ETags into the book; never raises."""
    fresh = {n: s for n, s in stamps.items() if s}
    if not fresh:
        return
    book = _read_book()
    book.update(fresh)
    try:
        STAMP_FILE.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(STAMP_FILE, json.dumps(book, indent=2, sort_keys=True))
    except OSError:
        pass


def _probe_stamp(url, book_stamp):
    """One source's upstream ETag via the cheapest reliable validator.

    Both hosts (GitHub raw, GitLab raw) return ETag and honour a conditional
    HEAD: 304 when unchanged, 200 with a fresh ETag when moved (measured,
    brief 73 step 0). No body is ever transferred. Offline/drift/missing
    validator = None (unknown), never a claim.
    """
    headers = {"User-Agent": "momw-custom-integrator"}
    if book_stamp:
        headers["If-None-Match"] = book_stamp
    req = urllib.request.Request(url, headers=headers, method="HEAD")
    try:
        with momw_api.open_url(req, timeout=20) as resp:
            if resp.status == 304:
                return book_stamp
            if resp.status == 200:
                return resp.headers.get("ETag") or None
            return None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def fetch_latest(group):
    """Per-source upstream stamps for one group; session-cached, never raises.

    Returns {name: ETag or None}. A fully known group answers warm; any
    unknown source re-asks. Offline/drift leaves that source None.
    """
    sources = GROUPS.get(group)
    if not sources:
        return {}
    cached = _LATEST.get(group)
    if cached and all(v is not None for v in cached.values()):
        return cached
    book = _read_book()
    stamps = {name: _probe_stamp(url, book.get(name)) for name, url in sources}
    _LATEST[group] = stamps
    return stamps


def update_available(group):
    """True/False/None like upstream.update_available, over the stamp book.

    True when any source's remote stamp differs from the book; False when
    all match; None when unknown (not checked, offline, drifted, or no book
    entry yet). A missing book entry never claims an update.
    """
    sources = GROUPS.get(group)
    remote = _LATEST.get(group)
    if not sources or remote is None:
        return None
    book = _read_book()
    verdicts = []
    for name, _url in sources:
        r, b = remote.get(name), book.get(name)
        if r is None or b is None:
            verdicts.append(None)
        else:
            verdicts.append(r != b)
    if any(v is True for v in verdicts):
        return True
    if all(v is False for v in verdicts):
        return False
    return None


def _fetch(name, url, dest):
    """Download one source into dest; return (name, ok, detail, stamp)."""
    target = dest / name
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "momw-custom-integrator"}
        )
        with momw_api.open_url(req, timeout=20) as resp:
            stamp = resp.headers.get("ETag")
            raw = momw_api.read_body(resp)
        text = raw.decode("utf-8")
        if not text.strip():
            raise ValueError("empty file received")
        if text.lstrip().lower().startswith(("<!doctype", "<html")):
            raise ValueError("HTML received instead of a rule file")
        atomic_write_text(target, text, newline="\n")
        return (name, True, "%d bytes" % len(raw), stamp)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        # atomic_write_text unlinks its own staging file on failure.
        return (name, False, momw_api.brief_error(exc), None)


def pull(group, dest_dir, progress=None):
    """Return (all_ok, [(name, ok, detail), ...]). Never raises."""
    sources = GROUPS.get(group)
    if not sources:
        return False, [(group, False, "unknown group")]
    dest = Path(dest_dir)
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, [(dest.name, False, str(exc))]

    total = len(sources)
    results = [None] * total
    # Downloads overlap; progress and results stay in source order so the
    # caller sees the same message sequence as a sequential pull.
    def run(index, name, url):
        results[index] = _fetch(name, url, dest)

    threads = [
        threading.Thread(target=run, args=(i, n, u), daemon=True)
        for i, (n, u) in enumerate(sources)
    ]
    for thread in threads:
        thread.start()
    for index, (name, _url) in enumerate(sources):
        if progress:
            progress(index, total, name)
        threads[index].join()
        if progress:
            progress(index + 1, total, name)
    # A successful pull records the upstream stamps and settles the session
    # cache to them, so the badge clears immediately (brief 73). A failed
    # source keeps its old remote stamp: its badge stays until it pulls.
    stamps = {n: s for (n, ok, _d, s) in results if ok and s}
    if stamps:
        _record_stamps(stamps)
        _LATEST.setdefault(group, {}).update(stamps)
    return all(r[1] for r in results), [(n, ok, d) for (n, ok, d, _s) in results]
