"""Step 2 - pack cards. Install / Update open the umo flag dialog with Run."""


from gi.repository import Gdk, GLib, Gtk

from gui.widgets import (
    bold,
    button,
    dim,
    ensure_card_style,
    frame,
    hbox,
    nav_pair,
    spacer,
    step_tip,
    vbox,
)
from momw_integrator import discovery, momw_api

REBUILD_TIP = (
    "With the flags you choose: capture the clean pack order using "
    "--no-customizations. openmw.cfg is left without customizations; Rebuild "
    "Config on step 3 reapplies momw-customizations.toml. Afterwards Next "
    "returns."
)
SYNC_SUFFIX = (
    " The selection is out of sync with openmw.cfg - this rebuild also "
    "unblocks Apply, Adapt and Sort."
)


class RemoveDialog(Gtk.Dialog):
    TRASH = 1
    DELETE = 2

    def __init__(self, app, pack, root):
        super().__init__(title="Remove " + pack, transient_for=app.win, modal=True)
        self.set_default_size(500, 260)
        cancel = self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        cancel.set_tooltip_text("Leave the pack folder untouched")
        trash = self.add_button("Move to Trash", self.TRASH)
        trash.get_style_context().add_class("suggested-action")
        trash.set_tooltip_text("Reversible: the folder goes to the desktop trash")
        delete = self.add_button("Delete Permanently", self.DELETE)
        delete.get_style_context().add_class("destructive-action")
        delete.set_tooltip_text("Irreversible: type the pack name to unlock")
        delete.set_sensitive(False)

        area = self.get_content_area()
        area.set_spacing(10)
        area.set_border_width(16)
        area.pack_start(bold("Remove mod pack folder"), False, False, 0)
        area.pack_start(dim(root, wrap=True), False, False, 0)
        area.pack_start(
            dim("Trash is reversible; permanent delete is not."), False, False, 0
        )
        area.pack_start(
            bold("Type the pack name to enable permanent delete"), False, False, 0
        )
        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text(pack)
        self.entry.connect(
            "changed",
            lambda *_: delete.set_sensitive(self.entry.get_text().strip() == pack),
        )
        area.pack_start(self.entry, False, False, 0)
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()


class PacksScreen(Gtk.Box):
    def __init__(self, app):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app = app
        self.set_halign(Gtk.Align.FILL)
        self.set_valign(Gtk.Align.FILL)
        self.set_border_width(16)
        self.rows_by_name = {}
        self.installed = {}
        self.selected = ""
        self._updating = False
        self._nav_enabled = True
        # Shared list version indicator beside each Update button.
        self._badges = []
        self._version_info = None
        self._version_busy = False

        body = vbox(spacing=10)
        body.pack_start(bold("Choose Mod Pack"), False, False, 0)
        body.pack_start(
            dim(
                "Click a card to select an installed pack. Install and Update open the umo "
                "flags window, where Run starts the command in your own terminal."
            ),
            False,
            False,
            0,
        )
        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.set_activate_on_single_click(True)
        self.listbox.connect("row-selected", self._row_selected)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_vexpand(True)
        sw.add(self.listbox)
        body.pack_start(sw, True, True, 0)

        self.index_info = dim("")
        body.pack_start(self.index_info, False, False, 0)
        body.pack_start(Gtk.Separator(), False, False, 0)

        nav = hbox()
        self.nav_row = nav
        self.scan_btn = button(
            "Update custom mods",
            lambda *_: app.scan_custom_mods(),
            tip="Review umo flags for the custom list, then Run. Afterwards "
            "custom/umo is walked again and newly appeared mods are grouped as New.",
        )
        nav.pack_start(self.scan_btn, False, False, 0)
        # Created here, but the app header owns it; see pack_check_fallback.
        self.check_btn = button(
            "Check for updates",
            lambda *_: app.refresh_catalog_now(),
            tip="Fetch list names, descriptions, mod counts and the shared list "
            "version from Modding-OpenMW.com now, ignoring the cache",
        )
        nav.pack_start(spacer(), True, True, 0)
        self.prev_btn = button(
            "Previous", lambda *_: app.goto("paths"), tip=step_tip(0)
        )
        self.next_btn = button(
            "Next",
            lambda *_: app.goto("mods"),
            tip=step_tip(2),
            style="suggested-action",
        )
        nav.pack_start(nav_pair(self.prev_btn, self.next_btn), False, False, 0)
        body.pack_start(nav, False, False, 0)
        self.pack_start(frame("Mod Packs", body), True, True, 0)

    def pack_check_fallback(self):
        """Only used when the window has no HeaderBar to host the button."""
        if self.check_btn.get_parent() is None:
            self.nav_row.pack_start(self.check_btn, False, False, 0)
            self.nav_row.reorder_child(self.check_btn, 2)
            self.check_btn.show()

    def _title_markup(self, ml, hover):
        """Title stays a title at rest; hovering underlines it as a link."""
        name = GLib.markup_escape_text(ml.title)
        count = GLib.markup_escape_text(" (%d mods)" % ml.mods if ml.mods else "")
        return '<span size="large" weight="bold"%s>%s</span><span>%s</span>' % (
            ' underline="single"' if hover else "",
            name,
            count,
        )

    def _title_link(self, ml):
        """Clickable pack title opening its page on Modding-OpenMW.com.

        An input-only EventBox is used rather than a markup <a>: a label link
        would open the URI itself and the box would open it a second time. The
        box owns an input-only window, so the pointer cursor stays scoped to the
        title instead of leaking over the whole card.
        """
        from momw_integrator import momw_api

        url = momw_api.list_url(ml.name)
        label = Gtk.Label(xalign=0.0)
        label.set_markup(self._title_markup(ml, False))
        label.set_tooltip_text(url)
        box = Gtk.EventBox()
        box.set_visible_window(False)
        box.add_events(
            Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
            | Gdk.EventMask.BUTTON_PRESS_MASK
        )
        box.add(label)

        def pointer(name):
            window = box.get_window()
            if window is None:
                return
            try:
                cursor = (
                    Gdk.Cursor.new_from_name(box.get_display(), name) if name else None
                )
                window.set_cursor(cursor)
            except (TypeError, AttributeError):
                pass

        def enter(*_):
            label.set_markup(self._title_markup(ml, True))
            pointer("pointer")
            return False

        def leave(*_):
            label.set_markup(self._title_markup(ml, False))
            pointer(None)
            return False

        def click(_widget, event):
            if event.button != 1:
                return False
            try:
                Gtk.show_uri_on_window(self.app.win, url, event.time)
            except Exception:
                from gi.repository import Gio

                try:
                    Gio.AppInfo.launch_default_for_uri(url, None)
                except Exception:
                    self.app.say("Could not open " + url)
            return True

        box.connect("enter-notify-event", enter)
        box.connect("leave-notify-event", leave)
        box.connect("button-press-event", click)
        return box

    # ---------- shared list version indicator ----------
    def _update_badge(self):
        """Warning chip beside Update when a newer shared list version exists."""
        label = Gtk.Label(xalign=0.0)
        label.set_no_show_all(True)
        label.hide()
        self._badges.append(label)
        self._apply_badge(label)
        self._kick_version_check()
        return label

    def _kick_version_check(self):
        """Cache only. The network read belongs to Check for updates."""
        from momw_integrator import momw_api

        try:
            self._version_info = momw_api.update_status(cached_only=True) or {}
        except Exception:
            self._version_info = {}
        for label in getattr(self, "_badges", []):
            self._apply_badge(label)

    def _ensure_loader(self):
        """Move the whole screen into a Stack: content page and loading page.

        A Stack renders only its visible child, so a later show_all() from goto()
        cannot reveal the content while loading - which is exactly what happened
        with a plain hidden box. Nothing of the screen stays on show: heading,
        hint, cards, index line, separator and the nav row all live on the
        content page.
        """
        if getattr(self, "_loader_stack", None) is not None:
            return self._loader_stack
        children = self.get_children()
        if not children:
            return None
        content = children[0]
        stack = Gtk.Stack()
        stack.set_hexpand(True)
        stack.set_vexpand(True)
        stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.remove(content)
        stack.add_named(content, "content")

        box = vbox(spacing=12)
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.CENTER)
        spin = Gtk.Spinner()
        spin.set_size_request(36, 36)
        spin.set_halign(Gtk.Align.CENTER)
        box.pack_start(spin, False, False, 0)
        note = dim("", wrap=True)
        note.set_halign(Gtk.Align.CENTER)
        box.pack_start(note, False, False, 0)
        stack.add_named(box, "loading")

        self.pack_start(stack, True, True, 0)
        stack.show_all()
        stack.set_visible_child_name("content")
        self._loader_stack = stack
        self._loader_spin = spin
        self._loader_note = note
        return stack

    def is_loading(self):
        stack = getattr(self, "_loader_stack", None)
        return bool(stack is not None and stack.get_visible_child_name() == "loading")

    def begin_load(self, text):
        stack = self._ensure_loader()
        if stack is None:
            return
        self._loader_note.set_text(text or "")
        self._loader_spin.show()
        stack.set_visible_child_name("loading")
        self._loader_spin.start()

    def update_load(self, text):
        if self.is_loading():
            self._loader_note.set_text(text or "")

    def end_load(self):
        stack = getattr(self, "_loader_stack", None)
        if stack is None:
            return
        self._loader_spin.stop()
        stack.set_visible_child_name("content")

    def fail_load(self, text):
        """Stay on the loading page with an explanation instead of empty cards."""
        stack = self._ensure_loader()
        if stack is None:
            return
        self._loader_spin.stop()
        self._loader_spin.hide()
        self._loader_note.set_text(text or "")
        stack.set_visible_child_name("loading")

    def _version_done(self, info):
        self._version_busy = False
        if info:
            self._version_info = info
        for badge in self._badges:
            self._apply_badge(badge)
        return False

    # ---------- catalog fetch state ----------
    def set_check_sensitive(self, enabled):
        """Derive the state instead of latching it.

        _gate_nav(True) from a scan or a model load re-enables every screen, so a
        one-shot disable was undone while the fetch was still running. The action
        stays locked as long as the catalog is busy, whatever else happens.
        """
        busy = bool(getattr(self.app, "_catalog_busy", False))
        allowed = bool(enabled) and not busy
        self.check_btn.set_sensitive(allowed)
        item = getattr(self, "check_item", None)
        if item is not None:
            item.set_sensitive(allowed)

    def set_nav_enabled(self, enabled):
        self._nav_enabled = enabled
        self.prev_btn.set_sensitive(enabled)
        self.scan_btn.set_sensitive(enabled)
        self.set_check_sensitive(enabled)
        self._update_nav()

    def begin_fetch(self, text):
        """Progress lives in the header; here only the action locks."""
        self.set_check_sensitive(False)

    def end_fetch(self):
        self.set_check_sensitive(self._nav_enabled)

    def _install_card_theme(self):
        """Hover and selection are painted by the card, never by the row.

        The row is stripped to a transparent, padding-free box so its hover fill
        cannot spill past the card outline. Card labels are re-asserted with the
        .pack-list prefix because the theme's row:selected label rule outranks a
        bare .pack-card selector - but that rule also reaches the labels inside
        buttons, and an explicit label colour beats inheritance from the button.
        Suggested and destructive actions therefore get their own rules, matching
        what Next uses outside the card. The version badge has no rule of its own:
        it inherits the card text colour.
        """
        if getattr(self, "_card_theme_done", False):
            return
        css = b"""
        .pack-list,
        .pack-list row {
            background-color: transparent;
            background-image: none;
        }
        .pack-list row,
        .pack-list row:hover,
        .pack-list row:selected,
        .pack-list row:focus,
        .pack-list row:active {
            background-color: transparent;
            background-image: none;
            box-shadow: none;
            border: none;
            outline: none;
            padding: 0;
        }
        .pack-card {
            background-color: transparent;
            background-image: none;
            border: 1px solid alpha(@theme_fg_color, 0.14);
            border-radius: 0;
            margin: 2px 0;
        }
        .pack-list row:hover .pack-card {
            background-color: alpha(@theme_fg_color, 0.06);
        }
        .pack-list row:selected .pack-card,
        .pack-card-selected {
            background-color: mix(@theme_selected_bg_color, @theme_base_color, 0.18);
            border-color: alpha(@theme_selected_bg_color, 0.65);
            box-shadow: inset 3px 0 0 0 @theme_selected_bg_color;
        }
        .pack-list row:selected:hover .pack-card {
            background-color: mix(@theme_selected_bg_color, @theme_base_color, 0.26);
        }
        .pack-list row .pack-card label {
            color: @theme_fg_color;
        }
        .pack-list row .pack-card .dim-label {
            color: alpha(@theme_fg_color, 0.62);
            opacity: 1;
        }
        .pack-list row .pack-card button.suggested-action label,
        .pack-list row .pack-card button.destructive-action label {
            color: @theme_selected_fg_color;
        }
        .pack-list row .pack-card button.suggested-action:disabled label,
        .pack-list row .pack-card button.destructive-action:disabled label {
            color: alpha(@theme_selected_fg_color, 0.55);
        }
        """
        provider = Gtk.CssProvider()
        provider.load_from_data(css)
        Gtk.StyleContext.add_provider_for_screen(
            self.get_screen(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )
        self._card_theme_done = True

    def _apply_badge(self, label):
        """Version chip beside Update when a newer shared list version exists.

        No colour of its own: the chip inherits the card's text colour from the
        stylesheet, so it stays neutral and readable on every theme and on a
        selected card alike. Bold alone carries the emphasis.
        """
        info = self._version_info or {}
        if not info.get("available"):
            label.hide()
            return
        version = info.get("remote") or ""
        label.get_style_context().remove_class("pack-badge")
        label.set_markup("<b>%s available</b>" % GLib.markup_escape_text(version))
        date = (info.get("date") or "")[:10]
        label.set_tooltip_text(
            "Mod lists were updated to %s%s. Run Update to bring this pack "
            "up to date." % (version, " on " + date if date else "")
        )
        label.show()

    def _rebuild_badge(self, name):
        """Persistent notice that an update landed and the CFG is now behind.

        A chip rather than a modal reminder: it stays until the rebuild happens,
        so nothing has to be remembered, and nothing is written behind the user's
        back. Colour is left to the card so it reads on every theme.
        """
        from momw_integrator import freshness

        label = Gtk.Label(xalign=0.0)
        tracker = freshness.tracker()
        delta = tracker.delta(name)
        added = len(delta["added"])
        removed = len(delta["removed"])
        # Refresh Config owes a rebuild with no tree delta; only the active
        # pack's card carries that chip, delta chips stay per-pack.
        owed = bool(tracker.pending().get(name)) and name == self.app.current_list()
        if not (added or removed or owed):
            label.hide()
            label.set_no_show_all(True)
            return label
        label.set_markup("<b>Rebuild needed</b>")
        if added or removed:
            parts = []
            if added:
                parts.append("%d new" % added)
            if removed:
                parts.append("%d removed" % removed)
            label.set_tooltip_text(
                "%s mod folder(s) changed since the last build. Run Rebuild Config on "
                "step 3 to apply them to openmw.cfg." % ", ".join(parts)
            )
        else:
            label.set_tooltip_text(
                "Refresh Config left openmw.cfg without customizations. Run "
                "Rebuild Config on step 3 to apply them."
            )
        label.set_no_show_all(True)
        label.show()
        return label

    def populate(self, packs):
        ensure_card_style(self)
        self._install_card_theme()
        self.listbox.get_style_context().add_class("pack-list")
        # Read the verdict before any card is built. _version_info starts as None,
        # so a card deciding on it would fall back to Update and only correct
        # itself on the next populate - which is why the button used to change
        # only after leaving step 2 and coming back. This is a cache-only read.
        try:
            self._version_info = momw_api.update_status(cached_only=True) or {}
        except Exception:
            self._version_info = self._version_info or {}
        self._updating = True
        for child in self.listbox.get_children():
            self.listbox.remove(child)
        self.rows_by_name.clear()
        self.installed.clear()
        self._badges = []
        active = self.app.settings["active_list"]
        self.selected = ""
        for ml in discovery.mru_order(packs, self.app.settings["last_built"]):
            self.installed[ml.name] = ml.installed
            row = Gtk.ListBoxRow()
            row.set_selectable(ml.installed)
            setattr(row, "ml_name", ml.name)
            card = Gtk.Frame()
            # The outline comes from CSS; a frame shadow would double it.
            card.set_shadow_type(Gtk.ShadowType.NONE)
            card.get_style_context().add_class("pack-card")
            card.add(self._card_body(ml))
            row.add(card)
            self.listbox.add(row)
            self.rows_by_name[ml.name] = (row, card)
        self.listbox.show_all()
        target = self.rows_by_name.get(active)
        if target and self.installed.get(active):
            self.listbox.select_row(target[0])
            self.selected = active
        else:
            self.listbox.select_row(None)
        self._updating = False
        self._restyle()
        self._update_nav()
        self._hook_next_mode()
        self._sync_next_mode()

    def _card_body(self, ml):
        inner = vbox(spacing=6)
        inner.set_border_width(12)
        head = hbox(spacing=8)
        head.pack_start(self._title_link(ml), False, False, 0)
        head.pack_start(spacer(), True, True, 0)
        if ml.installed:
            state = "Installed"
            if not self.app.pack_configured(ml.name):
                state += " - not configured"
        else:
            state = "Not installed"
        head.pack_start(dim(state), False, False, 0)
        inner.pack_start(head, False, False, 0)
        blurb = dim(ml.blurb, wrap=True, lines=2)
        blurb.set_tooltip_text(ml.blurb)
        inner.pack_start(blurb, False, False, 0)
        acts = hbox(spacing=6)
        # Clear separation between the description and the action row.
        acts.set_margin_top(20)
        if ml.installed:
            # Same source as the badge, so the two can never disagree. Unknown
            # remote means no check has run yet: offer Update rather than claim
            # the pack is current.
            info = self._version_info or {}
            known = bool(info.get("remote"))
            if known and not info.get("available"):
                done = dim("Up to date")
                done.set_tooltip_text(
                    "Installed list version %s matches the site. Check for updates "
                    "fetches it again and reopens Update if a newer one appears."
                    % (info.get("local") or "?")
                )
                acts.pack_start(done, False, False, 0)
            else:
                acts.pack_start(
                    button(
                        "Update",
                        lambda *_: self.app.update_pack(ml.name),
                        tip="Review umo flags, then Run",
                    ),
                    False,
                    False,
                    0,
                )
                acts.pack_start(self._update_badge(), False, False, 0)
            acts.pack_start(self._rebuild_badge(ml.name), False, False, 0)
            acts.pack_start(spacer(), True, True, 0)
            acts.pack_start(
                button(
                    "Remove",
                    lambda *_: self.app.remove_pack(ml.name),
                    style="destructive-action",
                    tip="Trash or delete the pack folder",
                ),
                False,
                False,
                0,
            )
        else:
            acts.pack_start(
                button(
                    "Download & Install",
                    lambda *_: self.app.install_pack(ml.name),
                    style="suggested-action",
                    tip="Download every archive with umo, extract it into the mods "
                    "folder, then review the flags and Run",
                ),
                False,
                False,
                0,
            )
            acts.pack_start(spacer(), True, True, 0)
        inner.pack_start(acts, False, False, 0)
        return inner

    def mark_updated(self, name):
        """Re-read the stamped version so the card reflects the finished update.

        _after_pack_job calls mark_installed(), which writes the version into the
        cache; the screen still holds the pre-update reading until it is fetched
        again, so the button would otherwise stay on Update until the next check.
        """
        from momw_integrator import momw_api

        try:
            self._version_info = momw_api.update_status(cached_only=True) or {}
        except Exception:
            pass
        if getattr(self.app, "packs", None):
            self.populate(self.app.packs)

    def set_version_info(self, info):
        """Fresh news from Check for updates; rebuild cards if the verdict flipped."""
        info = info or {}
        before = bool((self._version_info or {}).get("available"))
        self._version_info = info
        if bool(info.get("available")) != before and getattr(self.app, "packs", None):
            self.populate(self.app.packs)
            return
        for label in getattr(self, "_badges", []):
            self._apply_badge(label)

    def _hook_next_mode(self):
        """Follow selection and sensitivity without touching the existing handlers.

        The extra row-selected handler is connected after the screen's own, so it
        runs once the selection has already been recorded. notify::sensitive is
        used as the completion signal: nav is re-enabled at the end of every busy
        operation, which is exactly when the rebuild debt may have been cleared.
        no-show-all keeps a later window-wide show_all from showing both buttons.
        """
        if getattr(self, "_next_mode_hooked", False):
            return
        if self._ensure_rebuild_btn() is None:
            return
        self.next_btn.set_no_show_all(True)
        self.listbox.connect("row-selected", lambda *_: self._sync_next_mode())
        self.next_btn.connect("notify::sensitive", lambda *_: self._sync_next_mode())
        self._next_mode_hooked = True

    def _ensure_rebuild_btn(self):
        """Sibling of Next, shown in its place when a rebuild is owed.

        The action is the same call the flags modal drives; the baseline pass
        adds --no-customizations to the chosen flag set.
        """
        if getattr(self, "rebuild_btn", None) is not None:
            return self.rebuild_btn
        parent = self.next_btn.get_parent()
        if not isinstance(parent, Gtk.Box):
            return None
        btn = button(
            "Refresh Config",
            lambda *_: self.app.refresh_baseline(self.app.current_list()),
            tip=REBUILD_TIP,
            style="suggested-action",
        )
        btn.set_no_show_all(True)
        parent.pack_start(btn, False, False, 0)
        parent.reorder_child(btn, parent.get_children().index(self.next_btn) + 1)
        self.rebuild_btn = btn
        return btn

    def refresh_rebuild_state(self):
        """Public re-check, for the app to call after a disk change lands."""
        self._sync_next_mode()

    def _sync_next_mode(self):
        """Swap Next for Refresh Config while a rebuild is owed and untried.

        Only one of the two occupies the navigation slot. The swap is safe because
        launching the configurator marks the debt attempted whatever its outcome:
        Next comes back after a single run, including a failed one, which is when
        the sorter on step 3 is needed. Until that first run the button persists
        across restarts, so the obligation cannot be forgotten.
        """
        from momw_integrator import freshness

        btn = self._ensure_rebuild_btn()
        if btn is None:
            return
        name = self.selected
        session = self.app.session
        selectable = bool(name) and self.installed.get(name)
        owed = selectable and freshness.tracker().is_pending(name)
        unsynced = (
            selectable
            and name == session.active_list
            and not session.sync_status().in_sync
        )
        btn.set_sensitive(self.next_btn.get_sensitive())
        if owed or unsynced:
            btn.set_tooltip_text(REBUILD_TIP + (SYNC_SUFFIX if unsynced and not owed else ""))
            self.next_btn.hide()
            btn.show()
        else:
            btn.hide()
            self.next_btn.show()

    def _row_selected(self, _listbox, row):
        if self._updating:
            return
        name = getattr(row, "ml_name", "") if row is not None else ""
        self.selected = name if self.installed.get(name) else ""
        self._restyle()
        if self.selected:
            self.app.select_pack(self.selected)
        self._update_nav()

    def select(self, name):
        """Select a card programmatically, if it is installed."""
        entry = self.rows_by_name.get(name)
        if entry and self.installed.get(name):
            self.listbox.select_row(entry[0])

    def _restyle(self):
        for name, (_row, card) in self.rows_by_name.items():
            ctx = card.get_style_context()
            if name == self.selected:
                ctx.add_class("pack-card-selected")
            else:
                ctx.remove_class("pack-card-selected")

    def _update_nav(self):
        ok = bool(self.selected and self.installed.get(self.selected))
        self.next_btn.set_sensitive(self._nav_enabled and ok)
        self.next_btn.set_tooltip_text(
            step_tip(2) if ok else step_tip(2) + " - select an installed mod pack first"
        )

    def set_index_status(self, text):
        self.index_info.set_text(text)
