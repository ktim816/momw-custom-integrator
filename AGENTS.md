# AGENTS.md — momw-custom-integrator

Python 3.12 + GTK3 (PyGObject) desktop app managing Modding-OpenMW pack
customizations. Linux Mint, X11. Talk to the owner in Russian; write all code,
comments, commit messages and CLI docs in English.

This repository carries code and packaging only. The AI workspace lives in the
sibling orchestrator repository, `../momw-orchestrator`:

```
../momw-orchestrator/projects/momw-custom-integrator/
    goals/     briefs and QUEUE.md, the single source of task status
    tools/     diagnostics and gates
    notes/     AGENTS.md (full project rules), PROJECT_NOTES.md, guidelines
    scratch/   local profilers and drivers (ignored)
    backups/   snapshots of state git cannot cover (ignored)
```

Read `notes/AGENTS.md` and `notes/PROJECT_NOTES.md` there BEFORE any core
change: the layout, hard invariants, verify list, UI taste and git workflow
live in those files, not here. `.qwen` in this repository is a symlink to the
orchestrator's `.qwen`.

## Running the gates

A gate never guesses which tree it tests. Pass the target explicitly:

```
python3 ../momw-orchestrator/projects/momw-custom-integrator/tools/audit_lists.py --repo .
```

`--repo .`, `$MOMW_TARGET_REPO`, or the orchestrator's gitignored `local.json`
select the target; without one a gate exits with a clear error. `git grep` in a
brief means `git grep` in THIS repository. Packaging still runs from here:
`./packaging/build-deb.sh 0.1.0` and `python3 packaging/check-deps.py`.

## Commit trailer

Every commit body names its brief by orchestrator path:

    Goal: projects/momw-custom-integrator/goals/<brief>.md

## Hard stops

- Every external process goes through `momw_integrator/sandbox.py`
  `host_command()`; a bare `subprocess.Popen` silently fails inside Flatpak.
- No personal identifiers and no absolute home paths in tracked files or in
  built packages. The Maintainer field legitimately carries a name and address;
  paths do not.
- Packaging must build from a clean clone of this repository alone, with no
  orchestrator present.
- No commit on a red check. Snapshot untracked state before deleting it.
