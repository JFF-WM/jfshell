def get_plugin_metadata(panel_instance):
    container = panel_instance.config_handler.get_root_setting(
        ["org.jfshell.plugin.status_notifier", "panel"], "top-panel-center"
    )

    about = (
        "This plugin acts as a system tray client for jfshell.",
        "It uses D-Bus to communicate with applications that implement the",
        "StatusNotifierItem specification, allowing it to display their icons,",
        "tooltips, and context menus.",
    )

    return {
        "id": "org.jfshell.plugin.status_notifier",
        "name": "Systray",
        "version": "1.0.0",
        "enabled": True,
        "container": container,
        "index": 5,
        "deps": ["event_manager", "css_generator"],
        "description": about,
    }


def get_plugin_class():
    import asyncio
    import os
    from gi.repository import Gdk, Gio, GLib, Gtk  # pyright: ignore
    from src.plugins.core._base import BasePlugin
    from src.plugins.core._event_loop import get_global_loop
    from ._one_color import OneColorIcon, shape_of
    from ._service import StatusNotifierWatcher, WATCHER_BUS_NAME
    from ._tray_menu import TrayMenu

    class SystrayClientPlugin(BasePlugin):
        """
        System tray (StatusNotifierItem host).

        Interaction follows the SNI spec:
          * left click   -> Activate (falls back to the menu when the item
                            has none / is menu-only)
          * middle click -> SecondaryActivate
          * right click  -> the item's dbusmenu (ContextMenu if it has none)
          * scroll       -> Scroll

        Threading: D-Bus callbacks arrive on the asyncio loop thread, every
        widget is created/changed on the GTK thread via schedule_in_gtk_thread.
        """

        ICON_SIZE = 20
        OVERLAY_SIZE = 10

        def __init__(self, panel_instance):
            super().__init__(panel_instance)
            self.panel = panel_instance

        # ---------------------------------------------------------- startup
        def on_start(self):
            self.items = {}  # item_id -> StatusNotifierItem
            self.tray_button = {}  # item_id -> Gtk.Button
            self._rebuild_pending = set()
            self._themes_added = set()

            self._subscriptions = (
                ("tray_icon_name_updated", self.on_icon_updated),
                ("tray_icon_removed", self.on_tray_icon_removed),
            )
            for event, callback in self._subscriptions:
                self.ipc_server.add_event_subscriber(event, callback)

            container_id = "org.jfshell.plugin.status_notifier"
            default_container_name = "top_panel_box_systray"
            target_container_name, _ = self.panel.config_handler.get_plugin_container(
                default_container_name, container_id
            )
            # Configs written by older versions stored the previous default, which
            # is outside the systray area.
            if target_container_name == "top_panel_box_right":
                target_container_name = default_container_name
                self.panel.config_handler.set_root_setting(
                    [container_id, "container"], target_container_name
                )
            attr_name = target_container_name.replace("-", "_")
            target_container = getattr(self._panel_instance, attr_name, None)

            self.tray_box = self.gtk.Box(
                orientation=self.gtk.Orientation.HORIZONTAL, spacing=4
            )
            self.tray_box.add_css_class("tray-box")
            self.tray_box.set_valign(self.gtk.Align.CENTER)

            if target_container and hasattr(target_container, "prepend"):
                # Status icons go first, before the other buttons of the area.
                target_container.prepend(self.tray_box)
            elif target_container and hasattr(target_container, "append"):
                target_container.append(self.tray_box)
            else:
                self._panel_instance.top_panel_box_center.append(self.tray_box)

            self.main_widget = (self.tray_box, "append")

            self.notifier_watcher = StatusNotifierWatcher(
                WATCHER_BUS_NAME, self.panel
            )
            self.notifier_watcher.run_server_in_background()
            self.plugins["css_generator"].install_css("status-notifier.css")

        # ------------------------------------------------- event callbacks
        # These run on the asyncio thread: only hop to the GTK thread here.
        def on_icon_updated(self, message: dict):
            self.schedule_in_gtk_thread(self._apply_item_update, message["data"])

        def on_tray_icon_removed(self, message: dict):
            self.schedule_in_gtk_thread(
                self._remove_button, message["data"]["item_id"]
            )

        # ------------------------------------------------------ GTK thread
        def _apply_item_update(self, data: dict):
            item_id = data["item_id"]
            if self.notifier_watcher is None:
                return  # turned off in the meantime
            self.items[item_id] = data["item"]
            self._add_theme_path(data.get("icon_theme_path"))
            button = self.tray_button.get(item_id)
            if button is None:
                button = self._create_button(data)
            self._refresh_button(button, data)

        def _add_theme_path(self, path):
            """Apps like Steam/Dropbox ship icons in their own directory."""
            if not path or path in self._themes_added or not os.path.isdir(path):
                return
            display = Gdk.Display.get_default()
            if display:
                Gtk.IconTheme.get_for_display(display).add_search_path(path)
                self._themes_added.add(path)

        def _remove_button(self, item_id: str):
            button = self.tray_button.pop(item_id, None)
            self.items.pop(item_id, None)
            self._rebuild_pending.discard(item_id)
            if button is None:
                return
            button._tray_menu.destroy()  # pyright: ignore
            self.tray_box.remove(button)

        # ------------------------------------------------------------ icons
        def _pixmap_to_pixbuf(self, pixmap_data, size):
            """
            The smallest picture that is sharp at ``size`` device pixels.

            SNI pixmaps are ARGB32 in network byte order (bytes A,R,G,B);
            GdkPixbuf wants R,G,B,A. Passing the bytes through unchanged
            swapped the colour channels.
            """
            try:
                if not pixmap_data:
                    return None
                entries = [
                    e for e in pixmap_data if len(e) == 3 and e[0] > 0 and e[1] > 0
                ]
                if not entries:
                    return None
                entries.sort(key=lambda e: e[0])
                width, height, raw = next(
                    (e for e in entries if e[0] >= size), entries[-1]
                )
                argb = bytes(raw)
                if len(argb) != width * height * 4:
                    self.logger.warning("Tray pixmap has the wrong size, ignoring.")
                    return None
                rgba = bytearray(len(argb))
                rgba[0::4] = argb[1::4]
                rgba[1::4] = argb[2::4]
                rgba[2::4] = argb[3::4]
                rgba[3::4] = argb[0::4]
                return self.gdkpixbuf.Pixbuf.new_from_bytes(
                    GLib.Bytes.new(bytes(rgba)),
                    self.gdkpixbuf.Colorspace.RGB,
                    True,
                    8,
                    width,
                    height,
                    width * 4,
                )
            except Exception as e:
                self.logger.error(f"Failed to build tray pixmap: {e}")
                return None

        def _file_to_pixbuf(self, path, size):
            try:
                return self.gdkpixbuf.Pixbuf.new_from_file_at_size(path, size, size)
            except GLib.Error as e:
                self.logger.warning(f"Tray icon {path} not read: {e.message}")
                return None

        def _themed_to_pixbuf(self, theme, name, size, scale):
            """None for a symbolic icon, which GTK fills with the text colour."""
            if theme is None or name.endswith("-symbolic"):
                return None
            icon = theme.lookup_icon(
                name, None, size, scale, Gtk.TextDirection.NONE, Gtk.IconLookupFlags(0)
            )
            file = icon.get_file()
            path = file.get_path() if file is not None else None
            return self._file_to_pixbuf(path, size * scale) if path else None

        def _make_image(self, name, pixmap, size, fallback=True):
            """Icon name (or file path) if available, else the pixmap."""
            image = pixbuf = None
            scale = self.tray_box.get_scale_factor()
            if name:
                if os.path.isabs(name) and os.path.exists(name):
                    image = Gtk.Image.new_from_file(name)
                    pixbuf = self._file_to_pixbuf(name, size * scale)
                else:
                    display = Gdk.Display.get_default()
                    theme = Gtk.IconTheme.get_for_display(display) if display else None
                    if theme is None or theme.has_icon(name):
                        image = Gtk.Image.new_from_icon_name(name)
                        pixbuf = self._themed_to_pixbuf(theme, name, size, scale)
            if image is None:
                pixbuf = self._pixmap_to_pixbuf(pixmap, size * scale)
                if pixbuf is not None:
                    image = Gtk.Image.new_from_paintable(
                        Gdk.Texture.new_for_pixbuf(pixbuf)
                    )
            shape = shape_of(pixbuf) if pixbuf is not None else None
            if shape is not None:
                return OneColorIcon(shape, size)
            if image is None:
                if not fallback:
                    return None
                image = Gtk.Image.new_from_icon_name(
                    name or "application-x-executable-symbolic"
                )
            image.set_pixel_size(size)
            return image

        def _with_overlay(self, image, data: dict):
            """The icon, with the small one that some apps put on its corner."""
            badge = self._make_image(
                data.get("overlay_icon_name"),
                data.get("overlay_icon_pixmap"),
                self.OVERLAY_SIZE,
                fallback=False,
            )
            if badge is None:
                return image
            badge.add_css_class("tray-overlay")
            badge.set_halign(Gtk.Align.END)
            badge.set_valign(Gtk.Align.END)
            overlay = Gtk.Overlay(child=image)
            overlay.add_overlay(badge)
            return overlay

        def _refresh_button(self, button, data: dict):
            attention = data.get("status") == "NeedsAttention" and (
                data.get("attention_icon_name") or data.get("attention_icon_pixmap")
            )
            if attention:
                name, pixmap = (
                    data.get("attention_icon_name"),
                    data.get("attention_icon_pixmap"),
                )
                button.add_css_class("tray-attention")
            else:
                name, pixmap = data.get("icon_name"), data.get("icon_pixmap")
                button.remove_css_class("tray-attention")
            image = self._make_image(name, pixmap, self.ICON_SIZE)
            button.set_child(self._with_overlay(image, data))

            title, text = data.get("tooltip") or ("", "")
            tooltip = "\n".join(p for p in (title, text) if p)
            button.set_tooltip_text(tooltip or None)
            # Passive items are meant to be hidden by the host
            button.set_visible(data.get("status") != "Passive")

        # ----------------------------------------------------------- buttons
        def _create_button(self, data: dict):
            item_id = data["item_id"]
            button = Gtk.Button()
            button.add_css_class("flat")
            button.add_css_class("panel-menu-button")
            button.add_css_class("tray-icon")
            self.add_cursor_effect(button)
            button.connect("clicked", self._on_primary_click, item_id)

            for mouse_button, handler in (
                (2, self._on_middle_click),
                (3, self._on_secondary_click),
            ):
                gesture = Gtk.GestureClick.new()
                gesture.set_button(mouse_button)
                # The panel has actions of its own on these buttons.
                gesture.connect(
                    "pressed",
                    lambda g, *_: g.set_state(Gtk.EventSequenceState.CLAIMED),
                )
                gesture.connect("released", handler, item_id)
                button.add_controller(gesture)

            scroll = Gtk.EventControllerScroll.new(
                Gtk.EventControllerScrollFlags.VERTICAL
                | Gtk.EventControllerScrollFlags.DISCRETE
            )
            scroll.connect("scroll", self._on_scroll, item_id)
            button.add_controller(scroll)

            button._tray_menu = TrayMenu(  # pyright: ignore
                button,
                0,
                lambda entry, event: self._on_menu_event(item_id, entry, event),
                lambda submenu: self._open_submenu(item_id, submenu.menu_id),
            )

            data["item"].on_layout_changed = lambda i=item_id: (
                self.schedule_in_gtk_thread(self._on_layout_changed, i)
            )
            self.tray_button[item_id] = button
            self.tray_box.append(button)
            return button

        # ----------------------------------------------------------- clicks
        def _token_for(self, item) -> str:
            """Lets the app bring its window to the front, which a Wayland
            compositor only allows for a click."""
            if not item.takes_token:
                return ""
            try:
                context = Gdk.Display.get_default().get_app_launch_context()
                app = Gio.AppInfo.create_from_commandline(
                    "true", None, Gio.AppInfoCreateFlags.NONE
                )
                return context.get_startup_notify_id(app, []) or ""
            except Exception as e:
                self.logger.warning(f"No activation token: {e}")
                return ""

        def _on_primary_click(self, _button, item_id: str):
            item = self.items.get(item_id)
            if item is None:
                return
            if item.item_is_menu:
                self.run_in_async_task(self._show_menu(item_id))
            else:
                self.run_in_async_task(self._activate_or_menu(item_id, self._token_for(item)))

        async def _activate_or_menu(self, item_id: str, token: str):
            item = self.items.get(item_id)
            if item is None:
                return
            await item.provide_token(token)
            if not await item.activate(0, 0):
                await self._show_menu(item_id)

        def _on_middle_click(self, _gesture, _n_press, _x, _y, item_id: str):
            if item := self.items.get(item_id):
                self.run_in_async_task(item.secondary_activate(0, 0))

        def _on_secondary_click(self, _gesture, _n_press, _x, _y, item_id: str):
            self.run_in_async_task(self._show_menu(item_id))

        def _on_scroll(self, _controller, _dx, dy, item_id: str):
            if item := self.items.get(item_id):
                self.run_in_async_task(item.scroll(int(dy), "vertical"))
            return True

        # ------------------------------------------------------------- menus
        async def _show_menu(self, item_id: str):
            """Fetch the menu (asyncio thread), then show it (GTK thread)."""
            item = self.items.get(item_id)
            if item is None:
                return
            try:
                layout = await item.fetch_menu_layout()
            except Exception as e:
                self.logger.error(f"Failed to fetch menu for {item_id}: {e}")
                layout = []
            if not layout:
                # No dbusmenu: let the app draw its own context menu.
                await item.context_menu(0, 0)
                return
            self.schedule_in_gtk_thread(self._show_layout, item_id, 0, layout)

        def _show_layout(self, item_id: str, menu_id: int, layout):
            """Fills the menu, or a submenu of it, and opens it."""
            button = self.tray_button.get(item_id)
            if button is None:
                return
            menu = button._tray_menu  # pyright: ignore
            if menu_id:
                menu = menu.submenu(menu_id)
            if menu is None:
                return
            if layout is not None:
                menu.show_layout(layout)
            menu.open()

        def _open_submenu(self, item_id: str, menu_id: int):
            if item := self.items.get(item_id):
                self.run_in_async_task(self._fetch_submenu(item, menu_id))

        async def _fetch_submenu(self, item, menu_id: int):
            """Many apps fill a submenu only when it is about to open."""
            try:
                layout = await item.fetch_menu_layout(menu_id)
            except Exception as e:
                self.logger.warning(f"Submenu of {item.item_id} not read: {e!r}")
                layout = None  # shows what came with the whole menu
            self.schedule_in_gtk_thread(
                self._show_layout, item.item_id, menu_id, layout
            )

        def _on_menu_event(self, item_id: str, entry: int, event: str):
            item = self.items.get(item_id)
            if item is None:
                return
            token = self._token_for(item) if event == "clicked" else ""
            self.run_in_async_task(item.menu_event(entry, event, token))

        def _on_layout_changed(self, item_id: str):
            """The menu changed while it is open: refresh it (debounced)."""
            button = self.tray_button.get(item_id)
            if button is None or not button._tray_menu.is_visible():
                return  # menus are fetched fresh on every open
            if item_id in self._rebuild_pending:
                return
            self._rebuild_pending.add(item_id)
            self.run_in_async_task(self._refresh_open_menu(item_id))

        async def _refresh_open_menu(self, item_id: str):
            try:
                await asyncio.sleep(0.25)  # debounce bursts of LayoutUpdated
                item = self.items.get(item_id)
                if item is None:
                    return
                layout = await item.fetch_menu_layout(about_to_show=False)
                self.schedule_in_gtk_thread(self._update_open_menu, item_id, layout)
            except Exception as e:
                self.logger.error(f"Menu refresh failed for {item_id}: {e!r}")
            finally:
                self._rebuild_pending.discard(item_id)

        def _update_open_menu(self, item_id: str, layout: list):
            button = self.tray_button.get(item_id)
            if button is not None and button._tray_menu.is_visible():
                button._tray_menu.show_layout(layout)

        # --------------------------------------------------------- lifecycle
        def on_disable(self):
            """Gives the tray's name back, for another tray or the next start."""
            watcher = getattr(self, "notifier_watcher", None)
            if watcher is None:
                return
            self.notifier_watcher = None
            get_global_loop().call_soon_threadsafe(watcher.close)
            for event, callback in self._subscriptions:
                callbacks = self.ipc_server.event_subscribers.get(event, [])
                if callback in callbacks:
                    callbacks.remove(callback)
            for item_id in list(self.tray_button):
                self._remove_button(item_id)

        def on_stop(self):
            self.logger.info("SystrayClientPlugin has stopped.")

        def on_reload(self):
            self.logger.info("SystrayClientPlugin has been reloaded.")

        def on_cleanup(self):
            self.logger.info("SystrayClientPlugin is cleaning up resources.")

    return SystrayClientPlugin
