# Oracle VPS quick start

## XHS architecture

```mermaid
flowchart TB
    FE["xhs-fe · Vercel"]

    subgraph VPS["Oracle VPS"]
        NGINX["Host Nginx"]
        BE["xhs-be · Docker Compose app"]
        VPN["vpn-proxy · Docker Compose vpn"]

        NGINX -->|"127.0.0.1:4000"| BE
        BE -->|"Shared container network"| VPN
    end

    FE -->|"HTTPS /api/"| NGINX
    BE -->|"PostgreSQL"| DB[("Neon DB")]
    VPN -->|"IKEv2 tunnel"| EGRESS["VPN gateway"]
    EGRESS -->|"HTTPS from the allowlisted IP"| AZURE["Azure OpenAI"]
```

