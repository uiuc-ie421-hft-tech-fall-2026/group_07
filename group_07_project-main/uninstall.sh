#!/bin/bash
cd "$(dirname "${BASH_SOURCE[0]}")"

# Every unit install.sh installs: the files in system/. All stop while /opt/pikvm is still
# there, since kvm-bmc hands the fans back to the BMC as it stops (ExecStopPost runs from it).
# Timers stop before the importers they start, and kvm-web and kvm-usb before the rest.
units=()
for file in system/*.timer; do units+=("${file##*/}"); done
units+=(kvm-web.service kvm-usb.service)
for file in system/*.service; do
    case "${file##*/}" in kvm-web.service|kvm-usb.service) ;; *) units+=("${file##*/}") ;; esac
done
for unit in "${units[@]}"; do
    sudo systemctl disable --now "$unit" 2>/dev/null || true
    sudo rm -f "/etc/systemd/system/$unit"
done
sudo rm -f /etc/avahi/services/kvm-hub.service
for file in system/tmpfiles.d/*.conf; do
    sudo rm -f "/etc/tmpfiles.d/${file##*/}"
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
