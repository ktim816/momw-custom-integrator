"""Shared upstream-release helpers for the mlox CLI and the Tools Pack.

Both track a newest upstream release and stream a large asset to a temp
file; the version compare and the chunk loop live here once (DRY).
"""

from momw_integrator import momw_api


def update_available(installed, latest):
    """True/False once the session knows the upstream latest, else None.

    No installed version means nothing to update (False); an unknown upstream
    answer never claims an update (None).
    """
    if not installed:
        return False
    if not latest:
        return None
    try:
        installed_t = tuple(int(part) for part in installed.split("."))
    except ValueError:
        return None
    return latest > installed_t


def fetch_to(req, tmp, progress=None, sink=None):
    """Stream req into tmp, reporting progress(done, total).

    sink(chunk), when given, sees every chunk before it is written (the mlox
    sha256 digest); the Tools Pack passes none.
    """
    done = 0
    with momw_api.open_url(req, timeout=60) as resp, open(tmp, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            if sink is not None:
                sink(chunk)
            out.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)