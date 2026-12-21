"""Backup slot ring for the shared TOML and openmw.cfg (brief 87).

Every app write to momw-customizations.toml and every openmw.cfg change
leaves the PRE-write live bytes in one of five fixed slots NEXT TO the live
file: <path>.bak1 .. <path>.bak5 (owner 12-21: fixed slots, not a state-dir
ring). A capture fills the first free slot, or overwrites the oldest (mtime)
once all five exist. The slots are interchangeable full copies; restore is a
manual file copy (owner): no History dialog, no restore UI.

Supersedes the single rolling <path>.bak of brief 71; byte-faithfulness
carries over (raw bytes, never a text re-encode). A legacy plain .bak is not
a slot and stays untouched. No fsync (SMR): capture rides atomic_write_bytes.
"""

from pathlib import Path

from .atomic import atomic_write_bytes

SLOTS = 5


def slot_paths(path):
    p = str(path)
    return [Path(p + ".bak%d" % i) for i in range(1, SLOTS + 1)]


def capture(path):
    """Snapshot the live bytes of path into a free slot, else the oldest.

    Returns the slot path, or None when the source file is absent. Oldest =
    earliest mtime, name as the deterministic tie-break.
    """
    p = Path(path)
    if not p.is_file():
        return None
    data = p.read_bytes()
    slots = slot_paths(p)
    free = [s for s in slots if not s.exists()]
    if free:
        target = free[0]
    else:
        target = min(slots, key=lambda s: (s.stat().st_mtime_ns, s.name))
    atomic_write_bytes(target, data)
    return target
