"""Power profile selector, TuneD fallback and automatic-saving checks."""
import unittest
from pathlib import Path
from unittest.mock import patch
from ulpm.controls import Control, apply_changes, discover_controls, _valid_target
from ulpm.power_profiles import (ppd_available, tuned_available, tuned_active,
                                 tuned_simple_options, find_system_profile,
                                 profile_label, profile_mode)
from ulpm.native_persistence import NATIVE_WORKER_SOURCE as INSTALLER_SOURCE, record_for
from ulpm.native_migration import MIGRATION_WORKER_SOURCE as BOOT_APPLIER_SOURCE
from ulpm.privileged import WORKER_SOURCE
from ulpm.inventory import run_readonly


def snapshot(name, value):
    return {"items": [{"category": "System", "kind": "System service", "name": name,
                       "properties": [{"key": "profile", "value": value}]}]}


class ProfileSelectorTests(unittest.TestCase):
    def test_three_powerprofilesctl_choices(self):
        listing = " performance:\n  Driver: platform_profile\n* balanced:\n  Driver: placeholder\n power-saver:\n  Driver: placeholder\n"
        self.assertEqual(ppd_available(listing), ('power-saver', 'balanced', 'performance'))
        self.assertEqual(ppd_available('This tool supports balanced and performance'), ())

    def test_ppd_profile_is_a_dropdown_with_all_three_choices(self):
        data = snapshot('System power profile service', 'balanced')
        with patch('ulpm.controls.run_readonly', return_value='performance:\n* balanced:\npower-saver:'), \
             patch('ulpm.controls.session_controls.discover', return_value=[]), \
             patch('ulpm.native_persistence.record_for', return_value={'kind': 'profile'}):
            result = discover_controls(data)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].group, 'System Settings')
        self.assertEqual(result[0].options, ('power-saver', 'balanced', 'performance'))
        self.assertTrue(_valid_target(result[0], 'performance'))
        self.assertFalse(_valid_target(result[0], 'turbo'))

    def test_ppd_unsupported_performance_not_offered(self):
        with patch('ulpm.controls.run_readonly', return_value='power-saver:\n* balanced:'), \
             patch('ulpm.controls.session_controls.discover', return_value=[]), \
             patch('ulpm.native_persistence.record_for', return_value={'kind': 'profile'}):
            result = discover_controls(snapshot('System power profile service','balanced'))
        self.assertEqual(result[0].options, ('power-saver','balanced'))
        self.assertFalse(_valid_target(result[0], 'performance'))

    def test_tuned_active_name_and_list(self):
        self.assertEqual(tuned_active('Current active profile: balanced-bazzite'), 'balanced-bazzite')
        self.assertIsNone(tuned_active('Preset profile: balanced-bazzite'))
        listing = '''Available profiles:\n - balanced-bazzite - Bazzite defaults\n - powersave-bazzite - Energy saving\n - throughput-performance-bazzite - Performance\n - unrelated-custom - Unknown\n Current active profile: balanced-bazzite'''
        found = tuned_available(listing)
        self.assertEqual(found, ('powersave-bazzite','balanced-bazzite','throughput-performance-bazzite'))
        self.assertEqual(tuned_simple_options(found, 'balanced-bazzite'), found)
        self.assertNotIn('unrelated-custom', found)

    def test_tuned_fallback_detects_cpu_profile(self):
        data = snapshot('TuneD profile','Current active profile: balanced-bazzite')
        listing = '''Available profiles:\n - balanced-bazzite - Balanced\n - powersave-bazzite - Saving\n - throughput-performance-bazzite - Fast'''
        with patch('ulpm.controls.run_readonly',return_value=listing), \
             patch('ulpm.controls.session_controls.discover',return_value=[]), \
             patch('ulpm.native_persistence.record_for',return_value={'kind':'tuned'}):
            result = discover_controls(data)
        self.assertEqual(len(result),1)
        c = result[0]
        self.assertEqual((c.group,c.kind,c.current),('System Settings','tuned','balanced-bazzite'))
        self.assertEqual(c.options,('powersave-bazzite','balanced-bazzite','throughput-performance-bazzite'))
        self.assertEqual(profile_label(c.kind,c.options[-1]),'Performance')

    def test_bad_service_or_unknown_profile_hidden(self):
        data = snapshot('TuneD profile','No current active profile.')
        with patch('ulpm.controls.run_readonly',return_value='Available profiles:\n - balanced - Balanced'), \
             patch('ulpm.controls.session_controls.discover',return_value=[]):
            self.assertEqual(discover_controls(data),[])
        self.assertIsNone(tuned_active('Current active profile: malicious'))

    def test_current_bazzite_battery_preset_remains_selected(self):
        available = ('powersave-bazzite','powersave-battery-bazzite','balanced-bazzite')
        self.assertEqual(tuned_simple_options(available,'powersave-battery-bazzite')[0], 'powersave-battery-bazzite')

    def test_auto_save_accepts_performance(self):
        c = Control('cpu','CPU','System power profile','profile','system','balanced',
                    options=('power-saver','balanced','performance'))
        with patch('ulpm.native_persistence.Path.is_dir', return_value=True), \
             patch('ulpm.native_persistence.current_value', return_value='balanced'):
            self.assertEqual(record_for(c,target_value='performance'),
                             {'kind':'profile','path':'system','value':'performance','identity':{}})
        self.assertIn("'power-saver','balanced','performance'",INSTALLER_SOURCE)
        self.assertIn("'power-saver','balanced','performance'",BOOT_APPLIER_SOURCE)

    def test_auto_save_accepts_tuned_bazzite(self):
        c = Control('cpu','CPU','System power profile','tuned','system','balanced-bazzite',
                    options=('powersave-bazzite','balanced-bazzite','throughput-performance-bazzite'))
        with patch('ulpm.native_persistence.Path.is_dir', return_value=True), \
             patch('ulpm.native_persistence.current_value', return_value='balanced-bazzite'):
            record=record_for(c,target_value='throughput-performance-bazzite')
            self.assertEqual(record['value'],'throughput-performance-bazzite')
            self.assertIsNone(record_for(c,target_value='arbitrary-root-profile'))
        self.assertIn("k=='tuned'",BOOT_APPLIER_SOURCE)
        self.assertIn("k=='tuned'",INSTALLER_SOURCE)
        self.assertIn('"tuned"',WORKER_SOURCE)

    def test_tuned_readonly_list_is_allowed_but_mutation_not(self):
        with patch('ulpm.inventory.shutil.which',return_value='/usr/bin/tuned-adm'), \
             patch('ulpm.inventory.subprocess.run') as run:
            run.return_value.stdout='Available profiles: test'
            run.return_value.returncode=0
            self.assertEqual(run_readonly(['tuned-adm','list']), 'Available profiles: test')
            self.assertIsNone(run_readonly(['tuned-adm','profile','powersave']))
            run.assert_called_once()

    def test_profile_change_must_use_one_saved_transaction(self):
        c=Control('cpu','CPU','System power profile','profile','system','balanced',
                  options=('power-saver','balanced','performance'))
        record={'kind':'profile','path':'system','value':'performance','identity':{}}
        with patch('ulpm.controls.current_value',return_value='balanced'), \
             patch('ulpm.controls.shutil.which',return_value='/usr/bin/powerprofilesctl'), \
             patch('ulpm.controls.run_readonly',return_value='power-saver:\nbalanced:\nperformance:'), \
             patch('ulpm.native_persistence.record_for',return_value=record), \
             patch('ulpm.native_persistence.run_persisted_transaction',return_value=(True,'saved')) as tx:
            ok,info,changed=apply_changes([(c,'performance')],persist=True)
        self.assertTrue(ok,info)
        self.assertEqual(tx.call_count,1)
        self.assertEqual(tx.call_args.args[0][0]['value'],'performance')
        self.assertEqual(tx.call_args.args[1],[record])

    def test_ui_does_not_invent_turbo_or_save_button(self):
        source=(Path(__file__).parent.parent/'ulpm'/'desktop.py').read_text()
        self.assertIn('QComboBox',source)
        self.assertIn('request_profile_change',source)
        self.assertNotIn('Save for restart',source)
        self.assertIn('This is not the CPU Turbo Boost setting',source)

if __name__ == '__main__':
    unittest.main()
