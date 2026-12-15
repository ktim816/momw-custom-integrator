"""App custom mixin: custom remove/update flows and their result offers."""
import os
import subprocess

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from gui.screens.mods_dialogs import NoCustomModsDialog

from momw_integrator import baseline as baseline_store
from momw_integrator import commands
from momw_integrator import custom_scan
from momw_integrator import sandbox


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
        if not self._confirm_umo(pack, "Update"):
            self.say("Update cancelled.")
            return
        self._extract_umo_async()
        self._run_terminal(
            "Update custom mods",
            self.umo_command("install", pack),
            self._after_custom_update,
            note="Runs umo install for the custom list. Afterwards custom/umo is "
            "walked again and newly appeared mods are grouped as New.",
        )

    def remove_custom_mods(self, targets):
        """Remove whole custom/umo mods through umo; disk deletion is opt-in.

        targets is [(mod name, absolute mod folder)]. The confirmation lists
        every target; consent runs one umo remove per mod through the same
        terminal path as Update custom mods. Only after the user Accepts the
        result does the explicit checkbox allow permanent deletion of the mod
        folder and its cached archive, under the guarded two-root plan.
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
        command = " && ".join(
            self.umo_command("remove", "custom", mod=name)
            for name, _path in targets
        )

        def refused():
            if delete_disk:
                self.say(
                    "umo result rejected - nothing was moved to the trash."
                )

        self._run_terminal(
            "Remove with umo",
            command,
            lambda: self._after_custom_remove(targets, delete_disk),
            note="Runs umo remove for each listed mod, then walks custom/umo "
            "again. openmw.cfg and momw-customizations.toml are left untouched; "
            "Rebuild Config is owed afterwards.",
            on_bad=refused,
        )

    def _after_custom_remove(self, targets, delete_disk=False):
        """umo remove accepted: optional guarded trash move, then rescan."""
        if not delete_disk:
            self._finish_custom_remove(targets, report_survivors=True)
            return
        approved, refused = commands.deletion_plan(
            targets, self.mods_dir, self.settings["momw_cache_dir"]
        )

        def work():
            results = []
            try:
                for _name, paths in approved:
                    for path in paths:
                        try:
                            results.append(self._delete_one(path))
                        except Exception as exc:
                            # EACCES and friends reach the user, not the log.
                            results.append((path, "failed", str(exc)))
            except Exception as exc:
                # Whatever happens, return a result so busy is released.
                results.append(("", "failed", str(exc)))
            return results

        def done(results):
            lines = [
                "%s: %s" % (path, status + (" (%s)" % reason if reason else ""))
                for path, status, reason in results
            ]
            lines += ["%s: refused (%s)" % (name, why) for name, why in refused]
            self._finish_custom_remove(targets, report_survivors=False)
            self.say("Moved to trash - " + "; ".join(lines))

        self.run_task("Moving mod folders to trash", work, done)

    def _delete_one(self, path):
        """Move one guarded path to the trash, reusing the pack-card builder."""
        if not os.path.exists(path):
            return path, "not found", ""
        command, _title = commands.remove_command(
            path, os.path.basename(path), "trash"
        )
        argv = sandbox.host_command(["bash", "-c", command])
        proc = subprocess.run(argv, capture_output=True, text=True)
        if proc.returncode != 0:
            return path, "failed", (
                proc.stderr.strip() or "exit code %d" % proc.returncode
            )
        if os.path.exists(path):
            return path, "failed", "still present after gio trash"
        return path, "trashed", ""

    def _finish_custom_remove(self, targets, report_survivors):
        """Rescan like Update custom mods and owe the rebuild debt."""
        # Removed mods can orphan their rules; offer Adapt once the rescan
        # rebuilds the model, not before the disk walk confirms the removal.
        self._adapt_after_scan = True
        self._after_custom_update()
        pack = self.current_list()
        if pack:
            from momw_integrator import freshness

            # Removing custom mods changed the disk: owe every site (brief 35).
            freshness.tracker().invalidate(pack)
            baseline_store.invalidate(pack)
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
                    "umo was accepted, but these folders are still on disk: "
                    + ", ".join(survived)
                )

    def _after_custom_update(self):
        """umo finished: drop the signature cache so every folder is walked again."""
        self.index_scope = "custom"
        self._packs_loaded = False
        self._goto_mods_after_scan = True
        self.invalidate_caches()
        cl = self.custom_lists
        if cl is not None:
            custom_scan.reset_cache(cl)
        self._run_custom_scan()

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
