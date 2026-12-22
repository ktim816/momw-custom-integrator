"""App custom mixin: custom remove/update flows and their result offers."""
import os
import shlex
import subprocess
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from gui.app_status import BUSY_MSG
from gui.screens.mods_dialogs import NoCustomModsDialog

from momw_integrator import baseline as baseline_store
from momw_integrator import commands
from momw_integrator import custom_scan
from momw_integrator import sandbox
from momw_integrator import umo_mods
from momw_integrator.config import STATE_FILE


class AppCustom:
    def scan_custom_mods(self):
        """Update the custom list through umo, then walk it and re-snapshot.

        Mirrors update_pack: flags modal first, Run in the terminal, and only then
        the folder scan. The custom list lives in mods_dir/custom, which umo fills
        as custom/umo.
        """
        if not self._require_mods_dir():
            return
        if not self._require("umo", "umo"):
            return
        pack = "custom"
        # The custom index query rides the flags-dialog open (owner 12-16):
        # a force refresh in a worker, so the subset/skip picker maps fresh
        # names without extending its spinner.
        threading.Thread(target=self._warm_custom_index, daemon=True).start()
        if not self._confirm_umo(pack, "Update"):
            self.say("Update cancelled.")
            return
        # Freeze the index as umo knew it before the command (brief 86):
        # Accept diffs against this snapshot and drops only the touched
        # mods' scan entries. A cold/empty session cannot target and rides
        # the whole-cache fallback.
        before = dict((umo_mods.cached("custom") or {}).get("by_dir") or {})
        self._run_terminal(
            "Update custom mods",
            self.umo_command("install", pack),
            lambda: self._after_custom_update(before=before),
            note="Runs umo install for the custom list, then scans custom/umo "
            "again and marks newly appeared mods as New.",
        )

    def _warm_custom_index(self):
        """Ensure the custom session index off the UI thread.

        Triggered when the Update custom mods flags dialog opens (owner
        12-16). The persisted cache is fresh until an Update invalidates it,
        so this is a normal query: a warm answer launches nothing, a cold one
        (after an Update) re-reads umo before the picker needs the names.
        """
        try:
            self.umo_query(self.tools.get("umo"), "custom")
        except RuntimeError:
            pass

    def remove_custom_mods(self, targets):
        """Remove whole custom/umo mods through umo, headless (owner 12-15).

        targets is [(mod name, absolute mod folder)]. No terminal dialog: the
        header spinner and a pulsing progress bar carry the run, and the exit
        code alone verdicts it. Only what must not race the job is blocked
        (owner 12-15): staging/forget/undo/sort and the menu mutation items
        answer Busy, run buttons and nav ride run_task's gate; the tables keep
        their native colours. The opt-in trash move rides the SAME blocking
        job, so nothing unlocks between umo remove and the disk deletion.
        """
        if not self._require_mods_dir():
            return
        if not self._require("umo", "umo"):
            return
        from gui.screens.mods_dialogs import UmoRemoveDialog

        dlg = UmoRemoveDialog(self, targets)
        answer = dlg.run()
        delete_disk = dlg.delete_check.get_active()
        dlg.destroy()
        if answer != Gtk.ResponseType.OK:
            self.say("Remove cancelled.")
            return
        if self.is_busy():
            self.say(BUSY_MSG)
            return
        command = " && ".join(
            self.umo_command("remove", "custom", mod=name)
            for name, _path in targets
        )
        def work():
            result = {"code": 0, "error": "", "trash": [], "refused": []}
            try:
                result["code"], result["error"] = self._run_headless(command)
                # umo remove rewrote the modlist (partially, on a nonzero exit
                # of the chain): re-query the session index so no reader keeps
                # serving the removed mods. A failed re-query drops the stale
                # index instead of trusting it.
                try:
                    self.umo_query(self.tools.get("umo"), "custom", force=True)
                except RuntimeError:
                    umo_mods.invalidate("custom")
                if result["code"] or result["error"]:
                    return result
                if delete_disk:
                    GLib.idle_add(
                        self._set_progress, None, "Moving mod folders to trash"
                    )
                    result["trash"], result["refused"] = self._trash_plan(targets)
            except Exception as exc:
                # Whatever happens, return a result so busy is released.
                result["code"], result["error"] = 1, str(exc)
            return result

        def done(result):
            if result["code"] or result["error"]:
                reason = result["error"] or "exit code %d" % result["code"]
                message = "Remove with umo failed: " + reason
                if delete_disk:
                    message += " Nothing was moved to the trash."
                # Nothing on disk changed (the trash move never ran), so the
                # views stay valid and the error line is the last word.
                self.say(message)
                return
            self._finish_custom_remove(targets, report_survivors=not delete_disk)
            if delete_disk:
                self._trash_say(result)

        self.run_task("Remove with umo", work, done, fraction=None)

    def _run_headless(self, command):
        """(exit code, spawn error) of one bash command, no VTE (owner 12-15).

        Runs off the UI thread with TerminalJob's environment: cwd is the
        tools pack, its dirs ride PATH inside the script (host_command never
        forwards PATH), stderr lands in the same last-terminal.log. watch=True
        ties the host process to the spawn client so the timeout kill cannot
        leave umo running inside Flatpak. The timeout is the only escape from
        a hung tool: a headless job has no Stop button.
        """
        cwd = self.settings["tools_pack"]
        script = (
            "export PATH=" + shlex.quote(self.tools.env_path()) + ':"$PATH"\n'
            + command
        )
        argv = sandbox.host_command(["bash", "-c", script], cwd=cwd, watch=True)
        try:
            run = subprocess.run(
                argv, capture_output=True, text=True, cwd=cwd, timeout=300
            )
        except subprocess.TimeoutExpired:
            return 124, "timed out after 300 s"
        except OSError as exc:
            return 126, str(exc)
        try:
            log = Path(STATE_FILE).parent / "last-terminal.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(run.stderr or "", encoding="utf-8")
        except OSError:
            pass
        return run.returncode, ""

    def _delete_one(self, path):
        """Move one guarded path to the trash, reusing the pack-card builder.

        The timeout is the only escape from a hung gio trash: the headless
        Remove job has no Stop button.
        """
        if not os.path.exists(path):
            return path, "not found", ""
        command, _title = commands.remove_command(path, os.path.basename(path))
        argv = sandbox.host_command(["bash", "-c", command])
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=60
            )
        except subprocess.TimeoutExpired:
            return path, "failed", "timed out after 60 s"
        if proc.returncode != 0:
            return path, "failed", (
                proc.stderr.strip() or "exit code %d" % proc.returncode
            )
        if os.path.exists(path):
            return path, "failed", "still present after gio trash"
        return path, "trashed", ""

    def trash_custom_mods(self, targets):
        """Trash unmanaged custom/umo folders headless (owner 12-22).

        The menu's removal slot becomes this once the modlist no longer
        lists the mod: umo remove would fail on a folder it does not manage.
        Same blocking job and post-flow as Remove with umo.
        """
        if not self._require_mods_dir():
            return
        if self.is_busy():
            self.say(BUSY_MSG)
            return
        from gui.screens.mods_dialogs import TrashModsDialog

        dlg = TrashModsDialog(self, targets)
        answer = dlg.run()
        dlg.destroy()
        if answer != Gtk.ResponseType.OK:
            self.say("Trash cancelled.")
            return

        def work():
            trash, refused = self._trash_plan(targets)
            return {"trash": trash, "refused": refused}

        def done(result):
            self._trash_say(result)
            self._finish_custom_remove(targets, report_survivors=False)

        self.run_task("Move to trash", work, done, fraction=None)

    def _trash_plan(self, targets):
        """(trash, refused) of the guarded headless trash move (brief 25)."""
        approved, refused = commands.deletion_plan(
            targets, self.mods_dir, self.settings["momw_cache_dir"]
        )
        trash = []
        for _name, paths in approved:
            for path in paths:
                try:
                    trash.append(self._delete_one(path))
                except Exception as exc:
                    # EACCES and friends reach the user, not the log.
                    trash.append((path, "failed", str(exc)))
        return trash, refused

    def _trash_say(self, result):
        lines = [
            "%s: %s" % (path, status + (" (%s)" % reason if reason else ""))
            for path, status, reason in result["trash"]
        ]
        lines += [
            "%s: refused (%s)" % (name, why)
            for name, why in result["refused"]
        ]
        self.say("Moved to trash - " + "; ".join(lines))

    def _finish_custom_remove(self, targets, report_survivors):
        """Incremental rescan (removed folders leave the cache) + rebuild debt."""
        # Removed mods can orphan their rules; offer Adapt once the rescan
        # rebuilds the model, not before the disk walk confirms the removal.
        self._adapt_after_scan = True
        self._after_custom_update(full_walk=False)
        pack = self.current_list()
        if pack:
            from momw_integrator import freshness

            # Removing custom mods changed the disk: owe every site (brief 35).
            freshness.tracker().invalidate(pack)
            baseline_store.invalidate(pack)
            # Invalidate then force, like _after_umo: without a re-fetch the
            # Adapt offer would judge base rules against custom plugins alone.
            self.ensure_baseline(pack, force=True)
            screen = self.screens.get("packs")
            hook = getattr(screen, "refresh_rebuild_state", None)
            if callable(hook):
                hook()
        if report_survivors:
            survived = [path for _name, path in targets if os.path.isdir(path)]
            if survived:
                # An accepted run with the folder still on disk is not a clean
                # removal.
                self.say(
                    "Removed from umo; kept on disk as unmanaged: "
                    + ", ".join(survived)
                )

    def _after_custom_update(self, full_walk=True, before=None):
        """umo finished: rescan custom/ and rebuild the model.

        Update targets the signature cache (brief 86): the scan worker
        re-queries the invalidated index, diffs it against the pre-command
        snapshot and drops only the touched mods' entries. An absent/empty
        snapshot cannot target and resets the whole cache. Remove keeps the
        cache: only whole folders disappear, and the incremental walk prunes
        them alone.
        """
        self.index_scope = "custom"
        self._packs_loaded = False
        self._custom_result_pending = True
        self.invalidate_caches()
        cl = self.custom_lists
        if cl is not None and full_walk:
            # Update custom mods rewrote the modlist: the persisted index
            # lives exactly until now (owner 12-16). The Remove path
            # (full_walk=False) already re-queried fresh in its job.
            umo_mods.invalidate("custom")
            self._custom_update_before = before if before is not None else {}
        self._run_custom_scan()

    def _target_custom_invalidation(self, before):
        """Drop only the scan entries umo touched (brief 86), scan-worker side.

        Force re-query the index invalidated on Accept and diff by_dir against
        the pre-command snapshot. An empty snapshot or a failed re-query cannot
        target: fall back to the whole-cache reset instead of trusting a
        partial diff. Untouched mods keep their fingerprint and ride the
        depth-1 check in the walk; manual custom/ mods outside the index do too.
        """
        cl = self.custom_lists
        if cl is None:
            return
        if not before:
            custom_scan.reset_cache(cl)
            return
        try:
            index = self.umo_query(self.tools.get("umo"), "custom", force=True)
        except RuntimeError:
            custom_scan.reset_cache(cl)
            return
        dirs = umo_mods.changed_dirs(before, index.get("by_dir") or {})
        custom_scan.drop_entries(cl, {"custom/umo/" + d for d in dirs})

    def _offer_custom_update(self, outcome=None):
        """The walk found no custom mods: offer the umo update, not blank tabs."""
        kind, detail = outcome or ("empty", ())
        dlg = NoCustomModsDialog(self, kind, detail)
        answer = dlg.run()
        dlg.destroy()
        # Any answer spends the one automatic offer. Written here, not on
        # show: a crash before the answer must not burn the only chance.
        self.settings["custom_offer_answered"] = True
        self.settings.save()
        if answer == Gtk.ResponseType.OK:
            self.scan_custom_mods()
        return False

    def _show_custom_result(self, outcome):
        """Explicit Update finished empty: report the reason, never re-offer."""
        kind, detail = outcome
        dlg = NoCustomModsDialog(self, kind, detail, offer=False)
        dlg.run()
        dlg.destroy()
        return False
