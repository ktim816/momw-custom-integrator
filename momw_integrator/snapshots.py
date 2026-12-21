"""Snapshot ring for the shared TOML and openmw.cfg (brief 87).

Every app write to momw-customizations.toml and every openmw.cfg change
leaves the PRE-write live bytes in a ring under the app state dir, newest
KEEP per role. Both files are shared, so the ring is shared, NOT per-pack.
Restore is a manual file copy (owner): no History dialog, no restore UI.

Supersedes the single rolling <path>.bak of brief 71; byte-faithfulness
carries over (raw bytes, never a text re-encode). Existing on-disk .bak
files are left untouched. No fsync (SMR): capture rides atomic_write_bytes.
"""

from datetime import datetime, timezone
from pathlib import Path

from .atomic import atomic_write_bytes
from .config import APP_STATE_DIR

KEEP = 5
EXT = {"customizations": ".toml", "cfg": ".cfg"}


def ring_dir(role):
    return APP_STATE_DIR / "snapshots" / role


def capture(role, path):
    """Snapshot the live bytes of path into the role's ring; prune to KEEP.

    Returns the snapshot path, or None when the source file is absent.
    Names are UTC-timestamped and collision-safe; the oldest entries beyond
    KEEP are pruned in the same pass. Name order is chronological, so a
    plain sort picks the newest.
    """
    p = Path(path)
    if not p.is_file():
        return None
    data = p.read_bytes()
    directory = ring_dir(role)
    directory.mkdir(parents=True, exist_ok=True)
    ext = EXT[role]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    name = stamp + ext
    n = 0
    while (directory / name).exists():
        n += 1
        name = "%s-%d%s" % (stamp, n, ext)
    target = directory / name
    atomic_write_bytes(target, data)
    entries = sorted(q for q in directory.iterdir() if q.suffix == ext)
    for old in entries[:-KEEP]:
        old.unlink()
    return target
