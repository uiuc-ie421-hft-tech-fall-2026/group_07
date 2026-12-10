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

sudo systemctl stop kvm-boot-http
sudo systemctl disable kvm-boot-http

sudo rm -f /etc/systemd/system/kvm-usb.service
sudo rm -f /etc/systemd/system/kvm-stream.service
sudo rm -f /etc/systemd/system/kvm-web.service
sudo rm -f /etc/systemd/system/kvm-nbd.service
sudo rm -f /etc/systemd/system/kvm-netboot.service
sudo rm -f /etc/systemd/system/kvm-boot-http.service

sudo systemctl daemon-reload

PIKVM_LINK=${PIKVM_LINK:-/opt/pikvm}
if [[ -L "$PIKVM_LINK" ]]; then
    sudo rm -f -- "$PIKVM_LINK"
elif [[ -e "$PIKVM_LINK" ]]; then
    echo "$PIKVM_LINK is not a symlink; it was left in place." >&2
fi

echo "Pi-KVM uninstalled successfully."
