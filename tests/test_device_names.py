"""Friendly naming must be grounded in observed hardware, never guessed."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ulpm.controls import discover_controls
from ulpm.device_names import (describe_pci, friendly_vendor, lspci_devices,
                               load_pci_ids, plain_audio_name)
from ulpm.inventory import collect_inventory


class DeviceNamesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, value):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(value, encoding='utf-8')
        return p

    def test_pci_function_has_human_name_from_known_product(self):
        p = self.root / 'bus/pci/devices/0000:03:00.1'
        self.write('bus/pci/devices/0000:03:00.1/vendor', '0x10de')
        self.write('bus/pci/devices/0000:03:00.1/device', '0x228b')
        self.write('bus/pci/devices/0000:03:00.1/class', '0x040300')
        actual = describe_pci(p, {'0000:03:00.1': ('NVIDIA Corporation', 'GA104 High Definition Audio Controller')})
        self.assertEqual(actual, 'NVIDIA GA104 High Definition Audio Controller')
        self.assertNotIn('0000:03:00.1', actual)

    def test_missing_exact_model_is_marked_not_invented(self):
        p = self.root / 'bus/pci/devices/0000:75:00.1'
        self.write('bus/pci/devices/0000:75:00.1/vendor', '0x1002')
        self.write('bus/pci/devices/0000:75:00.1/device', '0x9999')
        self.write('bus/pci/devices/0000:75:00.1/class', '0x040300')
        name = describe_pci(p, {})
        self.assertIn('AMD', name)
        self.assertIn('model not reported', name)
        self.assertNotIn('PCI', name)

    def test_audio_pci_label_replaces_raw_address_in_both_lists(self):
        pci = self.root / 'bus/pci/devices/0000:03:00.1'
        self.write('bus/pci/devices/0000:03:00.1/vendor', '0x10de')
        self.write('bus/pci/devices/0000:03:00.1/device', '0x228b')
        self.write('bus/pci/devices/0000:03:00.1/class', '0x040300')
        self.write('bus/pci/devices/0000:03:00.1/power/control', 'auto')
        self.write('bus/pci/devices/0000:03:00.1/sound/card0/id', 'Generic')
        cls = self.root / 'class/sound'
        cls.mkdir(parents=True)
        (cls / 'card0').symlink_to(pci / 'sound/card0')
        (pci / 'sound/card0/device').symlink_to(pci)
        inventory = collect_inventory(self.root, external_commands=False)
        cards = [i for i in inventory['items'] if i['kind'] == 'Sound card']
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]['name'], 'NVIDIA audio device (model not reported)')
        controls = discover_controls(inventory, live=False)
        self.assertEqual(len(controls), 1)
        self.assertEqual(controls[0].name, cards[0]['name'])
        self.assertEqual(controls[0].group, 'Audio')
        # Keep the actual bus reference in the read-only technical details only.
        self.assertTrue(any('PCI 0000:03:00.1' in i['details'] for i in inventory['items'] if i['kind'] == 'PCI device'))

    def test_legacy_names_become_plain_english(self):
        self.assertEqual(plain_audio_name('U0x46d0x825'), 'USB audio device (model not reported)')
        self.assertEqual(plain_audio_name('Generic_1'), 'Audio device (model not reported)')
        self.assertEqual(plain_audio_name('HDMI'), 'HDMI audio device (model not reported)')
        self.assertEqual(plain_audio_name('Headset'), 'Headset')

    def test_local_pci_ids_database_parses_models(self):
        path = self.write('pci.ids', '10de  NVIDIA Corporation\n\t228b  Test Sound Processor\n')
        vendors, products = load_pci_ids(str(path))
        self.assertEqual(products[('10de', '228b')], 'Test Sound Processor')
        p = self.root / 'bus/pci/devices/0000:03:00.1'
        self.write('bus/pci/devices/0000:03:00.1/vendor', '0x10de')
        self.write('bus/pci/devices/0000:03:00.1/device', '0x228b')
        self.assertEqual(describe_pci(p, {}, (vendors, products)), 'NVIDIA Test Sound Processor')

    def test_lspci_parses_readonly_list_once(self):
        from subprocess import CompletedProcess
        sample = '0000:03:00.1 "Audio device" "NVIDIA Corporation" "GA104 High Definition Audio Controller" -r00\n'
        with patch('ulpm.device_names.shutil.which', return_value='/usr/bin/lspci'), \
             patch('ulpm.device_names.subprocess.run', return_value=CompletedProcess([], 0, stdout=sample)) as tool:
            entries = lspci_devices()
        self.assertEqual(entries['0000:03:00.1'][1], 'GA104 High Definition Audio Controller')
        tool.assert_called_once()
        self.assertEqual(tool.call_args.args[0], ['lspci', '-D', '-mm'])

    def test_shared_audio_driver_retains_a_control_after_rename(self):
        self.write('module/snd_hda_intel/parameters/power_save', '0')
        inventory = collect_inventory(self.root, external_commands=False)
        sound = [i for i in inventory['items'] if i['kind'] == 'Kernel audio power policy']
        self.assertEqual(sound[0]['name'], 'System-wide HD audio power saving')
        controls = discover_controls(inventory, live=False)
        self.assertEqual(len(controls), 1)
        self.assertEqual(controls[0].name, 'System-wide audio power saving')
        self.assertFalse(controls[0].enabled)

    def test_duplicated_unidentified_sound_cards_get_numbers(self):
        controls = discover_controls({'items': [
            {'category': 'Audio', 'name': 'Generic', 'kind': 'Sound card',
             'properties': [{'key': 'runtime_control', 'value': 'auto',
                             'source': f'/sys/mock/{n}/power/control'}]}
            for n in (1, 2)
        ]}, live=False)
        self.assertEqual([c.name for c in controls],
                         ['Audio device (model not reported) (1)',
                          'Audio device (model not reported) (2)'])


if __name__ == '__main__':
    unittest.main()
