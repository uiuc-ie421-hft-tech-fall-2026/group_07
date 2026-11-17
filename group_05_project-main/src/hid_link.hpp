#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

// Serial link to the RP2040 input emulator (see docs/HID-LINK.md).
//
// When KVM_HID_UART names a serial device, keyboard and mouse reports are
// framed and written there instead of to the USB gadget endpoints on this
// board. The emulator replays them to the target and releases every key and
// button if the link goes quiet, so the hub sends a keepalive while idle.

enum HidFrameType : uint8_t {
    HID_FRAME_KEYBOARD = 0x01,   // 8 bytes: modifiers, reserved, six key codes
    HID_FRAME_MOUSE = 0x02,      // 4 bytes: buttons, dx, dy, wheel
    HID_FRAME_RELEASE_ALL = 0x03,
    HID_FRAME_KEEPALIVE = 0x04,
};

constexpr uint8_t HID_FRAME_SYNC = 0xA5;
constexpr int HID_KEEPALIVE_MS = 250;

// sync, type, length, payload, CRC-8 (polynomial 0x07) over type..payload.
std::vector<uint8_t> hid_frame(uint8_t type, const uint8_t *payload, size_t length);

// Opens KVM_HID_UART if it is set. Returns true when the UART transport is selected,
// even if the device could not be opened yet (hid_uart_ready reports that).
bool hid_uart_init();
bool hid_uart_enabled();
bool hid_uart_ready();
void hid_uart_close();

bool hid_uart_keyboard(uint8_t modifiers, const uint8_t keys[6]);
bool hid_uart_mouse(uint8_t buttons, int8_t dx, int8_t dy, int8_t wheel);
bool hid_uart_release_all();
bool hid_uart_keepalive();
