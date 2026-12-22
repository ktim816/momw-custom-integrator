"""App migration mixin: the rule-adapt offer and apply."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from momw_integrator import baseline, rule_migration
from momw_integrator.text import plural


class AppMigration:
    def run_after_migration(self, callback):
        """Run callback after the in-flight reload settles and any Adapt closes.

        No reload in flight: run it now, keeping Apply -> prompt synchronous.
        """
        if self._loading:
            self._after_migration = callback
        else:
            callback()

    def _settle_migration(self):
        # Adapt runs its own modal loop here; the follow-up opens only after it
        # returns and destroys the window, so two modals never nest (brief 11).
        self.maybe_offer_migration()
        after = getattr(self, "_after_migration", None)
        self._after_migration = None
        if callable(after):
            GLib.idle_add(after)
        GLib.idle_add(self._auto_custom_scan)
        return False

    def maybe_offer_migration(self):
        """Re-validate rules and custom data paths whenever the pack changes.

        The TOML is an input to momw-configurator, so Refresh baseline and Rebuild
        CFG leave every rule in place while folders may have moved, been renamed
        or lost files. A changed pack fingerprint forces a fresh diagnosis and
        clears the anti-nag guard.
        """
        if not self.model:
            return False
        if not self.session.sync_status().in_sync:
            return False
        # A cold cache knows only base plugins; unscanned custom lines are
        # unknown, not missing, so the offer waits for the scan to land.
        if not self.custom_lists.cache.get("scanned_at"):
            self._migration_deferred = True
            return False
        # An absent baseline knows only custom plugins: base removeContent
        # lines are unknown, not missing, so the offer waits for the fetch
        # (the Remove/Update invalidate-then-refetch window). A present
        # baseline with an empty base means the pack is not on disk: skip.
        if not self.model.get("base_paths"):
            if baseline.load(self.current_list()) is None:
                self._migration_deferred = True
            return False
        fingerprint = self._pack_fingerprint()
        if fingerprint != getattr(self, "_pack_seen", None):
            self._pack_seen = fingerprint
            self._migration_prompted = None
            self._migration_silence = False
            report = self.rule_report(force=True)
        else:
            report = self.rule_report()

        problems = [r for r in report if r["status"] != "ok"]
        if not problems:
            return False
        if getattr(self, "_migration_silence", False):
            return False
        signature = "|".join(
            sorted(
                "%s:%s:%s:%s" % (r["field"], r["rule"], r["status"], r["proposal"])
                for r in problems
            )
        )
        if getattr(self, "_migration_prompted", None) == signature:
            return False
        self._migration_prompted = signature

        from gui.screens.rule_migration import RuleAdaptDialog

        dlg = RuleAdaptDialog(self, problems)
        answer = dlg.run()
        # The dialog's own record copies carry the per-row target choices;
        # the cached report records stay untouched for the dismiss signature.
        records = dlg.records
        dlg.destroy()
        if answer != Gtk.ResponseType.OK:
            self.say("Customizations left unchanged.")
            return False

        decisions = []
        for record in records:
            if record["status"] in ("missing", "empty", "duplicate"):
                decisions.append((record["field"], record["rule"], None))
            elif record["proposal"] and record["proposal"] != record["rule"]:
                decisions.append((record["field"], record["rule"], record["proposal"]))
        self.apply_migration(decisions)
        return False

    def apply_migration(self, decisions):
        if not self._require_baseline("Adapt"):
            return
        if not decisions:
            self.say("Nothing to adapt.")
            return
        toml = [
            d
            for d in decisions
            if d[0]
            not in (
                rule_migration.PATH_FIELD,
                rule_migration.INSERT_FIELD,
                rule_migration.BASE_FIELD,
            )
        ]
        paths = [d for d in decisions if d[0] == rule_migration.PATH_FIELD]
        inserts = [d for d in decisions if d[0] == rule_migration.INSERT_FIELD]
        base = [d for d in decisions if d[0] == rule_migration.BASE_FIELD]
        if toml:
            rule_migration.apply(
                self.settings["customizations"], toml, self.current_list()
            )
        if inserts:
            rule_migration.apply_inserts(
                self.settings["customizations"], inserts, self.current_list()
            )
        if paths:
            rule_migration.apply_paths(
                self.custom_lists, paths, self.current_list()
            )
        if base:
            rule_migration.apply_base_remap(
                [(d[1], d[2]) for d in base],
                self.current_list(),
            )
        self.say("Adapted " + plural(len(decisions), "entry", "entries") + ".")
        # Stay quiet about whatever is left until the pack itself changes again.
        self._migration_silence = True
        self.invalidate_mods()
        self.ensure_mods()
