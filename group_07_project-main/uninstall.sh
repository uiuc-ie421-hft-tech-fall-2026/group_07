#!/bin/bash
set -uo pipefail

sudo systemctl stop kvm-usb
sudo systemctl disable kvm-usb

sudo systemctl stop kvm-stream
sudo systemctl disable kvm-stream

sudo systemctl stop kvm-web
sudo systemctl disable kvm-web

sudo systemctl stop kvm-nbd
sudo systemctl disable kvm-nbd

sudo systemctl stop kvm-netboot
sudo systemctl disable kvm-netboot

sudo rm -f /etc/systemd/system/kvm-usb.service
sudo rm -f /etc/systemd/system/kvm-stream.service
sudo rm -f /etc/systemd/system/kvm-web.service
sudo rm -f /etc/systemd/system/kvm-nbd.service
sudo rm -f /etc/systemd/system/kvm-netboot.service

sudo systemctl daemon-reload

# /opt/pikvm should be the link install.sh made. Remove the link only: never
# recursively delete whatever directory happens to be there.
PIKVM_LINK=${PIKVM_LINK:-/opt/pikvm}
if [[ -L "$PIKVM_LINK" ]]; then
    sudo rm -f -- "$PIKVM_LINK"
elif [[ -e "$PIKVM_LINK" ]]; then
    echo "$PIKVM_LINK is not a symlink; it was left in place." >&2
fi

echo "Pi-KVM uninstalled successfully."
