"""Regression tests: Wi-Fi setting must not disappear when Ethernet is active."""
from unittest import TestCase
from unittest.mock import patch

from ulpm.controls import Control, discover_controls, visible_groups, current_value, apply_changes
from ulpm import wifi_profiles
from ulpm.native_persistence import record_for, NATIVE_WORKER_SOURCE

def isolated_worker():
    source = NATIVE_WORKER_SOURCE.rsplit('try:\n main()\nexcept Exception as exc:\n respond(False,str(exc))', 1)[0]
    namespace = {'__name__':'ulpm_mock'}
    exec(compile(source, '<isolated-native-worker>', 'exec'), namespace)
    return namespace

UUID = '12345678-1234-4123-8123-123456789abc'
UUID2 = '23456789-2345-4234-8234-23456789abcd'
SNAPSHOT = {'items': [
    {'category': 'Network', 'name': 'enp1s0', 'kind': 'Network interface', 'properties': []},
    {'category': 'Network', 'name': 'wlp2s0', 'kind': 'Wi-Fi', 'properties': []},
]}

class SavedWifiTests(TestCase):
    def test_saved_wifi_detected_while_ethernet_is_active(self):
        # Crucially, no GENERAL.CON-UUID or iw query for an *active* adapter.
        with patch('ulpm.controls.shutil.which', return_value='/usr/bin/nmcli'), \
             patch.object(wifi_profiles, 'saved_profiles', return_value=[
                (UUID, 'Home Wi-Fi', 'default'), (UUID2, 'Office Wi-Fi', 'off')]), \
             patch.object(wifi_profiles, 'profile_state', side_effect=lambda uuid:
                 'default' if uuid == UUID else 'off'), \
             patch.object(wifi_profiles, 'query_nmcli', side_effect=lambda *args:
                 'running' if args == ('-t','-f','RUNNING','general') else '802-11-wireless'):
            controls = discover_controls(SNAPSHOT, live=True)
        wifi = [c for c in controls if c.group == 'Wi-Fi']
        self.assertEqual(len(wifi), 3)
        self.assertEqual({c.name for c in wifi}, {'Wi-Fi power saving default', 'Home Wi-Fi', 'Office Wi-Fi'})
        self.assertEqual({c.kind for c in wifi}, {'wifi_profile','wifi_global'})
        self.assertEqual(visible_groups(controls), ['Wi-Fi'])

    def test_disconnected_default_is_not_falsely_shown_off(self):
        control = Control('wifi', 'Wi-Fi', 'Home Wi-Fi', 'wifi_profile', UUID,
                          'default', on_value='on', off_value='off')
        self.assertFalse(control.enabled)
        self.assertNotEqual(control.current, control.off_value)
        with patch.object(wifi_profiles, 'profile_state', return_value='default'):
            self.assertEqual(current_value(control), 'default')
            with patch.object(wifi_profiles, 'query_nmcli', return_value='802-11-wireless'):
                record = record_for(control, target_value='off')
        self.assertEqual(record, {'kind': 'wifi_profile', 'path': UUID,
                                  'value': 'off', 'identity': {}})

    def test_wifi_profile_scan_reads_saved_profiles_only(self):
        def fake_query(*args):
            if args == ('-t', '-f', 'UUID,TYPE', 'connection', 'show'):
                return f'{UUID}:wifi\n{UUID2}:ethernet'
            if args == ('-g', '802-11-wireless.powersave', 'connection', 'show', UUID):
                return '2 (disable)'
            if args == ('-g', 'connection.id', 'connection', 'show', UUID):
                return 'My home network'
            self.fail('Unexpected NetworkManager query: '+repr(args))
        with patch.object(wifi_profiles, 'query_nmcli', side_effect=fake_query):
            self.assertEqual(wifi_profiles.saved_profiles(), [(UUID, 'My home network', 'off')])

    def test_nm_raw_states_default_ignore_on_off(self):
        for raw,expected in [('0 (default)','default'),('1 (ignore)','ignore'),
                             ('2 (disable)','off'),('3 (enable)','on')]:
            with self.subTest(raw=raw), patch.object(wifi_profiles, 'query_nmcli', return_value=raw):
                self.assertEqual(wifi_profiles.profile_state(UUID), expected)
        with patch.object(wifi_profiles, 'query_nmcli') as mocked:
            self.assertIsNone(wifi_profiles.profile_state('bad uuid'))
            mocked.assert_not_called()

    def test_worker_accepts_existing_inactive_profile_not_active_device(self):
        ns = isolated_worker()
        record = {'kind':'wifi_profile','path':UUID,'value':'off','identity':{}}
        with patch.dict(ns, {'cmd': lambda argv,secs=12: '802-11-wireless'}):
            # function globals must refer to patched namespace
            result = ns['validate'](record)
        self.assertEqual(result[0], 'wifi_profile')
        self.assertNotIn('GENERAL.CON-UUID', repr(result))

    def test_worker_rejects_invalid_wifi_uuid_and_profile_type(self):
        ns=isolated_worker()
        with patch.dict(ns, {'cmd': lambda argv,secs=12: '802-3-ethernet'}):
            with self.assertRaisesRegex(ValueError, 'Wi-Fi'):
                ns['validate']({'kind':'wifi_profile','path':UUID,'value':'on','identity':{}})
        with self.assertRaisesRegex(ValueError,'Wi-Fi'):
            ns['validate']({'kind':'wifi_profile','path':'invalid','value':'off','identity':{}})

    def test_worker_does_not_reconnect_or_restart_networkmanager(self):
        self.assertIn("rec['kind'] not in ('wifi_profile','wifi_global')", NATIVE_WORKER_SOURCE)
        self.assertNotIn('nmcli connection up', NATIVE_WORKER_SOURCE)
        self.assertNotIn('nmcli device disconnect', NATIVE_WORKER_SOURCE)
        self.assertNotIn('systemctl restart NetworkManager', NATIVE_WORKER_SOURCE)

    def test_saving_default_as_off_needs_one_native_transaction(self):
        control = Control('wifi', 'Wi-Fi', 'Home Wi-Fi', 'wifi_profile', UUID,
                          'default', on_value='on', off_value='off')
        with patch('ulpm.controls.current_value', return_value='default'), \
             patch('ulpm.native_persistence.current_value',return_value='default'), \
             patch.object(wifi_profiles,'query_nmcli',return_value='802-11-wireless'), \
             patch('ulpm.native_persistence.run_persisted_transaction', return_value=(True,'saved')) as write:
            ok,_,original = apply_changes([(control, 'off')], persist=True)
        self.assertTrue(ok)
        self.assertEqual(original, [(control, 'default')])
        self.assertEqual(write.call_count, 1)
        self.assertEqual(write.call_args[0][1][0]['kind'], 'wifi_profile')


class GlobalWifiTests(TestCase):
    def test_global_wifi_switch_visible_even_without_saved_connections(self):
        # This is the key regression: adapter exists but Ethernet is in use,
        # and the user has never saved a wireless connection.
        with patch('ulpm.controls.shutil.which',return_value='/usr/bin/nmcli'), \
             patch.object(wifi_profiles, 'saved_profiles',return_value=[]), \
             patch.object(wifi_profiles, 'global_state',return_value='default'), \
             patch.object(wifi_profiles,'query_nmcli',return_value='running'):
            controls = discover_controls(SNAPSHOT,live=True)
        self.assertEqual(len(controls), 1)
        self.assertEqual(controls[0].kind,'wifi_global')
        self.assertEqual(controls[0].current,'default')
        self.assertFalse(controls[0].enabled)
        self.assertNotEqual(controls[0].current,controls[0].off_value)
        self.assertEqual(visible_groups(controls),['Wi-Fi'])

    def test_global_wifi_not_shown_without_adapter(self):
        ethernet = {'items': [SNAPSHOT['items'][0]]}
        with patch('ulpm.controls.shutil.which',return_value='/usr/bin/nmcli'), \
             patch.object(wifi_profiles, 'saved_profiles',return_value=[]), \
             patch.object(wifi_profiles, 'global_state',return_value='default'):
            controls = discover_controls(ethernet,live=True)
        self.assertNotIn('Wi-Fi',visible_groups(controls))

    def test_global_wifi_native_file_renders_both_modes(self):
        ns=isolated_worker()
        render=ns['render_wifi_default']
        base={'kind':'wifi_global','path':'system','value':'off','identity':{}}
        self.assertIn('[connection]\nwifi.powersave=2',render([base]))
        base['value']='on'
        self.assertIn('wifi.powersave=3',render([base]))
        base['value']='default'
        self.assertNotIn('wifi.powersave=',render([base]))
        self.assertIn('ULPM NATIVE',render([base]))
        self.assertEqual(ns['validate'](base)[0], 'wifi_global')

    def test_global_wifi_records_are_storable_without_active_wifi(self):
        control=Control('wifi','Wi-Fi','Wi-Fi power saving default',
                        'wifi_global','system','default',on_value='on',off_value='off')
        with patch.object(wifi_profiles,'global_state',return_value='default'), \
             patch.object(wifi_profiles,'query_nmcli',return_value='running'):
            rec=record_for(control,target_value='off')
        self.assertEqual(rec,{'kind':'wifi_global','path':'system','value':'off','identity':{}})

    def test_other_programs_global_file_is_never_modified(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as tmp:
            example=Path(tmp)/'existing.conf'
            example.write_text('[connection]\nwifi.powersave=3\n')
            with patch.object(wifi_profiles,'GLOBAL_CONFIG',example):
                self.assertIsNone(wifi_profiles.global_state())
