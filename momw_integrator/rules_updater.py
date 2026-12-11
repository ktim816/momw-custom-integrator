"""Download external rule files into a caller-chosen directory.

Two independent groups so the UI can pull mlox rules and MOMW seeds separately.
Progress is reported through a callback; nothing is printed here.
"""

import threading
import urllib.error
import urllib.request
from pathlib import Path

from . import momw_api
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


def _fetch(name, url, dest):
    """Download one source into dest; return (name, ok, detail)."""
    tmp = dest / (name + ".download")
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "momw-custom-integrator"}
        )
        with momw_api.open_url(req, timeout=20) as resp:
            raw = momw_api.read_body(resp)
        text = raw.decode("utf-8")
        if not text.strip():
            raise ValueError("empty file received")
        if text.lstrip().lower().startswith(("<!doctype", "<html")):
            raise ValueError("HTML received instead of a rule file")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        tmp.replace(dest / name)
        return (name, True, "%d bytes" % len(raw))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        return (name, False, momw_api.brief_error(exc))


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
    return all(r[1] for r in results), results
