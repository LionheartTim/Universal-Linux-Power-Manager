"""Real native rule rendering without touching the host filesystem."""
import ast
import unittest
from ulpm.native_persistence import NATIVE_WORKER_SOURCE
from ulpm.native_migration import MIGRATION_WORKER_SOURCE


def worker_functions():
    # Deliberately strip the execution entry point; calling root helpers is not
    # part of these tests. Pure functions render text in memory only.
    source=NATIVE_WORKER_SOURCE.rsplit('try:\n main()\nexcept Exception as exc:\n respond(False,str(exc))',1)[0]
    namespace={'__name__':'ulpm_mock'}
    exec(compile(source,'<isolated-native-functions>','exec'),namespace)
    return namespace


class NativeBackendTests(unittest.TestCase):
    def test_usb_rule_matches_real_device_and_port(self):
        fn=worker_functions()['render_udev']
        record={'kind':'runtime','path':'/sys/devices/pci0000:00/usb1/1-4/power/control',
                'value':'on','identity':{'bus':'usb','kernel':'1-4',
                       'vendor':'046d','product':'c08b','serial':''}}
        text=fn([record])
        self.assertIn('ACTION=="add", SUBSYSTEM=="usb"',text)
        self.assertIn('KERNEL=="1-4"',text)
        self.assertIn('ATTR{idVendor}=="046d"',text)
        self.assertIn('ATTR{power/control}="on"',text)
        self.assertNotIn('RUN+=',text)
        self.assertNotIn('SYSTEMD_WANTS',text)

    def test_usb_interface_rule_matches_its_parent_identity(self):
        fn=worker_functions()['render_udev']
        record={'kind':'runtime','path':'/sys/devices/pci0000:00/usb1/1-4/1-4:1.0/power/control',
                'value':'auto','identity':{'bus':'usb','kernel':'1-4:1.0',
                     'vendor':'046d','product':'c08b','serial':'abc123'}}
        text=fn([record])
        self.assertIn('ENV{DEVTYPE}=="usb_interface"',text)
        self.assertIn('ATTRS{idVendor}=="046d"',text)
        self.assertIn('ATTRS{serial}=="abc123"',text)
        self.assertIn('ATTR{power/control}="auto"',text)

    def test_pci_rule_uses_bdf_and_two_ids(self):
        fn=worker_functions()['render_udev']
        record={'kind':'runtime','path':'/sys/devices/pci0000:00/0000:02:00.0/power/control',
                'value':'on','identity':{'bus':'pci','kernel':'0000:02:00.0',
                                        'vendor':'0x1002','product':'0x163f'}}
        text=fn([record])
        self.assertIn('SUBSYSTEM=="pci"',text)
        self.assertIn('KERNEL=="0000:02:00.0"',text)
        self.assertIn('ATTR{vendor}=="0x1002"',text)

    def test_audio_fix_has_both_hda_options_and_never_runs_on_boot(self):
        fn=worker_functions()['render_audio']
        rec={'kind':'audio','path':'/sys/module/snd_hda_intel/parameters/power_save',
             'value':'0','identity':{'module':'snd_hda_intel'}}
        rendered=fn([rec])
        self.assertIn('options snd_hda_intel power_save=0 power_save_controller=N',rendered)
        rec['value']='10'
        self.assertIn('power_save=10 power_save_controller=Y',fn([rec]))
        self.assertNotIn('systemctl enable',NATIVE_WORKER_SOURCE)

    def test_archived_old_policies_are_never_executed(self):
        ast.parse(MIGRATION_WORKER_SOURCE)
        self.assertIn('Not an executable restore policy',MIGRATION_WORKER_SOURCE)
        self.assertIn("'disable','--now'",MIGRATION_WORKER_SOURCE)
        self.assertNotIn('OnBootSec=60s',MIGRATION_WORKER_SOURCE)

    def test_no_unverified_sata_native_rule(self):
        from ulpm.controls import Control
        from ulpm.native_persistence import record_for
        from unittest.mock import patch
        c=Control(key='disk', group='Storage',name='SATA',kind='sata',
                  path='/sys/devices/pci0000:00/ata1/host0/scsi_host/host0/link_power_management_policy',
                  current='medium_power',on_value='medium_power',off_value='max_performance')
        with patch('ulpm.native_persistence.current_value',return_value='medium_power'),\
             patch('ulpm.native_persistence._verified_sysfs',return_value=c.path):
            self.assertIsNone(record_for(c,target_value='max_performance'))

if __name__=='__main__':unittest.main()
