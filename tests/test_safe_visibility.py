"""Regression tests: firmware hotkeys must not be offered as power switches."""
import unittest
from unittest.mock import patch
from ulpm.controls import discover_controls, visible_groups, apply_changes


class SafeVisibilityTests(unittest.TestCase):
    HOTKEY = {
        'category': 'Input', 'name': 'Eee PC WMI hotkeys',
        'properties': [{'key': 'runtime_control', 'value': 'auto',
                        'source': '/sys/devices/platform/eeepc-wmi/input/input1/power/control'}],
    }
    USB_MOUSE = {
        'category': 'Input', 'name': 'Logitech Gaming Mouse',
        'physical_name': 'Logitech Gaming Mouse',
        'physical_id': '/sys/devices/pci0000:00/usb1/1-2',
        'properties': [{'key': 'runtime_control', 'value': 'auto',
                        'source': '/sys/devices/pci0000:00/usb1/1-2/power/control'}],
    }

    def test_unidentified_firmware_hotkeys_are_hidden(self):
        with patch('ulpm.controls._verified_sysfs', side_effect=lambda src,kind: src), \
             patch('ulpm.native_persistence.record_for', return_value={'kind':'runtime'}) as preflight:
            items = discover_controls({'items':[self.HOTKEY]}, live=True)
        self.assertEqual(items, [])
        self.assertEqual(visible_groups(items), [])
        preflight.assert_not_called()  # An unidentified virtual input is not even a candidate.

    def test_persistence_preflight_removes_unstoreable_controls_before_ui(self):
        extra = dict(self.USB_MOUSE, name='Unstable USB endpoint', physical_name='Unstable USB endpoint',
                     physical_id='/sys/devices/usb1/1-3',
                     properties=[{'key':'runtime_control','value':'auto',
                                  'source':'/sys/devices/usb1/1-3/power/control'}])
        with patch('ulpm.controls._verified_sysfs', side_effect=lambda src,kind: src), \
             patch('ulpm.native_persistence.record_for', side_effect=lambda c: {'kind':'runtime'} if 'Logitech' in c.name else None) as preflight:
            controls=discover_controls({'items':[self.HOTKEY,extra,self.USB_MOUSE]},live=True)
        self.assertEqual([c.name for c in controls], ['Logitech Gaming Mouse'])
        self.assertEqual(visible_groups(controls), ['Mice'])
        self.assertEqual(preflight.call_count, 2)  # Firmware hotkey omitted before persistence test.

    def test_nonpersistable_selected_category_never_prompts_for_password(self):
        with patch('ulpm.controls._verified_sysfs', side_effect=lambda src,kind: src), \
             patch('ulpm.native_persistence.record_for', return_value=None), \
             patch('ulpm.native_persistence.run_persisted_transaction') as privileged:
            controls=discover_controls({'items':[self.USB_MOUSE]},live=True)
            self.assertFalse(controls)
            result=apply_changes([],persist=True)
        self.assertTrue(result[0])
        self.assertEqual(result[1], 'No changes needed.')
        privileged.assert_not_called()

    def test_read_failure_does_not_crash_scan(self):
        with patch('ulpm.controls._verified_sysfs', side_effect=lambda src,kind: src), \
             patch('ulpm.native_persistence.record_for', side_effect=OSError('gone')):
            self.assertEqual(discover_controls({'items':[self.USB_MOUSE]},live=True), [])

    def test_fixture_mode_keeps_test_only_inputs_for_classification(self):
        self.assertEqual(visible_groups(discover_controls({'items':[self.HOTKEY]},live=False)),['Other Input'])

if __name__=='__main__':
    unittest.main()
