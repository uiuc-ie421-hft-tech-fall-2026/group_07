#include "hid_link.hpp"

#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <iostream>
#include <string>
#include <termios.h>
#include <unistd.h>

namespace {
bool g_enabled = false;
int g_fd = -1;
std::string g_path;

uint8_t crc8(const uint8_t *data, size_t length) {
    uint8_t crc = 0;
    for (size_t i = 0; i < length; ++i) {
        crc ^= data[i];
        for (int bit = 0; bit < 8; ++bit) {
            crc = static_cast<uint8_t>((crc & 0x80) ? (crc << 1) ^ 0x07 : crc << 1);
        }
    }
    return crc;
}

bool open_link() {
    if (g_fd >= 0) return true;
    // Non-blocking so a stalled emulator can never hold up the control loop.
    int fd = open(g_path.c_str(), O_WRONLY | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return false;
    if (isatty(fd)) {
        struct termios tty{};
        if (tcgetattr(fd, &tty) != 0) { close(fd); return false; }
        cfmakeraw(&tty);
        cfsetispeed(&tty, B115200);
        cfsetospeed(&tty, B115200);
        tty.c_cflag |= CLOCAL | CREAD;
        tty.c_cflag &= ~static_cast<tcflag_t>(CRTSCTS | CSTOPB | PARENB);
        if (tcsetattr(fd, TCSANOW, &tty) != 0) { close(fd); return false; }
    }
    g_fd = fd;
    return true;
}

bool send(uint8_t type, const uint8_t *payload, size_t length) {
    if (!g_enabled || !open_link()) return false;
    std::vector<uint8_t> frame = hid_frame(type, payload, length);
    ssize_t written = write(g_fd, frame.data(), frame.size());
    if (written == static_cast<ssize_t>(frame.size())) return true;
    if (written < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return false;  // drop, keep the link
    // A partial frame or a hard error: reopen on the next send so framing restarts cleanly.
    close(g_fd);
    g_fd = -1;
    return false;
}
}  // namespace

std::vector<uint8_t> hid_frame(uint8_t type, const uint8_t *payload, size_t length) {
    std::vector<uint8_t> frame;
    frame.reserve(length + 4);
    frame.push_back(HID_FRAME_SYNC);
    frame.push_back(type);
    frame.push_back(static_cast<uint8_t>(length));
    for (size_t i = 0; i < length; ++i) frame.push_back(payload[i]);
    frame.push_back(crc8(frame.data() + 1, frame.size() - 1));
    return frame;
}

bool hid_uart_init() {
    const char *path = std::getenv("KVM_HID_UART");
    g_enabled = path && *path;
    if (!g_enabled) return false;
    g_path = path;
    if (!open_link()) {
        std::cerr << "Warning: input emulator link " << g_path << " is not available: "
                  << std::strerror(errno) << std::endl;
    } else {
        hid_uart_release_all();  // start from a known state after a hub restart
    }
    return true;
}

bool hid_uart_enabled() { return g_enabled; }

bool hid_uart_ready() { return g_enabled && open_link(); }

void hid_uart_close() {
    if (g_fd >= 0) {
        hid_uart_release_all();
        close(g_fd);
        g_fd = -1;
    }
}

bool hid_uart_keyboard(uint8_t modifiers, const uint8_t keys[6]) {
    uint8_t report[8] = {modifiers, 0, keys[0], keys[1], keys[2], keys[3], keys[4], keys[5]};
    return send(HID_FRAME_KEYBOARD, report, sizeof(report));
}

bool hid_uart_mouse(uint8_t buttons, int8_t dx, int8_t dy, int8_t wheel) {
    uint8_t report[4] = {buttons, static_cast<uint8_t>(dx), static_cast<uint8_t>(dy),
                         static_cast<uint8_t>(wheel)};
    return send(HID_FRAME_MOUSE, report, sizeof(report));
}

bool hid_uart_release_all() { return send(HID_FRAME_RELEASE_ALL, nullptr, 0); }

bool hid_uart_keepalive() { return send(HID_FRAME_KEEPALIVE, nullptr, 0); }
