"""App catalog mixin: the GitLab list/version refresh job and site switch."""
import contextlib
import threading

from gi.repository import GLib

from gui.netwatch import OFF_TIP

from momw_integrator import discovery
from momw_integrator import rule_paths
from momw_integrator.text import plural
from momw_integrator.tools import ToolSet
from momw_integrator.tools import pack_versions

# Catalog job stages are state, not display text: one renderer derives every
# surface from the stage, so they cannot disagree mid-job (owner 12-09).
# "done"/"failed" are terminal and carry no note.
CATALOG_STAGE_TEXT = {
    "check": "Checking the MOMW GitLab repository…",
    "fetch": "Fetching list data%s",
    "versions": "Fetching versions%s",
    "engine": "Checking OpenMW version…",
}


class AppCatalog:
    def _catalog_say(self, text):
        """Background progress belongs in the header, not the status bar."""
        label = self._ensure_bg_label()
        if label is not None:
            label.set_text(text or "")

    def _refresh_catalog_async(self, force=False, auto=False):
        """One job for everything upstream: catalog, shared version, tool flags.

        Flag reading is fenced off separately: a broken source file must not
        cancel a perfectly good catalog refresh. The generation token and the
        pinned base travel with the job: a site switch mid-flight revokes its
        UI rights, and its fetches never drift to the newly chosen site.
        """
        from momw_integrator import momw_api, openmw_version

        if getattr(self, "_catalog_busy", False):
            if force:
                self.say("Already checking the MOMW GitLab repository.")
            return
        self._catalog_busy = True
        self._catalog_auto = auto
        self._catalog_gen += 1
        gen = self._catalog_gen
        ogen = self._openmw_gen
        base = momw_api.current_base()
        screen = self.screens.get("packs")
        if screen is not None:
            screen.begin_fetch(CATALOG_STAGE_TEXT["check"])
        if screen is None or not screen.is_loading():
            self.busy(True, "catalog")
        self._catalog_phase("check", None)

        def note(done, total, label):
            if total:
                label = " %d/%d: %s" % (done, total, label)
                fraction = 0.05 + 0.35 * done / total
            else:
                label = ": %s" % label
                fraction = 0.05
            GLib.idle_add(self._catalog_phase, "fetch", fraction, label)

        def work():
            result = None
            error = ""
            versions = {}
            version_errors = []
            momw_api.reset_stale()
            try:
                versions = pack_versions(self.settings["tools_pack"])
                with momw_api.forced() if force else contextlib.nullcontext():
                    result = momw_api.refresh_catalog(
                        base=base, force=force, progress=note
                    )
                    # Installed-ness comes from disk under the fetched catalog:
                    # self.packs is empty on a cold load or a site switch, and
                    # an uninstalled pack never gets a changelog request.
                    custom = [
                        (p.get("name") if isinstance(p, dict) else str(p))
                        for p in self.settings.custom_packs()
                    ]
                    names = sorted(set(result or {}) | {n for n in custom if n})
                    found = discovery.discover_lists(
                        (), self.settings["mods_dir"] or "", names
                    )
                    targets = sorted(m.name for m in found if m.installed)
                    total = len(targets)
                    # Every installed button enters Checking at once (owner
                    # 12-19); each returns to its verdict as its own pair lands.
                    GLib.idle_add(self._version_begin, gen, targets)
                    for i, slug in enumerate(targets, 1):
                        info = momw_api.list_version(slug, base=base)
                        err = info.get("error") or ""
                        if err:
                            version_errors.append("%s: %s" % (slug, err))
                        GLib.idle_add(
                            self._version_stage, gen, slug,
                            "error" if err else "done", i, total, err,
                        )
            except Exception as exc:
                error = momw_api.brief_error(exc)

            def finish():
                GLib.idle_add(self._version_sweep, gen)
                GLib.idle_add(
                    self._catalog_done, error, versions, version_errors,
                    gen, momw_api.stale_fallback(),
                    momw_api.degraded_fallback(),
                )

            # A fetch that brought no data ends the job: the engine stage
            # depends on it (owner 12-09). Tool flags are lazy (brief 54):
            # only a flags dialog fetches them, never the catalog job.
            if error or not result:
                GLib.idle_add(self._catalog_phase, "failed", 1.0, "", gen)
                finish()
                return
            # Both sources run the engine stage (brief 60); a non-forced job
            # answers it from the binary-keyed cache (owner 12-14).
            GLib.idle_add(self._catalog_phase, "engine", None, "", gen)
            GLib.idle_add(self._openmw_begin, ogen)
            try:
                version, raw, omw_error, omw_path = openmw_version.probe(force=force)
            except Exception as exc:
                version, raw, omw_error, omw_path = (
                    None, "", "version check failed: %s" % exc, ""
                )
            GLib.idle_add(
                self._openmw_done, ogen, version, raw, omw_error, omw_path
            )
            GLib.idle_add(self._catalog_phase, "done", 1.0, "", gen)
            finish()

        threading.Thread(target=work, daemon=True).start()
        self._refresh_openmw_gate()

    def _version_begin(self, gen, slugs):
        """All installed packs' buttons check at once (owner 12-19).

        The requests themselves still run one by one in the worker, but the
        checking display is batch-wide: it starts for every button here and
        ends for every button when the last pair lands (_apply_ver_button
        reads any fetching mark, not this pack's own).
        """
        if gen != self._catalog_gen or not slugs:
            return False
        for slug in slugs:
            self._version_state[slug] = {"status": "fetching", "error": ""}
        self._catalog_phase("versions", 0.4, " 0/%d" % len(slugs))
        screen = self.screens.get("packs")
        if screen is not None and hasattr(screen, "_version_done"):
            screen._version_done()
        return False

    def _version_stage(self, gen, slug, status, done, total, error):
        """One version request's state: button text, header note, progress bar."""
        if gen != self._catalog_gen:
            return False
        self._version_state[slug] = {"status": status, "error": error}
        self._catalog_phase(
            "versions", 0.4 + 0.5 * done / total, " %d/%d: %s" % (done, total, slug)
        )
        screen = self.screens.get("packs")
        if screen is not None and hasattr(screen, "_version_done"):
            screen._version_done()
        return False

    def _version_sweep(self, gen):
        """An aborted batch owes no eternal Checking (owner 12-19).

        A pack whose request never finished keeps no fetching mark: absence
        is neutral (brief 29), so the buttons render their cached verdicts
        instead of spinning forever. On a completed batch this is a no-op.
        """
        if gen != self._catalog_gen:
            return False
        dropped = [
            slug for slug, st in self._version_state.items()
            if st.get("status") == "fetching"
        ]
        for slug in dropped:
            del self._version_state[slug]
        if dropped:
            screen = self.screens.get("packs")
            if screen is not None and hasattr(screen, "_version_done"):
                screen._version_done()
        return False

    def _missing_version_slugs(self, base=None):
        """Installed packs whose changelog was never cached on this site."""
        from momw_integrator import momw_api

        missing = []
        for m in getattr(self, "packs", []) or []:
            if not m.installed:
                continue
            info = momw_api.list_version(m.name, cached_only=True, base=base)
            if info.get("error") == "changelog not cached":
                missing.append(m.name)
        return missing

    def _catalog_done(self, error="", versions=None, version_errors=None,
                      gen=None, stale=False, degraded=False):
        auto = getattr(self, "_catalog_auto", False)
        self._catalog_auto = False
        self._catalog_busy = False
        superseded = gen is not None and gen != self._catalog_gen
        if not superseded:
            self._openmw_settled = True
        self._catalog_job_teardown()
        self._clear_progress_header()
        self.busy(False, "catalog")
        # A background note whose begin was suppressed while the catalog
        # owned the surfaces appears now (brief 80); idle so it lands after
        # this job's own result lines.
        GLib.idle_add(self._render_bg_notes)
        # New pairs (or a failed fetch over a valid cache) change the up-to-date
        # verdict; re-gate step 3 even when the user never left it.
        self._sync_actions()
        screen = self.screens.get("packs")
        if screen is not None:
            screen.end_fetch()
        if superseded:
            # The site switched mid-flight: this job's cache writes are keyed
            # by the site it fetched and stay valid there, but the cards now
            # belong to the new generation.
            return False
        if self._catalog_stage == "done":
            self._packs_from_catalog()
            for m in self.packs:
                if m.installed:
                    rule_paths.ensure_pack_rules(m.name)
            rule_paths.ensure_pack_rules(self.current_list())
            if screen is not None:
                screen.populate(self.packs)
                screen.set_index_status(self.custom_summary())
            summary = "MOMW data refreshed: " + plural(len(self.packs), "pack") + "."
            if auto and (versions or {}).get("pack"):
                summary += " Tools pack %s." % versions["pack"]
            if version_errors:
                summary += " Version unknown - %s" % version_errors[0]
                if len(version_errors) > 1:
                    summary += " (+%d more)" % (len(version_errors) - 1)
            if stale:
                summary += " Network failed - cached data shown."
            if degraded:
                summary += " Data fetched via the backup API - the main one is unavailable."
        elif auto and self.packs:
            # Silent contract: keep the content, no spinner; the failure text
            # rides both surfaces like every request note (owner 12-16).
            if self._catalog_note_free():
                self._catalog_say("Update check failed - no connection?")
                self.say("Update check failed - no connection?")
            return False
        elif error:
            summary = "Update failed - " + error
        else:
            summary = (
                "The MOMW GitLab repository returned no list data. "
                "Check the connection and press Retry."
            )
        if screen is not None:
            if self.packs:
                screen.end_load()
            else:
                screen.fail_load(summary)
        if self._catalog_note_free():
            if self._catalog_stage == "done":
                self._say_pack_state()
            self.say(summary)
        return False

    def _catalog_job_teardown(self):
        """Shared job-end cleanup: the progress bar and a deferred site switch."""
        if self._catalog_note_free():
            self._finish_progress()
        if getattr(self, "_site_switch_pending", False):
            self._site_switch_pending = False
            GLib.idle_add(self.apply_site_switch)

    def pack_title(self, name):
        ml = next((m for m in self.packs if m.name == name), None)
        return ml.title if ml else name

    def ensure_packs(self):
        """Step 2: the catalog is the only source of packs.

        On a cold cache the screen switches to its loading page, so the window
        shows nothing but the header bar and a centred spinner until every card
        can be built. The status line is cleared for the same reason.
        """
        if self._packs_loaded:
            return
        from momw_integrator import momw_api, umo_mods

        self.tools = ToolSet(self.settings["tools_pack"])
        self.mods_dir = self.settings["mods_dir"] or ""
        # Extract the umo AppImage in parallel with the catalog/engine load
        # (owner 12-15): queries and the flag fetch then answer from the
        # extracted tree instead of paying the FUSE mount. The lock in
        # umo_mods serializes this with the warm-up's first query.
        umo_binary = self.tools.get("umo")
        if umo_binary:
            threading.Thread(
                target=umo_mods.extracted_binary, args=(umo_binary,), daemon=True
            ).start()
        self._warm_umo_index()
        self.packs = []
        self._packs_loaded = True
        screen = self.screens["packs"]
        if momw_api.catalog():
            self._packs_from_catalog()
            screen.populate(self.packs)
            screen.set_index_status(self.custom_summary())
            self._say_pack_state()
            if self._missing_version_slugs():
                self._refresh_catalog_async(auto=True)
        else:
            screen.begin_load("Fetching mod lists from the MOMW GitLab repository…")
            self.say("")
            self._refresh_catalog_async(force=True)

    def warm_umo_at_startup(self):
        """Start the active-pack warm-up at app start (owner 12-16).

        The app usually reopens on step 2, but the warm-up must not wait for
        a step visit. The persisted per-pack index usually answers from disk
        with no umo launch; only a cache invalidated by an Update pays the
        query (cold bundled-Python disk read, seconds on an HDD), and an
        early start hides it behind the time spent on the first steps. An
        unconfigured app has no tools pack yet; its warm-up rides the first
        ensure_packs instead.
        """
        if not self.settings.ready():
            return
        self.tools = ToolSet(self.settings["tools_pack"])
        self._warm_umo_index()

    def _warm_umo_index(self):
        """Silent background warm-up of the ACTIVE pack's session cache.

        Owner 12-16: the active pack only, triggered at app startup, on the
        first step-2 visit and on every pack selection. Custom is queried by
        the step-3 reader and at the Update custom mods flags-dialog open,
        never here. The persisted index normally answers from disk; only a
        cache invalidated by an Update owes a real query, so an early start
        is what keeps step 3 answering from memory. Best-effort: a failure
        stays silent, the step-3 reader and the flag pickers retry. Flag
        catalogs stay lazy (brief 54); their disk cache already answers
        without launching the tool.
        """
        from momw_integrator import umo_mods

        binary = self.tools.get("umo")
        pack = self.current_list()
        if not binary or not pack or umo_mods.cached(pack) is not None:
            return
        if pack in self._umo_warming:
            return
        self._umo_warming.add(pack)

        def work():
            try:
                self.umo_query(binary, pack)
            except RuntimeError:
                pass
            finally:
                self._umo_warming.discard(pack)

        threading.Thread(target=work, daemon=True).start()

    def _packs_from_catalog(self):
        self.packs = discovery.packs_from_catalog(
            self.mods_dir, self.settings.custom_packs()
        )

    def _say_pack_state(self):
        self.say(
            "Installed packs: %d, configurator: %s, umo: %s"
            % (
                sum(1 for m in self.packs if m.installed),
                "ready" if self.tools.get("configurator") else "MISSING",
                "ready" if self.tools.get("umo") else "MISSING",
            )
        )

    def _catalog_phase(self, stage, fraction=0.0, label="", gen=None):
        """Advance the job stage and render it on every surface: the centred
        loader note during the first load, otherwise the header, plus the
        status line and the progress bar. The text is derived from the stage
        here, once, for every surface (owner 12-09). A foreground job owns the
        surfaces while it runs, so a background catalog stays silent then.
        Terminal stages carry no note: they are the outcome _catalog_done
        reads."""
        if gen is not None and gen != self._catalog_gen:
            return False
        self._catalog_stage = stage
        text = CATALOG_STAGE_TEXT.get(stage)
        if text is None:
            return False
        if "%s" in text:
            text = text % label
        if self._catalog_note_free():
            self._job_note(text, fraction)
        return False

    def apply_site_switch(self):
        """The source toggle flipped: step 2 reloads from the newly chosen branch.

        A cached catalog for the new source rebuilds the cards in place: no
        loading page, and no spinner at all when every version is cached too;
        the engine settles from the binary-keyed cache (owner 12-14). A cold
        catalog drops the old cards and enters the loading state; a failed
        fetch lands on the Retry page, never on the previous site's content.
        The generation token revokes an in-flight job's UI rights so its
        answer cannot overwrite the new site's cards.
        """
        from momw_integrator import momw_api

        self._catalog_gen += 1
        self._openmw_gen += 1
        self._mods_gen += 1
        self._version_state = {}
        self._openmw_settled = False
        # The cached probe re-gates the new source at once, before any fetch.
        self._refresh_openmw_gate()
        screen = self.screens.get("packs")
        hook = getattr(screen, "refresh_source_btn", None)
        if callable(hook):
            hook()
        # A site switch invalidates nothing (brief 35): the disk and cfg did not
        # move. populate() re-runs _sync_next_mode, which SELECTS the new site's
        # own baseline and debt; absence of that site's baseline owes the capture.
        base = momw_api.current_base()
        if momw_api.catalog(base):
            self._packs_from_catalog()
            if screen is not None:
                screen.end_load()
                screen.populate(self.packs)
                screen.set_index_status(self.custom_summary())
            self._say_pack_state()
            if getattr(self, "_catalog_busy", False):
                self._site_switch_pending = True
                return
            # The binary is site-independent: a switch settles the engine from
            # the binary-keyed cache, no re-measure (owner 12-14). The job's
            # engine stage covers it when one runs, else a cache-first probe.
            if self._missing_version_slugs(base):
                self._refresh_catalog_async()
            else:
                self._openmw_probe_async()
            return
        if getattr(self, "_catalog_busy", False):
            self._site_switch_pending = True
            return
        self.packs = []
        if screen is not None:
            screen.begin_load("Fetching mod lists from the MOMW GitLab repository…")
        self.say("")
        self._refresh_catalog_async()

    def refresh_catalog_now(self):
        """Header menu action: fetch again regardless of cache freshness."""
        if not getattr(self, "_net_available", True):
            self.say(OFF_TIP)
            return
        self._refresh_catalog_async(force=True)

    def _auto_update_check(self):
        """One silent cache-first update check per session, after the first frame."""
        if self._auto_checked:
            return False
        self._auto_checked = True
        self._refresh_catalog_async(auto=True)
        return False
