
from src.shared.i18n import tr

from ._apps import dock_desktop_id
from ._package_manager import PackageHelper


class AppMenuHandler:
    """Manages the application context menu logic and actions.

    Attributes:
        plugin (Any): Reference to the main plugin instance.
        logger (Any): Logger instance from the plugin.
        pkg_helper (PackageHelper): Helper for distribution package tasks.
    """

    def __init__(self, plugin):
        """Initializes the menu handler and discovery helper.

        Args:
            plugin: The AppLauncher plugin instance.
        """
        self.plugin = plugin
        self.logger = plugin.logger
        self.pkg_helper = PackageHelper(self.plugin)

    def dock_items(self) -> list:
        """The launchers of the dock."""
        config = self.plugin.get_root_setting([self.plugin.dockbar_id], {})
        apps = config.get("app") or []
        apps = list(apps.values()) if isinstance(apps, dict) else apps
        return [item for item in apps if isinstance(item, dict)]

    def open(self, widget, app):
        """Shows the menu of an app at the widget that was clicked.

        Args:
            widget: The tile or row of the app.
            app: The app, as the scanner gives it.
        """
        gtk = self.plugin.gtk
        app_id, name = app.get_id(), app.get_name()
        popover = gtk.Popover()
        popover.add_css_class("launcher-menu")
        box = gtk.Box(orientation=gtk.Orientation.VERTICAL, spacing=2)

        def add(icon, text, callback, *args):
            line = gtk.Box(spacing=10)
            line.append(gtk.Image.new_from_icon_name(icon))
            line.append(gtk.Label(label=text, xalign=0))
            button = gtk.Button()
            button.set_child(line)
            button.add_css_class("launcher-menu-item")
            button.connect("clicked", callback, *args, popover)
            self.plugin.gtk_helper.add_cursor_effect(button)
            box.append(button)

        pinned = app_id in self.plugin.pinned_ids()
        add(
            "tabler-pin-symbolic",
            tr("Unpin") if pinned else tr("Pin"),
            self.toggle_pin,
            app_id,
        )
        if pinned:
            add(
                "tabler-chevron-left-symbolic",
                tr("Move to the start"),
                self.pin_first,
                app_id,
            )
        if any(dock_desktop_id(item) == app_id for item in self.dock_items()):
            add(
                "tabler-layout-bottombar-symbolic",
                tr("Remove from the dock"),
                self.remove_from_dockbar,
                app_id,
            )
        else:
            add(
                "tabler-layout-bottombar-symbolic",
                tr("Add to the dock"),
                self.add_to_dockbar,
                name,
                app_id,
            )
        add(
            "tabler-pencil-symbolic",
            tr("Open its .desktop file"),
            self.open_desktop_file,
            app_id,
        )
        if app_id in self.plugin.ignored_ids():
            add(
                "tabler-eye-symbolic",
                tr("Stop hiding"),
                self.unignore_app,
                app_id,
            )
        else:
            add("tabler-eye-off-symbolic", tr("Hide"), self.ignore_app, app_id)
        if self.pkg_helper.is_supported():
            add(
                "tabler-trash-symbolic",
                tr("Uninstall"),
                self.on_uninstall_clicked,
                app_id,
            )

        popover.set_child(box)
        popover.set_parent(widget)
        popover.set_has_arrow(False)

        def forget_menu():
            popover.unparent()
            self.plugin.show_apps()
            return False

        # Once the click is handled: the page may drop the tile the menu is on.
        popover.connect("closed", lambda _p: self.plugin.glib.idle_add(forget_menu))
        popover.popup()

    def toggle_pin(self, _button, app_id, popover):
        """Pins an app to the first page, or takes it off."""
        pins = self.plugin.pinned_ids()
        pins = [p for p in pins if p != app_id] if app_id in pins else pins + [app_id]
        self.plugin.set_plugin_setting(["pinned"], pins)
        popover.popdown()

    def pin_first(self, _button, app_id, popover):
        """Moves a pinned app to the start."""
        pins = [app_id] + [p for p in self.plugin.pinned_ids() if p != app_id]
        self.plugin.set_plugin_setting(["pinned"], pins)
        popover.popdown()

    def ignore_app(self, button, desktop_file, popover):
        """Adds the desktop file to the ignored list."""
        ignored = self.plugin.get_plugin_setting(["behavior", "ignored_apps"], [])
        if desktop_file not in ignored:
            ignored.append(desktop_file)
            self.plugin.set_plugin_setting(["behavior", "ignored_apps"], ignored)
        popover.popdown()

    def unignore_app(self, button, desktop_file, popover):
        """Removes the desktop file from the ignored list."""
        ignored = self.plugin.get_plugin_setting(["behavior", "ignored_apps"], [])
        if desktop_file in ignored:
            ignored.remove(desktop_file)
            self.plugin.set_plugin_setting(["behavior", "ignored_apps"], ignored)
        popover.popdown()

    def on_uninstall_clicked(self, button, desktop_file, popover):
        """Handler for the uninstall menu entry.

        Args:
            button: The Gtk.Button clicked.
            desktop_file: The identifier for the package.
            popover: The menu popover to close.
        """
        self.logger.info(f"AppLauncher: Uninstall button clicked for {desktop_file}")
        self.pkg_helper.uninstall(desktop_file)
        popover.popdown()
        if self.plugin.popover_launcher:
            self.plugin.popover_launcher.popdown()

    def add_to_dockbar(self, button, name, desktop_file, popover):
        """Adds an application to the dockbar settings.

        Args:
            button: The Gtk.Button clicked.
            name: The display name of the application.
            desktop_file: The .desktop file name.
            popover: The menu popover to close.
        """
        import os

        wclass = os.path.splitext(desktop_file)[0]
        entry = {
            "id": name,
            "cmd": f"gtk-launch {desktop_file.split('.desktop')[0]}",
            "icon": wclass,
            "app_id": wclass,
            "wclass": wclass,
            "desktop_file": desktop_file,
            "name": name,
            "initial_title": name,
        }
        config = self.plugin.get_root_setting([self.plugin.dockbar_id], {})
        apps = config.get("app")
        if apps is None:
            # First pin: keep the launchers the old dockbar had.
            apps = self.plugin.get_root_setting(["org.jfshell.plugin.dockbar", "app"], [])

        if isinstance(apps, dict):
            apps = list(apps.values())

        apps.append(entry)
        config["app"] = apps
        self.plugin.config_handler.set_root_setting([self.plugin.dockbar_id], config)
        popover.popdown()

    def remove_from_dockbar(self, button, desktop_file, popover):
        """Removes an application from the dockbar settings."""
        config = self.plugin.get_root_setting([self.plugin.dockbar_id], {})
        apps = config.get("app", [])
        if isinstance(apps, dict):
            apps = list(apps.values())
        remaining = [
            v
            for v in apps
            if not (isinstance(v, dict) and dock_desktop_id(v) == desktop_file)
        ]
        if len(remaining) != len(apps):
            config["app"] = remaining
            self.plugin.config_handler.set_root_setting(
                [self.plugin.dockbar_id], config
            )
        popover.popdown()

    def open_desktop_file(self, button, desktop_file, popover):
        """Attempts to open the desktop file in a local text editor."""
        import os
        import shlex
        import shutil

        locations = [
            "/usr/share/applications/",
            self.plugin.os.path.expanduser("~/.local/share/applications/"),
            self.plugin.os.path.expanduser(
                "~/.local/share/flatpak/exports/share/applications/"
            ),
            "/var/lib/flatpak/exports/share/applications/",
        ]
        target = next(
            (
                os.path.join(l, desktop_file)
                for l in locations
                if os.path.exists(os.path.join(l, desktop_file))
            ),
            None,
        )

        if target:
            for editor in ("gedit", "gnome-text-editor", "kate", "code"):
                if shutil.which(editor):
                    self.plugin.cmd.run(shlex.join([editor, target]))
                    break
            else:
                self.plugin.cmd.run(shlex.join(["xdg-open", os.path.dirname(target)]))
        popover.popdown()
