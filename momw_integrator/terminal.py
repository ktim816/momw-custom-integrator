"""Run a command in an embedded VTE terminal and report its exit code.

The command runs through bash inside a Vte.Terminal widget owned by the
progress dialog: a real PTY, so interactive prompts (umo setup, configurator
binary paths) work. The exit code comes from the child-exited signal; success
or not is the user's verdict (Accept/Reject), never inferred here. stderr is
tee'd to a persistent state log for post-mortem diagnostics (no classifier).
Every external process still goes through sandbox.host_command().
"""

import os
import shlex
import signal
from pathlib import Path

import gi

gi.require_version("Vte", "2.91")
from gi.repository import GLib, Vte

from . import sandbox

# Grace between SIGTERM and SIGKILL on Reject: a well-behaved tool exits on
# SIGTERM; one that ignores it (or children in its own process group) is force
# killed so a rejected job cannot keep writing openmw.cfg after the window closes.
_KILL_GRACE_MS = 2000


class TerminalJob:
    """One command inside an embedded VTE terminal.

    on_finish(code, error) runs on the main thread when the child exits or
    spawning fails. code is the command's exit status; a signal death maps to
    128+signum. error is non-empty only when the command never ran.
    """

    def __init__(self, terminal, title, cwd, command, on_finish, env_path=""):
        self.terminal = terminal
        self.title = title
        self.cwd = cwd
        self.command = command
        self.on_finish = on_finish
        self.env_path = env_path
        self.finished = False
        self.cancelled = False
        self.log_file = ""
        self._pid = None
        self._kill_src = None
        terminal.connect("child-exited", self._child_exited)

    def start(self):
        if not Path(self.cwd).is_dir():
            GLib.idle_add(self._finish, 90, "Working directory missing: " + self.cwd)
            return
        from momw_integrator.config import STATE_FILE

        log = Path(STATE_FILE).parent / "last-terminal.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("", encoding="utf-8")
        self.log_file = str(log)

        script = (
            "cd " + shlex.quote(self.cwd)
            + " || { echo 'cannot change directory'; exit 90; }\n"
        )
        if self.env_path:
            script += "export PATH=" + shlex.quote(self.env_path) + ':"$PATH"\n'
        # A subshell so an `exit` inside the command cannot skip the code capture;
        # only stderr is duplicated (the tools log there), stdout stays a real TTY
        # for prompts. The short sleep lets tee flush before the child is reaped.
        script += (
            "(\n" + self.command + "\n) 2> >(tee -a "
            + shlex.quote(self.log_file) + " >&2)\n"
            "__code=$?\nsleep 0.2\nexit \"$__code\"\n"
        )
        # watch=True: killing flatpak-spawn alone leaves the host process
        # running; --watch-bus ties it to the spawn client (Reject cancels).
        argv = sandbox.host_command(["bash", "-c", script], cwd=self.cwd, watch=True)
        self.terminal.spawn_async(
            Vte.PtyFlags.DEFAULT, self.cwd, argv, None,
            GLib.SpawnFlags.DEFAULT, None, None, -1, None,
            self._spawned, None,
        )

    def _spawned(self, terminal, pid, error, user_data):
        if error is not None:
            GLib.idle_add(self._finish, 126, error.message)
            return
        self._pid = pid
        # Reject can land before the spawn callback; apply it once the pid exists
        # so a rejected job never keeps running uncancelled.
        if self.cancelled:
            self._signal(signal.SIGTERM)
            self._kill_src = GLib.timeout_add(_KILL_GRACE_MS, self._escalate)

    def _child_exited(self, terminal, status):
        code = os.waitstatus_to_exitcode(status)
        if code < 0:
            code = 128 - code
        self._finish(code, "")

    def _finish(self, code, error):
        if self.finished:
            return False
        self.finished = True
        if self._kill_src is not None:
            GLib.source_remove(self._kill_src)
            self._kill_src = None
        self.on_finish(code, error)
        return False

    def cancel(self):
        """Stop the command. VTE puts the child in its own process group, so
        killpg reaches bash and the tool it waits for; SIGKILL escalates if the
        group ignores SIGTERM, so a rejected job cannot outlive the window."""
        self.cancelled = True
        if self._pid is None or self.finished:
            return
        self._signal(signal.SIGTERM)
        self._kill_src = GLib.timeout_add(_KILL_GRACE_MS, self._escalate)

    def _escalate(self):
        self._kill_src = None
        if not self.finished:
            self._signal(signal.SIGKILL)
        return False

    def _signal(self, sig):
        try:
            os.killpg(self._pid, sig)
        except OSError:
            pass
