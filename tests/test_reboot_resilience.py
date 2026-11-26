"""Regression tests for user-reported settings reverting after restart.

These tests use mocks and embedded-source checks only. They never modify /etc,
/sys or systemd and cannot prove behavior on a real Bazzite reboot.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from ulpm.controls import Control, apply_changes
from ulpm.native_persistence import NATIVE_WORKER_SOURCE as COMBINED_SOURCE, NATIVE_WORKER_SOURCE as INSTALLER_SOURCE
from ulpm.native_migration import MIGRATION_WORKER_SOURCE as BOOT_APPLIER_SOURCE


def mouse(name, path, current):
    return Control(key=path, group='Mice', name=name, kind='runtime', path=path,
                   current=current, on_value='auto', off_value='on')


def mk_record(control, target):
    return {'kind':control.kind,'path':control.path,'value':target,
            'identity':{'bus':'usb','vendor':'046d','product':'c08b','serial':''}}


class RebootResilienceTests(unittest.TestCase):
    def test_already_off_can_be_saved_without_rewriting_live_setting(self):
        control=mouse('Mouse', '/sys/devices/pci0000:00/usb1/1-2/power/control','on')
        with (patch('ulpm.controls.current_value',return_value='on'),
              patch('ulpm.controls._verified_sysfs',return_value=control.path),
              patch('ulpm.native_persistence.record_for',side_effect=lambda c,target_value:mk_record(c,target_value)),
              patch('ulpm.native_persistence.run_persisted_transaction',return_value=(True,'saved')) as txn):
            ok,message,changed=apply_changes([(control,'on')],persist=True)
        self.assertTrue(ok,message)
        self.assertEqual(changed,[])
        self.assertIn('automatically stored in Linux settings',message)
        plan,recs=txn.call_args.args
        self.assertEqual(plan,[{'kind':'runtime','path':control.path,'value':'on','expected':'on'}])
        self.assertEqual(recs,[mk_record(control,'on')])

    def test_mixed_group_remembers_both_changed_and_unchanged_devices(self):
        a=mouse('Mouse 1','/sys/devices/usb1/1-2/power/control','auto')
        b=mouse('Mouse 2','/sys/devices/usb1/1-3/power/control','on')
        with (patch('ulpm.controls.current_value',side_effect=lambda c:c.current),
              patch('ulpm.controls._verified_sysfs',side_effect=lambda path,kind:path),
              patch('ulpm.native_persistence.record_for',side_effect=lambda c,target_value:mk_record(c,target_value)),
              patch('ulpm.native_persistence.run_persisted_transaction',return_value=(True,'saved')) as txn):
            ok,message,changed=apply_changes([(a,'on'),(b,'on')],persist=True)
        self.assertTrue(ok,message)
        self.assertEqual(changed,[(a,'auto')])
        plan,recs=txn.call_args.args
        self.assertEqual(len(plan),2)
        self.assertEqual(len(recs),2)
        self.assertEqual({r['path'] for r in recs},{a.path,b.path})
        self.assertEqual({r['expected'] for r in plan},{'auto','on'})

    def test_invalid_device_never_gets_persisted_as_noop(self):
        a=mouse('Mouse','/sys/devices/usb1/1-2/power/control','on')
        with (patch('ulpm.controls.current_value',return_value='on'),
              patch('ulpm.controls._verified_sysfs',return_value=a.path),
              patch('ulpm.native_persistence.record_for',return_value=None),
              patch('ulpm.native_persistence.run_persisted_transaction') as worker):
            ok,_,_=apply_changes([(a,'on')],persist=True)
        self.assertFalse(ok)
        worker.assert_not_called()

    def test_native_worker_saves_without_a_background_service(self):
        compile(COMBINED_SOURCE,'<native>', 'exec')
        self.assertIn('render_udev',COMBINED_SOURCE)
        self.assertIn('render_audio',COMBINED_SOURCE)
        self.assertIn('connection',' '.join(COMBINED_SOURCE.split()))
        self.assertNotIn('OnBootSec=60s',COMBINED_SOURCE)

    def test_old_boot_units_are_only_removed_during_confirmed_migration(self):
        self.assertIn("'disable','--now'",BOOT_APPLIER_SOURCE)
        self.assertIn('legacy-policies-archive.json',BOOT_APPLIER_SOURCE)
        self.assertNotIn('OnBootSec=60s',BOOT_APPLIER_SOURCE)

    def test_ui_allows_resaving_old_already_off_preferences(self):
        text=(Path(__file__).resolve().parents[1]/'ulpm/desktop.py').read_text()
        self.assertIn('not active or not remembered',text)
        self.assertIn('c.current != target or not self.is_remembered(c, target)',text)
        self.assertIn('control.current == target and self.is_remembered(control, target)',text)

if __name__ == '__main__':
    unittest.main()
