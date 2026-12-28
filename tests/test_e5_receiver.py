import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from tools.e5_receiver import MUTE, Receiver, mixer, session


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.status = dict(running=True, voice_ready=True, updated=self.now.isoformat(),
                           bridge=dict(active=True, account='fixture', sim=1, cell_id='a'),
                           calls=[dict(id='a', sim=1, state='active')])
        self.native = dict(active=True, observer_ready=True, route='receiver', card=1,
                           updated=self.now.timestamp(), calls=[dict(id='a', card=1, state='active')])
        self.config = dict(enabled=True, accounts=[dict(enabled=True, username='fixture', sim=1)])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.marker = Path(temp.name) / 'owned'
        self.values = {'Earpiece Function': 'on', MUTE: 'off'}
        self.writes = []
        self.receiver = Receiver(self.marker, self.control, self.observe)

    def observe(self):
        return session(self.status, self.native, self.config, self.now)

    def control(self, name, value=None):
        if value:
            self.writes.append((name, value))
            self.values[name] = value
        return self.values[name]

    def test_only_matching_active_receiver(self):
        self.assertEqual(self.observe(), ('a', 1, 'fixture'))
        for obj, key, invalid in [
                (self.status, 'backend', 'mu300'), (self.status, 'backend', 'pro'),
                (self.status, 'running', False), (self.status, 'updated', '2000-01-01T00:00:00Z'),
                (self.status['bridge'], 'active', False), (self.status['bridge'], 'sim', 0),
                (self.status, 'calls', self.status['calls'] * 2), (self.native, 'calls', []),
                (self.native, 'route', 'speaker'), (self.native, 'updated', 0),
                (self.native['calls'][0], 'id', 'b'), (self.native['calls'][0], 'card', 0),
                (self.native['calls'][0], 'state', 'dialing'), (self.config, 'enabled', False),
                (self.config['accounts'][0], 'enabled', False)]:
            with self.subTest(key=key, value=invalid), patch.dict(obj, {key: invalid}):
                self.assertIsNone(self.observe())

    def test_mute_once_and_release_on_route_change(self):
        self.receiver.update()
        self.receiver.update()
        self.native['route'] = 'speaker'
        self.receiver.update()
        self.receiver.restore()
        self.assertEqual(self.writes, [(MUTE, 'on'), (MUTE, 'off')])
        self.assertFalse(self.marker.exists())

    def test_existing_mute_is_not_owned(self):
        self.values[MUTE] = 'on'
        self.receiver.update()
        self.receiver.restore()
        self.assertFalse(self.writes)

    def test_call_ends_during_mixer_reads(self):
        self.receiver.observe = Mock(side_effect=[self.observe(), None])
        self.receiver.update()
        self.assertFalse(self.writes)

    def test_recover_after_failed_readback_and_restart(self):
        def fail_after_write(name, value=None):
            result = self.control(name, value)
            if value:
                raise RuntimeError('readback failed')
            return result

        self.receiver.control = fail_after_write
        with self.assertRaises(RuntimeError):
            self.receiver.update()
        self.assertTrue(self.marker.exists())
        Receiver(self.marker, self.control, self.observe).restore()
        self.assertEqual(self.values[MUTE], 'off')
        self.assertFalse(self.marker.exists())

    @patch('tools.e5_receiver.subprocess.check_output')
    def test_require_single_matching_readback(self, output):
        output.return_value = '  : values=on\n'
        self.assertEqual(mixer(MUTE, 'on'), 'on')
        for text in ('', ': values=off', ': values=on,off'):
            output.return_value = text
            with self.assertRaises(RuntimeError):
                mixer(MUTE, 'on')
