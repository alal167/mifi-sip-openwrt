"""Optional E5 receiver mute helper. Not installed by the gateway package."""

import json
import re
import signal
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path


RUNTIME = Path('/run/e5-sip')
MUTE = 'Earpiece Mute'


def mixer(name, value=None):
    args = ['/usr/bin/amixer', '-c', '0', 'cset' if value else 'cget', 'name=' + name]
    if value:
        args.append(value)
    output = subprocess.check_output(args, text=True, timeout=2, stderr=subprocess.DEVNULL)
    match = re.search(r'^\s*: values=(on|off)\s*$', output, re.MULTILINE)
    if not match or (value and match[1] != value):
        raise RuntimeError('E5 receiver readback failed')
    return match[1]


def session(status, native, config, now):
    bridge = status.get('bridge') or {}
    if (status.get('backend') or status.get('running') is not True
            or status.get('voice_ready') is not True or bridge.get('active') is not True):
        return None
    updated = datetime.fromisoformat(status['updated'].replace('Z', '+00:00'))
    if not -5 < (now - updated).total_seconds() < 90:
        return None
    slot, call_id = bridge.get('sim'), bridge.get('cell_id')
    if type(slot) is not int or slot not in (0, 1) or not call_id:
        return None
    if (not -5 <= now.timestamp() - native['updated'] <= 15
            or native.get('active') is not True or native.get('route') != 'receiver'
            or native.get('card') != slot or native.get('observer_ready') is not True):
        return None
    for snapshot, key in ((status, 'sim'), (native, 'card')):
        calls = snapshot['calls']
        if len(calls) != 1:
            return None
        call = calls[0]
        if call.get('state') != 'active' or call.get('id') != call_id or call.get(key) != slot:
            return None
    if config.get('enabled') is True and bridge.get('account') and any(
            account.get('enabled') is True and account.get('username') == bridge['account']
            and account.get('sim') == slot for account in config['accounts']):
        return call_id, slot, bridge['account']
    return None


def current_session():
    try:
        status = json.loads((RUNTIME / 'status.json').read_bytes())
        if not (status.get('bridge') or {}).get('active'):
            return None
        native = json.loads(Path('/run/e5-voice-audio/status.json').read_bytes())
        config = json.loads(Path('/etc/e5-sip/config.json').read_bytes())
        return session(status, native, config, datetime.now(timezone.utc))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


class Receiver:
    def __init__(self, marker, control, observe):
        self.marker = marker
        self.control = control
        self.observe = observe
        self.owner = None

    def restore(self):
        if self.marker.exists():
            if self.control(MUTE) == 'on':
                self.control(MUTE, 'off')
            self.marker.unlink()
        self.owner = None

    def update(self):
        current = self.observe()
        if self.owner and current != self.owner:
            self.restore()
            return
        if current and not self.owner and self.control('Earpiece Function') == 'on':
            if self.control(MUTE) == 'off' and self.observe() == current:
                self.marker.touch(mode=0o600, exist_ok=False)
                self.control(MUTE, 'on')
                self.owner = current


def main():
    import fcntl

    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    with (RUNTIME / 'receiver.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        receiver = Receiver(RUNTIME / 'receiver-owned', mixer, current_session)
        receiver.restore()
        try:
            while not stop.is_set():
                receiver.update()
                stop.wait(0.35)
        finally:
            receiver.restore()


if __name__ == '__main__':
    main()
