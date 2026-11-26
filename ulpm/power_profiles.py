"""Safe, read-only discovery of ordinary Linux system power profiles.

Power-profiles-daemon/TuneD-PPD and TuneD expose profile choices, not an
on/off CPU feature. No generic turbo or CPU-boost toggle is fabricated.
"""
from __future__ import annotations

import re
import shlex
from .inventory import run_readonly

PPD_MODES = ("power-saver", "balanced", "performance")
# Only familiar, vetted TuneD presets are exposed as simple global profiles.
# Preserve distro-provided Bazzite names; never construct arbitrary names.
TUNED_BY_MODE = {
    "power-saver": ("powersave-bazzite", "powersave", "powersave-battery-bazzite"),
    "balanced": ("balanced-bazzite", "balanced", "balanced-battery-bazzite"),
    "performance": ("throughput-performance-bazzite", "throughput-performance"),
}
TUNED_SAFE = frozenset(name for names in TUNED_BY_MODE.values() for name in names)
PROFILE_LABELS = {"power-saver": "Power Saver", "balanced": "Balanced", "performance": "Performance"}
DBUS_BASE = ("busctl", "--system", "get-property", "org.freedesktop.UPower.PowerProfiles",
             "/org/freedesktop/UPower/PowerProfiles", "org.freedesktop.UPower.PowerProfiles")


def dbus_profile(text: str | None) -> str | None:
    """Parse the actual `busctl get-property ... ActiveProfile` string result."""
    if not text:
        return None
    try:
        tokens = shlex.split(text)
    except ValueError:
        return None
    return tokens[1] if len(tokens) == 2 and tokens[0] == "s" and tokens[1] in PPD_MODES else None


def dbus_available(text: str | None) -> tuple[str, ...]:
    """Parse Profile dictionary entries from an actual aa{sv} D-Bus property.

    The key must be `Profile` with a string variant; driver names or unrelated
    metadata containing words such as 'performance' never create choices.
    """
    if not text:
        return ()
    try:
        tokens = shlex.split(text)
    except ValueError:
        return ()
    if len(tokens) < 4 or tokens[0] != 'aa{sv}' or not tokens[1].isdigit():
        return ()
    profiles = set()
    for i in range(2, len(tokens)-2):
        if tokens[i:i+2] == ['Profile', 's'] and tokens[i+2] in PPD_MODES:
            profiles.add(tokens[i+2])
    return tuple(p for p in PPD_MODES if p in profiles)


def dbus_state(read_command=run_readonly) -> tuple[str, tuple[str,...]] | None:
    """Read KDE/GNOME compatible system power profile state without mutation."""
    current = dbus_profile(read_command([*DBUS_BASE, 'ActiveProfile']))
    if not current:
        return None
    available = dbus_available(read_command([*DBUS_BASE, 'Profiles']))
    return (current, available) if current in available and len(available)>=2 else None


def ppd_available(text: str | None) -> tuple[str, ...]:
    """Parse only actual profile headings, not incidental explanatory text."""
    if not text:
        return ()
    found = set(re.findall(r"(?m)^\s*\*?\s*(power-saver|balanced|performance)\s*:?[ \t]*$", text))
    return tuple(profile for profile in PPD_MODES if profile in found)


def tuned_active(text: str | None) -> str | None:
    if not text:
        return None
    matched = re.search(r"(?im)^\s*Current active profile:\s*([a-z0-9_-]+)\s*$", text)
    if matched and matched.group(1) in TUNED_SAFE:
        return matched.group(1)
    return None


def tuned_available(text: str | None) -> tuple[str, ...]:
    if not text:
        return ()
    found = set(re.findall(r"(?m)^\s*-\s+([a-z0-9_-]+)(?:\s+[-]|\s*$)", text))
    return tuple(name for mode in PPD_MODES for name in TUNED_BY_MODE[mode] if name in found)


def tuned_simple_options(available: tuple[str, ...], current: str) -> tuple[str, ...]:
    """One available real TuneD profile per recognized user-facing mode."""
    offered = set(available)
    result = []
    for mode in PPD_MODES:
        candidates = TUNED_BY_MODE[mode]
        chosen = (current if current in candidates and current in offered else
                  next((profile for profile in candidates if profile in offered), None))
        if chosen:
            result.append(chosen)
    return tuple(result)


def profile_mode(kind: str, value: str) -> str | None:
    if kind == "profile":
        return value if value in PPD_MODES else None
    if kind == "tuned":
        return next((mode for mode, presets in TUNED_BY_MODE.items() if value in presets), None)
    return None


def profile_label(kind: str, value: str) -> str:
    mode = profile_mode(kind, value)
    return PROFILE_LABELS.get(mode, "Unknown")


def find_system_profile(snapshot: dict, read_command=run_readonly) -> tuple[str, str, tuple[str, ...]] | None:
    """Discover validated PPD/TuneD profiles, including a safe direct-command fallback.

    A transient failure during the inventory scan must not hide a working
    profile service. Only actual advertised choices may become GUI options.
    """
    # KDE PowerDevil talks to the common D-Bus API. It may be available even
    # when powerprofilesctl and tuned-adm are absent or unable to respond.
    via_dbus = dbus_state(read_command)
    if via_dbus:
        current, advertised = via_dbus
        return 'profile', current, advertised
    items = snapshot.get("items", [])
    ppd_item = next((item for item in items
                     if item.get("name") == "System power profile service"), None)
    ppd_current = next((p.get("value") for p in ppd_item.get("properties", [])
                        if p.get("key") == "profile"), None) if ppd_item else None
    # Query directly when the inventory had no successful response. Read-only.
    if not ppd_current:
        ppd_current = read_command(["powerprofilesctl", "get"])
    if ppd_current in PPD_MODES:
        offered = ppd_available(read_command(["powerprofilesctl", "list"]))
        if ppd_current in offered and len(offered) >= 2:
            return "profile", ppd_current, offered

    tuned_item = next((item for item in items
                       if item.get("name") == "TuneD profile"), None)
    tuned_text = next((p.get("value") for p in tuned_item.get("properties", [])
                       if p.get("key") == "profile"), None) if tuned_item else None
    current = tuned_active(tuned_text)
    if not current:
        current = tuned_active(read_command(["tuned-adm", "active"]))
    if current:
        offered = tuned_available(read_command(["tuned-adm", "list"]))
        choices = tuned_simple_options(offered, current)
        if len(choices) >= 2 and current in choices:
            return "tuned", current, choices
    return None
