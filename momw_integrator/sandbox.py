"""Run external tools on the host when packaged as a Flatpak.

A .deb runs as the user and executes the configured tool paths directly. Inside
Flatpak the app can read host files (--filesystem=home) but cannot execute host
binaries: they link against host libraries, not the runtime's. flatpak-spawn
--host asks the session portal to start them outside the sandbox instead.

Three things do not cross that boundary on their own:
  * working directory - Popen(cwd=...) applies to flatpak-spawn itself, so the
    host process needs --directory;
  * environment - the host process starts with the host environment, so anything
    the job relies on must be forwarded with --env;
  * file paths - the sandbox /tmp is private, so a script handed to a host
    process must live under home.
"""

import os
from pathlib import Path

SPAWN = "/usr/bin/flatpak-spawn"
# Never forward PATH: sandbox entries such as /app/bin do not exist on the host.
# _MEIPASS2/LD_LIBRARY_PATH carry the mlox onedir tree to the host process
# (brief 03); without them the host mlox re-unpacks its onefile payload.
FORWARD = ("PYTHONUNBUFFERED", "TERM", "_MEIPASS2", "LD_LIBRARY_PATH")


def is_flatpak():
    return bool(os.environ.get("FLATPAK_ID")) or Path("/.flatpak-info").is_file()


def host_visible(path):
    """True when a host process can read this path."""
    resolved = Path(path).resolve()
    return Path.home() in resolved.parents


def host_run_dir():
    """Host-visible directory for generated scripts and logs."""
    from . import config

    target = config.APP_STATE_DIR / "run"
    target.mkdir(parents=True, exist_ok=True)
    return target


def host_command(argv, cwd=None, env=None, watch=False):
    """argv for Popen: unchanged on the host, host-spawned inside Flatpak."""
    argv = [str(a) for a in argv]
    if not is_flatpak():
        return argv
    out = [SPAWN, "--host"]
    if watch:
        # Killing flatpak-spawn alone leaves the host process running.
        # Use for cancellable jobs (the embedded terminal's Reject).
        out.append("--watch-bus")
    if cwd:
        out.append("--directory=%s" % cwd)
    source = os.environ if env is None else env
    for key in FORWARD:
        if source.get(key):
            out.append("--env=%s=%s" % (key, source[key]))
    return out + argv


def _selftest():
    print("flatpak        :", is_flatpak())
    print("flatpak-spawn  :", Path(SPAWN).is_file())
    print("home           :", Path.home())
    run = host_run_dir() if is_flatpak() else Path("/tmp")
    probe = run / "spawn-probe.txt"
    print("run dir        :", run, "host_visible:", host_visible(run))
    print(
        "sample command :",
        host_command(
            ["echo", "ok"], cwd=str(Path.home()), env={"PYTHONUNBUFFERED": "1"}
        ),
    )
    print("probe path     :", probe)


if __name__ == "__main__":
    _selftest()
