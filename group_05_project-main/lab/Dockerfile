# One image for every lab container: the hub's build and runtime packages (the hardware-free
# subset of install.sh's apt line) plus Python for the fake BMCs. The source is not copied in;
# compose mounts the checkout read-only at /src, so edits show up without a rebuild.
FROM debian:bookworm-slim
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      build-essential libargon2-dev argon2 openssl caddy curl python3 python3-venv ipmitool procps ca-certificates \
 && rm -rf /var/lib/apt/lists/*
# As install.sh does: a venv with the Anthropic SDK for the hub agent's Claude provider.
RUN python3 -m venv --system-site-packages /opt/hub-venv \
 && /opt/hub-venv/bin/pip install --no-cache-dir --quiet anthropic
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
