"""App jobs mixin: the terminal run mechanism and generic task plumbing."""
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from gui.widgets_terminal import TerminalProgressDialog

from momw_integrator import commands
from momw_integrator.terminal import TerminalJob
from momw_integrator.terminal import classify_outcome


class AppJobs:
    # ---------- commands ----------
    def umo_command(self, action, pack="", mod=""):
        return commands.umo_command(self.tools, self.settings, action, pack, mod=mod)

    def configurator_command(self, pack, baseline_refresh=False):
        return commands.configurator_command(
            self.tools, self.settings, self.mods_dir, pack, baseline_refresh
        )

    def _confirm_umo(self, pack, action):
        from gui.screens.flags import UmoFlagsDialog

        dlg = UmoFlagsDialog(self, pack, action)
        answer = dlg.run()
        dlg.destroy()
        return answer == Gtk.ResponseType.OK

    def _confirm_config(self, pack, baseline=False):
        from gui.screens.flags import ConfiguratorFlagsDialog

        dlg = ConfiguratorFlagsDialog(self, pack, baseline=baseline)
        answer = dlg.run()
        dlg.destroy()
        return answer == Gtk.ResponseType.OK

    @staticmethod
    def _artifact_stamp(path):
        return commands.artifact_stamp(path)

    def _run_terminal(
        self,
        title,
        command,
        on_ok,
        note="",
        artifact=None,
        on_partial=None,
        capture_log=False,
        log_check=None,
        on_bad=None,
        verdict_alone=False,
    ):
        if self._job:
            self.say("A terminal job is already running.")
            return
        dlg = TerminalProgressDialog(self.win, title, note)
        before = self._artifact_stamp(artifact) if artifact else None

        def done(code, error):
            dlg.destroy()
            self.busy(False)
            job, self._job = self._job, None
            after = self._artifact_stamp(artifact) if artifact else None
            artifact_changed = bool(artifact and after is not None and after != before)
            # Lazy side effects: the partial-sync poll and the log classifier only
            # run on a non-zero exit. The classifier still runs when the artifact
            # changed, because a validator-only finding plus a produced artifact is
            # an ok, while a fatal tool failure must stay a failure. An interrupted
            # run (code None) has no exit status, so neither runs and no cfg evidence
            # can upgrade it - completeness is never inferred from cfg (brief 05).
            partial_ok = False
            verdict = ""
            if code is not None and code != 0:
                if on_partial is not None:
                    partial_ok = bool(on_partial())
                if not partial_ok and capture_log and log_check is not None and job is not None:
                    verdict = log_check(job.read_log())
            outcome, message = classify_outcome(
                title, code, error, artifact_changed, partial_ok, verdict,
                verdict_alone=verdict_alone,
            )
            if outcome == "incomplete" and artifact:
                message += " openmw.cfg was not rebuilt."
            self._last_outcome = outcome
            self.say(message)
            if outcome in ("ok", "warn"):
                on_ok()
                if outcome == "warn":
                    # Keep the warning visible over whatever on_ok reported.
                    self.say(message)
            else:
                if on_bad is not None:
                    on_bad()
                self.refresh_all(keep_screen=True)

        self._job = TerminalJob(
            title,
            self.settings["tools_pack"],
            command,
            done,
            self.tools.env_path(),
            capture_log=capture_log,
        )
        dlg.connect_cancel(self._job.cancel)
        dlg.show_all()
        self.busy(True)
        if not self._job.start():
            dlg.destroy()
            self.busy(False)
            self._job = None

    def _require(self, key, label):
        if commands.has_tool(self.tools, key):
            return True
        self.say("%s not found inside the tools pack - fix step 1." % label)
        self.goto("paths")
        return False

    def run_task(self, label, work, on_done):
        """Heavy work off the UI thread, with the progress bar and gated nav."""
        if self.is_busy():
            self.say("Busy - wait for the current task to finish.")
            return
        self._tasking = True
        self._gate_nav(False)
        self.busy(True)
        self._set_progress(0.2, label)

        def runner():
            try:
                result = work()
            except (OSError, ValueError) as exc:
                GLib.idle_add(self._task_failed, str(exc))
                return
            GLib.idle_add(self._task_done, result, on_done, label)

        threading.Thread(target=runner, daemon=True).start()

    def _task_done(self, result, on_done, label):
        self._tasking = False
        self._gate_nav(True)
        self.busy(False)
        self._finish_progress(label + ": done.")
        on_done(result)
        return False

    def _task_failed(self, message):
        self._tasking = False
        self._gate_nav(True)
        self.busy(False)
        self._finish_progress("Failed: " + message)
        return False

    def is_busy(self):
        return (
            self._loading
            or self._pulling
            or self._scanning
            or self._sorting
            or getattr(self, "_tasking", False)
        )
