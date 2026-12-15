"""App jobs mixin: the terminal run mechanism and generic task plumbing."""
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from gui.widgets_terminal import TerminalProgressDialog

from momw_integrator import commands
from momw_integrator.terminal import TerminalJob


class AppJobs:
    # ---------- commands ----------
    def umo_command(self, action, pack="", mod=""):
        return commands.umo_command(self.tools, self.settings, action, pack, mod=mod)

    def _extract_umo_async(self):
        """Extract the umo AppImage alongside the terminal job (owner 12-15).

        The one-time ~4 s extraction hides inside the long update run; the
        cache queries afterwards answer from the extracted tree (~1 s cold
        instead of 6-10 s through the FUSE mount).
        """
        from momw_integrator import umo_mods

        binary = self.tools.get("umo")
        if binary:
            threading.Thread(
                target=umo_mods.extracted_binary, args=(binary,), daemon=True
            ).start()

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

    def _run_terminal(self, title, command, on_ok, note="", on_bad=None):
        """Run the command in the embedded terminal; the user judges the result.

        Accept (unlocked only after the child exits) continues the chain as ok;
        Reject stops a running command and takes the error path. The exit code
        is shown for review, never classified into success automatically.
        """
        if self._job:
            self.say("A terminal job is already running.")
            return
        dlg = TerminalProgressDialog(self.win, title, note)
        # Reject (and the close cross) shuts the window at once but defers the
        # error path until the child is really dead, so a killed tool cannot
        # rewrite openmw.cfg after the reload. settled guards a double close.
        state = {"rejected": False, "settled": False}

        def settle(outcome, message):
            if state["settled"]:
                return
            state["settled"] = True
            dlg.destroy()
            self.busy(False)
            self._job = None
            self._last_outcome = outcome
            self.say(message)
            if outcome == "ok":
                on_ok()
            else:
                if on_bad is not None:
                    on_bad()
                self.refresh_all(keep_screen=True)

        def finished(code, error):
            if state["settled"]:
                return
            if state["rejected"]:
                settle("rejected", title + ": rejected - the command was stopped.")
                return
            if error:
                settle("fail", title + " failed: " + error)
                return
            dlg.set_finished(code)

        def accept():
            settle("ok", title + ": done.")

        def reject():
            if state["rejected"] or state["settled"]:
                return
            state["rejected"] = True
            job.cancel()
            # Hide, don't destroy: a destroyed VTE never delivers child-exited,
            # and the deferred error path waits for that signal. settle destroys.
            dlg.hide()
            self.busy(False)
            if job.finished:
                settle("rejected", title + ": rejected.")
            else:
                self._last_outcome = "rejected"
                self.say(title + ": rejected - stopping the command…")

        job = TerminalJob(
            dlg.terminal,
            title,
            self.settings["tools_pack"],
            command,
            finished,
            self.tools.env_path(),
        )
        dlg.connect_accept(accept)
        dlg.connect_reject(reject)
        self._job = job
        dlg.show_all()
        self.busy(True)
        job.start()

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
