#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")"

# KVM_HOST is the hub's primary name. The certificate also covers <hostname>.local,
# the hub's own IP addresses and a Tailscale name, so other PCs can use any of them.
KVM_HOST="${KVM_HOST:-kvm.lab}"
if [[ ! "$KVM_HOST" =~ ^[a-zA-Z0-9]([a-zA-Z0-9.-]*[a-zA-Z0-9])?$ ]]; then
    echo "KVM_HOST must be a hostname or IPv4 address, without a scheme or port." >&2
    exit 1
fi

echo "Installing build, password hashing, HTTPS and video capture dependencies..."
sudo apt-get update
sudo apt-get install -y build-essential libargon2-dev argon2 openssl caddy dnsmasq-base ipxe curl python3 python3-venv python3-websockets python3-cryptography ipmitool avahi-daemon ffmpeg v4l-utils smartmontools tgt

# system/kvm-bmc-video.service runs its bridge with /usr/bin/python3. The package name alone does
# not promise the websockets 13 API the bridge imports, so check that exact import before building.
if ! sudo /usr/bin/python3 -c 'from websockets.asyncio.server import serve' 2>/dev/null; then
    echo "install.sh: /usr/bin/python3 cannot import websockets.asyncio.server (needed by kvm-bmc-video)." >&2
    echo "install.sh: upgrade python3-websockets so the system Python has websockets 13 or newer, then retry." >&2
    exit 1
fi

# Build beside the running copy first. If this fails, nothing has been stopped,
# rotated or replaced, and the KVM keeps running.
echo "Building project..."
rm -rf build-new
make BUILD_DIR=build-new

# Provision credentials before stopping an existing installation. Never install
# a known password. A previous checkout's shared password must also be rotated.
# kvm-bmc-video keeps its dynamic user, but must re-read this configuration tree live.
# kvmconf is its narrow read grant: it may traverse /etc/kvm (0710, not list it) and read
# only bmc-targets.ini and the password files the operator keeps in the setgid secrets folder.
sudo groupadd --system kvmconf 2>/dev/null || true
sudo install -d /etc/kvm /etc/kvm/secrets
sudo chown root:kvmconf /etc/kvm /etc/kvm/secrets
sudo chmod 0710 /etc/kvm
sudo chmod 2750 /etc/kvm/secrets
if sudo test -f /etc/kvm/bmc-targets.ini && ! sudo test -L /etc/kvm/bmc-targets.ini; then
    sudo chown root:kvmconf /etc/kvm/bmc-targets.ini
    sudo chmod 0640 /etc/kvm/bmc-targets.ini
fi
# /etc/kvm/gpio_pinout.conf is the operator's release-independent GPIO override.
# Never seed or overwrite its site wiring here; only keep an existing regular
# file private to root, since kvm-web runs as root and release files must stay
# free of deployment-specific pin numbers.
if sudo test -f /etc/kvm/gpio_pinout.conf && ! sudo test -L /etc/kvm/gpio_pinout.conf; then
    sudo chown root:root /etc/kvm/gpio_pinout.conf
    sudo chmod 0600 /etc/kvm/gpio_pinout.conf
fi
sudo find /etc/kvm/secrets -type d -exec chown root:kvmconf {} +
sudo find /etc/kvm/secrets -type d -exec chmod 2750 {} +
sudo find /etc/kvm/secrets -type f -exec chown root:kvmconf {} +
sudo find /etc/kvm/secrets -type f -exec chmod 0640 {} +
sudo install -d -m 700 /var/lib/kvm/sessions /var/lib/kvm/audit /var/lib/kvm/diagnostics /var/lib/kvm/inventory /var/lib/kvm/alerts /var/lib/kvm/fans /var/lib/kvm/thermal-camera
if ! sudo test -f /etc/kvm/boot_token; then
    sudo install -m 0600 /dev/null /etc/kvm/boot_token
    openssl rand -hex 32 | sudo tee /etc/kvm/boot_token >/dev/null
fi
sudo chmod 0600 /etc/kvm/boot_token
# /run/kvm is on a tmpfs; tmpfiles.d makes it again at every boot.
sudo install -m 644 system/tmpfiles.d/*.conf /etc/tmpfiles.d/
sudo systemd-tmpfiles --create /etc/tmpfiles.d/kvm.conf
if ! sudo test -f /etc/kvm/monitor.conf; then
    sudo install -m 0600 config/monitor.conf.example /etc/kvm/monitor.conf
fi
sudo chown root:root /etc/kvm/monitor.conf
sudo chmod 0600 /etc/kvm/monitor.conf
if ! sudo test -f /etc/kvm/bmc.conf; then
    sudo install -m 0600 config/bmc.conf.example /etc/kvm/bmc.conf
fi
sudo chown root:root /etc/kvm/bmc.conf
sudo chmod 0600 /etc/kvm/bmc.conf
LEGACY_HASH='$argon2id$v=19$m=65536,p=4,t=3$MkA93Dj4vJ1BynmDGbYVEQ$Z2nI0zzOCw/foDl2rcC0Co1tk95qhQeQzS+ohTiTqC0'
ROTATE_AUTH=0
if ! sudo test -f /etc/kvm/auth.conf; then
    ROTATE_AUTH=1
elif sudo grep -Fq "$LEGACY_HASH" /etc/kvm/auth.conf; then
    echo "The previous shared password must be replaced before services start."
    ROTATE_AUTH=1
elif ! sudo grep -Eq '^[^:#]+:[^:]+:admin$' /etc/kvm/auth.conf; then
    ROTATE_AUTH=1
fi

AUTH_TMP=""
CADDY_TMP=""
cleanup() {
    [[ -z "$AUTH_TMP" ]] || rm -f -- "$AUTH_TMP"
    [[ -z "$CADDY_TMP" ]] || rm -f -- "$CADDY_TMP"
}
trap cleanup EXIT

if [[ "$ROTATE_AUTH" == 1 ]]; then
    echo "Choose a new password for the admin account."
    # No password argument, environment variable, or generated credential is logged.
    AUTH_LINE="$(bash scripts/gen_password.sh)"
    AUTH_TMP="$(mktemp)"
    if sudo test -f /etc/kvm/auth.conf; then
        # Preserve other accounts while removing admin and any shared hash.
        sudo cat /etc/kvm/auth.conf |
            awk -F: -v legacy="$LEGACY_HASH" '$1 != "admin" && index($0, legacy) == 0' > "$AUTH_TMP"
    fi
    printf '%s\n' "$AUTH_LINE" >> "$AUTH_TMP"
    # Quiesce logins before rotating credentials and revoking old sessions.
    sudo systemctl stop kvm-web 2>/dev/null || true
    sudo install -m 600 "$AUTH_TMP" /etc/kvm/auth.conf
    unset AUTH_LINE
    # Sessions issued using the shared credential must no longer grant access.
    sudo find /var/lib/kvm/sessions -maxdepth 1 -type f -delete
fi
sudo chmod 600 /etc/kvm/auth.conf

# Hub network roles (one port, or uplink + private BMC switch) and the primary name.
if ! sudo test -f /etc/kvm/hub-network.conf; then
    sudo install -m 0644 config/hub-network.conf.example /etc/kvm/hub-network.conf
fi
printf 'KVM_HOST=%s\n' "$KVM_HOST" | sudo tee /etc/kvm/hub.env >/dev/null

# Validate the intended proxy config before replacing the active one. The site
# lists every name and address the hub answers to (scripts/hub_refresh.sh redoes this).
CADDY_TMP="$(mktemp)"
SITES="$(python3 services/kvm-mcp/hub_network.py --config /etc/kvm/hub-network.conf sites --host "$KVM_HOST" 2>/dev/null || true)"
SITES="${SITES:-$KVM_HOST}"
sed "s/^kvm.lab {/$SITES {/" config/Caddyfile > "$CADDY_TMP"
sudo caddy validate --config "$CADDY_TMP" --adapter caddyfile

# Swap the new build in by rename; a running kvm-web keeps its old binary until
# it is stopped below.
rm -rf build-old
if [[ -e build ]]; then mv build build-old; fi
mv build-new build
rm -rf build-old

echo "Stopping services for update..."
sudo systemctl stop kvm-web kvm-usb kvm-stream kvm-nbd kvm-netboot kvm-boot-http kvm-hub 2>/dev/null || true

echo "Linking project to /opt/pikvm..."
# The physical path: run through /opt/pikvm, plain pwd would link /opt/pikvm to itself.
sudo ln -sfn "$(pwd -P)" /opt/pikvm
ln -sf ../config/hid_mappings.csv web/hid_mappings.csv
sudo install -d -m 0700 /etc/pikvm
if ! sudo test -f /etc/pikvm/netboot.conf; then
    sudo install -m 0600 config/netboot.conf /etc/pikvm/netboot.conf
fi
sudo chown root:root /etc/pikvm/netboot.conf
sudo chmod 0600 /etc/pikvm/netboot.conf
sudo install -d -m 0755 /var/lib/kvm/images /var/lib/kvm/http/boot /var/lib/kvm/tftp
sudo install -d -m 0700 /var/lib/kvm/iscsi
sudo chmod 0755 scripts/netboot_setup.sh scripts/netboot_control.py scripts/iscsi_luns.py

echo "Preparing the hub gateway (Python environment with the Anthropic SDK)..."
if [[ ! -x /var/lib/kvm/hub-venv/bin/python3 ]]; then
    sudo python3 -m venv --system-site-packages /var/lib/kvm/hub-venv
fi
# The hosted agent's Claude provider needs the SDK; local-model endpoints and MCP work without it.
if ! sudo /var/lib/kvm/hub-venv/bin/pip install --quiet --upgrade anthropic; then
    echo "Warning: could not install the anthropic package (offline?). Claude as the hub agent's model" >&2
    echo "         stays unavailable until: sudo /var/lib/kvm/hub-venv/bin/pip install anthropic" >&2
fi
sudo install -d -m 0700 /var/lib/kvm/agent

echo "Installing HTTPS proxy and systemd services..."
sudo install -m 644 "$CADDY_TMP" /etc/caddy/Caddyfile
# Every unit in system/; uninstall.sh and scripts/activate_release.sh use the same list.
# The rescue import timers are installed but stay off until enabled (docs/INVENTORY.md).
sudo install -m 644 system/*.service system/*.timer /etc/systemd/system/
# Advertise the hub as <hostname>.local with an HTTPS service record.
sudo install -D -m 644 system/avahi/kvm-hub.service /etc/avahi/services/kvm-hub.service
sudo systemctl daemon-reload
sudo systemctl enable --now kvm-storage.timer
# The hub agent's daily routine check only reads the BMCs; ENABLED=0 in /etc/kvm/routine.conf (the
# Servers page) turns it off without touching the timer (docs/ROUTINE-CHECKS.md).
sudo systemctl enable --now kvm-routine.timer
for service in kvm-stream kvm-usb kvm-web kvm-nbd kvm-bmc-video; do
    sudo systemctl enable "$service"
    sudo systemctl restart "$service"
done
if sudo grep -Eq '^ENABLE=1$' /etc/pikvm/netboot.conf; then
    sudo systemctl enable kvm-netboot kvm-boot-http
    sudo systemctl restart kvm-netboot kvm-boot-http
else
    sudo systemctl disable --now kvm-netboot kvm-boot-http 2>/dev/null || true
fi
# tgt listens on every address once installed, so it runs only while iSCSI is enabled. kvm-iscsi
# exports the LUNs on the boot address each time tgt starts (docs/ISCSI.md). A running tgt is not
# restarted: a target may be running its OS from one of the LUNs.
if sudo grep -Eq '^ISCSI_ENABLE=1$' /etc/pikvm/netboot.conf; then
    sudo systemctl enable tgt kvm-iscsi
    sudo systemctl start tgt
    sudo systemctl restart kvm-iscsi || echo "Warning: kvm-iscsi did not export the LUNs; see journalctl -u kvm-iscsi" >&2
else
    sudo systemctl disable --now kvm-iscsi tgt 2>/dev/null || true
fi
if sudo grep -Eq '^ENABLED=1$' /etc/kvm/bmc.conf; then
    sudo systemctl enable kvm-bmc
    sudo systemctl restart kvm-bmc
else
    sudo systemctl disable --now kvm-bmc 2>/dev/null || true
fi
# The thermal camera is off until /etc/kvm/thermal-camera.conf exists with ENABLED=1
# (config/thermal-camera.conf.example, docs/THERMAL-CAMERA.md); install.sh never writes that file.
if sudo grep -Eq '^ENABLED=1$' /etc/kvm/thermal-camera.conf 2>/dev/null; then
    sudo systemctl enable kvm-thermal-camera
    sudo systemctl restart kvm-thermal-camera
else
    sudo systemctl disable --now kvm-thermal-camera 2>/dev/null || true
fi
for service in kvm-hub-net kvm-hub-lan kvm-hub avahi-daemon; do
    sudo systemctl enable "$service"
    sudo systemctl restart "$service" || echo "Warning: $service did not start; see journalctl -u $service" >&2
done
if sudo grep -Eq '^ENABLED=1$' /etc/kvm/monitor.conf; then
    sudo systemctl enable kvm-monitor
    sudo systemctl restart kvm-monitor
else
    sudo systemctl disable --now kvm-monitor 2>/dev/null || true
fi
sudo systemctl enable caddy
sudo systemctl restart caddy

echo "------------------------------------------------"
echo "Installation complete!"
echo " The hub answers on: $SITES"
echo " Open https://$(hostname).local/ from any PC on this network and sign in as admin."
echo " The Hub page (top bar) gives each PC a one-paste setup: trust the certificate,"
echo " connect an AI agent with a token, or run an agent on the hub itself."
echo " Hub certificate: https://$(hostname).local/ca.crt (docs/HUB-NETWORK.md, docs/AUTH.md)"
echo "------------------------------------------------"
