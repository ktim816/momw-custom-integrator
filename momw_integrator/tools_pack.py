"""MOMW Tools Pack: version tracking and on-demand download/update.

The pack is never bundled with the app. Versions are tracked by the GitLab
tags; the binaries come from the generic package registry (the CI `upload`
stage publishes momw-tools-pack-linux.tar.gz there) because the tag archive
itself carries only sources. An update replaces the pack folder's whole
content; the user's .json/.toml settings are carried into backup/ inside the
new pack, and that backup itself rides along on every later update.
"""

import json
import re
import shutil
import tarfile
import urllib.error
import urllib.request
import zlib
from pathlib import Path

from . import momw_api, tools, upstream

TAGS_URL = (
    "https://gitlab.com/api/v4/projects/modding-openmw%2Fmomw-tools-pack"
    "/repository/tags?per_page=20"
)
BACKUP_DIR = "backup"
CONFIG_SUFFIXES = (".json", ".toml")
_TAG_RE = re.compile(r"^v?(\d+(?:\.\d+)*)$")
# Session cache of the upstream latest tag: None = not checked yet,
# () = checked and unknown (offline/drift), tuple = the version.
_LATEST = None


def archive_url(tag):
    return (
        "https://gitlab.com/api/v4/projects/modding-openmw%%2Fmomw-tools-pack"
        "/packages/generic/momw-tools-pack/%s/momw-tools-pack-linux.tar.gz" % tag
    )


def fetch_latest():
    """Ask GitLab for the newest numeric tools pack tag; session-cached,
    never raises. Tag order is not trusted: the maximum version wins.
    A known answer is reused; only an unknown one (() or None) re-asks."""
    global _LATEST
    if _LATEST:
        return _LATEST
    req = urllib.request.Request(
        TAGS_URL,
        headers={"User-Agent": "momw-custom-integrator",
                 "Accept": "application/json"},
    )
    try:
        with momw_api.open_url(req, timeout=20) as resp:
            data = json.loads(momw_api.read_body(resp).decode("utf-8", "replace"))
        if not isinstance(data, list):
            raise ValueError("tags listing: unexpected response")
        best = ()
        for tag in data:
            match = _TAG_RE.match(str(tag.get("name") or ""))
            if match:
                best = max(best, tuple(int(p) for p in match.group(1).split(".")))
        _LATEST = best
    except (OSError, ValueError, urllib.error.URLError):
        _LATEST = ()
    return _LATEST


def installed_version(root):
    """The pack version from its version.txt; "" when absent/unreadable."""
    return tools.pack_versions(root).get("pack", "")


def update_available(version):
    """True/False once the session knows the upstream latest, else None.

    No installed version means nothing to update (False); an unknown upstream
    answer never claims an update (None). Same semantics as mlox_cli.
    """
    return upstream.update_available(version, _LATEST)


def _fetch(url, tmp, progress):
    req = urllib.request.Request(
        url, headers={"User-Agent": "momw-custom-integrator"}
    )
    upstream.fetch_to(req, tmp, progress)


def _carry_backup(old_dir, new_dir):
    """User .json/.toml settings into backup/ inside the new pack.

    The previous backup/ is carried over first; root files then overwrite
    same-named entries: the root copy is the state the tools wrote last.
    """
    backup = new_dir / BACKUP_DIR
    old_backup = old_dir / BACKUP_DIR
    if old_backup.is_dir():
        shutil.copytree(old_backup, backup, dirs_exist_ok=True)
    for f in sorted(old_dir.iterdir()):
        if f.is_file() and f.suffix.lower() in CONFIG_SUFFIXES:
            backup.mkdir(exist_ok=True)
            shutil.copy2(f, backup / f.name)


def download(dest, tag, progress=None, stage=None):
    """Download the tag's linux archive and replace dest's content.

    Returns (path, error). The archive is unpacked into a staging directory
    beside dest and becomes the new pack content, so the folder keeps the
    user's name, never a versioned one. Upstream tars the pack CONTENT
    (root-level files); a lone top directory is descended into. The swap is
    rename-based with a rollback: the previous content is deleted only after
    the new pack is in place. progress(done, total) rides the download;
    stage(text) names the unpack/replace phases. A failed download or unpack
    leaves the old pack untouched and no partial files behind.
    """
    dest = Path(dest).expanduser()
    if dest.exists() and not dest.is_dir():
        return "", "not a directory: %s" % dest
    parent = dest.parent
    tmp = parent / (dest.name + ".download.tar.gz")
    unpack = parent / (dest.name + ".unpack")
    old = parent / (dest.name + ".old")
    try:
        parent.mkdir(parents=True, exist_ok=True)
        # A crashed previous swap may have left the pack under .old.
        if not dest.exists() and old.is_dir():
            old.rename(dest)
        shutil.rmtree(unpack, ignore_errors=True)
        if old.exists():
            shutil.rmtree(old)
        _fetch(archive_url(tag), tmp, progress)
        if stage:
            stage("Extracting Tools Pack")
        unpack.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tmp, "r:gz") as tar:
            tar.extractall(unpack, filter="data")
        entries = list(unpack.iterdir())
        if not entries:
            raise ValueError("empty archive")
        new = entries[0] if len(entries) == 1 and entries[0].is_dir() else unpack
        if dest.is_dir():
            _carry_backup(dest, new)
        if stage:
            stage("Replacing Tools Pack contents")
        if dest.exists():
            dest.rename(old)
        try:
            new.rename(dest)
        except OSError:
            if old.is_dir() and not dest.exists():
                old.rename(dest)
            raise
        shutil.rmtree(old, ignore_errors=True)
        shutil.rmtree(unpack, ignore_errors=True)
        tmp.unlink()
        return str(dest), ""
    except (
        OSError, ValueError, EOFError, zlib.error, urllib.error.URLError,
        tarfile.TarError,
    ) as exc:
        momw_api.discard_partial(tmp)
        shutil.rmtree(unpack, ignore_errors=True)
        return "", momw_api.brief_error(exc)