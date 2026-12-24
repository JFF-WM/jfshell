"""Splash window shown while jfshell prepares its first setup.

run.py starts this file as a separate process with the system Python (the
virtualenv does not exist yet on a first run) and talks to it through stdin,
one command per line:

    step <text>     the stage that is running now
    detail <text>   a smaller line under it, e.g. the package being installed
    ready           jfshell is about to start; close once its panel shows up
    quit            close now

The window also closes when stdin reaches EOF, so it never outlives run.py.
"""

import sys
from pathlib import Path

from src.shared.i18n import tr


# This file runs on its own, not as a part of the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


BUS_NAME = "org.jfshell"
READY_TIMEOUT_SECONDS = 60
CLOSE_DELAY_MS = 1500
PULSE_INTERVAL_MS = 100

COMMANDS = frozenset({"step", "detail", "ready", "quit"})

CSS = """
window.jfshell-splash {
    background: transparent;
}
.splash-card {
    background-color: rgba(24, 26, 33, 0.97);
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 18px;
    padding: 34px 38px;
}
.splash-title {
    color: #f2f4f8;
    font-size: 30px;
    font-weight: 800;
    letter-spacing: 1px;
}
.splash-subtitle {
    color: #9aa3b5;
    font-size: 14px;
}
.splash-step {
    color: #e6e9f0;
    font-size: 15px;
    font-weight: 700;
}
.splash-detail {
    color: #9aa3b5;
    font-size: 13px;
    min-height: 18px;
}
.splash-note {
    color: #6f7789;
    font-size: 12px;
}
progressbar.splash-bar > trough {
    min-height: 6px;
    border-radius: 3px;
    background-color: rgba(255, 255, 255, 0.10);
}
progressbar.splash-bar > trough > progress {
    min-height: 6px;
    border-radius: 3px;
    background-color: #7aa2f7;
}
"""


def parse_command(line: str) -> tuple[str, str]:
    """Split a protocol line into (command, argument).

    Blank lines and unknown commands give ("", "") so a stray line from the
    launcher can never break the window.
    """
    name, _, argument = line.strip().partition(" ")
    name = name.lower()
    if name not in COMMANDS:
        return "", ""
    return name, argument.strip()


def run_splash() -> int:
    """Show the splash until told to quit. Returns the process exit code."""
    import threading

    import gi

    try:
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Gio", "2.0")
    except ValueError as e:
        print(f"splash: GTK 4 is not available: {e}", file=sys.stderr)
        return 1
    from gi.repository import Gdk, Gio, GLib, Gtk  # pyright: ignore

    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LayerShell  # pyright: ignore
    except (ImportError, ValueError):
        LayerShell = None

    Gtk.init()
    display = Gdk.Display.get_default()
    if display is None:
        print("splash: no display to draw on", file=sys.stderr)
        return 1

    provider = Gtk.CssProvider()
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(CSS)
    else:
        provider.load_from_data(CSS.encode())
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )

    window = Gtk.Window(title=tr("jfshell setup"))
    window.add_css_class("jfshell-splash")
    window.set_decorated(False)
    window.set_resizable(False)
    window.set_default_size(480, -1)
    if LayerShell is not None and LayerShell.is_supported():
        # No anchors: the compositor centers the window on the output.
        LayerShell.init_for_window(window)
        LayerShell.set_namespace(window, "jfshell-splash")
        LayerShell.set_layer(window, LayerShell.Layer.OVERLAY)
        LayerShell.set_keyboard_mode(window, LayerShell.KeyboardMode.NONE)

    def make_label(text: str, css_class: str, wrap: bool = False) -> Gtk.Label:
        label = Gtk.Label(label=text, xalign=0.0)
        label.add_css_class(css_class)
        if wrap:
            label.set_wrap(True)
            label.set_max_width_chars(48)
        else:
            label.set_ellipsize(3)  # Pango.EllipsizeMode.END
            label.set_max_width_chars(48)
        return label

    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    card.add_css_class("splash-card")
    step_label = make_label(tr("Getting ready"), "splash-step")
    detail_label = make_label("", "splash-detail")
    bar = Gtk.ProgressBar()
    bar.add_css_class("splash-bar")
    bar.set_pulse_step(0.08)
    bar.set_margin_top(10)
    bar.set_margin_bottom(6)

    card.append(make_label("jfshell", "splash-title"))
    card.append(make_label(tr("Setting up for the first time"), "splash-subtitle"))
    card.append(bar)
    card.append(step_label)
    card.append(detail_label)
    note = make_label(
        tr(
            "This only happens once and can take a few minutes. "
            "jfshell starts on its own when it is done."
        ),
        "splash-note",
        wrap=True,
    )
    note.set_margin_top(10)
    card.append(note)
    window.set_child(card)

    loop = GLib.MainLoop()
    state = {"watching": False}

    def finish(*_args) -> bool:
        loop.quit()
        return GLib.SOURCE_REMOVE

    def on_name_appeared(*_args) -> None:
        GLib.timeout_add(CLOSE_DELAY_MS, finish)

    def watch_for_panel() -> None:
        if state["watching"]:
            return
        state["watching"] = True
        Gio.bus_watch_name(
            Gio.BusType.SESSION,
            BUS_NAME,
            Gio.BusNameWatcherFlags.NONE,
            on_name_appeared,
            None,
        )
        GLib.timeout_add_seconds(READY_TIMEOUT_SECONDS, finish)

    def handle(line: str) -> bool:
        command, argument = parse_command(line)
        if command == "step":
            step_label.set_text(argument)
        elif command == "detail":
            detail_label.set_text(argument)
        elif command == "ready":
            watch_for_panel()
        elif command == "quit":
            loop.quit()
        return GLib.SOURCE_REMOVE

    def read_commands() -> None:
        for line in sys.stdin:
            GLib.idle_add(handle, line)
        GLib.idle_add(finish)

    def pulse() -> bool:
        bar.pulse()
        return GLib.SOURCE_CONTINUE

    window.connect("close-request", lambda *_: loop.quit() or False)
    GLib.timeout_add(PULSE_INTERVAL_MS, pulse)
    threading.Thread(target=read_commands, daemon=True).start()
    window.present()
    loop.run()
    window.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(run_splash())
