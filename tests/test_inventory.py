import tempfile
import unittest
from pathlib import Path

from ulpm.inventory import collect_inventory, read_text, run_readonly


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(content), encoding='utf-8')
        return path

    def items(self, category):
        snapshot = collect_inventory(self.root, external_commands=False)
        return [i for i in snapshot['items'] if i['category'] == category]

    def test_usb_runtime_controls(self):
        control = self.write('bus/usb/devices/1-2/power/control', 'auto\n')
        self.write('bus/usb/devices/1-2/power/runtime_status', 'active\n')
        self.write('bus/usb/devices/1-2/idVendor', '045e')
        self.write('bus/usb/devices/1-2/idProduct', '028e')
        self.write('bus/usb/devices/1-2/product', 'USB Controller')
        before = control.read_bytes()
        result = self.items('USB')
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['name'], 'USB Controller')
        self.assertEqual(result[0]['setting_count'], 2)
        self.assertIn('auto', [x['value'] for x in result[0]['properties']])
        self.assertEqual(control.read_bytes(), before, 'scan must never modify sysfs')

    def test_input_inherited_parent_marked_as_shared(self):
        parent = self.root / 'devices' / 'usb-1' / 'controller'
        self.write('devices/usb-1/controller/power/control', 'on')
        self.write('devices/usb-1/controller/input/input3/name', 'Gaming Controller')
        parent_class = self.root / 'class/input'
        parent_class.mkdir(parents=True)
        (parent_class / 'input3').symlink_to(parent / 'input/input3')
        controller = self.items('Controllers')[0]
        self.assertTrue(any(p['value'] == 'on' and p['scope'].startswith('Parent/shared')
                            for p in controller['properties']))

    def test_usb_physical_product_overrides_fake_hid_mouse_label(self):
        physical = self.root / 'devices/pci/usb2/2-1'
        self.write('devices/pci/usb2/2-1/idVendor', '1038')
        self.write('devices/pci/usb2/2-1/idProduct', '1622')
        self.write('devices/pci/usb2/2-1/manufacturer', 'SteelSeries')
        self.write('devices/pci/usb2/2-1/product', 'SteelSeries Apex 3 TKL')
        self.write('devices/pci/usb2/2-1/power/control', 'auto')
        self.write('devices/pci/usb2/2-1/2-1:1.0/input/input12/name',
                   'SteelSeries Apex 3 TKL Mouse')
        class_dir = self.root / 'class/input'
        class_dir.mkdir(parents=True)
        (class_dir / 'input12').symlink_to(physical / '2-1:1.0/input/input12')
        bus_dir = self.root / 'bus/usb/devices'
        bus_dir.mkdir(parents=True)
        (bus_dir / '2-1').symlink_to(physical)
        snapshot = collect_inventory(self.root, external_commands=False)
        inputs = [i for i in snapshot['items'] if i['category'] == 'Input']
        self.assertEqual(len(inputs), 1)
        self.assertEqual(inputs[0]['physical_name'], 'SteelSeries Apex 3 TKL')
        self.assertEqual(inputs[0]['physical_id'], str(physical))
        self.assertTrue(any(prop['value'] == 'auto' for prop in inputs[0]['properties']))
        from ulpm.controls import discover_controls
        options = discover_controls(snapshot, live=False)
        self.assertEqual({option.group for option in options}, {'Keyboards'})
        self.assertEqual({option.name for option in options}, {'SteelSeries Apex 3 TKL'})

    def test_not_inventing_controls_for_unsupported_hardware(self):
        self.write('class/sound/card0/id', 'AudioDevice')
        item = self.items('Audio')[0]
        self.assertEqual(item['setting_count'], 0)
        self.assertEqual(item['properties'], [])

    def test_cpu_governors_and_battery_thresholds(self):
        self.write('devices/system/cpu/cpufreq/policy0/scaling_governor', 'powersave')
        self.write('devices/system/cpu/cpufreq/policy0/energy_performance_preference', 'balance_performance')
        self.write('class/power_supply/BAT0/type', 'Battery')
        self.write('class/power_supply/BAT0/charge_control_end_threshold', '80')
        cpu = self.items('CPU')
        bat = self.items('Battery')
        self.assertEqual(cpu[0]['setting_count'], 2)
        self.assertEqual(bat[0]['setting_count'], 2)

    def test_read_text_handles_missing_and_empty_files(self):
        self.assertIsNone(read_text(self.root / 'does-not-exist'))
        self.assertIsNone(read_text(self.write('empty', '\n\t')))

    def test_allowlist_rejects_mutating_commands(self):
        self.assertIsNone(run_readonly(['systemctl', 'suspend']))
        self.assertIsNone(run_readonly(['powerprofilesctl', 'set', 'performance']))
        self.assertIsNone(run_readonly(['iw', 'dev', 'wlan0', 'set', 'power_save', 'off']))


if __name__ == '__main__':
    unittest.main()
