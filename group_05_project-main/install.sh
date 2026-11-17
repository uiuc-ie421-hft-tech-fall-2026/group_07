#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")"

# Set KVM_HOST to a DNS name (or Pi IP) reachable by your browser.
KVM_HOST="${KVM_HOST:-kvm.lab}"
if [[ ! "$KVM_HOST" =~ ^[a-zA-Z0-9]([a-zA-Z0-9.-]*[a-zA-Z0-9])?$ ]]; then
    echo "KVM_HOST must be a hostname or IPv4 address, without a scheme or port." >&2
    exit 1
fi

echo "Installing build, password hashing, and HTTPS dependencies..."
sudo apt-get update
sudo apt-get install -y build-essential libargon2-dev argon2 openssl caddy dnsmasq-base ipxe curl python3

# Provision credentials before stopping an existing installation. Never install
# a known password. A previous checkout's shared password must also be rotated.
sudo install -d -m 700 /etc/kvm /var/lib/kvm/sessions /var/lib/kvm/audit /var/lib/kvm/diagnostics /var/lib/kvm/inventory /var/lib/kvm/alerts
sudo install -d -m 755 /run/kvm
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
    echo "Choose a new password for the admin account (at least 12 characters)."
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

# Validate the intended proxy config before replacing the active one.
CADDY_TMP="$(mktemp)"
sed "s/^kvm.lab {/$KVM_HOST {/" config/Caddyfile > "$CADDY_TMP"
sudo caddy validate --config "$CADDY_TMP" --adapter caddyfile

echo "Stopping services for update..."
sudo systemctl stop kvm-web kvm-usb kvm-stream kvm-nbd kvm-netboot kvm-boot-http 2>/dev/null || true
echo "Building project..."
make clean
make

echo "Linking project to /opt/pikvm..."
sudo ln -sfn "$(pwd)" /opt/pikvm
ln -sf ../config/hid_mappings.csv web/hid_mappings.csv
sudo install -d -m 0700 /etc/pikvm
if ! sudo test -f /etc/pikvm/netboot.conf; then
    sudo install -m 0600 config/netboot.conf /etc/pikvm/netboot.conf
fi
sudo chown root:root /etc/pikvm/netboot.conf
sudo chmod 0600 /etc/pikvm/netboot.conf
sudo install -d -m 0755 /var/lib/kvm/images /var/lib/kvm/http/boot /var/lib/kvm/tftp
sudo chmod 0755 scripts/netboot_setup.sh scripts/netboot_control.py

echo "Installing HTTPS proxy and systemd services..."
sudo install -m 644 "$CADDY_TMP" /etc/caddy/Caddyfile
sudo install -m 644 system/kvm-stream.service system/kvm-usb.service \
    system/kvm-web.service system/kvm-nbd.service system/kvm-netboot.service \
    system/kvm-boot-http.service system/kvm-bmc.service system/kvm-monitor.service /etc/systemd/system/
sudo systemctl daemon-reload
for service in kvm-stream kvm-usb kvm-web kvm-nbd; do
    sudo systemctl enable "$service"
    sudo systemctl restart "$service"
done
if sudo grep -Eq '^ENABLE=1$' /etc/pikvm/netboot.conf; then
    sudo systemctl enable kvm-netboot kvm-boot-http
    sudo systemctl restart kvm-netboot kvm-boot-http
else
    sudo systemctl disable --now kvm-netboot kvm-boot-http 2>/dev/null || true
fi
if sudo grep -Eq '^ENABLED=1$' /etc/kvm/bmc.conf; then
    sudo systemctl enable kvm-bmc
    sudo systemctl restart kvm-bmc
else
    sudo systemctl disable --now kvm-bmc 2>/dev/null || true
fi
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
echo " Access at https://$KVM_HOST/login.html"
echo " Sign in as admin using the password you configured."
echo " Resolve $KVM_HOST to this Pi and trust Caddy's local CA on your client."
echo " See docs/AUTH.md for certificate setup and local development."
echo "------------------------------------------------"
