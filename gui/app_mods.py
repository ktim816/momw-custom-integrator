"""App mods mixin: the custom scan, model builds and the mods-ready path."""
import queue
import threading

import gi

from gi.repository import GLib

from momw_integrator import custom_scan
from momw_integrator import discovery
from momw_integrator import model
from momw_integrator import pack_store
from momw_integrator import pipeline
from momw_integrator import replacements
from momw_integrator import umo_mods
from momw_integrator.blacklist import scan_plugin_homes
from momw_integrator.custom_scan import scan_incremental
from momw_integrator.customizations import collect_removes
from momw_integrator.customizations import load_replace_map
from momw_integrator.customizations import read_toml
from momw_integrator.openmw_cfg import read_cfg


class AppMods:
    def _auto_custom_scan(self):
        """One custom walk per session, after step 3 settles for the first time."""
        if self._custom_auto_scanned:
            return False
        if self.is_busy() or not self.mods_dir:
            return False
        self._custom_auto_scanned = True
        self._run_custom_scan()
        return False

    def ensure_mods(self):
        """Step 3 is the only place openmw.cfg and the TOML are read."""
        if self._mods_loaded or self._loading:
            return
        if not self.settings.ready():
            self.say("Set the config paths on step 1 first.")
            return
        # The loader rides the SAME event as the read (brief 35), never map/expose.
        self._mods_gen += 1
        gen = self._mods_gen
        self.screens["mods"].show_loading()
        self._loading = True
        self._gate_nav(False)
        self.busy(True)
        self._set_progress(0.10, "Reading openmw.cfg")
        cfg_path = self.settings["openmw_cfg"]
        pack = self.current_list()

        def runner():
            data, error = None, ""
            try:
                cfg_data, cfg_content = read_cfg(cfg_path)
                GLib.idle_add(self._set_progress, 0.45, "Reading customizations")
                doc, err = read_toml()
                rd, rc, _rg, _rf = collect_removes(doc, pack)
                replaces = load_replace_map(pack)
                pairs = replacements.pairs_from_doc(doc, pack)
                _root, _snap, base_paths, _bc = self._base_paths_for(
                    pack, cfg_data, cfg_content
                )
                scan_plugin_homes(
                    base_paths,
                    pack,
                    progress=lambda i, t: GLib.idle_add(
                        self._set_progress,
                        0.5 + 0.4 * i / max(1, t),
                        "Locating base plugins",
                    ),
                    root=self.mods_dir,
                )
                # Warm the mod-name index off the UI thread (owner 12-14):
                # the overlay in load() reads the session cache only, so a
                # cold query extends the loading spinner, never a freeze.
                binary = self.tools.get("umo")
                for name in (pack, "custom"):
                    if not name:
                        continue
                    try:
                        umo_mods.query(binary, name)
                    except RuntimeError:
                        pass
                data = {
                    "cfg_data": cfg_data,
                    "cfg_content": cfg_content,
                    "remove_data": rd,
                    "remove_content": rc,
                    "replaces": replaces,
                    "replace_pairs": pairs,
                    "toml_error": err,
                    "scan_pack": pack,
                }
            except Exception as exc:
                error = str(exc)
            finally:
                # Any outcome clears the loader, including a parse crash.
                if error:
                    GLib.idle_add(self._mods_failed, gen, error)
                else:
                    GLib.idle_add(self._mods_ready, gen, data)

        threading.Thread(target=runner, daemon=True).start()

    def _release_stale_mods(self):
        """A revoked read finished: release its busy hold, never fill step 3.

        The user left the step or changed pack/site mid-read. If they are back on
        step 3, start a fresh read for the current context instead of stranding
        the loader (brief 35).
        """
        self._loading = False
        self._gate_nav(True)
        self.busy(False)
        if self.stack.get_visible_child_name() == "mods" and not self._mods_loaded:
            self.ensure_mods()

    def _mods_ready(self, gen, data):
        if gen != self._mods_gen:
            self._release_stale_mods()
            return False
        self.cfg_data = data["cfg_data"]
        self._cfg_content = data["cfg_content"]
        self._remove_data = data["remove_data"]
        self._remove_content = data["remove_content"]
        self.replace_map = data["replaces"]
        self.replace_pairs = data["replace_pairs"]
        self.invalidate_caches()
        self.settings["configured_packs"] = discovery.configured_packs(
            self.packs, self.cfg_data, self.mods_dir, self.current_list(),
            self.settings.data.get("configured_packs") or [],
        )
        self.settings.save()
        pack_store.prune(self.mods_dir, self.current_list())
        self._loading = False
        self._mods_loaded = True
        self._gate_nav(True)
        self.busy(False)
        self.index_scope = (
            "full" if data.get("scan_pack") == self.current_list() else "custom"
        )
        self.screens["mods"].show_ready()
        self._build_model()
        status = self.session.sync_status()
        if self.model and not self.model.get("base_paths") and not status.in_sync:
            self.say(
                "Base data skipped: openmw.cfg describes %s, not %s."
                % (status.cfg_pack or "another pack", status.selected)
            )
        if self._packs_loaded:
            self.screens["packs"].populate(self.packs)
        if data["toml_error"]:
            self._finish_progress("TOML parse problem: " + data["toml_error"])
        else:
            self._finish_progress(
                "Loaded %d data paths, %d content entries."
                % (len(self.cfg_data), len(self._cfg_content))
            )
        GLib.idle_add(self._settle_migration)
        return False

    def _mods_failed(self, gen, message):
        if gen != self._mods_gen:
            self._release_stale_mods()
            return False
        self._loading = False
        self._gate_nav(True)
        self.busy(False)
        self.screens["mods"].show_failed(message)
        self._finish_progress("Could not read configuration: " + message)
        after = getattr(self, "_after_migration", None)
        self._after_migration = None
        if callable(after):
            GLib.idle_add(after)
        return False

    def invalidate_mods(self):
        """Force step 3 to re-read files on the next visit."""
        self._mods_loaded = False
        self._mods_gen += 1
        self.invalidate_caches()

    def _base_paths_for(self, name, cfg_data, cfg_content):
        return model.base_paths_for(
            self.packs, self.mods_dir, name, cfg_data, cfg_content
        )

    def _build_model(self, only=None):
        name = self.current_list()
        if not name:
            return
        self.root_dir, self.replace_index, self.model = model.build_model(
            name, self.packs, self.mods_dir, self.settings.data,
            self.cfg_data, self._cfg_content, self._remove_data, self._remove_content,
            getattr(self, "replace_pairs", []), self.custom_lists,
            self.model, self.pending_edits(),
        )
        self._label_moved()
        self._sync_actions()
        if only == "base_paths" and getattr(self, "index_scope", "custom") == "full":
            self.screens["mods"].load()
        else:
            self.screens["mods"].load(only=only)
        self.screens["mods"].refresh_pending()

    def _label_moved(self):
        """MOVED labels from the generator's own NearEnd set and order logic."""
        m = self.model
        if not m:
            return
        moved_data, moved_plugins = {}, {}
        if m["base_paths"] or m["base_content"]:
            try:
                moved_data, moved_plugins = pipeline.moved_base_entries(
                    m["name"], m["base_paths"], m["base_content"],
                    m["base_plugins"],
                    [p for p in m["custom_paths"]
                     if p not in m["custom_off_paths"]],
                    [n for n in m["custom_plugins"]
                     if n not in m["custom_off_plugins"]],
                )
            except (OSError, ValueError):
                # Missing rules/state leave the labels unknown, never a verdict.
                pass
        m["moved_data"] = moved_data
        m["moved_plugins"] = moved_plugins

    def reload_mods(self, quiet=False):
        self.invalidate_mods()
        if self.stack.get_visible_child_name() == "mods":
            self.ensure_mods()
        elif not quiet:
            self.say("Lists will be re-read on the next visit to step 3.")
    # ---------- indexing ----------

    def custom_summary(self):
        return custom_scan.custom_summary(self.custom_lists)

    def _require_mods_dir(self):
        """False (with a message) when a job is running or step 1 is unset."""
        if self.is_busy():
            self.say("Busy - wait for the current task to finish.")
            return False
        if not self.mods_dir:
            self.say("Set the mods folder on step 1 first.")
            return False
        return True

    def _run_custom_scan(self):
        """Incremental walk: only mod folders whose signature changed."""
        if not self._require_mods_dir():
            return
        self._scanning = True
        self.index_scope = "custom"
        self._gate_nav(False)
        self.busy(True)
        self._set_progress(0.0, "Checking custom mod folders")
        cache = self.custom_lists.cache

        def work():
            try:
                result = scan_incremental(
                    self.mods_dir, cache, lambda i, t: self._scan_q.put(("p", (i, t)))
                )
            except Exception as exc:
                # A dead worker would leave the app busy forever; the failure
                # must reach the dialog, not stay in the log.
                self._scan_q.put(("custom_error", str(exc)))
                return
            self._scan_q.put(("custom", result))

        threading.Thread(target=work, daemon=True).start()
        if self._scan_poll is None:
            self._scan_poll = GLib.timeout_add(120, self._scan_drain)

    def _scan_drain(self):
        done = False
        payload = None
        kind_done = ""
        try:
            while True:
                kind, data = self._scan_q.get_nowait()
                if kind == "p":
                    i, t = data
                    self._set_progress(
                        i / max(1, t), "Checking custom mods %d/%d" % (i, t)
                    )
                else:
                    kind_done, payload = kind, data
                    done = True
        except queue.Empty:
            pass
        if not done:
            return True
        assert payload is not None
        self._scan_poll = None
        self._scanning = False
        self._gate_nav(True)
        self.busy(False)
        self.invalidate_caches()
        explicit = getattr(self, "_goto_mods_after_scan", False)
        if explicit:
            self._goto_mods_after_scan = False
        if kind_done == "custom":
            merged, note = custom_scan.apply_scan(
                self.custom_lists, payload, self.model, self.current_list()
            )
            # Rebuild before follow: reachability must be judged against the
            # fresh path lists, not the pre-scan model whose custom_paths still
            # miss every scanned folder on a cold cache.
            self._build_model()
            if merged:
                # Base homes only arrive now; bring their plugins along at once.
                self.follow_path_blocks("remove_data", False, patch=False)
                self.screens["mods"].refresh_pending()
            self.screens["packs"].set_index_status(self.custom_summary())
            screen = self.screens["mods"]
            fresh_n = len(getattr(screen, "fresh_paths", ()) or ())
            fresh_p = len(getattr(screen, "fresh_plugins", ()) or ())
            if fresh_n or fresh_p:
                note += " New: %d path(s), %d plugin(s)." % (fresh_n, fresh_p)
            self._finish_progress(note)
            if getattr(self, "_adapt_after_scan", False):
                self._adapt_after_scan = False
                # A removal changes custom content, not the base fingerprint
                # the anti-nag guard watches, so lift the silence explicitly.
                self._migration_silence = False
                self.maybe_offer_migration()
            elif getattr(self, "_migration_deferred", False):
                # The cold-cache offer waited for this scan; re-validate now
                # that the custom side of the plugin index is known.
                self._migration_deferred = False
                self.maybe_offer_migration()
        else:
            self._finish_progress("Custom scan failed: " + payload)
        if explicit:
            self.goto("mods")
        outcome = self._custom_scan_outcome(kind_done, payload)
        if outcome is not None:
            if explicit:
                GLib.idle_add(self._show_custom_result, outcome)
            elif not self.settings["custom_offer_answered"]:
                GLib.idle_add(self._offer_custom_update, outcome)
        return False

    def _custom_scan_outcome(self, kind_done, payload):
        """Three-case empty-state classification (brief 14); None = nothing to report."""
        if kind_done == "custom_error":
            return ("error", (payload,))
        if self.custom_index_ready():
            return None
        missing, errors = custom_scan.roots_status(self.mods_dir)
        if errors:
            return ("error", tuple(errors))
        if missing:
            return ("missing", tuple(missing))
        return ("empty", ())
