"""
StatusNotifier (system tray) D-Bus side.

* StatusNotifierWatcher  - the org.kde.StatusNotifierWatcher service apps
                           register their tray items with.
* StatusNotifierItem     - proxy for one registered item (icon, tooltip,
                           menu, click methods) that announces changes to the
                           tray widget through the IPC event bus.

Everything in here runs on the global asyncio loop thread. The GTK side
(client.py) must hop to the GTK thread before touching widgets.
"""

import asyncio
import html
import os
import re
import typing
from typing import Any, Dict, Optional

from dbus_fast import BusType, Message, PropertyAccess, Variant
from dbus_fast import RequestNameReply
from dbus_fast.aio import MessageBus
from dbus_fast.constants import ErrorType, MessageFlag, MessageType
from dbus_fast.service import ServiceInterface, dbus_property, method, signal

from src.plugins.core._base import BasePlugin
from src.shared.concurrency_helper import ConcurrencyHelper

WATCHER_BUS_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_OBJECT_PATH = "/StatusNotifierWatcher"
DEFAULT_ITEM_PATH = "/StatusNotifierItem"
DBUS = "org.freedesktop.DBus"
CALL_TIMEOUT = 10.0  # for an app that hangs

_RULES = (
    f"type='signal',sender='{DBUS}',interface='{DBUS}',member='NameOwnerChanged'",
    # What another tray reports, while it owns the name.
    f"type='signal',sender='{WATCHER_BUS_NAME}',interface='{WATCHER_BUS_NAME}'",
)


class StatusNotifierWatcher(ServiceInterface):
    """
    The central service that listens for applications registering tray icons.
    """

    def __init__(self, service: str, panel_instance):
        super().__init__(service)
        self.obj = panel_instance
        self.logger = self.obj.logger
        self.bus: Optional[MessageBus] = None
        self.concurrency_helper = ConcurrencyHelper(panel_instance)
        # item_id ("<bus name><object path>") -> StatusNotifierItem
        self.items: Dict[str, "StatusNotifierItem"] = {}
        self._registering: Dict[str, "StatusNotifierItem"] = {}
        self._tasks: typing.Set[asyncio.Task] = set()
        # Unique name of another tray that owns the watcher's name, if any.
        self._other: Optional[str] = None
        self._closed = False

    # ------------------------------------------------------------------ run
    def run_server_in_background(self, panel_instance=None):
        """Connect to the session bus and export this watcher."""
        self.concurrency_helper.run_in_async_task(self._run())

    async def _run(self):
        try:
            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            self.bus = bus
            if self._closed:
                bus.disconnect()
                return
            bus.add_message_handler(self.handle_message)
            for rule in _RULES:
                await self._ask_bus("AddMatch", rule)
            bus.export(WATCHER_OBJECT_PATH, self)
            reply = await bus.request_name(WATCHER_BUS_NAME)
            if reply == RequestNameReply.PRIMARY_OWNER:
                self.logger.info("StatusNotifierWatcher is running.")
                self.StatusNotifierHostRegistered()
                return
            # Queued for the name: it comes to this watcher once the other is gone.
            self._other = await self._owner_of(WATCHER_BUS_NAME)
            await self._follow_other()
        except Exception as e:
            if not self._closed:
                self.logger.error(f"Failed to start StatusNotifierWatcher: {e}")

    def close(self):
        """Give up the name and drop all items. Runs on the asyncio thread."""
        self._closed = True
        for task in list(self._tasks):
            task.cancel()
        for item_id in list(self.items):
            self.items.pop(item_id).announce_removed()
        if self.bus is not None and self.bus.connected:
            self.bus.disconnect()

    def _start(self, coro):
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _ask_bus(self, member: str, name: str) -> Any:
        """Call a method of the bus itself that takes one string."""
        reply = await self.bus.call(  # pyright: ignore
            Message(
                destination=DBUS,
                path="/org/freedesktop/DBus",
                interface=DBUS,
                member=member,
                signature="s",
                body=[name],
            )
        )
        if reply.message_type != MessageType.METHOD_RETURN:
            return None
        return reply.body[0] if reply.body else True

    async def _owner_of(self, name: str) -> Optional[str]:
        """The unique name of the connection that owns ``name``."""
        return name if name.startswith(":") else await self._ask_bus("GetNameOwner", name)

    # ------------------------------------------------------- another tray
    async def _follow_other(self):
        """Show the items that another tray keeps."""
        self.logger.info(f"Showing the tray items kept by {self._other}")
        host = f"org.kde.StatusNotifierHost-{os.getpid()}"
        await self.bus.request_name(host)  # pyright: ignore
        await self._call_other("RegisterStatusNotifierHost", "s", [host])
        reply = await self._call_other(
            "Get",
            "ss",
            [WATCHER_BUS_NAME, "RegisteredStatusNotifierItems"],
            "org.freedesktop.DBus.Properties",
        )
        if reply.message_type == MessageType.METHOD_RETURN:
            for name in reply.body[0].value:
                self._start(self._register(*self.parse_registration(name, None)))

    async def _call_other(self, member, signature, body, interface=WATCHER_BUS_NAME):
        message = Message(
            destination=WATCHER_BUS_NAME,
            path=WATCHER_OBJECT_PATH,
            interface=interface,
            member=member,
            signature=signature,
            body=body,
        )
        call = self.bus.call(message)  # pyright: ignore
        return await asyncio.wait_for(call, CALL_TIMEOUT)

    def _on_watcher_owner(self, owner: str):
        """The watcher's name went to this tray, to another one, or to nobody."""
        if owner == self.bus.unique_name:  # pyright: ignore
            if self._other is not None:
                self._other = None
                self.StatusNotifierHostRegistered()
        elif owner:
            self._other = owner
            self._start(self._follow_other())

    # ------------------------------------------------------- bus messages
    def handle_message(self, message):
        """
        Called for every message the connection sees. Registrations are answered
        here: only the message tells who the caller is, which an app that gives an
        object path relies on, and an app may wait for the answer before it can
        talk to anyone.
        """
        if (
            message.message_type == MessageType.METHOD_CALL
            and message.member == "RegisterStatusNotifierItem"
            and message.path == WATCHER_OBJECT_PATH
            and message.interface in (None, WATCHER_BUS_NAME)
        ):
            return self._answer_registration(message)
        if message.message_type != MessageType.SIGNAL:
            return None
        if message.interface == DBUS and message.member == "NameOwnerChanged":
            name, _old_owner, new_owner = message.body
            if name == WATCHER_BUS_NAME:
                self._on_watcher_owner(new_owner)
            elif not new_owner:
                self.handle_name_vanished(name)
        elif message.interface == WATCHER_BUS_NAME and message.sender == self._other:
            if message.member == "StatusNotifierItemRegistered":
                name, path = self.parse_registration(message.body[0], None)
                self._start(self._register(name, path))
            elif message.member == "StatusNotifierItemUnregistered":
                name, path = self.parse_registration(message.body[0], None)
                self.unregister_item(f"{name}{path}")
        return None

    def _answer_registration(self, message):
        argument = message.body[0] if message.signature == "s" else ""
        name, path = self.parse_registration(argument, message.sender)
        valid = bool(name) and name != DBUS
        if valid:
            self._start(self._register(name, path))
        if message.flags & MessageFlag.NO_REPLY_EXPECTED:
            return True
        if valid:
            return Message.new_method_return(message)
        return Message.new_error(
            message, ErrorType.INVALID_ARGS, f"Not a tray item: {argument!r}"
        )

    def handle_name_vanished(self, bus_name: str):
        for item in list(self._registering.values()):
            if bus_name in (item.service_name, item.owner):
                item.gone = True
        for item in list(self.items.values()):
            if bus_name in (item.service_name, item.owner):
                self.unregister_item(item.item_id)

    # -------------------------------------------------------- registration
    @staticmethod
    def parse_registration(
        service_or_path: str, sender: Optional[str]
    ) -> typing.Tuple[Optional[str], str]:
        """
        Spec: the argument is a bus name, or (libappindicator) an object path
        whose owner is the caller. Real world also sends "<name>/<path>".
        Returns (bus_name, object_path); bus_name None if it cannot be found.
        """
        if service_or_path.startswith("/"):
            return sender, service_or_path
        name, slash, path = service_or_path.partition("/")
        return name or None, f"/{path}" if slash else DEFAULT_ITEM_PATH

    @method()
    def RegisterStatusNotifierItem(self, service_or_path: "s"):  # pyright: ignore
        """Only here to be listed: ``handle_message`` answers it."""

    def _is_known(self, owner: str, object_path: str) -> bool:
        """An app may register twice, by its name and by the path of its item."""
        return any(
            (item.owner, item.object_path) == (owner, object_path)
            for item in (*self.items.values(), *self._registering.values())
        )

    async def _register(self, service_name: str, object_path: str):
        item_id = f"{service_name}{object_path}"
        try:
            owner = await self._owner_of(service_name)
            if not owner:
                self.logger.warning(f"Nobody owns the tray item {item_id}")
                return
            if self._is_known(owner, object_path):
                return
            item = StatusNotifierItem(
                self.bus,  # pyright: ignore
                service_name,
                object_path,
                self.obj,
            )
            item.owner = owner
            self._registering[item_id] = item
            try:
                ready = await item.initialize()
            finally:
                self._registering.pop(item_id, None)
            if item.gone or not ready:
                item.disconnect_signals()
                self.logger.warning(f"Failed to initialize tray item {item_id}")
                return
            self.items[item_id] = item
            if self._other is None:
                self.StatusNotifierItemRegistered(item_id)
                self._emit_items_changed()
            await item.announce()
        except Exception as e:
            self.logger.error(f"Error registering tray item {item_id}: {e}")

    def unregister_item(self, item_id: str):
        item = self.items.pop(item_id, None)
        if item is None:
            return
        self.logger.info(f"Removing tray icon {item_id}")
        if self._other is None:
            self.StatusNotifierItemUnregistered(item_id)
            self._emit_items_changed()
        item.announce_removed()

    def _emit_items_changed(self):
        try:
            self.emit_properties_changed(
                {"RegisteredStatusNotifierItems": self.RegisteredStatusNotifierItems}
            )
        except Exception as e:
            self.logger.error(f"Could not emit PropertiesChanged: {e}")

    @method()
    def RegisterStatusNotifierHost(self, service: "s"):  # pyright: ignore
        self.logger.info(f"StatusNotifierHost registered: {service}")

    # ------------------------------------------------------------- signals
    @signal()
    def StatusNotifierItemRegistered(self, service: "s") -> "s":  # pyright: ignore
        return service

    @signal()
    def StatusNotifierItemUnregistered(self, service: "s") -> "s":  # pyright: ignore
        return service

    @signal()
    def StatusNotifierHostRegistered(self):  # pyright: ignore
        pass

    # ---------------------------------------------------------- properties
    @dbus_property(access=PropertyAccess.READ)
    def RegisteredStatusNotifierItems(self) -> "as":  # pyright: ignore
        return list(self.items.keys())

    @dbus_property(access=PropertyAccess.READ)
    def IsStatusNotifierHostRegistered(self) -> "b":  # pyright: ignore
        return True

    @dbus_property(access=PropertyAccess.READ)
    def ProtocolVersion(self) -> "i":  # pyright: ignore
        return 0


class StatusNotifierItem(BasePlugin):
    """
    Proxy for one application's tray icon. Properties are fetched leniently:
    only a few are mandatory in practice, many apps omit the rest.
    """

    IFACES: typing.Final[typing.List[str]] = [
        "org.kde.StatusNotifierItem",
        "org.freedesktop.StatusNotifierItem",
    ]
    MAX_ATTEMPTS: typing.Final[int] = 10
    RETRY_DELAY: typing.Final[float] = 0.5
    MENU_PROPS: typing.Final[typing.List[str]] = [
        "label",
        "enabled",
        "visible",
        "icon-name",
        "icon-data",
        "type",
        "toggle-type",
        "toggle-state",
        "children-display",
    ]
    MENU_SIGNALS: typing.Final[typing.Tuple[str, ...]] = (
        "layout_updated",
        "items_properties_updated",
    )
    SIGNALS: typing.Final[typing.List[str]] = [
        "on_new_icon",
        "on_new_attention_icon",
        "on_new_overlay_icon",
        "on_new_icon_theme_path",
        "on_new_menu",
        "on_new_status",
        "on_new_title",
        "on_new_tool_tip",
    ]

    def __init__(
        self,
        bus: MessageBus,
        service_name: str,
        object_path: str,
        panel_instance: typing.Any,
    ):
        super().__init__(panel_instance)
        self.bus: MessageBus = bus
        self.service_name: str = service_name
        self.owner: str = service_name  # the unique name behind it
        self.gone = False  # closed while it was being added
        self.object_path: str = object_path
        self.item_id: str = f"{service_name}{object_path}"
        self.item: typing.Any = None
        self.proxy_object: typing.Any = None
        # cached properties
        self.icon_name: str = ""
        self.icon_pixmap: typing.Optional[list] = None
        self.attention_icon_name: str = ""
        self.attention_icon_pixmap: typing.Optional[list] = None
        self.overlay_icon_name: str = ""
        self.overlay_icon_pixmap: typing.Optional[list] = None
        self.icon_theme_path: str = ""
        self.status: str = "Active"
        self.title: str = ""
        self.tooltip: typing.Tuple[str, str] = ("", "")
        self.item_is_menu: bool = False
        self.menu_path: str = ""
        # dbusmenu (created on first use, subscribed once)
        self._dbusmenu: typing.Any = None
        self.on_layout_changed: typing.Optional[typing.Callable[[], None]] = None
        self._removed = False
        self._menu_order = asyncio.Lock()
        self._refreshing = False
        self._changed_again = False

    # ------------------------------------------------------------ messages
    def get_message(self) -> typing.Dict[str, typing.Any]:
        return {
            "event": "tray_icon_name_updated",
            "data": {
                "item_id": self.item_id,
                "service_name": self.service_name,
                "object_path": self.object_path,
                "item": self,
                "icon_name": self.icon_name,
                "icon_pixmap": self.icon_pixmap,
                "attention_icon_name": self.attention_icon_name,
                "attention_icon_pixmap": self.attention_icon_pixmap,
                "overlay_icon_name": self.overlay_icon_name,
                "overlay_icon_pixmap": self.overlay_icon_pixmap,
                "icon_theme_path": self.icon_theme_path,
                "status": self.status,
                "title": self.title,
                "tooltip": self.tooltip,
                "item_is_menu": self.item_is_menu,
            },
        }

    async def announce(self):
        """Tell the tray widget about this item (new item or changed icon)."""
        if self._removed:
            return
        try:
            self.ipc_server.handle_msg(self.get_message())
        except Exception as e:
            self.logger.error(f"Failed to broadcast tray update: {e}")

    def announce_removed(self):
        self._removed = True
        self.disconnect_signals()
        try:
            self.ipc_server.handle_msg(
                {
                    "event": "tray_icon_removed",
                    "data": {
                        "item_id": self.item_id,
                        "service_name": self.service_name,
                        "object_path": self.object_path,
                    },
                }
            )
        except Exception as e:
            self.logger.error(f"Failed to broadcast tray removal: {e}")

    # --------------------------------------------------------- properties
    async def _get(self, prop: str, default: Any = None) -> Any:
        """Read optional property ``prop`` (snake_case) from the item."""
        getter = getattr(self.item, f"get_{prop}", None)
        if getter is None:
            return default
        try:
            return await getter()
        except Exception:
            return default

    @staticmethod
    def _strip_markup(text: str) -> str:
        text = re.sub(r"<br\s*/?>", "\n", text or "", flags=re.I)
        return html.unescape(re.sub(r"<[^>]*>", "", text)).strip()

    async def refresh_properties(self):
        defaults = {
            "icon_name": "",
            "icon_pixmap": None,
            "attention_icon_name": "",
            "attention_icon_pixmap": None,
            "overlay_icon_name": "",
            "overlay_icon_pixmap": None,
            "icon_theme_path": "",
            "status": "Active",
            "title": "",
            "item_is_menu": False,
            "menu": "",
            "tool_tip": None,
        }
        reads = asyncio.gather(*(self._get(prop) for prop in defaults))
        values = await asyncio.wait_for(reads, CALL_TIMEOUT)
        found = {
            prop: value or default
            for (prop, default), value in zip(defaults.items(), values)
        }
        tip = found.pop("tool_tip")
        menu_path = str(found.pop("menu"))
        for prop, value in found.items():
            setattr(self, prop, value)
        texts = tip[2:4] if tip and len(tip) >= 4 else ("", "")
        title, text = (self._strip_markup(part) for part in texts)
        self.tooltip = (title, text) if title or text else (self.title, "")
        if menu_path != self.menu_path:
            self._forget_menu()
            self.menu_path = menu_path
            self._on_layout_updated()

    async def _is_service_name_valid(self) -> bool:
        """The name must still have an owner, otherwise retrying is pointless."""
        try:
            reply = await self.bus.call(
                Message(
                    destination="org.freedesktop.DBus",
                    path="/org/freedesktop/DBus",
                    interface="org.freedesktop.DBus",
                    member="NameHasOwner",
                    signature="s",
                    body=[self.service_name],
                )
            )
            return bool(reply.message_type == MessageType.METHOD_RETURN and reply.body[0])
        except Exception as e:
            self.logger.error(f"Service validation failed for {self.service_name}: {e}")
            return False

    async def initialize(self) -> bool:
        """Connect to the item (retrying: apps register before they are ready)."""
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            if not await self._is_service_name_valid():
                self.logger.info(f"{self.service_name} is gone, aborting init.")
                return False
            try:
                introspection = await self.bus.introspect(
                    self.service_name, self.object_path
                )
                self.proxy_object = self.bus.get_proxy_object(
                    self.service_name, self.object_path, introspection=introspection
                )
                self.item = None
                for interface in self.IFACES:
                    try:
                        self.item = self.proxy_object.get_interface(interface)
                        break
                    except Exception:
                        continue
                if self.item is None:
                    raise ValueError("No StatusNotifierItem interface found.")
                await self.refresh_properties()
                self._connect_signals()
                self.logger.info(
                    f"Initialized tray item {self.item_id} on attempt {attempt}"
                )
                return True
            except Exception as e:
                self.logger.warning(
                    f"Init attempt {attempt} failed for {self.item_id}: "
                    f"{e.__class__.__name__}"
                )
            if attempt < self.MAX_ATTEMPTS:
                await asyncio.sleep(self.RETRY_DELAY)
        self.logger.error(f"Giving up on tray item {self.item_id}")
        return False

    def _connect_signals(self):
        """Icons/status/tooltips change at runtime (unread badges, sync state)."""
        for name in self.SIGNALS:
            subscribe = getattr(self.item, name, None)
            if subscribe is not None:
                subscribe(self._on_item_changed)

    def disconnect_signals(self):
        for name in self.SIGNALS:
            forget = getattr(self.item, name.replace("on_", "off_", 1), None)
            if forget is not None:
                try:
                    forget(self._on_item_changed)
                except Exception:
                    pass  # was never connected
        self._forget_menu()

    def _on_item_changed(self, *_args):
        # An animated icon changes faster than it can be read.
        self._changed_again = True
        if not self._refreshing:
            self._refreshing = True
            asyncio.ensure_future(self._refresh_and_announce())

    async def _refresh_and_announce(self):
        try:
            while self._changed_again and not self._removed:
                self._changed_again = False
                await self.refresh_properties()
                await self.announce()
        except Exception as e:
            self.logger.error(f"Could not refresh {self.item_id}: {e!r}")
        finally:
            self._refreshing = False

    # ------------------------------------------------------------- clicks
    async def _call(self, method_name: str, *args) -> bool:
        func = getattr(self.item, f"call_{method_name}", None)
        if func is None:
            return False
        try:
            await asyncio.wait_for(func(*args), CALL_TIMEOUT)
            return True
        except Exception as e:
            self.logger.warning(f"{method_name} failed for {self.item_id}: {e!r}")
            return False

    @property
    def takes_token(self) -> bool:
        """Whether the app can use a token to bring its window to the front."""
        return hasattr(self.item, "call_provide_xdg_activation_token")

    async def provide_token(self, token: str):
        if token and self.takes_token:
            await self._call("provide_xdg_activation_token", token)

    async def activate(self, x: int = 0, y: int = 0) -> bool:
        return await self._call("activate", x, y)

    async def secondary_activate(self, x: int = 0, y: int = 0) -> bool:
        return await self._call("secondary_activate", x, y)

    async def context_menu(self, x: int = 0, y: int = 0) -> bool:
        return await self._call("context_menu", x, y)

    async def scroll(self, delta: int, orientation: str = "vertical") -> bool:
        return await self._call("scroll", delta, orientation)

    # ----------------------------------------------------------- dbusmenu
    async def _get_dbusmenu(self):
        if self._dbusmenu is not None:
            return self._dbusmenu
        if not self.menu_path or self.menu_path == "/":
            return None
        path = self.menu_path
        introspection = await self.bus.introspect(self.service_name, path)
        proxy = self.bus.get_proxy_object(self.service_name, path, introspection)
        iface = proxy.get_interface("com.canonical.dbusmenu")
        if self._dbusmenu is not None or path != self.menu_path:
            return self._dbusmenu  # changed, or someone else was faster
        # Subscribe exactly once; re-subscribing on every rebuild stacked up
        # handlers and caused rebuild storms.
        for name in self.MENU_SIGNALS:
            subscribe = getattr(iface, f"on_{name}", None)
            if subscribe is not None:
                subscribe(self._on_layout_updated)
        self._dbusmenu = iface
        return iface

    def _forget_menu(self):
        iface, self._dbusmenu = self._dbusmenu, None
        for name in self.MENU_SIGNALS if iface is not None else ():
            forget = getattr(iface, f"off_{name}", None)
            if forget is not None:
                forget(self._on_layout_updated)

    def _on_layout_updated(self, *_args):
        if self.on_layout_changed:
            self.on_layout_changed()

    async def fetch_menu_layout(
        self, parent: int = 0, about_to_show: bool = True
    ) -> typing.List[dict]:
        """The entries of the menu, or of the submenu ``parent``, as a nested list
        of dicts ([] if there are none).

        Args:
            about_to_show: Tell the app that the menu opens. Many fill it only
                then. Not for a menu that is open: some report a change each time.
        """
        iface = await self._get_dbusmenu()
        if iface is None:
            return []
        if about_to_show:
            try:
                await asyncio.wait_for(iface.call_about_to_show(parent), CALL_TIMEOUT)
            except Exception:
                pass
        call = iface.call_get_layout(parent, -1, self.MENU_PROPS)
        _revision, layout = await asyncio.wait_for(call, CALL_TIMEOUT)
        return self.parse_layout(layout)

    @classmethod
    def parse_layout(cls, layout) -> typing.List[dict]:
        """(ia{sv}av) root -> list of child item dicts."""
        _id, _props, children = layout
        return cls._parse_children(children)

    @classmethod
    def _parse_children(cls, children) -> typing.List[dict]:
        items: typing.List[dict] = []
        for child in children or []:
            value = child.value if isinstance(child, Variant) else child
            item_id, properties, grand_children = value
            props = {
                k: (v.value if isinstance(v, Variant) else v)
                for k, v in properties.items()
            }
            entry = {
                "id": item_id,
                "type": props.get("type", "standard"),
                "label": props.get("label", ""),
                "enabled": props.get("enabled", True),
                "visible": props.get("visible", True),
                "icon_name": props.get("icon-name"),
                "icon_data": props.get("icon-data"),
                "toggle_type": props.get("toggle-type", ""),
                "toggle_state": props.get("toggle-state", -1),
            }
            if grand_children or props.get("children-display") == "submenu":
                entry["submenu"] = cls._parse_children(grand_children)
            items.append(entry)
        return items

    async def menu_event(
        self, menu_item_id: int, event: str = "clicked", token: str = ""
    ) -> bool:
        """``clicked``, or ``opened`` and ``closed`` for a menu (0 is the root)."""
        async with self._menu_order:
            try:
                iface = await self._get_dbusmenu()
                if iface is None:
                    return False
                await self.provide_token(token)
                call = iface.call_event(menu_item_id, event, Variant("s", ""), 0)
                await asyncio.wait_for(call, CALL_TIMEOUT)
                return True
            except Exception as e:
                self.logger.warning(f"Menu {event} failed for {self.item_id}: {e!r}")
                return False
