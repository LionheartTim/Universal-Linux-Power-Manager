"""System Settings placement, profile fallback and safe missing-profile state."""
import unittest
from pathlib import Path
from unittest.mock import patch
from ulpm.controls import GROUPS, discover_controls
from ulpm.power_profiles import find_system_profile

class SystemSettingsTests(unittest.TestCase):
    def test_system_settings_directly_after_other_input(self):
        labels = [x[0] for x in GROUPS]
        self.assertEqual(labels[labels.index('Other Input') + 1], 'System Settings')
        self.assertNotIn('CPU', labels)

    def test_snapshot_missing_but_live_ppd_exists(self):
        def read(args):
            return {'powerprofilesctl get': 'balanced',
                    'powerprofilesctl list': 'power-saver:\n* balanced:\nperformance:'}.get(' '.join(args))
        self.assertEqual(find_system_profile({'items': []}, read),
                         ('profile', 'balanced', ('power-saver','balanced','performance')))

    def test_snapshot_missing_but_live_tuned_exists(self):
        def read(args):
            return {'tuned-adm active': 'Current active profile: balanced-bazzite',
                    'tuned-adm list': 'Available profiles:\n- powersave-bazzite - save\n- balanced-bazzite - everyday\n- throughput-performance-bazzite - speed'}.get(' '.join(args))
        self.assertEqual(find_system_profile({'items': []}, read),
                         ('tuned','balanced-bazzite',('powersave-bazzite','balanced-bazzite','throughput-performance-bazzite')))

    def test_does_not_invent_profiling_backend(self):
        self.assertIsNone(find_system_profile({'items': []}, lambda args: None))

    def test_session_sleep_group_migrates_into_system_settings(self):
        with patch('ulpm.controls.power_profiles.find_system_profile', return_value=None), \
             patch('ulpm.controls.session_controls.discover', return_value=[{
                 'kind': 'session', 'group':'System','name':'Automatic sleep on AC power',
                 'path':'gnome:sleep-ac','current':'off', 'on_value':'on','off_value':'off',
                 'note':'Test note'}]), \
             patch('ulpm.native_persistence.record_for', return_value=None):
            controls = discover_controls({'items': []})
        self.assertEqual(len(controls), 1)
        self.assertEqual(controls[0].group,'System Settings')

    def test_ui_has_fallback_without_fake_controls(self):
        source = (Path(__file__).parent.parent/'ulpm'/'desktop.py').read_text()
        self.assertIn('CPU power profile unavailable', source)
        self.assertIn('if name == "System Settings"', source)
        self.assertIn('if not controls:', source)
        self.assertIn('any(c.kind in ("profile", "tuned") for c in controls)', source)
        self.assertIn('"tuned-adm", "active"', source)
        self.assertNotIn('Save for restart',source)

if __name__ == '__main__':
    unittest.main()
