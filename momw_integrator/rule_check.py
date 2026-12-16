"""Save-time MLOX CLI check of one plugin rule file.

The edited text rides the pack's individual slot ALONE (build_repository's
individual_text override), so the CLI's file:line messages map 1:1 onto the
editor's lines. Check mode (-c -w) never reorders anything; the input list is
the formed caches' plugins, the same sources the editor's suggestions use.
Blocking: the GUI runs this on a worker thread.
"""

import os
import re
import subprocess

from . import mlox_cli, mlox_sort, rule_paths, sandbox
from .seed_yaml import parse_plugin_order_yml, plugin_index

# WARNING (logger): <rulefile>:<line>: <message>  (same shape for ERROR)
_MESSAGE = re.compile(
    r"^(WARNING|ERROR)\s*(?:\([^)]*\))?:\s*([\w.]+\.txt):(\d+):\s*(.*)$"
)


def run_check(pack, text, base_plugins, custom_plugins):
    """Return (diagnostics, summary). Diagnostics carry 0-based editor lines."""
    exe = mlox_cli.detect()
    if not exe:
        return [], "MLOX CLI not found - check skipped"
    try:
        yml_index = plugin_index(
            parse_plugin_order_yml(rule_paths.plugin_order_file())
        )
        repo = mlox_sort.build_repository(
            pack, base_plugins, custom_plugins, yml_index, individual_text=text
        )
    except (OSError, ValueError) as exc:
        return [], "MLOX check setup failed: %s" % exc
    try:
        # Lazy onedir extraction, off the UI thread (same as run_mlox).
        mlox_cli.ensure_extracted(exe)
        extra = mlox_cli.run_env(exe)
        env = dict(os.environ, **extra) if extra else None
        argv = sandbox.host_command(
            [exe, "-n", "--local", "-c", "-w", "-f", repo.input_path], env=env
        )
        proc = subprocess.run(
            argv, cwd=repo.tmp, capture_output=True, text=True, timeout=180, env=env
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], "MLOX check failed: %s" % exc
    finally:
        repo.cleanup()

    diags = []
    for line in (proc.stderr or "").splitlines():
        m = _MESSAGE.match(line.strip())
        if not m or m.group(2) != rule_paths.MY_RULES_NAME:
            continue
        sev, _file, num, msg = m.groups()
        diags.append({
            "line": int(num) - 1,
            "col": 0,
            "end": 0,
            "severity": "error" if sev == "ERROR" else "warning",
            "message": "MLOX: " + msg,
            "source": "MLOX",
        })
    if diags:
        summary = "MLOX check: %d problem(s)" % len(diags)
    else:
        summary = "MLOX check: no problems"
    return diags, summary
