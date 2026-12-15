# CircuitPython boot configuration for the input emulator.
# Runs once at power-up, before USB enumerates.
#
# The target should see only a keyboard and pointers. The keyboard is declared a
# boot device so firmware setup screens that speak only the HID boot protocol
# accept it.
#
# NOT YET RUN ON HARDWARE. See README.md before relying on it.

import board
import digitalio
import storage
import usb_cdc
import usb_hid
import usb_midi

# An absolute pointer (a tablet-style mouse) next to the relative one, so the
# console can place the cursor where it was clicked. Set to False if a target's
# firmware setup screen rejects the extra device; the hub then sees no absolute
# pointer in the status and the console keeps relative mode.
ABSOLUTE_POINTER = True

# Report ID 4 (the built-in keyboard and mouse use 1 and 2): buttons (5 bits and
# padding), X and Y 0..32767, wheel -127..127. Six bytes after the report ID.
ABSOLUTE_POINTER_DESCRIPTOR = bytes((
    0x05, 0x01,              # Usage Page (Generic Desktop)
    0x09, 0x02,              # Usage (Mouse)
    0xA1, 0x01,              # Collection (Application)
    0x85, 0x04,              #   Report ID (4)
    0x09, 0x01,              #   Usage (Pointer)
    0xA1, 0x00,              #   Collection (Physical)
    0x05, 0x09,              #     Usage Page (Button)
    0x19, 0x01,              #     Usage Minimum (1)
    0x29, 0x05,              #     Usage Maximum (5)
    0x15, 0x00,              #     Logical Minimum (0)
    0x25, 0x01,              #     Logical Maximum (1)
    0x95, 0x05,              #     Report Count (5)
    0x75, 0x01,              #     Report Size (1)
    0x81, 0x02,              #     Input (Data, Variable, Absolute)
    0x95, 0x01,              #     Report Count (1)
    0x75, 0x03,              #     Report Size (3)
    0x81, 0x01,              #     Input (Constant): padding
    0x05, 0x01,              #     Usage Page (Generic Desktop)
    0x09, 0x30,              #     Usage (X)
    0x09, 0x31,              #     Usage (Y)
    0x16, 0x00, 0x00,        #     Logical Minimum (0)
    0x26, 0xFF, 0x7F,        #     Logical Maximum (32767)
    0x75, 0x10,              #     Report Size (16)
    0x95, 0x02,              #     Report Count (2)
    0x81, 0x02,              #     Input (Data, Variable, Absolute)
    0x09, 0x38,              #     Usage (Wheel)
    0x15, 0x81,              #     Logical Minimum (-127)
    0x25, 0x7F,              #     Logical Maximum (127)
    0x75, 0x08,              #     Report Size (8)
    0x95, 0x01,              #     Report Count (1)
    0x81, 0x06,              #     Input (Data, Variable, Relative)
    0xC0,                    #   End Collection
    0xC0,                    # End Collection
))

devices = [usb_hid.Device.KEYBOARD, usb_hid.Device.MOUSE]
if ABSOLUTE_POINTER:
    # Must come after the relative mouse: code.py tells the two apart by order.
    devices.append(usb_hid.Device(report_descriptor=ABSOLUTE_POINTER_DESCRIPTOR, usage_page=0x01,
                                  usage=0x02, report_ids=(4,), in_report_lengths=(6,),
                                  out_report_lengths=(0,)))
usb_hid.enable(tuple(devices), boot_device=1)
usb_midi.disable()

# Hold GP15 to ground at power-up to keep the CIRCUITPY drive and serial console
# for development. Otherwise hide them from the target.
maintenance = digitalio.DigitalInOut(board.GP15)
maintenance.switch_to_input(pull=digitalio.Pull.UP)
if maintenance.value:
    storage.disable_usb_drive()
    usb_cdc.disable()
