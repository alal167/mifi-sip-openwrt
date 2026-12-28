#!/usr/bin/python3
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import signal
import shutil
import subprocess
import sys
import time
from pathlib import Path

WORK = Path('/tmp/e5-sip-mode')
PROFILE = WORK / 'selected.conf'
BASE = WORK / 'portable.json'
LEASE = WORK / 'lease.json'
CONFIG = Path('/etc/e5-sip/config.json')
OWNED = WORK / 'managed'
SERVICE = '/etc/init.d/e5-sip-gateway'
RESULT = WORK / 'result'


def run(*args, check=True):
    return subprocess.run(args, check=check, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, timeout=32).stdout.strip()


def wait(predicate, seconds=12):
    until = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= until:
            raise TimeoutError()
        time.sleep(.5)


def source():
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        fields = line.split()
        if fields[4] == str(CONFIG):
            if ' - tmpfs ' in line and CONFIG.samefile(WORK / 'home.json'):
                return WORK
            raise RuntimeError('foreign mount')
    return None


def gateway():
    return json.loads(run('ubus', 'call', 'e5-sip', 'status'))


def idle():
    state = gateway()
    audio = json.loads(Path('/run/e5-voice-audio/status.json').read_text())
    return (state.get('running') is True and state.get('voice_ready') is True
            and state['bridge'] is None and state['calls'] == [] and state['internal_calls'] == []
            and audio.get('observer_ready') is True and audio.get('calls') == [] and audio.get('active') is False
            and abs(time.time() - audio['updated']) < 15)


def stop_client(directory, name, program):
    pidfile = directory / (name + '.pid')
    if not pidfile.exists():
        return
    pid = int(pidfile.read_text())
    proc = Path('/proc') / str(pid) / 'cmdline'
    if pid > 1 and proc.exists():
        args = proc.read_bytes().split(b'\0')
        if os.fsencode(pidfile) in args and os.path.basename(args[0]) == program.encode():
            os.kill(pid, signal.SIGTERM)
            wait(lambda: not proc.exists() or not proc.read_bytes(), 5)
    pidfile.unlink(missing_ok=True)


def clear_rules(address):
    rules = run('nft', '-a', 'list', 'chain', 'inet', 'fw4', 'input')
    for line in rules.splitlines():
        match = re.search(r'comment "E5-screen-(?:SIP|SIP-TCP)-home" # handle (\d+)$', line)
        if match and '"wlan0"' in line:
            run('nft', 'delete', 'rule', 'inet', 'fw4', 'input', 'handle', match[1])
    if address:
        run('ip', 'rule', 'del', 'pref', '1010', 'from', address, 'lookup', '509', check=False)
    if LEASE.exists():
        lease = json.loads(LEASE.read_text())
        for prefix in ('default', lease['network']):
            run('ip', 'route', 'del', prefix, 'table', '509', 'dev', 'wlan0', check=False)


def wireless(action):
    run('ubus', 'call', 'network.wireless', action, '{"device":"radio0"}')


def portable():
    directory = source()
    address = json.loads(CONFIG.read_text())['advertise_ip'] if directory else None
    if directory:
        run('umount', CONFIG)
    PROFILE.unlink(missing_ok=True)
    (WORK / 'home.json').unlink(missing_ok=True)
    directory = directory or WORK
    stop_client(directory, 'dhcp', 'udhcpc')
    stop_client(directory, 'sta', 'wpa_supplicant')
    if not address and LEASE.exists():
        address = json.loads(LEASE.read_text())['ip']
    clear_rules(address)
    LEASE.unlink(missing_ok=True)
    if OWNED.exists() and 'type managed' in run('iw', 'dev', 'wlan0', 'info', check=False):
        run('iw', 'dev', 'wlan0', 'del')
    OWNED.unlink(missing_ok=True)
    wireless('up')
    wait(lambda: 'type AP' in run('iw', 'dev', 'wlan0', 'info', check=False), 20)


def lease_values(env, hotspot):
    host = ipaddress.IPv4Interface(env['ip'] + '/' + env['subnet'])
    network = host.network
    router = ipaddress.IPv4Address(env['router'].split()[0])
    private = any(network.subnet_of(ipaddress.IPv4Network(block)) for block in
                  ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
    if not private or network.prefixlen < 16 or network.overlaps(ipaddress.IPv4Network(hotspot, strict=False)):
        raise ValueError('unsafe subnet')
    reserved = (network.network_address, network.broadcast_address, host.ip)
    if router not in network or router in reserved or host.ip in reserved[:2]:
        raise ValueError('invalid router')
    return dict(ip=str(host.ip), cidr=str(host), network=str(network), router=str(router))


def dhcp(event):
    if os.getenv('interface') != 'wlan0' or not OWNED.exists():
        raise ValueError('interface')
    previous = json.loads(LEASE.read_text()) if LEASE.exists() else None
    if event == 'deconfig':
        if previous:
            run('ip', 'addr', 'del', previous['cidr'], 'dev', 'wlan0', check=False)
        return
    lease = lease_values(os.environ, json.loads(BASE.read_text())['cidr'])
    if previous and lease != previous:
        RESULT.write_text('地址变更，请切回热点后重新连接')
        run('ip', 'addr', 'del', previous['cidr'], 'dev', 'wlan0', check=False)
        return
    lifetime = str(int(os.environ['lease']))
    if not 1 <= int(lifetime) <= 4294967295:
        raise ValueError('invalid lifetime')
    if not previous:
        LEASE.write_text(json.dumps(lease))
    run('ip', 'addr', 'replace', lease['cidr'], 'dev', 'wlan0', 'valid_lft', lifetime, 'preferred_lft', lifetime)
    run('ip', 'route', 'replace', lease['network'], 'dev', 'wlan0', 'src', lease['ip'], 'table', '509')
    run('ip', 'route', 'replace', 'default', 'via', lease['router'], 'dev', 'wlan0', 'table', '509')


def profile(payload):
    ssid = payload['ssid'].encode('utf-8')
    password = payload['password'].encode('utf-8')
    if not 1 <= len(ssid) <= 32 or b'\x00' in ssid or not re.fullmatch(rb'[ -~]{8,63}', password):
        raise ValueError('invalid credentials')
    key = hashlib.pbkdf2_hmac('sha1', password, ssid, 4096, 32).hex()
    return 'network={\n ssid=%s\n key_mgmt=WPA-PSK\n proto=RSN\n psk=%s\n}\n' % (ssid.hex(), key)


def home():
    LEASE.unlink(missing_ok=True)
    wireless('down')
    wait(lambda: not Path('/sys/class/net/wlan0').exists())
    run('iw', 'phy', 'phy0', 'interface', 'add', 'wlan0', 'type', 'managed')
    OWNED.touch()
    run('ip', 'link', 'set', 'wlan0', 'up')
    run('wpa_supplicant', '-B', '-P', WORK / 'sta.pid', '-i', 'wlan0', '-D', 'nl80211', '-c', PROFILE)
    wait(lambda: 'Connected to ' in run('iw', 'dev', 'wlan0', 'link'), 22)
    run('udhcpc', '-i', 'wlan0', '-n', '-t', '4', '-T', '2', '-s', __file__, '-p', WORK / 'dhcp.pid')
    lease = json.loads(LEASE.read_text())
    if lease['cidr'] not in run('ip', '-4', 'addr', 'show', 'wlan0'):
        raise RuntimeError('lease')
    address = lease['ip']
    subnet = lease['network']
    config = json.loads(CONFIG.read_text())
    config.update(listen=address + ':5060', advertise_ip=address)
    overlay = WORK / 'home.json'
    overlay.write_text(json.dumps(config))
    run('ip', 'rule', 'add', 'pref', '1010', 'from', address, 'lookup', '509')
    for name, ports in [('SIP', 'udp dport { 5060, 18000-18100 }'), ('SIP-TCP', 'tcp dport 5060')]:
        run('nft', f'insert rule inet fw4 input iifname "wlan0" ip saddr {subnet} ip daddr {address} {ports} counter accept comment "E5-screen-{name}-home"')
    run('mount', '-o', 'bind', overlay, CONFIG)
    return address


def start(address):
    run(SERVICE, 'start')
    def ready():
        try:
            state = gateway()
        except (subprocess.CalledProcessError, ValueError):
            return False
        return state.get('running') and state.get('listen') == address + ':5060'
    wait(ready, 15)


def check_portable():
    if any(not shutil.which(tool) for tool in ('iw', 'ip', 'nft', 'wpa_supplicant', 'udhcpc', 'mount', 'umount')):
        raise RuntimeError('missing tools')
    if 'type AP' not in run('iw', 'dev', 'wlan0', 'info') or OWNED.exists() or LEASE.exists():
        raise RuntimeError('not an access point')
    if not any(line.split()[4] == '/tmp' and ' - tmpfs ' in line
               for line in Path('/proc/self/mountinfo').read_text().splitlines()):
        raise RuntimeError('volatile storage required')
    if run('ip', 'rule', 'show', 'pref', '1010') or run('ip', 'route', 'show', 'table', '509', check=False):
        raise RuntimeError('route conflict')
    run('nft', 'list', 'chain', 'inet', 'fw4', 'input')
    listen = json.loads(CONFIG.read_text())['listen']
    for cidr in re.findall(r'\binet ([0-9.]+/\d+)', run('ip', '-4', 'addr', 'show')):
        host = ipaddress.IPv4Interface(cidr)
        if str(host.ip) + ':5060' == listen and not host.ip.is_loopback:
            return dict(cidr=cidr, ip=str(host.ip))
    raise RuntimeError('unsupported hotspot listener')


def switch(target, selected):
    if not idle():
        return '请先结束通话或等待音频就绪'
    directory = source()
    if target not in ('portable', 'home') or (target == 'home') == bool(directory):
        return '模式未变化'
    if not directory:
        BASE.write_text(json.dumps(check_portable()))
    hotspot = json.loads(BASE.read_text())['ip']
    if not idle():
        return '通话状态变化，已取消'
    run(SERVICE, 'stop')
    try:
        wait(lambda: '/usr/sbin/e5-sip-gateway serve' not in run('ps', 'w'), 28)
        if directory:
            portable()
        if target == 'home':
            PROFILE.write_text(selected)
            address = home()
            start(address)
            return '已连接，请检查手机注册'
        start(hotspot)
        return '热点已恢复，请连接 E5'
    except Exception as error:
        run('logger', '-t', 'sip-mode', 'rollback:' + type(error).__name__ + ':' + str(getattr(error, 'cmd', ['guard'])[0]), check=False)
        run(SERVICE, 'stop', check=False)
        try:
            portable()
        finally:
            start(hotspot)
        return '连接失败，已恢复热点。检查密码和网段'


def main(action):
    os.umask(0o077)
    WORK.mkdir(mode=0o700, exist_ok=True)
    if WORK.is_symlink() or WORK.stat().st_uid or WORK.stat().st_mode & 0o077:
        raise RuntimeError('unsafe directory')
    with (WORK / 'lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'switching': True}
        if action == 'status':
            linked = bool(source())
            return {'switching': False, 'home': linked,
                    'message': RESULT.read_text() if RESULT.exists() else ''}
        if action not in ('home', 'portable'):
            return {'ok': False}
        selected = profile(json.load(sys.stdin)) if action == 'home' else ''
        worker = subprocess.Popen([sys.executable, __file__, 'worker', action, str(lock.fileno())],
                                  pass_fds=(lock.fileno(),), start_new_session=True, stdin=subprocess.PIPE,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        worker.stdin.write(selected.encode())
        worker.stdin.close()
        return {'ok': True}


if __name__ == '__main__':
    if sys.argv[1] in ('bound', 'renew', 'deconfig'):
        os.umask(0o077)
        dhcp(sys.argv[1])
    elif sys.argv[1] == 'worker':
        os.set_inheritable(int(sys.argv[3]), False)
        try:
            RESULT.write_text(switch(sys.argv[2], sys.stdin.read()))
        except Exception as error:
            run('logger', '-t', 'sip-mode', type(error).__name__ + ':' + str(getattr(error, 'cmd', ['guard'])[0]), check=False)
            RESULT.write_text('状态未确认，请重启 E5 恢复热点')
    elif sys.argv[1] == 'home':
        try:
            sys.exit(0 if main('home').get('ok') else 1)
        except (ValueError, KeyError, TypeError, AttributeError):
            sys.exit(2)
    else:
        print(json.dumps(main(sys.argv[1])))
