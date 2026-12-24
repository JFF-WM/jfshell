"""The media page: the player in use, the other ones and the sound output."""

import time
from typing import Any, Callable, Dict, Mapping, Optional

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # pyright: ignore



from src.shared.i18n import tr

from ._player_format import (
    button_colours,
    cover_colour,
    estimate_position,
    format_time,
    player_name,
    state_text,
    subtitle,
)

COVER_PIXELS = 360
COVERS_KEPT = 12
LOAD_TRIES = 3
RETRY_SECONDS = 2
SEEK_DELAY_MS = 180
# After a jump, the position the player reports is old for a moment.
SEEK_HOLD_SECONDS = 2.0
WIDE = (112, 63)
SQUARE = (72, 72)
FALLBACK_ICON = "multimedia-audio-player-symbolic"


def _label(css: str = "", lines: int = 1) -> Gtk.Label:
    label = Gtk.Label(xalign=0)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    if css:
        label.add_css_class(css)
    if lines > 1:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_lines(lines)
        label.set_max_width_chars(28)
    return label


def _box(vertical: bool = False, spacing: int = 0) -> Gtk.Box:
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    return Gtk.Box(orientation=orientation, spacing=spacing)


class Covers:
    """Loads the covers, a few of them are kept."""

    def __init__(self) -> None:
        # address -> (texture, colour)
        self._known: Dict[str, tuple] = {}

    def load(
        self, address: str, show: Callable[[Any, Any], None], tries: int = LOAD_TRIES
    ) -> None:
        """Calls ``show(texture, colour)`` once the picture is there."""
        if address in self._known:
            show(*self._known[address])
            return

        def failed() -> None:
            if tries > 1:
                GLib.timeout_add_seconds(
                    RETRY_SECONDS, lambda: self.load(address, show, tries - 1)
                )

        def scaled(stream, result) -> None:
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_stream_finish(result)
            except GLib.Error:
                failed()
                return
            small = pixbuf.scale_simple(32, 32, GdkPixbuf.InterpType.BILINEAR)
            colour = cover_colour(
                small.get_pixels(), 32, 32, small.get_rowstride(), small.get_n_channels()
            )
            found = (Gdk.Texture.new_for_pixbuf(pixbuf), colour)
            self._known[address] = found
            if len(self._known) > COVERS_KEPT:
                del self._known[next(iter(self._known))]
            show(*found)

        def opened(file, result) -> None:
            try:
                stream = file.read_finish(result)
            except GLib.Error:
                failed()
                return
            GdkPixbuf.Pixbuf.new_from_stream_at_scale_async(
                stream, COVER_PIXELS, COVER_PIXELS, True, None, scaled
            )

        Gio.File.new_for_uri(address).read_async(GLib.PRIORITY_DEFAULT, None, opened)


class Cover(Gtk.Stack):
    """The picture of a track, or the icon of its application."""

    def __init__(self, covers: Covers, icon_pixels: int, size: tuple):
        super().__init__()
        self._covers = covers
        self._address: Optional[str] = None
        self.add_css_class("media-cover")
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.set_valign(Gtk.Align.START)
        self.set_halign(Gtk.Align.START)
        self.icon = Gtk.Image(pixel_size=icon_pixels)
        self.picture = Gtk.Picture()
        self.picture.set_content_fit(Gtk.ContentFit.COVER)
        self.picture.set_can_shrink(True)
        # The frame keeps the picture from asking for its full size.
        frame = Gtk.ScrolledWindow()
        frame.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.EXTERNAL)
        frame.set_can_target(False)
        frame.set_child(self.picture)
        self.add_named(self.icon, "icon")
        self.add_named(frame, "picture")
        self.set_size_request(*size)

    def show_art(self, address: str, player: str, on_shown=None) -> None:
        """
        Args:
            address: Where the picture is, "" without one.
            player: Name of the application, for its icon.
            on_shown: Called as ``on_shown(texture, colour)``, with None for both
                when there is no picture.
        """
        if address == self._address:
            return
        self._address = address
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        name = player.lower().replace(" ", "-")
        self.icon.set_from_icon_name(name if theme.has_icon(name) else FALLBACK_ICON)
        self.set_visible_child_name("icon")
        if on_shown:
            on_shown(None, None)

        def loaded(texture, colour) -> None:
            if self._address != address:
                return  # another track by now
            self.picture.set_paintable(texture)
            self.set_visible_child_name("picture")
            if on_shown:
                on_shown(texture, colour)

        if address:
            self._covers.load(address, loaded)


class MediaPage(Gtk.Box):
    """
    Args:
        on_action: Called as ``on_action(name, player, value)``: ``play_pause``,
            ``previous``, ``next``, ``window``, ``show``, ``start``, ``seek`` (the
            value is the position) and ``output`` (no player).
        add_cursor: Gives a widget the pointer cursor.
    """

    def __init__(
        self,
        on_action: Callable[[str, str, Any], None],
        add_cursor: Callable[[Gtk.Widget], None],
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("media-page")
        self._on_action = on_action
        self._add_cursor = add_cursor
        self._covers = Covers()
        self._player = ""
        self._data: Mapping[str, Any] = {}
        self._read_at = 0.0
        self._seek_to: Optional[int] = None
        self._seek_source = 0
        self._held_until = 0.0
        self._timer = 0
        self._rows: Dict[str, dict] = {}
        self._colours = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self._colours,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1,
        )
        self.append(self._build_card())
        self.others_title = _label("media-section")
        self.others_title.set_label(tr("Also open"))
        self.others = _box(vertical=True, spacing=6)
        self.append(self.others_title)
        self.append(self.others)
        self.append(Gtk.Box(vexpand=True))
        self.append(self._build_output())
        self.connect("map", lambda *_: self._start_timer())
        self.connect("unmap", lambda *_: self.stop())

    # ---- Building --------------------------------------------------------

    def _button(self, child, css: str, tooltip: str, on_click) -> Gtk.Button:
        button = Gtk.Button()
        button.set_child(
            Gtk.Image.new_from_icon_name(child) if isinstance(child, str) else child
        )
        button.add_css_class(css)
        button.set_valign(Gtk.Align.CENTER)
        if tooltip:
            button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda *_: on_click())
        self._add_cursor(button)
        return button

    def _do(self, action: str) -> Callable[[], None]:
        return lambda: self._on_action(action, self._player, None)

    def _build_card(self) -> Gtk.Box:
        self.card = _box(vertical=True, spacing=10)
        for css in ("calendar-card", "calendar-today", "media-now"):
            self.card.add_css_class(css)

        self.cover = Cover(self._covers, 40, SQUARE)
        cover_button = self._button(
            self.cover, "media-cover-button", tr("Go to the window"), self._do("window")
        )
        cover_button.set_valign(Gtk.Align.START)
        self.title = _label("media-title", lines=2)
        self.detail = _label("media-note")
        self.album = _label("media-note")
        texts = _box(vertical=True, spacing=2)
        texts.set_hexpand(True)
        for label in (self.title, self.detail, self.album):
            texts.append(label)
        window = self._button(
            "tabler-app-window-symbolic",
            "media-icon-button",
            tr("Go to the window"),
            self._do("window"),
        )
        window.set_valign(Gtk.Align.START)
        top = _box(spacing=12)
        top.append(cover_button)
        top.append(texts)
        top.append(window)
        self.card.append(top)

        self.times = _box(vertical=True)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.01)
        self.scale.set_draw_value(False)
        self.scale.add_css_class("media-scale")
        self.scale.connect("change-value", self._on_dragged)
        self.time_now = _label("media-note")
        self.time_now.set_hexpand(True)
        self.time_total = _label("media-note")
        numbers = _box()
        numbers.append(self.time_now)
        numbers.append(self.time_total)
        self.times.append(self.scale)
        self.times.append(numbers)
        self.card.append(self.times)

        controls = _box(spacing=16)
        controls.set_halign(Gtk.Align.CENTER)
        self.previous = self._button(
            "media-skip-backward-symbolic",
            "media-control",
            tr("Previous"),
            self._do("previous"),
        )
        self.play_icon = Gtk.Image()
        self.play = self._button(
            self.play_icon, "media-play", "", self._do("play_pause")
        )
        self.next = self._button(
            "media-skip-forward-symbolic", "media-control", tr("Next"), self._do("next")
        )
        for button in (self.previous, self.play, self.next):
            controls.append(button)
        self.card.append(controls)
        return self.card

    def _build_output(self) -> Gtk.Button:
        line = _box(spacing=10)
        line.append(Gtk.Image.new_from_icon_name("tabler-device-speaker-symbolic"))
        self.output_label = _label()
        self.output_label.set_hexpand(True)
        line.append(self.output_label)
        line.append(Gtk.Image.new_from_icon_name("tabler-chevron-right-symbolic"))
        self.output = self._button(
            line,
            "media-line",
            tr("Volume and outputs"),
            lambda: self._on_action("output", "", None),
        )
        self.output.set_visible(False)
        return self.output

    # ---- State -----------------------------------------------------------

    def show_output(self, name: str) -> None:
        self.output.set_visible(bool(name))
        self.output_label.set_label(tr("Sound goes to {name}", name=name))

    def show_players(self, main: str, players: Mapping[str, Mapping[str, Any]]) -> None:
        """Shows ``main`` on the card and the other players below it."""
        if main in players:
            self._show_main(main, players[main])
        others = {name: data for name, data in players.items() if name != main}
        for name in [name for name in self._rows if name not in others]:
            self.others.remove(self._rows.pop(name)["row"])
        for name, data in others.items():
            if name not in self._rows:
                self._rows[name] = self._build_row(name)
                self.others.append(self._rows[name]["row"])
            self._show_row(self._rows[name], name, data)
        self.others_title.set_visible(bool(others))
        self.others.set_visible(bool(others))

    def _show_main(self, player: str, data: Mapping[str, Any]) -> None:
        if player != self._player or data.get("title") != self._data.get("title"):
            self._held_until = 0.0
        self._player = player
        previous, self._data = self._data, data
        if time.monotonic() < self._held_until:
            self._data = {**data, "position": previous.get("position")}
        else:
            self._read_at = time.monotonic()
        self.title.set_label(data["title"])
        self.title.set_tooltip_text(data["title"])
        self.detail.set_label(subtitle(data, player))
        album = data.get("album") or ""
        self.album.set_label(album)
        self.album.set_visible(bool(album))
        playing = data.get("status") == "Playing"
        self.play_icon.set_from_icon_name(
            "media-playback-pause-symbolic"
            if playing
            else "media-playback-start-symbolic"
        )
        self.play.set_tooltip_text(tr("Pause") if playing else tr("Play"))
        self.previous.set_sensitive(bool(data.get("can_prev")))
        self.next.set_sensitive(bool(data.get("can_next")))
        self.cover.show_art(
            data.get("art_url") or "", player_name(player), self._on_cover_shown
        )

        length = data.get("length")
        timed = (
            isinstance(length, int)
            and length > 0
            and isinstance(data.get("position"), int)
        )
        self.times.set_visible(timed)
        if timed:
            can_seek = bool(data.get("can_seek"))
            self.scale.set_can_target(can_seek)
            self.scale.set_focusable(can_seek)
            (self.scale.remove_css_class if can_seek else self.scale.add_css_class)(
                "fixed"
            )
            self.time_total.set_label(format_time(length))
            self._show_position()

    def _on_cover_shown(self, texture, colour) -> None:
        wide = texture is not None and texture.get_width() > 1.2 * texture.get_height()
        self.cover.set_size_request(*(WIDE if wide else SQUARE))
        css = ""
        if colour:
            background, text = button_colours(colour)
            css = f"""
.media-page .media-now {{
  background-color: color-mix(
    in srgb,
    rgb({colour[0]}, {colour[1]}, {colour[2]}) 38%,
    color-mix(in srgb, var(--color-bg-panel) 55%, var(--panel-shade, #07090a))
  );
}}
.media-page .media-now button.media-play,
.media-page .media-now scale.media-scale highlight {{
  background-color: {background};
}}
.media-page .media-now button.media-play image {{
  color: {text};
}}
"""
        self._load_colours(css)

    def _load_colours(self, css: str) -> None:
        self._colours.load_from_string(css)

    def _build_row(self, player: str) -> dict:
        cover = Cover(self._covers, 24, (40, 40))
        title, state = _label("media-row-title"), _label("media-note")
        texts = _box(vertical=True)
        texts.set_hexpand(True)
        texts.set_valign(Gtk.Align.CENTER)
        texts.append(title)
        texts.append(state)
        icon = Gtk.Image()
        toggle = self._button(
            icon,
            "media-icon-button",
            "",
            lambda: self._on_action("start", player, None),
        )
        line = _box(spacing=10)
        line.append(cover)
        line.append(texts)
        show = self._button(
            line,
            "media-row",
            tr("Show this player"),
            lambda: self._on_action("show", player, None),
        )
        show.set_hexpand(True)
        row = _box(spacing=10)
        row.add_css_class("media-line")
        row.append(show)
        row.append(toggle)
        return {
            "row": row,
            "cover": cover,
            "title": title,
            "state": state,
            "icon": icon,
            "toggle": toggle,
        }

    @staticmethod
    def _show_row(row: dict, player: str, data: Mapping[str, Any]) -> None:
        playing = data.get("status") == "Playing"
        name = player_name(player)
        row["title"].set_label(data["title"])
        row["state"].set_label(
            " · ".join(part for part in (name, state_text(data)) if part)
        )
        row["icon"].set_from_icon_name(
            "media-playback-pause-symbolic"
            if playing
            else "media-playback-start-symbolic"
        )
        row["toggle"].set_tooltip_text(
            tr("Pause") if playing else tr("Play this instead")
        )
        row["cover"].show_art(data.get("art_url") or "", name)

    # ---- Position --------------------------------------------------------

    def _position(self) -> int:
        return estimate_position(
            self._data.get("position") or 0,
            time.monotonic() - self._read_at,
            self._data.get("status") == "Playing",
            self._data.get("length"),
        )

    def _show_position(self) -> None:
        if self._seek_to is not None:
            return  # the user is moving it
        position, length = self._position(), self._data.get("length") or 1
        self.scale.set_value(min(1.0, position / length))
        self.time_now.set_label(format_time(position))

    def _on_dragged(self, _scale, _scroll, value: float) -> bool:
        """Only the user causes this signal: jump once the slider rests."""
        length = self._data.get("length") or 0
        self._seek_to = int(max(0.0, min(1.0, value)) * length)
        self.time_now.set_label(format_time(self._seek_to))
        if self._seek_source:
            GLib.source_remove(self._seek_source)
        self._seek_source = GLib.timeout_add(SEEK_DELAY_MS, self._send_seek)
        return False

    def _send_seek(self) -> bool:
        self._seek_source = 0
        target, now = self._seek_to, self._position()
        self._seek_to = None
        if target is None:
            return False
        self._data = {**self._data, "position": target}
        self._read_at = time.monotonic()
        self._held_until = self._read_at + SEEK_HOLD_SECONDS
        self._on_action("seek", self._player, (target, now))
        return False

    def _start_timer(self) -> None:
        if not self._timer:
            self._timer = GLib.timeout_add(500, self._on_tick)

    def _on_tick(self) -> bool:
        if self.times.get_visible():
            self._show_position()
        return True

    def stop(self) -> None:
        for name in ("_timer", "_seek_source"):
            source = getattr(self, name)
            if source:
                GLib.source_remove(source)
                setattr(self, name, 0)
        self._seek_to = None

    def close(self) -> None:
        """The page goes away for good."""
        self.stop()
        Gtk.StyleContext.remove_provider_for_display(
            Gdk.Display.get_default(), self._colours
        )
