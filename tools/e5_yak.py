"""Optional Yak notification helper for the E5 published voice snapshot."""

import argparse
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import time
from pathlib import Path


VOICE = Path('/run/e5-voice-audio/status.json')
CONFIG = Path('/etc/e5-sip/config.json')
TOKEN = Path('/etc/e5-sip/yak.token')
URL = 'https://push.yakteam.com/v1/notify'


def read_token(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError('unsafe token file')
        raw = handle.read(67)
    if not re.fullmatch(rb'[0-9a-f]{64}(?:\r?\n)?', raw):
        raise ValueError('invalid token')
    return raw.strip().decode('ascii')


def ringing(snapshot, now, slot):
    if snapshot.get('observer_ready') is not True or not -5 <= now - snapshot['updated'] <= 15:
        return None
    return {call['id'] for call in snapshot['calls']
            if isinstance(call.get('id'), str) and call['id']
            and type(call.get('card')) is int and call['card'] == slot
            and call.get('direction') == 'incoming' and call.get('state') == 'ringing-in'}


def enabled(config, username, slot):
    return config.get('enabled') is True and any(
        account.get('username') == username and account.get('enabled') is True
        and account.get('incoming') is True and type(account.get('sim')) is int
        and account['sim'] == slot for account in config['accounts'])


def send(token, call_id):
    body = json.dumps(dict(token=token, type='voip', call_id=call_id,
                           caller_uri='sip:anonymous@anonymous.invalid', caller_name='E5 来电')).encode()
    try:
        result = subprocess.run(['curl', '-q', '-s', '--connect-timeout', '4', '--max-time', '6',
                                 '-H', 'Content-Type: application/json', '--data-binary', '@-',
                                 '-o', '/dev/null', '-w', '%{http_code}', URL],
                                input=body, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8)
    except subprocess.TimeoutExpired:
        return 0
    if result.returncode or not re.fullmatch(rb'[0-9]{3}', result.stdout):
        return 0
    return int(result.stdout)


class Watcher:
    def __init__(self, username, slot):
        self.username = username
        self.slot = slot
        self.seen = set()

    def current(self):
        return ringing(json.loads(VOICE.read_bytes()), time.time(), self.slot)

    def allowed(self):
        return enabled(json.loads(CONFIG.read_bytes()), self.username, self.slot)

    def update(self):
        current = self.current()
        if current is None:
            return
        self.seen.intersection_update(current)
        for key in current - self.seen:
            if not self.allowed():
                return
            token = read_token(TOKEN)
            if key not in (self.current() or set()):
                continue
            self.seen.add(key)
            call_id = secrets.token_hex(16)
            status = send(token, call_id)
            if not status or 500 <= status < 600:
                time.sleep(0.6)
                if key not in (self.current() or set()) or not self.allowed() or read_token(TOKEN) != token:
                    continue
                status = send(token, call_id)
            if not 200 <= status < 300:
                print('Yak notification failed:', status or 'transport', file=sys.stderr)


def main():
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--account', required=True)
    parser.add_argument('--slot', type=int, choices=(0, 1), required=True)
    args = parser.parse_args()
    watcher = Watcher(args.account, args.slot)
    with Path('/run/e5-sip/yak.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        read_token(TOKEN)
        while True:
            try:
                watcher.update()
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                print('Yak input or transport unavailable', file=sys.stderr)
                time.sleep(2)
            time.sleep(0.35)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError):
        sys.exit('Check gateway runtime directory, single instance lock and private token file')
