"""App rules mixin: rule status, mlox update/download and the sort job."""
import threading

import gi

from gi.repository import GLib

from momw_integrator import mlox_cli
from momw_integrator import pipeline
from momw_integrator import rule_paths
from momw_integrator import rules_updater


class AppRules:
    def refresh_rules_status(self):
        st = rule_paths.status(pack=self.current_list(), on_mlox=self._mlox_probed)
        self._mlox_pending = st["mlox"]["state"] == "pending"
        self.screens["mods"].set_rules_ready(
            st["ready"], st["missing"], st.get("mlox")
        )
        return st

    def _mlox_probed(self, _result):
        # Only a pending probe owes a re-refresh; a cache hit must not
        # schedule another one (idle loop).
        if getattr(self, "_mlox_pending", False):
            self._mlox_pending = False
            GLib.idle_add(self._refresh_rules_idle)

    def _refresh_rules_idle(self):
        # idle_add re-arms any callback that does not return False;
        # refresh_rules_status returns the status dict (owner 12-13 hang).
        self.refresh_rules_status()
        return False

    def check_mlox_update(self):
        """Once per process: ask upstream whether a newer mlox release exists.

        Triggered only when the Paths screen opens AFTER startup, never on the
        boot navigation: the event-route gates boot the App offline (sometimes
        with empty settings, landing on Paths) and assert zero network calls.
        The answer only renames/re-arms the Download MLOX button; an offline
        or drifted response claims nothing (update_available stays None).
        """
        if not getattr(self, "_startup_done", False):
            return
        if getattr(self, "_mlox_update_checked", False):
            return
        if not getattr(self, "_net_available", True):
            return
        self._mlox_update_checked = True

        def work():
            mlox_cli.fetch_latest()
            GLib.idle_add(self._mlox_update_ready)

        threading.Thread(target=work, daemon=True).start()

    def _mlox_update_ready(self):
        self.screens["paths"].refresh_rule_state()
        return False

    def pull_rules(self, group):
        """Download one rule group in a worker thread, driving the progress bar."""
        if not self._net_idle_guard():
            return
        key = "mlox_dir" if group == "mlox" else "order_dir"
        dest = self.screens["paths"].rows[key].value()
        if not dest:
            self.say("Set the %s folder first." % key.replace("_", " "))
            return
        self.settings[key] = dest
        self.settings.save()
        self._pulling = True
        self._gate_nav(False)
        self.busy(True)
        label = rules_updater.LABELS.get(group, group)
        self._job_note("Pulling " + label, 0.0)

        def report(done, total, name):
            GLib.idle_add(
                self._job_note,
                "Pulling %s (%d/%d)" % (name, done, total),
                done / max(1, total),
            )

        def work():
            ok, results = False, [(group, False, "pull did not complete")]
            try:
                ok, results = rules_updater.pull(group, dest, report)
            finally:
                GLib.idle_add(self._pull_done, group, ok, results)

        threading.Thread(target=work, daemon=True).start()

    def download_mlox(self):
        """Install the mlox CLI in a worker thread (variant A, owner 12-13).

        The binary lands in ~/.local/bin (no path dialog, owner decision
        12-13); detection and the Sort gate re-probe afterwards.
        """
        if not self._net_idle_guard():
            return
        self._pulling = True
        self._gate_nav(False)
        self.busy(True)
        self._job_note("Downloading MLOX 1.1.5", 0.0)

        def report(done, total):
            # A queued progress note must not outlive the download: once _pulling
            # is False the finish message owns the surfaces (owner 12-13 hang).
            if not getattr(self, "_pulling", False):
                return False
            GLib.idle_add(
                self._job_note,
                "Downloading MLOX (%d/%d MB)" % (done >> 20, total >> 20),
                done / total if total else 0.0,
            )

        def work():
            path, error = "", "download did not complete"
            try:
                path, error = mlox_cli.download(progress=report)
            finally:
                GLib.idle_add(self._download_mlox_done, path, error)

        threading.Thread(target=work, daemon=True).start()

    def _download_mlox_done(self, path, error):
        self._pulling = False
        self._gate_nav(True)
        self.busy(False)
        # The download note lives in the background header label too; clear it
        # so "Downloading MLOX (93/93 MB)" cannot linger after the finish.
        self._catalog_say("")
        if path:
            self._finish_progress("MLOX installed and verified: " + path)
        else:
            # The Download button stays active: clicking it again is the Retry.
            self._finish_progress("MLOX download failed: " + error, "error")
        self.screens["paths"].refresh_rule_state()
        self.refresh_rules_status()
        return False

    def run_sort_async(self, on_done):
        """Dry-run sort off the UI thread, with progress and gated navigation."""
        if self.is_busy():
            self.say("Busy - wait for the current task to finish.")
            return
        self._sorting = True
        self._gate_nav(False)
        self.busy(True)
        self._set_progress(0.0, "Sorting (dry-run)")

        def report(fraction, label):
            GLib.idle_add(self._set_progress, fraction, label)

        def work():
            try:
                result = pipeline.run(progress=report)
            except (OSError, ValueError) as exc:
                GLib.idle_add(self._sort_failed, str(exc))
                return
            GLib.idle_add(self._sort_ready, result, on_done)

        threading.Thread(target=work, daemon=True).start()

    def _sort_ready(self, result, on_done):
        self._sorting = False
        self._gate_nav(True)
        self.busy(False)
        note = "Dry-run ready: %d blocks." % result.stats["blocks"]
        stuck = result.stats.get("nearend_base") or []
        if stuck:
            note += (
                " %d [NearEnd] entry(ies) are base paths and cannot be moved "
                "by insert blocks." % len(stuck)
            )
        warnings = getattr(result, "warnings", []) or []
        if warnings:
            note += " " + " ".join(warnings)
        self._finish_progress(note, "warn" if warnings else "")
        on_done(result)
        return False

    def _sort_failed(self, message):
        self._sorting = False
        self._gate_nav(True)
        self.busy(False)
        self._finish_progress("Sort failed: " + message)
        return False

    def _pull_done(self, group, ok, results):
        self._pulling = False
        self._gate_nav(True)
        self.busy(False)
        self._catalog_say("")
        failed = {}
        for n, good, d in results:
            if not good:
                failed.setdefault(d, []).append(n)
        phrases = [
            "%s (%s)" % (reason, ", ".join(names))
            for reason, names in failed.items()
        ]
        if ok:
            self._finish_progress(
                "Pulled %s: %s"
                % (
                    rules_updater.LABELS.get(group, group),
                    ", ".join(n for n, _g, _d in results),
                )
            )
        elif any(good for _n, good, _d in results):
            self._finish_progress(
                "Pull partially failed: " + "; ".join(phrases), "warn"
            )
        else:
            self._finish_progress("Pull failed: " + "; ".join(phrases), "error")
        self.screens["paths"].refresh_rule_state()
        self.refresh_rules_status()
        return False
