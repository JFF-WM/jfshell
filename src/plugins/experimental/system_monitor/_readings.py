"""What the system monitor page shows, read from the system. No GTK here."""

import shutil
import subprocess
from typing import List, NamedTuple, Optional

from src.shared.i18n import tr



GIB = 1024**3
WARN, CRITICAL = "warn", "critical"
# Degrees below its critical temperature at which a sensor starts to warn.
TEMP_MARGIN = 10
DEFAULT_CRITICAL_TEMP = 85

CPU_SENSORS = ("k10temp", "zenpower", "coretemp", "cpu_thermal")
GPU_SENSORS = ("amdgpu", "radeon", "nouveau", "i915", "xe")
SENSOR_NAMES = {
    "nvme": "SSD",
    "drivetemp": tr("Disk"),
    "acpitz": tr("Board"),
    "pch_cannonlake": tr("Chipset"),
}
WIFI_SENSORS = ("mt79", "iwlwifi", "ath1", "rtw8", "brcmfmac")
# Read-only images that are always full.
IMAGE_FILESYSTEMS = ("squashfs", "iso9660", "erofs")


class Temperature(NamedTuple):
    name: str
    celsius: float
    level: str


class Gpu(NamedTuple):
    name: str
    percent: float
    used_gb: float
    total_gb: float


class Disk(NamedTuple):
    name: str
    mountpoint: str
    used_gb: float
    total_gb: float
    percent: float


class Readings(NamedTuple):
    memory: tuple  # used GB, total GB, percent
    gpu: Optional[Gpu]
    cpu_temp: Optional[Temperature]
    gpu_temp: Optional[Temperature]
    other_temps: List[Temperature]
    disks: List[Disk]
    battery: Optional[tuple]  # percent, charging


def percent_level(percent: float) -> str:
    """``""``, ``warn`` or ``critical`` for how full or busy something is."""
    return CRITICAL if percent >= 95 else WARN if percent >= 80 else ""


def temperature_level(celsius: float, critical: Optional[float]) -> str:
    critical = critical or DEFAULT_CRITICAL_TEMP
    if celsius >= critical:
        return CRITICAL
    return WARN if celsius >= critical - TEMP_MARGIN else ""


def disk_name(mountpoint: str) -> str:
    names = {"/": tr("System"), "/home": tr("Home", ctx="folder")}
    return names.get(mountpoint) or mountpoint.rstrip("/").rsplit("/", 1)[-1]


def sensor_name(driver: str) -> str:
    if driver.startswith(WIFI_SENSORS):
        return "Wi-Fi"
    return SENSOR_NAMES.get(driver) or driver.replace("_", " ").title()


def sort_temperatures(sensors: dict) -> tuple:
    """``psutil`` sensors as the CPU's, the graphics card's and all others."""
    cpu = gpu = None
    others = []
    for driver, entries in sensors.items():
        # An SSD has several sensors; "Composite" is the one of the whole drive.
        drives = [e for e in entries if e.label == "Composite"]
        found = drives if driver == "nvme" and drives else entries[:1]
        for number, entry in enumerate(found, 1):
            name = sensor_name(driver)
            if len(found) > 1:
                name = f"{name} {number}"
            reading = Temperature(
                name, entry.current, temperature_level(entry.current, entry.critical)
            )
            if driver in CPU_SENSORS:
                cpu = cpu or reading
            elif driver in GPU_SENSORS:
                gpu = gpu or reading
            else:
                others.append(reading)
    return cpu, gpu, others


def pick_disks(partitions, usage) -> List[Disk]:
    """One entry per device: btrfs subvolumes and bind mounts share theirs.

    ``usage`` gives the usage of a mount point and may raise OSError.
    """
    disks, devices = [], set()
    for part in sorted(partitions, key=lambda p: (len(p.mountpoint), p.mountpoint)):
        if part.fstype in IMAGE_FILESYSTEMS or part.device in devices:
            continue
        try:
            use = usage(part.mountpoint)
        except OSError:
            continue
        devices.add(part.device)
        disks.append(
            Disk(
                disk_name(part.mountpoint),
                part.mountpoint,
                use.used / GIB,
                use.total / GIB,
                use.percent,
            )
        )
    return disks


def parse_nvidia(output: str) -> Optional[Gpu]:
    """The first card of ``nvidia-smi``: name, load, used and total MiB."""
    try:
        name, load, used, total = output.strip().splitlines()[0].split(",")
        return Gpu(name.strip(), float(load), float(used) / 1024, float(total) / 1024)
    except (IndexError, ValueError):
        return None


class Reader:
    """Takes the readings that are too slow for the GTK thread."""

    def __init__(self):
        self._amd = None
        self._amd_missing = False
        self._nvidia = shutil.which("nvidia-smi")

    def read(self) -> Readings:
        import psutil

        memory = psutil.virtual_memory()
        battery = psutil.sensors_battery()
        cpu, gpu, others = sort_temperatures(psutil.sensors_temperatures())
        return Readings(
            memory=(
                (memory.total - memory.available) / GIB,
                memory.total / GIB,
                memory.percent,
            ),
            gpu=self._read_amd() or self._read_nvidia(),
            cpu_temp=cpu,
            gpu_temp=gpu,
            other_temps=others,
            disks=pick_disks(psutil.disk_partitions(all=False), psutil.disk_usage),
            battery=(battery.percent, battery.power_plugged) if battery else None,
        )

    def _read_amd(self) -> Optional[Gpu]:
        if self._amd_missing:
            return None
        try:
            if self._amd is None:
                import pyamdgpuinfo

                if not pyamdgpuinfo.detect_gpus():
                    raise LookupError("no AMD card")
                self._amd = pyamdgpuinfo.get_gpu(0)
            return Gpu(
                self._amd.name or tr("AMD graphics"),
                self._amd.query_load() * 100,  # it gives 0 to 1
                self._amd.query_vram_usage() / GIB,
                self._amd.memory_info["vram_size"] / GIB,
            )
        except Exception:
            self._amd_missing = self._amd is None
            return None

    def _read_nvidia(self) -> Optional[Gpu]:
        if not self._nvidia:
            return None
        try:
            result = subprocess.run(
                [
                    self._nvidia,
                    "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return parse_nvidia(result.stdout)
