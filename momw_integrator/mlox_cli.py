"""External mlox CLI: detection and on-demand download (brief 01).

mlox 1.1.5 is a separate upstream binary (rfuzzo/mlox, dormant since 2022).
It is never bundled with the app: Download mlox installs it into
~/.local/bin (owner decision 12-13), or the user installs it themselves.
There is no path field: detect() finds the CLI in ~/.local/bin or on PATH,
and plugin sorting runs through the detected binary. Without a valid one
Sort stays blocked.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

from . import momw_api, sandbox

RELEASE_URL = (
    "https://github.com/rfuzzo/mlox/releases/download/1.1.5/mlox_linux"
)
LATEST_URL = "https://api.github.com/repos/rfuzzo/mlox/releases/latest"
# The GitHub API exposes no digest for this 2022 release (owner decision
# 12-13): the official asset's hash is pinned here, verified against a fresh
# download on 2026-12-13.
RELEASE_SHA256 = "3e2629d7a6763841cd38c3c2c97ba97d1b7e4bac89d92d36534dd42bf42d6413"
MIN_VERSION = (1, 1, 5)
INSTALL_DIR = Path.home() / ".local" / "bin"
_VERSION_RE = re.compile(r"mlox_linux\s+(\d+)\.(\d+)\.(\d+)")

_PROBE_CACHE = {}
_PROBE_WAITERS = {}
_HOST_WHICH = None
# Session cache of the upstream latest release: None = not checked yet,
# () = checked and unknown (offline/drift), tuple = the version.
_LATEST = None


def fetch_latest():
    """Ask GitHub for the newest mlox release tag; session-cached, never raises."""
    global _LATEST
    req = urllib.request.Request(
        LATEST_URL,
        headers={"User-Agent": "momw-custom-integrator",
                 "Accept": "application/vnd.github+json"},
    )
    try:
        with momw_api.open_url(req, timeout=20) as resp:
            data = json.load(resp)
        match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)$", str(data.get("tag_name") or ""))
        _LATEST = tuple(int(g) for g in match.groups()) if match else ()
    except (OSError, ValueError, urllib.error.URLError):
        _LATEST = ()
    return _LATEST


def update_available(version):
    """True/False once the session knows the upstream latest, else None.

    No installed version means nothing to update (False); an unknown upstream
    answer never claims an update (None).
    """
    if not version:
        return False
    if not _LATEST:
        return None
    try:
        installed = tuple(int(part) for part in version.split("."))
    except ValueError:
        return None
    return _LATEST > installed


def detect():
    """The installed mlox_linux: ~/.local/bin first, then PATH. "" when absent.

    Inside Flatpak the sandbox PATH is the runtime's, so a host PATH install
    needs one host-spawned `command -v`; its answer is session-cached.
    """
    global _HOST_WHICH
    local = INSTALL_DIR / "mlox_linux"
    if local.is_file():
        return str(local)
    found = shutil.which("mlox_linux")
    if found:
        return found
    if sandbox.is_flatpak():
        if _HOST_WHICH is None:
            try:
                run = subprocess.run(
                    sandbox.host_command(["sh", "-c", "command -v mlox_linux"]),
                    capture_output=True, text=True, timeout=15,
                )
                lines = run.stdout.strip().splitlines()
                _HOST_WHICH = lines[0] if run.returncode == 0 and lines else ""
            except (OSError, subprocess.TimeoutExpired):
                _HOST_WHICH = ""
        return _HOST_WHICH
    return ""


def _parse_version(text):
    m = _VERSION_RE.search(text or "")
    return tuple(int(g) for g in m.groups()) if m else None


def probe(exe):
    """Detect the binary at exe: missing / not_executable / old / ok / error.

    The -v run is cached per (path, mtime, size): the Paths screen validates
    on every keystroke and must not respawn the 97 MB PyInstaller binary.
    """
    exe = str(exe or "")
    if not exe:
        return {"state": "missing", "version": "", "detail": ""}
    path = Path(exe).expanduser()
    try:
        st = path.stat()
    except OSError:
        return {"state": "missing", "version": "", "detail": ""}
    if not path.is_file():
        return {"state": "missing", "version": "", "detail": ""}
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key in _PROBE_CACHE:
        return _PROBE_CACHE[key]
    if not os.access(path, os.X_OK):
        result = {"state": "not_executable", "version": "", "detail": str(path)}
    else:
        try:
            run = subprocess.run(
                sandbox.host_command([str(path), "-v"]),
                capture_output=True, text=True, timeout=60,
            )
            version = _parse_version(run.stdout)
            if version is None:
                result = {
                    "state": "error", "version": "",
                    "detail": "no version in mlox -v output",
                }
            elif version < MIN_VERSION:
                result = {
                    "state": "old",
                    "version": ".".join(map(str, version)),
                    "detail": "",
                }
            else:
                result = {
                    "state": "ok",
                    "version": ".".join(map(str, version)),
                    "detail": "",
                }
        except (OSError, subprocess.TimeoutExpired) as exc:
            result = {"state": "error", "version": "", "detail": str(exc)}
    _PROBE_CACHE[key] = result
    return result


def _probe_key(exe):
    """Cache key for an executable file; None for the instant states."""
    exe = str(exe or "")
    if not exe:
        return None
    path = Path(exe).expanduser()
    try:
        st = path.stat()
    except OSError:
        return None
    if not path.is_file() or not os.access(path, os.X_OK):
        return None
    return (str(path), st.st_mtime_ns, st.st_size)


def probe_async(exe, on_ready):
    """probe() without blocking the caller on the slow -v run.

    Instant states and cache hits answer synchronously; a cold probe runs on
    a worker thread and on_ready(result) fires there (GUI callers marshal via
    GLib.idle_add). Concurrent callers for one key share a single run.
    """
    key = _probe_key(exe)
    if key is None or key in _PROBE_CACHE:
        result = probe(exe)
        on_ready(result)
        return result
    waiters = _PROBE_WAITERS.setdefault(key, [])
    waiters.append(on_ready)
    if len(waiters) == 1:
        def work():
            result = probe(exe)
            for callback in _PROBE_WAITERS.pop(key, []):
                callback(result)

        threading.Thread(target=work, daemon=True).start()
    return {"state": "pending", "version": "", "detail": ""}


def download(dest_dir=None, progress=None):
    """Install the pinned 1.1.5 asset; return (path, error).

    dest_dir defaults to ~/.local/bin (owner decision 12-13): a system-wide
    user CLI install, no path dialog. progress(done_bytes, total_bytes) rides
    the worker thread. The sha256 is checked against RELEASE_SHA256 before
    the file becomes executable; a mismatch or a network failure leaves no
    partial file behind.
    """
    dest = Path(dest_dir).expanduser() if dest_dir else INSTALL_DIR
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return "", str(exc)
    tmp = dest / "mlox_linux.download"
    try:
        req = urllib.request.Request(
            RELEASE_URL, headers={"User-Agent": "momw-custom-integrator"}
        )
        digest = hashlib.sha256()
        done = 0
        with momw_api.open_url(req, timeout=60) as resp, open(tmp, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                digest.update(chunk)
                out.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if digest.hexdigest() != RELEASE_SHA256:
            raise ValueError(
                "sha256 mismatch: expected %s..., got %s..."
                % (RELEASE_SHA256[:12], digest.hexdigest()[:12])
            )
        os.chmod(tmp, 0o755)
        target = dest / "mlox_linux"
        tmp.replace(target)
        return str(target), ""
    except (OSError, ValueError, urllib.error.URLError) as exc:
        momw_api.discard_partial(tmp)
        return "", momw_api.brief_error(exc)