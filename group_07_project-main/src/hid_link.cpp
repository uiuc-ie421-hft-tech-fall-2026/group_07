#include "hid_link.hpp"

#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <iostream>
#include <mutex>
#include <string>
#include <sys/stat.h>
#include <termios.h>
#include <unistd.h>

namespace {
constexpr size_t STATUS_LENGTH = 8;

// The control loop sends and polls; a hardware worker may ask whether input is ready.
std::mutex g_mutex;
bool g_enabled = false;
int g_fd = -1;
bool g_readable = false;  // a serial device, not a plain file standing in for one
std::string g_path;
std::vector<uint8_t> g_rx;  // received bytes not yet parsed
bool g_have_status = false;
HidEmulatorStatus g_status;
std::chrono::steady_clock::time_point g_status_at;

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

void close_link_locked() {
    if (g_fd >= 0) close(g_fd);
    g_fd = -1;
    g_rx.clear();  // a reopened line starts a new frame
}

bool open_link_locked() {
    if (g_fd >= 0) return true;
    // Non-blocking so a stalled emulator can never hold up the control loop.
    int fd = open(g_path.c_str(), O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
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
    struct stat info{};
    g_readable = fstat(fd, &info) == 0 && !S_ISREG(info.st_mode);
    g_fd = fd;
    return true;
}

bool send_locked(uint8_t type, const uint8_t *payload, size_t length) {
    if (!g_enabled || !open_link_locked()) return false;
    std::vector<uint8_t> frame = hid_frame(type, payload, length);
    ssize_t written = write(g_fd, frame.data(), frame.size());
    if (written == static_cast<ssize_t>(frame.size())) return true;
    if (written < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return false;  // drop, keep the link
    // A partial frame or a hard error: reopen on the next send so framing restarts cleanly.
    close_link_locked();
    return false;
}

bool send(uint8_t type, const uint8_t *payload, size_t length) {
    std::lock_guard<std::mutex> lock(g_mutex);
    return send_locked(type, payload, length);
}

// Status frames out of g_rx. Anything else (noise, a frame type this hub does
// not know, a bad checksum) is skipped one byte at a time, as on the emulator.
void parse_locked() {
    size_t position = 0;
    const size_t available = g_rx.size();
    while (position < available) {
        if (g_rx[position] != HID_FRAME_SYNC) { ++position; continue; }
        if (available - position < 3) break;  // header not complete yet
        if (g_rx[position + 1] != HID_FRAME_STATUS || g_rx[position + 2] != STATUS_LENGTH) {
            ++position;
            continue;
        }
        if (available - position < STATUS_LENGTH + 4) break;  // wait for the rest
        const uint8_t *body = g_rx.data() + position + 1;
        if (crc8(body, STATUS_LENGTH + 2) != body[STATUS_LENGTH + 2]) { ++position; continue; }
        const uint8_t *payload = body + 2;
        g_status.sequence = payload[0];
        g_status.flags = payload[1];
        g_status.leds = payload[2];
        g_status.version_major = payload[3];
        g_status.version_minor = payload[4];
        g_status.rx_errors = static_cast<uint16_t>(payload[5] | (payload[6] << 8));
        g_status_at = std::chrono::steady_clock::now();
        g_have_status = true;
        position += STATUS_LENGTH + 4;
    }
    g_rx.erase(g_rx.begin(), g_rx.begin() + static_cast<std::ptrdiff_t>(position));
}

void poll_locked() {
    if (!g_enabled || !open_link_locked() || !g_readable) return;
    uint8_t buffer[256];
    for (int reads = 0; reads < 16; ++reads) {  // bounded: a babbling line cannot hold the loop
        ssize_t count = read(g_fd, buffer, sizeof(buffer));
        if (count > 0) {
            g_rx.insert(g_rx.end(), buffer, buffer + count);
            parse_locked();
            if (static_cast<size_t>(count) < sizeof(buffer)) return;
            continue;
        }
        if (count < 0 && errno == EINTR) continue;
        if (count < 0 && errno != EAGAIN && errno != EWOULDBLOCK) close_link_locked();  // e.g. adapter unplugged
        return;
    }
}

bool status_locked(HidEmulatorStatus &status) {
    if (!g_have_status) return false;
    status = g_status;
    status.age_s = std::chrono::duration<double>(std::chrono::steady_clock::now() - g_status_at).count();
    return true;
}

// What the emulator side of the link looks like, most basic problem first.
const char *link_state_locked(const HidEmulatorStatus *status) {
    if (!open_link_locked()) return "closed";
    if (!status) return "no_status";
    if (status->age_s * 1000 > HID_STATUS_STALE_MS) return "stale";
    if (!(status->flags & HID_STATUS_USB_CONFIGURED)) return "not_enumerated";
    if (!(status->flags & HID_STATUS_HUB_HEARD)) return "not_receiving";
    return "ready";
}

const char *boolean(bool value) { return value ? "true" : "false"; }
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
    bool opened;
    {
        std::lock_guard<std::mutex> lock(g_mutex);
        opened = open_link_locked();
    }
    if (!opened) {
        std::cerr << "Warning: input emulator link " << g_path << " is not available: "
                  << std::strerror(errno) << std::endl;
    } else {
        hid_uart_release_all();  // start from a known state after a hub restart
    }
    return true;
}

bool hid_uart_enabled() { return g_enabled; }

bool hid_uart_port_open() {
    std::lock_guard<std::mutex> lock(g_mutex);
    return g_enabled && open_link_locked();
}

bool hid_uart_ready() {
    std::lock_guard<std::mutex> lock(g_mutex);
    if (!g_enabled) return false;
    poll_locked();
    HidEmulatorStatus status;
    const bool have = status_locked(status);
    return std::strcmp(link_state_locked(have ? &status : nullptr), "ready") == 0;
}

void hid_uart_close() {
    std::lock_guard<std::mutex> lock(g_mutex);
    if (g_fd >= 0) {
        send_locked(HID_FRAME_RELEASE_ALL, nullptr, 0);
        close_link_locked();
    }
}

void hid_uart_poll() {
    std::lock_guard<std::mutex> lock(g_mutex);
    poll_locked();
}

bool hid_uart_status(HidEmulatorStatus &status) {
    std::lock_guard<std::mutex> lock(g_mutex);
    return status_locked(status);
}

std::string hid_uart_observation_json() {
    std::lock_guard<std::mutex> lock(g_mutex);
    poll_locked();
    HidEmulatorStatus status;
    const bool have = status_locked(status);
    const char *state = link_state_locked(have ? &status : nullptr);
    std::string json = std::string("{\"transport\":\"uart\",\"ready\":") +
                       boolean(std::strcmp(state, "ready") == 0) + ",\"state\":\"" + state +
                       "\",\"emulator\":";
    if (!have) return json + "null}";
    char emulator[512];
    std::snprintf(emulator, sizeof(emulator),
                  "{\"firmware\":\"%u.%u\",\"status_age_s\":%.3f,\"sequence\":%u,"
                  "\"usb_configured\":%s,\"hears_hub\":%s,\"send_failed\":%s,\"absolute_pointer\":%s,"
                  "\"rx_errors\":%u,\"leds\":{\"num_lock\":%s,\"caps_lock\":%s,\"scroll_lock\":%s}}}",
                  status.version_major, status.version_minor, status.age_s, status.sequence,
                  boolean(status.flags & HID_STATUS_USB_CONFIGURED), boolean(status.flags & HID_STATUS_HUB_HEARD),
                  boolean(status.flags & HID_STATUS_SEND_FAILED), boolean(status.flags & HID_STATUS_ABSOLUTE),
                  status.rx_errors, boolean(status.leds & 0x01), boolean(status.leds & 0x02),
                  boolean(status.leds & 0x04));
    return json + emulator;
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

bool hid_uart_mouse_absolute(uint8_t buttons, uint16_t x, uint16_t y, int8_t wheel) {
    if (x > 32767) x = 32767;
    if (y > 32767) y = 32767;
    uint8_t report[6] = {buttons, static_cast<uint8_t>(x & 0xFF), static_cast<uint8_t>(x >> 8),
                         static_cast<uint8_t>(y & 0xFF), static_cast<uint8_t>(y >> 8),
                         static_cast<uint8_t>(wheel)};
    return send(HID_FRAME_MOUSE_ABSOLUTE, report, sizeof(report));
}

bool hid_uart_release_all() { return send(HID_FRAME_RELEASE_ALL, nullptr, 0); }

bool hid_uart_keepalive() { return send(HID_FRAME_KEEPALIVE, nullptr, 0); }
