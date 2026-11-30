FROM ikev2-vpn:lifecycle
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3 openssl iptables dnsmasq tcpdump && rm -rf /var/lib/apt/lists/*
ENTRYPOINT []
