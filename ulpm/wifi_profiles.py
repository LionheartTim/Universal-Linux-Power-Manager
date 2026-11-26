"""Read-only discovery of saved NetworkManager Wi-Fi profiles.

A Wi-Fi connection need not currently be active: people using Ethernet should
still be able to configure the saved Wi-Fi networks. Never reconnect, enable,
disable, or restart networking while scanning.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
POWER_VALUES = {"0": "default", "1": "ignore", "2": "off", "3": "on"}
POWER_NUMBERS = {v: k for k, v in POWER_VALUES.items()}


def query_nmcli(*args: str) -> str | None:
    if not shutil.which("nmcli"):
        return None
    try:
        result = subprocess.run(["nmcli", *args], capture_output=True,
                                text=True, timeout=5)
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None


def profile_state(uuid: str) -> str | None:
    """State of a *saved profile*, not the driver's ephemeral iw state."""
    if not UUID_RE.fullmatch(uuid):
        return None
    raw = query_nmcli("-g", "802-11-wireless.powersave", "connection", "show", uuid)
    if raw is None:
        return None
    # nmcli versions may print '2' or '2 (disable)' for enum values.
    match = re.fullmatch(r"([0-3])(?:\s+\([^\r\n]{1,60}\))?", raw)
    return POWER_VALUES.get(match.group(1)) if match else None


def saved_profiles() -> list[tuple[str, str, str]]:
    """(UUID, safe title, power setting) for existing saved Wi-Fi profiles.

    No connections are created. Connection profiles can be inactive or not
    associated with the adapter at the moment of the scan.
    """
    rows = query_nmcli("-t", "-f", "UUID,TYPE", "connection", "show")
    if rows is None:
        return []
    output: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for row in rows.splitlines()[:256]:
        uuid, sep, typ = row.partition(":")
        if not sep or not UUID_RE.fullmatch(uuid) or typ not in {"wifi", "802-11-wireless"}:
            continue
        uuid = uuid.lower()
        if uuid in seen:
            continue
        seen.add(uuid)
        state = profile_state(uuid)
        if state is None:
            continue
        name = query_nmcli("-g", "connection.id", "connection", "show", uuid)
        # Never show raw control characters or overly long profile names.
        name = " ".join((name or "").split())[:80] or "Saved Wi-Fi connection"
        output.append((uuid, name, state))
    return output


GLOBAL_CONFIG = Path('/etc/NetworkManager/conf.d/99-ulpm-native-wifi.conf')


def global_state() -> str | None:
    """Read the ULPM-managed global NetworkManager default, if any.

    When no managed config exists, the state is a true *default*, not Off.
    Existing files from other tools are not silently interpreted or modified.
    """
    try:
        if not GLOBAL_CONFIG.exists():
            return 'default' if not GLOBAL_CONFIG.is_symlink() else None
        if GLOBAL_CONFIG.is_symlink() or not GLOBAL_CONFIG.is_file() or GLOBAL_CONFIG.stat().st_size > 16384:
            return None
        data = GLOBAL_CONFIG.read_text(encoding='utf-8')
        if 'ULPM NATIVE' not in data[:128]:
            return None
        match = re.search(r'^\s*wifi\.powersave\s*=\s*([23])\s*$', data, re.M)
        if match:
            return 'off' if match.group(1) == '2' else 'on'
        return 'default' if 'wifi.powersave' not in data else None
    except (OSError, UnicodeError):
        return None
