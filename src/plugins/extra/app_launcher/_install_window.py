"""The window of a Flathub app: what it is, what it may do, and its Install button."""

import codecs
import fcntl
import os
import pty
import struct
import subprocess
import termios
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests
from gi.repository import Gdk, GLib, Gtk, Pango



from src.shared.i18n import tr

from ._store_info import (
    Progress,
    accesses,
    age_words,
    count_words,
    is_verified,
    licence_words,
    paragraphs,
    screenshots,
    size_words,
)

API = "https://flathub.org/api/v2"
SIDE_WIDTH = 230
PICTURE_HEIGHT = 340
THUMB = (96, 58)
PULSE_MS = 120


def _label(text="", css="", wrap=False):
    label = Gtk.Label(label=text, xalign=0)
    if css:
        label.add_css_class(css)
    if wrap:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    else:
        label.set_ellipsize(Pango.EllipsizeMode.END)
    return label


def _icon(name, size):
    return Gtk.Image(icon_name=f"tabler-{name}-symbolic", pixel_size=size)


def _clear(box):
    while (child := box.get_first_child()) is not None:
        box.remove(child)


class FlatpakInstallWindow:
    """
    The app, its Install button and the facts stay on the left; pictures, permissions
    and the description scroll on the right. The button turns into the progress bar.

    Closing the window does not stop an installation: a notification tells its end.
    """

    def __init__(self, app_launcher, hit_data: dict, app_id: str):
        self.app_launcher = app_launcher
        self.app_id = app_id
        self.name = hit_data.get("name") or app_id
        self.closed = False
        self.shots, self.shown_shot = [], 0
        self.pictures = {}  # address -> texture
        self.progress = Progress()
        self.pool = ThreadPoolExecutor(max_workers=4)

        self.window = Gtk.Window(title=self.name)
        self.window.set_name("jfshell-installer")
        self.window.set_default_size(900, 640)
        # No bar of its own: the left column moves the window.
        self.window.set_titlebar(Gtk.Box(visible=False))
        self.window.connect("close-request", self._on_close)
        keys = Gtk.EventControllerKey()
        # Before the arrow keys move the focus
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.window.add_controller(keys)

        columns = Gtk.Box()
        columns.append(Gtk.WindowHandle(child=self._build_side(hit_data)))
        columns.append(self._build_page(hit_data))
        close = Gtk.Button(child=_icon("x", 16), tooltip_text=tr("Close"))
        close.add_css_class("store-close")
        close.set_halign(Gtk.Align.END)
        close.set_valign(Gtk.Align.START)
        close.connect("clicked", lambda _b: self.window.close())
        overlay = Gtk.Overlay(child=columns)
        overlay.add_overlay(close)
        self.window.set_child(overlay)

        self._load()
        self.window.present()
        self.install_btn.grab_focus()

    # The left column

    def _build_side(self, hit):
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.add_css_class("store-side")
        side.set_size_request(SIDE_WIDTH, -1)

        path = hit.get("_local_icon")
        self.icon = Gtk.Image(pixel_size=80, halign=Gtk.Align.START)
        if path and os.path.exists(path):
            self.icon.set_from_file(path)
        else:
            self.icon.set_from_icon_name("tabler-apps-symbolic")
        name = _label(self.name, "store-name", wrap=True)
        self.developer = _label(hit.get("developer_name") or "", "store-dim")
        self.verified = _icon("rosette-discount-check", 15)
        self.verified.add_css_class("store-verified")
        self.verified.set_tooltip_text(tr("Published by its developer"))
        self.verified.set_visible(False)
        author = Gtk.Box(spacing=5)
        author.append(self.developer)
        author.append(self.verified)

        self.install_btn = Gtk.Button(label=tr("Install"))
        self.install_btn.add_css_class("store-install")
        self.install_btn.connect("clicked", self._on_install_clicked)
        self.open_btn = Gtk.Button(label=tr("Open"))
        self.open_btn.add_css_class("store-install")
        self.open_btn.connect("clicked", self._launch_app)
        self.bar = Gtk.ProgressBar(valign=Gtk.Align.FILL)
        self.bar_label = Gtk.Label(label=tr("Preparing…"))
        bar = Gtk.Overlay(child=self.bar)
        bar.add_css_class("store-progress")
        bar.add_overlay(self.bar_label)
        self.action = Gtk.Stack()
        for key, widget in (
            ("install", self.install_btn),
            ("progress", bar),
            ("open", self.open_btn),
        ):
            self.action.add_named(widget, key)

        self.for_me = Gtk.ToggleButton(label=tr("Only for me"), active=True)
        self.for_all = Gtk.ToggleButton(label=tr("Everyone"), group=self.for_me)
        self.for_me.set_tooltip_text(tr("In your home folder, without a password"))
        self.for_all.set_tooltip_text(tr("For every user, may ask for a password"))
        self.scope = Gtk.Box(homogeneous=True)
        self.scope.add_css_class("store-scope")
        self.scope.append(self.for_me)
        self.scope.append(self.for_all)
        self.message = _label("", "store-message", wrap=True)
        self.message.set_selectable(True)
        self.message.set_visible(False)

        self.facts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        self.facts.add_css_class("store-facts")
        for widget in (
            self.icon,
            name,
            author,
            self.action,
            self.scope,
            self.message,
            self.facts,
        ):
            side.append(widget)
        return side

    def _show_facts(self, data, summary, stats):
        release = (data.get("releases") or [{}])[0]
        when = release.get("timestamp") or summary.get("timestamp")
        for title, value in (
            (tr("Download"), size_words(summary.get("download_size"))),
            (tr("Installed"), size_words(summary.get("installed_size"))),
            (tr("Version"), release.get("version")),
            (tr("Updated"), age_words(when, datetime.now())),
            (tr("Installs"), count_words(stats.get("installs_total"))),
            (tr("Licence"), licence_words(data.get("project_license"))),
        ):
            if not value:
                continue
            row = Gtk.Box(spacing=12)
            row.append(_label(title, "store-dim"))
            text = _label(str(value))
            text.set_xalign(1)
            text.set_hexpand(True)
            text.set_tooltip_text(str(value))
            row.append(text)
            self.facts.append(row)

    # The right column

    def _build_page(self, hit):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.add_css_class("store-page")

        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN)
        self.picture.set_size_request(-1, PICTURE_HEIGHT)
        self.picture.add_css_class("store-picture")
        self.picture.set_overflow(Gtk.Overflow.HIDDEN)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_: self._step_shot(1))
        self.picture.add_controller(click)
        self.thumbs = Gtk.Box(spacing=8)
        strip = Gtk.ScrolledWindow(child=self.thumbs)
        strip.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.gallery = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.gallery.add_css_class("store-gallery")
        self.gallery.append(self.picture)
        self.gallery.append(strip)
        self.gallery.set_visible(False)

        self.summary = _label(hit.get("summary") or "", "store-summary", wrap=True)
        self.access = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        self.access.add_css_class("store-access")
        self.access.set_visible(False)
        self.description = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        self.status = Gtk.Box(spacing=10)
        for widget in (
            self.gallery,
            self.summary,
            self.access,
            self.status,
            self.description,
        ):
            page.append(widget)
        scroll = Gtk.ScrolledWindow(child=page, hexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        return scroll

    def _show_access(self, permissions):
        found = accesses(permissions)
        if not found:
            return
        self.access.append(_label(tr("It will be able to"), "store-heading"))
        for item in found:
            row = Gtk.Box(spacing=10)
            if item.sensitive:
                row.add_css_class("sensitive")
            elif item.icon == "lock":
                row.add_css_class("store-dim")
            row.append(_icon(item.icon, 17))
            row.append(_label(item.text, wrap=True))
            self.access.append(row)
        self.access.set_visible(True)

    # Pictures

    def _show_gallery(self, shots):
        self.shots = shots
        if not shots:
            return
        for index, shot in enumerate(shots):
            picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER)
            picture.set_size_request(*THUMB)
            thumb = Gtk.Button(
                child=picture, tooltip_text=tr("Picture {index}", index=index + 1)
            )
            thumb.add_css_class("store-thumb")
            thumb.set_overflow(Gtk.Overflow.HIDDEN)
            thumb.connect("clicked", lambda _b, i=index: self._show_shot(i))
            self.thumbs.append(thumb)
            self._with_picture(shot.small, picture.set_paintable)
        self.thumbs.get_parent().get_parent().set_visible(len(shots) > 1)
        self.gallery.set_visible(True)
        self._show_shot(0)

    def _show_shot(self, index):
        self.shown_shot = index
        thumb, number = self.thumbs.get_first_child(), 0
        while thumb is not None:
            change = thumb.add_css_class if number == index else thumb.remove_css_class
            change("shown")
            thumb, number = thumb.get_next_sibling(), number + 1
        shot = self.shots[index]
        # The small one until the large one is there
        self.picture.set_paintable(self.pictures.get(shot.small))

        def show(texture):
            if self.shown_shot == index:
                self.picture.set_paintable(texture)

        self._with_picture(shot.large, show)

    def _step_shot(self, step):
        if self.shots:
            self._show_shot((self.shown_shot + step) % len(self.shots))

    def _with_picture(self, address, show):
        """Calls ``show`` with the picture at ``address`` once it is there."""
        if address in self.pictures:
            show(self.pictures[address])
            return

        def fetch():
            reply = requests.get(address, timeout=20)
            reply.raise_for_status()
            return Gdk.Texture.new_from_bytes(GLib.Bytes.new(reply.content))

        def loaded(texture):
            if texture is not None:
                self.pictures[address] = texture
                show(texture)

        self._in_background(fetch, loaded)

    # Loading

    def _in_background(self, work, then):
        """``then`` gets what ``work`` returns, None when it failed."""

        def finish(result):
            if not self.closed:
                then(result)
            return False

        def run():
            try:
                result = work()
            except Exception as e:
                self.app_launcher.logger.warning(f"Flathub: {self.app_id}: {e}")
                result = None
            GLib.idle_add(finish, result)

        if not self.closed:
            self.pool.submit(run)

    def _load(self):
        _clear(self.status)
        spinner = Gtk.Spinner(spinning=True)
        self.status.append(spinner)
        self.status.append(_label(tr("Loading from Flathub…"), "store-dim"))
        self.status.set_visible(True)

        def read(part):
            reply = requests.get(f"{API}/{part}/{self.app_id}", timeout=10)
            return reply.json() if reply.status_code == 200 else {}

        def fetch():
            with ThreadPoolExecutor(max_workers=3) as pool:
                parts = [pool.submit(read, p) for p in ("appstream", "summary", "stats")]
            data = parts[0].result()
            # The page is still useful without the other two.
            extra = [{} if p.exception() else p.result() or {} for p in parts[1:]]
            return (data, *extra) if data else None

        self._in_background(fetch, self._loaded)

    def _loaded(self, found):
        if found is None:
            _clear(self.status)
            self.status.append(
                _label(tr("Could not load this app from Flathub."), "store-dim")
            )
            again = Gtk.Button(label=tr("Try again"))
            again.connect("clicked", lambda _b: self._load())
            self.status.append(again)
            return
        self.status.set_visible(False)
        data, summary, stats = found
        self.developer.set_label(data.get("developer_name") or tr("Unknown developer"))
        self.developer.set_tooltip_text(self.developer.get_label())
        self.verified.set_visible(is_verified(data))
        self.summary.set_label(data.get("summary") or self.summary.get_label())
        self._show_facts(data, summary, stats)
        self._show_access((summary.get("metadata") or {}).get("permissions"))
        for text in paragraphs(data.get("description")):
            self.description.append(_label(text, "store-text", wrap=True))
        self._show_gallery(screenshots(data))
        if data.get("icon"):
            self._with_picture(data["icon"], self.icon.set_from_paintable)

    # Installing

    def _on_install_clicked(self, _button):
        self.message.set_visible(False)
        self.scope.set_visible(False)
        self.progress = Progress()
        self.bar.set_fraction(0)
        self.bar_label.set_label(tr("Preparing…"))
        self.action.set_visible_child_name("progress")
        self.pulse = GLib.timeout_add(PULSE_MS, self._pulse)
        scope = "--user" if self.for_me.get_active() else "--system"
        command = ["flatpak", "install", scope, "-y", "flathub", self.app_id]
        if os.path.exists("/.flatpak-info"):
            command = ["flatpak-spawn", "--host", *command]
        threading.Thread(target=self._install, args=(command,), daemon=True).start()

    def _install(self, command):
        """Worker thread. flatpak tells how far it is only to a terminal."""
        code = 1
        try:
            ours, theirs = pty.openpty()
            fcntl.ioctl(theirs, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
            try:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=theirs,
                    stderr=theirs,
                    start_new_session=True,
                    env={**os.environ, "LC_ALL": "C.UTF-8"},
                )
            finally:
                os.close(theirs)
            decode = codecs.getincrementaldecoder("utf-8")("replace").decode
            with os.fdopen(ours, "rb", buffering=0) as output:
                while True:
                    try:
                        data = output.read(65536)
                    except OSError:  # its end was closed
                        break
                    if not data:
                        break
                    GLib.idle_add(self._read_progress, decode(data))
            code = process.wait()
        except OSError as e:
            GLib.idle_add(self._read_progress, tr("\nerror: {e}\n", e=e))
        GLib.idle_add(self._installed, code)

    def _read_progress(self, text):
        self.progress.feed(text)
        fraction = self.progress.fraction
        if fraction is not None and not self.closed:
            self._stop_pulse()
            self.bar.set_fraction(fraction)
            self.bar_label.set_label(
                tr("Installing · {fraction}", fraction=f"{fraction:.0%}")
            )
        return False

    def _pulse(self):
        self.bar.pulse()
        return True

    def _stop_pulse(self):
        if self.pulse:
            GLib.source_remove(self.pulse)
            self.pulse = 0

    def _installed(self, code):
        self._stop_pulse()
        reason = self.progress.error or tr("flatpak did not say why.")
        if self.closed:
            self.app_launcher.notify_send(
                title=self.name,
                message=tr("Installed")
                if code == 0
                else tr("Not installed: {reason}", reason=reason),
                icon="system-software-install-symbolic",
            )
        elif code == 0:
            self.action.set_visible_child_name("open")
        else:
            self.install_btn.set_label(tr("Try again"))
            self.action.set_visible_child_name("install")
            self.scope.set_visible(True)
            self.message.set_label(reason)
            self.message.set_visible(True)
        return False

    def _launch_app(self, _button):
        self.app_launcher.cmd.run(f"flatpak run {self.app_id}")
        self.window.close()

    # The window

    def _on_key(self, _controller, key, _code, _state):
        if key == Gdk.KEY_Escape:
            self.window.close()
        elif key in (Gdk.KEY_Left, Gdk.KEY_Right) and self.shots:
            self._step_shot(1 if key == Gdk.KEY_Right else -1)
        else:
            return False
        return True

    def _on_close(self, _window):
        self.closed = True
        self.pool.shutdown(wait=False, cancel_futures=True)
        return False
