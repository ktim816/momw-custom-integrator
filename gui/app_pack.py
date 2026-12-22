"""App pack mixin: install/update/remove, preflight, baseline/rebuild workflow."""
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from gui.netwatch import OFF_TIP
from gui.screens.packs import RemoveDialog

from momw_integrator import baseline as baseline_store
from momw_integrator import commands
from momw_integrator import config
from momw_integrator import preflight
from momw_integrator import rule_paths
from momw_integrator import snapshots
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
        # The disk moved: fetch the fresh baseline now (brief 76), the old
        # snapshot was just invalidated on every site.
        self.ensure_baseline(pack, force=True)

    def _umo_job(self, pack, title, note="", setup=False):
        """Stamp pair + baseline mark BEFORE umo runs, then the terminal job.

        The stamp pair is captured before the run: a successful Update records
        the version it started from, not whatever the site shows when the job
        finishes (brief 27). The baseline is taken before umo touches anything,
        so the delta afterwards is exactly what this update brought in.

        setup=True chains `umo setup` ahead of the install in the SAME terminal
        window (owner 12-18): first-run authorisation and folders, then install
        with the flags-dialog choices, one Accept at the end. && skips the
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

    def _preflight_ok(self, pack):
        """Block a configurator job whose TOML would duplicate a content entry.

        Rebuilds base - removeContent + inserts with the MergeDialog simulator and
        refuses to start when a name repeats, naming the plugin and both sources.

        A missing baseline FILE means the duplicate check cannot run (brief 23).
        Since brief 76 the baseline is auto-fetched, so absence is a failed or
        pending fetch, not a missing user action: Rebuild stays available (it is
        the bootstrap that writes the cfg the fetch reads) and says the check
        was skipped. An existing-but-empty content list is a real answer.
        """
        snap = baseline_store.load(pack)
        if snap is None:
            self.say("Duplicate check skipped: no baseline for %s yet." % pack)
            return True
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

    # ---------- baseline fetch (brief 76) ----------
    def ensure_baseline(self, pack=None, force=False):
        """Fetch the active (pack, site) baseline when absent or forced.

        Triggers: pack select, packs-screen populate (startup, catalog refresh,
        site switch) and Install/Update completion (force=True, the old
        snapshot was just invalidated). A valid cached snapshot is reused
        silently. The fetch is background: the request note rides both
        surfaces, Next stays blocked until the snapshot lands, and a failure
        turns Next into Retry in the same slot.
        """
        from momw_integrator import momw_api

        pack = pack or self.current_list()
        if not pack or not self.mods_dir or pack in self._baseline_fetching:
            return
        if not force and baseline_store.load(pack) is not None:
            return
        if not getattr(self, "_net_available", True):
            self._baseline_error[pack] = OFF_TIP
            self._baseline_ui_refresh()
            return
        self._baseline_fetching.add(pack)
        self._baseline_error.pop(pack, None)
        self.busy(True, owner="baseline-fetch")
        self._render_baseline_note()
        site = momw_api.site_mode()
        mods_dir = self.mods_dir

        def runner():
            try:
                snap = baseline_store.fetch(pack, mods_dir, site=site)
            except Exception as exc:
                from momw_integrator.momw_api_http import brief_error

                GLib.idle_add(self._baseline_failed, pack, brief_error(exc))
                return
            GLib.idle_add(self._baseline_fetched, pack, snap)

        threading.Thread(target=runner, daemon=True).start()
        # Grey Next (or undo the Retry face) the moment the fetch starts,
        # not only when it lands.
        self._baseline_ui_refresh()

    def _render_baseline_note(self):
        """One note for every in-flight fetch; the last one closes it.

        Same suppression rules as the umo-query note: a suppressed begin stays
        silent, a suppressed end only drops ownership. A still-active umo note
        takes the surfaces over on the last end (brief 80).
        """
        packs = self._baseline_fetching
        shown = getattr(self, "_baseline_note_shown", False)
        if packs:
            if self.flag_note_free():
                self._job_note(
                    "Fetching baseline: " + ", ".join(sorted(packs)), None
                )
                self._baseline_note_shown = True
            return
        if shown:
            self._baseline_note_shown = False
            self._clear_progress_header()
            if getattr(self, "_umo_query_packs", None):
                self._render_umo_note()
            elif self.flag_note_free():
                self._finish_progress("Baseline loaded.")

    def _baseline_fetched(self, pack, snap):
        self._baseline_fetching.discard(pack)
        self._baseline_error.pop(pack, None)
        self.busy(False, owner="baseline-fetch")
        self._render_baseline_note()
        if pack != self.current_list():
            return False
        stale = baseline_store.stale_paths(snap)
        note = "Baseline loaded: %d paths, %d plugins." % (
            len(snap["data"]),
            len(snap["content"]),
        )
        if stale:
            note += " %s still missing on disk." % plural(len(stale), "path")
        self.say(note)
        self._baseline_ui_refresh(rebuild=True)
        # The Adapt offer may have waited for this fetch (empty base window).
        if getattr(self, "_migration_deferred", False) and self._mods_loaded:
            self._migration_deferred = False
            self.maybe_offer_migration()
        return False

    def _baseline_failed(self, pack, reason):
        self._baseline_fetching.discard(pack)
        self._baseline_error[pack] = reason
        self.busy(False, owner="baseline-fetch")
        self._render_baseline_note()
        if pack == self.current_list():
            self.say("Baseline fetch failed for %s: %s" % (pack, reason))
            self._baseline_ui_refresh()
        return False

    def _baseline_ui_refresh(self, rebuild=False):
        """Redraw the Next/Retry verdict and the step-3 gates after a fetch."""
        screen = self.screens.get("packs")
        hook = getattr(screen, "refresh_rebuild_state", None)
        if callable(hook):
            hook()
        if self._mods_loaded:
            if rebuild:
                self._build_model()
            else:
                self._sync_actions()

    def _require_baseline(self, operation):
        """Sort/Apply/Adapt need the active (pack, site) baseline (brief 76).

        The cfg-sync verdict no longer gates edits: openmw.cfg may lag the
        TOML until Rebuild Config, and that is a normal state, not a block.
        """
        pack = self.current_list()
        if pack and baseline_store.load(pack) is not None:
            return True
        self.say(
            "%s blocked: no baseline for %s on this site - "
            "fetch it on step 2 first." % (operation, pack or "(none)")
        )
        return False

    def _reload_packs(self):
        """Drop the caches and refresh the packs screen; returns its hook."""
        self._packs_loaded = False
        self.invalidate_mods()
        screen = self.screens.get("packs")
        hook = getattr(screen, "refresh_rebuild_state", None)
        if callable(hook):
            hook()
        return hook

    def _after_rebuild(self, pack):
        """openmw.cfg carries the customizations again: reload and settle debt."""
        from momw_integrator import freshness

        # End of the Rebuild Config run, so the pack tree and openmw.cfg agree
        # again. This is the only place the rebuild debt is settled: an
        # interrupted run leaves it standing across restarts, which is what
        # keeps the step-3 Rebuild chip in place.
        freshness.tracker().acknowledge(pack, self._pack_root(pack))
        # The configurator run promotes the card order (brief 03 rule, moved
        # here from the cancelled Refresh path: Rebuild is the only run now).
        self.settings.mark_built(pack)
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
        # The configurator writes openmw.cfg externally: keep the pre-run
        # bytes in a .bak slot (brief 87). A cancel or refusal above writes none.
        snapshots.capture(self.settings["openmw_cfg"] or config.OPENMW_CFG_PATH)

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
        rebuild debt, shown as the step-3 Rebuild chip; running Rebuild Config is
        the user's decision. Next is gated on the baseline fetch, never on the
        debt. Rebuild's own completion moves on to step 3 via _after_rebuild.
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
