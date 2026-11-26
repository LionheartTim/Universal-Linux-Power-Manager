"""KDE PowerDevil compatible profile interface; all tests are read-only/mocked."""
import unittest
from pathlib import Path
from unittest.mock import patch
from ulpm.power_profiles import (DBUS_BASE, dbus_available, dbus_profile,
                                 dbus_state, find_system_profile)
from ulpm.inventory import run_readonly
from ulpm.controls import Control, discover_controls, current_value, apply_changes
from ulpm.native_persistence import NATIVE_WORKER_SOURCE as INSTALLER_SOURCE, record_for
from ulpm.native_migration import MIGRATION_WORKER_SOURCE as BOOT_APPLIER_SOURCE
from ulpm.privileged import WORKER_SOURCE


DBUS_PROFILES = ('aa{sv} 3 2 "Profile" s "power-saver" "Driver" s "platform_profile" '
                 '2 "Profile" s "balanced" "Driver" s "platform_profile" '
                 '2 "Profile" s "performance" "Driver" s "platform_profile"')


def dbus_read(command):
    if tuple(command) == (*DBUS_BASE, 'ActiveProfile'):
        return 's "performance"'
    if tuple(command) == (*DBUS_BASE, 'Profiles'):
        return DBUS_PROFILES
    return None


class KDEPowerProfiles(unittest.TestCase):
    def test_kde_power_profile_dbus_output(self):
        self.assertEqual(dbus_profile('s "performance"\n'), 'performance')
        self.assertEqual(dbus_available(DBUS_PROFILES),
                         ('power-saver', 'balanced', 'performance'))
        self.assertEqual(dbus_state(dbus_read),
                         ('performance', ('power-saver', 'balanced', 'performance')))

    def test_refuses_invented_or_malformed_dbus_profiles(self):
        self.assertIsNone(dbus_profile('s "turbo"'))
        self.assertIsNone(dbus_profile('s "balanced" "performance"'))
        self.assertEqual(dbus_available('s "performance"'), ())
        self.assertEqual(dbus_available('aa{sv} 1 1 "Driver" s "performance"'), ())
        self.assertEqual(dbus_available('aa{sv} 2 1 "Profile" s "turbo" 1 "Profile" s "balanced"'), ('balanced',))
        self.assertIsNone(dbus_state(lambda cmd: 's "performance"' if cmd[-1]=='ActiveProfile' else 'aa{sv} 0'))

    def test_dbus_discovery_when_clis_missing(self):
        self.assertEqual(find_system_profile({'items': []}, dbus_read),
                         ('profile','performance',('power-saver','balanced','performance')))

    def test_control_shows_selector_when_dbus_is_available(self):
        with patch('ulpm.controls.run_readonly',side_effect=dbus_read), \
             patch('ulpm.controls.session_controls.discover',return_value=[]), \
             patch('ulpm.native_persistence.record_for',return_value={'kind':'profile'}):
            controls=discover_controls({'items': []})
        self.assertEqual(len(controls),1)
        self.assertEqual((controls[0].group, controls[0].current),('System Settings','performance'))
        self.assertEqual(len(controls[0].options),3)

    def test_current_value_rechecks_dbus(self):
        ctrl=Control('cpu','System Settings','CPU power profile','profile','system','performance',
                     options=('power-saver','balanced','performance'))
        with patch('ulpm.controls.run_readonly',side_effect=dbus_read):
            self.assertEqual(current_value(ctrl),'performance')

    def test_profile_choice_has_single_atomic_save_operation(self):
        ctrl=Control('cpu','System Settings','CPU power profile','profile','system','performance',
                     options=('power-saver','balanced','performance'))
        record={'kind':'profile','path':'system','value':'balanced','identity':{}}
        with patch('ulpm.controls.run_readonly',side_effect=dbus_read), \
             patch('ulpm.native_persistence.record_for',return_value=record), \
             patch('ulpm.native_persistence.run_persisted_transaction',return_value=(True,'saved')) as run:
            success, info, entries=apply_changes([(ctrl,'balanced')],persist=True)
        self.assertTrue(success,info)
        self.assertEqual(run.call_count,1)
        self.assertEqual(run.call_args.args[0][0]['value'],'balanced')
        self.assertEqual(run.call_args.args[1],[record])

    def test_dbus_reading_is_allowlisted_but_setting_is_not(self):
        with patch('ulpm.inventory.shutil.which',return_value='/usr/bin/busctl'), \
             patch('ulpm.inventory.subprocess.run') as run:
            run.return_value.stdout='s "performance"'
            run.return_value.returncode=0
            self.assertEqual(run_readonly([*DBUS_BASE,'ActiveProfile']), 's "performance"')
            self.assertIsNone(run_readonly(['busctl','--system','set-property',
                                           'org.freedesktop.UPower.PowerProfiles',
                                           '/org/freedesktop/UPower/PowerProfiles',
                                           'org.freedesktop.UPower.PowerProfiles',
                                           'ActiveProfile','s','balanced']))
            run.assert_called_once()

    def test_privileged_sources_whitelist_fixed_dbus_name(self):
        for name, source in [('live', WORKER_SOURCE),('boot',BOOT_APPLIER_SOURCE),('save',INSTALLER_SOURCE)]:
            compile(source,f'<{name}>','exec')
            self.assertIn('org.freedesktop.UPower.PowerProfiles',source)
            self.assertIn('ActiveProfile',source)
        self.assertIn("'set-property'", WORKER_SOURCE)
        self.assertIn("'set-property'", WORKER_SOURCE)


if __name__=='__main__':
    unittest.main()
