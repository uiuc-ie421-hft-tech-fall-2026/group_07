#!/bin/bash

# ==========================================
# PiKVM USB Gadget Initialization Script
# Fixed for Raspberry Pi OS Lite / Console
# ==========================================
#
# Any step that fails stops the script with a non-zero exit, so kvm-usb shows the failure
# instead of reporting a gadget that was never bound. USB_GADGET_ROOT, UDC_DIR and MODPROBE
# stand in for configfs, /sys/class/udc and modprobe in tests.
set -euo pipefail

GADGET_ROOT=${USB_GADGET_ROOT:-/sys/kernel/config/usb_gadget}
UDC_DIR=${UDC_DIR:-/sys/class/udc}
MODPROBE=${MODPROBE:-modprobe}
STORAGE_PROFILE=${USB_GADGET_STORAGE_PROFILE:-single}

case "$STORAGE_PROFILE" in
    single|dual) ;;
    *) echo "usb_gadget: USB_GADGET_STORAGE_PROFILE must be single or dual" >&2; exit 1 ;;
esac

# The gadget framework; a no-op when it is built into the kernel or already loaded.
"$MODPROBE" libcomposite
[ -d "$GADGET_ROOT" ] || { echo "usb_gadget: $GADGET_ROOT is missing (configfs not mounted?)" >&2; exit 1; }

# 1. Cleanup existing gadget if it exists. Each step may find nothing to undo.
if [ -d "$GADGET_ROOT/pikvm" ]; then
    cd "$GADGET_ROOT/pikvm" || exit 1

    # Unbind the gadget
    if [ -f UDC ]; then
        echo "" > UDC 2>/dev/null || true
    fi

    # Remove configuration links
    rm -f configs/c.1/hid.usb0 configs/c.1/hid.usb1 configs/c.1/mass_storage.usb0 configs/c.1/ncm.usb0 2>/dev/null || true

    # Remove functions
    rmdir functions/hid.usb0 2>/dev/null || true
    rmdir functions/hid.usb1 2>/dev/null || true
    rmdir functions/mass_storage.usb0/lun.1 2>/dev/null || true
    rmdir functions/mass_storage.usb0 2>/dev/null || true
    rmdir functions/ncm.usb0 2>/dev/null || true

    # Remove configuration
    rmdir configs/c.1/strings/0x409 2>/dev/null || true
    rmdir configs/c.1 2>/dev/null || true

    # Remove strings
    rmdir strings/0x409 2>/dev/null || true

    # Remove gadget
    cd "$GADGET_ROOT" || exit 1
    rmdir pikvm 2>/dev/null || true
fi

# 2. Create new gadget
cd "$GADGET_ROOT" || exit 1
mkdir -p pikvm
cd pikvm || exit 1

# 3. Define Device ID and Class
echo 0x1d6b > idVendor  # Linux Foundation
echo 0x0104 > idProduct # Multifunction Composite Gadget
echo 0x0100 > bcdDevice # v1.0.0
echo 0x0200 > bcdUSB    # USB2

# [FIX] Explicitly zero these so host enumerates interfaces individually
echo 0 > bDeviceClass
echo 0 > bDeviceSubClass
echo 0 > bDeviceProtocol

# 4. Define Strings
mkdir -p strings/0x409
echo "fedcba98765432-v3" > strings/0x409/serialnumber
echo "PiKVM" > strings/0x409/manufacturer
echo "Composite KVM Device" > strings/0x409/product

# 5. Create Configuration
mkdir -p configs/c.1/strings/0x409
echo "Config 1: Keyboard, Mouse, Mass Storage" > configs/c.1/strings/0x409/configuration
echo 250 > configs/c.1/MaxPower
# [FIX] Add Remote Wakeup support (0xa0 = Bus Powered + Remote Wakeup)
echo 0xa0 > configs/c.1/bmAttributes

# 6. Keyboard Function (Boot Interface: ENABLED)
# We keep this as Boot Interface so it works in BIOS
mkdir -p functions/hid.usb0
echo 1 > functions/hid.usb0/protocol
echo 1 > functions/hid.usb0/subclass
echo 8 > functions/hid.usb0/report_length
echo -ne \\x05\\x01\\x09\\x06\\xa1\\x01\\x05\\x07\\x19\\xe0\\x29\\xe7\\x15\\x00\\x25\\x01\\x75\\x01\\x95\\x08\\x81\\x02\\x95\\x01\\x75\\x08\\x81\\x03\\x95\\x05\\x75\\x01\\x05\\x08\\x19\\x01\\x29\\x05\\x91\\x02\\x95\\x01\\x75\\x03\\x91\\x03\\x95\\x06\\x75\\x08\\x15\\x00\\x25\\x65\\x05\\x07\\x19\\x00\\x29\\x65\\x81\\x00\\xc0 > functions/hid.usb0/report_desc
ln -s functions/hid.usb0 configs/c.1/

# 7. Mouse Function (Boot Interface: DISABLED)
# [FIX] Protocol and Subclass set to 0 to prevent conflict with Lite OS
mkdir -p functions/hid.usb1
echo 0 > functions/hid.usb1/protocol
echo 0 > functions/hid.usb1/subclass
echo 4 > functions/hid.usb1/report_length
echo -ne \\x05\\x01\\x09\\x02\\xa1\\x01\\x09\\x01\\xa1\\x00\\x05\\x09\\x19\\x01\\x29\\x03\\x15\\x00\\x25\\x01\\x95\\x03\\x75\\x01\\x81\\x02\\x95\\x01\\x75\\x05\\x81\\x01\\x05\\x01\\x09\\x30\\x09\\x31\\x09\\x38\\x15\\x81\\x25\\x7f\\x75\\x08\\x95\\x03\\x81\\x06\\xc0\\xc0 > functions/hid.usb1/report_desc
ln -s functions/hid.usb1 configs/c.1/

# 8. Mass Storage Function
# configfs makes lun.0 with the function; -p leaves it as it is.
mkdir -p functions/mass_storage.usb0/lun.0
echo 1 > functions/mass_storage.usb0/stall
echo 0 > functions/mass_storage.usb0/lun.0/cdrom
echo 0 > functions/mass_storage.usb0/lun.0/ro
echo 1 > functions/mass_storage.usb0/lun.0/removable 
echo "" > functions/mass_storage.usb0/lun.0/file
if [ "$STORAGE_PROFILE" = dual ]; then
    # The opt-in prototype presents both media as read-only. It adds no USB
    # endpoints; the second LUN is a SCSI-level descriptor difference.
    echo 1 > functions/mass_storage.usb0/lun.0/ro
    mkdir -p functions/mass_storage.usb0/lun.1
    echo 0 > functions/mass_storage.usb0/lun.1/cdrom
    echo 1 > functions/mass_storage.usb0/lun.1/ro
    echo 1 > functions/mass_storage.usb0/lun.1/removable
    echo "" > functions/mass_storage.usb0/lun.1/file
fi
ln -s functions/mass_storage.usb0 configs/c.1/

# 9. Enable Gadget on exactly one controller, the first. A busy controller fails the write.
UDC_NAME=$(ls -1 "$UDC_DIR" 2>/dev/null | head -n 1 || true)
[ -n "$UDC_NAME" ] || { echo "usb_gadget: no USB device controller in $UDC_DIR" >&2; exit 1; }
echo "$UDC_NAME" > UDC

echo "USB Gadget configured successfully"
echo "Keyboard: Boot Protocol (BIOS safe)"
echo "Mouse: HID Protocol (Lite OS safe)"
echo "Mass Storage: Ready"
