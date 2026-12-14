sudo systemctl stop kvm-usb
sudo systemctl disable kvm-usb

sudo systemctl stop kvm-stream
sudo systemctl disable kvm-stream
sudo systemctl disable --now kvm-bmc-video 2>/dev/null || true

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
sudo rm -f /etc/systemd/system/kvm-bmc-video.service
sudo rm -f /etc/systemd/system/kvm-web.service
sudo rm -f /etc/systemd/system/kvm-nbd.service
sudo rm -f /etc/systemd/system/kvm-netboot.service
sudo rm -f /etc/systemd/system/kvm-boot-http.service
for service in kvm-hub kvm-hub-net; do
    sudo systemctl disable --now "$service" 2>/dev/null || true
    sudo rm -f "/etc/systemd/system/$service.service"
done
sudo rm -f /etc/avahi/services/kvm-hub.service

sudo systemctl stop kvm-monitor 2>/dev/null || true
sudo systemctl disable kvm-monitor 2>/dev/null || true
sudo rm -f /etc/systemd/system/kvm-monitor.service

# kvm-bmc hands the fans back to the BMC as it stops (ExecStopPost runs from /opt/pikvm),
# so it stops while the link is still there. Timers stop before the importers they start.
sudo systemctl disable --now kvm-bmc 2>/dev/null || true
sudo rm -f /etc/systemd/system/kvm-bmc.service
for unit in kvm-rescue-inventory kvm-rescue-edac kvm-rescue-clock; do
    sudo systemctl disable --now "$unit.timer" 2>/dev/null || true
    sudo systemctl disable --now "$unit.service" 2>/dev/null || true
    sudo rm -f "/etc/systemd/system/$unit.timer" "/etc/systemd/system/$unit.service"
done
sudo systemctl daemon-reload

# /opt/pikvm links to the checkout or release the services ran from. Remove the
# link only; a real directory there may hold the only copy of uploads or edits.
PIKVM_LINK=${PIKVM_LINK:-/opt/pikvm}
if [ -L "$PIKVM_LINK" ]; then
    sudo rm -f -- "$PIKVM_LINK"
elif [ -e "$PIKVM_LINK" ]; then
    echo "$PIKVM_LINK is not a symlink, so it was left in place; remove it yourself if nothing in it is needed." >&2
fi

echo "Pi-KVM uninstalled successfully."
