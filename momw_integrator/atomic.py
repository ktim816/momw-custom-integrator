"""One owner of the atomic state-write pattern: staging file + os.replace.

A process kill (earlyoom, window close, a daemon worker dying mid-write)
can never leave a truncated state file: a reader sees either the old
content or the new. No fsync: the rename gives process-kill atomicity,
and fsync would only add write amplification on the owner's SMR disk.

Staging is a unique mkstemp name in the target's own directory: two
concurrent writers of one target never share a staging file, and a failed
write unlinks its own staging litter (brief 71).
"""

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def _staged(path):
    """Yield a private staging fd; rename on success, unlink on any failure."""
    p = Path(path)
    fd, name = tempfile.mkstemp(dir=p.parent, prefix=p.name + ".", suffix=".tmp")
    tmp = Path(name)
    try:
        yield fd
        os.replace(tmp, p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def atomic_write_text(path, text, encoding="utf-8", newline=None):
    with _staged(path) as fd:
        with os.fdopen(fd, "w", encoding=encoding, newline=newline) as fh:
            fh.write(text)


def atomic_write_bytes(path, data):
    """Byte-faithful sibling: a backup must never re-encode the live file."""
    with _staged(path) as fd:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)