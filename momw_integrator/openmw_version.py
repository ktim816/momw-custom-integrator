"""Installed OpenMW version: a narrow parser and a host probe (brief 24).

Only an unambiguous release number is confident. An RC suffix, a revision,
a missing binary or a failed call all yield None, so the GUI warns instead
of blocking: absence of data is never a verdict.
"""

import json
import os
import re
import subprocess

from . import sandbox
from .atomic import atomic_write_text
from .config import APP_STATE_DIR

# A successful probe is stored against the binary's identity (owner 12-14):
# an unchanged OpenMW is never re-run on a warm app start or a site switch
# (the binary is site-independent). Only Check for updates forces a fresh
# measurement.
PROBE_CACHE = APP_STATE_DIR / "openmw-probe.json"

_BARE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
# The number must end its line so RC/revision suffixes stay unknown.
_LINE = re.compile(
    r"OpenMW\s+(?:version\s+)?(\d+)\.(\d+)(?:\.(\d+))?\s*$", re.I | re.M
)


def parse_installed(text):
    """(major, minor) from a clean version statement, else None.

    Accepts a bare "X.Y[.Z]" string or an "OpenMW [version] X.Y[.Z]" line
    with nothing after the number. The patch level is below the requirement's
    granularity and is dropped.
    """
    s = (text or "").strip()
    m = _BARE.fullmatch(s) or _LINE.search(s)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None


def _binary_path():
    """Full host path of the openmw the probe measures; "" when unresolvable.

    Same shim as the measurement, so the label names the binary actually run.
    Labeling only: a missing path never changes the verdict.
    """
    try:
        run = subprocess.run(
            sandbox.host_command(["sh", "-c", "command -v openmw"]),
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (run.stdout or "").strip() if run.returncode == 0 else ""


def cached_probe():
    """The stored answer while the binary keeps its path, mtime and size.

    None on any mismatch or unreadable cache: the caller measures again.
    A file read plus one stat, cheap enough for the UI thread: a warm site
    switch settles the gate without a worker or a spinner (owner 12-14).
    """
    try:
        entry = json.loads(PROBE_CACHE.read_text("utf-8"))
        st = os.stat(entry["path"])
        if (st.st_mtime_ns, st.st_size) == (entry["mtime_ns"], entry["size"]):
            return tuple(entry["version"]), entry["raw"], "", entry["path"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _store_probe(path, identity, version, raw):
    try:
        atomic_write_text(PROBE_CACHE, json.dumps({
            "path": path,
            "mtime_ns": identity[0],
            "size": identity[1],
            "version": list(version),
            "raw": raw,
        }))
    except OSError:
        pass


def probe(force=False):
    """Blocking openmw --version through the host shim; (version, raw, error, path).

    Worker threads only. PATH resolves the binary on the host and through
    flatpak-spawn --host inside Flatpak; no path is hardcoded. raw carries both
    streams so an UNKNOWN reason can show what the engine actually printed.

    A cached answer for the same binary (path + mtime + size) skips both
    subprocess launches; force=True always measures. Only a confident version
    is cached: failures stay cheap and are retried on the next probe.
    """
    if not force:
        cached = cached_probe()
        if cached is not None:
            return cached
    path = _binary_path()
    identity = None
    if path:
        try:
            st = os.stat(path)
            identity = (st.st_mtime_ns, st.st_size)
        except OSError:
            pass
    try:
        run = subprocess.run(
            sandbox.host_command(["openmw", "--version"]),
            capture_output=True,
            text=True,
            timeout=15,
        )
    except FileNotFoundError:
        return None, "", "openmw not found on PATH", path
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "", str(exc), path
    raw = ((run.stdout or "") + "\n" + (run.stderr or "")).strip()
    if run.returncode != 0:
        return None, raw, "openmw --version exited with code %d" % run.returncode, path
    version = parse_installed(raw)
    if version is None:
        return None, raw, "unrecognized version output", path
    if identity is not None:
        _store_probe(path, identity, version, raw)
    return version, raw, "", path
