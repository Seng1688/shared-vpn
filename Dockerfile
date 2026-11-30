FROM debian:13-slim@sha256:a99cfc517144bc59b1978475ec53b46ecabec7e43635402ee5b77cc54cd1b20a

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        strongswan-charon \
        strongswan-swanctl \
        libstrongswan-standard-plugins \
        libcharon-extra-plugins \
        libcharon-extauth-plugins \
        iproute2 \
        python3-minimal \
    && rm -rf /var/lib/apt/lists/*

COPY config/swanctl.conf /etc/swanctl/swanctl.conf
COPY config/swanctl-plugins.conf /etc/strongswan.d/swanctl.conf
COPY config/profile.conf.example config/auth.conf.example /usr/share/vpn/examples/

# Fail the build if the packaged engine lacks a required component.
RUN test -x /usr/lib/ipsec/charon \
    && command -v swanctl \
    && command -v ip \
    && for plugin in vici kernel-netlink socket-default x509 pubkey pem \
        openssl eap-identity eap-mschapv2; do \
        test -f "/usr/lib/ipsec/plugins/libstrongswan-${plugin}.so" \
            || { echo "Missing required plugin: ${plugin}" >&2; exit 1; }; \
    done \
    && dpkg-query -W strongswan-charon strongswan-swanctl \
        libcharon-extauth-plugins libcharon-extra-plugins libstrongswan-standard-plugins iproute2

COPY config/lifecycle.conf /etc/strongswan.d/lifecycle.conf
COPY lifecycle.py /usr/local/lib/vpn/lifecycle.py
HEALTHCHECK --interval=2s --timeout=5s --retries=1 CMD ["/usr/bin/python3", "/usr/local/lib/vpn/lifecycle.py", "--health"]
ENTRYPOINT ["/usr/bin/python3", "/usr/local/lib/vpn/lifecycle.py"]
