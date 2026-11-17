# CircuitPython boot configuration for the input emulator.
# Runs once at power-up, before USB enumerates.
#
# The target should see only a keyboard and a mouse. The keyboard is declared a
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

usb_hid.enable((usb_hid.Device.KEYBOARD, usb_hid.Device.MOUSE), boot_device=1)
usb_midi.disable()

# Hold GP15 to ground at power-up to keep the CIRCUITPY drive and serial console
# for development. Otherwise hide them from the target.
maintenance = digitalio.DigitalInOut(board.GP15)
maintenance.switch_to_input(pull=digitalio.Pull.UP)
if maintenance.value:
    storage.disable_usb_drive()
    usb_cdc.disable()
