"""App OpenMW engine gate mixin: probe, veto and the warning bar."""
import threading

from gi.repository import GLib

from gui.screens.packs import source_name

from gui.app_catalog import CATALOG_STAGE_TEXT


class AppOpenmw:
    # ---------- OpenMW engine gate (brief 24) ----------
    def openmw_gate(self):
        """Four-state engine verdict on the ACTIVE site: ok|pending|failed|block.

        pending = not checked yet (requirement unfetched or probe in flight);
        failed = a settled check could not produce a number; block = confident
        installed < required. Only block vetoes; pending holds the buttons
        until the check settles, failed never blocks. Both sources run the
        same check (brief 60).
        """
        from momw_integrator import momw_api, openmw_version

        required = openmw_version.parse_installed(momw_api.required_version())
        if required is None:
            if momw_api.requirement_fetched():
                return "failed"
            if self._openmw_busy or getattr(self, "_catalog_busy", False):
                return "pending"
            return "pending" if not self._openmw_settled else "failed"
        probe = self._openmw_probe
        if probe is None or self._openmw_busy:
            return "pending"
        installed = probe.get("version")
        if installed is None:
            return "failed"
        return "block" if installed < required else "ok"

    def _openmw_veto_ok(self):
        """Entrance guarantee: no configurator run under the engine veto.

        Button sensitivity is UX; this predicate is the guarantee, so a future
        dialog cannot bypass the ban the way the step-3 run buttons and the
        post-Apply prompt did. Pattern: _preflight_ok.
        """
        if self.openmw_gate() == "block":
            self.say(
                "Blocked: the %s source requires a newer OpenMW - update it, "
                "then Check again on step 2." % source_name(self)
            )
            return False
        return True

    def _version_gate_ok(self, pack, action):
        """Entrance guarantee: the disk matches the active site before any
        configurator run (owner follow-up to brief 34). The caller checks the
        engine veto FIRST, so the refusal reason order stays deterministic.
        UNKNOWN blocks like a debt; a valid cached pair decides even when the
        latest fetch failed. Pattern: _openmw_veto_ok.
        """
        from momw_integrator import momw_api

        verdict = momw_api.version_verdict(pack)
        if verdict == "clean":
            return True
        if verdict == "debt":
            self.say(
                "%s blocked: the %s list on the site no longer matches the "
                "recorded version. Run Update on its card first." % (action, pack)
            )
        else:
            self.say(
                "%s blocked: the %s version on the site is unknown. Run Check "
                "for updates, then Update on its card." % (action, pack)
            )
        return False

    def _refresh_openmw_gate(self):
        screen = self.screens.get("packs")
        if screen is not None:
            screen.refresh_openmw_bar()
        self._sync_actions()

    def _openmw_begin(self, gen):
        """Mark the probe in flight and arm its deadline (main thread)."""
        if gen != self._openmw_gen:
            return False
        self._openmw_busy = True
        self.busy(True, "openmw")
        if self._openmw_deadline_src is not None:
            GLib.source_remove(self._openmw_deadline_src)
        self._openmw_deadline_src = GLib.timeout_add(
            self._openmw_deadline_ms, self._openmw_deadline, gen
        )
        self._openmw_deadline_gen = gen
        self._refresh_openmw_gate()
        return False

    def _openmw_deadline(self, gen):
        """The probe died silently: force a failed outcome, release the buttons."""
        self._openmw_deadline_src = None
        self._openmw_deadline_gen = None
        if gen != self._openmw_gen:
            # A switch revoked this probe, but its busy flag and pulse are still
            # ours: no newer begin re-armed this deadline, so release them here
            # or the gate stays pending forever (owner 12-09).
            if self._openmw_busy:
                self._openmw_busy = False
                self.busy(False, "openmw")
                if not getattr(self, "_catalog_busy", False):
                    self._finish_progress()
                GLib.idle_add(self._render_bg_notes)
            return False
        if self._openmw_probe is not None and not self._openmw_busy:
            return False
        self._openmw_busy = False
        self.busy(False, "openmw")
        self._clear_progress_header()
        if not getattr(self, "_catalog_busy", False):
            self._finish_progress("OpenMW version check timed out")
        self._openmw_probe = {
            "version": None,
            "raw": "",
            "error": "OpenMW version check timed out",
            "path": "",
        }
        self._refresh_openmw_gate()
        GLib.idle_add(self._render_bg_notes)
        return False

    def _openmw_probe_async(self, force=False):
        """Engine probe off the UI thread: Check again (force) and a site switch.

        A switch answers from the binary-keyed cache while the binary is
        unchanged: the hit settles the gate synchronously, no worker and no
        spinner (owner 12-14). The catalog worker probes itself; a revoked
        generation drops its answer.
        """
        from momw_integrator import openmw_version

        if not force:
            cached = openmw_version.cached_probe()
            if cached is not None:
                version, raw, error, path = cached
                self._openmw_probe = {
                    "version": version, "raw": raw, "error": error, "path": path,
                }
                self._refresh_openmw_gate()
                return
        if self.is_busy() or self._openmw_busy or getattr(self, "_catalog_busy", False):
            return
        gen = self._openmw_gen
        self._openmw_begin(gen)
        self._job_note(CATALOG_STAGE_TEXT["engine"], None)

        def work():
            try:
                version, raw, error, path = openmw_version.probe(force=force)
            except Exception as exc:
                version, raw, error, path = (
                    None, "", "version check failed: %s" % exc, ""
                )
            GLib.idle_add(self._openmw_done, gen, version, raw, error, path)

        threading.Thread(target=work, daemon=True).start()

    def _openmw_done(self, gen, version, raw, error, path=""):
        # Only the probe that owns the armed deadline may clear busy: an older
        # revoked answer must not release a newer probe's gate (owner 12-09).
        mine = self._openmw_deadline_gen == gen
        if mine:
            self._openmw_busy = False
            self.busy(False, "openmw")
            if self._openmw_deadline_src is not None:
                GLib.source_remove(self._openmw_deadline_src)
                self._openmw_deadline_src = None
            self._openmw_deadline_gen = None
            # Suppressed background notes appear once the probe releases the
            # surfaces (brief 80); idle lands after this callback's clears.
            GLib.idle_add(self._render_bg_notes)
        if gen != self._openmw_gen:
            # The pulse this probe started must not outlive its revocation:
            # with no catalog job running, nothing else would stop it.
            if mine and not getattr(self, "_catalog_busy", False):
                self._finish_progress()
            return False
        self._clear_progress_header()
        self._openmw_probe = {
            "version": version, "raw": raw, "error": error, "path": path,
        }
        if not getattr(self, "_catalog_busy", False):
            if error:
                self._finish_progress("OpenMW check failed: " + error)
            else:
                self._finish_progress(
                    "OpenMW version: %d.%d" % version
                    if version
                    else "OpenMW version: unknown"
                )
        self._refresh_openmw_gate()
        return False

    def dismiss_openmw_warning(self):
        """Remember a closed yellow bar per requirement key.

        Never record during pending or with an unknown key: an "unknown"
        dismissal would suppress a future real bar.
        """
        from momw_integrator import momw_api

        if self.openmw_gate() == "pending":
            return
        key = momw_api.required_version()
        if key:
            self._openmw_dismissed = key

    def check_openmw_again(self):
        self._openmw_probe_async(force=True)
