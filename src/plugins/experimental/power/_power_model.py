"""Pure helpers of the Power page: reading /sys/class/power_supply and formatting.

Nothing here touches GTK, D-Bus or subprocesses. The only I/O is reading the
sysfs files under the directory given to ``read_snapshot``.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from src.shared.i18n import tr



SUPPLY_DIR = "/sys/class/power_supply"

CHARGING = "charging"
DISCHARGING = "discharging"
FULL = "full"
IDLE = "idle"  # plugged in but not charging, e.g. held at a charge limit
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Battery:
    """One system battery. Energy is in Wh, power in W."""

    percent: Optional[float]
    status: str
    energy_now: Optional[float] = None
    energy_full: Optional[float] = None
    energy_design: Optional[float] = None
    power: Optional[float] = None
    cycles: Optional[int] = None
    charge_limit: Optional[int] = None


@dataclass(frozen=True)
class Device:
    """Battery of a peripheral such as a mouse or a keyboard."""

    name: str
    percent: Optional[int]
    level: str = ""  # "Normal", "Low"... for devices without a percentage


@dataclass(frozen=True)
class Snapshot:
    batteries: tuple[Battery, ...] = ()
    devices: tuple[Device, ...] = ()
    ac_online: Optional[bool] = None


@dataclass(frozen=True)
class Summary:
    """All system batteries seen as one."""

    percent: int
    state: str
    on_battery: bool
    seconds_left: Optional[int] = None  # until empty, or until full/limit
    health: Optional[int] = None
    power: Optional[float] = None
    energy_full: Optional[float] = None
    energy_design: Optional[float] = None
    cycles: Optional[int] = None
    charge_limit: Optional[int] = None


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _number(path: Path) -> Optional[int]:
    try:
        return int(_text(path))
    except ValueError:
        return None


def _energy(device: Path, suffix: str) -> Optional[float]:
    """``energy_<suffix>`` in Wh, else ``charge_<suffix>`` (uAh) times the voltage."""
    value = _number(device / f"energy_{suffix}")
    if value is not None:
        return value / 1e6
    charge = _number(device / f"charge_{suffix}")
    volts = _number(device / "voltage_min_design") or _number(device / "voltage_now")
    if charge is None or not volts:
        return None
    return charge / 1e6 * volts / 1e6


def _power(device: Path) -> Optional[float]:
    value = _number(device / "power_now")
    if value is not None:
        return abs(value) / 1e6
    current = _number(device / "current_now")
    volts = _number(device / "voltage_now")
    if current is None or volts is None:
        return None
    return abs(current) / 1e6 * volts / 1e6


def _battery(device: Path) -> Battery:
    now = _energy(device, "now")
    full = _energy(device, "full")
    percent: Optional[float] = _number(device / "capacity")
    if percent is None and now is not None and full:
        percent = now / full * 100
    limit = _number(device / "charge_control_end_threshold")
    cycles = _number(device / "cycle_count")
    return Battery(
        percent=percent,
        status=_text(device / "status"),
        energy_now=now,
        energy_full=full,
        energy_design=_energy(device, "full_design"),
        power=_power(device),
        cycles=cycles if cycles and cycles > 0 else None,
        charge_limit=limit if limit is not None and 0 < limit < 100 else None,
    )


def read_snapshot(root: str = SUPPLY_DIR) -> Snapshot:
    """Batteries, peripheral batteries and AC state found under ``root``."""
    batteries: list[Battery] = []
    devices: list[Device] = []
    mains: list[bool] = []
    try:
        entries = sorted(Path(root).iterdir())
    except OSError:
        return Snapshot()
    for device in entries:
        kind = _text(device / "type")
        if kind == "Mains":
            online = _number(device / "online")
            if online is not None:
                mains.append(online == 1)
            continue
        if kind != "Battery" or _number(device / "present") == 0:
            continue
        if _text(device / "scope") == "Device":
            percent = _number(device / "capacity")
            level = _text(device / "capacity_level")
            if percent is None and level in ("", "Unknown"):
                continue
            name = _text(device / "model_name") or device.name
            devices.append(Device(name, percent, level))
            continue
        battery = _battery(device)
        if battery.percent is not None:
            batteries.append(battery)
    return Snapshot(
        tuple(batteries), tuple(devices), any(mains) if mains else None
    )


def _total(values: list) -> Optional[float]:
    """Sum, or None when any battery does not report the value."""
    if not values or any(v is None for v in values):
        return None
    return sum(values)


def summarize(snapshot: Snapshot) -> Optional[Summary]:
    """One view over all system batteries, None on a machine without any."""
    batteries = snapshot.batteries
    if not batteries:
        return None
    statuses = {b.status for b in batteries}
    if "Charging" in statuses:
        state = CHARGING
    elif "Discharging" in statuses:
        state = DISCHARGING
    elif statuses == {"Full"}:
        state = FULL
    elif statuses & {"Full", "Not charging"}:
        state = IDLE
    else:
        state = UNKNOWN
    now = _total([b.energy_now for b in batteries])
    full = _total([b.energy_full for b in batteries])
    design = _total([b.energy_design for b in batteries])
    if len(batteries) > 1 and now is not None and full:
        percent = now / full * 100
    else:
        percent = sum(b.percent for b in batteries) / len(batteries)
    # An idle second battery reports 0 W, the working one carries the load.
    powers = [b.power for b in batteries if b.power is not None]
    power = sum(powers) if powers else None
    limit = batteries[0].charge_limit
    seconds = None
    if power and power > 0.1 and now is not None and full:
        if state == DISCHARGING:
            seconds = int(now / power * 3600)
        elif state == CHARGING:
            target = full * (limit or 100) / 100
            if target > now:
                seconds = int((target - now) / power * 3600)
        # Right after plugging in, the reported rate can be nonsense.
        if seconds is not None and seconds > 48 * 3600:
            seconds = None
    cycles = [b.cycles for b in batteries if b.cycles is not None]
    return Summary(
        percent=max(0, min(100, round(percent))),
        state=state,
        on_battery=state == DISCHARGING
        or (state == UNKNOWN and snapshot.ac_online is False),
        seconds_left=seconds,
        health=min(100, round(full / design * 100)) if full and design else None,
        power=power,
        energy_full=full,
        energy_design=design,
        cycles=max(cycles) if cycles else None,
        charge_limit=limit,
    )


def format_duration(seconds: int) -> str:
    """``"2 h 05 min"`` or ``"45 min"``."""
    hours, minutes = divmod(max(0, seconds) // 60, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


def state_text(summary: Summary) -> str:
    """Line under the percentage."""
    left = summary.seconds_left
    if summary.state == CHARGING:
        if left is None:
            return tr("Charging")
        goal = (
            f"{summary.charge_limit}%"
            if summary.charge_limit
            else tr("full", ctx="battery")
        )
        return tr(
            "Charging · {duration} until {goal}",
            duration=format_duration(left),
            goal=goal,
        )
    if summary.state == DISCHARGING:
        if left is None:
            return tr("On battery")
        return tr("On battery · {duration} left", duration=format_duration(left))
    if summary.state == FULL:
        return tr("Fully charged")
    if summary.state == IDLE:
        return tr("Plugged in, not charging")
    return tr("On battery") if summary.on_battery else tr("Plugged in")


def icon_candidates(summary: Summary) -> list[str]:
    """Theme icon names to try in order, new naming first."""
    percent = summary.percent
    level = max(0, min(100, int(percent / 10 + 0.5) * 10))
    if percent >= 90:
        name = "full"
    elif percent >= 40:
        name = "good"
    elif percent >= 15:
        name = "low"
    elif percent >= 5:
        name = "caution"
    else:
        name = "empty"
    suffix = ""
    if summary.state == FULL or (not summary.on_battery and level == 100):
        suffix = "-charged"
    elif not summary.on_battery:
        suffix = "-charging"
    return [
        f"battery-level-{level}{suffix}-symbolic",
        f"battery-{name}{suffix}-symbolic",
        "battery-symbolic",
    ]


def warning_level(summary: Optional[Summary], low: int, critical: int) -> int:
    """0 fine, 1 low, 2 critical. Only a discharging battery warns."""
    if summary is None or not summary.on_battery:
        return 0
    if summary.percent <= critical:
        return 2
    if summary.percent <= low:
        return 1
    return 0
