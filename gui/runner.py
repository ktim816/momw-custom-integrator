"""Async command queue. GTK is not thread-safe: the worker fills a queue and
the main loop drains it via GLib.timeout_add."""

import os
import queue
import re
import shlex
import subprocess
import threading
from shutil import which

from gi.repository import GLib
from momw_integrator import sandbox

ANSI_RE = re.compile(r"\x1b\[([0-9;]*)m")
ANSI_TAGS = {
    "31": "c_red",
    "32": "c_green",
    "33": "c_yellow",
    "34": "c_blue",
    "35": "c_magenta",
    "36": "c_cyan",
    "37": "c_white",
    "90": "c_gray",
    "91": "c_red",
    "92": "c_green",
    "93": "c_yellow",
    "94": "c_blue",
    "95": "c_magenta",
    "96": "c_cyan",
    "97": "c_white",
}


def ansi_segments(line):
    out, pos, tags = [], 0, []
    for m in ANSI_RE.finditer(line):
        if m.start() > pos:
            out.append((line[pos : m.start()], list(tags)))
        for code in (m.group(1) or "0").split(";"):
            if code in ("0", ""):
                tags = []
            elif code == "1":
                if "c_bold" not in tags:
                    tags.append("c_bold")
            elif code in ANSI_TAGS:
                tags = [t for t in tags if t == "c_bold"]
                tags.append(ANSI_TAGS[code])
        pos = m.end()
    if pos < len(line):
        out.append((line[pos:], list(tags)))
    return out or [(line, [])]


class TaskRunner:
    """Runs (title, command) steps top to bottom, halting on first failure."""

    def __init__(self, on_line, on_step, on_finish, cwd=None, extra_path=""):
        self.on_line = on_line
        self.on_step = on_step
        self.on_finish = on_finish
        self.cwd = cwd or str(os.path.expanduser("~"))
        self.extra_path = extra_path
        self._q = queue.Queue()
        self._poll = None
        self._worker = None
        self._proc = None
        self._stop = False
        self.busy = False
        self.steps = []

    def set_extra_path(self, value):
        """Prepended to PATH so child tools resolve inside the tools pack."""
        self.extra_path = value or ""

    def run(self, steps):
        if self.busy or not steps:
            return False
        self.steps = list(steps)
        self.busy = True
        self._stop = False
        self._worker = threading.Thread(target=self._work, daemon=True)
        self._worker.start()
        if self._poll is None:
            self._poll = GLib.timeout_add(60, self._drain)
        return True

    def stop(self):
        self._stop = True
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except OSError:
                pass

    def _work(self):
        total = len(self.steps)
        for i, (title, cmd) in enumerate(self.steps):
            if self._stop:
                self._q.put(("aborted", i))
                return
            self._q.put(("start", i))
            try:
                argv = shlex.split(cmd)
            except ValueError as exc:
                self._q.put(("line", "cannot parse command: %s\n" % exc))
                self._q.put(("done", (i, 127)))
                return
            if not argv:
                self._q.put(("done", (i, 0)))
                continue
            if not os.path.isfile(argv[0]):
                resolved = which(argv[0])
                if not resolved:
                    # Commands are built as ./tool with cwd set to the tools dir.
                    # which() searches the process cwd, not that directory, so a
                    # relative tool name was reported missing even on the host.
                    candidate = os.path.join(self.cwd, argv[0])
                    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                        resolved = candidate
                if not resolved:
                    self._q.put(("line", "executable not found: %s\n" % argv[0]))
                    self._q.put(("done", (i, 127)))
                    return
                argv[0] = resolved
            env = dict(os.environ, PYTHONUNBUFFERED="1", TERM="xterm-256color")
            if self.extra_path:
                env["PATH"] = self.extra_path + os.pathsep + env.get("PATH", "")
            try:
                self._proc = subprocess.Popen(
                    sandbox.host_command(argv, cwd=self.cwd, env=env, watch=True),
                    cwd=self.cwd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                )
            except OSError as exc:
                self._q.put(("line", "%s\n" % exc))
                self._q.put(("done", (i, 126)))
                return
            assert self._proc.stdout is not None
            for line in self._proc.stdout:
                self._q.put(("line", line))
            code = self._proc.wait()
            self._proc = None
            self._q.put(("done", (i, code)))
            self._q.put(("progress", (i + 1) / total))
            if code != 0:
                return

    def _drain(self):
        finished = False
        ok = True
        try:
            while True:
                kind, payload = self._q.get_nowait()
                if kind == "line":
                    self.on_line(payload)
                elif kind == "start":
                    self.on_step(payload, "running")
                elif kind == "progress":
                    self.on_step(payload, "progress")
                elif kind == "aborted":
                    self.on_step(payload, "aborted")
                    finished, ok = True, False
                elif kind == "done":
                    i, code = payload
                    self.on_step(i, "ok" if code == 0 else "fail")
                    if code != 0:
                        finished, ok = True, False
        except queue.Empty:
            pass
        if not finished and self._worker and not self._worker.is_alive():
            finished = True
        if finished:
            self._poll = None
            self.busy = False
            self.on_finish(ok)
            return False
        return True
