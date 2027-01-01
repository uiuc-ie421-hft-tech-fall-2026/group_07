#include "hid_link.hpp"

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <iostream>
#include <mutex>
#include <sstream>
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
uint8_t g_absolute_buttons = 0;  // buttons in the last absolute report accepted for the wire
bool g_release_pending = false;  // an all-up was requested but has not provably reached the wire
// State reports that found the line full: the newest of each type, in the order the states changed.
struct HeldReport {
    uint8_t type;
    std::vector<uint8_t> payload;
};
std::vector<HeldReport> g_held;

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

enum class FrameWrite { written, full, failed };

FrameWrite write_frame(int fd, uint8_t type, const uint8_t *payload, size_t length) {
    std::vector<uint8_t> frame = hid_frame(type, payload, length);
    ssize_t written = write(fd, frame.data(), frame.size());
    if (written == static_cast<ssize_t>(frame.size())) return FrameWrite::written;
    if (written < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return FrameWrite::full;
    return FrameWrite::failed;  // a partial frame cannot be completed without corrupting framing
}

void close_link_locked() {
    if (g_fd >= 0) close(g_fd);
    g_fd = -1;
    g_rx.clear();  // a reopened line starts a new frame
    g_held.clear();  // input from before the loss is never replayed
    // Whatever the old link proved about firmware and pressed buttons ended
    // with the file descriptor. A fast replug must earn both back.
    g_have_status = false;
    g_absolute_buttons = 0;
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
    // Release is the first frame on every newly opened link. If it cannot be
    // written, input is not allowed to overtake it; the next attempt opens and
    // tries the release again.
    if (write_frame(fd, HID_FRAME_RELEASE_ALL, nullptr, 0) != FrameWrite::written) {
        close(fd);
        return false;
    }
    g_release_pending = false;
    g_absolute_buttons = 0;
    struct stat info{};
    g_readable = fstat(fd, &info) == 0 && !S_ISREG(info.st_mode);
    g_fd = fd;
    return true;
}

bool flush_release_locked();

// What became of a report: on the wire, waiting for room, or gone.
enum class Delivery { written, held, lost };

// Keeps what a report that found the line full says about keys and buttons, so
// that a release is not lost. Relative motion and wheel steps are dropped.
Delivery hold_locked(uint8_t type, const uint8_t *payload, size_t length) {
    if (type == HID_FRAME_KEEPALIVE || type == HID_FRAME_RELEASE_ALL) return Delivery::lost;
    std::vector<uint8_t> state(payload, payload + length);
    if (type == HID_FRAME_MOUSE) std::fill(state.begin() + 1, state.end(), 0);
    if (type == HID_FRAME_MOUSE_ABSOLUTE) state.back() = 0;
    for (auto held = g_held.begin(); held != g_held.end(); ++held) {
        if (held->type != type) continue;
        // Moving the pointer does not change when its buttons last changed.
        const bool same = type == HID_FRAME_KEYBOARD ? held->payload == state : held->payload[0] == state[0];
        if (same) {
            held->payload = state;
            return Delivery::held;
        }
        g_held.erase(held);
        break;
    }
    g_held.push_back({type, state});
    return Delivery::held;
}

bool absolute_pointer_capable_locked();

// Writes the held reports, oldest first. False while any is still waiting.
bool flush_held_locked() {
    while (!g_held.empty()) {
        const HeldReport &held = g_held.front();
        const bool absolute = held.type == HID_FRAME_MOUSE_ABSOLUTE;
        if (!absolute || absolute_pointer_capable_locked()) {
            FrameWrite result = write_frame(g_fd, held.type, held.payload.data(), held.payload.size());
            if (result == FrameWrite::failed) close_link_locked();
            if (result != FrameWrite::written) return false;
            if (absolute) g_absolute_buttons = held.payload[0];
        }
        g_held.erase(g_held.begin());
    }
    return true;
}

Delivery send_locked(uint8_t type, const uint8_t *payload, size_t length) {
    if (!g_enabled) return Delivery::lost;
    // Release is a state transition, not another sample in the input stream.
    // Input may not overtake a release, or an older report, that is still waiting for serial space.
    if (type != HID_FRAME_RELEASE_ALL && (!flush_release_locked() || !flush_held_locked())) {
        return g_fd >= 0 ? hold_locked(type, payload, length) : Delivery::lost;
    }
    if (!open_link_locked()) return Delivery::lost;
    FrameWrite result = write_frame(g_fd, type, payload, length);
    if (result == FrameWrite::written) return Delivery::written;
    // A held report is retried by the next send, at the latest a keepalive.
    if (result == FrameWrite::full) return hold_locked(type, payload, length);
    close_link_locked();  // a hard error or a partial frame: framing restarts on reopen
    return Delivery::lost;
}

bool send(uint8_t type, const uint8_t *payload, size_t length) {
    std::lock_guard<std::mutex> lock(g_mutex);
    return send_locked(type, payload, length) != Delivery::lost;
}

// Unlike an input report, a release is a state transition rather than a stream
// sample. Dropping it because the serial buffer is momentarily full would leave
// the old state held while later keepalives suppress the firmware watchdog, so
// it is retried until one complete frame is accepted by the wire.
bool flush_release_locked() {
    if (!g_release_pending) return true;
    if (send_locked(HID_FRAME_RELEASE_ALL, nullptr, 0) != Delivery::written) return false;
    g_release_pending = false;
    g_absolute_buttons = 0;
    return true;
}

bool request_release_locked() {
    g_held.clear();  // the release overrides every report still waiting
    g_release_pending = true;
    return flush_release_locked();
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

bool firmware_at_least(const HidEmulatorStatus &status, uint8_t major, uint8_t minor) {
    return status.version_major > major ||
           (status.version_major == major && status.version_minor >= minor);
}

// An absolute position is meaningful only on firmware that has attested to
// the extra HID device. The attestation must be fresh: a stale or pre-loss
// status is diagnostic evidence, never permission to keep using a capability
// the current emulator may not have. Hold g_mutex.
bool absolute_pointer_capable_locked() {
    HidEmulatorStatus status;
    if (!status_locked(status)) return false;
    if (status.age_s * 1000 > HID_STATUS_STALE_MS) return false;
    return (status.flags & HID_STATUS_ABSOLUTE) != 0 && firmware_at_least(status, 1, 1);
}

// If a button-down absolute report reached the wire but the capability is no
// longer current, use the positionless release-all rather than an absolute
// report the current emulator has not attested to. Retrying on every poll is
// deliberate: a transiently full serial buffer must not make the release lost.
void release_held_absolute_if_uncertain_locked() {
    // One request is enough: asking again would discard input newer than the release.
    if (g_release_pending || !g_absolute_buttons || absolute_pointer_capable_locked()) return;
    request_release_locked();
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

// Evidence fields are tri-state where the hardware cannot answer. Null means
// unknown; false is only used for a measured or structurally certain negative.
std::string nullable_boolean(bool known, bool value) {
    return known ? boolean(value) : "null";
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
    bool opened;
    {
        std::lock_guard<std::mutex> lock(g_mutex);
        opened = open_link_locked();
    }
    if (!opened) {
        std::cerr << "Warning: input emulator link " << g_path << " is not available: "
                  << std::strerror(errno) << std::endl;
    }  // opening the link already wrote release-all as its first frame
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
        request_release_locked();
        close_link_locked();
    }
}

void hid_uart_poll() {
    std::lock_guard<std::mutex> lock(g_mutex);
    poll_locked();
    release_held_absolute_if_uncertain_locked();
    flush_release_locked();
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
    const bool ready = std::strcmp(state, "ready") == 0;
    const bool closed = std::strcmp(state, "closed") == 0;
    const bool fresh = have && status.age_s * 1000 <= HID_STATUS_STALE_MS;
    const bool usb_configured = fresh && (status.flags & HID_STATUS_USB_CONFIGURED) != 0;

    // The last valid frame stays visible after it goes stale, but only a fresh
    // frame says anything about the target's current USB state. In particular,
    // usb_configured=false is an enumeration report, not proof that no cable is
    // attached, so host attachment is unknown unless enumeration is positive.
    const char *host_state = !fresh ? "unknown" : usb_configured ? "configured" : "not configured";
    const std::string host_attached = nullable_boolean(fresh && usb_configured, true);
    const std::string host_configured = nullable_boolean(fresh, usb_configured);
    const std::string host_suspended = "null";  // the firmware status has no suspend bit

    // transport_ready is end-to-end transport readiness only. It is never an
    // observed keystroke or pointer movement on the target. No fresh emulator
    // status makes readiness unknown rather than evidence of failure.
    std::string transport_ready;
    if (closed) transport_ready = "false";
    else if (ready) transport_ready = "true";
    else if (!fresh) transport_ready = "null";
    else transport_ready = "false";

    std::string emulator_json = "null";
    if (have) {
        char emulator[512];
        std::snprintf(emulator, sizeof(emulator),
                      "{\"firmware\":\"%u.%u\",\"status_age_s\":%.3f,\"sequence\":%u,"
                      "\"usb_configured\":%s,\"hears_hub\":%s,\"send_failed\":%s,\"absolute_pointer\":%s,"
                      "\"rx_errors\":%u,\"leds\":{\"num_lock\":%s,\"caps_lock\":%s,\"scroll_lock\":%s}}",
                      status.version_major, status.version_minor, status.age_s, status.sequence,
                      boolean(status.flags & HID_STATUS_USB_CONFIGURED), boolean(status.flags & HID_STATUS_HUB_HEARD),
                      boolean(status.flags & HID_STATUS_SEND_FAILED), boolean(status.flags & HID_STATUS_ABSOLUTE),
                      status.rx_errors, boolean(status.leds & 0x01), boolean(status.leds & 0x02),
                      boolean(status.leds & 0x04));
        emulator_json = emulator;
    }

    std::ostringstream json;
    json << "{\"transport\":\"uart\",\"ready\":" << boolean(ready)
         << ",\"state\":\"" << state << "\",\"emulator\":" << emulator_json
         << ",\"evidence\":{"
         << "\"transport\":\"uart\","
         << "\"configured_binding\":{\"state\":\"selected\",\"controller_available\":null},"
         << "\"host_attachment\":{\"state\":\"" << host_state << "\",\"attached\":" << host_attached
         << ",\"configured\":" << host_configured << ",\"suspended\":" << host_suspended << "},"
         << "\"local_transport\":{\"open\":" << boolean(!closed) << "},"
         << "\"transport_ready\":" << transport_ready << ","
         << "\"last_valid_emulator_report\":" << emulator_json << ","
         << "\"target_effect\":{\"keystroke\":\"unobserved\",\"evidence\":null}"
         << "}}";
    return json.str();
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
    std::lock_guard<std::mutex> lock(g_mutex);
    poll_locked();
    if (!absolute_pointer_capable_locked()) {
        release_held_absolute_if_uncertain_locked();
        return false;
    }
    const Delivery delivery = send_locked(HID_FRAME_MOUSE_ABSOLUTE, report, sizeof(report));
    // g_absolute_buttons is what the emulator has; a held report updates it when written.
    if (delivery == Delivery::written) g_absolute_buttons = buttons;
    return delivery != Delivery::lost;
}

bool hid_uart_release_all() {
    std::lock_guard<std::mutex> lock(g_mutex);
    return request_release_locked();
}

bool hid_uart_keepalive() { return send(HID_FRAME_KEEPALIVE, nullptr, 0); }
