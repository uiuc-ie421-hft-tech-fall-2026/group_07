#!/bin/bash

# Exit on error
set -euo pipefail

# This is the historical single-board server kept beside the hardware designs.
# It has no login. The deployable hub lives on the main branch.
if [[ "${KVM_LEGACY_INSTALL:-}" != 1 ]]; then
    echo "This checkout is the historical KVM server, not the deployable hub." >&2
    echo "Install from the main branch instead (see its README and scripts/deploy_to_hub.sh)." >&2
    echo "To install this copy anyway, on an isolated network, run: KVM_LEGACY_INSTALL=1 $0" >&2
    exit 1
fi

# 0. Build Prerequisites
echo "Checking dependencies..."
if ! command -v make &> /dev/null; then
    echo "Make is not installed. Installing build-essential..."
    sudo apt-get update && sudo apt-get install -y build-essential
fi

if ! command -v dnsmasq &> /dev/null || ! test -r /usr/lib/ipxe/undionly.kpxe || ! command -v curl &> /dev/null; then
    echo "Installing netboot dependencies..."
    sudo apt-get update
    sudo apt-get install -y dnsmasq-base ipxe curl
fi

# 1. Compile into a staging directory while the running services keep going.
# A missing compiler or a failed build stops here with nothing stopped.
echo "Building project..."
rm -rf build-new
if ! make BUILD_DIR=build-new; then
    rm -rf build-new
    echo "Build failed. The installed services were left running." >&2
    exit 1
fi

# 2. Stop existing services, then swap in the new build
# (stopping first avoids "Text file busy" when binaries are replaced).
echo "Stopping services for update..."
sudo systemctl stop kvm-web kvm-usb kvm-stream kvm-nbd kvm-netboot 2>/dev/null || true
rm -rf build-old
if [[ -e build ]]; then mv build build-old; fi
mv build-new build
rm -rf build-old

# 3. Link the project directory to /opt/pikvm (Standardize path)
echo "Linking project to /opt/pikvm..."
sudo ln -sfn "$(pwd)" /opt/pikvm

# 4. Link the HID mappings into the web folder
# This allows the frontend to download the CSV config
echo "Linking configuration..."
ln -sf ../config/hid_mappings.csv web/hid_mappings.csv
sudo install -d -m 0700 /etc/pikvm
if ! sudo test -f /etc/pikvm/netboot.conf; then
    sudo install -m 0600 config/netboot.conf /etc/pikvm/netboot.conf
fi
sudo chown root:root /etc/pikvm/netboot.conf
sudo chmod 0600 /etc/pikvm/netboot.conf
sudo install -d -m 0755 /var/lib/kvm/images /var/lib/kvm/http/boot /var/lib/kvm/tftp
sudo chmod +x scripts/netboot_setup.sh

# 5. Install Systemd Services
echo "Installing systemd services..."
sudo cp system/kvm-stream.service /etc/systemd/system/
sudo cp system/kvm-usb.service /etc/systemd/system/
sudo cp system/kvm-web.service /etc/systemd/system/
sudo cp system/kvm-nbd.service /etc/systemd/system/
sudo cp system/kvm-netboot.service /etc/systemd/system/

# 6. Reload Daemon and Start Services
echo "Starting services..."
sudo systemctl daemon-reload

# Restart services
sudo systemctl enable kvm-stream && sudo systemctl restart kvm-stream
sudo systemctl enable kvm-usb && sudo systemctl restart kvm-usb
sudo systemctl enable kvm-web && sudo systemctl restart kvm-web
sudo systemctl enable kvm-nbd && sudo systemctl restart kvm-nbd
if sudo grep -Eq '^ENABLE=1$' /etc/pikvm/netboot.conf; then
    sudo systemctl enable kvm-netboot && sudo systemctl restart kvm-netboot
else
    sudo systemctl disable --now kvm-netboot 2>/dev/null || true
fi

# 7. Final output
IP=$(hostname -I | awk '{print $1}')
echo "------------------------------------------------"
echo "Installation complete!"
echo " Listening on 127.0.0.1:8000 (this server has no login)."
echo " For network access on an isolated network, set LISTEN_ADDR in a"
echo " kvm-web.service drop-in. Host address: $IP"
echo "------------------------------------------------"
