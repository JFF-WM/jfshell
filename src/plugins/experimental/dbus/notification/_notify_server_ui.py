def get_plugin_metadata(_):
    """
    Metadata for the Notify Server UI plugin.
    """
    about = """
            This module provides the user-facing graphical interface (UI)
            for the notification server, responsible for rendering ephemeral
            pop-up notifications on the desktop.
            """
    return {
        "id": "org.jfshell.plugin.notify_server_ui",
        "name": "Notify Server UI",
        "version": "1.0.1",
        "enabled": True,
        "deps": ["top_panel", "notify_client"],
        "description": about,
    }


def get_plugin_class():
    """
    Returns the UI plugin class.
    """
    import mimetypes
    import os
    import subprocess

    from src.core.panel_mode import is_single_mode
    from src.plugins.core._base import BasePlugin
    from src.shared.beside_clock import place_beside_clock
    from ._utils import NotifyUtils
    from ._activate import activate_notification, waits_for_answer
    from ._files import target_of
    from ._popup_view import PopupCard, PopupStack

    # Older ones make room; they stay in the history.
    MAX_CARDS = 4
    MAX_HEIGHT = 640

    class UI(BasePlugin):
        """
        GTK4 LayerShell based UI for desktop notifications.
        """

        def __init__(self, panel_instance) -> None:
            """
            Initializes the UI component and the notification utilities.
            """
            super().__init__(panel_instance)
            self.panel = panel_instance
            self.notify_utils = NotifyUtils(self.panel)
            self.active_popups = {}  # id -> card
            self.window = None
            self.stack = None
            self.server = None  # set by the NotificationDaemon that owns us

        def on_start(self):
            # Lifecycle initialization
            self.notify_reload_config()

        def notify_reload_config(self):
            """
            Reloads configuration settings for notifications and DND mode.
            """
            self.show_messages = self.get_root_setting(
                ["org.jfshell.plugin.notify_client", "show_messages"], True
            )
            self.timeout = self.get_root_setting(
                ["org.jfshell.plugin.notify_client", "server_timeout"], 10
            )

        def _get_server(self):
            return self.server

        def dismiss_notification(self, notification_id, reason=2, notify_app=True):
            """Close the toast. reason: 1 expired, 2 dismissed by the user.

            ``notify_app`` says whether the app is told that the notification
            closed (NotificationClosed). It is not when the toast only timed out.
            """
            card = self.active_popups.pop(notification_id, None)
            if card is None:
                return False  # already closed
            self.stack.drop(card)
            if self.active_popups:
                self._fit_window()
            else:
                self.window.destroy()
                self.window = self.stack = None

            server = self._get_server()
            if server and notify_app:
                server.emit_closed(notification_id, reason)
            return False

        def _expire_notification(self, notification_id):
            # The toast goes away but the notification stays in the panel
            # history, and a click there must still reach the app. An app that
            # was told it closed (Firefox, for a web notification) forgets it
            # and ignores that click, so it is told when the history drops it.
            return self.dismiss_notification(
                notification_id, reason=1, notify_app=False
            )

        def on_card_clicked(self, notification):
            nid = notification.get("id", 0)
            server = self._get_server()
            try:
                activate_notification(
                    self,
                    notification,
                    emit_action=server.emit_action if server else None,
                )
            except Exception as e:
                self.logger.error(f"Failed to open notification {nid}: {e}")
            self.dismiss_notification(nid)

        def on_action_clicked(self, action_id, nid):
            try:
                server = self._get_server()
                if server:
                    server.emit_action(nid, action_id)
            except Exception as e:
                self.logger.error(f"Failed to invoke action {action_id}: {e}")
            self.dismiss_notification(nid)

        def on_file_clicked(self, what, path, nid):
            """The buttons of a saved file."""
            if what == "copy":
                self.run_in_thread(self._copy_picture, path)
                return
            self.cmd.open_url(
                target_of(path) if what == "open" else os.path.dirname(path)
            )
            self.dismiss_notification(nid)

        def _copy_picture(self, path):
            """Thread: wl-copy, since a popup without the keyboard may not copy."""
            kind = mimetypes.guess_type(path)[0] or "image/png"
            try:
                with open(path, "rb") as picture:
                    subprocess.run(
                        ["wl-copy", "--type", kind],
                        stdin=picture,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=10,
                        check=True,
                    )
            except (OSError, subprocess.SubprocessError) as e:
                self.logger.error(f"Could not copy {path}: {e}")

        def _place_at_top(self, window, box):
            """At the top; jff centers what is anchored to one edge only."""
            edge = self.layer_shell.Edge
            self.layer_shell.set_anchor(window, edge.TOP, True)
            # FIXME: remove this hardcoded value at some point
            top = self.setting(["popup_position_y"]) + 8
            self.layer_shell.set_margin(window, edge.TOP, top)
            box.set_margin_start(10)
            box.set_margin_end(10)

        def _open_window(self):
            """One window for all cards, above the clock of the single panel or at
            the top of the focused output."""
            single = is_single_mode(self.panel)
            self.stack = PopupStack(newest_last=single)
            self.window = self.gtk.Window()
            self.window.add_css_class("notify-window")
            self.layer_shell.init_for_window(self.window)
            self.layer_shell.set_layer(self.window, self.layer_shell.Layer.TOP)
            if single:
                place_beside_clock(
                    self.layer_shell, self.window, self.stack, self.config_handler
                )
            else:
                self._place_at_top(self.window, self.stack)
            self.window.set_child(self.stack)

        def show_popup(self, notification):
            """Shows a new notification, or the new text of one that is showing."""
            self.notify_reload_config()
            if not self.show_messages:
                return
            nid = notification.get("id", 0)
            stays = waits_for_answer(notification)
            card = PopupCard(
                notification,
                width=self.setting(["popup_width"]),
                seconds=None if stays else self.timeout,
                icon_of=self.notify_utils.load_icon,
                preview_of=self.notify_utils.load_picture,
                on_open=lambda: self.on_card_clicked(notification),
                on_action=lambda key: self.on_action_clicked(key, nid),
                on_file=lambda what, path: self.on_file_clicked(what, path, nid),
                on_close=lambda: self.dismiss_notification(nid),
                on_expire=lambda: self._expire_notification(nid),
            )
            if self.window is None:
                self._open_window()
            self.stack.add(card, instead_of=self.active_popups.get(nid))
            self.active_popups[nid] = card
            self._fit_window()
            self.window.present()
            while len(self.active_popups) > 1 and (
                len(self.active_popups) > MAX_CARDS or self.stack.height() > MAX_HEIGHT
            ):
                self._expire_notification(self._first_to_go())

        def _fit_window(self):
            """As small as its cards allow."""
            self.window.set_default_size(self.setting(["popup_width"]), 1)

        def _first_to_go(self):
            """The oldest card, an urgent one only when all are urgent."""
            ids = list(self.active_popups)[:-1]
            for nid in ids:
                if not waits_for_answer(self.active_popups[nid].notification):
                    return nid
            return ids[0]

    return UI
