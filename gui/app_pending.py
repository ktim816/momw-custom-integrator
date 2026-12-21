"""App pending mixin: staged edits, follow blocks and commit/reject."""
from pathlib import Path

from gui.app_status import BUSY_MSG
from momw_integrator import pending_rules
from momw_integrator import relocation
from momw_integrator import replacements
from momw_integrator.text import plural
from momw_integrator.pending import PendingEdits
from momw_integrator.toml_edit import set_removes


class AppPending:
    def custom_enabled(self, is_path, value):
        return pending_rules.custom_enabled(
            self.model, self.custom_lists, is_path, value
        )

    def pending_edits(self):
        name = self.current_list()
        if getattr(self, "_pending", None) is None or self._pending.pack != name:
            from momw_integrator import plugin_follow as _follow
            _follow.set_active_list(name)
            self.custom_lists.set_active_pack(name)
            self._pending = PendingEdits(name)
        return self._pending

    def _refresh_effective(self):
        # Guard stays here: pending_edits() scopes the follow registries.
        if not self.model:
            return
        pending_rules.refresh_effective(self.model, self.pending_edits())

    def _rel_key(self, path):
        return pending_rules.rel_key(path, self.root_dir)

    def _expand_for_enable(self, values, disk):
        return pending_rules.expand_for_enable(
            values, disk, self.model["base_paths"] if self.model else [], self.root_dir
        )

    def _collapse_for_disable(self, values, pending):
        return pending_rules.collapse_for_disable(
            values, pending, self.model["base_paths"] if self.model else [], self.root_dir
        )

    def set_pending(self, kind, values, enable):
        """Stage edits, then patch only the affected rows. No tree rebuild."""
        if self.is_busy():
            self.say(BUSY_MSG)
            return
        m = self.model
        if not m:
            return
        pending = self.pending_edits()
        if kind == "remove_data":
            disabled_now = m["disk_remove_data"]
        elif kind == "remove_content":
            disabled_now = m["disk_remove_content"]
        elif kind == "custom_paths":
            disabled_now = m["disk_off_paths"]
        else:
            disabled_now = m["disk_off_plugins"]

        expanded = []
        if kind == "remove_data":
            if enable:
                # Effective list, not the disk one: after the first expansion the
                # ancestor is already lifted in Pending, so later clicks must see
                # the explicit per-child entries.
                rules, siblings = self._expand_for_enable(values, m["remove_data"])
                if rules:
                    pending.set_many("remove_data", rules, True, disabled_now)
                    if siblings:
                        pending.set_many("remove_data", siblings, False, disabled_now)
                    expanded = rules + siblings
            else:
                cancelled, covered = self._collapse_for_disable(values, pending)
                if cancelled:
                    expanded = cancelled + covered
                    gone = set(covered)
                    values = [v for v in values if self._rel_key(v) not in gone]

        pending.set_many(kind, values, enable, disabled_now)
        self._refresh_effective()
        screen = self.screens["mods"]
        screen.patch_pending(kind, list(values) + expanded)

        if kind in ("remove_content", "custom_plugins") and enable:
            self.refuse_follow(values, kind)

        followed = self.follow_path_blocks(
            kind,
            enable,
            paths_changed=values if kind in ("custom_paths", "remove_data") else None,
        )
        screen.refresh_pending()
        note = "Staged changes: %d" % pending.count()
        if followed:
            note += " (%s followed the path)" % plural(followed, "plugin")
        self.say(note)

    def refuse_follow(self, values, kind=None):
        from momw_integrator import plugin_follow as follow

        return follow.refuse_follow(values, kind)

    def follow_path_blocks(self, kind, enable, patch=True, paths_changed=None):
        if kind not in ("custom_paths", "remove_data"):
            return 0
        m = self.model
        if not m:
            return 0
        if not (m.get("plugin_homes") or {}):
            return 0
        from momw_integrator import plugin_follow as follow

        count, touched = follow.follow_path_blocks(
            m, self.pending_edits(), enable, paths_changed
        )
        if touched:
            self._refresh_effective()
            if patch:
                screen = self.screens["mods"]
                for pk, names in touched.items():
                    screen.patch_pending(pk, names)
        return count

    def drop_pending_entries(self, items):
        """Forget specific staged edits, then restore the affected rows.

        items: [(kind, action, value)]. Files on disk are never touched.
        """
        if self.is_busy():
            self.say(BUSY_MSG)
            return
        # Dropping an automatic block is a refusal, not a manual rule: keep it
        # refused across rebuilds until the folder itself is toggled again.
        refused = {}
        for kind, action, value in items:
            if kind in ("remove_content", "custom_plugins") and action == "add":
                refused.setdefault(kind, []).append(value)
        for kind, values in refused.items():
            self.refuse_follow(values, kind)
        pending = self.pending_edits()
        if not items:
            return
        removed = pending.drop_entries(items)
        if not removed:
            self.say("That staged change is already gone.")
            return
        self._refresh_effective()
        screen = self.screens["mods"]
        grouped = {}
        for kind, _action, value in items:
            grouped.setdefault(kind, []).append(value)
        for kind, values in grouped.items():
            screen.patch_pending(kind, values)
        screen.refresh_pending()
        self.say("Staged changes: %d" % pending.count())

    def commit_pending(self):
        if not self._require_baseline("Apply"):
            return
        pending = self.pending_edits()
        if pending.is_empty():
            self.say("No staged changes.")
            return
        m = self.model
        if not m:
            return
        count = pending.count()
        data = pending.effective("remove_data", m["disk_remove_data"])
        content = pending.effective("remove_content", m["disk_remove_content"])
        off_paths = pending.effective("custom_paths", m["disk_off_paths"])
        off_plugins = pending.effective("custom_plugins", m["disk_off_plugins"])
        toml_path = self.settings["customizations"]
        cl = self.custom_lists
        # Brief 85: the relocation emitter syncs the whole effective generated
        # set (staged marks included); a wider substring hit blocks the write.
        marks, off = relocation.effective_marks_off(self.settings, pending)
        relo = relocation.relocation_names(
            m["base_content"], marks, off, content)
        gen_staged = bool(pending.edits["generated"]["add"]
                          or pending.edits["generated"]["drop"])
        hits = relocation.wider_hits(
            relo, self._relocation_content(m, toml_path))
        if hits:
            name, other = hits[0]
            self.say(
                "Cannot apply: relocation removeContent %r would also remove "
                "%r (substring match)." % (name, other))
            return

        def work():
            set_removes(toml_path, data, content, m["name"], relocate=relo)
            self.persist_generated_stage()
            cl.set_active_pack(m["name"])
            cl.off[True] = set(off_paths)
            cl.off[False] = set(off_plugins)
            cl.flush()
            pending.clear()
            return count

        def done(n):
            self.invalidate_caches()
            if gen_staged:
                from momw_integrator import freshness

                freshness.tracker().reopen(m["name"])
            self.reload_mods(quiet=True)
            self.say("Applied " + plural(n, "change") + ".")

        self.run_task("Applying staged changes", work, done)

    def persist_generated_stage(self):
        """Apply staged GENERATED toggles to settings and clear the stage.

        Both Apply paths call this after the TOML write: the relocation bytes
        were generated from the staged membership, so settings must land on
        the same effective set (brief 85).
        """
        pending = self.pending_edits()
        block = pending.edits["generated"]
        for name in block["add"]:
            self.settings.set_generated(name, True)
        for name in block["drop"]:
            self.settings.set_generated(name, False)
        block["add"] = []
        block["drop"] = []
        pending.flush()

    def _relocation_content(self, m, toml_path):
        """Content lines present when removals run: base plus insert plugins."""
        from momw_integrator import preflight
        from momw_integrator.customizations import read_toml

        p = Path(toml_path)
        text = p.read_text("utf-8") if p.is_file() else ""
        doc, _err = read_toml(text)
        inserts = preflight.content_inserts(doc, m["name"])
        return list(m["base_content"]) + [
            n for items in inserts.values() for n in items
        ]

    def reject_pending(self):
        pending = self.pending_edits()
        if pending.is_empty():
            self.say("No staged changes.")
            return
        count = pending.count()

        def work():
            pending.clear()
            return count

        def done(n):
            self.reload_mods(quiet=True)
            self.say("Rejected " + plural(n, "staged change") + ".")

        self.run_task("Rejecting staged changes", work, done)

    def replacement_for(self, path):
        """Base paths only. A custom entry is never a replacement source."""
        return replacements.match_base(
            path, self.root_dir, getattr(self, "replace_index", [])
        )

    def replacement_for_plugin(self, name):
        return replacements.match_base(name, "", getattr(self, "replace_index", []))
