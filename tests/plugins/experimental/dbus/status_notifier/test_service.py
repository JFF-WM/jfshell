"""The tray service against made-up apps on a D-Bus session of its own."""

import asyncio
import shutil
import subprocess
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest
from dbus_fast import Message, MessageType, PropertyAccess, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, dbus_property, method, signal

from src.plugins.experimental.dbus.status_notifier import _service as service

READ = PropertyAccess.READ
ENTRY = "(ia{sv}av)"


@pytest.fixture
def session(monkeypatch):
    """A bus that only the test uses."""
    if shutil.which("dbus-daemon") is None:
        pytest.skip("needs dbus-daemon")
    daemon = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    address = daemon.stdout.readline().strip()
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
    monkeypatch.setattr(service, "ConcurrencyHelper", lambda _panel: None)
    monkeypatch.setattr(
        service.StatusNotifierItem,
        "ipc_server",
        property(lambda self: self._ipc_server),
    )
    yield
    daemon.kill()
    daemon.wait()


class Item(ServiceInterface):
    def __init__(self, **values):
        super().__init__("org.kde.StatusNotifierItem")
        self.values = {"tip": ["", [], "", ""], "menu": "/Menu", **values}
        self.calls = []

    @dbus_property(access=READ)
    def IconName(self) -> "s":  # noqa: F821
        return "mail"

    @dbus_property(access=READ)
    def Title(self) -> "s":  # noqa: F821
        return "Mail"

    @dbus_property(access=READ)
    def OverlayIconName(self) -> "s":  # noqa: F821
        return "unread"

    @dbus_property(access=READ)
    def ToolTip(self) -> "(sa(iiay)ss)":  # noqa: F722
        return self.values["tip"]

    @dbus_property(access=READ)
    def Menu(self) -> "o":  # noqa: F821
        return self.values["menu"]

    @method()
    def Activate(self, x: "i", y: "i"):  # noqa: F821
        self.calls.append("activate")

    @method()
    def ProvideXdgActivationToken(self, token: "s"):  # noqa: F821
        self.calls.append(token)

    @signal()
    def NewMenu(self):
        pass


class Menu(ServiceInterface):
    """Its submenu 2 is filled when it is about to show."""

    def __init__(self, label="Open"):
        super().__init__("com.canonical.dbusmenu")
        self.label = label
        self.log = []
        self.inner = []

    @method()
    def GetLayout(self, parent: "i", depth: "i", names: "as") -> "u(ia{sv}av)":  # noqa
        self.log.append(("layout", parent))
        inner = [Variant(ENTRY, entry) for entry in self.inner]
        if parent == 2:
            return [1, [2, {}, inner]]
        submenu = {"children-display": Variant("s", "submenu")}
        entries = [[1, {"label": Variant("s", self.label)}, []], [2, submenu, inner]]
        return [1, [0, {}, [Variant(ENTRY, entry) for entry in entries]]]

    @method()
    def AboutToShow(self, entry: "i") -> "b":  # noqa: F821
        self.log.append(("about", entry))
        if entry == 2:
            self.inner = [[3, {"label": Variant("s", "Inner")}, []]]
        return True

    @method()
    def Event(self, entry: "i", event: "s", data: "v", time: "u"):  # noqa: F821
        self.log.append((event, entry))


def panel():
    made = MagicMock()
    made.ipc_server = NS(handle_msg=MagicMock())
    return made


async def start():
    watcher = service.StatusNotifierWatcher(service.WATCHER_BUS_NAME, panel())
    await watcher._run()
    return watcher


async def app(path="/StatusNotifierItem", menu=None, **values):
    bus = await MessageBus().connect()
    item = Item(**values)
    bus.export(path, item)
    if menu is not None:
        bus.export("/Menu", menu)
    return bus, item


async def register(bus, argument=None):
    return await asyncio.wait_for(
        bus.call(
            Message(
                destination=service.WATCHER_BUS_NAME,
                path=service.WATCHER_OBJECT_PATH,
                interface=service.WATCHER_BUS_NAME,
                member="RegisterStatusNotifierItem",
                signature="s",
                body=[bus.unique_name if argument is None else argument],
            )
        ),
        2,
    )


async def until(check):
    for _ in range(100):
        if check():
            return True
        await asyncio.sleep(0.03)
    return False


def run(test):
    asyncio.run(asyncio.wait_for(test(), 30))


async def only_item(watcher, bus):
    def mine():
        return [i for i in watcher.items.values() if i.owner == bus.unique_name]

    assert await until(mine)
    (item,) = mine()
    return item


def test_an_app_comes_and_goes(session):
    async def test():
        watcher = await start()
        bus, _ = await app()
        assert (await register(bus)).message_type == MessageType.METHOD_RETURN
        item = await only_item(watcher, bus)
        assert (item.icon_name, item.overlay_icon_name) == ("mail", "unread")
        bus.disconnect()
        assert await until(lambda: not watcher.items)

    run(test)


def test_apps_with_the_same_path_at_the_same_time(session):
    async def test():
        watcher = await start()
        apps = [await app("/org/ayatana/item") for _ in range(6)]
        await asyncio.gather(*(register(bus, "/org/ayatana/item") for bus, _ in apps))
        assert await until(lambda: len(watcher.items) == 6)

    run(test)


def test_an_app_that_waits_for_the_answer_before_it_talks(session):
    async def test():
        watcher = await start()
        bus, _ = await app()
        held, waiting = [], [True]

        def hold(message):
            if waiting[0] and message.message_type == MessageType.METHOD_CALL:
                held.append(message)
                return True

        bus.add_message_handler(hold)
        await register(bus)
        waiting[0] = False
        assert not watcher.items

    run(test)


def test_an_app_that_registers_by_name_and_by_path_has_one_icon(session):
    async def test():
        watcher = await start()
        bus, _ = await app()
        await bus.request_name("org.kde.StatusNotifierItem-1-1")
        await register(bus, "org.kde.StatusNotifierItem-1-1")
        await register(bus, "/StatusNotifierItem")
        await only_item(watcher, bus)
        await asyncio.sleep(0.3)
        assert len(watcher.items) == 1

    run(test)


def test_an_app_that_closes_while_it_is_added(session, monkeypatch):
    async def test():
        watcher = await start()
        bus, _ = await app()
        refresh = service.StatusNotifierItem.refresh_properties
        seen = []

        async def slow(self):
            bus.disconnect()
            await asyncio.sleep(0.3)
            await refresh(self)
            seen.append(self)

        monkeypatch.setattr(service.StatusNotifierItem, "refresh_properties", slow)
        await register(bus)
        assert await until(lambda: seen)
        await asyncio.sleep(0.2)
        assert not watcher.items and not watcher._registering

    run(test)


def test_a_wrong_registration_gets_an_error(session):
    async def test():
        await start()
        bus, _ = await app()
        assert (await register(bus, "")).message_type == MessageType.ERROR

    run(test)


def test_tooltip(session):
    async def test():
        watcher = await start()
        bus, _ = await app()
        await register(bus)
        assert (await only_item(watcher, bus)).tooltip == ("Mail", "")
        bus, _ = await app(tip=["", [], "A &amp; B", "<b>1</b> &lt; 2<br/>new"])
        await register(bus)
        assert (await only_item(watcher, bus)).tooltip == ("A & B", "1 < 2\nnew")

    run(test)


def test_a_submenu_is_filled_when_it_opens(session):
    async def test():
        watcher = await start()
        menu = Menu()
        bus, _ = await app(menu=menu)
        await register(bus)
        item = await only_item(watcher, bus)
        layout = await item.fetch_menu_layout()
        assert layout[1]["submenu"] == []
        assert [e["label"] for e in await item.fetch_menu_layout(2)] == ["Inner"]
        menu.log.clear()
        await item.fetch_menu_layout(about_to_show=False)
        assert menu.log == [("layout", 0)]

    run(test)


def test_another_menu(session):
    async def test():
        watcher = await start()
        bus, fake = await app(menu=Menu("Old"))
        await register(bus)
        item = await only_item(watcher, bus)
        assert (await item.fetch_menu_layout())[0]["label"] == "Old"
        bus.export("/Other", Menu("New"))
        fake.values["menu"] = "/Other"
        fake.NewMenu()
        assert await until(lambda: item.menu_path == "/Other")
        assert (await item.fetch_menu_layout())[0]["label"] == "New"

    run(test)


def test_the_token_comes_before_the_click(session):
    async def test():
        watcher = await start()
        bus, fake = await app()
        await register(bus)
        item = await only_item(watcher, bus)
        assert item.takes_token
        await item.provide_token("abc")
        await item.activate()
        assert fake.calls == ["abc", "activate"]

    run(test)


def test_a_click_in_the_menu_comes_before_its_closing(session):
    async def test():
        watcher = await start()
        menu = Menu()
        bus, fake = await app(menu=menu)
        await register(bus)
        item = await only_item(watcher, bus)
        await asyncio.gather(
            item.menu_event(1, "clicked", "abc"), item.menu_event(0, "closed")
        )
        assert menu.log == [("clicked", 1), ("closed", 0)]
        assert fake.calls == ["abc"]

    run(test)


def test_a_closed_tray_leaves_the_name_to_the_next(session):
    async def test():
        first = await start()
        bus, _ = await app()
        await register(bus)
        await only_item(first, bus)
        first.close()
        assert not first.items
        await asyncio.sleep(0.2)
        second = await start()
        assert second._other is None
        await register(bus)
        await only_item(second, bus)

    run(test)


def test_the_items_of_another_tray(session):
    async def test():
        other = await start()
        old, _ = await app()
        await register(old)
        await only_item(other, old)
        ours = await start()
        assert ours._other == other.bus.unique_name
        await only_item(ours, old)
        new, _ = await app()
        await register(new)
        await only_item(ours, new)
        new.disconnect()
        assert await until(lambda: len(ours.items) == 1)
        # The other tray ends: this one takes over, with what it shows.
        other.close()
        assert await until(lambda: ours._other is None)
        await register(old)
        latest, _ = await app()
        await register(latest)
        await only_item(ours, latest)
        assert len(ours.items) == 2

    run(test)
