"""Tests: the pairing agent never accepts a code by itself."""

import asyncio

import pytest

dbus_fast = pytest.importorskip("dbus_fast")

from src.plugins.experimental.bluetooth import _bluez_agent as agent_module  # noqa: E402

DEVICE = "/org/bluez/hci0/dev_AA"


def call(name, *args, answer=None, device=DEVICE):
    """Calls one agent method; gives its result and the questions it asked."""
    asked = []

    async def ask(question):
        asked.append(question)
        return answer

    agent = agent_module.PairingAgent(DEVICE, ask)
    function = getattr(type(agent), name)
    function = getattr(function, "__wrapped__", function)
    result = function(agent, device, *args)
    if asyncio.iscoroutine(result):
        result = asyncio.run(result)
    return result, asked


def test_compare_needs_a_yes():
    _, asked = call("RequestConfirmation", 42, answer=True)
    assert asked == [agent_module.Question("compare", DEVICE, "000042")]
    with pytest.raises(dbus_fast.DBusError):
        call("RequestConfirmation", 42, answer=None)


def test_typed_codes():
    assert call("RequestPinCode", answer="0000")[0] == "0000"
    assert call("RequestPasskey", answer="001234")[0] == 1234
    for wrong in ("12x", "1234567"):
        with pytest.raises(dbus_fast.DBusError):
            call("RequestPasskey", answer=wrong)


def test_only_the_device_being_paired():
    call("AuthorizeService", "uuid")
    call("RequestAuthorization")
    for name, args in (
        ("AuthorizeService", ("uuid",)),
        ("RequestAuthorization", ()),
        ("RequestConfirmation", (1,)),
    ):
        with pytest.raises(dbus_fast.DBusError):
            call(name, *args, answer=True, device="/org/bluez/hci0/dev_BB")
