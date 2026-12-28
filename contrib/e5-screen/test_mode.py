import importlib.util
import json
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('mode', Path(__file__).with_name('e5-sip-mode.py'))
mode = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mode)


class NetworkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for name in ('WORK', 'BASE', 'CONFIG', 'PROFILE', 'LEASE', 'OWNED', 'RESULT'):
            replacement = root if name == 'WORK' else root / name
            change = patch.object(mode, name, replacement)
            change.start()
            self.addCleanup(change.stop)
        for name in ('run', 'idle', 'source', 'check_portable', 'start', 'wait'):
            change = patch.object(mode, name)
            setattr(self, name, change.start())
            self.addCleanup(change.stop)
        self.idle.return_value = True
        self.source.return_value = None
        self.check_portable.return_value = dict(ip='10.50.0.1', cidr='10.50.0.1/24')

    def test_private_nonoverlapping_dhcp(self):
        env = dict(ip='10.20.0.8', subnet='255.255.255.0', router='10.20.0.1')
        self.assertEqual(mode.lease_values(env, '10.50.0.1/24')['cidr'], '10.20.0.8/24')
        for invalid in (dict(ip='10.50.0.8'), dict(ip='203.0.113.8'), dict(router='10.20.0.8'),
                        dict(router='10.20.0.255'), dict(subnet='255.0.0.0')):
            with self.assertRaises(ValueError):
                mode.lease_values({**env, **invalid}, '10.50.0.1/24')

    def test_profile_encodes_ssid_and_does_not_store_plaintext(self):
        password = secrets.token_urlsafe(12)
        ssid = '测试"\nnetwork='
        profile = mode.profile(dict(ssid=ssid, password=password))
        self.assertIn(ssid.encode().hex(), profile)
        self.assertNotIn(password, profile)
        self.assertEqual(profile.count('network='), 1)
        for invalid in ('', 'x' * 64, 'x' * 10 + '\n'):
            with self.assertRaises(ValueError):
                mode.profile(dict(ssid=ssid, password=invalid))

    def test_call_arrives_before_stop(self):
        self.idle.side_effect = [True, False]
        mode.switch('home', 'fixture')
        self.run.assert_not_called()

    def test_route_conflict_leaves_gateway_running(self):
        self.check_portable.side_effect = RuntimeError('route conflict')
        with self.assertRaises(RuntimeError):
            mode.switch('home', 'fixture')
        self.run.assert_not_called()

    def test_rollback_removes_profile_and_restarts_hotspot(self):
        with patch.object(mode, 'home', side_effect=TimeoutError()), patch.object(mode, 'clear_rules'):
            mode.switch('home', 'fixture')
        self.start.assert_called_once_with('10.50.0.1')
        self.assertFalse(mode.PROFILE.exists())
        self.run.assert_any_call('ubus', 'call', 'network.wireless', 'up', '{"device":"radio0"}')

    def test_home_and_restore(self):
        with patch.object(mode, 'home', return_value='10.20.0.8'):
            mode.switch('home', 'fixture')
        self.start.assert_called_once_with('10.20.0.8')
        self.assertEqual(json.loads(mode.BASE.read_text())['ip'], '10.50.0.1')
        self.source.return_value = mode.WORK
        mode.CONFIG.write_text('{"advertise_ip":"10.20.0.8"}')
        with patch.object(mode, 'clear_rules'):
            mode.switch('portable', '')
        self.start.assert_called_with('10.50.0.1')
        self.assertFalse(mode.PROFILE.exists())


if __name__ == '__main__':
    unittest.main()
