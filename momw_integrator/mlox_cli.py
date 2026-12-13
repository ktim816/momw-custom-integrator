"""External mlox CLI: detection and on-demand download (brief 01).

mlox 1.1.5 is a separate upstream binary (rfuzzo/mlox, dormant since 2022).
It is never bundled with the app: Download mlox installs it into
~/.local/bin (owner decision 12-13), or the user installs it themselves.
There is no path field: detect() finds the CLI in ~/.local/bin or on PATH,
and plugin sorting runs through the detected binary. Without a valid one
Sort stays blocked.

A managed install is unpacked ONCE into ~/.local/lib/mlox/<version>/
(brief 03, owner 12-13): upstream ships only onefile assets, so the app
extracts the PyInstaller CArchive itself and runs the same pinned binary
with _MEIPASS2 + LD_LIBRARY_PATH, which skips the per-run unpacking.
"""

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import threading
import urllib.error
import urllib.request
import zlib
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
PINNED_VERSION = ".".join(map(str, MIN_VERSION))
INSTALL_DIR = Path.home() / ".local" / "bin"
# The extracted onedir tree lives beside the binary, keyed by version
# (brief 03). The .complete marker inside holds the exe sha256 it came from.
LIB_DIR = Path.home() / ".local" / "lib" / "mlox"
_VERSION_RE = re.compile(r"mlox_linux\s+(\d+)\.(\d+)\.(\d+)")

# PyInstaller CArchive (onedir extraction, brief 03): cookie at the end of
# the file, TOC entries !iIIiBc + a nul-padded name, zlib data when flag=1.
_MEI_MAGIC = b"MEI\014\013\012\013\016"
_COOKIE = struct.Struct("!8sIIii64s")
_TOC_ENTRY = struct.Struct("!iIIiBc")
_EXTRACT_LOCK = threading.Lock()
# Stat keys whose extraction already failed this process: never retried.
_EXTRACT_TRIED = set()
_DIGEST_CACHE = {}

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
            extra = run_env(path)
            env = dict(os.environ, **extra) if extra else None
            run = subprocess.run(
                sandbox.host_command([str(path), "-v"], env=env),
                capture_output=True, text=True, timeout=60, env=env,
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
            if result["state"] == "ok":
                # Lazy onedir extraction for an install that predates the
                # tree (brief 03); off the UI thread, once per process.
                ensure_extracted(exe, result["version"])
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
    partial file behind. After the install the onedir tree is extracted once
    (brief 03); an extraction failure leaves a working onefile install.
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
        # One-time onedir unpacking (brief 03). A failed extraction never
        # fails the install: the binary still works as onefile, slower.
        ensure_extracted(target, version=PINNED_VERSION)
        return str(target), ""
    except (OSError, ValueError, urllib.error.URLError) as exc:
        momw_api.discard_partial(tmp)
        return "", momw_api.brief_error(exc)


def _managed(exe):
    """True for the app-managed install in ~/.local/bin, not a user PATH binary."""
    return bool(exe) and Path(exe).expanduser().parent == INSTALL_DIR


def _exe_digest(path):
    """sha256 of the binary, cached per (path, mtime, size) for this process."""
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _DIGEST_CACHE:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        _DIGEST_CACHE[key] = digest.hexdigest()
    return _DIGEST_CACHE[key]


def _ready_tree(exe):
    """The extracted tree matching exe's content, or None. Never extracts."""
    if not _managed(exe):
        return None
    try:
        digest = _exe_digest(Path(exe))
        candidates = list(LIB_DIR.iterdir())
    except OSError:
        return None
    for tree in candidates:
        marker = tree / ".complete"
        try:
            if marker.is_file() and marker.read_text("utf-8").strip() == digest:
                return tree
        except OSError:
            continue
    return None


def run_env(exe):
    """Environment overrides for a managed install with a ready onedir tree.

    _MEIPASS2 makes the onefile bootloader reuse the extracted tree instead
    of unpacking it on every run (and keeps it on exit); LD_LIBRARY_PATH lets
    it find the bundled libpython/Qt libraries. Empty without a ready tree:
    a user binary on PATH runs as plain onefile, exactly as before.
    """
    tree = _ready_tree(exe)
    if tree is None:
        return {}
    return {"_MEIPASS2": str(tree), "LD_LIBRARY_PATH": str(tree)}


def extract_archive(exe, dest):
    """Extract the PyInstaller CArchive appended to a onefile binary into dest.

    stdlib only (struct + zlib). File entries are written byte-for-byte,
    'b' binaries become executable, 'o' runtime options are not files.
    Raises ValueError on a malformed archive, OSError on I/O failure.
    """
    data = Path(exe).read_bytes()
    pos = data.rfind(_MEI_MAGIC)
    if pos < 0:
        raise ValueError("not a PyInstaller onefile binary (no CArchive cookie)")
    try:
        _, pkg_len, toc_off, toc_len, _, _ = _COOKIE.unpack_from(data, pos)
        pkg_start = pos + _COOKIE.size - pkg_len
        if pkg_start < 0:
            raise ValueError("bad CArchive package length")
        toc = data[pkg_start + toc_off:pkg_start + toc_off + toc_len]
        offset = 0
        while offset < len(toc):
            entry_len, doff, dlen, ulen, flag, typ = _TOC_ENTRY.unpack_from(toc, offset)
            name = toc[offset + _TOC_ENTRY.size:offset + entry_len]
            name = name.split(b"\0")[0].decode("utf-8")
            offset += entry_len
            if typ == b"o":
                continue
            if name.startswith("/") or ".." in Path(name).parts:
                raise ValueError("unsafe archive entry name: %r" % name)
            raw = data[pkg_start + doff:pkg_start + doff + dlen]
            blob = zlib.decompress(raw) if flag else raw
            if len(blob) != ulen:
                raise ValueError("uncompressed size mismatch for %s" % name)
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(blob)
            if typ == b"b":
                target.chmod(0o755)
    except (struct.error, zlib.error) as exc:
        raise ValueError("malformed CArchive: %s" % exc) from exc


def ensure_extracted(exe, version=None):
    """The ready onedir tree for a managed install, extracting once if missing.

    Idempotent: the .complete marker (the exe sha256) proves the tree. A miss
    is attempted once per process; on failure the partial tree is removed and
    None returned — the binary keeps working as onefile. After a successful
    new extraction the other version directories are pruned. Never raises.
    """
    if not _managed(exe):
        return None
    tree = _ready_tree(exe)
    if tree is not None:
        return tree
    path = Path(exe)
    try:
        st = path.stat()
    except OSError:
        return None
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _EXTRACT_LOCK:
        tree = _ready_tree(exe)
        if tree is not None:
            return tree
        if key in _EXTRACT_TRIED:
            return None
        _EXTRACT_TRIED.add(key)
        partial = None
        try:
            digest = _exe_digest(path)
            if version is None:
                # Without a probed version only the pinned release can be named.
                version = PINNED_VERSION if digest == RELEASE_SHA256 else None
            if version is None:
                return None
            final = LIB_DIR / version
            partial = LIB_DIR / (version + ".partial")
            shutil.rmtree(partial, ignore_errors=True)
            partial.mkdir(parents=True)
            extract_archive(path, partial)
            (partial / ".complete").write_text(digest, "utf-8")
            if final.exists():
                shutil.rmtree(final)
            partial.replace(final)
            for old in LIB_DIR.iterdir():
                if old != final and old.is_dir():
                    shutil.rmtree(old, ignore_errors=True)
            return final
        except (OSError, ValueError):
            if partial is not None:
                shutil.rmtree(partial, ignore_errors=True)
            return None