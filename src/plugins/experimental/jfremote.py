def get_plugin_metadata(panel):
    """
    Define the plugin's properties, dependencies, and panel placement.
    """
    id = "org.jfshell.plugin.jfremote"
    default_container = "top-panel-systray"

    container, id = panel.config_handler.get_plugin_container(default_container, id)

    return {
        "id": id,
        "name": "JFRemote",
        "version": "2.1.0",
        "enabled": True,
        "container": container,
        "deps": ["css_generator"],
        "hidden": True,
        "description": "Control jfremote over its local admin HTTP API: live sessions, pause kill-switch, pairing, monitors, scripts, per-phone output permissions, private apps, lockouts, and auth log.",
    }


def get_plugin_class():
    """
    Returns the main plugin class. All necessary imports are deferred here.
    """
    import base64
    from dataclasses import dataclass, field
    import http.cookiejar
    import json
    import os
    from pathlib import Path
    import re
    import threading
    import time
    from typing import Any
    import urllib.error
    import urllib.parse
    import urllib.request

    from gi.repository import Gdk, GLib

    from src.plugins.core._base import BasePlugin

    @dataclass
    class PairedDevice:
        device_id: str
        name: str
        permissions: str
        last_seen: float
        last_ip: str
        created: float
        allowed_outputs: list[str] = field(default_factory=list)
        # Whether the phone may use the menu (apps, Steam, commands, monitors).
        # Off by default: the server only turns it on when asked to.
        menu: bool = False

    @dataclass
    class LiveSession:
        session_id: str
        device_id: str
        device_name: str
        kind: str
        ip: str
        detail: str
        started: float

    @dataclass
    class MonitorInfo:
        name: str
        width: int | None
        height: int | None
        enabled: bool

    @dataclass
    class OutputInfo:
        name: str
        width: int | None
        height: int | None
        transient: bool

    MODE_LABELS = {
        "touchpad": "Touchpad",
        "airmouse": "Air Mouse",
        "game": "Gamepad",
        "view": "Screen View",
        "commands": "Commands",
        "settings": "Settings",
    }

    @dataclass
    class LiveClient:
        client_id: str
        name: str
        permissions: str
        connected: bool
        mode: str
        transport: str
        client_ip: str
        mac: str
        model: str
        last_seen: float
        allowed_outputs: list[str] = field(default_factory=list)

    class JFRemotePlugin(BasePlugin):
        """
        GTK 4 jfshell panel plugin wired to jfremote's local 127.0.0.1 admin API.
        """

        def __init__(self, panel_instance):
            super().__init__(panel_instance)

            # Live server state
            self.online: bool = False
            self.paused: bool = False
            self.server_now: float = 0.0
            self.status_data: dict[str, Any] = {}
            self.devices: list[PairedDevice] = []
            self.sessions: list[LiveSession] = []
            self.monitors: list[MonitorInfo] = []
            self.outputs: list[OutputInfo] = []
            self.scripts: list[dict[str, str]] = []
            self.log_lines: list[str] = []
            self.live_clients: list[LiveClient] = []
            # What the "Menu per Phone" list shows now; None forces a rebuild.
            self._menu_signature: tuple | None = None

            # UI / polling state
            self._poll_source_id: int | None = None
            self._pair_poll_source_id: int | None = None
            self._pair_expires: float = 0.0
            self._pair_view_only: bool = False
            self._is_fetching: bool = False
            self._renaming_device_id: str | None = None
            self._confirm_revoke_id: str | None = None
            self._last_log_text: str = ""

            # Serialized HTTP session for 127.0.0.1 admin API (cookie + CSRF)
            self._http_lock = threading.Lock()
            self._cookie_jar = http.cookiejar.CookieJar()
            self._admin_opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(self._cookie_jar)
            )
            self._admin_csrf: str | None = None
            self._detected_admin_base: str | None = None

            # Register Control Center / config.kdl setting hints
            self.admin_port: int = self._safe_int_setting(
                ["admin_port"],
                5001,
                "Fallback local jfremote admin HTTP port (auto-read from admin.json)",
            )
            self.state_dir: str = str(
                self.get_plugin_setting_add_hint(
                    ["state_dir"],
                    os.environ.get("JFREMOTE_STATE_DIR") or "~/.local/share/jfremote",
                    "jfremote state directory containing admin.json",
                )
            ).strip()
            self.pair_host: str = str(
                self.get_plugin_setting_add_hint(
                    ["pair_host"],
                    "",
                    "Optional PC LAN IP override put into generated pairing QR codes",
                )
            ).strip()
            self.refresh_interval: int = self._safe_int_setting(
                ["refresh_interval"],
                3,
                "Background refresh interval in seconds (0 to disable)",
            )
            self.notify_on_connect: bool = bool(
                self.get_plugin_setting_add_hint(
                    ["notifications", "on_connect"],
                    True,
                    "Show a desktop notification when a phone connects or disconnects",
                )
            )

            # 1. Panel button: clicking it opens/closes the centered dialog
            self.button = self.gtk.Button.new()
            self.dialog = None
            self.dialog_width: int = self._safe_int_setting(
                ["dialog_width"], 940, "The width (in pixels) of the JFRemote dialog."
            )
            self.dialog_height: int = self._safe_int_setting(
                ["dialog_height"], 640, "The height (in pixels) of the JFRemote dialog."
            )

            # 2. Build the dialog content (the window itself is made on first open)
            self.dialog_root = self._build_dialog_ui()

            # 3. Panel button icon
            self.default_icon = self.gtk_helper.icon_exist("phone-symbolic")
            self.button.add_css_class("panel-button")
            icon_box = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 0)
            icon_box.set_halign(self.gtk.Align.CENTER)
            icon_box.set_valign(self.gtk.Align.CENTER)
            icon_image = self.gtk.Image.new_from_icon_name(self.default_icon)
            icon_image.set_pixel_size(18)
            icon_box.append(icon_image)
            self.button.set_child(icon_box)
            self.gtk_helper.add_cursor_effect(self.button)
            self.button.connect("clicked", self.toggle_dialog)
            self.button.set_tooltip_text("JFRemote")

            btn_child = self.button.get_child()
            if isinstance(btn_child, self.gtk.Box):
                self.panel_icon = btn_child.get_first_child()
                btn_box = btn_child
            else:
                if btn_child is not None:
                    self.button.set_child(None)
                btn_box = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 4)
                self.panel_icon = self.gtk.Image.new_from_icon_name(self.default_icon)
                btn_box.append(self.panel_icon)
                self.button.set_child(btn_box)

            self.mode_badge_label = self.gtk.Label.new("")
            self.mode_badge_label.add_css_class("jfremote-mode-badge")
            self.mode_badge_label.set_visible(False)
            btn_box.append(self.mode_badge_label)

            self.get_plugin_setting_add_hint(
                ["main_icon"],
                self.default_icon,
                "Panel button icon name for JFRemote",
            )

            # 5. Register main_widget immediately in __init__ for loader.py
            self.main_widget = (self.button, "append")

            self._ipc_registered: bool = False
            self._register_ipc()

        def _safe_int_setting(self, keys: list[str], default: int, hint: str) -> int:
            raw = self.get_plugin_setting_add_hint(keys, default, hint)
            try:
                return int(raw)
            except (TypeError, ValueError):
                return default

        # ------------------------------------------------------------------
        # UI Construction
        # ------------------------------------------------------------------

        def _make_scrolled_vbox(self):
            scrolled = self.gtk.ScrolledWindow.new()
            scrolled.set_policy(
                self.gtk.PolicyType.NEVER, self.gtk.PolicyType.AUTOMATIC
            )
            scrolled.set_vexpand(True)
            box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 8)
            box.set_valign(self.gtk.Align.START)
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            box.set_margin_end(4)
            scrolled.set_child(box)
            return scrolled, box

        def _build_dialog_ui(self):
            """Sidebar (title, status, tabs, actions) on the left, the tab pages on the right."""
            root = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 0)
            root.add_css_class("jfremote-dialog-box")
            root.set_overflow(self.gtk.Overflow.HIDDEN)

            sidebar = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 10)
            sidebar.add_css_class("jfremote-dialog-sidebar")
            sidebar.set_size_request(220, -1)

            title = self.gtk.Label.new("JFRemote")
            title.add_css_class("jfremote-dialog-title")
            title.set_xalign(0.0)
            sidebar.append(title)

            # Status banner
            self.status_label = self.gtk.Label.new("Connecting to jfremote...")
            self.status_label.add_css_class("caption")
            self.status_label.add_css_class("jfremote-dialog-subtitle")
            self.status_label.set_xalign(0.0)
            self.status_label.set_wrap(True)
            self.status_label.set_max_width_chars(24)
            sidebar.append(self.status_label)

            # Tab stack + vertical switcher
            self.stack = self.gtk.Stack.new()
            self.stack.set_transition_type(self.gtk.StackTransitionType.CROSSFADE)
            self.stack.set_vexpand(True)
            self.stack.set_hexpand(True)

            switcher = self.gtk.StackSwitcher.new()
            switcher.set_stack(self.stack)
            switcher.set_orientation(self.gtk.Orientation.VERTICAL)
            switcher.add_css_class("jfremote-dialog-switcher")
            sidebar.append(switcher)

            spacer = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 0)
            spacer.set_vexpand(True)
            sidebar.append(spacer)

            # Actions: Pause + Restore + Refresh
            self.pause_btn = self.gtk.Button.new_with_label("Pause")
            self.pause_btn.add_css_class("jfremote-dialog-text-button")
            self.pause_btn.set_tooltip_text(
                "Pause or resume all remote phone access immediately"
            )
            self.pause_btn.connect("clicked", lambda _: self._toggle_pause())
            self.gtk_helper.add_cursor_effect(self.pause_btn)
            sidebar.append(self.pause_btn)

            actions = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)

            self.restore_btn = self.gtk.Button.new()
            self.restore_btn.add_css_class("jfremote-dialog-button")
            self.restore_btn.set_icon_name(
                self.gtk_helper.icon_exist("edit-undo-symbolic")
            )
            self.restore_btn.set_tooltip_text(
                "Restore monitor scales, unhide panels, reset cursor and drag"
            )
            self.restore_btn.connect("clicked", lambda _: self._restore_desktop())
            self.gtk_helper.add_cursor_effect(self.restore_btn)
            actions.append(self.restore_btn)

            self.refresh_btn = self.gtk.Button.new()
            self.refresh_btn.add_css_class("jfremote-dialog-button")
            self.refresh_btn.set_icon_name(
                self.gtk_helper.icon_exist("view-refresh-symbolic")
            )
            self.refresh_btn.set_tooltip_text("Refresh")
            self.refresh_btn.connect("clicked", lambda _: self.refresh_all(full=True))
            self.gtk_helper.add_cursor_effect(self.refresh_btn)
            actions.append(self.refresh_btn)

            close_btn = self.gtk.Button.new()
            close_btn.add_css_class("jfremote-dialog-button")
            close_btn.set_icon_name(self.gtk_helper.icon_exist("window-close-symbolic"))
            close_btn.set_tooltip_text("Close (Esc)")
            close_btn.set_hexpand(True)
            close_btn.set_halign(self.gtk.Align.END)
            close_btn.connect("clicked", lambda _: self.close_dialog())
            self.gtk_helper.add_cursor_effect(close_btn)
            actions.append(close_btn)

            sidebar.append(actions)
            root.append(sidebar)

            # Tab 1: Devices & Pairing
            dev_scroll, dev_page = self._make_scrolled_vbox()
            self._build_devices_tab(dev_page)
            self.stack.add_titled(dev_scroll, "devices", "Devices")

            # Tab 2: Controls (Overrides, Cursor, Monitors, Scripts)
            ctrl_scroll, ctrl_page = self._make_scrolled_vbox()
            self._build_controls_tab(ctrl_page)
            self.stack.add_titled(ctrl_scroll, "controls", "Controls")

            # Tab 3: Security (Per-Phone Outputs, TLS/BT Info, Private Apps, Lockouts)
            sec_scroll, sec_page = self._make_scrolled_vbox()
            self._build_security_tab(sec_page)
            self.stack.add_titled(sec_scroll, "security", "Security")

            # Tab 4: Activity Log
            log_page = self._build_log_tab()
            self.stack.add_titled(log_page, "log", "Log")

            detail = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 0)
            detail.add_css_class("jfremote-dialog-detail")
            detail.set_hexpand(True)
            detail.append(self.stack)
            root.append(detail)
            return root

        # ------------------------------------------------------------------
        # Centered dialog window (layer-shell, like the notes plugin)
        # ------------------------------------------------------------------

        def _dialog_visible(self) -> bool:
            return self.dialog is not None and self.dialog.get_visible()

        def toggle_dialog(self, *_) -> None:
            if self._dialog_visible():
                self.close_dialog()
            else:
                self.open_dialog()

        def open_dialog(self) -> None:
            if self.dialog is None:
                self._build_dialog()
            self.dialog.present()

        def close_dialog(self) -> None:
            if self.dialog is not None:
                self.dialog.set_visible(False)

        def _on_close_request(self, _window) -> bool:
            self.close_dialog()
            return True

        def _build_dialog(self) -> None:
            window = self.gtk.Window()
            window.set_title("JFRemote")
            window.add_css_class("jfremote-dialog")
            # The theme's `background` class paints an opaque rectangle behind the
            # window, which shows as square corners around the rounded dialog.
            window.remove_css_class("background")
            window.set_default_size(self.dialog_width, self.dialog_height)

            # No anchor: layer-shell centers the surface on the output.
            self.layer_shell.init_for_window(window)
            self.layer_shell.set_namespace(window, "JFShell-JFRemote")
            self.layer_shell.set_layer(window, self.layer_shell.Layer.TOP)
            self.layer_shell.set_keyboard_mode(
                window, self.layer_shell.KeyboardMode.EXCLUSIVE
            )

            window.connect("close-request", self._on_close_request)
            window.connect("notify::visible", self._on_dialog_visible)
            keys = self.gtk.EventControllerKey()
            keys.set_propagation_phase(self.gtk.PropagationPhase.CAPTURE)
            keys.connect("key-pressed", self._on_key_pressed)
            window.add_controller(keys)

            window.set_child(self.dialog_root)
            self.dialog = window

        def _on_key_pressed(self, _controller, keyval, _keycode, _state) -> bool:
            if keyval != Gdk.KEY_Escape:
                return False
            if self._renaming_device_id is not None or self._confirm_revoke_id:
                # First Esc backs out of an inline rename / revoke confirmation.
                self._renaming_device_id = None
                self._confirm_revoke_id = None
                self._render_devices()
            else:
                self.close_dialog()
            return True

        def _build_devices_tab(self, page) -> None:
            # Active live sessions section
            self.sessions_frame = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 4)
            self.sessions_frame.set_visible(False)

            sess_hdr = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
            sess_title = self.gtk.Label.new("Live Connections")
            sess_title.add_css_class("heading")
            sess_title.set_xalign(0.0)
            sess_title.set_hexpand(True)
            sess_hdr.append(sess_title)

            kick_all_btn = self.gtk.Button.new_with_label("Disconnect All")
            kick_all_btn.add_css_class("destructive-action")
            kick_all_btn.connect("clicked", lambda _: self._kick_all_sessions())
            self.gtk_helper.add_cursor_effect(kick_all_btn)
            sess_hdr.append(kick_all_btn)
            self.sessions_frame.append(sess_hdr)

            self.sessions_box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 4)
            self.sessions_frame.append(self.sessions_box)
            page.append(self.sessions_frame)

            # Paired devices section
            dev_hdr = self.gtk.Label.new("Paired Phones")
            dev_hdr.add_css_class("heading")
            dev_hdr.set_xalign(0.0)
            page.append(dev_hdr)

            self.devices_box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 6)
            page.append(self.devices_box)

            # Pairing controls
            pair_hdr = self.gtk.Label.new("Pair a Phone")
            pair_hdr.add_css_class("heading")
            pair_hdr.set_xalign(0.0)
            pair_hdr.set_margin_top(6)
            page.append(pair_hdr)

            pair_bar = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
            self.pair_mode_btn = self.gtk.Button.new_with_label("Mode: Control")
            self.pair_mode_btn.set_tooltip_text(
                "Toggle between full Control and View-only pairing access"
            )
            self.pair_mode_btn.connect("clicked", lambda _: self._toggle_pair_mode())
            self.gtk_helper.add_cursor_effect(self.pair_mode_btn)
            pair_bar.append(self.pair_mode_btn)

            self.pair_btn = self.gtk.Button.new_with_label("Show QR Code")
            self.pair_btn.add_css_class("suggested-action")
            self.pair_btn.set_hexpand(True)
            self.pair_btn.connect("clicked", lambda _: self._start_pairing())
            self.gtk_helper.add_cursor_effect(self.pair_btn)
            pair_bar.append(self.pair_btn)
            page.append(pair_bar)

            # Collapsible QR display box
            self.pair_box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 6)
            self.pair_box.set_visible(False)

            self.qr_picture = self.gtk.Picture.new()
            self.qr_picture.set_size_request(196, 196)
            self.qr_picture.set_halign(self.gtk.Align.CENTER)
            self.pair_box.append(self.qr_picture)

            self.pair_state_label = self.gtk.Label.new("")
            self.pair_state_label.add_css_class("caption")
            self.pair_state_label.set_halign(self.gtk.Align.CENTER)
            self.pair_box.append(self.pair_state_label)

            self.pair_info_label = self.gtk.Label.new("")
            self.pair_info_label.add_css_class("caption")
            self.pair_info_label.set_wrap(True)
            self.pair_info_label.set_xalign(0.0)
            self.pair_box.append(self.pair_info_label)

            self.pair_uri_label = self.gtk.Label.new("")
            self.pair_uri_label.add_css_class("caption")
            self.pair_uri_label.set_ellipsize(self.pango.EllipsizeMode.MIDDLE)
            self.pair_uri_label.set_selectable(True)
            self.pair_box.append(self.pair_uri_label)

            pair_actions = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
            pair_actions.set_halign(self.gtk.Align.CENTER)

            copy_btn = self.gtk.Button.new_with_label("Copy Link")
            copy_btn.connect("clicked", lambda _: self._copy_pair_uri())
            self.gtk_helper.add_cursor_effect(copy_btn)
            pair_actions.append(copy_btn)

            cancel_btn = self.gtk.Button.new_with_label("Cancel")
            cancel_btn.connect("clicked", lambda _: self._cancel_pairing())
            self.gtk_helper.add_cursor_effect(cancel_btn)
            pair_actions.append(cancel_btn)

            self.pair_box.append(pair_actions)
            page.append(self.pair_box)

        def _build_controls_tab(self, page) -> None:
            # Desktop overrides & cursor size
            ov_hdr = self.gtk.Label.new("Desktop State")
            ov_hdr.add_css_class("heading")
            ov_hdr.set_xalign(0.0)
            page.append(ov_hdr)

            self.overrides_label = self.gtk.Label.new("No active overrides")
            self.overrides_label.add_css_class("caption")
            self.overrides_label.set_xalign(0.0)
            self.overrides_label.set_wrap(True)
            page.append(self.overrides_label)

            restore_full_btn = self.gtk.Button.new_with_label(
                "Restore Scales, Panels, Cursor & Drag"
            )
            restore_full_btn.connect("clicked", lambda _: self._restore_desktop())
            self.gtk_helper.add_cursor_effect(restore_full_btn)
            page.append(restore_full_btn)

            # Temporary cursor size while moving from phone
            cursor_row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
            cursor_lbl = self.gtk.Label.new("Phone cursor size (px)")
            cursor_lbl.set_xalign(0.0)
            cursor_lbl.set_hexpand(True)
            cursor_row.append(cursor_lbl)

            self.cursor_spin = self.gtk.SpinButton.new_with_range(1, 512, 4)
            self.cursor_spin.set_numeric(True)
            self.cursor_spin.set_value(64)
            cursor_row.append(self.cursor_spin)

            cursor_apply = self.gtk.Button.new_with_label("Set")
            cursor_apply.connect("clicked", lambda _: self._apply_cursor_size())
            self.gtk_helper.add_cursor_effect(cursor_apply)
            cursor_row.append(cursor_apply)
            page.append(cursor_row)

            # Monitors
            mon_hdr = self.gtk.Label.new("Monitors")
            mon_hdr.add_css_class("heading")
            mon_hdr.set_xalign(0.0)
            mon_hdr.set_margin_top(6)
            page.append(mon_hdr)

            self.monitors_box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 6)
            page.append(self.monitors_box)

            # Scripts
            scr_hdr = self.gtk.Label.new("Scripts")
            scr_hdr.add_css_class("heading")
            scr_hdr.set_xalign(0.0)
            scr_hdr.set_margin_top(6)
            page.append(scr_hdr)

            self.scripts_box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 6)
            page.append(self.scripts_box)

        def _build_security_tab(self, page) -> None:
            # Per-phone output permissions (default: none allowed)
            out_hdr = self.gtk.Label.new("Allowed Outputs per Phone")
            out_hdr.add_css_class("heading")
            out_hdr.set_xalign(0.0)
            page.append(out_hdr)

            out_hint = self.gtk.Label.new(
                "Phones see no windows by default. Allow specific monitors or transient outputs (e.g. TRANSIENT-1 or TRANSIENT*) per phone."
            )
            out_hint.add_css_class("caption")
            out_hint.add_css_class("dim-label")
            out_hint.set_xalign(0.0)
            out_hint.set_wrap(True)
            page.append(out_hint)

            self.device_outputs_box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 8)
            page.append(self.device_outputs_box)

            # Per-phone menu permission (default: off)
            menu_hdr = self.gtk.Label.new("Menu per Phone")
            menu_hdr.add_css_class("heading")
            menu_hdr.set_xalign(0.0)
            page.append(menu_hdr)

            menu_hint = self.gtk.Label.new(
                "Phones have no menu by default. Allow it per phone to let it use the applications, Steam, commands and monitors of the app's menu."
            )
            menu_hint.add_css_class("caption")
            menu_hint.add_css_class("dim-label")
            menu_hint.set_xalign(0.0)
            menu_hint.set_wrap(True)
            page.append(menu_hint)

            self.device_menu_box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 4)
            page.append(self.device_menu_box)

            # Server & Bluetooth details
            info_hdr = self.gtk.Label.new("Server & Transport")
            info_hdr.add_css_class("heading")
            info_hdr.set_xalign(0.0)
            info_hdr.set_margin_top(6)
            page.append(info_hdr)

            self.server_info_label = self.gtk.Label.new("Offline")
            self.server_info_label.add_css_class("caption")
            self.server_info_label.set_xalign(0.0)
            self.server_info_label.set_wrap(True)
            self.server_info_label.set_selectable(True)
            page.append(self.server_info_label)

            self.copy_fp_btn = self.gtk.Button.new_with_label(
                "Copy TLS Certificate Fingerprint"
            )
            self.copy_fp_btn.connect("clicked", lambda _: self._copy_fingerprint())
            self.gtk_helper.add_cursor_effect(self.copy_fp_btn)
            page.append(self.copy_fp_btn)

            # Private apps (runtime exclusion from thumbnails/game/audio)
            priv_hdr = self.gtk.Label.new("Private Apps (Never Captured)")
            priv_hdr.add_css_class("heading")
            priv_hdr.set_xalign(0.0)
            priv_hdr.set_margin_top(6)
            page.append(priv_hdr)

            add_row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
            self.private_entry = self.gtk.Entry.new()
            self.private_entry.set_placeholder_text("app_id or glob (e.g. *keepass*)")
            self.private_entry.set_hexpand(True)
            self.private_entry.connect("activate", lambda _: self._add_private_app())
            add_row.append(self.private_entry)

            add_btn = self.gtk.Button.new_with_label("Add")
            add_btn.connect("clicked", lambda _: self._add_private_app())
            self.gtk_helper.add_cursor_effect(add_btn)
            add_row.append(add_btn)
            page.append(add_row)

            self.private_apps_box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 4)
            page.append(self.private_apps_box)

            # Rate-limited IP lockouts
            lock_hdr_row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
            lock_hdr_row.set_margin_top(6)
            lock_hdr = self.gtk.Label.new("Locked-Out Addresses")
            lock_hdr.add_css_class("heading")
            lock_hdr.set_xalign(0.0)
            lock_hdr.set_hexpand(True)
            lock_hdr_row.append(lock_hdr)

            self.clear_locks_btn = self.gtk.Button.new_with_label("Clear All")
            self.clear_locks_btn.connect(
                "clicked", lambda _: self._clear_lockouts(None)
            )
            self.gtk_helper.add_cursor_effect(self.clear_locks_btn)
            lock_hdr_row.append(self.clear_locks_btn)
            page.append(lock_hdr_row)

            self.lockouts_box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 4)
            page.append(self.lockouts_box)

        def _build_log_tab(self):
            box = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 6)
            box.set_margin_top(6)
            box.set_vexpand(True)

            hdr = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
            lbl = self.gtk.Label.new("auth.log")
            lbl.add_css_class("heading")
            lbl.set_xalign(0.0)
            lbl.set_hexpand(True)
            hdr.append(lbl)

            copy_btn = self.gtk.Button.new_with_label("Copy Log")
            copy_btn.connect("clicked", lambda _: self._copy_log())
            self.gtk_helper.add_cursor_effect(copy_btn)
            hdr.append(copy_btn)
            box.append(hdr)

            scrolled = self.gtk.ScrolledWindow.new()
            scrolled.set_policy(
                self.gtk.PolicyType.AUTOMATIC, self.gtk.PolicyType.AUTOMATIC
            )
            scrolled.set_vexpand(True)

            self.log_view = self.gtk.TextView.new()
            self.log_view.set_editable(False)
            self.log_view.set_cursor_visible(False)
            self.log_view.set_monospace(True)
            self.log_view.set_wrap_mode(self.gtk.WrapMode.WORD_CHAR)
            scrolled.set_child(self.log_view)
            box.append(scrolled)
            return box

        # ------------------------------------------------------------------
        # Lifecycle Hooks
        # ------------------------------------------------------------------

        def on_start(self) -> None:
            self.plugins["css_generator"].install_css("jfremote-dialog.css")

        def on_enable(self) -> None:
            self.logger.info("JFRemote plugin enabled.")
            self._register_ipc()
            self._apply_live_clients(self._read_runtime_clients_file(), notify=False)
            self.refresh_all(full=False)

            if self.refresh_interval > 0 and self._poll_source_id is None:
                self._poll_source_id = self.glib.timeout_add_seconds(
                    self.refresh_interval, self._on_poll_tick
                )

        def on_disable(self) -> None:
            self._unregister_ipc()
            if self._poll_source_id is not None:
                self.glib.source_remove(self._poll_source_id)
                self._poll_source_id = None
            self._stop_pair_poll()
            if self.dialog is not None:
                self.dialog.destroy()
                self.dialog = None
            self.logger.info("JFRemote plugin disabled.")

        # ------------------------------------------------------------------
        # Live Client IPC & Runtime State Sync
        # ------------------------------------------------------------------

        def _register_ipc(self) -> None:
            if self._ipc_registered:
                return
            ipc = getattr(self, "ipc_server", None)
            if ipc is not None and hasattr(ipc, "register_command"):
                ipc.register_command("jfremote_client_update", self._handle_ipc_update)
                self._ipc_registered = True

        def _unregister_ipc(self) -> None:
            if not self._ipc_registered:
                return
            ipc = getattr(self, "ipc_server", None)
            if ipc is not None and hasattr(ipc, "unregister_command"):
                try:
                    ipc.unregister_command("jfremote_client_update")
                except Exception:
                    pass
            self._ipc_registered = False

        @staticmethod
        def _client_label(lc: LiveClient) -> str:
            """The name the phone gives itself (e.g. "POCO X5 Pro"), then the paired name when it differs."""
            device = lc.model or lc.name
            return f"{device} ({lc.name})" if lc.name and lc.name != device else device

        def _parse_live_clients(self, raw_clients: Any) -> list[LiveClient]:
            if not isinstance(raw_clients, list):
                return []
            parsed: list[LiveClient] = []
            for item in raw_clients:
                if not isinstance(item, dict):
                    continue
                cid = str(item.get("id") or item.get("device_id") or "")
                if not cid:
                    continue
                name = str(item.get("name") or item.get("model") or "Phone")
                raw_outputs = item.get("allowed_outputs")
                allowed_outputs = (
                    [str(o) for o in raw_outputs if str(o).strip()]
                    if isinstance(raw_outputs, list)
                    else []
                )
                parsed.append(
                    LiveClient(
                        client_id=cid,
                        name=name,
                        permissions=str(item.get("permissions") or "control"),
                        connected=bool(item.get("connected", True)),
                        mode=str(item.get("mode") or "touchpad"),
                        transport=str(item.get("transport") or "network"),
                        client_ip=str(item.get("client_ip") or item.get("ip") or ""),
                        mac=str(item.get("mac") or ""),
                        model=str(item.get("model") or name),
                        last_seen=float(item.get("last_seen") or 0.0),
                        allowed_outputs=allowed_outputs,
                    )
                )
            return parsed

        def _read_runtime_clients_file(self) -> list[LiveClient]:
            admin_path = self._resolved_state_dir() / "admin.json"
            try:
                admin_info = json.loads(admin_path.read_text(encoding="utf-8"))
                os.kill(int(admin_info["pid"]), 0)
            except PermissionError:
                pass
            except Exception:
                return []

            runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
            clients_file = runtime_dir / "jfremote_clients.json"
            if not clients_file.exists():
                return []
            try:
                data = json.loads(clients_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return self._parse_live_clients(data.get("clients", []))
            except Exception as exc:
                self.logger.debug(f"Failed reading jfremote_clients.json: {exc}")
            return []

        def _handle_ipc_update(self, args: Any = None, **kwargs: Any) -> dict[str, str]:
            if isinstance(args, dict):
                raw_clients = args.get("clients", [])
            elif isinstance(args, list) and args and isinstance(args[0], dict):
                raw_clients = args[0].get("clients", [])
            elif "clients" in kwargs:
                raw_clients = kwargs.get("clients", [])
            else:
                raw_clients = []
            clients = self._parse_live_clients(raw_clients)
            self.schedule_in_gtk_thread(self._apply_live_clients, clients, True)
            return {"status": "ok", "command": "jfremote_client_update"}

        def _apply_live_clients(
            self, new_clients: list[LiveClient], notify: bool = True
        ) -> None:
            old_by_id = {c.client_id: c for c in self.live_clients}
            new_by_id = {c.client_id: c for c in new_clients}

            notify_enabled = self.get_plugin_setting(
                ["notifications", "on_connect"], self.notify_on_connect
            )
            if notify_enabled is None:
                notify_enabled = self.notify_on_connect

            if notify and bool(notify_enabled):
                for c in new_clients:
                    if c.client_id not in old_by_id:
                        transport_lbl = (
                            "Bluetooth"
                            if c.transport == "bluetooth"
                            else "Wi-Fi / Network"
                        )
                        self.notify_send(
                            title="Phone Connected",
                            message=f"{c.name} ({transport_lbl})",
                            icon=(
                                "bluetooth-active-symbolic"
                                if c.transport == "bluetooth"
                                else "phone-symbolic"
                            ),
                        )
                for c in self.live_clients:
                    if c.client_id not in new_by_id:
                        self.notify_send(
                            title="Phone Disconnected",
                            message=c.name,
                            icon="phone-symbolic",
                        )

            self.live_clients = list(new_clients)
            self._update_panel_badge()
            if self._dialog_visible():
                self._render_sessions()
                if self._renaming_device_id is None:
                    self._render_devices()

        def _update_panel_badge(self) -> None:
            if not self.live_clients:
                if self.panel_icon is not None and hasattr(
                    self.panel_icon, "set_from_icon_name"
                ):
                    self.panel_icon.set_from_icon_name(self.default_icon)
                self.mode_badge_label.set_visible(False)
                return

            primary = self.live_clients[0]
            icon_name = (
                self.gtk_helper.icon_exist("bluetooth-active-symbolic")
                if primary.transport == "bluetooth"
                else self.default_icon
            )
            if self.panel_icon is not None and hasattr(
                self.panel_icon, "set_from_icon_name"
            ):
                self.panel_icon.set_from_icon_name(icon_name)

            mode_text = MODE_LABELS.get(
                primary.mode, primary.mode.replace("_", " ").capitalize()
            )
            if len(self.live_clients) > 1:
                mode_text = f"{mode_text} (+{len(self.live_clients) - 1})"
            self.mode_badge_label.set_text(mode_text)
            self.mode_badge_label.set_visible(True)

        def _on_dialog_visible(self, window, _param) -> None:
            if window.get_visible():
                self.refresh_all(full=True)
            else:
                self._renaming_device_id = None
                self._confirm_revoke_id = None

        def _on_poll_tick(self) -> bool:
            self.refresh_all(full=self._dialog_visible())
            return True

        # ------------------------------------------------------------------
        # Local Admin HTTP Client (127.0.0.1 via admin.json)
        # ------------------------------------------------------------------

        def _resolved_state_dir(self) -> Path:
            return Path(self.state_dir).expanduser()

        def _admin_base_url(self) -> str:
            return self._detected_admin_base or f"http://127.0.0.1:{self.admin_port}"

        def _admin_login_locked(self) -> tuple[bool, str]:
            info_path = self._resolved_state_dir() / "admin.json"
            try:
                info = json.loads(info_path.read_text(encoding="utf-8"))
                pid = int(info["pid"])
                login_url = str(info["url"])
            except FileNotFoundError:
                return False, f"jfremote not running (missing {info_path})"
            except Exception as exc:
                return False, f"Invalid admin.json: {exc}"

            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False, "jfremote is not running (stale admin.json)"
            except PermissionError:
                pass

            parsed = urllib.parse.urlsplit(login_url)
            if not parsed.scheme or not parsed.netloc:
                return False, "Malformed URL in admin.json"

            self._detected_admin_base = f"{parsed.scheme}://{parsed.netloc}"
            self._cookie_jar.clear()
            self._admin_csrf = None

            req = urllib.request.Request(login_url, method="GET")
            try:
                with self._admin_opener.open(req, timeout=4.0) as resp:
                    html = resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace").strip()
                return False, body or f"Admin login HTTP {exc.code}"
            except Exception as exc:
                return False, f"Cannot reach {self._detected_admin_base}: {exc}"

            match = re.search(r'<meta\s+name="csrf"\s+content="([^"]+)"', html)
            if not match:
                return False, "Admin page did not return a CSRF token"

            self._admin_csrf = match.group(1)
            return True, ""

        def _admin_request(
            self,
            method: str,
            path: str,
            payload: dict[str, Any] | None = None,
            retry_auth: bool = True,
        ) -> tuple[bool, Any]:
            with self._http_lock:
                return self._admin_request_locked(method, path, payload, retry_auth)

        def _admin_request_locked(
            self,
            method: str,
            path: str,
            payload: dict[str, Any] | None = None,
            retry_auth: bool = True,
        ) -> tuple[bool, Any]:
            if not self._admin_csrf:
                ok, err = self._admin_login_locked()
                if not ok:
                    return False, err

            base = self._admin_base_url()
            url = f"{base}{path}"
            headers: dict[str, str] = {
                "Accept": "application/json",
                "Origin": base,
                "X-Admin-Csrf": self._admin_csrf or "",
            }
            data: bytes | None = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                data = json.dumps(payload).encode("utf-8")

            req = urllib.request.Request(
                url=url,
                data=data,
                headers=headers,
                method=method.upper(),
            )
            try:
                with self._admin_opener.open(req, timeout=4.0) as resp:
                    raw = resp.read().decode("utf-8").strip()
                    return True, (json.loads(raw) if raw else {})
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403) and retry_auth:
                    self._admin_csrf = None
                    return self._admin_request_locked(
                        method, path, payload, retry_auth=False
                    )
                raw = exc.read().decode("utf-8", errors="replace").strip()
                try:
                    err_obj = json.loads(raw)
                    return False, err_obj.get("error", raw)
                except Exception:
                    return False, raw or f"HTTP {exc.code}"
            except Exception as exc:
                self._admin_csrf = None
                return False, f"Admin API unreachable: {exc}"

        # ------------------------------------------------------------------
        # Background Refresh
        # ------------------------------------------------------------------

        def refresh_all(self, full: bool = True) -> None:
            if self._is_fetching:
                return
            self._is_fetching = True
            self.refresh_btn.set_sensitive(False)
            self.run_in_thread(self._refresh_worker, full)

        def _refresh_worker(self, full: bool) -> None:
            ok_st, st_res = self._admin_request("GET", "/api/status")
            if not ok_st or not isinstance(st_res, dict):
                self.schedule_in_gtk_thread(
                    self._on_refreshed,
                    False,
                    str(st_res),
                    {},
                    [],
                    [],
                    [],
                    [],
                    [],
                    [],
                    [],
                    full,
                )
                return

            sessions = [
                LiveSession(
                    session_id=str(s.get("id", "")),
                    device_id=str(s.get("device_id", "")),
                    device_name=str(s.get("device_name", "phone")),
                    kind=str(s.get("kind", "ws")),
                    ip=str(s.get("ip", "")),
                    detail=str(s.get("detail", "")),
                    started=float(s.get("started") or 0.0),
                )
                for s in (st_res.get("sessions") or [])
                if isinstance(s, dict)
            ]

            devices = list(self.devices)
            monitors = list(self.monitors)
            outputs = list(self.outputs)
            scripts = list(self.scripts)
            log_lines = list(self.log_lines)

            if full:
                ok_dev, dev_res = self._admin_request("GET", "/api/devices")
                if ok_dev and isinstance(dev_res, dict):
                    devices = [
                        PairedDevice(
                            device_id=str(d.get("id", "")),
                            name=str(d.get("name", "phone")),
                            permissions=str(d.get("permissions", "control")),
                            last_seen=float(d.get("last_seen") or 0.0),
                            last_ip=str(d.get("last_ip") or "-"),
                            created=float(d.get("created") or 0.0),
                            allowed_outputs=[
                                str(o)
                                for o in (d.get("allowed_outputs") or [])
                                if str(o).strip()
                            ],
                            menu=d.get("menu") is True,
                        )
                        for d in (dev_res.get("devices") or [])
                        if isinstance(d, dict)
                    ]

                ok_mon, mon_res = self._admin_request("GET", "/api/monitors")
                if ok_mon and isinstance(mon_res, dict):
                    monitors = [
                        MonitorInfo(
                            name=str(m.get("name", "")),
                            width=m.get("width"),
                            height=m.get("height"),
                            enabled=bool(m.get("enabled")),
                        )
                        for m in (mon_res.get("monitors") or [])
                        if isinstance(m, dict) and m.get("name")
                    ]

                ok_out, out_res = self._admin_request("GET", "/api/outputs")
                if ok_out and isinstance(out_res, dict):
                    outputs = [
                        OutputInfo(
                            name=str(o.get("name", "")),
                            width=o.get("width"),
                            height=o.get("height"),
                            transient=bool(
                                o.get(
                                    "transient",
                                    str(o.get("name", "")).startswith("TRANSIENT"),
                                )
                            ),
                        )
                        for o in (out_res.get("outputs") or [])
                        if isinstance(o, dict) and o.get("name")
                    ]
                elif ok_mon:
                    outputs = [
                        OutputInfo(
                            name=m.name,
                            width=m.width,
                            height=m.height,
                            transient=m.name.startswith("TRANSIENT"),
                        )
                        for m in monitors
                    ]

                ok_scr, scr_res = self._admin_request("GET", "/api/scripts")
                if ok_scr and isinstance(scr_res, dict):
                    scripts = [
                        {
                            "filename": str(s.get("filename", "")),
                            "label": str(s.get("label", s.get("filename", ""))),
                        }
                        for s in (scr_res.get("scripts") or [])
                        if isinstance(s, dict) and s.get("filename")
                    ]

                ok_log, log_res = self._admin_request("GET", "/api/log")
                if ok_log and isinstance(log_res, dict):
                    log_lines = [str(line) for line in (log_res.get("lines") or [])]

            runtime_clients = self._read_runtime_clients_file()
            self.schedule_in_gtk_thread(
                self._on_refreshed,
                True,
                "",
                st_res,
                devices,
                sessions,
                monitors,
                outputs,
                scripts,
                log_lines,
                runtime_clients,
                full,
            )

        def _on_refreshed(
            self,
            online: bool,
            error: str,
            status_data: dict[str, Any],
            devices: list[PairedDevice],
            sessions: list[LiveSession],
            monitors: list[MonitorInfo],
            outputs: list[OutputInfo],
            scripts: list[dict[str, str]],
            log_lines: list[str],
            runtime_clients: list[LiveClient],
            full: bool,
        ) -> None:
            self._is_fetching = False
            self.refresh_btn.set_sensitive(True)
            self.online = online

            if not online:
                self.paused = False
                self.status_data = {}
                self.sessions = []
                self.outputs = []
                self._apply_live_clients([], notify=False)
                self.pause_btn.set_sensitive(False)
                self.restore_btn.set_sensitive(False)
                self.pair_btn.set_sensitive(False)
                self.status_label.set_text(error or "jfremote offline")
                self.button.set_tooltip_text(f"JFRemote: {error or 'offline'}")
                self._set_panel_state_class("jfremote-offline")
                if full:
                    self._render_offline()
                return

            self.status_data = status_data
            self.paused = bool(status_data.get("paused"))
            self.server_now = float(status_data.get("now") or time.time())
            self.sessions = sessions
            self._apply_live_clients(runtime_clients, notify=True)

            if full:
                self.devices = devices
                self.monitors = monitors
                self.outputs = outputs
                self.scripts = scripts
                self.log_lines = log_lines

            self.pause_btn.set_sensitive(True)
            self.restore_btn.set_sensitive(True)
            self.pair_btn.set_sensitive(True)

            # Update Pause / Resume button
            if self.paused:
                self.pause_btn.set_label("Resume")
                self.pause_btn.add_css_class("suggested-action")
                self.pause_btn.remove_css_class("destructive-action")
                self._set_panel_state_class("jfremote-paused")
            else:
                self.pause_btn.set_label("Pause")
                self.pause_btn.remove_css_class("suggested-action")
                self._set_panel_state_class(
                    "jfremote-active"
                    if (sessions or self.live_clients)
                    else "jfremote-online"
                )

            host = status_data.get("host") or "0.0.0.0"
            port = status_data.get("port") or 5000
            state_word = "PAUSED" if self.paused else "Online"
            sess_count = len(sessions)

            self.status_label.set_text(
                f"{state_word} • https://{host}:{port} • {sess_count} live stream{'s' if sess_count != 1 else ''}"
            )
            if self.live_clients:
                p = self.live_clients[0]
                mode_lbl = MODE_LABELS.get(p.mode, p.mode)
                via_lbl = "BT" if p.transport == "bluetooth" else "Network"
                self.button.set_tooltip_text(
                    f"JFRemote ({p.model or p.name} • {mode_lbl} • {via_lbl})"
                )
            else:
                self.button.set_tooltip_text(
                    f"JFRemote ({state_word} • {host}:{port} • {sess_count} live)"
                )

            if full:
                self._render_sessions()
                if self._renaming_device_id is None:
                    self._render_devices()
                self._render_controls()
                self._render_security()
                self._render_log()

        def _set_panel_state_class(self, active_class: str) -> None:
            for cls in (
                "jfremote-online",
                "jfremote-active",
                "jfremote-paused",
                "jfremote-offline",
            ):
                if cls == active_class:
                    self.button.add_css_class(cls)
                else:
                    self.button.remove_css_class(cls)

        def _clear_box(self, box) -> None:
            while child := box.get_first_child():
                box.remove(child)

        def _format_ago(self, seconds: float) -> str:
            seconds = max(0.0, seconds)
            if seconds < 5:
                return "now"
            if seconds < 90:
                return f"{int(round(seconds))}s"
            if seconds < 5400:
                return f"{int(round(seconds / 60))}m"
            if seconds < 172800:
                return f"{int(round(seconds / 3600))}h"
            return f"{int(round(seconds / 86400))}d"

        # ------------------------------------------------------------------
        # Renderers
        # ------------------------------------------------------------------

        def _render_offline(self) -> None:
            self.sessions_frame.set_visible(False)
            for box, msg in (
                (self.devices_box, "Start jfremote.py to manage devices."),
                (self.monitors_box, "Server offline."),
                (self.scripts_box, "Server offline."),
                (self.device_outputs_box, "Server offline."),
                (self.device_menu_box, "Server offline."),
                (self.private_apps_box, "Server offline."),
                (self.lockouts_box, "Server offline."),
            ):
                self._clear_box(box)
                lbl = self.gtk.Label.new(msg)
                lbl.add_css_class("caption")
                lbl.set_xalign(0.0)
                box.append(lbl)
            self._menu_signature = None
            self.server_info_label.set_text("jfremote is not running.")
            self.overrides_label.set_text("Server offline.")

        def _render_sessions(self) -> None:
            self._clear_box(self.sessions_box)
            clients_by_id = {c.client_id: c for c in self.live_clients}
            seen_device_ids: set[str] = set()
            self.sessions_frame.set_visible(bool(self.sessions or self.live_clients))

            for sess in self.sessions:
                seen_device_ids.add(sess.device_id)
                lc = clients_by_id.get(sess.device_id)
                row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)

                info = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 1)
                info.set_hexpand(True)

                detail = f" ({sess.detail})" if sess.detail else ""
                if lc is not None:
                    perm_lbl = (
                        "Full control" if lc.permissions == "control" else "View only"
                    )
                    stream_tag = f" • {sess.kind}{detail}" if detail else ""
                    top_text = f"{self._client_label(lc)} · {perm_lbl}{stream_tag}"
                else:
                    top_text = f"{sess.device_name} • {sess.kind}{detail}"

                top = self.gtk.Label.new(top_text)
                top.set_xalign(0.0)
                top.set_ellipsize(self.pango.EllipsizeMode.END)
                info.append(top)

                uptime = self._format_ago(self.server_now - sess.started)
                if lc is not None:
                    mode_lbl = MODE_LABELS.get(
                        lc.mode, lc.mode.replace("_", " ").capitalize()
                    )
                    transport_lbl = (
                        "Bluetooth"
                        if lc.transport == "bluetooth"
                        else "Wi-Fi / Network"
                    )
                    mid = self.gtk.Label.new(
                        f"Mode: {mode_lbl}  |  Via: {transport_lbl}"
                    )
                    mid.add_css_class("caption")
                    mid.set_xalign(0.0)
                    info.append(mid)

                    ip_str = lc.client_ip or sess.ip or "unknown"
                    mac_str = lc.mac or "unavailable"
                    sub_text = f"IP: {ip_str}  |  MAC: {mac_str} • {uptime}"
                else:
                    sub_text = f"{sess.ip} • connected {uptime}"

                sub = self.gtk.Label.new(sub_text)
                sub.add_css_class("caption")
                sub.add_css_class("dim-label")
                sub.set_xalign(0.0)
                sub.set_ellipsize(self.pango.EllipsizeMode.END)
                info.append(sub)
                row.append(info)

                kick_btn = self.gtk.Button.new()
                kick_btn.set_icon_name(
                    self.gtk_helper.icon_exist("network-offline-symbolic")
                )
                kick_btn.set_tooltip_text(f"Disconnect {sess.kind} stream")
                kick_btn.connect(
                    "clicked",
                    lambda _, sid=sess.session_id: self._kick_session(sid),
                )
                self.gtk_helper.add_cursor_effect(kick_btn)
                row.append(kick_btn)

                self.sessions_box.append(row)

            for lc in self.live_clients:
                if lc.client_id in seen_device_ids:
                    continue
                row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
                info = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 1)
                info.set_hexpand(True)

                perm_lbl = (
                    "Full control" if lc.permissions == "control" else "View only"
                )
                top = self.gtk.Label.new(f"{self._client_label(lc)} · {perm_lbl}")
                top.set_xalign(0.0)
                top.set_ellipsize(self.pango.EllipsizeMode.END)
                info.append(top)

                mode_lbl = MODE_LABELS.get(
                    lc.mode, lc.mode.replace("_", " ").capitalize()
                )
                transport_lbl = (
                    "Bluetooth" if lc.transport == "bluetooth" else "Wi-Fi / Network"
                )
                mid = self.gtk.Label.new(f"Mode: {mode_lbl}  |  Via: {transport_lbl}")
                mid.add_css_class("caption")
                mid.set_xalign(0.0)
                info.append(mid)

                ip_str = lc.client_ip or "unknown"
                mac_str = lc.mac or "unavailable"
                sub = self.gtk.Label.new(f"IP: {ip_str}  |  MAC: {mac_str}")
                sub.add_css_class("caption")
                sub.add_css_class("dim-label")
                sub.set_xalign(0.0)
                sub.set_ellipsize(self.pango.EllipsizeMode.END)
                info.append(sub)
                row.append(info)

                kick_btn = self.gtk.Button.new()
                kick_btn.set_icon_name(
                    self.gtk_helper.icon_exist("network-offline-symbolic")
                )
                kick_btn.set_tooltip_text(f"Disconnect {lc.name}")
                kick_btn.connect(
                    "clicked",
                    lambda _, did=lc.client_id, dname=lc.name: self._kick_device(
                        did, dname
                    ),
                )
                self.gtk_helper.add_cursor_effect(kick_btn)
                row.append(kick_btn)
                self.sessions_box.append(row)

        def _render_devices(self) -> None:
            self._clear_box(self.devices_box)
            if not self.devices:
                lbl = self.gtk.Label.new(
                    "No paired phones yet. Click 'Show QR Code' below."
                )
                lbl.add_css_class("caption")
                lbl.set_xalign(0.0)
                lbl.set_wrap(True)
                self.devices_box.append(lbl)
                return

            live_counts: dict[str, int] = {}
            for s in self.sessions:
                live_counts[s.device_id] = live_counts.get(s.device_id, 0) + 1

            clients_by_id = {c.client_id: c for c in self.live_clients}

            for dev in self.devices:
                self.devices_box.append(
                    self._build_device_row(
                        dev,
                        live_counts.get(dev.device_id, 0),
                        clients_by_id.get(dev.device_id),
                    )
                )

        def _build_device_row(
            self,
            dev: PairedDevice,
            active_streams: int,
            live_client: LiveClient | None = None,
        ):
            outer = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 4)
            row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)

            if self._renaming_device_id == dev.device_id:
                entry = self.gtk.Entry.new()
                entry.set_text(dev.name)
                entry.set_hexpand(True)
                entry.connect(
                    "activate",
                    lambda e, did=dev.device_id: self._commit_rename(did, e.get_text()),
                )
                row.append(entry)

                save_btn = self.gtk.Button.new_with_label("Save")
                save_btn.add_css_class("suggested-action")
                save_btn.connect(
                    "clicked",
                    lambda _, did=dev.device_id, e=entry: self._commit_rename(
                        did, e.get_text()
                    ),
                )
                self.gtk_helper.add_cursor_effect(save_btn)
                row.append(save_btn)

                cancel_btn = self.gtk.Button.new_with_label("Cancel")
                cancel_btn.connect("clicked", lambda _: self._cancel_rename())
                self.gtk_helper.add_cursor_effect(cancel_btn)
                row.append(cancel_btn)
                outer.append(row)
                return outer

            info = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 1)
            info.set_hexpand(True)

            is_live = active_streams > 0 or live_client is not None
            live_tag = (
                f" • {active_streams} live"
                if active_streams
                else (" • live" if live_client is not None else "")
            )
            out_tag = (
                f" • {len(dev.allowed_outputs)} out"
                if dev.allowed_outputs
                else " • 0 out"
            )
            if dev.menu:
                out_tag += " • menu"
            name_lbl = self.gtk.Label.new(
                f"{self._client_label(live_client) if live_client is not None else dev.name} [{dev.permissions}]{out_tag}{live_tag}"
            )
            name_lbl.set_xalign(0.0)
            name_lbl.set_ellipsize(self.pango.EllipsizeMode.END)
            info.append(name_lbl)

            if live_client is not None:
                mode_lbl = MODE_LABELS.get(
                    live_client.mode, live_client.mode.replace("_", " ").capitalize()
                )
                transport_lbl = (
                    "Bluetooth"
                    if live_client.transport == "bluetooth"
                    else "Wi-Fi / Network"
                )
                ip_str = live_client.client_ip or dev.last_ip
                mac_part = f" • {live_client.mac}" if live_client.mac else ""
                sub_text = f"{mode_lbl} • {transport_lbl} • {ip_str}{mac_part}"
            else:
                age = (
                    f"seen {self._format_ago(self.server_now - dev.last_seen)} ago"
                    if dev.last_seen
                    else "never seen"
                )
                sub_text = f"{age} • {dev.last_ip} • {dev.device_id}"
            sub_lbl = self.gtk.Label.new(sub_text)
            sub_lbl.add_css_class("caption")
            sub_lbl.set_xalign(0.0)
            sub_lbl.set_ellipsize(self.pango.EllipsizeMode.END)
            info.append(sub_lbl)
            row.append(info)

            if is_live:
                kick_btn = self.gtk.Button.new()
                kick_btn.set_icon_name(
                    self.gtk_helper.icon_exist("network-offline-symbolic")
                )
                kick_btn.set_tooltip_text(f"Disconnect {dev.name}")
                kick_btn.connect(
                    "clicked",
                    lambda _, did=dev.device_id, dname=dev.name: self._kick_device(
                        did, dname
                    ),
                )
                self.gtk_helper.add_cursor_effect(kick_btn)
                row.append(kick_btn)

            next_level = "view" if dev.permissions == "control" else "control"
            perm_btn = self.gtk.Button.new()
            perm_btn.set_icon_name(
                self.gtk_helper.icon_exist(
                    "input-gaming-symbolic"
                    if dev.permissions == "control"
                    else "view-reveal-symbolic"
                )
            )
            perm_btn.set_tooltip_text(f"Switch {dev.name} to {next_level} access")
            perm_btn.connect(
                "clicked",
                lambda _, did=dev.device_id, lvl=next_level: self._set_device_access(
                    did, lvl
                ),
            )
            self.gtk_helper.add_cursor_effect(perm_btn)
            row.append(perm_btn)

            rename_btn = self.gtk.Button.new()
            rename_btn.set_icon_name(
                self.gtk_helper.icon_exist("document-edit-symbolic")
            )
            rename_btn.set_tooltip_text(f"Rename {dev.name}")
            rename_btn.connect(
                "clicked", lambda _, did=dev.device_id: self._begin_rename(did)
            )
            self.gtk_helper.add_cursor_effect(rename_btn)
            row.append(rename_btn)

            confirming = self._confirm_revoke_id == dev.device_id
            revoke_btn = self.gtk.Button.new()
            if confirming:
                revoke_btn.set_label("Confirm?")
                revoke_btn.add_css_class("destructive-action")
                revoke_btn.set_tooltip_text(f"Click again to revoke {dev.name}")
            else:
                revoke_btn.set_icon_name(
                    self.gtk_helper.icon_exist("edit-delete-symbolic")
                )
                revoke_btn.set_tooltip_text(f"Revoke {dev.name}")
            revoke_btn.connect(
                "clicked",
                lambda _, did=dev.device_id, dname=dev.name: self._revoke_clicked(
                    did, dname
                ),
            )
            self.gtk_helper.add_cursor_effect(revoke_btn)
            row.append(revoke_btn)

            outer.append(row)
            return outer

        def _render_controls(self) -> None:
            ov = self.status_data.get("overrides") or {}
            parts = []
            if ov.get("scales_active"):
                parts.append(
                    f"monitor scale active ({ov.get('scales_holders', 0)} holder(s))"
                )
            if ov.get("layers_hidden"):
                parts.append("panels hidden")
            if ov.get("dragging"):
                parts.append(f"dragging ({ov.get('dragging')})")
            self.overrides_label.set_text(
                "Active overrides: " + ", ".join(parts)
                if parts
                else "No active phone overrides (scales/panels normal)."
            )

            cursor_size = self.status_data.get("cursor_size")
            if (
                isinstance(cursor_size, (int, float))
                and not self.cursor_spin.has_focus()
            ):
                self.cursor_spin.set_value(float(cursor_size))

            # Monitors
            self._clear_box(self.monitors_box)
            if not self.monitors:
                lbl = self.gtk.Label.new("No monitors reported by jff.")
                lbl.add_css_class("caption")
                lbl.set_xalign(0.0)
                self.monitors_box.append(lbl)
            else:
                for mon in self.monitors:
                    row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
                    res = (
                        f"{mon.width}x{mon.height}"
                        if mon.width and mon.height
                        else ("on" if mon.enabled else "off")
                    )
                    lbl = self.gtk.Label.new(f"{mon.name} ({res})")
                    lbl.set_xalign(0.0)
                    lbl.set_hexpand(True)
                    row.append(lbl)

                    btn = self.gtk.Button.new_with_label(
                        "Turn Off" if mon.enabled else "Turn On"
                    )
                    btn.connect(
                        "clicked",
                        lambda _, mname=mon.name: self._toggle_monitor(mname),
                    )
                    self.gtk_helper.add_cursor_effect(btn)
                    row.append(btn)
                    self.monitors_box.append(row)

            # Scripts
            self._clear_box(self.scripts_box)
            if not self.scripts:
                lbl = self.gtk.Label.new("No scripts found in scripts/.")
                lbl.add_css_class("caption")
                lbl.set_xalign(0.0)
                self.scripts_box.append(lbl)
            else:
                for scr in self.scripts:
                    row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
                    lbl = self.gtk.Label.new(scr["label"])
                    lbl.set_xalign(0.0)
                    lbl.set_hexpand(True)
                    lbl.set_ellipsize(self.pango.EllipsizeMode.END)
                    lbl.set_tooltip_text(scr["filename"])
                    row.append(lbl)

                    btn = self.gtk.Button.new_with_label("Run")
                    btn.connect(
                        "clicked",
                        lambda _, fn=scr["filename"], lb=scr["label"]: self._run_script(
                            fn, lb
                        ),
                    )
                    self.gtk_helper.add_cursor_effect(btn)
                    row.append(btn)
                    self.scripts_box.append(row)

        def _render_device_outputs(self) -> None:
            # Avoid rebuilding while user is typing in a custom output entry inside this box
            focus_widget = self.dialog.get_focus() if self.dialog is not None else None
            if focus_widget is not None and self.device_outputs_box.is_ancestor(
                focus_widget
            ):
                return

            self._clear_box(self.device_outputs_box)
            if not self.devices:
                lbl = self.gtk.Label.new("No paired phones yet.")
                lbl.add_css_class("caption")
                lbl.set_xalign(0.0)
                self.device_outputs_box.append(lbl)
                return

            clients_by_id = {c.client_id: c for c in self.live_clients}
            live_output_names = [o.name for o in self.outputs]

            for idx, dev in enumerate(self.devices):
                if idx > 0:
                    sep = self.gtk.Separator.new(self.gtk.Orientation.HORIZONTAL)
                    self.device_outputs_box.append(sep)

                card = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 4)

                # Device header + Block All button
                hdr = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
                info = self.gtk.Box.new(self.gtk.Orientation.VERTICAL, 1)
                info.set_hexpand(True)

                lc = clients_by_id.get(dev.device_id)
                title_txt = self._client_label(lc) if lc is not None else dev.name
                title_lbl = self.gtk.Label.new(title_txt)
                title_lbl.set_xalign(0.0)
                title_lbl.set_ellipsize(self.pango.EllipsizeMode.END)
                info.append(title_lbl)

                allowed_summary = (
                    "Allowed: " + ", ".join(dev.allowed_outputs)
                    if dev.allowed_outputs
                    else "Blocked (no outputs permitted)"
                )
                sub_lbl = self.gtk.Label.new(allowed_summary)
                sub_lbl.add_css_class("caption")
                if not dev.allowed_outputs:
                    sub_lbl.add_css_class("dim-label")
                sub_lbl.set_xalign(0.0)
                sub_lbl.set_wrap(True)
                info.append(sub_lbl)
                hdr.append(info)

                block_btn = self.gtk.Button.new_with_label("Block All")
                block_btn.set_sensitive(bool(dev.allowed_outputs))
                block_btn.set_tooltip_text(
                    f"Revoke all output permissions from {dev.name}"
                )
                block_btn.connect(
                    "clicked",
                    lambda _,
                    did=dev.device_id,
                    dname=dev.name: self._set_device_outputs(did, dname, []),
                )
                self.gtk_helper.add_cursor_effect(block_btn)
                hdr.append(block_btn)
                card.append(hdr)

                # Output checkboxes (all known outputs + any saved patterns/transient names)
                candidate_names: list[str] = []
                for out in self.outputs:
                    if out.name not in candidate_names:
                        candidate_names.append(out.name)
                for saved in dev.allowed_outputs:
                    if saved not in candidate_names:
                        candidate_names.append(saved)

                if candidate_names:
                    flow = self.gtk.FlowBox.new()
                    flow.set_selection_mode(self.gtk.SelectionMode.NONE)
                    flow.set_max_children_per_line(3)
                    flow.set_column_spacing(6)
                    flow.set_row_spacing(2)

                    out_meta = {o.name: o for o in self.outputs}
                    for out_name in candidate_names:
                        meta = out_meta.get(out_name)
                        if meta is not None and meta.transient:
                            label = f"{out_name} (transient)"
                        elif meta is None and out_name not in live_output_names:
                            label = f"{out_name} (rule)"
                        else:
                            label = out_name

                        chk = self.gtk.CheckButton.new_with_label(label)
                        chk.set_active(out_name in dev.allowed_outputs)
                        chk.connect(
                            "toggled",
                            lambda btn,
                            did=dev.device_id,
                            dname=dev.name,
                            oname=out_name: self._toggle_device_output(
                                did, dname, oname, btn.get_active()
                            ),
                        )
                        flow.insert(chk, -1)
                    card.append(flow)
                else:
                    no_out = self.gtk.Label.new("No active outputs reported by jff.")
                    no_out.add_css_class("caption")
                    no_out.add_css_class("dim-label")
                    no_out.set_xalign(0.0)
                    card.append(no_out)

                # Custom output / wildcard pattern entry (e.g. TRANSIENT-1 or TRANSIENT*)
                custom_row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
                entry = self.gtk.Entry.new()
                entry.set_placeholder_text("Output or glob (e.g. TRANSIENT*)")
                entry.set_hexpand(True)
                entry.connect(
                    "activate",
                    lambda e,
                    did=dev.device_id,
                    dname=dev.name: self._add_device_output_from_entry(did, dname, e),
                )
                custom_row.append(entry)

                allow_btn = self.gtk.Button.new_with_label("Allow")
                allow_btn.connect(
                    "clicked",
                    lambda _,
                    did=dev.device_id,
                    dname=dev.name,
                    e=entry: self._add_device_output_from_entry(did, dname, e),
                )
                self.gtk_helper.add_cursor_effect(allow_btn)
                custom_row.append(allow_btn)
                card.append(custom_row)

                self.device_outputs_box.append(card)

        def _render_device_menu(self) -> None:
            """One check button per phone: may it use the menu (off by default)."""
            signature = tuple((d.device_id, d.name, d.menu) for d in self.devices)
            if signature == self._menu_signature:
                return
            self._menu_signature = signature

            self._clear_box(self.device_menu_box)
            if not self.devices:
                lbl = self.gtk.Label.new("No paired phones yet.")
                lbl.add_css_class("caption")
                lbl.set_xalign(0.0)
                self.device_menu_box.append(lbl)
                return

            for dev in self.devices:
                chk = self.gtk.CheckButton.new_with_label(
                    f"{dev.name} [{dev.permissions}]"
                )
                chk.set_active(dev.menu)
                if dev.permissions != "control":
                    # a view-only phone is refused the menu's routes whatever this says
                    chk.set_tooltip_text(
                        f"{dev.name} is view-only: it needs control access to use the menu"
                    )
                chk.connect(
                    "toggled",
                    lambda btn, did=dev.device_id, dname=dev.name: self._set_device_menu(
                        did, dname, btn.get_active()
                    ),
                )
                self.device_menu_box.append(chk)

        def _render_security(self) -> None:
            self._render_device_outputs()
            self._render_device_menu()

            host = self.status_data.get("host") or "-"
            bind = self.status_data.get("bind_address") or "-"
            port = self.status_data.get("port") or 5000
            admin_port = self.status_data.get("admin_port") or self.admin_port
            fp = str(self.status_data.get("fingerprint") or "")
            bt = self.status_data.get("bluetooth") or {}

            if bt.get("enabled"):
                bt_state = (
                    f"active ({bt.get('active_links', 0)}/{bt.get('max_links', 0)} links, adapter {bt.get('adapter') or 'none'})"
                    if bt.get("registered")
                    else f"enabled, not registered (adapter {bt.get('adapter') or 'none'})"
                )
            else:
                bt_state = "disabled in jfremote.ini"

            fp_short = f"{fp[:24]}…{fp[-8:]}" if len(fp) > 36 else (fp or "-")
            self.server_info_label.set_text(
                f"HTTPS: https://{host}:{port} (bind {bind})\n"
                f"Admin: http://127.0.0.1:{admin_port}\n"
                f"Bluetooth: {bt_state}\n"
                f"Cert SHA-256: {fp_short}"
            )
            self.copy_fp_btn.set_sensitive(bool(fp))

            # Private apps list
            self._clear_box(self.private_apps_box)
            priv_apps = self.status_data.get("private_apps") or []
            if not priv_apps:
                lbl = self.gtk.Label.new("None configured.")
                lbl.add_css_class("caption")
                lbl.set_xalign(0.0)
                self.private_apps_box.append(lbl)
            else:
                for pat in priv_apps:
                    row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
                    lbl = self.gtk.Label.new(str(pat))
                    lbl.set_xalign(0.0)
                    lbl.set_hexpand(True)
                    row.append(lbl)

                    rm_btn = self.gtk.Button.new()
                    rm_btn.set_icon_name(
                        self.gtk_helper.icon_exist("window-close-symbolic")
                    )
                    rm_btn.set_tooltip_text(f"Remove '{pat}'")
                    rm_btn.connect(
                        "clicked",
                        lambda _, p=str(pat): self._remove_private_app(p),
                    )
                    self.gtk_helper.add_cursor_effect(rm_btn)
                    row.append(rm_btn)
                    self.private_apps_box.append(row)

            # Locked-out IPs
            self._clear_box(self.lockouts_box)
            locked = self.status_data.get("locked_ips") or []
            self.clear_locks_btn.set_sensitive(bool(locked))
            if not locked:
                lbl = self.gtk.Label.new("No locked-out addresses.")
                lbl.add_css_class("caption")
                lbl.set_xalign(0.0)
                self.lockouts_box.append(lbl)
            else:
                for item in locked:
                    ip = str(item.get("ip", "?"))
                    secs = int(item.get("seconds_left", 0))
                    row = self.gtk.Box.new(self.gtk.Orientation.HORIZONTAL, 6)
                    lbl = self.gtk.Label.new(f"{ip} ({secs}s remaining)")
                    lbl.set_xalign(0.0)
                    lbl.set_hexpand(True)
                    row.append(lbl)

                    btn = self.gtk.Button.new_with_label("Unlock")
                    btn.connect(
                        "clicked", lambda _, addr=ip: self._clear_lockouts(addr)
                    )
                    self.gtk_helper.add_cursor_effect(btn)
                    row.append(btn)
                    self.lockouts_box.append(row)

        def _render_log(self) -> None:
            text = (
                "\n".join(self.log_lines) if self.log_lines else "No log entries yet."
            )
            if text == self._last_log_text:
                return
            self._last_log_text = text
            buf = self.log_view.get_buffer()
            buf.set_text(text)
            end_iter = buf.get_end_iter()
            self.log_view.scroll_to_iter(end_iter, 0.0, False, 0.0, 1.0)

        # ------------------------------------------------------------------
        # Actions
        # ------------------------------------------------------------------

        def _post_and_notify(
            self, path: str, payload: dict[str, Any] | None, ok_message: str
        ) -> None:
            def worker():
                ok, res = self._admin_request("POST", path, payload)
                self.schedule_in_gtk_thread(
                    self._on_action_done, ok, ok_message if ok else str(res)
                )

            self.run_in_thread(worker)

        def _on_action_done(self, ok: bool, message: str) -> None:
            self.notify_send(
                title="JFRemote" if ok else "JFRemote Error",
                message=message,
                icon="emblem-ok-symbolic" if ok else "dialog-error-symbolic",
            )
            self.refresh_all(full=True)

        def _set_device_outputs(
            self, device_id: str, device_name: str, outputs: list[str]
        ) -> None:
            cleaned: list[str] = []
            for item in outputs:
                val = str(item or "").strip()
                if val and val not in cleaned:
                    cleaned.append(val)
            for dev in self.devices:
                if dev.device_id == device_id:
                    dev.allowed_outputs = list(cleaned)
                    break
            summary = ", ".join(cleaned) if cleaned else "none (all outputs blocked)"
            self._post_and_notify(
                f"/api/devices/{urllib.parse.quote(device_id, safe='')}/outputs",
                {"outputs": cleaned},
                f"{device_name} allowed outputs: {summary}.",
            )

        def _set_device_menu(
            self, device_id: str, device_name: str, allowed: bool
        ) -> None:
            # Rebuild from what the server says afterwards, so a refused change
            # does not leave the check button wrong.
            self._menu_signature = None
            self._post_and_notify(
                f"/api/devices/{urllib.parse.quote(device_id, safe='')}/menu",
                {"allowed": bool(allowed)},
                f"{device_name}: menu {'allowed' if allowed else 'blocked'}.",
            )

        def _toggle_device_output(
            self, device_id: str, device_name: str, output_name: str, enabled: bool
        ) -> None:
            dev = next((d for d in self.devices if d.device_id == device_id), None)
            current = list(dev.allowed_outputs) if dev is not None else []
            if enabled:
                if output_name not in current:
                    current.append(output_name)
            else:
                current = [o for o in current if o != output_name]
            self._set_device_outputs(device_id, device_name, current)

        def _add_device_output_from_entry(
            self, device_id: str, device_name: str, entry
        ) -> None:
            pattern = entry.get_text().strip()
            if not pattern:
                return
            entry.set_text("")
            self._toggle_device_output(device_id, device_name, pattern, True)

        def _toggle_pause(self) -> None:
            target = not self.paused
            self._post_and_notify(
                "/api/pause",
                {"paused": target},
                "Remote access paused (active sessions disconnected)."
                if target
                else "Remote access resumed.",
            )

        def _restore_desktop(self) -> None:
            self._post_and_notify(
                "/api/restore",
                {},
                "Restored monitor scales, panels, cursor size, and drags.",
            )

        def _kick_session(self, session_id: str) -> None:
            self._post_and_notify(
                f"/api/sessions/{urllib.parse.quote(session_id, safe='')}/kick",
                {},
                "Disconnected active stream.",
            )

        def _kick_all_sessions(self) -> None:
            self._post_and_notify(
                "/api/sessions/kick-all",
                {},
                "Disconnected all active phone sessions.",
            )

        def _kick_device(self, device_id: str, name: str) -> None:
            self._post_and_notify(
                f"/api/devices/{urllib.parse.quote(device_id, safe='')}/kick",
                {},
                f"Disconnected {name}.",
            )

        def _set_device_access(self, device_id: str, level: str) -> None:
            self._post_and_notify(
                f"/api/devices/{urllib.parse.quote(device_id, safe='')}/access",
                {"level": level},
                f"Device access changed to {level}.",
            )

        def _begin_rename(self, device_id: str) -> None:
            self._confirm_revoke_id = None
            self._renaming_device_id = device_id
            self._render_devices()

        def _cancel_rename(self) -> None:
            self._renaming_device_id = None
            self._render_devices()

        def _commit_rename(self, device_id: str, new_name: str) -> None:
            cleaned = new_name.strip()
            self._renaming_device_id = None
            if not cleaned:
                self._render_devices()
                return
            self._post_and_notify(
                f"/api/devices/{urllib.parse.quote(device_id, safe='')}/rename",
                {"name": cleaned},
                f"Renamed device to '{cleaned}'.",
            )

        def _revoke_clicked(self, device_id: str, name: str) -> None:
            if self._confirm_revoke_id != device_id:
                self._confirm_revoke_id = device_id
                self._render_devices()
                return
            self._confirm_revoke_id = None
            self._post_and_notify(
                f"/api/devices/{urllib.parse.quote(device_id, safe='')}/revoke",
                {},
                f"Revoked {name}.",
            )

        def _apply_cursor_size(self) -> None:
            size = self.cursor_spin.get_value_as_int()
            self._post_and_notify(
                "/api/settings/cursor-size",
                {"size": size},
                f"Phone cursor size set to {size}px.",
            )

        def _toggle_monitor(self, name: str) -> None:
            self._post_and_notify(
                f"/api/monitors/{urllib.parse.quote(name, safe='')}/toggle",
                {},
                f"Toggled monitor {name}.",
            )

        def _run_script(self, filename: str, label: str) -> None:
            self._post_and_notify(
                f"/api/scripts/{urllib.parse.quote(filename, safe='')}/run",
                {},
                f"Launched script: {label}",
            )

        def _add_private_app(self) -> None:
            pattern = self.private_entry.get_text().strip()
            if not pattern:
                return
            self.private_entry.set_text("")
            self._post_and_notify(
                "/api/private-apps",
                {"action": "add", "pattern": pattern},
                f"Added private app pattern '{pattern}'.",
            )

        def _remove_private_app(self, pattern: str) -> None:
            self._post_and_notify(
                "/api/private-apps",
                {"action": "remove", "pattern": pattern},
                f"Removed private app pattern '{pattern}'.",
            )

        def _clear_lockouts(self, ip: str | None) -> None:
            self._post_and_notify(
                "/api/lockouts/clear",
                {"ip": ip} if ip else {},
                f"Unlocked {ip}." if ip else "Cleared all IP lockouts.",
            )

        # ------------------------------------------------------------------
        # QR Pairing Flow
        # ------------------------------------------------------------------

        def _toggle_pair_mode(self) -> None:
            self._pair_view_only = not self._pair_view_only
            self.pair_mode_btn.set_label(
                "Mode: View Only" if self._pair_view_only else "Mode: Control"
            )

        def _start_pairing(self) -> None:
            self.pair_btn.set_sensitive(False)
            payload: dict[str, Any] = {"view_only": self._pair_view_only}
            if self.pair_host:
                payload["host"] = self.pair_host

            def worker():
                ok, res = self._admin_request("POST", "/api/pair", payload)
                self.schedule_in_gtk_thread(self._on_pairing_opened, ok, res)

            self.run_in_thread(worker)

        def _on_pairing_opened(self, ok: bool, res: Any) -> None:
            self.pair_btn.set_sensitive(True)
            if not ok or not isinstance(res, dict):
                self.notify_send(
                    title="JFRemote Pairing Error",
                    message=str(res),
                    icon="dialog-error-symbolic",
                )
                return

            uri = str(res.get("uri") or "")
            qr_data_uri = str(res.get("qr") or "")
            self._pair_expires = float(res.get("expires") or 0.0)

            info_parts = [
                f"{res.get('host')}:{res.get('port')} ({res.get('permissions', 'control')})"
            ]
            if res.get("bluetooth"):
                info_parts.append(f"BT {res['bluetooth']}")
            if res.get("bluetooth_missing"):
                info_parts.append("BT adapter missing")
            others = res.get("others") or []
            if others:
                info_parts.append(f"Other IPs: {', '.join(others)}")

            self.pair_info_label.set_text(" • ".join(info_parts))
            self.pair_uri_label.set_text(uri)
            self._set_qr_texture(qr_data_uri)
            self.pair_box.set_visible(True)
            self._update_pair_countdown()

            self._stop_pair_poll()
            self._pair_poll_source_id = self.glib.timeout_add_seconds(
                1, self._on_pair_poll_tick
            )

        @staticmethod
        def _qr_svg_to_rgba(svg: str, target: int) -> tuple[bytes, int]:
            """Rasterize the server's segno SVG into RGBA pixels.

            Done by hand so no SVG loader (gdk-pixbuf/librsvg) is needed. Returns
            (pixels, side_in_pixels); modules are scaled by a whole factor so the
            code stays sharp.
            """
            bg = re.search(r'fill="(#[0-9a-fA-F]{6})"\s+d="M0 0h(\d+)v(\d+)', svg)
            fg = re.search(r'stroke="(#[0-9a-fA-F]{6})"\s+d="([^"]+)"', svg)
            if not bg or not fg:
                raise ValueError("unrecognized QR SVG layout")
            size = int(bg.group(2))
            light = bytes.fromhex(bg.group(1)[1:]) + b"\xff"
            dark = bytes.fromhex(fg.group(1)[1:]) + b"\xff"

            grid = [[False] * size for _ in range(size)]
            x = y = 0.0
            for cmd, a, b in re.findall(
                r"([MmHh])\s*(-?[\d.]+)(?:[\s,]+(-?[\d.]+))?", fg.group(2)
            ):
                if cmd == "M":
                    x, y = float(a), float(b)
                elif cmd == "m":
                    x, y = x + float(a), y + float(b)
                else:  # "h" (a horizontal run of dark modules)
                    run = int(float(a))
                    row = int(y)
                    for col in range(int(x), int(x) + run):
                        grid[row][col] = True
                    x += run

            scale = max(1, target // size)
            out = bytearray()
            for row in grid:
                line = b"".join((dark if on else light) * scale for on in row)
                out += line * scale
            return bytes(out), size * scale

        def _set_qr_texture(self, data_uri: str) -> None:
            prefix = "data:image/svg+xml;base64,"
            if not data_uri.startswith(prefix):
                self.logger.warning(
                    "JFRemote sent no QR image (is 'segno' installed for jfremote?)"
                )
                self.qr_picture.set_paintable(None)
                return
            try:
                svg = base64.b64decode(data_uri[len(prefix) :]).decode("utf-8")
                pixels, side = self._qr_svg_to_rgba(svg, 196)
                texture = Gdk.MemoryTexture.new(
                    side,
                    side,
                    Gdk.MemoryFormat.R8G8B8A8,
                    GLib.Bytes.new(pixels),
                    side * 4,
                )
                self.qr_picture.set_size_request(side, side)
                self.qr_picture.set_paintable(texture)
            except Exception as exc:
                self.logger.error(f"Failed to render QR SVG: {exc}")
                self.qr_picture.set_paintable(None)

        def _update_pair_countdown(self) -> None:
            left = max(0, int(round(self._pair_expires - time.time())))
            mins, secs = divmod(left, 60)
            self.pair_state_label.set_text(
                f"Scan in jfconnect app ({mins}:{secs:02d} left)"
            )

        def _on_pair_poll_tick(self) -> bool:
            self._update_pair_countdown()
            self.run_in_thread(self._poll_pairing_worker)
            return True

        def _poll_pairing_worker(self) -> None:
            ok, res = self._admin_request("GET", "/api/pair")
            if ok and isinstance(res, dict):
                self.schedule_in_gtk_thread(self._on_pair_status, res)

        def _on_pair_status(self, data: dict[str, Any]) -> None:
            state = data.get("state")
            if state == "open":
                return

            self._stop_pair_poll()
            self.pair_box.set_visible(False)

            if state == "paired":
                dev = data.get("device") or {}
                self.notify_send(
                    title="JFRemote",
                    message=f"Paired {dev.get('name', 'phone')} ({dev.get('permissions', 'control')})",
                    icon="emblem-ok-symbolic",
                )
                self.refresh_all(full=True)
            elif state == "expired":
                self.notify_send(
                    title="JFRemote",
                    message="Pairing code expired.",
                    icon="dialog-warning-symbolic",
                )

        def _cancel_pairing(self) -> None:
            self._stop_pair_poll()
            self.pair_box.set_visible(False)
            self.run_in_thread(self._admin_request, "POST", "/api/pair/cancel", {})

        def _stop_pair_poll(self) -> None:
            if self._pair_poll_source_id is not None:
                self.glib.source_remove(self._pair_poll_source_id)
                self._pair_poll_source_id = None

        # ------------------------------------------------------------------
        # Clipboard Utilities
        # ------------------------------------------------------------------

        def _copy_to_clipboard(self, text: str, label: str) -> None:
            if not text:
                return
            display = Gdk.Display.get_default()
            if display is not None:
                display.get_clipboard().set(text)
                self.notify_send(
                    title="JFRemote",
                    message=f"{label} copied to clipboard.",
                    icon="edit-copy-symbolic",
                )

        def _copy_pair_uri(self) -> None:
            self._copy_to_clipboard(self.pair_uri_label.get_text(), "Pairing URI")

        def _copy_fingerprint(self) -> None:
            self._copy_to_clipboard(
                str(self.status_data.get("fingerprint") or ""),
                "TLS certificate fingerprint",
            )

        def _copy_log(self) -> None:
            self._copy_to_clipboard("\n".join(self.log_lines), "Auth log")

    return JFRemotePlugin
