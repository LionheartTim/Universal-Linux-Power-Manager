import unittest
from pathlib import Path
from unittest.mock import patch

from ulpm.controls import (Control, GROUPS, _run_write, _verified_sysfs,
                           apply_changes, categorize, discover_controls, visible_groups, physical_device_bundles)


class PowerControlTests(unittest.TestCase):
    def test_input_types_are_separate(self):
        self.assertEqual(categorize({'category': 'Input', 'name': 'Logitech USB Mouse'}), 'Mice')
        self.assertEqual(categorize({'category': 'Input', 'name': 'USB Keyboard'}), 'Keyboards')
        self.assertEqual(categorize({'category': 'Controllers', 'name': 'Xbox Controller'}), 'Controllers')

    def test_hid_aliases_use_physical_identity(self):
        self.assertEqual(categorize({'category': 'Input',
            'name': 'SteelSeries Apex 3 TKL Mouse',
            'physical_name': 'SteelSeries Apex 3 TKL'}), 'Keyboards')
        self.assertEqual(categorize({'category': 'Input',
            'name': 'Logitech G502 HERO Gaming Mouse Keyboard',
            'physical_name': 'Logitech G502 HERO Gaming Mouse'}), 'Mice')
        # Even without a resolved parent, obvious interface suffixes are handled.
        self.assertEqual(categorize({'category': 'Input',
            'name': 'SteelSeries Apex 3 TKL Mouse'}), 'Keyboards')
        self.assertEqual(categorize({'category': 'Input',
            'name': 'Logitech G502 HERO Gaming Mouse Keyboard'}), 'Mice')

    def test_hid_aliases_and_usb_parent_are_deduplicated(self):
        mouse_id = '/sys/devices/usb/1-2'
        keyboard_id = '/sys/devices/usb/1-3'
        snap = {'items': [
            {'category': 'Input', 'name': 'Logitech G502 HERO Gaming Mouse',
             'physical_name': 'Logitech G502 HERO Gaming Mouse',
             'physical_id': mouse_id, 'properties': [{'key': 'runtime_control',
             'value': 'auto', 'source': '/sys/devices/usb/1-2/hid/power/control'}]},
            {'category': 'Input', 'name': 'Logitech G502 HERO Gaming Mouse Keyboard',
             'physical_name': 'Logitech G502 HERO Gaming Mouse',
             'physical_id': mouse_id, 'properties': [{'key': 'runtime_control',
             'value': 'auto', 'source': '/sys/devices/usb/1-2/hid/power/control'}]},
            {'category': 'USB', 'name': 'Logitech G502 HERO Gaming Mouse',
             'physical_name': 'Logitech G502 HERO Gaming Mouse',
             'physical_id': mouse_id, 'properties': [{'key': 'runtime_control',
             'value': 'on', 'source': '/sys/devices/usb/1-2/power/control'}]},
            {'category': 'Input', 'name': 'SteelSeries Apex 3 TKL Mouse',
             'physical_name': 'SteelSeries Apex 3 TKL',
             'physical_id': keyboard_id, 'properties': [{'key': 'runtime_control',
             'value': 'on', 'source': '/sys/devices/usb/1-3/power/control'}]},
        ]}
        controls = discover_controls(snap, live=False)
        self.assertEqual(len(controls), 3)  # only one per genuine kernel setting
        self.assertEqual({c.group for c in controls}, {'Mice', 'Keyboards'})
        self.assertEqual({c.name for c in controls if c.group == 'Mice'},
                         {'Logitech G502 HERO Gaming Mouse'})
        self.assertEqual({c.name for c in controls if c.group == 'Keyboards'},
                         {'SteelSeries Apex 3 TKL'})
        self.assertEqual(len({c.device_key for c in controls if c.group == 'Mice'}), 1)
        self.assertEqual(visible_groups(controls), ['Mice', 'Keyboards'])
        mouse_rows = physical_device_bundles([c for c in controls if c.group == 'Mice'])
        self.assertEqual(len(mouse_rows), 1)
        self.assertEqual(len(mouse_rows[0][1]), 2)  # two kernel knobs; one device row

    def test_no_option_means_no_category(self):
        snap = {'items': [{'category': 'Input', 'name': 'USB Keyboard', 'properties': []},
                          {'category': 'Audio', 'name': 'Headphones', 'properties': []},
                          {'category': 'USB', 'name': 'USB receiver', 'properties': [
                              {'key': 'runtime_control', 'source': '/sys/g/power/control', 'value': 'auto'}]}]}
        controls = discover_controls(snap, live=False)
        self.assertEqual(visible_groups(controls), ['USB'])
        self.assertNotIn('Keyboards', visible_groups(controls))
        self.assertNotIn('Audio', visible_groups(controls))

    def test_devices_never_switched_off_only_power_saving(self):
        c = Control('test', 'Controllers', 'Gamepad', 'runtime',
                    '/sys/test/power/control', 'auto', on_value='auto', off_value='on')
        self.assertEqual(c.target(True), 'auto')
        self.assertEqual(c.target(False), 'on')
        self.assertTrue(c.enabled)

    def test_audio_delay_is_an_opt_in_power_saving_switch(self):
        c = Control('test', 'Audio', 'Audio', 'audio',
                    '/sys/module/snd_hda_intel/parameters/power_save', '0', on_value='10', off_value='0')
        self.assertFalse(c.enabled)
        self.assertEqual(c.target(True), '10')

    def test_unsupported_categories_are_not_fake_buttons(self):
        snap = {'items': [{'category': 'Displays', 'name': 'HDMI', 'properties': [
            {'key': 'runtime_control', 'source': '/sys/fake/power/control', 'value': 'auto'}]},
            {'category': 'CPU', 'name': 'cpu0', 'properties': [
            {'key': 'runtime_control', 'source': '/sys/fake/power/control', 'value': 'auto'}]}]}
        self.assertEqual(discover_controls(snap, live=False), [])

    def test_per_category_group_control(self):
        snap = {'items': [{'category': 'Input', 'name': 'USB Mouse', 'properties': [
            {'key': 'runtime_control', 'source': '/sys/a/power/control', 'value': 'on'}]},
            {'category': 'Input', 'name': 'USB Keyboard', 'properties': [
            {'key': 'runtime_control', 'source': '/sys/b/power/control', 'value': 'auto'}]}]}
        groups = {c.group for c in discover_controls(snap, live=False)}
        self.assertEqual(groups, {'Mice', 'Keyboards'})

    def test_shared_control_is_deduplicated(self):
        prop = {'key': 'runtime_control', 'source': '/sys/a/power/control', 'value': 'auto'}
        snap = {'items': [{'category': 'Input', 'name': 'Mouse A', 'properties': [prop]},
                          {'category': 'Input', 'name': 'Mouse B', 'properties': [prop]}]}
        self.assertEqual(len(discover_controls(snap, live=False)), 1)

    def test_absent_untrusted_path_is_never_writeable(self):
        self.assertIsNone(_verified_sysfs('/tmp/evil/power/control', 'runtime'))
        self.assertIsNone(_verified_sysfs('some-relative/path', 'runtime'))

    def test_invalid_value_rejected_before_any_system_write(self):
        ctrl = Control('bad', 'Audio', 'Audio', 'audio', '/tmp/x', '0',
                       on_value='100000', off_value='0')
        ok, message = _run_write(ctrl, '100000')
        self.assertFalse(ok)
        self.assertIn('Unsafe', message)

    def test_preview_rejects_conflicting_targets(self):
        a = Control('x', 'USB', 'A', 'runtime', '/sys/fake/power/control', 'auto',
                    on_value='auto', off_value='on')
        b = Control('y', 'USB', 'B', 'runtime', '/sys/fake/power/control', 'auto',
                    on_value='auto', off_value='on')
        ok, _, changed = apply_changes([(a, 'auto'), (b, 'on')], simulate=True)
        self.assertFalse(ok)
        self.assertEqual(changed, [])

    def test_simulation_never_writes(self):
        c = Control('x', 'Audio', 'Audio', 'audio',
                    '/sys/module/snd_hda_intel/parameters/power_save', '0',
                    on_value='10', off_value='0')
        with patch('ulpm.privileged.run_transaction') as run:
            ok, message, changed = apply_changes([(c, '10')], simulate=True)
        self.assertTrue(ok, message)
        self.assertEqual(len(changed), 1)
        run.assert_not_called()  # even an unprivileged worker is forbidden in simulation

    def test_one_admin_request_for_multiple_devices(self):
        a = Control('a', 'USB', 'USB-A', 'runtime', '/sys/devices/mock-a/power/control',
                    'auto', on_value='auto', off_value='on')
        b = Control('b', 'USB', 'USB-B', 'runtime', '/sys/devices/mock-b/power/control',
                    'auto', on_value='auto', off_value='on')
        with patch('ulpm.controls.current_value', side_effect=lambda c: c.current), \
             patch('ulpm.controls._verified_sysfs', side_effect=lambda path, kind: path), \
             patch('ulpm.controls.os.access', return_value=False), \
             patch('ulpm.controls.os.geteuid', return_value=1000), \
             patch('ulpm.privileged.run_transaction', return_value=(True, 'ok')) as batch:
            ok, msg, applied = apply_changes([(a, 'on'), (b, 'on')])
        self.assertTrue(ok, msg)
        self.assertEqual(len(applied), 2)
        batch.assert_called_once()
        plan = batch.call_args.args[0]
        self.assertEqual(len(plan), 2)
        self.assertTrue(batch.call_args.kwargs['elevate'])
        self.assertEqual([entry['expected'] for entry in plan], ['auto', 'auto'])

    def test_failed_batch_preserves_unrestored_settings_in_history(self):
        a = Control('a', 'USB', 'USB-A', 'runtime', '/sys/devices/mock-a/power/control',
                    'auto', on_value='auto', off_value='on')
        b = Control('b', 'USB', 'USB-B', 'runtime', '/sys/devices/mock-b/power/control',
                    'auto', on_value='auto', off_value='on')
        readings = iter(['auto', 'auto', 'on', 'auto'])  # preflight, postfailure
        with patch('ulpm.controls.current_value', side_effect=lambda c: next(readings)), \
             patch('ulpm.controls._verified_sysfs', side_effect=lambda path, kind: path), \
             patch('ulpm.controls.os.access', return_value=False), \
             patch('ulpm.controls.os.geteuid', return_value=1000), \
             patch('ulpm.privileged.run_transaction', return_value=(False, 'device failed')):
            ok, msg, remaining = apply_changes([(a, 'on'), (b, 'on')])
        self.assertFalse(ok)
        self.assertEqual(remaining, [(a, 'auto')])
        self.assertIn('may still differ', msg)

    def test_invalid_worker_paths_are_never_written(self):
        from ulpm.privileged import run_transaction
        ok, message = run_transaction([{
            'kind': 'runtime', 'path': '/tmp/not-a-real-sysfs-setting',
            'value': 'auto', 'expected': 'on'}], elevate=False)
        self.assertFalse(ok)
        self.assertIn('Invalid Linux kernel setting', message)

    def test_plain_language_descriptions_distinguish_devices(self):
        from ulpm.explanations import explanation, change_effect
        audio = explanation('audio', 'Audio')
        wifi = explanation('wifi', 'Wi-Fi')
        mouse = explanation('runtime', 'Mice')
        self.assertIn('sound', audio.lower())
        self.assertIn('Wi-Fi', wifi)
        self.assertIn('mouse', mouse)
        self.assertIn('ON:', audio)
        self.assertIn('OFF:', audio)
        self.assertIn('shared', explanation('audio', 'Audio', shared=True).lower())
        self.assertIn('mouse', change_effect('runtime', 'Mice', False))
        self.assertNotIn('Wi-Fi', change_effect('runtime', 'Mice', True))

    def test_invalid_values_rejected_before_authorization(self):
        a = Control('a', 'USB', 'USB', 'runtime', '/sys/a/power/control',
                    'auto', on_value='auto', off_value='on')
        with patch('ulpm.privileged.run_transaction') as run:
            ok, _, changed = apply_changes([(a, 'rm -rf /')])
        self.assertFalse(ok)
        self.assertEqual(changed, [])
        run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
