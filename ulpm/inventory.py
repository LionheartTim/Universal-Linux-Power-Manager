"""ULPM v0.1: conservative, cross-distribution, READ-ONLY Linux power inventory.

No writes to /sys, /proc, configuration files, system services or devices.
No subprocess invocation that changes state. Data is read on demand and cached
by the HTTP app until its user explicitly requests Refresh.
"""
from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .device_names import describe_pci, find_pci_parent, lspci_devices, pci_db, plain_audio_name

from . import __version__ as VERSION
CATEGORIES = [
    "Input", "Controllers", "Audio", "Displays", "USB", "CPU", "GPU",
    "Network", "Storage", "Battery", "Thermal", "System", "PCI & Other",
]

POWER_PROPERTIES = {
    "control": ("Runtime power control", "auto permits runtime suspend; on blocks runtime suspend. Neither value guarantees a specific power draw."),
    "runtime_status": ("Runtime status", "Current device runtime power state. Read-only telemetry."),
    "autosuspend_delay_ms": ("Autosuspend delay", "Kernel autosuspend delay in milliseconds. A negative value can prevent runtime suspend for supporting devices."),
    "wakeup": ("Wake-up permission", "Whether the device may be used as a system wake-up source; not the same as runtime suspend."),
    "runtime_active_time": ("Runtime active time", "Cumulative active time in milliseconds (telemetry)."),
    "runtime_suspended_time": ("Runtime suspended time", "Cumulative suspended time in milliseconds (telemetry)."),
}


def read_text(path: Path, max_bytes: int = 2048) -> str | None:
    """Read a small UTF-8-ish sysfs/config attribute without writing anything."""
    try:
        with path.open("rb") as f:
            raw = f.read(max_bytes)
        val = raw.decode("utf-8", "replace").strip("\x00\r\n\t ")
        return val if val else None
    except (OSError, ValueError):
        return None


def run_readonly(cmd: list[str], seconds: float = 1.7) -> str | None:
    """Allowlisted informational commands only; no shell, never elevate privileges."""
    allowed = {"powerprofilesctl", "tuned-adm", "iw", "ethtool", "busctl"}
    if not cmd or cmd[0] not in allowed or not shutil.which(cmd[0]):
        return None
    if cmd[0] == "busctl" and (len(cmd) != 7 or cmd[1:6] != [
            "--system", "get-property", "org.freedesktop.UPower.PowerProfiles",
            "/org/freedesktop/UPower/PowerProfiles", "org.freedesktop.UPower.PowerProfiles"]
            or cmd[6] not in ("ActiveProfile", "Profiles")):
        return None
    if cmd[0] == "powerprofilesctl" and cmd[1:] not in (["get"], ["list"]):
        return None
    if cmd[0] == "tuned-adm" and cmd[1:] not in (["active"], ["list"]):
        return None
    if cmd[0] == "iw" and not (len(cmd) == 5 and cmd[1] == "dev" and cmd[3:] == ["get", "power_save"] and re.fullmatch(r"[\w.:-]{1,32}", cmd[2])):
        return None
    if cmd[0] == "ethtool" and not (len(cmd) == 2 and re.fullmatch(r"[\w.:-]{1,32}", cmd[1])):
        return None
    try:
        timeout = max(seconds, 4.0) if cmd[0] in ("tuned-adm", "powerprofilesctl", "busctl") else seconds
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        limit = 8192 if (cmd[0] == "tuned-adm" and cmd[1:] == ["list"]) or cmd[0] == "busctl" else 2048
        return result.stdout.strip()[:limit] if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


@dataclass
class Item:
    category: str
    name: str
    source: Path
    kind: str = "Device"
    details: str = ""
    properties: list[dict[str, str]] = field(default_factory=list)
    seen: set[str] = field(default_factory=set, repr=False)
    physical_name: str = ""
    physical_id: str = ""

    def add(self, key: str, label: str, value: str | None, source: Path | str,
            description: str = "", scope: str = "This device") -> None:
        if value is None or key in self.seen:
            return
        self.seen.add(key)
        self.properties.append({
            "key": key, "label": label, "value": value,
            "source": str(source), "description": description, "scope": scope,
        })

    def serialize(self) -> dict[str, Any]:
        source = str(self.source)
        return {
            "id": hashlib.sha256((self.category + "\n" + source).encode()).hexdigest()[:16],
            "category": self.category, "name": self.name, "kind": self.kind,
            "details": self.details, "source": source,
            "physical_name": self.physical_name, "physical_id": self.physical_id,
            "properties": self.properties, "setting_count": len(self.properties),
        }


class Inventory:
    def __init__(self, root: Path | str = "/sys", *, external_commands: bool = True):
        self.root = Path(root)
        self.external_commands = external_commands and self.root == Path("/sys")
        self.items: dict[tuple[str, str], Item] = {}
        self.notes: list[str] = []
        # Discover PCI descriptions once, never once per card/device.
        self._pci_names: dict[str, tuple[str, str]] | None = None
        self._pci_database = None

    def pci_identity(self, node: Path) -> str:
        if self._pci_names is None:
            self._pci_names = lspci_devices() if self.external_commands else {}
            # Mock trees never consult the host's PCI name database.
            self._pci_database = pci_db() if self.external_commands else ({}, {})
        return describe_pci(node, self._pci_names, self._pci_database)

    def path(self, rel: str) -> Path:
        return self.root / rel

    def iter_dir(self, rel: str, pattern: str = "*", limit: int = 1000) -> list[Path]:
        try:
            return sorted(self.path(rel).glob(pattern), key=lambda p: p.name)[:limit]
        except (OSError, ValueError):
            return []

    def add(self, category: str, name: str, source: Path, kind: str = "Device", details: str = "") -> Item:
        key = (category, str(source))
        if key not in self.items:
            self.items[key] = Item(category, name, source, kind, details)
        return self.items[key]

    def attach_usb_identity(self, item: Item, path: Path) -> None:
        """Find the *physical USB product* behind an input/HID interface.

        HID devices often expose fake keyboard or mouse interfaces for media
        keys, macros, or LEDs. Those interface names are not reliable device
        types. Follow the existing sysfs links to their physical USB parent.
        This helper is read-only and also works with a mock sysfs tree.
        """
        parent = path.resolve(strict=False)
        root = self.root.resolve(strict=False)
        for node in (parent, *parent.parents):
            try:
                node.relative_to(root)
            except ValueError:
                break
            vid = read_text(node / "idVendor")
            pid = read_text(node / "idProduct")
            if vid and pid:
                product = read_text(node / "product") or ""
                vendor = read_text(node / "manufacturer") or ""
                if product:
                    # Avoid repeated manufacturer prefixes, e.g. SteelSeries SteelSeries.
                    item.physical_name = (product if not vendor or
                        product.casefold().startswith(vendor.casefold()) else f"{vendor} {product}")
                item.physical_id = str(node)
                return

    def include_attributes(self, item: Item, base: Path, names: Iterable[str], scope: str = "This device", prefix: str = "") -> None:
        for attr in names:
            p = base / attr
            val = read_text(p)
            if val is None:
                continue
            desc = "Current value reported by the Linux driver."
            label = attr.replace("_", " ").capitalize()
            if attr in POWER_PROPERTIES:
                label, desc = POWER_PROPERTIES[attr]
            item.add(prefix + attr, label, val, p, desc, scope)

    def read_runtime_pm(self, item: Item, base: Path, *, inherit: bool = True) -> None:
        # A child input node may inherit relevant power management from its
        # parent USB/HID device. The UI identifies that scope explicitly.
        cur = base.resolve(strict=False)
        root = self.root.resolve(strict=False)
        for i in range(9 if inherit else 1):
            try:
                cur.relative_to(root)
            except ValueError:
                break
            attrs = [k for k in POWER_PROPERTIES if (cur / "power" / k).exists()]
            if attrs:
                scope = "This device" if i == 0 else "Parent/shared device (affects more than this endpoint)"
                self.include_attributes(item, cur / "power", attrs, scope=scope, prefix="runtime_")
                if any(k in attrs for k in ("control", "autosuspend_delay_ms", "wakeup")):
                    break
            if cur == root:
                break
            cur = cur.parent

    def scan_input(self) -> None:
        for p in self.iter_dir("class/input", "input*", 512):
            if not re.fullmatch(r"input\d+", p.name):
                continue
            name = read_text(p / "name") or p.name
            low = name.lower()
            if re.search(r"gamepad|joystick|controller|wheel|xbox|playstation|dualsense|dualshock|steam deck", low):
                cat = "Controllers"
            else:
                cat = "Input"
            item = self.add(cat, name, p, "Input device", p.name)
            self.attach_usb_identity(item, p)
            self.read_runtime_pm(item, p)
            self.include_attributes(item, p / "device", ["power_state"])

    def scan_usb(self) -> None:
        for p in self.iter_dir("bus/usb/devices", "*", 1024):
            if ":" in p.name:  # skip individual interfaces; physical USB device only
                continue
            vid, pid = read_text(p / "idVendor"), read_text(p / "idProduct")
            if not (vid and pid):
                continue
            product = read_text(p / "product") or "USB device"
            vendor = read_text(p / "manufacturer")
            name = f"{product}" if not vendor or product.lower().startswith(vendor.lower()) else f"{vendor} · {product}"
            item = self.add("USB", name, p, "USB device", f"{p.name} · {vid}:{pid}")
            self.attach_usb_identity(item, p)
            self.read_runtime_pm(item, p, inherit=False)

    def scan_audio(self) -> None:
        for p in self.iter_dir("class/sound", "card*", 128):
            if not re.fullmatch(r"card\d+", p.name):
                continue
            card_name = read_text(p / "id") or p.name
            item = self.add("Audio", plain_audio_name(card_name), p, "Sound card", p.name)
            self.attach_usb_identity(item, p)
            if item.physical_name:
                item.name = item.physical_name
            else:
                pci_parent = find_pci_parent(p)
                if pci_parent:
                    item.name = self.pci_identity(pci_parent)
            self.read_runtime_pm(item, p)
        for module in ("snd_hda_intel", "snd_ac97_codec"):
            base = self.path(f"module/{module}/parameters")
            attrs = ["power_save", "power_save_controller"]
            if not any((base / a).exists() for a in attrs):
                continue
            title = ("System-wide HD audio power saving" if module == "snd_hda_intel"
                     else "System-wide legacy audio power saving")
            item = self.add("Audio", title, base, "Kernel audio power policy",
                            f"Shared driver setting: {module}")
            self.include_attributes(item, base, attrs)
            for x in item.properties:
                if x["key"] == "power_save":
                    x["description"] = "Audio codec power-save delay in seconds; 0 usually disables this driver's automatic power saving."
                elif x["key"] == "power_save_controller":
                    x["description"] = "Audio-controller power-saving option; can affect wake-up latency or audio pops."

    def scan_displays_gpu(self) -> None:
        for p in self.iter_dir("class/drm", "card*", 256):
            if re.fullmatch(r"card\d+", p.name):
                item = self.add("GPU", p.name, p, "Graphics card", "DRM graphics device")
                self.read_runtime_pm(item, p)
                self.include_attributes(item, p / "device", [
                    "power_dpm_force_performance_level", "power_dpm_state", "pp_power_profile_mode",
                    "gpu_busy_percent", "mem_info_vram_used", "mem_info_vram_total",
                ])
            elif re.fullmatch(r"card\d+-.+", p.name):
                connector = p.name.split("-", 1)[1]
                item = self.add("Displays", connector, p, "Display connector", p.name)
                self.include_attributes(item, p, ["status", "enabled", "dpms"])
        for p in self.iter_dir("class/backlight", "*", 64):
            if not p.exists():
                continue
            item = self.add("Displays", p.name, p, "Display backlight", "Panel brightness / backlight state")
            self.include_attributes(item, p, ["brightness", "actual_brightness", "max_brightness", "bl_power", "type"])

    def scan_cpu(self) -> None:
        for p in self.iter_dir("devices/system/cpu/cpufreq", "policy*", 256):
            if not re.fullmatch(r"policy\d+", p.name):
                continue
            item = self.add("CPU", f"CPU frequency policy {p.name[6:]}", p, "CPU policy", "Policy may control multiple CPU cores")
            self.include_attributes(item, p, [
                "scaling_driver", "scaling_governor", "scaling_available_governors",
                "scaling_cur_freq", "scaling_min_freq", "scaling_max_freq", "cpuinfo_min_freq", "cpuinfo_max_freq",
                "energy_performance_preference", "energy_performance_available_preferences",
                "affected_cpus", "related_cpus", "boost",
            ])
        for sub, attrs in (
            ("devices/system/cpu/intel_pstate", ["status", "no_turbo", "min_perf_pct", "max_perf_pct", "hwp_dynamic_boost"]),
            ("devices/system/cpu/amd_pstate", ["status", "prefcore"]),
            ("devices/system/cpu/cpufreq", ["boost"]),
        ):
            base = self.path(sub)
            if not any((base / a).exists() for a in attrs):
                continue
            item = self.add("CPU", f"CPU global · {base.name}", base, "CPU-wide settings")
            self.include_attributes(item, base, attrs)

    def scan_network(self) -> None:
        for p in self.iter_dir("class/net", "*", 128):
            if p.name == "lo" or not re.fullmatch(r"[\w.:-]{1,32}", p.name):
                continue
            wireless = (p / "wireless").exists() or (p / "phy80211").exists()
            kind = "Wi-Fi" if wireless else "Network interface"
            item = self.add("Network", p.name, p, kind, "Wi-Fi" if wireless else "Ethernet / virtual interface")
            self.read_runtime_pm(item, p)
            if self.external_commands:
                if wireless:
                    value = run_readonly(["iw", "dev", p.name, "get", "power_save"])
                    if value:
                        item.add("wifi_power_save", "Wi-Fi power save", value, f"iw dev {p.name} get power_save", "Reported by the wireless driver, where supported.")
                else:
                    result = run_readonly(["ethtool", p.name])
                    if result:
                        for key in ("Wake-on", "Supports Wake-on"):
                            m = re.search(rf"^{re.escape(key)}:\s*(.+)$", result, re.M)
                            if m:
                                item.add("ethtool_" + key, key, m.group(1), f"ethtool {p.name}", "Driver-reported Wake-on-LAN information.")
        for p in self.iter_dir("class/bluetooth", "hci*", 64):
            item = self.add("Network", p.name, p, "Bluetooth adapter", "Bluetooth controller")
            self.attach_usb_identity(item, p)
            self.read_runtime_pm(item, p)
        for p in self.iter_dir("class/rfkill", "rfkill*", 128):
            name = read_text(p / "name") or p.name
            kind = read_text(p / "type") or "Radio"
            item = self.add("Network", f"{name} · radio switch", p, "RFKill", kind)
            self.include_attributes(item, p, ["soft", "hard", "state"])

    def scan_storage(self) -> None:
        for p in self.iter_dir("class/block", "*", 256):
            if (p / "partition").exists() or p.name.startswith("loop"):
                continue
            item = self.add("Storage", p.name, p, "Block device", "Whole storage device")
            self.read_runtime_pm(item, p)
            self.include_attributes(item, p / "queue", ["rotational", "write_cache"])
            self.include_attributes(item, p, ["removable", "ro"])
        for p in self.iter_dir("class/scsi_host", "host*", 128):
            if (p / "link_power_management_policy").exists():
                item = self.add("Storage", f"SCSI/SATA host {p.name}", p, "SATA link power policy")
                self.include_attributes(item, p, ["link_power_management_policy"])
        for p in self.iter_dir("class/nvme", "nvme*", 128):
            if not re.fullmatch(r"nvme\d+", p.name):
                continue
            item = self.add("Storage", p.name, p, "NVMe controller")
            self.read_runtime_pm(item, p)

    def scan_battery(self) -> None:
        for p in self.iter_dir("class/power_supply", "*", 64):
            kind = read_text(p / "type") or "Power supply"
            item = self.add("Battery", p.name, p, kind, "Power source / battery")
            self.include_attributes(item, p, [
                "type", "status", "online", "capacity", "capacity_level",
                "energy_now", "energy_full", "power_now", "charge_now", "charge_full",
                "charge_control_start_threshold", "charge_control_end_threshold", "charge_behaviour",
            ])

    def scan_thermal(self) -> None:
        for p in self.iter_dir("class/thermal", "thermal_zone*", 128):
            item = self.add("Thermal", read_text(p / "type") or p.name, p, "Thermal zone")
            self.include_attributes(item, p, ["temp", "mode", "policy"])
        for p in self.iter_dir("class/thermal", "cooling_device*", 128):
            item = self.add("Thermal", read_text(p / "type") or p.name, p, "Cooling device", p.name)
            self.include_attributes(item, p, ["cur_state", "max_state"])
        for p in self.iter_dir("class/hwmon", "hwmon*", 128):
            sensor = read_text(p / "name") or p.name
            keys: list[str] = []
            try:
                keys = sorted(x.name for x in p.iterdir() if re.fullmatch(r"(?:pwm\d+(?:_enable)?|fan\d+_input|power\d+_cap)", x.name))[:48]
            except OSError:
                pass
            if not keys:
                continue
            item = self.add("Thermal", sensor, p, "Hardware monitor", p.name)
            self.include_attributes(item, p, keys)

    def scan_system(self) -> None:
        base = self.path("power")
        item = self.add("System", "Kernel sleep capabilities", base, "System power states", "Supported states (not proof that resume works reliably)")
        self.include_attributes(item, base, ["state", "mem_sleep", "disk", "pm_async"])
        base = self.path("firmware/acpi")
        if (base / "platform_profile").exists():
            item = self.add("System", "Firmware platform profile", base, "ACPI platform profile")
            self.include_attributes(item, base, ["platform_profile", "platform_profile_choices"])
        if self.external_commands:
            output = run_readonly(["powerprofilesctl", "get"])
            if output:
                item = self.add("System", "System power profile service", Path("powerprofilesctl"), "System service", "power-profiles-daemon or a compatible service")
                item.add("profile", "Current power profile", output, "powerprofilesctl get", "Service-reported active profile.")
            output = run_readonly(["tuned-adm", "active"])
            if output:
                item = self.add("System", "TuneD profile", Path("tuned-adm"), "System service", "Potentially controls overlapping settings")
                item.add("profile", "Active TuneD profile", output, "tuned-adm active", "May overlap with other power management services.")
            for cmd, name in (("tlp", "TLP"), ("powertop", "PowerTOP"), ("auto-cpufreq", "auto-cpufreq"), ("thermald", "thermald")):
                if shutil.which(cmd):
                    self.notes.append(f"{name} executable detected; its active policies and service status are not verified by this scan.")
        if not self.path("firmware/acpi").exists():
            self.notes.append("ACPI firmware controls not detected; this can be normal for some hardware or virtual machines.")

    def scan_pci_other(self) -> None:
        class_map = {
            "01": "Storage", "02": "Network", "03": "GPU", "04": "Audio",
            "05": "PCI & Other", "06": "PCI & Other", "0c": "PCI & Other",
        }
        for p in self.iter_dir("bus/pci/devices", "*", 1024):
            klass = (read_text(p / "class") or "").lower().removeprefix("0x")
            cat = "USB" if klass.startswith("0c03") else class_map.get(klass[:2], "PCI & Other")
            name = self.pci_identity(p)
            vendor = read_text(p / "vendor") or "?"
            device = read_text(p / "device") or "?"
            item = self.add(cat, name, p, "PCI device",
                            f"PCI {p.name} · Vendor {vendor} · Device {device} · Class {klass or '?'}")
            self.read_runtime_pm(item, p, inherit=False)
            if cat == "GPU":
                self.include_attributes(item, p, ["power_dpm_force_performance_level", "power_dpm_state"])
        # Additional discoverable buses: no guessing about their power capabilities.
        for bus in ("hid", "platform", "i2c", "spi", "thunderbolt", "serio", "mmc", "virtio", "scsi", "acpi"):
            for p in self.iter_dir(f"bus/{bus}/devices", "*", 384):
                if not (p / "power").exists():
                    continue
                # Only add secondary bus records when they expose a readable power attribute.
                if not any(read_text(p / "power" / a) is not None for a in ("control", "wakeup", "runtime_status")):
                    continue
                item = self.add("PCI & Other", p.name, p, f"{bus.upper()} bus device", "Bus-level power management")
                self.read_runtime_pm(item, p, inherit=False)

    def gather(self) -> dict[str, Any]:
        start = time.monotonic()
        steps = (
            self.scan_input, self.scan_usb, self.scan_audio, self.scan_displays_gpu,
            self.scan_cpu, self.scan_network, self.scan_storage, self.scan_battery,
            self.scan_thermal, self.scan_system, self.scan_pci_other,
        )
        errors: list[str] = []
        for step in steps:
            try:
                step()
            except (OSError, ValueError) as exc:
                errors.append(f"{step.__name__}: {type(exc).__name__}: {exc}")
        result = [i.serialize() for i in self.items.values()]
        result.sort(key=lambda x: (CATEGORIES.index(x["category"]), -x["setting_count"], x["name"].lower()))
        total = sum(r["setting_count"] for r in result)
        return {
            "version": VERSION, "read_only": True,
            "scanned_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
            "scan_seconds": round(time.monotonic() - start, 2),
            "host": {"kernel": platform.release(), "architecture": platform.machine(), "system": platform.system()},
            "categories": CATEGORIES, "items": result,
            "counts": {"devices": len(result), "attributes": total},
            "notes": self.notes, "errors": errors,
            "limitations": [
                "Discovery is broad but not exhaustive; not all driver, firmware, compositor or user-session settings have a standardized Linux API.",
                "A readable attribute does not prove that a future write is safe or supported; only validated controls may be changed after approval.",
                "Parent/shared power attributes may affect multiple child input or audio devices.",
                "Power state telemetry is a snapshot. GNOME and Xfce session settings are detected only within their active desktop environment; KDE display keys require an existing explicit configuration.",
                "Device and service state may change after this snapshot; use Refresh to rescan.",
            ],
        }


def collect_inventory(root: Path | str = "/sys", *, external_commands: bool = True) -> dict[str, Any]:
    return Inventory(root, external_commands=external_commands).gather()
