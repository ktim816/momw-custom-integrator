"""Step 2 - pack cards. Install / Update open the umo flag dialog with Run."""


from gi.repository import Gdk, GLib, Gtk

from gui.netwatch import OFF_TIP
from gui.widgets import (
    SECTION_GAP,
    SEPARATOR_GAP_NONE,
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
from momw_integrator.theme import DIM_FG_ALPHA, DISABLED_LABEL_ALPHA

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
VERSION_DEBT_TIP = (
    "Run Update on the pack card first: the active source's "
    "(version, items) pair differs from the recorded one. The disk must "
    "match the source before Refresh Baseline or Rebuild Config."
)
VERSION_UNKNOWN_TIP = (
    "The active source's version pair is unknown - nothing valid is cached. "
    "Run Check for updates, then Update on the pack card."
)
CHECKING_VERSION_TIP = "Checking version..."
CHECK_TIP = (
    "Fetch list names, descriptions, mod counts and the shared list "
    "version from the MOMW GitLab repository now, ignoring the cache"
)
RETRY_TIP = "Fetch the list index from the MOMW GitLab repository again"


def source_name(app):
    """Display name of the active list source (the toggle owns the branch)."""
    return "Beta" if app.settings["use_beta_site"] else "Release"


def openmw_block_tip(app):
    return "The %s source requires a newer OpenMW - see the bar above." % source_name(app)


def openmw_pending_tip(app):
    return "Checking the OpenMW version required by the %s source..." % source_name(app)


def unknown_reason(app, pack):
    """GUI wording for an unknown verdict (the API stays a pure cache fn).

    A version/catalog job in flight reads "Checking version..." - the brief-29
    badge vocabulary, so card and nav agree; with no job and no cache it is a
    true unknown with the reason and the Check-for-updates retry. The block
    itself is unchanged: unknown holds the gate either way.
    """
    state = getattr(app, "_version_state", {}).get(pack) or {}
    if getattr(app, "_catalog_busy", False) or state.get("status") == "fetching":
        return CHECKING_VERSION_TIP
    return VERSION_UNKNOWN_TIP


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
        # Per-list version badge beside each Update button.
        self._badges = []
        # Per-card configured-state label, refreshed from the live cfg reading.
        self._state_labels = {}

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
        # Engine requirement bar (brief 24): the engine, not a list version.
        self.openmw_bar = Gtk.InfoBar()
        self.openmw_bar.set_no_show_all(True)
        self.openmw_bar_label = Gtk.Label(xalign=0.0)
        self.openmw_bar_label.set_line_wrap(True)
        self.openmw_bar.get_content_area().pack_start(
            self.openmw_bar_label, False, False, 0
        )
        self.openmw_check = self.openmw_bar.add_button("Check again", 1)
        self.openmw_check.set_tooltip_text(
            "Run openmw --version again after updating the engine"
        )
        # Flat: the message-type box is the ONE background painter; a gradient
        # button would add a second painted region inside the bar.
        self.openmw_check.get_style_context().add_class("flat")
        self._openmw_bar_no_anim()
        self.openmw_bar.connect("response", self._openmw_bar_response)
        body.pack_start(self.openmw_bar, False, False, 0)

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
        body.pack_start(Gtk.Separator(), False, False, SEPARATOR_GAP_NONE)

        nav = hbox()
        self.nav_row = nav
        self.scan_btn = button(
            "Update custom mods",
            lambda *_: app.scan_custom_mods(),
            tip="Review umo flags for the custom list, then Run. Afterwards "
            "custom/umo is walked again and newly appeared mods are grouped as New.",
        )
        nav.pack_start(self.scan_btn, False, False, 0)
        self.source_btn = button(
            self._source_label(),
            self._source_clicked,
            tip="Switch the source the catalog, umo and momw-configurator "
            "use: Release (master) or Beta (beta). Each click flips the "
            "source, applies immediately and reloads the cards.",
        )
        nav.pack_start(self.source_btn, False, False, 0)
        # Created here, but the app header owns it; see pack_check_fallback.
        self.check_btn = button(
            "Check for updates",
            lambda *_: app.refresh_catalog_now(),
            tip=CHECK_TIP,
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

    def _source_label(self):
        return "List Source: %s" % source_name(self.app)

    def _source_clicked(self, *_):
        """One click flips the source (owner 12-11: a plain cycling button,
        not a toggle — a pressed toggle read as stuck), persists it and
        reloads the cards."""
        self.app.settings["use_beta_site"] = not self.app.settings["use_beta_site"]
        self.app.settings.save()
        self.app.apply_site_switch()

    def refresh_source_btn(self):
        self.source_btn.set_label(self._source_label())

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
        """Clickable pack title opening its list page on the source site.

        An input-only EventBox is used rather than a markup <a>: a label link
        would open the URI itself and the box would open it a second time. The
        box owns an input-only window, so the pointer cursor stays scoped to the
        title instead of leaking over the whole card.
        """
        from momw_integrator import momw_api

        url = momw_api.list_url(ml.name)
        label = Gtk.Label(xalign=0.0)
        label.get_style_context().add_class("pack-title")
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

    # ---------- per-list version indicator ----------
    def _update_badge(self, pack):
        """Version chip beside Update for THIS list, under the pair rule."""
        label = Gtk.Label(xalign=0.0)
        label.get_style_context().add_class("pack-badge")
        label.set_no_show_all(True)
        label.hide()
        label._badge_pack = pack
        self._badges.append(label)
        self._apply_badge(label)
        return label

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
        retry = button(
            "Retry",
            lambda *_: self.app.refresh_catalog_now(),
            tip=RETRY_TIP,
        )
        retry.set_halign(Gtk.Align.CENTER)
        retry.set_no_show_all(True)
        retry.hide()
        box.pack_start(retry, False, False, 0)
        stack.add_named(box, "loading")

        self.pack_start(stack, True, True, 0)
        stack.show_all()
        stack.set_visible_child_name("content")
        self._loader_stack = stack
        self._loader_spin = spin
        self._loader_note = note
        self._loader_retry = retry
        return stack

    def is_loading(self):
        stack = getattr(self, "_loader_stack", None)
        return bool(stack is not None and stack.get_visible_child_name() == "loading")

    def begin_load(self, text):
        stack = self._ensure_loader()
        if stack is None:
            return
        self._loader_note.set_text(text or "")
        self._loader_retry.hide()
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
        self._loader_retry.hide()
        stack.set_visible_child_name("content")

    def fail_load(self, text):
        """Stay on the loading page with a reason and Retry, never empty cards."""
        stack = self._ensure_loader()
        if stack is None:
            return
        self._loader_spin.stop()
        self._loader_spin.hide()
        self._loader_note.set_text(text or "")
        self._loader_retry.show()
        stack.set_visible_child_name("loading")
        self._update_nav()

    def _version_done(self, info=None):
        for badge in self._badges:
            self._apply_badge(badge)
        # A landed pair flips the up-to-date verdict: re-gate the forward slot.
        self._update_nav()
        self._sync_next_mode()
        return False

    # ---------- catalog fetch state ----------
    def set_check_sensitive(self, enabled):
        """Derive the state instead of latching it.

        _gate_nav(True) from a scan or a model load re-enables every screen, so a
        one-shot disable was undone while the fetch was still running. The action
        stays locked as long as the catalog is busy, whatever else happens.
        A down network locks it too, with the reason in the tooltip.
        """
        busy = bool(getattr(self.app, "_catalog_busy", False))
        net = bool(getattr(self.app, "_net_available", True))
        allowed = bool(enabled) and not busy and net
        tip = CHECK_TIP if net else OFF_TIP
        self.check_btn.set_sensitive(allowed)
        self.check_btn.set_tooltip_text(tip)
        item = getattr(self, "check_item", None)
        if item is not None:
            item.set_sensitive(allowed)
            item.set_tooltip_text(tip)

    def set_network_enabled(self, enabled):
        self.set_check_sensitive(self._nav_enabled)
        retry = getattr(self, "_loader_retry", None)
        if retry is not None:
            retry.set_sensitive(enabled)
            retry.set_tooltip_text(RETRY_TIP if enabled else OFF_TIP)

    def set_nav_enabled(self, enabled):
        self._nav_enabled = enabled
        self.prev_btn.set_sensitive(enabled)
        self.scan_btn.set_sensitive(enabled)
        self.set_check_sensitive(enabled)
        # Busy allowlist (brief 36): Open Config Folder and About only read,
        # never mutate, so they stay usable while a job runs.
        for name in ("config_item", "about_item"):
            item = getattr(self, name, None)
            if item is not None:
                item.set_sensitive(True)
        self._update_nav()

    def begin_fetch(self, text):
        """Progress lives in the header; here only the action locks."""
        self.set_check_sensitive(False)

    def end_fetch(self):
        self.set_check_sensitive(self._nav_enabled)

    def _install_card_theme(self):
        """Hover and selection are painted by the card, never by the row.

        The row is stripped to a transparent, padding-free box so its hover fill
        cannot spill past the card outline. The theme's row:selected label rule
        outranks a bare .pack-card selector, so card text is re-asserted with the
        .pack-list prefix - but ONLY by class (title, dim, badge, button), never
        a general .pack-card label rule, which once reached the button labels and
        made Remove/Install dark. The version badge owns its colour: neutral on a
        selected card (the selection foreground), semantic warn otherwise.
        Suggested and destructive actions keep their own rules, matching Next.
        """
        if getattr(self, "_card_theme_done", False):
            return
        css = """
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
        .pack-list row .pack-card .pack-title {
            color: @theme_fg_color;
        }
        .pack-list row .pack-card .dim-label {
            color: alpha(@theme_fg_color, %s);
            opacity: 1;
        }
        .pack-list row .pack-card button label {
            color: @theme_fg_color;
        }
        .pack-list row .pack-card label.pack-badge {
            color: @theme_fg_color;
        }
        .pack-list row .pack-card label.pack-badge-warn {
            color: @warning_color;
        }
        .pack-list row:selected .pack-card label.pack-badge-warn {
            color: @theme_selected_fg_color;
        }
        .pack-list row .pack-card button.suggested-action label,
        .pack-list row .pack-card button.destructive-action label {
            color: @theme_selected_fg_color;
        }
        .pack-list row .pack-card button.suggested-action:disabled label,
        .pack-list row .pack-card button.destructive-action:disabled label {
            color: alpha(@theme_selected_fg_color, %s);
        }
        """
        provider = Gtk.CssProvider()
        provider.load_from_data(
            (css % (DIM_FG_ALPHA, DISABLED_LABEL_ALPHA)).encode("utf-8")
        )
        Gtk.StyleContext.add_provider_for_screen(
            self.get_screen(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )
        self._card_theme_done = True

    def _stale_note(self, pack):
        """Mark a valid cached pair whose latest fetch failed (owner rule)."""
        state = getattr(self.app, "_version_state", {}).get(pack) or {}
        if state.get("status") == "error":
            return " Stale cached pair: the last fetch failed (%s)." % (
                state.get("error") or "unknown error"
            )
        return ""

    def _version_failure(self, pack, info):
        """The real fetch/parse failure reason, or "" when nothing failed yet.

        "changelog not cached" is absence, not a verdict (brief 29): it only
        becomes a failure once a fetch attempt recorded an error for the pack.
        A cached body that does not parse is a failure on its own.
        """
        err = info.get("error") or ""
        if err and err != "changelog not cached":
            return err
        state = getattr(self.app, "_version_state", {}).get(pack) or {}
        if state.get("status") == "error":
            return state.get("error") or err or "version fetch failed"
        return ""

    def _apply_badge(self, label):
        """Version chip beside Update, ONE rule for both sites (brief 27).

        A complete remote pair different from the stamp draws the neutral bold
        chip, inheriting the card's text colour; an equal pair hides the chip.
        Three states for an unknown remote (brief 29): not requested yet and
        fetching are neutral slots, warn is reserved for a real fetch or parse
        failure with the reason in a tooltip. No mode branching.
        """
        pack = label._badge_pack
        info = momw_api.update_status(pack, cached_only=True)
        ctx = label.get_style_context()
        ctx.remove_class("pack-badge-warn")
        known = momw_api.pair_known(info)
        if not known:
            reason = self._version_failure(pack, info)
            if reason:
                ctx.add_class("pack-badge-warn")
                label.set_markup("<b>version unknown</b>")
                label.set_tooltip_text(reason)
            elif (getattr(self.app, "_version_state", {}).get(pack) or {}).get(
                "status"
            ) == "fetching":
                label.set_text("checking version...")
                label.set_tooltip_text(
                    "Fetching the changelog from the MOMW GitLab repository."
                )
            else:
                label.set_text("version not checked")
                label.set_tooltip_text(
                    "The changelog has not been requested yet. Check for "
                    "updates fetches versions for every installed pack."
                )
            label.show()
            return
        if not info.get("available"):
            label.hide()
            return
        version = info["remote"]
        label.set_markup("<b>%s available</b>" % GLib.markup_escape_text(version))
        date = (info.get("date") or "")[:10]
        label.set_tooltip_text(
            "This list was updated to %s%s. Run Update to bring this pack "
            "up to date." % (version, " on " + date if date else "")
            + self._stale_note(pack)
        )
        label.show()

    def populate(self, packs):
        ensure_card_style(self)
        self._install_card_theme()
        self.listbox.get_style_context().add_class("pack-list")
        self._updating = True
        for child in self.listbox.get_children():
            self.listbox.remove(child)
        self.rows_by_name.clear()
        self.installed.clear()
        self._badges = []
        self._state_labels = {}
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
        self.refresh_pack_states()

    def _state_text(self, ml):
        """Installed-state label from the same cfg reading as the footer.

        None (no reading yet) is a neutral unknown, never "not configured".
        """
        configured = self.app.pack_configured(ml.name)
        if configured is None:
            return "Installed - configuration unknown"
        if configured:
            return "Installed"
        return "Installed - not configured"

    def refresh_pack_states(self):
        """Re-read every installed card's state label after a cfg reading."""
        for name, label in self._state_labels.items():
            ml = next((m for m in self.app.packs if m.name == name), None)
            if ml is not None and ml.installed:
                label.set_text(self._state_text(ml))

    def _card_body(self, ml):
        inner = vbox(spacing=6)
        inner.set_border_width(12)
        head = hbox(spacing=8)
        head.pack_start(self._title_link(ml), False, False, 0)
        head.pack_start(spacer(), True, True, 0)
        if ml.installed:
            state = self._state_text(ml)
        else:
            state = "Not installed"
        state_label = dim(state)
        self._state_labels[ml.name] = state_label
        head.pack_start(state_label, False, False, 0)
        inner.pack_start(head, False, False, 0)
        blurb = dim(ml.blurb, wrap=True, lines=2)
        blurb.set_tooltip_text(ml.blurb)
        inner.pack_start(blurb, False, False, 0)
        acts = hbox(spacing=6)
        # Clear separation between the description and the action row.
        acts.set_margin_top(SECTION_GAP)
        if ml.installed:
            # Per-pack verdict (brief 21): updating one pack must not mark another
            # Up to date. One pair rule on both sites (brief 27): Up to date when
            # the remote pair is complete and equals the stamp, or the remote
            # version is older than the recorded one (umo never downgrades, owner
            # 12-08); an unknown remote offers Update, never a claim of currency.
            # The badge tells not-requested and fetching apart from a real failure
            # (brief 29).
            info = momw_api.update_status(ml.name, cached_only=True)
            known = (
                bool(info.get("remote"))
                and info.get("items") is not None
                and not info.get("error")
            )
            if known and not info.get("available"):
                done = dim("Up to date")
                local = momw_api.recorded_version(ml.name)
                if local and momw_api.version_key(info["remote"]) < momw_api.version_key(
                    local
                ):
                    done.set_tooltip_text(
                        "The installed version %s is newer than the active "
                        "site's %s. umo only updates, never downgrades, so "
                        "the pack counts as up to date."
                        % (local, info["remote"])
                        + self._stale_note(ml.name)
                    )
                else:
                    done.set_tooltip_text(
                        "Installed list version %s matches the site's version and "
                        "item count. Check for updates fetches it again and reopens "
                        "Update if either changes." % (info.get("local") or "?")
                        + self._stale_note(ml.name)
                    )
                acts.pack_start(done, False, False, 0)
            else:
                tip = "Review umo flags, then Run"
                if not known:
                    reason = self._version_failure(ml.name, info)
                    if reason:
                        tip = "Site version unknown (%s). %s" % (reason, tip)
                acts.pack_start(
                    button(
                        "Update",
                        lambda *_: self.app.update_pack(ml.name),
                        tip=tip,
                    ),
                    False,
                    False,
                    0,
                )
                acts.pack_start(self._update_badge(ml.name), False, False, 0)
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
        """Rebuild cards so the finished update's stamped version is reflected.

        _after_pack_job calls mark_installed(), which writes the per-list version
        into the cache; populate re-reads each card's verdict from that cache.
        """
        if getattr(self.app, "packs", None):
            self.populate(self.app.packs)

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
            "Refresh Baseline",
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

    def _openmw_bar_no_anim(self):
        """Kill the Revealer slide: show/hide churn left transient double frames.

        The bar appears and disappears instantly; only the message-type box
        paints, never an intermediate transition frame.
        """
        for child in self.openmw_bar.get_children():
            if isinstance(child, Gtk.Revealer):
                child.set_transition_type(Gtk.RevealerTransitionType.NONE)
                child.set_transition_duration(0)

    def refresh_openmw_bar(self):
        """Four-state engine gate (brief 24): pending lives in the header note.

        pending = a check is in flight or not requested yet: NO bar at all, the
        note carries "Checking OpenMW version...". failed = a settled check
        produced no number: closable yellow WARNING with the reason. block =
        confident installed < required: red ERROR with Check again. ok = no
        bar. The veto re-gates navigation HERE, above the debt swap.
        """
        app = self.app
        gate = app.openmw_gate()
        probe = getattr(app, "_openmw_probe", None)
        req = momw_api.required_version()
        dismissed = (
            gate == "failed"
            and bool(req)
            and getattr(app, "_openmw_dismissed", None) == req
        )
        self._openmw_bar_no_anim()
        if gate in ("ok", "pending") or dismissed:
            self.openmw_bar.hide()
        else:
            if gate == "block":
                inst = (probe or {}).get("version")
                self.openmw_bar.set_message_type(Gtk.MessageType.ERROR)
                self.openmw_bar_label.set_text(
                    "MOMW now requires OpenMW %s, found %d.%d. Update OpenMW, "
                    "then check again." % (req, inst[0], inst[1])
                )
                path = (probe or {}).get("path") or ""
                self.openmw_bar.set_tooltip_text(
                    "Measured binary: %s" % path if path else None
                )
                self.openmw_bar.set_show_close_button(False)
            else:
                self.openmw_bar.set_message_type(Gtk.MessageType.WARNING)
                if req:
                    text = (
                        "MOMW now requires OpenMW %s, but the installed version "
                        "could not be determined." % req
                    )
                else:
                    text = (
                        "Could not determine the OpenMW version required by the "
                        "%s source." % source_name(app)
                    )
                self.openmw_bar_label.set_text(text)
                parts = []
                err = (probe or {}).get("error")
                if err:
                    parts.append(err)
                raw = (probe or {}).get("raw")
                if raw:
                    parts.append("Raw output:\n%s" % raw)
                path = (probe or {}).get("path")
                if path:
                    parts.append("Measured binary: %s" % path)
                self.openmw_bar.set_tooltip_text("\n".join(parts) or None)
                self.openmw_bar.set_show_close_button(True)
            # no_show_all: show_all() would skip the bar, show it explicitly.
            self.openmw_bar.show()
            self.openmw_bar_label.show()
            self.openmw_check.set_visible(gate == "block")
        self._update_nav()
        self._sync_next_mode()

    def _openmw_bar_response(self, bar, response):
        if response == Gtk.ResponseType.CLOSE:
            self.app.dismiss_openmw_warning()
            bar.hide()
        elif response == 1:
            self.app.check_openmw_again()

    def _sync_next_mode(self):
        """Swap Next for Refresh Baseline while a rebuild is owed and unsucceeded.

        Only one of the two occupies the navigation slot. Brief 05: only a clean
        success marks the debt attempted (app._after_baseline) and returns Next;
        a failed, cancelled or interrupted run reopens the debt unattempted
        (freshness.reopen via on_bad), so Refresh Baseline stays in place of Next
        until a run actually succeeds. The button persists across restarts, so
        the obligation cannot be forgotten.
        """
        from momw_integrator import baseline, freshness

        btn = self._ensure_rebuild_btn()
        if btn is None:
            return
        name = self.selected
        session = self.app.session
        selectable = bool(name) and self.installed.get(name)
        # A missing baseline means the pack's configuredness is unknown: that is
        # a debt, not freshness (brief 21). Absence of state never opens Next.
        owed = selectable and (
            freshness.tracker().is_pending(name) or baseline.load(name) is None
        )
        unsynced = (
            selectable
            and name == session.active_list
            and not session.sync_status().in_sync
        )
        # The swap appears only when Refresh Baseline is actually runnable:
        # a grey substituted action in the forward slot is a dead end. Under
        # the engine veto or a version debt/UNKNOWN the slot keeps a grey Next
        # whose tooltip names the acting reason (veto first, then version).
        gate = self.app.openmw_gate()
        runnable = gate not in ("block", "pending") and (
            momw_api.version_verdict(self.app.current_list()) == "clean"
        )
        btn.set_sensitive(self.next_btn.get_sensitive())
        if (owed or unsynced) and runnable:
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
        gate = self.app.openmw_gate()
        blocked = gate in ("block", "pending")
        verdict = momw_api.version_verdict(self.app.current_list())
        self.next_btn.set_sensitive(
            self._nav_enabled and ok and not blocked and verdict == "clean"
        )
        tip = step_tip(2) if ok else step_tip(2) + " - select an installed mod pack first"
        if gate == "block":
            tip = openmw_block_tip(self.app)
        elif gate == "pending":
            tip = openmw_pending_tip(self.app)
        elif ok and verdict == "debt":
            tip = VERSION_DEBT_TIP
        elif ok and verdict == "unknown":
            tip = unknown_reason(self.app, self.app.current_list())
        self.next_btn.set_tooltip_text(tip)

    def set_index_status(self, text):
        self.index_info.set_text(text)
