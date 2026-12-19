"""App pack mixin: install/update/remove, preflight, baseline/rebuild workflow."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from gui.screens.packs import RemoveDialog

from momw_integrator import baseline as baseline_store
from momw_integrator import commands
from momw_integrator import preflight
from momw_integrator import rule_paths
from momw_integrator.text import plural


class AppPack:
    # ---------- workflow ----------
    def install_pack(self, pack):
        if not self._require("umo", "umo"):
            return
        if not self._confirm_umo(pack, "Install"):
            self.say("Install cancelled.")
            return
        self.session.select(pack)
        self._umo_install(pack)

    def _pack_root(self, pack):
        return commands.pack_root(self.packs, self.settings["mods_dir"], pack)

    def _after_umo(self, pack, pair=None):
        """Record what the update changed, then redraw from the freshly stamped pair.

        Order matters: _after_pack_job calls mark_installed(), which writes the
        pair into the cache. Reading it beforehand returns the pre-update
        verdict, which is why the button used to flip only after leaving step 2
        and coming back. The disk delta is still taken first, before anything
        re-reads the tree.
        """
        from momw_integrator import freshness
        from momw_integrator import umo_mods

        rule_paths.ensure_pack_rules(pack)
        freshness.tracker().poll(pack, self._pack_root(pack))
        # Update changed the disk: invalidate this pack's baseline and
        # rebuild debt for EVERY site, not just the active one (brief 35).
        freshness.tracker().invalidate(pack)
        baseline_store.invalidate(pack)
        # The installed-mods cache lives exactly until this Update (owner 12-16).
        umo_mods.invalidate(pack)
        self._after_pack_job(pack, pair)
        from momw_integrator import momw_api

        # The ModList objects still carry pre-job installed flags; re-check the
        # disk so the redrawn card becomes selectable and offers Remove.
        if momw_api.catalog():
            self._packs_from_catalog()
        screen = self.screens.get("packs")
        mark = getattr(screen, "mark_updated", None)
        if callable(mark):
            mark(pack)
        elif screen is not None and getattr(self, "packs", None):
            screen.populate(self.packs)
        hook = getattr(screen, "refresh_rebuild_state", None)
        if callable(hook):
            hook()

    def _umo_job(self, pack, title, note="", setup=False):
        """Stamp pair + baseline mark BEFORE umo runs, then the terminal job.

        The stamp pair is captured before the run: a successful Update records
        the version it started from, not whatever the site shows when the job
        finishes (brief 27). The baseline is taken before umo touches anything,
        so the delta afterwards is exactly what this update brought in.

        setup=True chains `umo setup` ahead of the install in the SAME terminal
        window (owner 12-18): first-run authorisation and folders, then install
        with the flags-dialog choices, one Continue at the end. && skips the
        install when setup exits non-zero.
        """
        from momw_integrator import freshness, momw_api

        pair = momw_api.current_pair(pack)
        freshness.tracker().mark(pack, self._pack_root(pack))
        command = self.umo_command("install", pack)
        if setup:
            command = self.umo_command("setup") + " && " + command

        def done():
            if setup:
                self.settings["umo_ready"] = True
                self.settings.save()
            self._after_umo(pack, pair)

        self._run_terminal(title + " " + pack, command, done, note=note)

    def update_pack(self, pack):
        if not pack or not self._require("umo", "umo"):
            return
        if not self._confirm_umo(pack, "Update"):
            self.say("Update cancelled.")
            return
        self.session.select(pack)
        self._umo_job(pack, "Update")

    def _umo_install(self, pack):
        note = ("Without Nexus Premium, click Slow Download in every "
                "browser tab that opens.")
        first_run = not self.settings["umo_ready"]
        if first_run:
            note = ("First run: authorise umo in the browser, then set the "
                    "mods and cache folders. Install continues in this window "
                    "afterwards. " + note)
        self._umo_job(pack, "Install", note=note, setup=first_run)

    def _preflight_ok(self, pack, allow_missing=False):
        """Block a configurator job whose TOML would duplicate a content entry.

        Rebuilds base - removeContent + inserts with the MergeDialog simulator and
        refuses to start when a name repeats, naming the plugin and both sources.

        A missing baseline FILE is unknown, not a clean pass (brief 23): Rebuild
        cannot verify duplicates without it and owes a Refresh Baseline first. The
        Refresh path passes allow_missing=True because it captures the base and
        applies no TOML. An existing-but-empty content list is a real answer.
        """
        snap = baseline_store.load(pack)
        if snap is None:
            if allow_missing:
                return True
            dlg = Gtk.MessageDialog(
                transient_for=self.win, modal=True,
                message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.OK,
                text="No baseline captured - cannot check duplicates")
            dlg.format_secondary_text(
                "%s has no baseline snapshot, so the duplicate-content check "
                "cannot run. Run Refresh Baseline first to capture the clean pack "
                "order, then Rebuild Config." % pack)
            dlg.run()
            dlg.destroy()
            self.say("Rebuild blocked: no baseline for %s; run Refresh Baseline first."
                     % pack)
            return False
        base_content = list(snap.get("content") or [])
        if not base_content:
            return True
        dups = preflight.duplicate_content(
            base_content, self.settings["customizations"], pack)
        if not dups:
            return True
        lines = ["The customization file would write a duplicate content entry, "
                 "which momw-configurator / delta_plugin reject:", ""]
        for name, sources in dups:
            lines.append("  %s  (%s)" % (name, "; ".join(sources) or "insert"))
        model = self.model or {}
        homes = model.get("plugin_homes") if model.get("name") == pack else None
        collisions = preflight.data_collisions(homes, self.mods_dir)
        if collisions:
            lines += ["", "Hint - same plugin in two mod folders (unfinished mod "
                      "swap; OpenMW resolves it by data= priority):"]
            for name, tops in sorted(collisions.items()):
                lines.append("  %s  (%s)" % (name, ", ".join(tops)))
        lines += ["", "Re-run Sort and Apply to regenerate the insert blocks, "
                  "or let Adapt customization rules remove the stale lines, "
                  "then rebuild."]
        dlg = Gtk.MessageDialog(
            transient_for=self.win, modal=True,
            message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK,
            text="Duplicate content entry - job blocked")
        dlg.format_secondary_text("\n".join(lines))
        dlg.run()
        dlg.destroy()
        self.say("Rebuild blocked: duplicate content entry in the TOML.")
        return False

    def _pack_gate_ok(self, pack):
        """False when no pack is selected (naming step 2) or the veto blocks."""
        if not pack:
            self.say("Select a mod pack on step 2 first.")
            self.goto("packs")
            return False
        return self._openmw_veto_ok()

    def refresh_baseline(self, pack, confirm=True):
        """Capture the clean pack order with --no-customizations, exactly once.

        The clean run is the only way to observe base order, because removeData
        and removeContent erase entries along with their positions. openmw.cfg
        is left describing the pack without customizations; Rebuild Config on
        step 3 reapplies the TOML when the user decides to.

        Success is the user's Continue in the terminal dialog, judged from the
        log; a Stop/Cancel reopens the rebuild debt via on_bad.
        """
        if not self._pack_gate_ok(pack):
            return
        if not self._version_gate_ok(pack, "Refresh Baseline"):
            return
        if not self._require("configurator", "momw-configurator"):
            return
        if not self._preflight_ok(pack, allow_missing=True):
            return
        if confirm and not self._confirm_config(pack, baseline=True):
            self.say("Refresh cancelled.")
            return
        self.session.select(pack)

        from momw_integrator import freshness

        self._run_terminal(
            "Refresh Baseline " + pack,
            self.configurator_command(pack, baseline_refresh=True),
            lambda: self._after_baseline(pack),
            note="Runs with --no-customizations to capture the clean pack order. "
            "openmw.cfg is left without customizations; Rebuild Config on step 3 "
            "reapplies momw-customizations.toml.",
            on_bad=lambda: freshness.tracker().reopen(pack),
        )

    def _reload_packs(self):
        """Drop the caches and refresh the packs screen; returns its hook."""
        self._packs_loaded = False
        self.invalidate_mods()
        screen = self.screens.get("packs")
        hook = getattr(screen, "refresh_rebuild_state", None)
        if callable(hook):
            hook()
        return hook

    def _after_baseline(self, pack):
        snap = baseline_store.capture(pack, self.mods_dir)
        if snap is None:
            self.say("Baseline not captured: openmw.cfg describes another pack.")
            return
        stale = baseline_store.stale_paths(snap)
        note = "Baseline captured: %d paths, %d plugins." % (
            len(snap["data"]),
            len(snap["content"]),
        )
        if stale:
            note += " %s still missing on disk." % plural(len(stale), "path")
        self.say(note)
        # Only the baseline run promotes the card order (owner decision, brief 03).
        self.settings.mark_built(pack)
        self.index_scope = "custom"
        hook = self._reload_packs()
        # Owner decision, brief 06: owe the rebuild and move on only on a clean
        # ok; a warn stays on step 2 with its warning and leaves debt untouched.
        if self._last_outcome != "ok":
            return
        from momw_integrator import freshness

        # Brief 05: only a successful run opens Next. Flip the attempt flag here
        # (never at launch) so a failed/interrupted run keeps Refresh Baseline in
        # place of Next; owe then records the outstanding full rebuild.
        freshness.tracker().mark_attempted(pack)
        freshness.tracker().owe(pack)
        if callable(hook):
            hook()
        self.goto("mods")

    def _after_rebuild(self, pack):
        """openmw.cfg carries the customizations again: reload and settle debt."""
        from momw_integrator import freshness

        # End of the Rebuild Config run, so the pack tree and openmw.cfg agree
        # again. This is the only place the rebuild debt is settled: an
        # interrupted run leaves it standing across restarts, which is what
        # keeps the chip and the Refresh Baseline button in place.
        freshness.tracker().acknowledge(pack, self._pack_root(pack))
        self.session.select(pack)
        self._reload_packs()
        self.goto("mods")
        # Auto-landing on step 3 after the final chain job: focus the main window.
        self.win.present()

    def run_configurator(self, pack):
        """Reapply the TOML only, without recapturing the baseline."""
        if not self._pack_gate_ok(pack):
            return
        if not self._version_gate_ok(pack, "Rebuild Config"):
            return
        if not self._require("configurator", "momw-configurator"):
            return
        if not self._preflight_ok(pack):
            return
        if not self._confirm_config(pack):
            self.say("Rebuild cancelled.")
            return
        self.session.select(pack)

        from momw_integrator import freshness

        self._run_terminal(
            "Rebuild Config " + pack,
            self.configurator_command(pack),
            lambda: self._after_rebuild(pack),
            note="You may be asked for openmw-iniimporter and "
            "openmw-navmeshtool paths. Navmesh generation can "
            "take several minutes.",
            on_bad=lambda: freshness.tracker().reopen(pack),
        )

    def _after_pack_job(self, pack, pair=None):
        """After Install/Update the layout changed: reload, then wait for the user.

        The configurator is deliberately not started here. The pack now carries a
        rebuild debt, which turns Next into Refresh Baseline on step 2; running it
        is the user's decision. Its own completion already moves on to step 3 via
        _after_rebuild, so no extra navigation is needed.
        """
        from momw_integrator import momw_api

        momw_api.mark_installed(pack, pair)
        screen = self.screens.get("packs")
        if screen is not None and hasattr(screen, "_version_done"):
            screen._version_done()
        self._after_select(self.session.select(pack))
        self.index_scope = "custom"
        self._packs_loaded = False
        self.invalidate_mods()

    def remove_pack(self, pack):
        """Trash the pack folder headless, like Remove with umo (owner 12-19):
        gio trash needs no terminal review, the exit code alone verdicts it."""
        ml = next((m for m in self.packs if m.name == pack), None)
        if not ml or not ml.root:
            self.say("Pack folder not found.")
            return
        dlg = RemoveDialog(self, pack, ml.root)
        answer = dlg.run()
        dlg.destroy()
        if answer != RemoveDialog.TRASH:
            return
        root = ml.root

        def work():
            try:
                _path, status, reason = self._delete_one(root)
            except Exception as exc:
                return {"status": "failed", "reason": str(exc)}
            return {"status": status, "reason": reason}

        def done(result):
            if result["status"] == "failed":
                self.say("Trash failed: " + (result["reason"] or "unknown error"))
                return
            if self.session.active_list == pack:
                self.session.clear()
                self.model = None
            # The pack folder is gone: drop its baseline and debt on every site.
            from momw_integrator import freshness
            from momw_integrator import umo_mods

            freshness.tracker().invalidate(pack)
            baseline_store.invalidate(pack)
            umo_mods.invalidate(pack)
            self.refresh_all(then="packs")
            if result["status"] == "trashed":
                self.say("Moved to trash: " + root)
            else:
                self.say("Pack folder already gone: " + root)

        self.run_task("Trash " + pack, work, done, fraction=None)
