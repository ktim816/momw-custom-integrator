"""One owner of the atomic state-write pattern: tmp file + os.replace.

A process kill (earlyoom, window close, a daemon worker dying mid-write)
can never leave a truncated state file: a reader sees either the old
content or the new. No fsync: the rename gives process-kill atomicity,
and fsync would only add write amplification on the owner's SMR disk.
"""

import os
from pathlib import Path


def tmp_path(path):
    """The staging name atomic_write_text writes before the rename."""
    return Path(str(path) + ".tmp")


def atomic_write_text(path, text, encoding="utf-8", newline=None):
    tmp = tmp_path(path)
    tmp.write_text(text, encoding=encoding, newline=newline)
    os.replace(tmp, path)