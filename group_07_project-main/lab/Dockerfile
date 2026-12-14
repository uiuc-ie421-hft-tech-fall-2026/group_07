# One image for every lab container, the fake BMCs included. Packages: install.sh's apt line
# without those for what the lab does not run, netboot (dnsmasq-base, ipxe), mDNS
# (avahi-daemon) and the BMC console (python3-websockets); plus three the slim base image
# lacks: iproute2 for the Hub page's network view, ca-certificates for HTTPS, and procps for
# looking inside a running container. The source is not copied in; compose mounts the
# checkout read-only at /src, so edits show up without a rebuild.
FROM debian:bookworm-slim
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      build-essential libargon2-dev argon2 openssl caddy curl python3 python3-venv ipmitool \
      iproute2 ca-certificates procps \
 && rm -rf /var/lib/apt/lists/*
# As install.sh does: a venv with the Anthropic SDK for the hub agent's Claude provider.
RUN python3 -m venv --system-site-packages /opt/hub-venv \
 && /opt/hub-venv/bin/pip install --no-cache-dir --quiet anthropic
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
