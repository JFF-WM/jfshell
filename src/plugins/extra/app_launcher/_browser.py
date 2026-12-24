from gi.repository import Gtk, Adw, WebKit, Gdk

from src.shared.i18n import tr



class FlathubBrowser(Gtk.ApplicationWindow):
    """Dedicated WebKit window for Flathub with SPA-aware installation detection."""

    def __init__(self, plugin, **kwargs):
        super().__init__(title=tr("Flathub Store"), **kwargs)
        self.plugin = plugin
        self.set_default_size(1100, 800)

        self.main_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_child(self.main_vbox)

        self.header_bar = Adw.HeaderBar()
        self.main_vbox.append(self.header_bar)

        nav_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        nav_box.add_css_class("linked")

        self.btn_back = Gtk.Button.new_from_icon_name("go-previous-symbolic")
        self.btn_back.connect("clicked", lambda *_: self.webview.go_back())
        self.btn_forward = Gtk.Button.new_from_icon_name("go-next-symbolic")
        self.btn_forward.connect("clicked", lambda *_: self.webview.go_forward())
        self.btn_home = Gtk.Button.new_from_icon_name("go-home-symbolic")
        self.btn_home.connect(
            "clicked", lambda *_: self.webview.load_uri("https://flathub.org")
        )

        nav_box.append(self.btn_back)
        nav_box.append(self.btn_forward)
        nav_box.append(self.btn_home)
        self.header_bar.pack_start(nav_box)

        self.btn_reload = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self.btn_reload.connect("clicked", lambda *_: self.webview.reload())
        self.header_bar.pack_end(self.btn_reload)

        for btn in [self.btn_back, self.btn_forward, self.btn_home, self.btn_reload]:
            self._add_cursor_hover(btn, "pointer")

        self.webview = WebKit.WebView()

        # Intercept actual downloads (.flatpakref)
        self.webview.connect("decide-policy", self._on_decide_policy)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_child(self.webview)
        self.main_vbox.append(scrolled)

        self.webview.load_uri("https://flathub.org")

    def _add_cursor_hover(self, widget, cursor_name):
        controller = Gtk.EventControllerMotion.new()

        def on_enter(controller, x, y):
            widget.set_cursor(Gdk.Cursor.new_from_name(cursor_name, None))

        def on_leave(controller):
            widget.set_cursor(None)

        controller.connect("enter", on_enter)
        controller.connect("leave", on_leave)
        widget.add_controller(controller)

    def _on_decide_policy(self, webview, decision, decision_type):
        if decision_type == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
            nav_action = decision.get_navigation_action()
            uri = nav_action.get_request().get_uri()

            if uri.endswith(".flatpakref") or "dl.flathub.org" in uri:
                app_id = (
                    uri.split("/")[-1]
                    .replace(".flatpakref", "")
                    .replace("flatpak+", "")
                )
                hit_data = {
                    "id": app_id,
                    "name": app_id.split(".")[-1].capitalize(),
                    "remote": True,
                }

                try:
                    self.plugin.menu_handler.pkg_helper.install_flatpak(hit_data)
                except Exception as e:
                    self.plugin.logger.error(f"Install trigger failed: {e}")

                decision.ignore()
                return True
        return False
