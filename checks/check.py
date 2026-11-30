#!/usr/bin/env python3
"""Disposable local IKEv2 contract check. Never uses the provider endpoint."""
import os
import json
from pathlib import Path
import subprocess as sp
import tempfile
import time
import sys

ROOT = Path(__file__).resolve().parents[1]
PREFIX = f'ikev2-check-{os.getpid()}'
NET = PREFIX + '-net'
VPN = PREFIX + '-vpn'
PEER = PREFIX + '-peer'
DEST = PREFIX + '-dest'
APP = PREFIX + '-app'
IP = '198.18.20.'
COMPOSE = '--compose' in sys.argv


def cmd(*args, check=True, timeout=90, env=None):
    result = sp.run(args, stdout=sp.PIPE, stderr=sp.PIPE, text=True, timeout=timeout, env=env)
    if check and result.returncode:
        # No command/stdout dump: commands may manipulate fixture-only secrets.
        raise RuntimeError(f'{args[0]} failed (exit {result.returncode})')
    return result.stdout.strip()


def docker(*args, **kwargs):
    return cmd('docker', *args, **kwargs)


def execute(name, script):
    return docker('exec', name, 'sh', '-c', script)


def wait_for(predicate, seconds=45):
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        try:
            if predicate():
                return round(time.monotonic() - start, 1)
        except RuntimeError:
            pass
        time.sleep(.5)
    raise AssertionError('condition timed out')


def healthy():
    return docker('inspect', '-f', '{{.State.Health.Status}}', VPN) == 'healthy'


def source():
    return execute(APP, 'wget -q -T 2 -O - http://controlled.test/')


def expect_source(last):
    return source() == IP + last


def main():
    docker('build', '-t', 'ikev2-vpn:lifecycle', str(ROOT), timeout=240)
    docker('build', '-t', 'ikev2-vpn:fixture', '-f', str(ROOT / 'checks/Dockerfile'), str(ROOT / 'checks'), timeout=240)
    docker('pull', 'busybox:1.37', timeout=120)
    with tempfile.TemporaryDirectory(prefix='ikev2-fixture-') as temp:
        p = Path(temp)
        os.chmod(p, 0o700)
        # Only test certificates; never included in either image's build context.
        for name in ('ca', 'other'):
            cmd('openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(p / f'{name}.key'),
                '-out', str(p / f'{name}.pem'), '-days', '1', '-subj', f'/CN=Disposable {name}')
        cmd('openssl', 'req', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(p / 'peer.key'),
            '-out', str(p / 'peer.csr'), '-subj', '/CN=fixture.test')
        (p / 'ext').write_text('subjectAltName=DNS:fixture.test\nextendedKeyUsage=serverAuth\n')
        cmd('openssl', 'x509', '-req', '-in', str(p / 'peer.csr'), '-CA', str(p / 'ca.pem'),
            '-CAkey', str(p / 'ca.key'), '-CAcreateserial', '-out', str(p / 'peer.pem'),
            '-days', '1', '-extfile', str(p / 'ext'))
        auth = '''connections {
    vps-vpn {
        local {
            auth = eap-mschapv2
            id = fixture-user
            eap_id = fixture-user
        }
    }
}
secrets {
    eap-test {
        id = fixture-user
        secret = fixture-password
    }
}
'''
        profile = (ROOT / 'config/profile.conf.example').read_text().replace('218.255.191.74', IP + '30')
        profile = profile.replace('id = ' + IP + '30', 'id = @fixture.test')
        (p / 'profile.conf').write_text(profile)
        (p / 'auth.conf').write_text(auth)
        (p / 'rootca.pem').write_bytes((p / 'ca.pem').read_bytes())
        (p / 'resolv.conf').write_text(f'nameserver {IP}10\noptions timeout:1 attempts:1\n')
        server = '''connections {
    fixture {
        version = 2
        local_addrs = 198.18.20.30
        pools = fixture
        local {
            auth = pubkey
            id = @fixture.test
            certs = peer.pem
        }
        remote {
            auth = eap-mschapv2
            eap_id = fixture-user
        }
        children {
            internet {
                local_ts = 0.0.0.0/0
                remote_ts = dynamic
            }
        }
    }
}
pools {
    fixture {
        addrs = 10.20.0.1
    }
}
secrets {
    private-test {
        file = peer.key
    }
    eap-test {
        id = fixture-user
        secret = fixture-password
    }
}
'''
        (p / 'server.conf').write_text(server)
        (p / 'destination.py').write_text('''from http.server import BaseHTTPRequestHandler, HTTPServer
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.client_address[0].encode())
    def log_message(self, *args): pass
HTTPServer(('0.0.0.0', 80), Handler).serve_forever()
''')
        compose_env = {**os.environ, 'VPN_IMAGE': 'ikev2-vpn:lifecycle',
                       'APP_IMAGE': 'busybox:1.37', 'VPN_RUNTIME_DIR': str(p)}
        (p / 'compose.fixture.yaml').write_text(f'''services:
  vpn:
    container_name: {VPN}
    networks:
      default:
        ipv4_address: {IP}20
  app:
    container_name: {APP}
    command: [sleep, "600"]
    volumes:
      - {p}/resolv.conf:/etc/resolv.conf:ro
networks:
  default:
    external: true
    name: {NET}
''')
        def compose(*args, check=True):
            return docker('compose', '--env-file', '/dev/null', '-p', PREFIX,
                          '-f', str(ROOT / 'compose.yaml'), '-f', str(p / 'compose.fixture.yaml'),
                          *args, env=compose_env, check=check)
        if COMPOSE:
            config = json.loads(compose('config', '--format', 'json'))
            app = config['services']['app']
            assert app['network_mode'] == 'service:vpn'
            assert app['depends_on']['vpn']['condition'] == 'service_started'
            assert not app.get('cap_add') and not app.get('networks') and not app.get('ports') and not app.get('dns')
            assert all(v['read_only'] for v in config['services']['vpn']['volumes'])
            for required in ('VPN_IMAGE', 'APP_IMAGE', 'VPN_RUNTIME_DIR'):
                env = dict(compose_env)
                env.pop(required)
                result = sp.run(['docker', 'compose', '--env-file', '/dev/null', '-f', str(ROOT / 'compose.yaml'), 'config'],
                                env=env, stdout=sp.PIPE, stderr=sp.PIPE, text=True)
                assert result.returncode != 0 and required in result.stderr
            print('PASS Compose config, required inputs and consumer privilege/network boundary', flush=True)
        try:
            docker('network', 'create', '--internal', '--subnet', IP + '0/24', NET)
            docker('run', '-d', '--no-healthcheck', '--name', DEST, '--network', NET, '--ip', IP + '10',
                   '-v', f'{p}/destination.py:/destination.py:ro', 'ikev2-vpn:fixture', 'sh', '-c',
                   'dnsmasq --user=root --address=/controlled.test/198.18.20.10; exec python3 /destination.py')
            def start_vpn(missing=False):
                if COMPOSE and not missing:
                    compose('up', '-d', '--pull', 'never')
                    return
                mounts = [] if missing else ['-v', f'{p}/profile.conf:/run/vpn/profile.conf:ro',
                         '-v', f'{p}/auth.conf:/run/vpn/auth.conf:ro',
                         '-v', f'{p}/rootca.pem:/etc/swanctl/x509ca/rootca.pem:ro']
                docker('run', '-d', '--name', VPN, '--network', NET, '--ip', IP + '20',
                       '--cap-add', 'NET_ADMIN', '--sysctl', 'net.ipv6.conf.all.disable_ipv6=1',
                       '--sysctl', 'net.ipv6.conf.default.disable_ipv6=1', *mounts, 'ikev2-vpn:lifecycle')
                docker('run', '-d', '--name', APP, '--network', 'container:' + VPN,
                       '-v', f'{p}/resolv.conf:/etc/resolv.conf:ro', 'busybox:1.37', 'sleep', '600')
            def remove_vpn():
                if COMPOSE:
                    compose('down')
                docker('rm', '-f', APP, VPN, check=False)
            def start_peer():
                docker('run', '-d', '--no-healthcheck', '--name', PEER, '--network', NET, '--ip', IP + '30',
                       '--cap-add', 'NET_ADMIN', '--sysctl', 'net.ipv4.ip_forward=1',
                       '-v', f'{p}/server.conf:/etc/swanctl/swanctl.conf:ro',
                       '-v', f'{p}/peer.pem:/etc/swanctl/x509/peer.pem:ro',
                       '-v', f'{p}/peer.key:/etc/swanctl/private/peer.key:ro',
                       '-v', f'{p}/ca.pem:/etc/swanctl/x509ca/ca.pem:ro',
                       'ikev2-vpn:fixture', 'sh', '-c',
                       'iptables -t nat -A POSTROUTING -s 10.20.0.1/32 -j SNAT --to-source 198.18.20.30; '
                       '/usr/lib/ipsec/charon >/dev/null 2>&1 & '
                       'sleep 1; swanctl --load-all >/dev/null 2>&1; wait')
            start_vpn(missing=True)
            wait_for(lambda: expect_source('20'))
            assert not healthy()
            print('PASS missing mounts: unhealthy, consumer DNS/direct egress works', flush=True)
            remove_vpn()
            start_vpn()
            wait_for(lambda: expect_source('20'))
            assert not healthy()
            print('PASS initially unavailable peer: direct egress and DNS', flush=True)
            if COMPOSE:
                assert docker('inspect', '-f', '{{.State.Running}}', APP) == 'true'
                assert docker('inspect', '-f', '{{.HostConfig.NetworkMode}}', APP) == 'container:' + docker('inspect', '-f', '{{.Id}}', VPN)
                print('PASS service_started: Compose consumer runs before tunnel readiness in shared namespace', flush=True)
            start_peer()
            elapsed = wait_for(healthy)
            wait_for(lambda: expect_source('30'))
            print(f'PASS full tunnel: consumer source={IP}30; ready in {elapsed}s', flush=True)
            print(execute(VPN, "swanctl --list-sas | sed '/local .*@/d; /remote .*@/d'; ip -4 route show table 220; ip -4 rule show"), flush=True)
            def capture(name, expression):
                proc = sp.Popen(['docker', 'exec', name, 'timeout', '8', 'tcpdump', '-nn', '-l',
                                 '-i', 'eth0', '-c', '2', expression], stdout=sp.PIPE, stderr=sp.DEVNULL, text=True)
                time.sleep(.5)
                source()
                output, _ = proc.communicate(timeout=12)
                assert proc.returncode == 0 and output.strip(), 'packet capture'
                print(output.strip(), flush=True)
            capture(PEER, 'ip proto 50 or (udp port 4500 and udp[8:4] != 0)')
            capture(DEST, 'udp port 53 and host 198.18.20.30')
            for cycle in range(2):
                docker('rm', '-f', PEER)
                elapsed = wait_for(lambda: not healthy() and expect_source('20'), 60)
                print(f'PASS peer loss {cycle + 1}: DNS/direct fallback in {elapsed}s', flush=True)
                capture(DEST, 'udp port 53 and host 198.18.20.20')
                start_peer()
                elapsed = wait_for(lambda: healthy() and expect_source('30'), 60)
                print(f'PASS recovery {cycle + 1}: DNS/VPN in {elapsed}s', flush=True)
                assert execute(VPN, "ip xfrm state list nokeys | grep -c 'reqid 42020'") == '2'
                assert execute(VPN, "ip xfrm policy | grep -c 'reqid 42020'") == '3'
                assert execute(VPN, "ip -4 addr show dev vpn-vip | grep -c '10.20.0.1/32'") == '1'
            execute(VPN, 'kill -KILL $(cat /run/charon.pid)')
            elapsed = wait_for(lambda: not healthy() and expect_source('20'))
            print(f'PASS abrupt daemon death: direct fallback in {elapsed}s', flush=True)
            wait_for(lambda: healthy() and expect_source('30'))
            for label in ('wrong-password', 'wrong-identity', 'untrusted-ca', 'private-only'):
                remove_vpn()
                (p / 'auth.conf').write_text(auth.replace('fixture-password', 'wrong-password') if label == 'wrong-password' else auth)
                (p / 'profile.conf').write_text(profile.replace('@fixture.test', '@wrong.test') if label == 'wrong-identity' else profile)
                (p / 'rootca.pem').write_bytes((p / ('other.pem' if label == 'untrusted-ca' else 'ca.pem')).read_bytes())
                if label == 'private-only':
                    docker('rm', '-f', PEER)
                    (p / 'server.conf').write_text(server.replace('local_ts = 0.0.0.0/0', 'local_ts = 10.50.0.0/24'))
                    start_peer()
                start_vpn()
                time.sleep(8)
                assert not healthy(), label
                wait_for(lambda: expect_source('20'))
                logs = docker('logs', VPN)
                assert 'fixture-password' not in logs and 'fixture-user' not in logs
                if label == 'private-only':
                    assert 'installed child does not meet full-tunnel contract' in logs
                print(f'PASS {label}: unhealthy, sanitized logs, consumer DNS/direct path', flush=True)
            remove_vpn()
            docker('rm', '-f', PEER)
            (p / 'server.conf').write_text(server)
            (p / 'auth.conf').write_text(auth)
            start_peer()
            start_vpn()
            wait_for(lambda: healthy() and expect_source('30'))
            if COMPOSE:
                previous = docker('inspect', '-f', '{{.Id}}', VPN)
                compose('stop', 'app')
                compose('up', '-d', '--pull', 'never', '--no-deps', '--force-recreate', 'vpn')
                replacement = docker('inspect', '-f', '{{.Id}}', VPN)
                assert replacement != previous
                compose('up', '-d', '--pull', 'never', '--no-deps', '--force-recreate', 'app')
                assert docker('inspect', '-f', '{{.HostConfig.NetworkMode}}', APP) == 'container:' + replacement
                assert execute(APP, 'readlink /proc/self/ns/net') == execute(VPN, 'readlink /proc/self/ns/net')
                wait_for(lambda: healthy() and expect_source('30'))
                print('PASS sidecar replacement: recreated consumer joins new namespace and recovers VPN/DNS', flush=True)
            assert execute(VPN, 'cat /proc/sys/net/ipv6/conf/all/disable_ipv6') == '1'
            assert not execute(VPN, 'ip -6 addr show scope global')
            execute(VPN, 'ip xfrm policy add src 192.0.2.1/32 dst 192.0.2.2/32 dir out '
                    'tmpl src 192.0.2.1 dst 192.0.2.2 proto esp mode tunnel reqid 999; '
                    'ip route add blackhole 192.0.2.0/24 table 221; '
                    'ip addr add 192.0.2.99/32 dev lo')
            # Separate consumer retains namespace so cleanup can be inspected after PID 1 exits.
            if COMPOSE:
                compose('stop', 'vpn')
            else:
                execute(VPN, 'kill -TERM 1')
            wait_for(lambda: docker('inspect', '-f', '{{.State.Running}}', VPN) == 'false')
            assert docker('inspect', '-f', '{{.State.ExitCode}}', VPN) == '0'
            docker('run', '--rm', '--network', 'container:' + APP, '--cap-add', 'NET_ADMIN',
                   '--entrypoint', 'sh', 'ikev2-vpn:lifecycle', '-c',
                   'test -z "$(ip xfrm policy | grep \'reqid 42020\')" '
                   '&& test -z "$(ip xfrm state list nokeys)" '
                   '&& test -z "$(ip -o link show | grep vpn-vip)" '
                   '&& ip -4 addr show dev lo | grep -q 192.0.2.99/32 '
                   '&& ip xfrm policy | grep -q "reqid 999" '
                   '&& ip route show table 221 | grep -q "blackhole 192.0.2.0/24"')
            print('PASS IPv6 disabled; SIGTERM reaped daemon and removed owned state; unrelated state preserved', flush=True)
        finally:
            if COMPOSE:
                compose('down', check=False)
            docker('rm', '-f', APP, VPN, PEER, DEST, check=False)
            docker('network', 'rm', NET, check=False)
    print('PASS fixture resources and generated trust/authentication removed', flush=True)


if __name__ == '__main__':
    main()
