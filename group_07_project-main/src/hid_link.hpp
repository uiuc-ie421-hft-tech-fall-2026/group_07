#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

// Serial link to the RP2040 input emulator (see docs/HID-LINK.md).
//
// When KVM_HID_UART names a serial device, keyboard and mouse reports are
// framed and written there instead of to the USB gadget endpoints on this
// board. The emulator replays them to the target and releases every key and
// button if the link goes quiet, so the hub sends a keepalive while idle.
// The emulator answers on the same line with status frames: whether the target
// has configured its USB device, the keyboard lock LEDs and its firmware version.

enum HidFrameType : uint8_t {
    HID_FRAME_KEYBOARD = 0x01,   // 8 bytes: modifiers, reserved, six key codes
    HID_FRAME_MOUSE = 0x02,      // 4 bytes: buttons, dx, dy, wheel
    HID_FRAME_RELEASE_ALL = 0x03,
    HID_FRAME_KEEPALIVE = 0x04,
    HID_FRAME_MOUSE_ABSOLUTE = 0x05,  // 6 bytes: buttons, x, y (0..32767, little-endian), wheel
    HID_FRAME_STATUS = 0x81,     // emulator -> hub, 8 bytes; see HidEmulatorStatus
};

constexpr uint8_t HID_FRAME_SYNC = 0xA5;
constexpr int HID_KEEPALIVE_MS = 250;
// The emulator reports every 500 ms; a status older than this is stale.
constexpr int HID_STATUS_STALE_MS = 1500;

// Flags in a status frame.
constexpr uint8_t HID_STATUS_USB_CONFIGURED = 0x01;  // the target configured the emulator's USB device
constexpr uint8_t HID_STATUS_HUB_HEARD = 0x02;       // the emulator receives the hub's frames
constexpr uint8_t HID_STATUS_SEND_FAILED = 0x04;     // its last HID report could not be sent
constexpr uint8_t HID_STATUS_ABSOLUTE = 0x08;        // it has an absolute pointer

struct HidEmulatorStatus {
    uint8_t sequence = 0;
    uint8_t flags = 0;
    uint8_t leds = 0;  // keyboard output report: bit 0 Num, 1 Caps, 2 Scroll Lock
    uint8_t version_major = 0;
    uint8_t version_minor = 0;
    uint16_t rx_errors = 0;  // hub frames the emulator dropped for a bad checksum
    double age_s = 0;        // since the frame arrived
};

// sync, type, length, payload, CRC-8 (polynomial 0x07) over type..payload.
std::vector<uint8_t> hid_frame(uint8_t type, const uint8_t *payload, size_t length);

// Opens KVM_HID_UART if it is set. Returns true when the UART transport is selected,
// even if the device could not be opened yet (hid_uart_port_open reports that).
bool hid_uart_init();
bool hid_uart_enabled();
// The hub's end of the link is open. Says nothing about the emulator.
bool hid_uart_port_open();
// The emulator reported recently that the target has configured its USB device
// and that it hears the hub. Firmware without the status channel is never ready.
bool hid_uart_ready();
void hid_uart_close();

// Reads any status frames waiting on the link, without blocking.
void hid_uart_poll();
// The last status frame on the current link, if one arrived since it opened.
bool hid_uart_status(HidEmulatorStatus &status);
// The "input" object of /api/agent/observation for the UART transport.
std::string hid_uart_observation_json();

// The three report functions below return true when the report's key or button
// state was written, or is held because the line is full (or something older is
// still waiting for it) and will be written later without another call. False
// means that state is lost: no UART transport, the link is closed or has just
// failed, or no absolute pointer. Relative motion and wheel steps of a held
// report are dropped either way. A held state can still be discarded afterwards,
// by a release-all, by losing the link or, for the absolute pointer, by losing
// the capability.
bool hid_uart_keyboard(uint8_t modifiers, const uint8_t keys[6]);
bool hid_uart_mouse(uint8_t buttons, int8_t dx, int8_t dy, int8_t wheel);
// x and y run from 0 (left, top) to 32767 (right, bottom) of the target's screen.
// Dropped unless a fresh firmware >=1.1 status attests to the absolute pointer.
bool hid_uart_mouse_absolute(uint8_t buttons, uint16_t x, uint16_t y, int8_t wheel);
// True only if written now. A release-all that was not is still retried.
bool hid_uart_release_all();
// True only if written now. Keepalives are never held.
bool hid_uart_keepalive();
