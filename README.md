# Shared VPN sidecar

## What it does

Runs a strongSwan IKEv2 VPN client in Docker. An application using
`network_mode: "service:vpn"` shares the VPN container's network namespace.
While the tunnel is healthy, that namespace routes outbound IPv4 traffic
through the VPN. The sidecar reconnects after tunnel loss and restores normal
Docker egress while the tunnel is down.

## Tech stack

| Component | Role |
| --- | --- |
| Docker Compose and Debian 13 slim | Run the sidecar and share its network namespace with application containers. |
| strongSwan (`charon`, `swanctl`) | Negotiate IKEv2/IPsec, validate the server certificate, and authenticate with EAP-MSCHAPv2. |
| Linux XFRM and `iproute2` | Install IPsec policies and routes using the VPN-assigned IPv4 address. |
| Python ([`lifecycle.py`](lifecycle.py)) | Manage the VPN daemon and check the tunnel, IPsec policies, and selected route. |
| Python ([`frontend-test/chat.py`](frontend-test/chat.py)) | Send one Azure OpenAI chat request, print the reply, and exit. |

## Why we use it

Our Azure OpenAI resource only allowlists the VPN's public egress IP. The
sidecar lets application containers use that egress IP without adding VPN
setup to the application image.

## Configuration

1. **Prepare the VPN files.** Create a private directory outside the
   checkout. Copy [`config/profile.conf.example`](config/profile.conf.example)
   to `profile.conf` and [`config/auth.conf.example`](config/auth.conf.example)
   to `auth.conf` in that directory. Set the VPN server and remote identity
   in the profile, and set the VPN username and password in the auth file.
   Place the provider's CA certificate there as `rootca.pem`. Keep the
   connection name `vps-vpn` and child name `internet`, and set `auth.conf`
   permissions to `600`. Compose mounts all three files read-only.

2. **Set the two required Compose variables.** Create `.env` beside
   [`compose.yaml`](compose.yaml) on the machine where you run Compose.
   Compose reads the file automatically.

   | Variable | Why Compose needs it |
   | --- | --- |
   | `VPN_IMAGE` | Selects the exact image tag to run for `vpn`. Use the tag you build locally or the registry tag you deploy to the VPS. |
   | `VPN_RUNTIME_DIR` | Gives Compose the absolute path on the Docker host to the three VPN files. Compose uses that path for the read-only mounts because the real profile, credentials, and CA are supplied at startup. |

Keep `.env` and the VPN runtime files out of Git.

## Run locally

1. **Start Docker.** On Mac, use Docker Desktop with Linux containers.
2. **Set your local image and runtime directory in `.env`.** Adjust the
   directory if you stored the files elsewhere.

   ```dotenv
   VPN_IMAGE=ikev2-vpn:local
   VPN_RUNTIME_DIR=${HOME}/ikev2-vpn-runtime
   ```

3. **Build and start the VPN.** Run from the checkout.

   ```sh
   docker build -t ikev2-vpn:local .
   docker compose up -d vpn
   docker compose ps vpn
   ```

### Test locally with Azure OpenAI

Add your Azure resource settings to the local `.env` file.

| Variable | Value |
| --- | --- |
| `AZURE_OPENAI_ENDPOINT` | HTTPS resource base URL, such as `https://your-resource.openai.azure.com`. |
| `AZURE_OPENAI_DEPLOYMENT` | Azure deployment name. |
| `AZURE_OPENAI_API_VERSION` | API version for your deployment. |
| `AZURE_OPENAI_API_KEY` | Resource API key. Compose mounts it as a secret in the test container. |

Start the test with Compose.

```sh
docker compose up --build -d frontend-test
```

Once the test has finished, check its status and output:

```sh
docker compose ps -a frontend-test
docker compose logs --tail 10 frontend-test
```

Compose starts the VPN if needed and waits for it to become healthy. The
test prints `Hello from Azure OpenAI!` and exits with code `0` on success.
With only the VPN egress IP allowlisted, a successful reply verifies access
through the approved VPN path. The VPN stays running.

If Azure returns **HTTP 403**, first check whether the request reached Azure
from the allowlisted VPN egress IP. The VPN may be down, the traffic may be
using the normal Docker route, or Azure's allowlist may be out of date.
Other Azure access restrictions can also return 403.
[Microsoft's Azure OpenAI error guide](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/troubleshoot-errors)

```sh
docker compose ps vpn
docker compose logs --tail 30 vpn
```

`healthy` and `vpn: full-tunnel ready` confirm local tunnel setup. The Azure
reply confirms end-to-end access.

## Deploy to a VPS

1. **Check the VPS.** Use Docker Engine with Compose on Linux. The VPS
   kernel needs XFRM support, and the published image must support the
   VPS architecture.
2. **Copy the runtime files and Compose file.** From your local checkout,
   replace `USER@VPS_IP` with your SSH login and adjust the local runtime
   path if needed.

   ```sh
   VPS='USER@VPS_IP'
   ssh "$VPS" 'umask 077; mkdir -p ~/shared-vpn-proxy ~/ikev2-vpn-runtime'
   scp compose.yaml "$VPS:shared-vpn-proxy/"
   scp "$HOME/ikev2-vpn-runtime/"{profile.conf,auth.conf,rootca.pem} \
     "$VPS:ikev2-vpn-runtime/"
   ssh "$VPS"
   ```

3. **Configure Compose on the VPS.** In `~/shared-vpn-proxy`, create
   `.env` with your published image tag and the VPS runtime directory.

   ```dotenv
   VPN_IMAGE=registry.example.com/team/ikev2-vpn:1.0.0
   VPN_RUNTIME_DIR=${HOME}/ikev2-vpn-runtime
   ```

4. **Pull and start the VPN.** For a private registry, log in with
   `docker login <registry>` first.

   ```sh
   cd ~/shared-vpn-proxy
   chmod 600 ~/ikev2-vpn-runtime/auth.conf
   docker compose pull vpn
   docker compose up -d vpn
   docker compose ps vpn
   docker compose logs --tail 30 vpn
   ```

   Look for `healthy` and `vpn: full-tunnel ready`. These VPS steps use
   the published image and require only the two VPN variables.

To attach an application, add it to the same Compose project and set
`network_mode: "service:vpn"`. The `frontend-test` service shows how to
wait for VPN health before starting.

## Summary

- **The VPN sidecar** is a Docker service that gives attached application
  containers a shared route through the IKEv2 VPN.
- **`frontend-test`** is a one-shot smoke test. It waits for the VPN to
  become healthy, sends one Azure OpenAI request, prints the reply, and
  exits. A successful reply verifies access through the allowlisted VPN
  egress.
- **Locally**, build the VPN image and run `frontend-test`.
- **On the VPS**, copy `compose.yaml` and the three VPN runtime files, then
  pull and start the published image.
- **In both environments**, `VPN_IMAGE` selects the image and
  `VPN_RUNTIME_DIR` tells Compose where to find the runtime files.
