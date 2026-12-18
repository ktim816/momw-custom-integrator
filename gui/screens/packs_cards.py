"""PacksScreen cards mixin: card rendering, theme, badges and populate."""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import GLib, Gdk, Gtk

from gui.widgets import SECTION_GAP
from gui.widgets import button
from gui.widgets import dim
from gui.widgets import ensure_card_style
from gui.widgets import hbox
from gui.widgets import spacer
from gui.widgets import vbox

from momw_integrator import discovery
from momw_integrator import momw_api
from momw_integrator.theme import DIM_FG_ALPHA
from momw_integrator.theme import DISABLED_LABEL_ALPHA


class PacksCards:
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
            return " Showing cached data: the last fetch failed (%s)." % (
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
                label.set_text("checking version…")
                label.set_tooltip_text(
                    "Fetching the changelog from the MOMW GitLab repository."
                )
            else:
                label.set_text("version not checked")
                label.set_tooltip_text(
                    "Versions have not been checked yet. Check for updates "
                    "fetches them for every installed pack."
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
            # the remote pair is complete and equals the stamp on either site
            # (synced branches, owner 12-14), or the remote version is older than
            # the recorded one (umo never downgrades, owner 12-08); an unknown
            # remote offers Update, never a claim of currency.
            # The badge tells not-requested and fetching apart from a real failure
            # (brief 29).
            info = momw_api.update_status(ml.name, cached_only=True)
            known = (
                bool(info.get("remote"))
                and info.get("items") is not None
                and not info.get("error")
            )
            if known and not info.get("available"):
                # A disabled button, not a label (owner 12-18): the action row
                # reads uniformly; native tooltips fire on insensitive widgets.
                done = button("Up to date")
                done.set_sensitive(False)
                local = momw_api.recorded_version(ml.name)
                if local and momw_api.version_key(info["remote"]) < momw_api.version_key(
                    local
                ):
                    done.set_tooltip_text(
                        "Installed version %s is newer than the site's %s. "
                        "umo never downgrades, so the pack counts as up to date."
                        % (local, info["remote"])
                        + self._stale_note(ml.name)
                    )
                else:
                    done.set_tooltip_text(
                        "Installed version %s matches the site's version and "
                        "mod count. Check for updates fetches them again and "
                        "reopens Update if either changes."
                        % (info.get("local") or "?")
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

    def _restyle(self):
        for name, (_row, card) in self.rows_by_name.items():
            ctx = card.get_style_context()
            if name == self.selected:
                ctx.add_class("pack-card-selected")
            else:
                ctx.remove_class("pack-card-selected")
