"""Installed OpenMW version: a narrow parser and a host probe (brief 24).

Only an unambiguous release number is confident. An RC suffix, a revision,
a missing binary or a failed call all yield None, so the GUI warns instead
of blocking: absence of data is never a verdict.
"""

import re
import subprocess

from . import sandbox

_BARE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
# The number must end its line: "0.52.0 (revision abc)" and "0.52.0-RC1"
# stay unknown, while log noise on OTHER lines is ignored.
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


def probe():
    """Blocking openmw --version through the host shim; (version, raw, error).

    Worker threads only. PATH resolves the binary on the host and through
    flatpak-spawn --host inside Flatpak; no path is hardcoded.
    """
    try:
        run = subprocess.run(
            sandbox.host_command(["openmw", "--version"]),
            capture_output=True,
            text=True,
            timeout=15,
        )
    except FileNotFoundError:
        return None, "", "openmw not found on PATH"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "", str(exc)
    raw = ((run.stdout or "") + "\n" + (run.stderr or "")).strip()
    if run.returncode != 0:
        return None, raw, "openmw --version exited with code %d" % run.returncode
    version = parse_installed(raw)
    if version is None:
        return None, raw, "unrecognized version output"
    return version, raw, ""
