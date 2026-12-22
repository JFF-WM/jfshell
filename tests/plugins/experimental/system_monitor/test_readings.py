import sys
from types import SimpleNamespace as NS

from src.plugins.experimental.system_monitor._readings import (
    GIB,
    Reader,
    disk_name,
    parse_nvidia,
    percent_level,
    pick_disks,
    sort_temperatures,
    temperature_level,
)


def _sensor(current, label="", critical=None):
    return NS(current=current, label=label, critical=critical)


def test_levels():
    assert [percent_level(p) for p in (0, 79, 80, 94.9, 95)] == ["", "", "warn", "warn", "critical"]
    assert temperature_level(74, None) == ""
    assert temperature_level(75, None) == "warn"
    assert temperature_level(80, 100.0) == ""
    assert temperature_level(100, 100.0) == "critical"


def test_temperatures_go_where_they_belong():
    cpu, gpu, others = sort_temperatures(
        {
            "k10temp": [_sensor(59.75, "Tctl"), _sensor(48, "Tccd1")],
            "amdgpu": [_sensor(44, "edge"), _sensor(50, "junction")],
            "mt7921_phy0": [_sensor(48)],
            "nvme": [
                _sensor(41, "Composite"),
                _sensor(60, "Sensor 1"),
                _sensor(39, "Composite"),
            ],
            "empty": [],
        }
    )
    assert cpu.celsius == 59.75
    assert gpu.celsius == 44
    assert [(t.name, t.celsius) for t in others] == [("Wi-Fi", 48), ("SSD 1", 41), ("SSD 2", 39)]


def test_a_device_mounted_twice_is_shown_once():
    def part(device, mountpoint, fstype="btrfs"):
        return NS(device=device, mountpoint=mountpoint, fstype=fstype)

    def usage(mountpoint):
        if mountpoint == "/secret":
            raise PermissionError
        return NS(used=GIB, total=4 * GIB, percent=25.0)

    disks = pick_disks(
        [
            part("/dev/a", "/home"),
            part("/dev/a", "/"),
            part("/dev/b", "/mnt/Games"),
            part("/dev/c", "/secret"),
            part("/dev/loop1", "/snap/x", "squashfs"),
        ],
        usage,
    )
    assert [(d.name, d.used_gb, d.percent) for d in disks] == [("System", 1, 25), ("Games", 1, 25)]


def test_disk_name():
    assert disk_name("/home") == "Home"
    assert disk_name("/run/media/neo/Backup") == "Backup"


def test_amd_load_is_a_fraction(monkeypatch):
    card = NS(
        name="RX",
        query_load=lambda: 0.1,
        query_vram_usage=lambda: GIB,
        memory_info={"vram_size": 16 * GIB},
    )
    library = NS(detect_gpus=lambda: 1, get_gpu=lambda _i: card)
    monkeypatch.setitem(sys.modules, "pyamdgpuinfo", library)
    gpu = Reader()._read_amd()
    assert (gpu.percent, gpu.used_gb, gpu.total_gb) == (10, 1, 16)


def test_parse_nvidia():
    gpu = parse_nvidia("GeForce RTX 3060, 35, 2048, 12288\n")
    assert (gpu.name, gpu.percent, gpu.used_gb, gpu.total_gb) == ("GeForce RTX 3060", 35, 2, 12)
    assert parse_nvidia("") is None
