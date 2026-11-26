"""Read and change only audited desktop-session power preferences.

These are saved by the desktop settings backend itself (GSettings, Xfconf,
KConfig). They must run as the logged-in user, never through pkexec/root.
The library has no side effects on import or on discovery.
"""
from __future__ import annotations

import configparser
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import NamedTuple


class Setting(NamedTuple):
    path: str
    group: str
    name: str
    description: str


SETTINGS = {
    'gnome:dim': Setting('gnome:dim', 'Displays', 'Dim screen when idle',
        'ON: GNOME may dim the screen after inactivity. OFF: GNOME will not automatically dim it.'),
    'gnome:sleep-ac': Setting('gnome:sleep-ac', 'System', 'Automatic sleep on AC power',
        'ON: The computer may suspend after being idle on AC power. OFF: Do not automatically suspend on AC power.'),
    'gnome:sleep-battery': Setting('gnome:sleep-battery', 'System', 'Automatic sleep on battery',
        'ON: The computer may suspend after being idle on battery. OFF: Do not automatically suspend on battery.'),
    'xfce:display': Setting('xfce:display', 'Displays', 'Screen power saving (Xfce)',
        'ON: Xfce may turn off an unused screen. OFF: Xfce does not automatically put the screen into power saving.'),
    'kde:display-ac': Setting('kde:display-ac', 'Displays', 'Turn off screen when idle (plugged in)',
        'ON: Plasma may turn off the screen after inactivity. OFF: Leave the screen on when idle while plugged in.'),
    'kde:display-battery': Setting('kde:display-battery', 'Displays', 'Turn off screen when idle (battery)',
        'ON: Plasma may turn off the screen after inactivity. OFF: Leave the screen on when idle on battery.'),
}


def _command(args: list[str], seconds: int = 4) -> str | None:
    if not shutil.which(args[0]):
        return None
    try:
        result = subprocess.run(args, capture_output=True, text=True, check=False, timeout=seconds)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _session_matches(family: str) -> bool:
    desktops = (os.getenv('XDG_CURRENT_DESKTOP', '') + ':' + os.getenv('DESKTOP_SESSION', '')).lower()
    if family == 'gnome':
        return 'gnome' in desktops
    if family == 'xfce':
        return 'xfce' in desktops
    if family == 'kde':
        return 'kde' in desktops or 'plasma' in desktops
    return False


def _kde_tools() -> tuple[str, str, str] | None:
    read = shutil.which('kreadconfig6')
    write = shutil.which('kwriteconfig6')
    bus = shutil.which('qdbus6') or shutil.which('qdbus')
    return (read, write, bus) if read and write and bus else None


def _kde_configured(profile: str) -> bool:
    """Avoid guessing Plasma defaults when a config key is not explicitly set."""
    file = Path(os.getenv('XDG_CONFIG_HOME') or (Path.home() / '.config')) / 'powerdevilrc'
    if not file.is_file():
        return False
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    try:
        parser.read(file, encoding='utf-8')
        section = f'{profile}][Display'
        return parser.has_option(section, 'TurnOffDisplayWhenIdle')
    except (OSError, configparser.Error):
        return False


def _gnome_get(schema: str, key: str) -> str | None:
    return _command(['gsettings', 'get', schema, key])


def read_state(path: str) -> str | None:
    if path not in SETTINGS:
        return None
    family = path.split(':', 1)[0]
    if not _session_matches(family):
        return None
    if path == 'gnome:dim':
        timeout = _gnome_get('org.gnome.desktop.session', 'idle-delay')
        if not timeout or not re.fullmatch(r'uint32 [1-9][0-9]*', timeout):
            return None
        value = _gnome_get('org.gnome.settings-daemon.plugins.power', 'idle-dim')
        return {'true': 'on', 'false': 'off'}.get(value)
    if path.startswith('gnome:sleep-'):
        kind = 'ac' if path.endswith('-ac') else 'battery'
        key = 'sleep-inactive-' + kind + '-type'
        timeout = _gnome_get('org.gnome.settings-daemon.plugins.power',
                             'sleep-inactive-' + kind + '-timeout')
        if not timeout or not timeout.isdigit() or int(timeout) < 60:
            # Without an idle timeout this On/Off switch is ineffective.
            return None
        value = _gnome_get('org.gnome.settings-daemon.plugins.power', key)
        return {"'suspend'": 'on', "'nothing'": 'off'}.get(value)
    if path == 'xfce:display':
        value = _command(['xfconf-query', '-c', 'xfce4-power-manager',
                          '-p', '/xfce4-power-manager/dpms-enabled'])
        return {'true': 'on', 'false': 'off'}.get((value or '').lower())
    if path.startswith('kde:display-'):
        tools = _kde_tools()
        profile = 'AC' if path.endswith('-ac') else 'Battery'
        if not tools or not _kde_configured(profile):
            return None
        value = _command([tools[0], '--file', 'powerdevilrc', '--group', profile,
                          '--group', 'Display', '--key', 'TurnOffDisplayWhenIdle'])
        return {'true': 'on', 'false': 'off'}.get((value or '').lower())
    return None


def discover() -> list[dict[str, str]]:
    found = []
    for setting in SETTINGS.values():
        value = read_state(setting.path)
        if value is not None:
            found.append({'kind': 'session', 'group': setting.group, 'name': setting.name,
                          'path': setting.path, 'current': value, 'note': setting.description,
                          'on_value': 'on', 'off_value': 'off'})
    return found


def _write(path: str, value: str) -> bool:
    if path not in SETTINGS or value not in ('on', 'off') or not _session_matches(path.split(':')[0]):
        return False
    if path == 'gnome:dim':
        args = ['gsettings', 'set', 'org.gnome.settings-daemon.plugins.power', 'idle-dim',
                'true' if value == 'on' else 'false']
    elif path.startswith('gnome:sleep-'):
        key = 'sleep-inactive-ac-type' if path.endswith('-ac') else 'sleep-inactive-battery-type'
        args = ['gsettings', 'set', 'org.gnome.settings-daemon.plugins.power', key,
                'suspend' if value == 'on' else 'nothing']
    elif path == 'xfce:display':
        args = ['xfconf-query', '-c', 'xfce4-power-manager',
                '-p', '/xfce4-power-manager/dpms-enabled', '-s',
                'true' if value == 'on' else 'false']
    else:
        tools = _kde_tools()
        profile = 'AC' if path.endswith('-ac') else 'Battery'
        if not tools or not _kde_configured(profile):
            return False
        args = [tools[1], '--file', 'powerdevilrc', '--group', profile, '--group', 'Display',
                '--key', 'TurnOffDisplayWhenIdle', 'true' if value == 'on' else 'false']
    if _command(args, 8) is None:
        return False
    if path.startswith('kde:'):
        # PowerDevil may use different D-Bus service names on different KDE releases.
        # A failed reload must not be reported as applied.
        bus = _kde_tools()[2]
        reloaded = False
        for service in ('org.freedesktop.PowerManagement', 'org.kde.Solid.PowerManagement'):
            if _command([bus, service, '/org/kde/Solid/PowerManagement',
                         'org.kde.Solid.PowerManagement.reparseConfiguration'], 5) is not None:
                reloaded = True
                break
        return reloaded and read_state(path) == value
    return read_state(path) == value


def apply_session(plan: list[dict[str, str]]) -> tuple[bool, str]:
    """All-or-rollback, using only the user's own session settings."""
    if not plan or len(plan) > 10:
        return False, 'Invalid desktop settings request.'
    previous: list[tuple[str, str]] = []
    for rec in plan:
        if set(rec) != {'kind', 'path', 'value', 'expected'} or rec['kind'] != 'session':
            return False, 'Invalid desktop settings request.'
        if rec['path'] not in SETTINGS or rec['value'] not in ('on', 'off') or \
                read_state(rec['path']) != rec['expected']:
            return False, 'Desktop settings changed. Refresh before trying again.'
    for rec in plan:
        previous.append((rec['path'], rec['expected']))
        if not _write(rec['path'], rec['value']):
            failures = []
            for key, old in reversed(previous):
                if read_state(key) != old and not _write(key, old):
                    failures.append(key)
            if failures:
                return False, 'Desktop change failed; some settings could not be restored: ' + ', '.join(failures)
            return False, 'The desktop rejected a setting. Original settings were restored.'
    return True, 'Desktop settings updated and saved for future logins.'
