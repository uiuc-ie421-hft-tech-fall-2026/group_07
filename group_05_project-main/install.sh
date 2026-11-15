#!/bin/bash

# Exit on error
set -e

# 0. Build Prerequisites
echo "Checking dependencies..."
if ! command -v make &> /dev/null; then
    echo "Make is not installed. Installing build-essential..."
    sudo apt-get update && sudo apt-get install -y build-essential
fi

if ! command -v dnsmasq &> /dev/null || ! test -r /usr/lib/ipxe/undionly.kpxe || ! command -v curl &> /dev/null || ! command -v python3 &> /dev/null; then
    echo "Installing netboot dependencies..."
    sudo apt-get update
    sudo apt-get install -y dnsmasq-base ipxe curl python3
fi

# 1. Stop existing services 
# (Critical: prevents "Text file busy" errors if binaries are currently running)
echo "Stopping services for update..."
sudo systemctl stop kvm-web kvm-usb kvm-stream kvm-nbd kvm-netboot kvm-boot-http 2>/dev/null || true

# 2. Compile the project
echo "Building project..."
# Optional: clean previous builds to ensure freshness
make clean 2>/dev/null || true 

# Run make
if ! make; then
    echo "❌ Build failed. Aborting installation."
    exit 1
fi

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
sudo cp system/kvm-boot-http.service /etc/systemd/system/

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
    if sudo grep -Eq '^NETBOOT_HTTP_HOST=[0-9.]+:8000$' /etc/pikvm/netboot.conf; then
        echo "Existing boot HTTP port 8000 is used by kvm-web. Set NETBOOT_HTTP_HOST to the boot IP on port 8001 to enable the isolated asset service."
        sudo systemctl disable --now kvm-boot-http 2>/dev/null || true
    else
        sudo systemctl enable kvm-boot-http && sudo systemctl restart kvm-boot-http
    fi
else
    sudo systemctl disable --now kvm-netboot 2>/dev/null || true
    sudo systemctl disable --now kvm-boot-http 2>/dev/null || true
fi

# 7. Final output
IP=$(hostname -I | awk '{print $1}')
echo "------------------------------------------------"
echo "Installation complete!"
echo " Access at http://$IP:8000"
echo "------------------------------------------------"
