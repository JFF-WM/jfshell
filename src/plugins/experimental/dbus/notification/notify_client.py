from src.shared.i18n import tr




def get_plugin_metadata(_):
    about = (
        "This plugin provides a page in the clock popover for viewing and "
        "managing recent desktop notifications, acting as a client to the "
        "D-Bus notification server plugin."
    )
    return {
        "id": "org.jfshell.plugin.notify_client",
        "name": "Notify Client",
        "version": "2.0.0",
        "enabled": True,
        "deps": ["notify_server", "css_generator", "calendar"],
        "description": about,
    }


def get_plugin_class():
    from ._utils import NotifyUtils
    from ._activate import activate_notification, close_for_apps
    from ._history_view import HistoryPage
    from src.plugins.core._base import BasePlugin

    PAGE_ID = "notifications"
    # Cleared notifications can come back during this time.
    UNDO_SECONDS = 6
    RELOAD_DELAY_MS = 200

    class NotificationPopoverPlugin(BasePlugin):
        def __init__(self, panel_instance):
            """
            Initializes the notification client plugin.

            Args:
                panel_instance: The main JFShell application instance.
            """
            super().__init__(panel_instance)

        def on_start(self):
            """
            Reads the settings, adds the page and follows the history.
            """
            self.notify_utils = NotifyUtils(self.obj)
            self.notification_server = self.plugins["notify_server"]
            self.max_notifications = self.setting(["max_notifications"])
            self.show_messages = self.setting(["show_messages"])
            # Sidebar button of the page in the clock popover (set by init_page).
            # notify_watcher shows and hides it.
            self.notification_button = None
            self.calendar = None
            self.page_root = None
            self.page_visible = False
            # What the page showed last, and what waits for its undo to pass
            self.history = []
            self.cleared = []
            self._undo_source = 0
            self._reload_source = 0
            self._monitor = None
            self.db_path = self.path_handler.get_data_path("db/notify/notifications.db")
            self.plugins["css_generator"].install_css("notify.css")
            self.init_page()
            self._watch_history()

        # ------------------------------------------------------- the history
        def _watch_history(self) -> None:
            """Follows the database, so an open page shows what arrives."""
            try:
                self._monitor = self.gio.File.new_for_path(self.db_path).monitor_file(
                    self.gio.FileMonitorFlags.NONE, None
                )
                self._monitor.connect("changed", self._on_history_changed)
            except self.glib.Error as e:
                self.logger.error(f"Error following the notifications: {e}")

        def _on_history_changed(self, *_) -> None:
            if self.page_visible and not self._reload_source:
                self._reload_source = self.glib.timeout_add(
                    RELOAD_DELAY_MS, self._reload
                )

        def _reload(self) -> bool:
            """Reads the history again and shows it."""
            self._reload_source = 0
            items = self.fetch_last_notifications()
            if items is not None:
                self.history = items
            self._show_history()
            return False

        def _show_history(self) -> None:
            gone = {item["id"] for item in self.cleared}
            self.page_root.show_history(
                [item for item in self.history if item["id"] not in gone]
            )

        def fetch_last_notifications(self, limit=None):
            """
            Fetch the last notifications from the database.

            Args:
                limit: Maximum number of notifications to retrieve.
            Returns:
                The notifications, the newest first, or None when the database
                could not be read.
            """
            limit_val = limit if limit is not None else self.max_notifications
            try:
                if not self.os.path.exists(self.db_path):
                    return []
                conn = self.sqlite3.connect(self.db_path, timeout=0.5)
                cursor = conn.cursor()
                limit_int = int(limit_val)
                cursor.execute(f"""
                    SELECT id, app_name, summary, body, app_icon, actions, hints, timestamp,
                           dbus_id
                    FROM notifications
                    ORDER BY timestamp DESC, id DESC
                    LIMIT {limit_int}
                """)
                rows = cursor.fetchall()
                conn.close()
                notifications = []
                for row in rows:
                    (
                        notification_id,
                        app_name,
                        summary,
                        body,
                        app_icon,
                        actions,
                        hints,
                        timestamp,
                        dbus_id,
                    ) = row
                    notifications.append(
                        {
                            "id": notification_id,
                            "app_name": app_name,
                            "summary": summary,
                            "body": body,
                            "app_icon": app_icon,
                            "actions": actions,
                            "hints": self.json.loads(hints) if hints else {},
                            "timestamp": timestamp,
                            "dbus_id": dbus_id,
                        }
                    )
                return notifications
            except Exception as e:
                self.logger.error(f"Error fetching notifications from database: {e}")
                return None

        def on_notification_click(self, notification):
            """
            Handle click action on a notification.

            Args:
                notification: The notification data dictionary.
            """
            self.logger.info(f"Notification clicked: {notification.get('id')}")
            try:
                server = getattr(self, "notification_server", None)
                emit_action = getattr(server, "emit_action", None)
                # Only a notification the app still holds open can take the
                # click; a stale id could even hit another app's notification.
                live = getattr(server, "notifications", None) or {}
                held = live.get(notification.get("dbus_id"))
                if not held or held.get("app_name") != notification.get("app_name"):
                    emit_action = None
                activate_notification(self, notification, emit_action=emit_action)
            except Exception as e:
                self.logger.error(f"Failed to open notification: {e}")
            self._close_popover()

        # ------------------------------------------------------------ clearing
        def clear_notifications(self, items) -> None:
            """Takes notifications off the page; they are deleted once the time to
            undo it has passed. None stands for the whole history."""
            self.commit_cleared()
            if items is None:  # also the ones too old to be on the page
                items = self.fetch_last_notifications(limit=-1)
            if not items:
                return
            self.cleared = items
            self._undo_source = self.glib.timeout_add_seconds(
                UNDO_SECONDS, self._on_undo_over
            )
            self.page_root.show_undo(len(items))
            self._show_history()

        def undo_clear(self) -> None:
            """Brings back what was cleared last."""
            self.cleared = []
            self._stop_undo()
            self._show_history()

        def _on_undo_over(self) -> bool:
            self._undo_source = 0
            self.commit_cleared()
            return False

        def _stop_undo(self) -> None:
            if self._undo_source:
                self.glib.source_remove(self._undo_source)
                self._undo_source = 0
            self.page_root.show_undo(0)

        def commit_cleared(self) -> None:
            """Deletes what was cleared from the database, for good."""
            items, self.cleared = self.cleared, []
            self._stop_undo()
            if not items:
                return
            gone = {item["id"] for item in items}
            self.history = [item for item in self.history if item["id"] not in gone]
            try:
                conn = self.sqlite3.connect(self.db_path)
                try:
                    conn.executemany(
                        "DELETE FROM notifications WHERE id = ?", [(i,) for i in gone]
                    )
                    conn.commit()
                    conn.isolation_level = None
                    conn.execute("VACUUM")
                finally:
                    conn.close()
            except Exception as e:
                self.logger.error(f"Error clearing notifications: {e}")
                return
            # The history no longer holds them: the apps can let go.
            close_for_apps(
                getattr(self, "notification_server", None),
                [i["dbus_id"] for i in items if i.get("dbus_id") is not None],
            )

        def init_page(self) -> None:
            """Build the page and add it to the clock popover's sidebar."""
            if "calendar" not in self.plugins:
                self.logger.error(
                    "Calendar plugin is not loaded. Cannot add Notifications page."
                )
                return
            self.calendar = self.plugins["calendar"]
            self.build_page()
            actual_icon = self.gtk_helper.icon_exist(
                "notifications-applet-symbolic",
                [
                    "notifications-applet-symbolic",
                    "org.gnome.Settings-notifications-symbolic",
                ],
            )
            added = self.calendar.add_page(
                PAGE_ID,
                [actual_icon, "preferences-system-notifications-symbolic"],
                tr("Notifications"),
                self.page_root,
                on_show=self.on_page_show,
                on_hide=self.on_page_hide,
            )
            if added:
                self.notification_button = self.calendar.pages[PAGE_ID]["button"]
                self.notification_button.add_css_class("notification-panel-button")

        def build_page(self) -> None:
            """Creates the notifications page."""
            self.page_root = HistoryPage(
                on_open=self.on_notification_click,
                on_clear=self.clear_notifications,
                on_undo=self.undo_clear,
                on_quiet=self.toggle_quiet,
                icon_of=self.notify_utils.load_icon,
                preview_of=self.notify_utils.load_picture,
                add_cursor=self.gtk_helper.add_cursor_effect,
            )
            self.page_root.show_quiet(not self.show_messages)
            # notify_icon follows this button
            self.dnd_toggle_btn = self.page_root.quiet_button

        def on_page_show(self) -> None:
            """The page became visible: show the history as it is now."""
            self.page_visible = True
            self.page_root.show_quiet(not self.show_messages)
            self._reload()

        def on_page_hide(self) -> None:
            self.page_visible = False
            self.page_root.fold()
            self.commit_cleared()

        def _close_popover(self) -> None:
            """Close the clock popover that hosts the notifications page."""
            popover = getattr(self.calendar, "popover_calendar", None)
            if popover:
                popover.popdown()

        def on_disable(self) -> None:
            """Take the page out of the clock popover."""
            if self._monitor:
                self._monitor.cancel()
            if self._reload_source:
                self.glib.source_remove(self._reload_source)
                self._reload_source = 0
            if self.page_root is not None:
                self.commit_cleared()
            if self.calendar:
                self.calendar.remove_page(PAGE_ID)
                self.notification_button = None

        def toggle_quiet(self) -> None:
            """Switches Do Not Disturb: notifications are kept without a pop-up."""
            self.show_messages = not self.show_messages
            self.set_plugin_setting(["show_messages"], self.show_messages)
            self.page_root.show_quiet(not self.show_messages)

    return NotificationPopoverPlugin
