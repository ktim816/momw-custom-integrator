"""Whether a pack's on-disk content moved since the app last read it.

umo runs in the user's own terminal, so the app compares a cheap signature of the
pack tree before and after to learn what an update brought in. The resulting
rebuild debt is persisted: it is owed until momw-configurator actually runs, so it
has to survive a restart rather than evaporate with the process.
"""

import hashlib
import json
from pathlib import Path


SITES = ("release", "beta")

DEBT_SCHEMA = 1


def _site():
    from .momw_api import site_mode

    return site_mode()


def _debt_dir():
    from momw_integrator.config import APP_STATE_DIR

    return APP_STATE_DIR / "rebuild-debt"


def _debt_file(pack, site=None):
    """Per-(pack, site) debt file; the active site when none is given.

    Debt lives beside the state file, not inside the API cache: clearing the
    catalog cache for a cold-start test cannot silently forgive an outstanding
    rebuild. One file per (pack, site) (brief 54) keeps a pack's writes inside
    its own files.
    """
    return _debt_dir() / (site or _site()) / ("%s.json" % pack)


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
    """Baselines in memory, rebuild debt on disk keyed by (pack, site).

    Disk fingerprints (_marks/_folders) stay per pack: the tree is the same on
    both sites. The rebuild OBLIGATION (_pending) is per (pack, site), so a site
    switch selects that site's debt and a failed run on one site never owes the
    other (brief 35). A content change invalidates every site at once.

    Badge rule (brief 54): is_pending reads the ACTIVE site's record only -
    the two sites are never aggregated into one verdict; a site switch selects
    the other site's own debt. acknowledge settles only the active site.
    """

    def __init__(self):
        self._marks = {}
        self._folders = {}
        self._watched = {}
        self._pending = self._load()

    @staticmethod
    def _record(delta):
        return {
            "added": [str(x) for x in (delta.get("added") or [])],
            "removed": [str(x) for x in (delta.get("removed") or [])],
            "attempted": bool(delta.get("attempted")),
        }

    def _migrate_monolith(self):
        """One-time split of rebuild-debt.json into per-(pack, site) files.

        A legacy flat per-pack entry (no site) is attributed to release, like
        the stamp book. An existing per-pack file wins over the monolith, so an
        interruption between writes loses nothing: the next run completes the
        remaining records and removes the monolith once (write-new-then-remove).
        """
        monolith = _debt_dir().parent / "rebuild-debt.json"
        try:
            raw = json.loads(monolith.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        for name, entry in raw.items():
            if not isinstance(entry, dict):
                continue
            name = str(name)
            if "attempted" in entry or "added" in entry or "removed" in entry:
                sites = {"release": entry}
            else:
                sites = {
                    str(s): rec
                    for s, rec in entry.items()
                    if isinstance(rec, dict) and s in SITES
                }
            for site, rec in sites.items():
                target = _debt_file(name, site)
                if target.exists():
                    continue
                self._write_record(target, rec)
        try:
            monolith.unlink()
        except OSError:
            pass

    @staticmethod
    def _write_record(path, record):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(str(path) + ".tmp")
            tmp.write_text(
                json.dumps(dict(record, schema=DEBT_SCHEMA), indent=2, sort_keys=True),
                encoding="utf-8",
            )
            tmp.replace(path)
        except OSError:
            pass

    def _load(self):
        self._migrate_monolith()
        out = {}
        for site in SITES:
            for path in sorted((_debt_dir() / site).glob("*.json")):
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(raw, dict) or raw.get("schema") != DEBT_SCHEMA:
                    continue
                out.setdefault(path.stem, {})[site] = self._record(raw)
        return out

    def _active(self, name):
        return (self._pending.get(name) or {}).get(_site())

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
        record = {
            "added": sorted(now - before),
            "removed": sorted(before - now),
            "attempted": False,
        }
        # The tree moved: a content change invalidates EVERY site's rebuild.
        sites = self._pending.setdefault(name, {})
        for site in SITES:
            sites[site] = dict(record)
        self._save(name)
        return True

    def mark_attempted(self, name):
        """A configurator run for this pack finished successfully.

        Only success opens Next (brief 05): the attempt flag flips here, on a clean
        ok, never at launch. A failed or interrupted run leaves the debt unattempted
        via reopen(), so the Refresh Baseline action stays in place of Next until a
        run actually succeeds. The delta is preserved either way.
        """
        record = self._active(name)
        if record and not record.get("attempted"):
            record["attempted"] = True
            self._save(name)

    def reopen(self, name):
        """A configurator run ended without success: owe the rebuild again.

        Creates an unattempted record when none exists, and resets the attempt flag
        on an existing one, preserving its delta. This keeps Next closed after a
        failed, cancelled or interrupted run (brief 05) - including a first-ever run
        that left no prior debt - until a successful run marks attempted or settles.
        """
        if not name:
            return
        sites = self._pending.setdefault(name, {})
        record = sites.get(_site())
        if record is None:
            sites[_site()] = {"added": [], "removed": [], "attempted": False}
        else:
            record["attempted"] = False
        self._save(name)

    def owe(self, name):
        """Record a rebuild obligation without a tree delta.

        Refresh Baseline leaves openmw.cfg without customizations, so a rebuild is
        owed even when the pack tree did not move. Attempted stays True: the
        configurator just ran, only the full pass is outstanding. An existing
        delta record is left alone - it already owes the same rebuild.
        """
        if not name:
            return
        sites = self._pending.setdefault(name, {})
        if _site() not in sites:
            sites[_site()] = {"added": [], "removed": [], "attempted": True}
            self._save(name)

    def invalidate(self, name):
        """Content changed: owe an unattempted rebuild on EVERY site (brief 35).

        Update/Remove call this; a site switch never does. An existing
        record keeps its delta and only resets the attempt flag.
        """
        if not name:
            return
        sites = self._pending.setdefault(name, {})
        for site in SITES:
            record = sites.get(site)
            if record is None:
                sites[site] = {"added": [], "removed": [], "attempted": False}
            else:
                record["attempted"] = False
        self._save(name)

    def is_pending(self, name):
        """True while a rebuild is owed and no run has succeeded yet (brief 05)."""
        record = self._active(name)
        return bool(record) and not record.get("attempted")

    def _save(self, pack):
        """Write only this pack's site files; every other pack stays untouched.

        A site whose record is gone (acknowledge) loses its file; a pack with
        no records left leaves no empty files behind.
        """
        sites = self._pending.get(pack) or {}
        for site in SITES:
            path = _debt_file(pack, site)
            record = sites.get(site)
            if record is None:
                try:
                    path.unlink()
                except OSError:
                    pass
            else:
                self._write_record(path, record)
        if not sites:
            self._pending.pop(pack, None)

    def mark(self, name, root):
        """Record the current tree as the baseline; the debt is left alone.

        Taking a baseline before an update must not settle anything: if the run
        changes nothing, an outstanding rebuild is still owed.
        """
        self._marks[name] = fingerprint(root)
        self._folders[name] = folders(root)

    def acknowledge(self, name, root):
        """The configurator ran: tree and openmw.cfg agree again, debt settled.

        Only the ACTIVE site's obligation is settled; the other site keeps its
        own debt until a run succeeds there too.
        """
        self.mark(name, root)
        sites = self._pending.get(name)
        if sites and sites.pop(_site(), None) is not None:
            if not sites:
                self._pending.pop(name, None)
            self._save(name)

    def pending(self):
        return dict(self._pending)

    def delta(self, name):
        return self._active(name) or {"added": [], "removed": []}

    def watch(self, name, root):
        if name and root:
            self._watched[name] = str(root)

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
