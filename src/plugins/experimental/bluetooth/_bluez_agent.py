"""A minimal BlueZ pairing agent.

It answers only for the device the user is pairing. Headphones and speakers
pair without a question; a device that uses a code makes the page show it, ask
for it or have the user compare it. No code is ever confirmed on its own.
"""

from typing import Any, Awaitable, Callable, NamedTuple, Optional

from dbus_fast import DBusError
from dbus_fast.service import ServiceInterface, method

AGENT_PATH = "/org/jfshell/bluetooth/agent"
AGENT_CAPABILITY = "KeyboardDisplay"
_REJECTED = "org.bluez.Error.Rejected"

# Kinds of question
SHOW = "show"  # type this code on the device
COMPARE = "compare"  # is it the same code on the device?
ENTER = "enter"  # type the code of the device here


class Question(NamedTuple):
    kind: str
    device: str
    code: str = ""


# Returns the code or True, and None when the user said no. Called with None
# when there is nothing left to ask.
Ask = Callable[[Optional[Question]], Awaitable[Any]]


class PairingAgent(ServiceInterface):
    """Implements ``org.bluez.Agent1`` for one pairing the user started."""

    def __init__(self, device_path: str, ask: Ask) -> None:
        super().__init__("org.bluez.Agent1")
        self._device = device_path
        self._ask = ask

    async def _answer(self, kind: str, device: str, code: str = "") -> Any:
        if device != self._device:
            raise DBusError(_REJECTED, "Not the device being paired")
        answer = await self._ask(Question(kind, device, code))
        if answer is None:
            raise DBusError(_REJECTED, "Rejected by the user")
        return answer

    @method()
    def Release(self):
        """BlueZ is done with the agent."""

    @method()
    async def Cancel(self):
        """The pairing was cancelled."""
        await self._ask(None)

    @method()
    def RequestAuthorization(self, device: "o"):  # noqa: F821
        """Pairing without a code: accept the device the user picked."""
        self._check(device)

    @method()
    def AuthorizeService(self, device: "o", uuid: "s"):  # noqa: F821
        """Profile access: accept it for the device the user picked."""
        self._check(device)

    def _check(self, device: str) -> None:
        if device != self._device:
            raise DBusError(_REJECTED, "Not the device being paired")

    @method()
    async def RequestPinCode(self, device: "o") -> "s":  # noqa: F821
        return str(await self._answer(ENTER, device))

    @method()
    async def RequestPasskey(self, device: "o") -> "u":  # noqa: F821
        text = str(await self._answer(ENTER, device))
        if not (text.isdigit() and len(text) <= 6):
            raise DBusError(_REJECTED, "The code has up to 6 digits")
        return int(text)

    @method()
    async def RequestConfirmation(self, device: "o", passkey: "u"):  # noqa: F821
        await self._answer(COMPARE, device, f"{passkey:06d}")

    @method()
    async def DisplayPinCode(self, device: "o", pincode: "s"):  # noqa: F821
        await self._answer(SHOW, device, pincode)

    @method()
    async def DisplayPasskey(
        self, device: "o", passkey: "u", entered: "q"  # noqa: F821
    ):
        # Called again for every digit typed on the device.
        await self._answer(SHOW, device, f"{passkey:06d}")
