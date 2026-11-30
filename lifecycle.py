#!/usr/bin/python3
"""One IPv4 IKEv2 connection; no application supervision or secret-bearing logs."""
import ipaddress
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import time

REQID = '42020'
TABLE = '220'
INTERFACE = 'vpn-vip'
DAEMON = '/usr/lib/ipsec/charon'
STOP = False


def run(*args, check=True, timeout=5):
    return sp.run(args, stdout=sp.PIPE, stderr=sp.DEVNULL, text=True,
                  check=check, timeout=timeout).stdout


def blocks(text):
    # iproute2 XFRM listings start each object at column zero.
    return re.split(r'\n(?=src )', text.strip()) if text.strip() else []


def addresses():
    return set(re.findall(r'inet (\S+)', run('ip', '-4', '-o', 'addr', 'show', 'dev', INTERFACE)))


def sas():
    return run('swanctl', '--list-sas', '--ike', 'vps-vpn', '--child', 'internet')


def ready():
    status = sas()
    if not re.search(r'^vps-vpn: .*ESTABLISHED, IKEv2', status, re.M):
        return False
    # Inspect only the required installed child, not another established SA.
    children = re.split(r'\n  (?=\S+: #)', status)[1:]
    for child in children:
        if not re.match(r'internet: #\d+, reqid ' + REQID + r', INSTALLED, TUNNEL', child):
            continue
        local = re.search(r'^    local  (\S+)\s*$', child, re.M)
        remote = re.search(r'^    remote (\S+)\s*$', child, re.M)
        if not local or not remote or remote[1] != '0.0.0.0/0':
            continue
        vip = ipaddress.IPv4Interface(local[1])
        if vip.network.prefixlen != 32 or f'{vip.ip}/32' not in addresses():
            continue
        policies = blocks(run('ip', 'xfrm', 'policy', 'list'))
        full = any(re.search(r'\breqid ' + REQID + r'\b', p) and
                   p.startswith(f'src {vip.ip}/32 dst 0.0.0.0/0') and
                   re.search(r'\bdir out\b', p) for p in policies)
        states = blocks(run('ip', 'xfrm', 'state', 'list', 'nokeys'))
        installed = sum(bool(re.search(r'\breqid ' + REQID + r'\b', s)) for s in states) >= 2
        routes = run('ip', '-4', 'route', 'show', 'table', TABLE, check=False)
        route = any(line.startswith('default ') and f'src {vip.ip}' in line for line in routes.splitlines())
        selected = run('ip', '-4', 'route', 'get', '192.0.2.1')
        if full and installed and route and f'src {vip.ip}' in selected:
            return True
    return False


def cleanup():
    # Only the reserved reqid/table and dedicated VIP interface addresses are owned.
    for policy in blocks(run('ip', 'xfrm', 'policy', 'list')):
        if re.search(r'\breqid ' + REQID + r'\b', policy):
            match = re.search(r'\bdir (in|out|fwd).*?\bindex (\d+)', policy, re.S)
            if match:
                run('ip', 'xfrm', 'policy', 'delete', 'index', match[2], 'dir', match[1])
    for state in blocks(run('ip', 'xfrm', 'state', 'list', 'nokeys')):
        if re.search(r'\breqid ' + REQID + r'\b', state):
            match = re.search(r'^src (\S+) dst (\S+).*?proto (\S+) spi (\S+)', state, re.S)
            if match:
                run('ip', 'xfrm', 'state', 'delete', 'src', match[1], 'dst', match[2],
                    'proto', match[3], 'spi', match[4])
    if run('ip', '-4', 'route', 'show', 'table', TABLE, check=False).strip():
        run('ip', '-4', 'route', 'flush', 'table', TABLE)
    for line in run('ip', '-4', 'rule', 'show').splitlines():
        if re.match(r'220:\s+from all lookup 220\s*$', line):
            run('ip', '-4', 'rule', 'del', 'priority', TABLE, 'table', TABLE)
    for addr in addresses():
        run('ip', '-4', 'addr', 'del', addr, 'dev', INTERFACE)


def pause(seconds):
    deadline = time.monotonic() + seconds
    while not STOP and time.monotonic() < deadline:
        time.sleep(.2)


def stop_daemon(proc):
    if proc is not None:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=3)
        except sp.TimeoutExpired:
            proc.kill()
            proc.wait()


def main():
    global STOP
    signal.signal(signal.SIGTERM, lambda *_: globals().__setitem__('STOP', True))
    signal.signal(signal.SIGINT, lambda *_: globals().__setitem__('STOP', True))
    # Refuse a collision rather than cleaning someone else's existing state.
    if (run('ip', '-4', 'route', 'show', 'table', TABLE, check=False).strip() or
        re.search(r'lookup 220\b', run('ip', '-4', 'rule', 'show')) or
        re.search(r'\breqid ' + REQID + r'\b', run('ip', 'xfrm', 'policy', 'list') +
                  run('ip', 'xfrm', 'state', 'list', 'nokeys'))):
        print('vpn: reserved network state already in use', flush=True)
        return 1
    # Docker runtime must disable IPv6 before attaching the consumer.
    if any(p.read_text().strip() != '1' for p in Path('/proc/sys/net/ipv6/conf').glob('*/disable_ipv6')):
        print('vpn: IPv6 must be disabled with namespace sysctls', flush=True)
        return 1
    if run('ip', 'link', 'show', 'dev', INTERFACE, check=False).strip():
        print('vpn: reserved VIP interface already in use', flush=True)
        return 1
    run('ip', 'link', 'add', INTERFACE, 'type', 'dummy')
    run('ip', 'link', 'set', INTERFACE, 'up')
    proc = None
    try:
        while not STOP:
            try:
                required = ['/run/vpn/profile.conf', '/run/vpn/auth.conf', '/etc/swanctl/x509ca/rootca.pem']
                if not all(Path(p).is_file() and Path(p).stat().st_size for p in required):
                    print('vpn: required runtime mount missing or empty; direct fallback', flush=True)
                    pause(3)
                    continue
                proc = sp.Popen([DAEMON], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
                for _ in range(25):
                    if STOP or proc.poll() is not None:
                        break
                    try:
                        run('swanctl', '--stats')
                        break
                    except (sp.SubprocessError, OSError):
                        pause(.2)
                if STOP:
                    break
                run('swanctl', '--load-all', '--noprompt')
                # Enforce the single-child ownership contract before initiation.
                config = run('swanctl', '--list-conns')
                if not re.search(r'^vps-vpn: IKEv2', config, re.M) or not re.search(r'^  internet: TUNNEL', config, re.M):
                    raise ValueError('ownership')
                attempt = sp.Popen(['swanctl', '--initiate', '--ike', 'vps-vpn', '--child', 'internet',
                                    '--timeout', '15'], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
                while not STOP and attempt.poll() is None and proc.poll() is None:
                    pause(.2)
                if attempt.poll() is None:
                    attempt.terminate()
                attempt.wait(timeout=3)
                if STOP:
                    break
                if not ready():
                    if attempt.returncode == 0:
                        print('vpn: installed child does not meet full-tunnel contract', flush=True)
                    raise ValueError('tunnel')
                print('vpn: full-tunnel ready', flush=True)
                while not STOP and proc.poll() is None and ready():
                    pause(1)
                print('vpn: tunnel or daemon unavailable; restoring direct fallback', flush=True)
            except (sp.SubprocessError, OSError, ValueError):
                print('vpn: configuration, authentication or tunnel check failed; direct fallback', flush=True)
            finally:
                stop_daemon(proc)
                proc = None
                cleanup()
            pause(3)
    finally:
        stop_daemon(proc)
        cleanup()
        run('ip', 'link', 'del', INTERFACE)
        print('vpn: stopped; owned network state removed', flush=True)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(0 if ready() else 1) if '--health' in sys.argv else sys.exit(main())
    except (sp.SubprocessError, OSError, ValueError):
        # Do not print exception text: external configuration may contain secrets.
        if '--health' not in sys.argv:
            print('vpn: lifecycle network operation failed', flush=True)
        sys.exit(1)
