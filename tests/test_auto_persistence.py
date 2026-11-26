"""Automatic persistence contract; no test writes real system settings."""
from __future__ import annotations
import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from ulpm.controls import Control, apply_changes
from ulpm.native_persistence import NATIVE_WORKER_SOURCE as COMBINED_SOURCE, run_persisted_transaction


def sample_control() -> Control:
    return Control(key='device-1', group='Mice', name='Test mouse', kind='runtime',
                   path='/sys/devices/pci0000:00/usb1/1-2/power/control',
                   current='auto', on_value='auto', off_value='on')


class AutoPersistenceTests(unittest.TestCase):
    def test_combined_embedded_code_compiles(self):
        compile(COMBINED_SOURCE,'<auto-save>','exec')
        self.assertIn('LIVE_SOURCE',COMBINED_SOURCE)
        self.assertNotIn('OnBootSec=60s',COMBINED_SOURCE)
        self.assertIn("'changes','records'",COMBINED_SOURCE)

    def test_desktop_has_no_separate_save_button(self):
        text=(Path(__file__).resolve().parents[1]/'ulpm'/'desktop.py').read_text()
        self.assertNotIn('Save for restart',text)
        self.assertNotIn('self.save_boot',text)
        self.assertNotIn('Remove saved choices',text)
        self.assertIn('apply_changes(changes, persist=True)',text)
        self.assertIn('Confirmed changes are saved automatically',text)

    def test_one_change_is_applied_and_saved_as_one_operation(self):
        control=sample_control()
        record={'kind':'runtime','path':control.path,'value':'on','identity':{'bus':'usb'}}
        with (patch('ulpm.controls.current_value',return_value='auto'),
              patch('ulpm.controls._verified_sysfs',return_value=control.path),
              patch('ulpm.native_persistence.record_for',return_value=record) as build_record,
              patch('ulpm.native_persistence.run_persisted_transaction',return_value=(True,'saved')) as privileged):
            success,message,applied=apply_changes([(control,'on')],persist=True)
        self.assertTrue(success,message)
        self.assertIn('automatically stored in Linux settings',message)
        self.assertEqual(applied,[(control,'auto')])
        build_record.assert_called_once_with(control,target_value='on')
        privileged.assert_called_once()
        plan,records=privileged.call_args.args
        self.assertEqual(len(plan),1)
        self.assertEqual(records,[record])
        self.assertEqual(plan[0]['expected'],'auto')
        self.assertEqual(plan[0]['value'],'on')

    def test_not_persistable_means_no_temporary_change(self):
        control=sample_control()
        with (patch('ulpm.controls.current_value',return_value='auto'),
              patch('ulpm.controls._verified_sysfs',return_value=control.path),
              patch('ulpm.native_persistence.record_for',return_value=None),
              patch('ulpm.native_persistence.run_persisted_transaction') as privileged):
            success,message,applied=apply_changes([(control,'on')],persist=True)
        self.assertFalse(success)
        self.assertIn('No settings were changed',message)
        self.assertEqual(applied,[])
        privileged.assert_not_called()

    def test_one_auth_request_for_both_operations(self):
        record={'kind':'runtime','path':'/sys/devices/example/power/control',
                'value':'on','identity':{'bus':'usb','vendor':'046d','product':'c08b','serial':''}}
        plan=[{'kind':'runtime','path':record['path'],'value':'on','expected':'auto'}]
        result=MagicMock(returncode=0,stdout=json.dumps({'ok':True,'message':'saved'}))
        with (patch('ulpm.native_persistence.os.geteuid',return_value=1000),
              patch('ulpm.native_persistence.shutil.which',return_value='/usr/bin/pkexec'),
              patch('ulpm.native_persistence.subprocess.run',return_value=result) as proc):
            success,message=run_persisted_transaction(plan,[record])
        self.assertTrue(success,message)
        proc.assert_called_once()
        args=proc.call_args.args[0]
        self.assertEqual(args.count('pkexec'),1)
        sent=json.loads(proc.call_args.kwargs['input'])
        self.assertEqual(sent['changes'],plan)
        self.assertEqual(sent['records'],[record])

    def test_cancelled_authorization_does_not_claim_saved(self):
        with (patch('ulpm.native_persistence.os.geteuid',return_value=1000),
              patch('ulpm.native_persistence.shutil.which',return_value='/usr/bin/pkexec'),
              patch('ulpm.native_persistence.subprocess.run',return_value=MagicMock(returncode=126,stderr='denied'))):
            success,message=run_persisted_transaction([{'kind':'audio'}],[{'kind':'audio'}])
        self.assertFalse(success)
        self.assertIn('cancelled',message)

    def test_simulation_never_asks_for_password(self):
        with patch('ulpm.native_persistence.subprocess.run') as run:
            success,message=run_persisted_transaction([{'kind':'runtime'}],[{'kind':'runtime'}],simulate=True)
        self.assertTrue(success)
        run.assert_not_called()


if __name__=='__main__':unittest.main()
