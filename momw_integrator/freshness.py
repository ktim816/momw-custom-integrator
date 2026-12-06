"""Whether a pack's on-disk content moved since the app last read it.

umo runs in the user's own terminal, so the app compares a cheap signature of the
pack tree before and after to learn what an update brought in. The resulting
rebuild debt is persisted: it is owed until momw-configurator actually runs, so it
has to survive a restart rather than evaporate with the process.
"""

import hashlib
import json
from pathlib import Path


def _debt_file():
    """Debt lives beside the state file, not inside the API cache.

    Keeping it separate means clearing the catalog cache for a cold-start test
    cannot silently forgive an outstanding rebuild.
    """
    from momw_integrator.config import STATE_FILE

    return Path(STATE_FILE).parent / "rebuild-debt.json"


def _walk(base):
    """(relative path, kind, mtime_ns) for two levels of the pack tree.

    A directory's mtime changes when its direct children appear or vanish, so two
    levels catch both a new category and a new mod inside an existing one. File
    contents are not hashed: an update rewrites whole folders, and reading every
    archive would cost more than the rescan this is meant to trigger.
    """
    rows = []
    try:
        for first in sorted(base.iterdir()):
            if first.name.startswith("."):
                continue
            rows.append(_row(base, first))
            if first.is_dir():
                for second in sorted(first.iterdir()):
                    if second.name.startswith("."):
                        continue
                    rows.append(_row(base, second))
    except OSError:
        return []
    return rows


def _row(base, path):
    try:
        kind = "d" if path.is_dir() else "f"
        stamp = path.stat().st_mtime_ns
    except OSError:
        kind, stamp = "?", 0
    return (str(path.relative_to(base)), kind, stamp)


def fingerprint(root):
    """Stable signature of a pack tree; empty when it cannot be read."""
    base = Path(root) if root else None
    if base is None or not base.is_dir():
        return ""
    rows = _walk(base)
    if not rows:
        return ""
    digest = hashlib.sha1()
    for rel, kind, stamp in rows:
        digest.update(("%s|%s|%d\n" % (rel, kind, stamp)).encode("utf-8"))
    return digest.hexdigest()


def folders(root):
    """Directory paths two levels deep, for counting what an update changed."""
    base = Path(root) if root else None
    out = set()
    if base is None or not base.is_dir():
        return out
    for rel, kind, _stamp in _walk(base):
        if kind == "d":
            out.add(rel)
    return out


class Freshness:
    """Baselines in memory, rebuild debt on disk."""

    def __init__(self):
        self._marks = {}
        self._folders = {}
        self._watched = {}
        self._pending = self._load()

    def _load(self):
        try:
            raw = json.loads(_debt_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        out = {}
        if isinstance(raw, dict):
            for name, delta in raw.items():
                if isinstance(delta, dict):
                    out[str(name)] = {
                        "added": [str(x) for x in (delta.get("added") or [])],
                        "removed": [str(x) for x in (delta.get("removed") or [])],
                        "attempted": bool(delta.get("attempted")),
                    }
        return out

    def poll(self, name, root):
        """True when the tree moved since the last baseline.

        A fresh change resets the attempt flag: a new update means a new obligation
        to run the configurator, regardless of what was attempted before.
        """
        current = fingerprint(root)
        if not current:
            return False
        if name not in self._marks:
            self.mark(name, root)
            return False
        if current == self._marks[name]:
            return False
        now = folders(root)
        before = self._folders.get(name, set())
        self._pending[name] = {
            "added": sorted(now - before),
            "removed": sorted(before - now),
            "attempted": False,
        }
        self._save()
        return True

    def mark_attempted(self, name):
        """A configurator run for this pack finished successfully.

        Only success opens Next (brief 05): the attempt flag flips here, on a clean
        ok, never at launch. A failed or interrupted run leaves the debt unattempted
        via reopen(), so the Refresh Baseline action stays in place of Next until a
        run actually succeeds. The delta is preserved either way.
        """
        record = self._pending.get(name)
        if record and not record.get("attempted"):
            record["attempted"] = True
            self._save()

    def reopen(self, name):
        """A configurator run ended without success: owe the rebuild again.

        Creates an unattempted record when none exists, and resets the attempt flag
        on an existing one, preserving its delta. This keeps Next closed after a
        failed, cancelled or interrupted run (brief 05) - including a first-ever run
        that left no prior debt - until a successful run marks attempted or settles.
        """
        if not name:
            return
        record = self._pending.get(name)
        if record is None:
            self._pending[name] = {"added": [], "removed": [], "attempted": False}
        else:
            record["attempted"] = False
        self._save()

    def owe(self, name):
        """Record a rebuild obligation without a tree delta.

        Refresh Baseline leaves openmw.cfg without customizations, so a rebuild is
        owed even when the pack tree did not move. Attempted stays True: the
        configurator just ran, only the full pass is outstanding. An existing
        delta record is left alone - it already owes the same rebuild.
        """
        if name and name not in self._pending:
            self._pending[name] = {"added": [], "removed": [], "attempted": True}
            self._save()

    def is_pending(self, name):
        """True while a rebuild is owed and no run has succeeded yet (brief 05)."""
        record = self._pending.get(name)
        return bool(record) and not record.get("attempted")

    def _save(self):
        path = _debt_file()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(self._pending, indent=2, sort_keys=True), encoding="utf-8"
            )
        except OSError:
            pass

    def mark(self, name, root):
        """Record the current tree as the baseline; the debt is left alone.

        Taking a baseline before an update must not settle anything: if the run
        changes nothing, an outstanding rebuild is still owed.
        """
        self._marks[name] = fingerprint(root)
        self._folders[name] = folders(root)

    def acknowledge(self, name, root):
        """The configurator ran: tree and openmw.cfg agree again, debt settled."""
        self.mark(name, root)
        if self._pending.pop(name, None) is not None:
            self._save()

    def pending(self):
        return dict(self._pending)

    def delta(self, name):
        return self._pending.get(name) or {"added": [], "removed": []}

    def watch(self, name, root):
        if name and root:
            self._watched[name] = str(root)

    def unwatch(self, name):
        self._watched.pop(name, None)

    def poll_watched(self):
        hits = []
        for name, root in list(self._watched.items()):
            if self.poll(name, root):
                hits.append((name, self.delta(name)))
                self._watched.pop(name, None)
        return hits


_TRACKER = Freshness()


def tracker():
    """Shared instance, so any screen can ask without a handle on the app."""
    return _TRACKER


def mark_many(items):
    for name, root in items:
        _TRACKER.mark(name, root)
