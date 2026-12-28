import json
import os
import secrets
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import e5_yak as yak


class RouteTests(unittest.TestCase):
    @patch('tools.e5_yak.subprocess.check_output')
    def test_source_requires_matching_lease_config_and_route(self, query):
        with tempfile.TemporaryDirectory() as directory, patch.object(yak, 'LEASE', Path(directory) / 'lease'), \
                patch.object(yak, 'CONFIG', Path(directory) / 'config'):
            self.assertIsNone(yak.wifi_source())
            yak.LEASE.write_text('{"ip":"192.0.2.8"}')
            yak.CONFIG.write_text('{"advertise_ip":"192.0.2.9"}')
            self.assertIsNone(yak.wifi_source())
            query.assert_not_called()
            yak.CONFIG.write_text('{"advertise_ip":"192.0.2.8"}')
            query.return_value = 'default dev wlan1'
            self.assertIsNone(yak.wifi_source())
            query.return_value = 'default via 192.0.2.1 dev wlan0'
            self.assertEqual(yak.wifi_source(), '192.0.2.8')


class YakTests(unittest.TestCase):
    def setUp(self):
        source = patch.object(yak, 'wifi_source', return_value=None)
        self.source = source.start()
        self.addCleanup(source.stop)
        self.token = secrets.token_hex(32)
        self.watcher = yak.Watcher('fixture', 1)
        self.call = dict(id='local-id', card=1, direction='incoming', state='ringing-in', number='fixture-number')
        self.snapshot = dict(observer_ready=True, updated=100, calls=[self.call])
        self.account = dict(username='fixture', sim=1, enabled=True, incoming=True)
        self.config = dict(enabled=True, accounts=[self.account])

    def test_only_fresh_incoming_on_selected_slot(self):
        self.assertEqual(yak.ringing(self.snapshot, 100, 1), {'local-id'})
        for now in (94, 116):
            self.assertIsNone(yak.ringing(self.snapshot, now, 1))
        for key, value in [('state', 'active'), ('direction', 'outgoing'), ('card', 0), ('id', '')]:
            with patch.dict(self.call, {key: value}):
                self.assertFalse(yak.ringing(self.snapshot, 100, 1))
        self.snapshot['observer_ready'] = False
        self.assertIsNone(yak.ringing(self.snapshot, 100, 1))

    def test_account_must_match_and_accept_incoming(self):
        self.assertTrue(yak.enabled(self.config, 'fixture', 1))
        for key, value in [('incoming', False), ('enabled', False), ('username', 'other'), ('sim', 0)]:
            with patch.dict(self.account, {key: value}):
                self.assertFalse(yak.enabled(self.config, 'fixture', 1))
        self.config['enabled'] = False
        self.assertFalse(yak.enabled(self.config, 'fixture', 1))

    @unittest.skipUnless(os.name == 'posix', 'POSIX permissions')
    def test_token_permissions_format_and_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'token'
            path.touch(mode=0o600)
            path.write_text(self.token + '\n')
            self.assertEqual(yak.read_token(path), self.token)
            link = path.with_suffix('.link')
            link.symlink_to(path)
            with self.assertRaises(OSError):
                yak.read_token(link)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                yak.read_token(path)
            path.chmod(0o600)
            path.write_text('invalid')
            with self.assertRaises(ValueError):
                yak.read_token(path)

    @patch('tools.e5_yak.subprocess.run')
    def test_private_payload_and_no_redirect(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b'200')
        with patch.object(self.watcher, 'current', return_value={'local-id'}), \
                patch.object(self.watcher, 'allowed', return_value=True), \
                patch.object(yak, 'read_token', return_value=self.token):
            self.watcher.update()
        args = run.call_args.args[0]
        self.assertNotIn(self.token, ' '.join(args))
        self.assertEqual(args[-1], 'https://push.yakteam.com/v1/notify')
        self.assertTrue(set(args).isdisjoint({'-k', '-L', '--insecure', '--location'}))
        payload = json.loads(run.call_args.kwargs['input'])
        self.assertRegex(payload.pop('call_id'), r'^[0-9a-f]{32}$')
        self.assertEqual(payload, dict(token=self.token, type='voip', caller_name='E5 来电',
                                       caller_uri='sip:anonymous@anonymous.invalid'))

    def exercise(self, snapshots, responses, allowed, updates=1):
        with patch.object(self.watcher, 'current', side_effect=snapshots), \
                patch.object(self.watcher, 'allowed', side_effect=allowed), \
                patch.object(yak, 'read_token', return_value=self.token), \
                patch.object(yak.time, 'sleep'), patch.object(yak, 'send', side_effect=responses) as send:
            for _ in range(updates):
                self.watcher.update()
            return send.call_args_list

    def test_deduplicate_across_stale_snapshot_and_allow_reuse_after_end(self):
        ring = {'a'}
        calls = self.exercise([ring, ring, None, ring, set(), ring, ring], [200, 200], [True, True], 5)
        self.assertEqual(len(calls), 2)
        self.assertNotEqual(calls[0], calls[1])

    def test_one_retry_with_same_id(self):
        for status in (0, 503):
            self.watcher.seen.clear()
            calls = self.exercise([{'a'}] * 4, [status, 200], [True, True], 2)
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0], calls[1])

    def test_no_retry_after_hangup_or_disable(self):
        ring = {'a'}
        self.assertEqual(len(self.exercise([ring, ring, set()], [503], [True])), 1)
        self.watcher.seen.clear()
        self.assertEqual(len(self.exercise([ring] * 3, [503], [True, False])), 1)

    def test_no_retry_after_token_rotation(self):
        with patch.object(self.watcher, 'current', return_value={'a'}), \
                patch.object(self.watcher, 'allowed', return_value=True), \
                patch.object(yak, 'read_token', side_effect=[self.token, secrets.token_hex(32)]), \
                patch.object(yak.time, 'sleep'), patch.object(yak, 'send', return_value=503) as send:
            self.watcher.update()
            send.assert_called_once()

    def test_wifi_fallback_keeps_event_id(self):
        self.source.return_value = '192.0.2.8'
        calls = self.exercise([{'a'}] * 4, [503, 200], [True] * 3)
        self.assertEqual(calls[0].args[:2], calls[1].args[:2])
        self.assertEqual(calls[0].args[2][:2], ['--interface', '192.0.2.8'])
        self.assertEqual(calls[1].args[2], [])

    @patch('tools.e5_yak.subprocess.check_output')
    def test_optional_dns_filters_fake_ip(self, query):
        yak.wifi_options('192.0.2.8', False)
        query.assert_not_called()
        query.return_value = b'{"Answer":[{"type":1,"data":"198.18.0.1"}]}'
        with self.assertRaises(ValueError):
            yak.wifi_options('192.0.2.8', True)
        query.return_value = b'{"Answer":[{"type":1,"data":"1.1.1.1"}]}'
        self.assertIn('push.yakteam.com:443:1.1.1.1', yak.wifi_options('192.0.2.8', True))

    def test_client_error_not_retried(self):
        with patch('sys.stderr') as log:
            self.assertEqual(len(self.exercise([{'a'}] * 3, [403], [True], 2)), 1)
            self.assertNotIn(self.token, str(log.mock_calls))
