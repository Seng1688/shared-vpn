# IKEv2 VPN sidecar

The image runs a strongSwan IKEv2 client with full-tunnel IPv4 readiness, reconnection and normal-route fallback. The Compose example attaches an independently packaged application without changing its image or code. Local fixture success does not establish WatchGuard compatibility or internet-forwarding permission.

A Python standard-library controller runs `/usr/lib/ipsec/charon`, loads the read-only mounts and initiates `vps-vpn` / `internet`. It contains no Node.js application, HTTP/SOCKS proxy or running systemd service. Debian's starter dependency is installed but is not invoked. Python is used for process/signal handling and bounded native status checks; no Python packages are installed.

## Build, tag and publish later

Run from the repository root. Choose the actual target architecture and replace the registry/repository/tag placeholders. Build context is always `proxy/`; no runtime files are needed to build.

```sh
export VPN_PLATFORM='linux/arm64'
export VPN_REGISTRY='registry.example.com'
export VPN_IMAGE="$VPN_REGISTRY/team/ikev2-vpn:v0.0.1"
docker buildx build --platform "$VPN_PLATFORM" --load -t "$VPN_IMAGE" proxy
```

Use `linux/amd64` for an x86-64 target. The command builds one architecture and loads that tagged image locally. For an isolated check, use a local tag instead of a registry tag. Later, an operator with access to the intended private repository can publish exactly the same image tag:

```sh
docker login "$VPN_REGISTRY"
docker push "$VPN_IMAGE"
```

Use the registry's interactive login or configured credential helper; do not put passwords/tokens in command arguments, documentation or Git. These are handoff commands only: no real login/push or VPS deployment has been performed.

The Debian 13 slim base is pinned to a multi-platform manifest digest. Distribution packages supply charon, swanctl/VICI, kernel-netlink, certificate/crypto and EAP-MSCHAPv2 support. Package versions are resolved from Debian's repositories at build time to receive security updates; the digest does not freeze package versions. Record package versions from each build when publishing.

Verified on 2026-10-04: ARM64 and AMD64 builds used strongSwan packages `6.0.1-6+deb13u7` and iproute2 `6.15.0-1`. An isolated packaging check loaded EAP-MSCHAPv2, kernel-netlink, VICI, OpenSSL and MD4 support, plus placeholder configuration and a disposable CA. No VPN session was initiated. This verifies packaging/configuration loading only, not provider compatibility or routing.

## External runtime inputs

==Keep actual credentials and provider certificates outside Git and the `proxy/` Docker build context.== The examples contain placeholders only; never replace their values in this repository. Copy them to an operator-controlled directory outside the checkout, then edit those copies using a local editor.

| External file | Read-only container target | Purpose |
| --- | --- | --- |
| `profile.conf` | `/run/vpn/profile.conf` | IKEv2 connection, endpoint, peer identity and traffic selectors. |
| `auth.conf` | `/run/vpn/auth.conf` | EAP username/password and local identity. Set host permissions to `600`. |
| `rootca.pem` | `/etc/swanctl/x509ca/rootca.pem` | CA certificate that authenticates the VPN server. |

The profile and authentication examples live in `config/` and are also available inside the image at `/usr/share/vpn/examples/`. The image's `/etc/swanctl/swanctl.conf` includes the mounted profile, which includes the mounted authentication file. Compose mounts these individual files read-only, preserves packaged configuration and refuses to create missing host paths. Do not pass passwords through build arguments, image environment settings or command-line arguments.

The operator confirms `rootca.pem` and `rootca.crt` contain the same CA certificate with no private key. Mount just one supported PEM/DER encoding at the target above; no client certificate or private key is required. Renaming a file does not convert its encoding. The actual server certificate must authenticate the supplied IP Remote ID `218.255.191.74`; do not disable certificate checks or replace it with an unconstrained identity.

Default connection name is `vps-vpn`, with EAP-MSCHAPv2 and full-tunnel IPv4 selectors. Default cryptographic proposals are an interoperability starting point, not proof that the company WatchGuard accepts them. Override the external profile for local fixtures or provider-specific settings; do not edit the baked examples to store credentials. The mounted authentication file must use the same connection name as the profile.

## Prepare runtime files and start the example

Run from the repository root. Initial preparation uses a new directory outside the checkout; if it already exists, keep the existing files and edit them deliberately instead of rerunning the copy commands.

```sh
export VPN_RUNTIME_DIR="$HOME/ikev2-vpn-runtime"
umask 077
mkdir -m 700 "$VPN_RUNTIME_DIR" &&
  cp proxy/config/profile.conf.example "$VPN_RUNTIME_DIR/profile.conf" &&
  cp proxy/config/auth.conf.example "$VPN_RUNTIME_DIR/auth.conf" &&
  chmod 600 "$VPN_RUNTIME_DIR/profile.conf" "$VPN_RUNTIME_DIR/auth.conf"
```

Edit the external copies with a local editor. Replace the EAP placeholders only there, keep both identity fields consistent, retain the `vps-vpn` / `internet` names, and install the operator-supplied CA as `$VPN_RUNTIME_DIR/rootca.pem`. Confirm it contains a CA certificate and no private key. The file may contain the confirmed PEM/DER encoding; renaming does not convert it. Never print these files to shared logs or place them inside `proxy/`. All three files must already exist before Compose starts.

Set the independently packaged application image to its existing tagged release. Its existing image entrypoint/command runs unchanged; required application environment/volumes belong in the application's own integration overlay. Application credentials, including Azure keys, are outside the VPN feature and must not be added to the VPN service.

```sh
export APP_IMAGE='registry.example.com/team/existing-app:release-001'
docker compose --env-file /dev/null -p ikev2-vpn -f proxy/compose.yaml config --quiet
docker compose --env-file /dev/null -p ikev2-vpn -f proxy/compose.yaml up -d
docker compose --env-file /dev/null -p ikev2-vpn -f proxy/compose.yaml ps
docker compose --env-file /dev/null -p ikev2-vpn -f proxy/compose.yaml logs --tail 30 vpn
```

Keep `VPN_IMAGE`, `APP_IMAGE` and the absolute `VPN_RUNTIME_DIR` exported in the same shell. `--env-file /dev/null` avoids loading repository `.env` files; only these deployment inputs are needed by the example. There is no application build section. `vpn` gets NET_ADMIN and read-only VPN files; `app` gets shared networking and startup ordering only. The image supplies the tunnel healthcheck. `service_started` lets the application start and use ordinary egress before VPN readiness; avoid `--wait` or a `service_healthy` dependency if initial fallback is required. Docker unhealthy status is informational and does not restart the container. `restart: unless-stopped` restarts an exited sidecar, while tunnel/daemon recovery happens inside the running sidecar.

To query health without depending on human-readable `compose ps` output:

```sh
VPN_CONTAINER_ID="$(docker compose --env-file /dev/null -p ikev2-vpn -f proxy/compose.yaml ps -q vpn)"
docker inspect --format '{{.State.Health.Status}}' "$VPN_CONTAINER_ID"
```

## Optional DNS and application listeners

Existing consumer DNS may be retained if it resolves the intended names through the active route. Network namespace sharing does not synchronize resolver files. Do not add consumer `dns:`, `networks:` or `ports:` with `network_mode: service:vpn`. Changing only the sidecar's `/etc/resolv.conf` does not update the application's file.

If suitable existing DNS is unavailable, prepare an external `resolv.conf` and explicitly mount that same file read-only into both services with a separate Compose overlay. For example, an operator may select the supplied resolvers after verifying they are reachable through the VPN:

```text
nameserver 202.130.97.65
nameserver 202.130.97.66
```

Optional overlay snippet (not part of the default example):

```yaml
services:
  vpn:
    volumes:
      - type: bind
        source: "${VPN_RUNTIME_DIR}/resolv.conf"
        target: /etc/resolv.conf
        read_only: true
        bind:
          create_host_path: false
  app:
    volumes:
      - type: bind
        source: "${VPN_RUNTIME_DIR}/resolv.conf"
        target: /etc/resolv.conf
        read_only: true
        bind:
          create_host_path: false
```

Add `-f /absolute/path/compose.dns.yaml` after the base file in every Compose command when using this overlay. Verify the actual consumer's name resolution, VPN path and fallback behavior. Company/VPN-only resolvers may stop working during direct fallback; a public resolver may not resolve private Azure names. Do not promise ordinary egress fixes private DNS.

The example publishes no listeners. If the independent application listens on port 3000 and needs host access, publish it on `vpn` in an operator overlay, for example `ports: ["127.0.0.1:3000:3000"]`. Select the actual application port and intended bind address; namespaces share loopback/listening ports, so listeners can conflict. This is an application port mapping, not a proxy service.

## Replace the sidecar and recreate the consumer

Tunnel reconnection and daemon restart preserve the namespace and need no consumer recreation. Container restart/replacement can detach the consumer from the useful namespace; Docker does not move an existing consumer automatically. Schedule downtime and recreate all dependent consumers when replacing or restarting the sidecar container. Keep the same project name and include any application/DNS overlays in each command:

```sh
docker compose --env-file /dev/null -p ikev2-vpn -f proxy/compose.yaml stop app
docker compose --env-file /dev/null -p ikev2-vpn -f proxy/compose.yaml up -d --no-deps --force-recreate vpn
docker compose --env-file /dev/null -p ikev2-vpn -f proxy/compose.yaml up -d --no-deps --force-recreate app
```

This deliberately recreates the consumer using its independently supplied image and configuration. It starts after the VPN container is running and can initially use direct egress. Do not rely on a consumer attached to the old namespace. Remove the entire example when finished:

```sh
docker compose --env-file /dev/null -p ikev2-vpn -f proxy/compose.yaml down
```

## Later provider/runtime verification

Before a separately authorized real deployment:

- Confirm target Linux architecture, kernel XFRM/dummy support, namespace capabilities/sysctls and private registry image tag/access.
- Validate the provider CA, certificate lifetime and server identity coverage for IP Remote ID `218.255.191.74`; keep verification enabled. Confirm EAP username format/MFA and compatible IKE/ESP proposals.
- Confirm WatchGuard permits full-tunnel internet forwarding and NAT for the negotiated virtual IP; private-only policies cannot satisfy this contract.
- Test the actual consumer's public egress and Azure hostname resolution along the VPN path. Verify optional resolvers `202.130.97.65` / `202.130.97.66` before selecting them.
- Check Azure private/public endpoint restrictions and company-IP requirements. Observe direct outgoing IP and DNS after detected failure; company-only Azure access can fail even with usable public internet. Existing requests may break when egress changes.
- Test failure/recovery and planned namespace replacement with all dependent consumers recreated. Keep authentication and application credentials separate.

These provider/VPS facts have not been verified by the local fixture. No WatchGuard/OCI connection, registry publication or business application startup is included in the evidence below.

## Routing and application boundary

An independently supplied application uses `network_mode: "service:vpn"`. This feature does not modify its code, Dockerfile or image. While ready, native strongSwan source routes select the negotiated virtual IP for application traffic; during VPN failure, normal Docker/VPS egress will be permitted. ==Fallback does not guarantee company-only Azure OpenAI is reachable without the VPN, and existing requests may break when the outgoing route changes.==

Existing DNS can be retained when it resolves the Azure endpoint correctly along the active route. Optional operator-supplied resolvers are `202.130.97.65` and `202.130.97.66`; their reachability and Azure resolution have not been verified. Do not set independent consumer `dns:` together with shared-container networking. See the optional resolver-file arrangement below when an override is needed.

The runtime needs Linux kernel IPsec/XFRM and normally `NET_ADMIN` inside the isolated VPN namespace. An image cannot supply missing host kernel functionality. Host networking, privileged mode, Docker socket mounts and an OpenVPN-style TUN device are not defaults.

## Lifecycle runtime contract

Run with `NET_ADMIN`, isolated container networking and both namespace sysctls:

```text
net.ipv6.conf.all.disable_ipv6=1
net.ipv6.conf.default.disable_ipv6=1
```

IPv6 must be disabled before a consumer starts. The controller refuses unsupported IPv6 or ownership collisions; the Linux kernel must support XFRM and dummy interfaces. It creates `vpn-vip` for negotiated IPv4 addresses, reserves route table/rule priority `220` and CHILD request ID `42020`, and refuses pre-existing use of these resources. No other process should modify these reserved resources or manage virtual addresses on that interface. The normal Docker main route, unrelated addresses/policies/routes, and VPN control path remain available. The external profile must contain only the `vps-vpn` connection and `internet` child; use the supplied template. Runtime profile/authentication files are trusted operator inputs, not arbitrary executable configuration from consumers.

| State | Health / egress / action |
| --- | --- |
| Missing mounts, connecting or rejected profile | Unhealthy; ordinary Docker egress; retry after 3 seconds. |
| Installed full-tunnel child | Healthy; native source routing selects VIP; poll SAs, kernel policies/states and source routes each second. |
| Detected loss or daemon death | Unhealthy; stop/reap daemon, delete owned stale state, then retry. |
| SIGTERM | Stop/reap daemon; remove owned state and interface; exit. Docker container removal/replacement may remove the uplink and requires consumer recreation. |

Readiness requires an established IKEv2 SA, installed `internet` child, a /32 virtual IPv4 address, full `0.0.0.0/0` remote selectors, matching outbound XFRM policy, bidirectional states and an active VIP source route. It does not test real provider forwarding or Azure reachability. Private-only selectors are rejected and cleaned. No trap/acquire policy or kill switch is installed. Native rekey/liveness handles normal tunnel operation; the controller restarts charon when the required tunnel disappears. The image enforces ownership request ID and clear/none CHILD actions after loading the runtime include.

The example uses 5-second DPD inactivity delay and bounded IKE retransmissions (1-second initial timeout, multiplier 1.8, three retransmissions). Initiation waits up to 15 seconds, monitoring polls each second, retries wait 3 seconds, and Docker health samples every 2 seconds. These are detection/retry settings, not instant outage detection guarantees. Egress changes can break existing requests. New connections are the fallback contract.

Daemon and swanctl output is suppressed to avoid exposing authentication identities or configuration; controller logs fixed error categories only. Troubleshoot runtime inputs locally without collecting credential-bearing output. Configuration must be mounted read-only. The `resolve` plugin is disabled: namespace sharing does not share `/etc/resolv.conf`. Existing consumer DNS may be retained if reachable along both routes; an operator-supplied resolver must use compatible shared-file integration. VPN-only resolvers can stop working during fallback.

## Disposable local checks

From the repository root, with local Docker access:

```sh
python3 proxy/checks/check.py
python3 proxy/checks/check.py --compose
```

Requires host Python 3 and OpenSSL, Linux Docker with NET_ADMIN/XFRM/dummy support, and access to build packages and pull `busybox:1.37`. The check builds `ikev2-vpn:lifecycle` and a separate tooling image, creates an internal `198.18.20.0/24` network, a local responder, controlled HTTP/DNS destination and an unmodified BusyBox consumer sharing the VPN namespace. Only the sidecar/responder have NET_ADMIN. Generated CA/server keys and fixture credentials live in a private temporary directory outside the checkout/build contexts and are deleted in `finally`, together with named containers/network. The check never contacts the company endpoint. Local check images remain available for inspection.

The fixture checks missing mounts, unavailable peer, full-tunnel source selection, ESP and DNS captures, two peer-loss/recovery cycles, daemon SIGKILL, wrong password, wrong identity, untrusted CA, private-only selectors, IPv6 disablement and SIGTERM cleanup. Recovered state counts must remain two owned ESP states, three policies and one VIP. Shutdown must preserve an unrelated policy, route and loopback address. The consumer gets no authentication mounts or network-administration capability. The `--compose` mode uses the actual example with a temporary local fixture overlay, validates required-input failures, starts the consumer before tunnel readiness, and tests sidecar replacement plus explicit consumer recreation into the new namespace. The overlay supplies only a disposable sleep command, fixture network and resolver file; it does not change any application image. Fixture/check and Compose files are excluded from the production image.

## Sources

- [Debian charon package](https://packages.debian.org/trixie/strongswan-charon)
- [strongSwan 6.0 connection and secret configuration](https://docs.strongswan.org/docs/6.0/swanctl/swanctlConf.html)
- [strongSwan 6.0 identity parsing](https://docs.strongswan.org/docs/6.0/config/identityParsing.html)
- [Docker shared-container networking](https://docs.docker.com/engine/network/#container-networks)

- [strongSwan 6.0 virtual-IP source routing](https://docs.strongswan.org/docs/6.0/features/vip.html)
- [strongSwan 6.0 daemon, routing and retransmission settings](https://docs.strongswan.org/docs/6.0/config/strongswanConf.html)

- [Docker Compose service networking, dependencies and bind mounts](https://docs.docker.com/reference/compose-file/services/)
- [Docker Compose recreation options](https://docs.docker.com/reference/cli/docker/compose/up/)
