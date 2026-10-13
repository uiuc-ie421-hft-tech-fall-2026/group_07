#!/bin/bash

# Exit on error
set -e

# 0. Build Prerequisites
echo "Checking dependencies..."
if ! command -v make &> /dev/null; then
    echo "Make is not installed. Installing build-essential..."
    sudo apt-get update && sudo apt-get install -y build-essential
fi

# 1. Stop existing services 
# (Critical: prevents "Text file busy" errors if binaries are currently running)
echo "Stopping services for update..."
sudo systemctl stop kvm-web kvm-usb kvm-stream kvm-nbd 2>/dev/null || true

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

# 5. Install Systemd Services
echo "Installing systemd services..."
sudo cp system/kvm-stream.service /etc/systemd/system/
sudo cp system/kvm-usb.service /etc/systemd/system/
sudo cp system/kvm-web.service /etc/systemd/system/
sudo cp system/kvm-nbd.service /etc/systemd/system/

# 6. Reload Daemon and Start Services
echo "Starting services..."
sudo systemctl daemon-reload

# Restart services
sudo systemctl enable kvm-stream && sudo systemctl restart kvm-stream
sudo systemctl enable kvm-usb && sudo systemctl restart kvm-usb
sudo systemctl enable kvm-web && sudo systemctl restart kvm-web
sudo systemctl enable kvm-nbd && sudo systemctl restart kvm-nbd

# 7. Final output
IP=$(hostname -I | awk '{print $1}')
echo "------------------------------------------------"
echo "Installation complete!"
echo " Access at http://$IP:8000"
echo "------------------------------------------------"