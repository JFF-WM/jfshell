"""The menu of a tray item: popovers with the entries of its dbusmenu."""

import re
from typing import Callable, List, Optional

from gi.repository import Gdk, GLib, Gtk  # pyright: ignore

from src.shared.i18n import tr



def plain_label(label) -> str:
    """Drop mnemonic underscores ("_Quit" -> "Quit", "__" -> "_")."""
    if not isinstance(label, str):
        return ""
    return re.sub(r"_(.)?", lambda m: m.group(1) or "", label).strip()


def own_entries(layout: List[dict]) -> List[dict]:
    """The entries of one level, without what is in their submenus."""
    return [{**entry, "submenu": "submenu" in entry} for entry in layout]


def _icon(entry: dict) -> Optional[Gtk.Image]:
    """dbusmenu icon-name, or PNG bytes in icon-data."""
    name, data = entry.get("icon_name"), entry.get("icon_data")
    if isinstance(name, str) and name:
        return Gtk.Image.new_from_icon_name(name)
    if isinstance(data, (bytes, bytearray)) and data[:4] == b"\x89PNG":
        try:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(bytes(data)))
        except GLib.Error:
            return None
        image = Gtk.Image.new_from_paintable(texture)
        image.set_pixel_size(16)
        return image
    return None


class TrayMenu(Gtk.Popover):
    """One level of the menu.

    Args:
        menu_id: The entry that this is the submenu of, 0 for the root.
        on_event: Called as ``on_event(entry id, event)`` with "opened", "closed"
            and "clicked".
        on_submenu: Called with the menu of an entry when it has to open, which
            is to be filled first.
    """

    __gtype_name__ = "JFShellTrayMenu"

    def __init__(
        self,
        parent: Gtk.Widget,
        menu_id: int,
        on_event: Callable[[int, str], None],
        on_submenu: Callable[["TrayMenu"], None],
    ):
        super().__init__()
        self.menu_id = menu_id
        self._on_event = on_event
        self._on_submenu = on_submenu
        self._shown: Optional[List[dict]] = None
        self._submenus: List["TrayMenu"] = []
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._list.connect("row-activated", self._on_row_activated)
        self.set_child(self._list)
        self.set_parent(parent)
        self.connect("closed", lambda _p: self._on_event(self.menu_id, "closed"))

    def open(self) -> None:
        if not self.is_visible():
            self._on_event(self.menu_id, "opened")
        self.popup()

    def show_layout(self, layout: List[dict]) -> None:
        """Shows the entries. A level that did not change stays as it is, so an
        open submenu stays open."""
        entries = own_entries(layout)
        if entries != self._shown:
            self._shown = entries
            self._clear()
            self._fill(layout)
            return
        layouts = {entry["id"]: entry.get("submenu") for entry in layout}
        for submenu in self._submenus:
            if layouts.get(submenu.menu_id):
                submenu.show_layout(layouts[submenu.menu_id])

    def submenu(self, menu_id: int) -> Optional["TrayMenu"]:
        for menu in self._submenus:
            found = menu if menu.menu_id == menu_id else menu.submenu(menu_id)
            if found is not None:
                return found
        return None

    def destroy(self) -> None:
        self._clear()
        self.unparent()

    def _clear(self) -> None:
        for submenu in self._submenus:
            submenu.destroy()  # parented to a row: must go first
        self._submenus = []
        while row := self._list.get_first_child():
            self._list.remove(row)

    def _fill(self, layout: List[dict]) -> None:
        visible = [entry for entry in layout if entry.get("visible", True)]
        if not visible:
            row = Gtk.ListBoxRow(sensitive=False)
            row.set_child(Gtk.Label(label=tr("No actions available")))
            self._list.append(row)
        for entry in visible:
            row = self._row(entry)
            if row is not None:
                self._list.append(row)

    def _row(self, entry: dict) -> Optional[Gtk.ListBoxRow]:
        row = Gtk.ListBoxRow()
        if entry.get("type") == "separator":
            row.set_child(Gtk.Separator())
            row.set_selectable(False)
            row.set_activatable(False)
            return row
        text = plain_label(entry.get("label", ""))
        if not text and "submenu" not in entry:
            return None

        box = Gtk.Box(spacing=8)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(8)
        if entry.get("toggle_state") == 1:
            box.append(Gtk.Image.new_from_icon_name("object-select-symbolic"))
        icon = _icon(entry)
        if icon is not None:
            box.append(icon)
        box.append(Gtk.Label(label=text, xalign=0, hexpand=True))
        row.set_child(box)
        row.entry_id = entry["id"]  # pyright: ignore
        row.submenu = None  # pyright: ignore
        if "submenu" in entry:
            box.append(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            submenu = TrayMenu(row, entry["id"], self._on_event, self._on_submenu)
            submenu.set_position(Gtk.PositionType.RIGHT)
            submenu.show_layout(entry["submenu"])
            self._submenus.append(submenu)
            row.submenu = submenu  # pyright: ignore
        enabled = bool(entry.get("enabled", True))
        row.set_sensitive(enabled)
        row.set_activatable(enabled)
        return row

    def _on_row_activated(self, _list, row) -> None:
        if row.submenu is not None:
            self._on_submenu(row.submenu)
            return
        # Before "closed": an app may forget its entries then.
        self._on_event(row.entry_id, "clicked")
        menu = self
        while menu is not None:
            above = menu.get_parent().get_ancestor(TrayMenu)
            menu.popdown()
            menu = above
