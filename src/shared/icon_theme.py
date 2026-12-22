"""jfshell's icon theme: Tabler for the interface, the system theme for apps.

The theme answers the icon names the plugins (and GTK) ask for with Tabler
icons and inherits the user's theme for everything else, so application icons
stay as they are.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parents[2] / "resources" / "icons" / "tabler"
ICONS = DIRECTORY / "hicolor" / "scalable" / "actions"
PREFIX = "jfshell-tabler-"

# Tabler icon -> the theme names (without "-symbolic") it answers
_NAMES = {
    "accessible": "org.gnome.Settings-accessibility-pointing",
    "adjustments": "preferences-system gnome-control-center configure emblem-system "
    "settings-configure systemsettings org.gnome.Settings-system applications-system",
    "alarm": "alarm appointment-soon",
    "alert-triangle": "dialog-warning",
    "app-window": "focus-windows application-x-executable",
    "apps": "applications view-app-grid launcher-program",
    "arrow-back-up": "edit-undo",
    "bell": "notification notifications preferences-system-notifications "
    "org.gnome.Settings-notifications cs-notifications notifications-applet",
    "bell-off": "notification-disabled notifications-disabled",
    "bell-ringing": "notification-new notifications-new message-new",
    "bluetooth": "bluetooth bluetooth-active org.gnome.Settings-bluetooth",
    "bluetooth-off": "bluetooth-disabled",
    "brush": "preferences-desktop-theme",
    "calendar": "office-calendar x-office-calendar",
    "camera": "camera-photo",
    "chart-line": "system-monitor-app utilities-system-monitor "
    "com.github.stsdc.monitor org.gnome.Settings-device-diagnostics",
    "check": "object-select emblem-ok",
    "chevron-down": "pan-down",
    "chevron-left": "pan-start go-previous",
    "chevron-right": "pan-end go-next",
    "chevron-up": "pan-up go-top",
    "clipboard": "edit-paste",
    "coffee": "caffeine-cup-full my-caffeine-on",
    "copy": "edit-copy",
    "cpu": "cpu",
    "device-desktop": "computer video-display display preferences-desktop-display",
    "device-floppy": "document-save",
    "device-gamepad-2": "input-gaming joypad",
    "device-mobile": "phone",
    "device-speaker": "audio-card",
    "device-tablet": "input-tablet",
    "disc": "media-optical",
    "dots": "view-more",
    "download": "software-update-available system-software-install",
    "eye": "view-reveal view-visible",
    "eye-off": "view-conceal",
    "file": "document x-office-document",
    "file-text": "text-x-generic accessories-text-editor",
    "folder": "folder nautilus-folder-search org.gnome.Nautilus",
    "folder-open": "folder-open",
    "gauge": "speedometer power-profile-balanced",
    "headphones": "audio-headphones",
    "headset": "audio-headset",
    "home": "user-home go-home",
    "info-circle": "org.gnome.Settings-about",
    "keyboard": "input-keyboard",
    "layout-grid": "view-grid view-paged",
    "leaf": "power-profile-power-saver",
    "lock": "system-lock-screen lock changes-prevent object-locked caps-lock-symbolic",
    "logout": "system-log-out gnome-logout application-exit",
    "maximize": "window-maximize view-fullscreen",
    "menu-2": "open-menu",
    "microphone": "audio-input-microphone",
    "microphone-off": "microphone-disabled",
    "minus": "window-minimize list-remove value-decrease",
    "moon": "night-light weather-clear-night system-suspend",
    "mouse": "input-mouse",
    "music": "multimedia-player multimedia-audio-player",
    "network": "network-wired network-wired-activated gnome-dev-network "
    "org.gnome.Settings-network",
    "network-off": "network-offline",
    "note": "ymuse-replace-queue notes-app accessories-notes org.gnome.Notes "
    "xapp-annotations-text",
    "pencil": "document-edit",
    "photo": "image-x-generic",
    "photo-plus": "insert-image",
    "pin": "pin view-pin",
    "plane": "airplane-mode",
    "player-pause": "media-playback-pause",
    "player-play": "media-playback-start media-playback-playing",
    "player-record": "media-record",
    "player-skip-back": "media-skip-backward",
    "player-skip-forward": "media-skip-forward",
    "player-stop": "media-playback-stop",
    "plug": "ac-adapter",
    "plug-connected-x": "network-wired-disconnected",
    "plus": "list-add add value-increase window-new",
    "power": "system-shutdown gnome-shutdown preferences-system-power",
    "printer": "printer",
    "refresh": "view-refresh system-reboot",
    "restore": "window-restore",
    "rocket": "power-profile-performance",
    "scan": "scanner",
    "search": "edit-find system-search",
    "select-all": "edit-select-all",
    "sun": "display-brightness brightness-display weather-clear",
    "cloud": "weather-few-clouds",
    "switch": "switch-off",
    "trash": "user-trash edit-delete user-trash-full",
    "usb": "media-removable",
    "video": "camera-video",
    "x": "window-close process-stop edit-clear",
    "exclamation-circle": "dialog-error",
    "database": "memory",
    "zzz": "system-suspend-hibernate",
    "router": "modem",
    "volume": "audio-volume-high",
    "volume-2": "audio-volume-low audio-volume-medium",
    "volume-off": "audio-volume-muted",
    "wifi": "network-wireless network-wireless-connected "
    "network-wireless-signal-excellent",
    "wifi-2": "network-wireless-signal-good",
    "wifi-1": "network-wireless-signal-ok",
    "wifi-0": "network-wireless-signal-weak",
    "wifi-off": "network-wireless-disconnected network-wireless-disabled "
    "network-wireless-offline",
}

# battery-<word> of the freedesktop names, in percent
_WORDS = {"full": 100, "good": 70, "low": 30, "caution": 10, "empty": 0}
_STEPS = ((80, "battery-4"), (55, "battery-3"), (30, "battery-2"), (10, "battery-1"))


def _battery(percent: int) -> str:
    return next((icon for low, icon in _STEPS if percent >= low), "battery")


def aliases() -> dict[str, str]:
    """``{theme icon name: Tabler icon}``."""
    table = {
        name.removesuffix("-symbolic"): icon
        for icon, names in _NAMES.items()
        for name in names.split()
    }
    levels = {f"battery-level-{n}": n for n in range(0, 101, 10)}
    levels.update({f"battery-{word}": n for word, n in _WORDS.items()})
    for name, percent in levels.items():
        table[name] = _battery(percent)
        table[f"{name}-charging"] = table[f"{name}-charged"] = "battery-charging"
    table["battery"] = "battery"
    return {f"{name}-symbolic": icon for name, icon in table.items()}


def write_theme(root: Path, parent: str) -> str:
    """Writes the theme under ``root`` over the theme ``parent``; returns its name.

    The name holds the parent's, so that GTK reloads when the user changes theme.
    """
    name = PREFIX + re.sub(r"[^A-Za-z0-9_-]+", "-", parent)
    theme = Path(root) / name
    shutil.rmtree(theme, ignore_errors=True)
    actions = theme / "scalable" / "actions"
    actions.mkdir(parents=True)
    for alias, icon in aliases().items():
        (actions / f"{alias}.svg").symlink_to(ICONS / f"tabler-{icon}-symbolic.svg")
    (theme / "index.theme").write_text(
        "[Icon Theme]\nName=JFShell Tabler\n"
        f"Inherits={parent},Adwaita,hicolor\n"
        "Directories=scalable/actions\n\n"
        "[scalable/actions]\nSize=16\nMinSize=8\nMaxSize=512\nType=Scalable\n",
        encoding="utf-8",
    )
    return name
