"""Single-use, tightly validated system-setting transaction.

The worker is passed as a literal `python3 -I -c` program, never a script
path in a user-writable tree. It accepts one explicit plan on stdin, checks
kernel paths and original values again, applies the plan, and rolls back in
the *same* privileged invocation on failure. No privileged daemon or cache.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

# This script is intentionally standalone: Python's isolated mode does not
# import any local user-writable code or modules in the elevated process.
WORKER_SOURCE = r'''
import json
import os
import pathlib
import re
import stat
import subprocess
import sys


def fail(message, unreverted=None):
    print(json.dumps({"ok": False, "message": str(message)[:600],
                      "unreverted": unreverted or []}))
    sys.exit(0)


def resolved_path(record):
    kind, value, raw = record["kind"], record["value"], record["path"]
    if kind == "runtime" and value not in ("auto", "on"):
        raise ValueError("Unsupported runtime power setting")
    if kind == "sata" and value not in ("medium_power", "max_performance"):
        raise ValueError("Unsupported SATA link power policy")
    if kind == "audio" and (not re.fullmatch(r"[0-9]{1,3}", value)
                             or int(value) > 300):
        raise ValueError("Unsupported audio power-saving delay")
    if kind == "profile":
        if raw != "system" or value not in ("power-saver", "balanced", "performance"):
            raise ValueError("Invalid computer power profile")
        dbus = next((str(p) for p in (pathlib.Path('/usr/bin/busctl'),
                                      pathlib.Path('/bin/busctl')) if p.is_file()), None)
        if dbus:
            state = subprocess.run([dbus, '--system', 'get-property',
                'org.freedesktop.UPower.PowerProfiles',
                '/org/freedesktop/UPower/PowerProfiles',
                'org.freedesktop.UPower.PowerProfiles', 'ActiveProfile'],
                capture_output=True, text=True, timeout=8)
            if state.returncode == 0 and re.fullmatch(r's "(power-saver|balanced|performance)"\s*', state.stdout):
                return dbus
        binary = next((str(p) for p in (
            pathlib.Path('/usr/bin/powerprofilesctl'), pathlib.Path('/bin/powerprofilesctl'))
            if p.is_file()), None)
        if not binary:
            raise ValueError("Power profile service is unavailable")
        return binary
    if kind == "tuned":
        safe = ("powersave-bazzite", "powersave", "powersave-battery-bazzite",
                "balanced-bazzite", "balanced", "balanced-battery-bazzite",
                "throughput-performance-bazzite", "throughput-performance")
        if raw != "system" or value not in safe:
            raise ValueError("Invalid TuneD power profile")
        binary = next((str(p) for p in (
            pathlib.Path('/usr/sbin/tuned-adm'), pathlib.Path('/usr/bin/tuned-adm'),
            pathlib.Path('/sbin/tuned-adm'), pathlib.Path('/bin/tuned-adm')) if p.is_file()), None)
        if not binary:
            raise ValueError("TuneD profile service is unavailable")
        listed = subprocess.run([binary, "list"], capture_output=True, text=True, timeout=12)
        available = set(re.findall(r"(?m)^\s*-\s+([a-z0-9_-]+)(?:\s+[-]|\s*$)", listed.stdout))
        if listed.returncode or value not in available:
            raise ValueError("TuneD profile is no longer offered")
        return binary
    if kind == "wifi":
        if not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,32}", raw) or value not in ("on", "off"):
            raise ValueError("Invalid wireless adapter or setting")
        if not (pathlib.Path("/sys/class/net") / raw).exists():
            raise ValueError("Wireless adapter no longer exists")
        candidates = ("/usr/bin/iw", "/usr/sbin/iw", "/bin/iw", "/sbin/iw")
        binary = next((p for p in candidates if pathlib.Path(p).is_file()), None)
        if binary is None:
            raise ValueError("The 'iw' command is unavailable")
        return binary
    if kind not in ("runtime", "audio", "sata") or not raw.startswith("/sys/"):
        raise ValueError("Invalid Linux kernel setting")
    path = pathlib.Path(raw).resolve(strict=True)
    if not path.is_relative_to(pathlib.Path("/sys")) or not path.is_file():
        raise ValueError("Setting is outside the Linux kernel interface")
    if kind == "runtime" and (path.name != "control" or path.parent.name != "power"):
        raise ValueError("Invalid device power setting")
    if kind == "sata" and (path.name != "link_power_management_policy" or
            not path.parent.name.startswith("host") or
            not path.is_relative_to(pathlib.Path('/sys/devices'))):
        raise ValueError("Invalid SATA controller setting")
    if kind == "audio" and not (path.name == "power_save" and
            path.parent.name == "parameters" and
            path.parent.parent.name in ("snd_hda_intel", "snd_ac97_codec") and
            path.is_relative_to(pathlib.Path("/sys/module"))):
        raise ValueError("Invalid audio driver setting")
    if not (path.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)):
        raise ValueError("The kernel setting cannot be written")
    return str(path)


def read(record, path):
    if record["kind"] == "profile":
        if pathlib.Path(path).name == 'busctl':
            p = subprocess.run([path, '--system', 'get-property',
                'org.freedesktop.UPower.PowerProfiles',
                '/org/freedesktop/UPower/PowerProfiles',
                'org.freedesktop.UPower.PowerProfiles', 'ActiveProfile'],
                capture_output=True, text=True, timeout=8)
            match = re.fullmatch(r's "(power-saver|balanced|performance)"\s*', p.stdout)
            if p.returncode or not match:
                raise RuntimeError('Cannot read D-Bus power profile')
            return match.group(1)
        p = subprocess.run([path, "get"], capture_output=True, text=True, timeout=8)
        if p.returncode or p.stdout.strip() not in ("power-saver", "balanced", "performance"):
            raise RuntimeError("Cannot read computer power profile")
        return p.stdout.strip()
    if record["kind"] == "tuned":
        p = subprocess.run([path, "active"], capture_output=True, text=True, timeout=12)
        match = re.search(r"(?im)^\s*Current active profile:\s*([a-z0-9_-]+)\s*$", p.stdout)
        if p.returncode or not match:
            raise RuntimeError("Cannot read current TuneD profile")
        return match.group(1)
    if record["kind"] == "wifi":
        p = subprocess.run([path, "dev", record["path"], "get", "power_save"],
                           capture_output=True, text=True, timeout=8, check=False)
        if p.returncode:
            raise RuntimeError("Cannot read Wi-Fi power saving")
        match = re.search(r"\b(on|off)\s*$", p.stdout, re.I)
        if not match:
            raise RuntimeError("Wi-Fi returned an unexpected value")
        return match.group(1).lower()
    with open(path, "r", encoding="ascii") as src:
        return src.read(40).strip()


def write(record, path, value):
    if record["kind"] == "profile":
        if pathlib.Path(path).name == 'busctl':
            p = subprocess.run([path, '--system', 'set-property',
                'org.freedesktop.UPower.PowerProfiles',
                '/org/freedesktop/UPower/PowerProfiles',
                'org.freedesktop.UPower.PowerProfiles', 'ActiveProfile', 's', value],
                capture_output=True, text=True, timeout=20)
        else:
            p = subprocess.run([path, "set", value], capture_output=True, text=True, timeout=20)
        if p.returncode:
            raise RuntimeError("Power profile service rejected the change: " + (p.stderr or "")[:120])
    elif record["kind"] == "tuned":
        p = subprocess.run([path, "profile", value], capture_output=True, text=True, timeout=20)
        if p.returncode:
            raise RuntimeError("TuneD rejected the selected profile: " + (p.stderr or "")[:120])
    elif record["kind"] == "wifi":
        p = subprocess.run([path, "dev", record["path"], "set", "power_save", value],
                           capture_output=True, text=True, timeout=15, check=False)
        if p.returncode:
            raise RuntimeError((p.stderr or "Wi-Fi driver rejected the setting").strip()[:200])
    else:
        with open(path, "w", encoding="ascii") as dst:
            dst.write(value + "\n")

try:
    payload = sys.stdin.read(131073)
    if len(payload) > 131072:
        raise ValueError("Change request is too large")
    plan = json.loads(payload)
    if not isinstance(plan, list) or not 1 <= len(plan) <= 256:
        raise ValueError("Invalid number of changes")
    seen = set()
    prepared = []
    for rec in plan:
        if not isinstance(rec, dict) or set(rec) != {"kind", "path", "value", "expected"}:
            raise ValueError("Invalid change request")
        if any(not isinstance(v, str) or len(v) > 1024 for v in rec.values()):
            raise ValueError("Invalid change value")
        key = (rec["kind"], rec["path"])
        if key in seen:
            raise ValueError("Duplicate change request")
        seen.add(key)
        path = resolved_path(rec)
        old = read(rec, path)
        if old != rec["expected"]:
            raise ValueError("A setting changed since the scan; please refresh")
        prepared.append((rec, path, old))
except Exception as exc:
    fail(exc)

applied = []
try:
    for rec, path, old in prepared:
        # Include this attempt even when the kernel write itself raises.
        applied.append((rec, path, old))
        write(rec, path, rec["value"])
        if read(rec, path) != rec["value"]:
            raise RuntimeError("The driver did not accept the requested setting")
except Exception as exc:
    failures = []
    remaining = []
    for rec, path, old in reversed(applied):
        try:
            if read(rec, path) != old:
                write(rec, path, old)
            if read(rec, path) != old:
                raise RuntimeError("The driver did not restore the original setting")
        except Exception as rollback_error:
            failures.append(str(rollback_error)[:160])
            remaining.append({"kind": rec["kind"], "path": rec["path"]})
    message = "Change failed: " + str(exc)[:250]
    if failures:
        message += ". Some settings could not be restored: " + "; ".join(failures)
    fail(message, remaining)
print(json.dumps({"ok": True, "message": "All changes confirmed", "unreverted": []}))
'''


def run_transaction(plan: list[dict[str, str]], *, elevate: bool) -> tuple[bool, str]:
    """Exactly one subprocess (and at most one pkexec request) per operation."""
    interpreter = "/usr/bin/python3"
    if not Path(interpreter).is_file():
        return False, "System Python was not found at /usr/bin/python3."
    if elevate and not shutil.which("pkexec"):
        return False, "Administrator approval is required, but PolicyKit (pkexec) is unavailable."
    command = (["pkexec"] if elevate else []) + [interpreter, "-I", "-c", WORKER_SOURCE]
    try:
        result = subprocess.run(command, input=json.dumps(plan), capture_output=True,
                                text=True, timeout=150, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Could not complete the change: {exc}. Refresh to verify the current settings."
    if result.returncode != 0:
        msg = result.stderr.strip()[:400]
        if result.returncode in (126, 127):
            msg = "Administrator authorization was cancelled or denied."
        return False, (msg or "Authorization failed or the operation was interrupted.") + " Refresh to verify settings."
    try:
        reply = json.loads(result.stdout.strip())
        if not isinstance(reply, dict) or not isinstance(reply.get("ok"), bool):
            raise ValueError("Invalid helper reply")
        return reply["ok"], str(reply.get("message", ""))[:600]
    except (ValueError, TypeError):
        return False, "No reliable confirmation was returned. Refresh to verify the current settings."
