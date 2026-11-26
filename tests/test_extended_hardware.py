"""Safety and backend tests added for v0.9 expansion."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from ulpm import session_controls as sc
from ulpm.controls import Control, discover_controls, visible_groups, apply_changes, current_value
from ulpm.explanations import explanation, change_effect
from ulpm.native_persistence import NATIVE_WORKER_SOURCE as INSTALLER_SOURCE
from ulpm.native_migration import MIGRATION_WORKER_SOURCE as BOOT_APPLIER_SOURCE
from ulpm.privileged import WORKER_SOURCE


class SessionTests(unittest.TestCase):
    def test_gnome_dim_discovery(self):
        def settings(_cmd):
            return 'uint32 300' if 'idle-delay' in _cmd else 'true'
        with patch.object(sc, '_session_matches', return_value=True), \
             patch.object(sc, '_command', side_effect=settings):
            self.assertEqual(sc.read_state('gnome:dim'), 'on')

    def test_gnome_suspend_explicit_only(self):
        with patch.object(sc, '_session_matches', return_value=True), \
             patch.object(sc, '_command', return_value="'hibernate'"):
            self.assertIsNone(sc.read_state('gnome:sleep-ac'))

    def test_xfce_display_bool(self):
        with patch.object(sc, '_session_matches', return_value=True), \
             patch.object(sc, '_command', return_value='false'):
            self.assertEqual(sc.read_state('xfce:display'), 'off')

    def test_kde_requires_explicit_config(self):
        with tempfile.TemporaryDirectory() as path, \
             patch.dict('os.environ', {'XDG_CONFIG_HOME': path}):
            self.assertFalse(sc._kde_configured('AC'))
            cfg = Path(path) / 'powerdevilrc' 
            cfg.write_text('[AC][Display]\nTurnOffDisplayWhenIdle=true\n')
            self.assertTrue(sc._kde_configured('AC'))
            self.assertFalse(sc._kde_configured('Battery'))

    def test_bad_session_path_cannot_modify_system(self):
        self.assertIsNone(sc.read_state('anything:evil'))
        self.assertFalse(sc._write('anything:evil', 'on'))

    def test_session_transaction_rollback(self):
        state = {'gnome:dim': 'off', 'gnome:sleep-ac': 'off'}
        def read(name): return state[name]
        def write(name, val):
            if name == 'gnome:sleep-ac' and val == 'on':
                return False
            state[name] = val
            return True
        plan = [{'kind':'session','path':key,'expected':'off','value':'on'} for key in state]
        with patch.object(sc,'read_state',side_effect=read), patch.object(sc,'_write',side_effect=write):
            ok, msg = sc.apply_session(plan)
        self.assertFalse(ok)
        self.assertEqual(state, {'gnome:dim':'off','gnome:sleep-ac':'off'})

    def test_session_transaction_validates_before_write(self):
        with patch.object(sc,'_write') as writer, patch.object(sc,'read_state',return_value='on'):
            ok,_ = sc.apply_session([{'kind':'session','path':'gnome:dim','expected':'off','value':'on'}])
            self.assertFalse(ok)
            writer.assert_not_called()

    def test_session_settings_persist_without_elevation(self):
        c=Control('session:gnome:dim','Displays','Dim screen','session','gnome:dim','off',
                  on_value='on',off_value='off')
        with patch('ulpm.controls.current_value', return_value='off'), \
             patch.object(sc, 'apply_session',return_value=(True,'Saved')) as changed:
            ok,msg,original=apply_changes([(c,'on')],persist=True)
            self.assertTrue(ok)
            changed.assert_called_once()
            self.assertEqual(original,[(c,'off')])


class HardwareTests(unittest.TestCase):
    def test_cpu_profile_included_when_supported(self):
        snap={'items':[{'category':'System','name':'System power profile service',
            'kind':'System service','properties':[{'key':'profile','value':'balanced'}]}]}
        with patch('ulpm.controls.shutil.which',return_value='/usr/bin/powerprofilesctl'), \
             patch('ulpm.controls.run_readonly',return_value='  power-saver\n* balanced'), \
             patch('ulpm.controls.session_controls.discover',return_value=[]), \
             patch('ulpm.native_persistence.record_for',return_value={'kind':'profile'}):
            ctrls=discover_controls(snap,live=True)
        self.assertEqual(len(ctrls),1)
        self.assertEqual(ctrls[0].group,'System Settings')
        self.assertEqual((ctrls[0].on_value,ctrls[0].off_value),('power-saver','balanced'))

    def test_cpu_performance_profile_is_not_misreported_as_off(self):
        c=Control('cpu','CPU','Computer energy profile','profile','system','performance',
            on_value='power-saver',off_value='balanced')
        self.assertFalse(c.enabled)
        self.assertNotEqual(c.current,c.off_value)

    def test_sata_named_setting(self):
        snap={'items':[{'category':'Storage','name':'SCSI/SATA host host3',
            'kind':'SATA link power policy',
            'properties':[{'key':'link_power_management_policy','value':'max_performance',
                           'source':'/sys/class/scsi_host/host3/link_power_management_policy'}]}]}
        ctrls=discover_controls(snap,live=False)
        self.assertEqual(len(ctrls),1)
        self.assertEqual(ctrls[0].kind,'sata')
        self.assertEqual(ctrls[0].target(True),'medium_power')

    def test_sata_unsupported_mode_hidden(self):
        snap={'items':[{'category':'Storage','name':'SCSI/SATA host host3',
            'kind':'SATA link power policy','properties':[{'key':'link_power_management_policy',
                'value':'keep_firmware_settings','source':'/sys/test'}]}]}
        self.assertEqual(discover_controls(snap,live=False),[])

    def test_primary_gpu_hidden(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)
            (source/'boot_vga').write_text('1')
            snap={'items':[{'category':'GPU','name':'Test GPU','kind':'PCI device',
                'source':str(source),'properties':[{'key':'runtime_control','value':'on',
                                                  'source':'/sys/test/power/control'}]}]}
            self.assertEqual(discover_controls(snap,live=False),[])

    def test_explanations_distinguish_cpu_and_sleep(self):
        self.assertIn('Balanced',explanation('profile','CPU'))
        self.assertIn('suspend',change_effect('session','System',True))

    def test_embedded_workers_valid_python(self):
        compile(WORKER_SOURCE,'privileged-worker','exec')
        compile(BOOT_APPLIER_SOURCE,'boot-applier','exec')
        compile(INSTALLER_SOURCE,'installer','exec')
        self.assertIn("k=='profile'",BOOT_APPLIER_SOURCE)
        self.assertIn("k=='runtime'",BOOT_APPLIER_SOURCE)


if __name__=='__main__': unittest.main()
