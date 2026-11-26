"""Native persistence tests: only generated strings and temporary files are used."""
import ast
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ulpm.native_persistence import (NATIVE_WORKER_SOURCE, read_saved,
                                     legacy_present, _other_audio_options)
from ulpm.native_migration import MIGRATION_WORKER_SOURCE

class NativePersistenceTests(unittest.TestCase):
    def test_embedded_worker_scripts_compile(self):
        ast.parse(NATIVE_WORKER_SOURCE)
        ast.parse(MIGRATION_WORKER_SOURCE)
        self.assertNotIn('from ulpm.', NATIVE_WORKER_SOURCE)
        self.assertNotIn('from ulpm.', MIGRATION_WORKER_SOURCE)

    def test_no_boot_restore_source_or_repeating_timer(self):
        self.assertNotIn('OnBootSec=60s', NATIVE_WORKER_SOURCE)
        self.assertNotIn('WantedBy=multi-user.target', NATIVE_WORKER_SOURCE)
        self.assertIn("'disable','--now'", MIGRATION_WORKER_SOURCE)

    def test_root_private_state_and_public_status_implemented(self):
        self.assertIn("if path in (STATE,ARCHIVE) else 0o644", NATIVE_WORKER_SOURCE)
        self.assertIn('native-status.json', NATIVE_WORKER_SOURCE)
        self.assertIn('legacy-policies-archive.json', MIGRATION_WORKER_SOURCE)

    def test_read_saved_rejects_unmanaged_and_untrusted_json(self):
        with tempfile.TemporaryDirectory() as td:
            policy=Path(td)/'native-status.json'
            policy.write_text(json.dumps({'version':2,'policies':[{'kind':'runtime'}]}))
            with patch('ulpm.native_persistence.PUBLIC_STATUS',policy):
                self.assertEqual(read_saved(), [])
            data={'_managed':'ULPM NATIVE','version':2,'policies':[
                {'kind':'runtime','path':'/sys/devices/a/power/control','value':'on'},
                {'kind':'runtime','identity':{'serial':'sensitive'}}]}
            policy.write_text(json.dumps(data))
            with patch('ulpm.native_persistence.PUBLIC_STATUS',policy):
                self.assertEqual(read_saved(),data['policies'][:1])

    def test_legacy_file_detection_requires_no_privilege(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            with patch('ulpm.native_persistence.LEGACY_POLICY',root/'policies.json'), \
                 patch('ulpm.native_persistence.Path.exists',autospec=True,side_effect=lambda p:p==root/'policies.json'):
                self.assertTrue(legacy_present())

    def test_external_hda_fix_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as td:
            conf=Path(td)/'audio-fix.conf'
            conf.write_text('options snd_hda_intel power_save=0\noptions snd_hda_intel power_save_controller=N\n')
            real_glob=Path.glob
            def test_glob(path,pattern):
                return [conf] if str(path)=='/etc/modprobe.d' else []
            with patch('ulpm.native_persistence.Path.glob',test_glob):
                vals=_other_audio_options('snd_hda_intel')
            self.assertEqual(vals,{'power_save':'0','power_save_controller':'N'})
            self.assertIn('existing audio driver fix',NATIVE_WORKER_SOURCE)

    def test_identity_aware_udev_and_native_nm_config(self):
        self.assertIn('ATTR{{idVendor}}',NATIVE_WORKER_SOURCE)
        self.assertIn('ATTR{{power/control}}',NATIVE_WORKER_SOURCE)
        self.assertIn('802-11-wireless.powersave',NATIVE_WORKER_SOURCE)
        self.assertIn('90-ulpm-audio.conf',NATIVE_WORKER_SOURCE)

if __name__ == '__main__':unittest.main()
