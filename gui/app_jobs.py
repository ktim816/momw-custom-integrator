"""App jobs mixin: the terminal run mechanism and generic task plumbing."""
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from gui.app_status import BUSY_MSG
from gui.widgets_terminal import TerminalProgressDialog

from momw_integrator import commands
from momw_integrator import umo_mods
from momw_integrator.terminal import TerminalJob


class AppJobs:
    # ---------- commands ----------
    def umo_command(self, action, pack="", mod=""):
        # Run from the extracted AppImage tree when it is ready (owner 12-23);
        # extracted_now is a non-blocking peek, safe on the UI thread. No tree
        # yet -> keep the ./<name> AppImage command unchanged.
        binary = self.tools.get("umo")
        exe = umo_mods.extracted_now(binary)
        if exe == binary:
            exe = None
        return commands.umo_command(
            self.tools, self.settings, action, pack, mod=mod, exe=exe
        )

    def configurator_command(self, pack):
        return commands.configurator_command(
            self.tools, self.settings, self.mods_dir, pack
        )

    def _confirm_umo(self, pack, action):
        from gui.screens.flags import UmoFlagsDialog

        dlg = UmoFlagsDialog(self, pack, action)
        answer = dlg.run()
        dlg.destroy()
        return answer == Gtk.ResponseType.OK

    def _confirm_config(self, pack):
        from gui.screens.flags import ConfiguratorFlagsDialog

        dlg = ConfiguratorFlagsDialog(self, pack)
        answer = dlg.run()
        dlg.destroy()
        return answer == Gtk.ResponseType.OK

    def _run_terminal(self, title, command, on_ok, note="", on_bad=None):
        """Run the command in the embedded terminal; the user judges the result.

        Accept (unlocked only after the child exits) takes the chain as
        ok; Stop/Cancel stops a running command and takes the error path. The
        exit code is shown for review, never classified into success
        automatically.
        """
        if self._job:
            self.say("A terminal job is already running.")
            return
        dlg = TerminalProgressDialog(self.win, title, note)
        # Stop/Cancel (and the close cross) shuts the window at once but defers
        # the error path until the child is really dead, so a killed tool cannot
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
                self._notify_away(
                    title, title + " failed: " + error, dlg, "dialog-warning"
                )
                settle("fail", title + " failed: " + error)
                return
            self._notify_away(
                title,
                title + ": finished (exit code %d)." % code,
                dlg,
                "dialog-information",
            )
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

    def _notify_away(self, summary, body, dlg, icon):
        """Desktop notification for a terminal finish out of focus (brief 63).

        Notify is lazy and optional: a missing typelib or a failed show must
        never break the terminal chain. Stop/Cancel stays silent by design.
        """
        if self.win.is_active() or dlg.is_active():
            return
        try:
            gi.require_version("Notify", "0.7")
            from gi.repository import Notify

            if not Notify.is_initted():
                Notify.init("MOMW Custom Integrator")
            Notify.Notification.new(summary, body, icon).show()
        except (ImportError, ValueError, GLib.Error):
            pass

    def _require(self, key, label):
        if commands.has_tool(self.tools, key):
            return True
        self.say("%s not found inside the tools pack - fix step 1." % label)
        self.goto("paths")
        return False

    def run_task(self, label, work, on_done, fraction=0.2):
        """Heavy work off the UI thread, with the progress bar and gated nav.

        fraction None pulses: the job's length is unknown (headless remove).
        """
        if self.is_busy():
            self.say(BUSY_MSG)
            return
        self._tasking = True
        self._gate_nav(False)
        self.busy(True)
        self._set_progress(fraction, label)

        def runner():
            try:
                result = work()
            except Exception as exc:
                # Any worker exception must release busy/nav: a dead thread
                # with a narrow catch leaves the UI gated forever (brief 71).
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
