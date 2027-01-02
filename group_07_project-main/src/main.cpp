#include "vendor/mongoose.h"
#include "kvm_server.hpp" 
#include "upload_access.hpp"
#include "upload_storage.hpp"
#include "upload_worker.hpp"
#include "auth.hpp"
#include "audit.hpp"
#include "boot_report.hpp"
#include "gpio.hpp"
#include "netboot.hpp"
#include "iscsi.hpp"
#include "memory_findings.hpp"
#include "bmc_proxy.hpp"
#include "thermal_camera.hpp"
#include "inventory.hpp"
#include "experiment_report.hpp"
#include "component_map.hpp"
#include "hid_link.hpp"
#include "deferred.hpp"
#include "vendor/cJSON.h"

#include <chrono>
#include <cctype>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <memory>
#include <mutex>
#include <thread>
#include <cerrno>
#include <csignal>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <poll.h>
#include <iostream>
#include <fstream>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <dirent.h>
#include <map>
#include <set>
#include <vector>
#include <algorithm>
#include <sstream> 
#include <cstdlib>

// --- Network Headers ---
#include <ifaddrs.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <net/if.h>

// --- Configuration ---

static const char *s_root_dir  = "web";         
static const char *s_upload_dir = "uploads";    
static const char *s_config_file = "config/gpio_pinout.conf";
// Deployment-specific wiring is local state, never release content. When this
// file exists it is the only pinout read; when it does not, the packaged
// disabled defaults above apply. KVM_GPIO_PINOUT_OVERRIDE exists so tests and
// nonstandard offline layouts can point at an isolated local file.
static const char *s_local_config_file = "/etc/kvm/gpio_pinout.conf";

static const char *s_usb_lun_file = "/sys/kernel/config/usb_gadget/pikvm/functions/mass_storage.usb0/lun.0/file";
// Present once kvm-usb has set the gadget up; it binds the gadget to the board's UDC.
static const char *s_usb_udc_file = "/sys/kernel/config/usb_gadget/pikvm/UDC";

// Capability flags describe configuration on this machine, not successful target-side probes.
// Read on each request so profile and Hub settings changes do not need a web restart.
static std::string capability_setting(const char *path, const char *key) {
    std::ifstream file(path);
    std::string line;
    std::string found;
    while (std::getline(file, line)) {
        const auto start = line.find_first_not_of(" \t");
        if (start == std::string::npos || line[start] == '#') continue;
        line.erase(0, start);
        const auto equals = line.find('=');
        if (equals == std::string::npos) continue;
        const auto key_end = line.find_last_not_of(" \t", equals - 1);
        if (key_end == std::string::npos || line.substr(0, key_end + 1) != key) continue;
        std::string value = line.substr(equals + 1);
        const auto value_start = value.find_first_not_of(" \t");
        value = value_start == std::string::npos ? "" : value.substr(value_start);
        const auto end = value.find_last_not_of(" \t\r");
        found = end == std::string::npos ? "" : value.substr(0, end + 1);
    }
    return found;
}

static bool usb_ncm_configured() {
    const char *override = std::getenv("KVM_USB_GADGET_ROOT");
    const std::string root = override ? override : "/sys/kernel/config/usb_gadget/pikvm";
    struct stat st{};
    if (lstat((root + "/configs/c.1/ncm.usb0").c_str(), &st) != 0 || !S_ISLNK(st.st_mode)) return false;
    std::ifstream udc(root + "/UDC");
    std::string binding;
    return static_cast<bool>(udc >> binding);  // linked but unbound is not configured for use
}

static bool agent_configured() {
    const char *override = std::getenv("KVM_AGENT_CONF");
    const std::string provider = capability_setting(override ? override : "/etc/kvm/agent.conf", "PROVIDER");
    return !provider.empty() && provider != "off";
}

static bool wireguard_configured() {
    const char *override = std::getenv("KVM_UPLINK_CONF");
    const char *path = override ? override : "/etc/kvm/uplink.conf";
    return capability_setting(path, "ENABLE") == "1" && !capability_setting(path, "TARGET").empty();
}

static volatile std::sig_atomic_t s_running = 1;
static void stop_server(int) { s_running = 0; }

// Global HID file descriptors. set_usb_image closes and reopens them on a
// worker thread while the event loop writes reports, so both sides hold this.
int g_kybd_fd = -1;
int g_mouse_fd = -1;
static std::mutex s_hid_fd_mutex;
// Also under s_hid_fd_mutex: whether set_usb_image has the endpoints closed, and
// whether each endpoint has ever opened. The second pair never resets, so every
// switch that loses an endpoint says so until the endpoint is back.
static bool s_hid_switching = false;
static bool s_hid_seen_keyboard = false;
static bool s_hid_seen_mouse = false;
// One gadget rebind at a time: mounts from the API worker and the NBD threads.
static std::mutex s_usb_mutex;
// The media this server last wrote to the LUN ("" for none), under s_usb_mutex.
static std::string s_usb_media;

// Global GPIO Config
GpioConfig g_gpio;

static bool path_present(const char *path) {
    struct stat st {};
    return path && path[0] && lstat(path, &st) == 0;
}

static const char *gpio_override_path() {
    const char *custom = std::getenv("KVM_GPIO_PINOUT_OVERRIDE");
    return custom && custom[0] ? custom : s_local_config_file;
}

// Choose the complete pinout before any line is initialized. A present local
// override wins wholesale: merging it with packaged lines could substitute a
// line the operator did not choose. If the chosen file is malformed, every
// pin remains disabled rather than falling back to another mapping.
static void gpio_configure_at_startup() {
    const char *override_path = gpio_override_path();
    const bool use_override = path_present(override_path);
    const char *path = use_override ? override_path : s_config_file;
    const char *source = use_override ? "local override" : "packaged default";
    bool valid = true;

    if (!path_present(path)) {
        if (use_override) {
            // It was present when selected and then disappeared or became a
            // broken link. Never treat that race as permission to use packaged pins.
            valid = false;
        } else {
            std::cerr << "Warning: Could not open " << path
                      << ". No GPIO pins are configured." << std::endl;
            g_gpio = GpioConfig{};
        }
    } else {
        valid = gpio_load_config(path, &g_gpio);
    }

    if (!valid) {
        g_gpio = GpioConfig{};
        std::cerr << "GPIO config error: " << source << " at " << path
                  << " rejected; all GPIO controls are disabled" << std::endl;
        return;
    }
    std::cout << "GPIO config source: " << source << " (" << path << ")" << std::endl;
    gpio_init_pins(g_gpio);
}

static bool body_is_json_object(const struct mg_str &body) {
    size_t i = 0;
    while (i < body.len && (body.buf[i] == ' ' || body.buf[i] == '\t' ||
                            body.buf[i] == '\r' || body.buf[i] == '\n')) {
        i++;
    }
    return i < body.len && body.buf[i] == '{';
}

// HTTP mount and delete requests only accept plain upload names
// (upload_name_is_safe, as uploads do), so a request can never name a path
// outside the upload directory, an upload still in progress, or reach the shell.
// set_usb_image keeps its own /dev handling for the internal NBD path.

// A JSON string literal, quoted and escaped.
static std::string json_string(const std::string &value) {
    cJSON *item = cJSON_CreateString(value.c_str());
    char *printed = item ? cJSON_PrintUnformatted(item) : nullptr;
    std::string result = printed ? printed : "\"\"";
    if (printed) cJSON_free(printed);
    cJSON_Delete(item);
    return result;
}

// The host part of an authority or Origin URL, lowercased, without port or brackets.
static std::string host_only(const std::string &value) {
    std::string host = value;
    size_t scheme = host.find("://");
    if (scheme != std::string::npos) host = host.substr(scheme + 3);
    size_t slash = host.find('/');
    if (slash != std::string::npos) host = host.substr(0, slash);
    if (!host.empty() && host.front() == '[') {
        size_t close = host.find(']');
        host = close != std::string::npos ? host.substr(1, close - 1) : host.substr(1);
    } else {
        size_t colon = host.rfind(':');
        if (colon != std::string::npos) host = host.substr(0, colon);
    }
    for (char &ch : host) ch = static_cast<char>(tolower(static_cast<unsigned char>(ch)));
    return host;
}

// Cross-site WebSocket hijacking rides the browser's cookies. SameSite=Strict is the
// primary defense; in depth, a browser upgrade whose Origin names another site than
// the one it connected to is never legitimate here. Non-browser clients carry no
// Origin and are unaffected — explicit actors need no CSRF protection.
static bool ws_origin_matches_host(struct mg_http_message *hm) {
    struct mg_str *origin = mg_http_get_header(hm, "Origin");
    if (origin == NULL || origin->len == 0) return true;
    struct mg_str *host = mg_http_get_header(hm, "X-Forwarded-Host");
    if (host == NULL) host = mg_http_get_header(hm, "Host");
    if (host == NULL) return true;
    return host_only(std::string(origin->buf, origin->len)) == host_only(std::string(host->buf, host->len));
}

static void reply_json_error(struct mg_connection *c, int status, const char *err,
                             const char *msg) {
    mg_http_reply(c, status, "Content-Type: application/json\r\n",
                  "{\"error\":\"%s\",\"message\":\"%s\"}\n", err, msg);
}

static bool gpio_power_pulse(const char *audit_user) {
    bool ok = gpio_pulse_low(g_gpio, g_gpio.power_pin, g_gpio.power_press_ms);
    audit_log(audit_user, "power", "pulse", "gpio", ok ? "ok" : "error");
    return ok;
}

// --- Power LED sampling ---
// One reading takes five samples over about 100 ms. Status polls must not stall
// keyboard and mouse traffic for that long, so while anyone has asked in the
// last 10 s a background thread refreshes the reading every second. A request
// that finds no reading from the last 3 s samples inline once, as before.
// Interlocks (CMOS clear, power on/off/cycle) always take their own fresh reading.
static std::mutex s_led_mutex;
static std::condition_variable s_led_wake;
static PowerStateResult s_led_latest;
static uint64_t s_led_sampled_ms = 0;
static uint64_t s_led_demand_ms = 0;
static bool s_led_refresh = false;
static bool s_led_stop = false;
static std::thread s_led_thread;

static bool power_led_demand_recent(uint64_t now) {
    return s_led_demand_ms != 0 && now - s_led_demand_ms < 10000;
}

static PowerStateResult power_led_current() {
    {
        std::lock_guard<std::mutex> lock(s_led_mutex);
        const uint64_t now = mg_millis();
        s_led_demand_ms = now;
        if (s_led_sampled_ms != 0 && now - s_led_sampled_ms <= 3000) return s_led_latest;
    }
    PowerStateResult fresh = gpio_read_power_state(g_gpio);
    std::lock_guard<std::mutex> lock(s_led_mutex);
    s_led_latest = fresh;
    s_led_sampled_ms = mg_millis();
    return fresh;
}

// After a power action: refresh soon if someone is watching, else forget the
// old reading so the next request samples fresh.
static void power_led_changed() {
    std::lock_guard<std::mutex> lock(s_led_mutex);
    if (s_led_thread.joinable() && power_led_demand_recent(mg_millis())) {
        s_led_refresh = true;
        s_led_wake.notify_all();
    } else {
        s_led_sampled_ms = 0;
    }
}

static void power_led_sampler() {
    std::unique_lock<std::mutex> lock(s_led_mutex);
    while (!s_led_stop) {
        s_led_wake.wait_for(lock, std::chrono::seconds(1),
                            [] { return s_led_stop || s_led_refresh; });
        if (s_led_stop) break;
        const bool wanted = s_led_refresh || power_led_demand_recent(mg_millis());
        s_led_refresh = false;
        if (!wanted) continue;
        lock.unlock();
        PowerStateResult reading = gpio_read_power_state(g_gpio);
        lock.lock();
        s_led_latest = reading;
        s_led_sampled_ms = mg_millis();
    }
}

static void power_led_start() {
    if (!g_gpio.power_led_pin.configured()) return;  // Readings are immediate "unknown".
    s_led_thread = std::thread(power_led_sampler);
}

static void power_led_stop() {
    if (!s_led_thread.joinable()) return;
    {
        std::lock_guard<std::mutex> lock(s_led_mutex);
        s_led_stop = true;
    }
    s_led_wake.notify_all();
    s_led_thread.join();
}

// --- Slow hardware actions ---
// Pulses, the power-cycle settle and USB rebinding run on a worker thread (see
// deferred.hpp), one at a time. A second action while one runs gets 409 busy.
struct ActionReply {
    int status = 200;
    std::string body;
};

static ActionReply action_ok(const std::string &json) { return {200, json + "\n"}; }

static ActionReply action_error(int status, const char *err, const char *msg) {
    return {status, std::string("{\"error\":\"") + err + "\",\"message\":\"" + msg + "\"}\n"};
}

static void run_hardware_action(struct mg_connection *c, const std::string &label,
                                std::function<ActionReply()> action) {
    auto reply = std::make_shared<ActionReply>();
    DeferredStart started = deferred_hardware(
        c, label, [reply, action] { *reply = action(); },
        [reply](struct mg_connection *conn) {
            if (conn) {
                mg_http_reply(conn, reply->status, "Content-Type: application/json\r\n",
                              "%s", reply->body.c_str());
            }
        });
    if (started != DeferredStart::Started) {
        const std::string running = deferred_hardware_label();
        const std::string message = (running.empty() ? std::string("another action") : running) +
                                    " is still in progress";
        mg_http_reply(c, 409, "Content-Type: application/json\r\n",
                      "{\"error\":\"busy\",\"message\":%s,\"running\":%s}\n",
                      json_string(message).c_str(), json_string(running).c_str());
    }
}

static ActionReply power_pulse_reply(const std::string &user, const char *ok_json) {
    if (!g_gpio.power_pin.configured()) return action_error(503, "not_configured", "POWER_PIN not set");
    if (!gpio_power_pulse(user.c_str())) return action_error(500, "gpio_error", "power pulse failed");
    power_led_changed();
    return action_ok(ok_json);
}

// --- Helper: Get Local IP Address ---
std::string get_server_ip() {
    struct ifaddrs *ifAddrStruct = NULL;
    struct ifaddrs *ifa = NULL;
    std::string ip = "0.0.0.0";

    getifaddrs(&ifAddrStruct);

    for (ifa = ifAddrStruct; ifa != NULL; ifa = ifa->ifa_next) {
        if (!ifa->ifa_addr) continue;
        if (ifa->ifa_addr->sa_family == AF_INET) { 
            void *tmpAddrPtr = &((struct sockaddr_in *)ifa->ifa_addr)->sin_addr;
            char addressBuffer[INET_ADDRSTRLEN];
            inet_ntop(AF_INET, tmpAddrPtr, addressBuffer, INET_ADDRSTRLEN);
            if (strcmp(ifa->ifa_name, "lo") != 0) {
                ip = addressBuffer;
                if (strcmp(ifa->ifa_name, "eth0") == 0) break;
            }
        }
    }
    if (ifAddrStruct != NULL) freeifaddrs(ifAddrStruct);
    return ip;
}

// --- Helper: Hot-swap the USB Image ---
// What an image switch left in place, so the API can say more than "error".
enum class UsbSwitch {
    Ok,                 // the requested media is attached and the gadget is back
    Refused,            // unsafe path or missing file; nothing was touched
    GadgetUnavailable,  // this board has no USB gadget; nothing was touched
    MediaUnchanged,     // the LUN write failed; the gadget is back with its old media
    UsbOffline,         // the gadget could not be rebound
    InputOffline,       // the media changed, but a keyboard or mouse endpoint did not come back
    NotCurrent,         // only_if_current named media that is no longer attached; nothing was touched
};

// The endpoints are non-blocking, like the UART link: a target that stops
// taking reports (asleep, halted in firmware) must not stall the event loop.
static int hid_open_endpoint(const char *path) {
    return open(path, O_WRONLY | O_NONBLOCK | O_CLOEXEC);
}

// Open whichever of the keyboard and mouse endpoints is closed, and note which
// ones have opened. Hold s_hid_fd_mutex.
static void hid_open_missing_locked() {
    if (g_kybd_fd < 0 && (g_kybd_fd = hid_open_endpoint("/dev/hidg0")) >= 0) s_hid_seen_keyboard = true;
    if (g_mouse_fd < 0 && (g_mouse_fd = hid_open_endpoint("/dev/hidg1")) >= 0) s_hid_seen_mouse = true;
}

// Like the UART link, reopen a lost endpoint the next time it is needed, so input
// comes back on its own once its device node returns. Endpoints that never opened
// are left alone, so a board without a gadget makes no open() call per report.
// Hold s_hid_fd_mutex.
static void hid_reopen_lost_locked() {
    if (s_hid_switching) return;
    if (s_hid_seen_keyboard && g_kybd_fd < 0) g_kybd_fd = hid_open_endpoint("/dev/hidg0");
    if (s_hid_seen_mouse && g_mouse_fd < 0) g_mouse_fd = hid_open_endpoint("/dev/hidg1");
}

// The gadget takes one report per host poll (every 1-10 ms), so a report that
// finds the previous one still queued waits briefly rather than being dropped:
// losing a key release would leave the key held. A target that is not polling
// at all costs that wait once; its reports are then dropped at once until one
// is taken again. Hold s_hid_fd_mutex.
static const int HID_WRITE_WAIT_MS = 20;

// One endpoint's delivery state, under s_hid_fd_mutex. `stalled` marks a target
// that is not taking reports. `pending` holds the newest report that never
// reached the endpoint; it is written ahead of the next report so that input —
// above all a key or button release — is not silently lost in the gap, which
// would leave the key held on the target. Both reports are at most 8 bytes.
struct HidDelivery {
    bool stalled = false;
    uint8_t pending[8] = {0};
    size_t pending_size = 0;
};
static HidDelivery s_hid_kybd;
static HidDelivery s_hid_mouse;

// A deliberate gadget rebind re-enumerates the device on the host: its input
// state starts fresh, so reports held from before the loss are never replayed.
static void hid_clear_held_locked() {
    s_hid_kybd.stalled = false;
    s_hid_kybd.pending_size = 0;
    s_hid_mouse.stalled = false;
    s_hid_mouse.pending_size = 0;
}

static void hid_hold_report(HidDelivery &delivery, const uint8_t *report, size_t size) {
    if (size > sizeof(delivery.pending)) return;  // impossible for the reports sent here
    memcpy(delivery.pending, report, size);
    delivery.pending_size = size;
}

// A hard write error — the gadget torn down under the endpoint, as when kvm-usb
// restarts — or a short write means the report did not reach the target whole,
// and the endpoint cannot complete or retry it. Close the endpoint so that
// hid_reopen_lost_locked rebinds input when the device node returns; a zeroed
// descriptor would otherwise keep the reopen path from ever acting. The report
// is held for the flush in case the target kept its state across the loss.
static bool hid_fail_locked(int &fd, HidDelivery &delivery, const uint8_t *report, size_t size) {
    close(fd);
    fd = -1;
    delivery.stalled = false;  // a rebound endpoint is given the wait again
    hid_hold_report(delivery, report, size);
    return false;
}

// Returns false if the report did not reach the endpoint. fd is the endpoint
// itself: a hard error closes and clears it so input can be rebound.
static bool hid_write_report_locked(int &fd, HidDelivery &delivery, const uint8_t *report, size_t size,
                                    const char *what) {
    // Input may not overtake a report still waiting from before the gap: it is
    // written first, and only its own success clears it. A target still not
    // polling holds the newer report instead — the newest state is the one
    // worth keeping once delivery resumes.
    if (delivery.pending_size != 0) {
        const ssize_t sent = write(fd, delivery.pending, delivery.pending_size);
        if (sent == static_cast<ssize_t>(delivery.pending_size)) {
            delivery.pending_size = 0;
        } else if (sent >= 0) {
            std::cerr << "Warning: Short write to " << what << " HID" << std::endl;
            return hid_fail_locked(fd, delivery, report, size);
        } else if (errno != EAGAIN && errno != EWOULDBLOCK) {
            std::cerr << "Error writing to " << what << " HID: " << std::strerror(errno) << std::endl;
            return hid_fail_locked(fd, delivery, report, size);
        } else {
            hid_hold_report(delivery, report, size);
            delivery.stalled = true;
            return false;
        }
    }
    for (int attempt = 0; attempt < 2; ++attempt) {
        const ssize_t sent = write(fd, report, size);
        if (sent == static_cast<ssize_t>(size)) {
            delivery.stalled = false;
            return true;
        }
        if (sent >= 0) {
            // A partial report on the wire is corrupt input; count it as lost.
            std::cerr << "Warning: Short write to " << what << " HID" << std::endl;
            return hid_fail_locked(fd, delivery, report, size);
        }
        if (errno != EAGAIN && errno != EWOULDBLOCK) {
            std::cerr << "Error writing to " << what << " HID: " << std::strerror(errno) << std::endl;
            return hid_fail_locked(fd, delivery, report, size);
        }
        if (delivery.stalled || attempt > 0) break;
        struct pollfd ready{};
        ready.fd = fd;
        ready.events = POLLOUT;
        if (poll(&ready, 1, HID_WRITE_WAIT_MS) <= 0) break;
    }
    if (!delivery.stalled) std::cerr << "Warning: the target is not taking " << what
                                     << " reports; dropping them until it does" << std::endl;
    delivery.stalled = true;
    hid_hold_report(delivery, report, size);
    return false;
}

// Bind the gadget to the board's UDC, once more after a short wait if that fails.
static bool usb_rebind() {
    for (int attempt = 0; attempt < 2; ++attempt) {
        if (attempt > 0) usleep(500000);
        // A pipeline ending in `head` succeeds even when no controller was found.
        if (system("udc=$(ls /sys/class/udc | head -n 1); test -n \"$udc\" && "
                   "printf '%s' \"$udc\" > /sys/kernel/config/usb_gadget/pikvm/UDC") == 0)
            return true;
        std::cerr << "Error: Failed to rebind UDC.\n";
    }
    return false;
}

// only_if_current makes the switch conditional on that media still being
// attached, checked under the USB mutex so no other switch can come between.
static UsbSwitch usb_switch_image(const std::string& filename,
                                  const std::string *only_if_current = nullptr) {
    std::string full_path = "";
    
    if (!filename.empty()) {
        if (filename[0] == '/') full_path = filename;
        else full_path = std::string(s_upload_dir) + "/" + filename;

        // The path is placed inside a single-quoted shell word below.
        if (full_path.find('\'') != std::string::npos || full_path.find('\n') != std::string::npos) {
            std::cerr << "Error: Refusing unsafe image path" << std::endl;
            return UsbSwitch::Refused;
        }
        if (full_path.find("/dev/") != 0 && access(full_path.c_str(), F_OK) == -1) {
            std::cerr << "Error: File does not exist: " << full_path << std::endl;
            return UsbSwitch::Refused;
        }
    }

    // kvm-usb.service skips boards without a USB device controller, so there
    // may be no gadget to switch. Check before closing or unbinding anything.
    if (access(s_usb_udc_file, F_OK) != 0) {
        std::cerr << "Error: No USB gadget (" << s_usb_udc_file << " is missing)" << std::endl;
        return UsbSwitch::GadgetUnavailable;
    }

    std::lock_guard<std::mutex> usb_lock(s_usb_mutex);
    if (only_if_current && s_usb_media != *only_if_current) return UsbSwitch::NotCurrent;
    std::cout << "Initiating USB Cycle..." << std::endl;

    // 1. Close FDs only once
    {
        std::lock_guard<std::mutex> lock(s_hid_fd_mutex);
        s_hid_switching = true;  // no reopening while the gadget is down
        if (g_kybd_fd >= 0) { close(g_kybd_fd); g_kybd_fd = -1; }
        if (g_mouse_fd >= 0) { close(g_mouse_fd); g_mouse_fd = -1; }
        hid_clear_held_locked();
    }

    // 2. Unbind UDC. This also fails when an earlier switch left the gadget
    // unbound; the rebind below then brings it back.
    int ret = system("echo '' > /sys/kernel/config/usb_gadget/pikvm/UDC");
    if (ret != 0) std::cerr << "Warning: Failed to unbind UDC.\n";
    
    usleep(500000); 

    // 3. Switch LUN. A failed write leaves the old backing file in place.
    std::string cmd;
    if (full_path.empty()) cmd = "echo > " + std::string(s_usb_lun_file);
    else cmd = "echo '" + full_path + "' > " + std::string(s_usb_lun_file);
    
    const bool media_changed = system(cmd.c_str()) == 0;
    if (!media_changed) std::cerr << "Error: Failed to update LUN file; restoring the gadget.\n";
    if (media_changed) {
        s_usb_media = full_path;
        kvm_usb_media_changed(full_path);
    }

    // 4. Rebind UDC whatever step 3 did: the unbind also took the keyboard and mouse away.
    const bool bound = usb_rebind();

    usleep(1000000); // Wait for stabilization
    
    bool input_lost = false;
    if (!hid_uart_enabled()) {
        std::cout << "Reopening HID devices..." << std::endl;
        // udev can take a moment to recreate the nodes after a bind. A gadget
        // that is not bound has none, so then one try is enough.
        const int attempts = bound ? 5 : 1;
        for (int attempt = 0; attempt < attempts; ++attempt) {
            if (attempt > 0) usleep(200000);
            std::lock_guard<std::mutex> lock(s_hid_fd_mutex);
            hid_open_missing_locked();
            input_lost = (s_hid_seen_keyboard && g_kybd_fd < 0) || (s_hid_seen_mouse && g_mouse_fd < 0);
            if (!input_lost) break;
        }
        std::lock_guard<std::mutex> lock(s_hid_fd_mutex);
        if (g_kybd_fd < 0) std::cerr << "Warning: Failed to reopen /dev/hidg0" << std::endl;
        if (g_mouse_fd < 0) std::cerr << "Warning: Failed to reopen /dev/hidg1" << std::endl;
    }
    {
        std::lock_guard<std::mutex> lock(s_hid_fd_mutex);
        s_hid_switching = false;
    }

    if (!bound) return UsbSwitch::UsbOffline;
    if (!media_changed) return UsbSwitch::MediaUnchanged;
    if (input_lost) return UsbSwitch::InputOffline;

    if (full_path.empty()) std::cout << "Success: Drive Ejected.\n";
    else std::cout << "Success: Drive Mounted: " << full_path << "\n";

    return UsbSwitch::Ok;
}

// True when the requested media is attached, as the NBD mount expects.
bool set_usb_image(const std::string& filename) {
    const UsbSwitch result = usb_switch_image(filename);
    return result == UsbSwitch::Ok || result == UsbSwitch::InputOffline;
}

// Eject only while the given media is still the one attached: a network
// drive's cleanup must not eject an image mounted after it. True when that
// media is no longer attached.
bool eject_usb_image_if_current(const std::string& media) {
    const UsbSwitch result = usb_switch_image("", &media);
    return result == UsbSwitch::Ok || result == UsbSwitch::InputOffline || result == UsbSwitch::NotCurrent;
}

// --- Helper: List files ---
std::string get_file_list_json() {
    std::string json = "[";
    DIR *dir;
    struct dirent *ent;
    bool first = true;
    if ((dir = opendir(s_upload_dir)) != NULL) {
        while ((ent = readdir(dir)) != NULL) {
            if (ent->d_name[0] == '.') continue;
            if (!first) json += ",";
            json += json_string(ent->d_name);
            first = false;
        }
        closedir(dir);
    }
    json += "]";
    return json;
}

// --- HID Helper Functions ---
// Reports go to the RP2040 input emulator when KVM_HID_UART selects it, and to
// the USB gadget endpoints on this board otherwise.
// Both return false if the report was dropped.
bool send_mouse_report(uint8_t buttons, int8_t dx, int8_t dy, int8_t wheel) {
    if (hid_uart_enabled()) return hid_uart_mouse(buttons, dx, dy, wheel);
    std::lock_guard<std::mutex> lock(s_hid_fd_mutex);
    hid_reopen_lost_locked();
    if (g_mouse_fd < 0) return false;
    uint8_t report[4] = {buttons, (uint8_t)dx, (uint8_t)dy, (uint8_t)wheel};
    return hid_write_report_locked(g_mouse_fd, s_hid_mouse, report, sizeof(report), "mouse");
}

bool send_kybd_report(uint8_t modifiers, const uint8_t keys[6]) {
    if (hid_uart_enabled()) return hid_uart_keyboard(modifiers, keys);
    std::lock_guard<std::mutex> lock(s_hid_fd_mutex);
    hid_reopen_lost_locked();
    if (g_kybd_fd < 0) return false;
    uint8_t report[8] = {0};
    report[0] = modifiers;
    memcpy(&report[2], keys, 6);
    return hid_write_report_locked(g_kybd_fd, s_hid_kybd, report, sizeof(report), "keyboard");
}

// A number from a control message as an integer in [lo, hi]. It is clamped
// while still a double: converting one outside the integer's range (1e999
// parses as infinity) is undefined behaviour. lo <= 0 <= hi.
static int control_number(double value, int lo, int hi) {
    if (std::isnan(value)) return 0;
    if (value <= lo) return lo;
    if (value >= hi) return hi;
    return static_cast<int>(value);
}

// Browser HID sockets and the session each was opened with. They all drive one
// keyboard and pointer, so a socket that closes releases what it left held, and
// the last one releases everything: a dropped session cannot leave a key or
// button stuck down.
static std::map<unsigned long, std::string> s_control_sockets;
static struct mg_mgr *s_mgr = nullptr;

// Close keyboard and mouse sockets whose session has ended: signed out, expired,
// or its user removed or given another role. 1008 sends the page to sign in.
static void close_ended_control_sockets() {
    if (!s_mgr) return;
    for (struct mg_connection *c = s_mgr->conns; c != NULL; c = c->next) {
        auto it = s_control_sockets.find(c->id);
        if (it == s_control_sockets.end() || c->is_closing || c->is_draining) continue;
        if (auth_session_token_valid(it->second)) continue;
        static const char reason[] = "\x03\xf0session ended";
        mg_ws_send(c, reason, sizeof(reason) - 1, WEBSOCKET_OP_CLOSE);
        c->is_draining = 1;
    }
}

static void session_recheck_timer(void *) { close_ended_control_sockets(); }
static void netboot_timer(void *) { netboot_poll(); }

static void hid_release_all() {
    if (hid_uart_enabled()) {
        hid_uart_release_all();
        return;
    }
    const uint8_t no_keys[6] = {0};
    send_kybd_report(0, no_keys);
    send_mouse_report(0, 0, 0, 0);
}

// Each report is the whole state of its device, so whoever sent the last one with
// something down holds that device. Holders are socket ids; 0 means nothing is down.
enum HidDevice { HID_DEV_KEYBOARD, HID_DEV_MOUSE, HID_DEV_POINTER, HID_DEV_COUNT };
static unsigned long s_hid_holder[HID_DEV_COUNT] = {};
static uint16_t s_pointer_x = 0, s_pointer_y = 0;  // where the absolute pointer last was

// A dropped report changed nothing on the target, so it changes no holder.
static void hid_note_report(HidDevice device, unsigned long socket, bool down, bool sent) {
    if (sent) s_hid_holder[device] = down ? socket : 0;
}

// Called once a control socket is gone from s_control_sockets.
static void hid_release_closed_socket(unsigned long socket) {
    bool mine[HID_DEV_COUNT] = {};
    bool any_mine = false, any_other = false;
    for (int device = 0; device < HID_DEV_COUNT; ++device) {
        mine[device] = s_hid_holder[device] == socket;
        if (mine[device]) any_mine = true;
        else if (s_hid_holder[device]) any_other = true;
        if (mine[device]) s_hid_holder[device] = 0;
    }
    // Release-all is retried until the emulator link takes it, so it is used
    // whenever no other socket is holding anything that it would let go of.
    bool everything = s_control_sockets.empty() || (any_mine && !any_other);
    if (!everything) {
        bool sent = true;
        const uint8_t no_keys[6] = {0};
        if (mine[HID_DEV_KEYBOARD]) sent = send_kybd_report(0, no_keys) && sent;
        if (mine[HID_DEV_MOUSE]) sent = send_mouse_report(0, 0, 0, 0) && sent;
        if (mine[HID_DEV_POINTER]) sent = hid_uart_mouse_absolute(0, s_pointer_x, s_pointer_y, 0) && sent;
        // A refused emulator frame must not leave the key held: let go of everything.
        everything = !sent && hid_uart_enabled();
    }
    if (!everything) return;
    hid_release_all();
    for (unsigned long &holder : s_hid_holder) holder = 0;
}

struct HidEndpointState {
    bool keyboard_open = false;
    bool mouse_open = false;
    bool open = false;
};

static HidEndpointState hid_endpoint_state() {
    std::lock_guard<std::mutex> lock(s_hid_fd_mutex);
    hid_reopen_lost_locked();
    HidEndpointState state;
    state.keyboard_open = g_kybd_fd >= 0;
    state.mouse_open = g_mouse_fd >= 0;
    state.open = state.keyboard_open && state.mouse_open;
    return state;
}

static bool hid_output_ready() {
    if (hid_uart_enabled()) return hid_uart_ready();
    return hid_endpoint_state().open;
}

// --- USB gadget input evidence ---
// These facts form a chain, and each is reported separately: the gadget has a
// configured binding, a USB host is attached/configured, the local transport is
// ready, and an input effect on the target is attested. The last is currently
// always unobserved: enumeration or an open /dev/hidg endpoint is not proof
// that the target's firmware or OS accepted a keystroke.
enum class TriState { unknown, false_value, true_value };

static const char *tri_json(TriState value) {
    return value == TriState::true_value ? "true" : value == TriState::false_value ? "false" : "null";
}

static TriState tri_bool(bool value) {
    return value ? TriState::true_value : TriState::false_value;
}

static std::string trim_copy(const std::string &value) {
    const size_t first = value.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) return "";
    const size_t last = value.find_last_not_of(" \t\r\n");
    return value.substr(first, last - first + 1);
}

struct CaptureModeObservation {
    std::string mode;
    std::string state;
};

// The capture mode is operator configuration, never inferred from a local /dev/video probe.
// kvm-web reads the same root-owned capture-hub.env file as kvm-stream on each request; a process
// environment value wins for tests and for an explicitly supervised non-systemd process.
static CaptureModeObservation capture_mode_observation() {
    const char *environment = std::getenv("KVM_CAPTURE_MODE");
    std::string value = environment ? trim_copy(environment) : "";
    if (value.empty()) {
        const char *override = std::getenv("KVM_CAPTURE_HUB_ENV");
        value = capability_setting(override && *override ? override : "/etc/kvm/capture-hub.env",
                                   "KVM_CAPTURE_MODE");
        // systemd removes one pair of quotes when loading EnvironmentFile; match that syntax here.
        if (value.size() >= 2 &&
            ((value.front() == '"' && value.back() == '"') ||
             (value.front() == '\'' && value.back() == '\''))) {
            value = value.substr(1, value.size() - 2);
        }
    }
    if (value.empty()) return {"unknown", "missing"};
    if (value == "local" || value == "remote" || value == "webcam") return {value, "configured"};
    return {"unknown", "invalid"};
}

struct FrameHealthObservation {
    bool fresh = false;
    bool have_age = false;
    double age = 0.0;
    std::string freshness = "missing";
};

static FrameHealthObservation frame_health_observation() {
    const char *configured = std::getenv("KVM_FRAME_HEARTBEAT");
    const char *path = configured && *configured ? configured : "/run/kvm/last_frame";
    struct stat frame{};
    struct timespec now{};
    const bool exists = stat(path, &frame) == 0 && S_ISREG(frame.st_mode);
    if (!exists) return {};
    FrameHealthObservation health;
    const bool have_time = clock_gettime(CLOCK_REALTIME, &now) == 0;
    if (have_time) {
        health.age = static_cast<double>(now.tv_sec - frame.st_mtim.tv_sec) +
                     static_cast<double>(now.tv_nsec - frame.st_mtim.tv_nsec) / 1e9;
        health.have_age = health.age >= 0;
    }
    if (!health.have_age) {
        health.freshness = "unknown";
        return health;
    }
    health.fresh = health.age <= 2.5;
    health.freshness = health.fresh ? "fresh" : "stale";
    return health;
}

static bool capture_device_present() {
    const char *override = std::getenv("KVM_DEV_ROOT");
    const char *root = override && *override ? override : "/dev";
    bool capture = false;
    if (DIR *devices = opendir(root)) {
        while (dirent *entry = readdir(devices)) {
            if (std::strncmp(entry->d_name, "video", 5) == 0 &&
                entry->d_name[5] >= '0' && entry->d_name[5] <= '9') {
                capture = true;
                break;
            }
        }
        closedir(devices);
    }
    return capture;
}

static std::string video_health_json() {
    const CaptureModeObservation mode = capture_mode_observation();
    const FrameHealthObservation health = frame_health_observation();
    char age[32];
    if (health.have_age) {
        std::snprintf(age, sizeof(age), "%.3f", health.age);
    } else {
        std::snprintf(age, sizeof(age), "null");
    }
    return std::string("{\"ok\":") + (health.fresh ? "true" : "false") +
        ",\"last_frame_age_s\":" + age +
        ",\"capture_mode\":" + json_string(mode.mode) +
        ",\"capture_mode_state\":" + json_string(mode.state) +
        ",\"frame_freshness\":" + json_string(health.freshness) + "}";
}

static std::string canonical_udc_state(std::string value) {
    value = trim_copy(value);
    std::string result;
    bool space = false;
    for (unsigned char ch : value) {
        if (ch == '-' || ch == '_') ch = ' ';
        if (std::isspace(ch)) {
            if (!result.empty() && !space) result.push_back(' ');
            space = true;
        } else {
            result.push_back(static_cast<char>(std::tolower(ch)));
            space = false;
        }
    }
    return result;
}

static std::string usb_gadget_root() {
    const char *override = std::getenv("KVM_USB_GADGET_ROOT");
    return override && *override ? override : "/sys/kernel/config/usb_gadget/pikvm";
}

static std::vector<std::string> usb_config_links(const std::string &config_dir) {
    std::vector<std::string> links;
    if (DIR *config = opendir(config_dir.c_str())) {
        while (dirent *entry = readdir(config)) {
            if (entry->d_name[0] == '.') continue;
            struct stat st{};
            const std::string path = config_dir + "/" + entry->d_name;
            if (lstat(path.c_str(), &st) == 0 && S_ISLNK(st.st_mode)) links.push_back(entry->d_name);
        }
        closedir(config);
    }
    std::sort(links.begin(), links.end());
    return links;
}

static std::string usb_udc_root() {
    // Tests point this at a fixture. The production default is the kernel's
    // USB device-controller class; no path in /sys is ever written here.
    const char *override = std::getenv("KVM_UDC_ROOT");
    return override && *override ? override : "/sys/class/udc";
}

struct UsbGadgetEvidence {
    bool gadget_configured = false;  // configfs UDC binding file exists
    bool bound = false;              // that file names a controller
    bool controller_available = false;
    bool controller_state_known = false;
    std::string binding;
    std::string controller_state;    // canonical kernel state, when readable
};

static UsbGadgetEvidence read_usb_gadget_evidence() {
    UsbGadgetEvidence evidence;
    const std::string gadget_root = usb_gadget_root();
    std::ifstream binding_file(gadget_root + "/UDC");
    if (binding_file.good()) {
        evidence.gadget_configured = true;
        std::string token;
        if (binding_file >> token) {
            evidence.binding = trim_copy(token);
            evidence.bound = !evidence.binding.empty();
        }
    }

    const std::string udc_root = usb_udc_root();
    std::string first_controller;
    if (DIR *udcs = opendir(udc_root.c_str())) {
        while (dirent *entry = readdir(udcs)) {
            if (entry->d_name[0] == '.') continue;
            evidence.controller_available = true;
            if (first_controller.empty()) first_controller = entry->d_name;
        }
        closedir(udcs);
    }

    // When bound, only the bound controller can say whether this gadget is
    // attached to a host. Without a binding, the first controller state is
    // still useful for the legacy hardware summary, but the input evidence
    // below treats the gadget itself as not attached.
    const std::string controller = evidence.bound ? evidence.binding : first_controller;
    if (!controller.empty()) {
        std::ifstream state_file(udc_root + "/" + controller + "/state");
        std::string state;
        if (std::getline(state_file, state)) {
            state = canonical_udc_state(state);
            if (!state.empty()) {
                evidence.controller_state_known = true;
                evidence.controller_state = state;
            }
        }
    }
    return evidence;
}

static bool udc_state_is_attached(const std::string &state) {
    // These are the Linux USB device states exposed through the UDC sysfs ABI.
    // There is no distinct "resumed" state: after a suspend, the controller
    // returns to the state it resumed into (configured when input can flow).
    return state == "attached" || state == "powered" || state == "reconnecting" ||
           state == "unauthenticated" || state == "default" || state == "addressed" ||
           state == "configured" || state == "suspended";
}

static std::string usb_udc_state_summary() {
    const UsbGadgetEvidence usb = read_usb_gadget_evidence();
    if (!usb.controller_available) return "unavailable";
    return usb.controller_state_known ? usb.controller_state : "unknown";
}

static std::string usb_gadget_input_observation_json() {
    const UsbGadgetEvidence usb = read_usb_gadget_evidence();
    const HidEndpointState endpoints = hid_endpoint_state();

    const std::string binding_state = !usb.gadget_configured ? "unconfigured"
                                      : usb.bound ? "bound" : "unbound";
    std::string host_state = "unknown";
    TriState host_attached = TriState::unknown;
    TriState host_configured = TriState::unknown;
    TriState host_suspended = TriState::unknown;

    if (!usb.controller_available) {
        // No controller means no USB host attachment through this input path;
        // it still says nothing about whether a cable happens to be present.
        host_state = "unavailable";
        host_attached = TriState::false_value;
        host_configured = TriState::false_value;
        host_suspended = TriState::false_value;
    } else if (!usb.bound) {
        host_state = "not attached";
        host_attached = TriState::false_value;
        host_configured = TriState::false_value;
        host_suspended = TriState::false_value;
    } else if (!usb.controller_state_known) {
        host_state = "unknown";
    } else if (usb.controller_state == "not attached") {
        host_state = usb.controller_state;
        host_attached = TriState::false_value;
        host_configured = TriState::false_value;
        host_suspended = TriState::false_value;
    } else if (udc_state_is_attached(usb.controller_state)) {
        host_state = usb.controller_state;
        host_attached = TriState::true_value;
        host_suspended = tri_bool(usb.controller_state == "suspended");
        host_configured = usb.controller_state == "configured" ? TriState::true_value
                          : TriState::false_value;
    } else {
        // Preserve an unfamiliar kernel string as data, but do not guess its bits.
        host_state = usb.controller_state;
    }

    TriState transport_ready = TriState::unknown;
    if (!usb.gadget_configured || !usb.bound || !usb.controller_available || !endpoints.open) {
        transport_ready = TriState::false_value;
    } else if (host_configured == TriState::true_value) {
        transport_ready = TriState::true_value;
    } else if (host_configured == TriState::false_value) {
        transport_ready = TriState::false_value;
    }
    const bool ready = transport_ready == TriState::true_value;

    std::ostringstream json;
    json << "{\"transport\":\"gadget\",\"ready\":" << (ready ? "true" : "false")
         << ",\"evidence\":{"
         << "\"transport\":\"gadget\","
         << "\"configured_binding\":{\"state\":\"" << binding_state
         << "\",\"controller_available\":" << (usb.controller_available ? "true" : "false") << "},"
         << "\"host_attachment\":{\"state\":" << json_string(host_state)
         << ",\"attached\":" << tri_json(host_attached)
         << ",\"configured\":" << tri_json(host_configured)
         << ",\"suspended\":" << tri_json(host_suspended) << "},"
         << "\"local_transport\":{\"open\":" << (endpoints.open ? "true" : "false")
         << ",\"keyboard_open\":" << (endpoints.keyboard_open ? "true" : "false")
         << ",\"mouse_open\":" << (endpoints.mouse_open ? "true" : "false") << "},"
         << "\"transport_ready\":" << tri_json(transport_ready) << ","
         << "\"last_valid_emulator_report\":null,"
         << "\"target_effect\":{\"keystroke\":\"unobserved\",\"evidence\":null}"
         << "}}";
    return json.str();
}

// The reply to an image switch that did not complete. The message is built from
// what is in place now, so it never contradicts the input field.
static ActionReply usb_switch_failure_reply(UsbSwitch result, const std::string &filename) {
    // input_offline means an endpoint did not come back; otherwise ask now.
    const bool input = result != UsbSwitch::InputOffline && hid_output_ready();
    std::string error, message, mounted;
    if (result == UsbSwitch::InputOffline) {
        // The switch took effect; only the keyboard and mouse are missing.
        error = "input_offline";
        message = std::string(filename.empty() ? "The drive was ejected" : "The image was mounted") +
                  ", but the keyboard and mouse did not come back";
        mounted = ",\"mounted\":" + json_string(filename);
    } else if (result == UsbSwitch::MediaUnchanged) {
        error = "media_unchanged";
        message = "The media could not be changed; the previous media is still attached";
        if (!input) message += ", but keyboard and mouse are offline";
    } else {
        // When keyboard and mouse still work, the gadget may never have been
        // unbound (a failed unbind makes the rebind fail too), so the media is
        // not known to be offline.
        error = "usb_offline";
        message = input ? "The USB gadget could not be rebound, so the media may be offline; "
                          "keyboard and mouse still work"
                        : "The USB gadget did not come back; the media, keyboard and mouse are offline";
    }
    return ActionReply{500, "{\"status\":\"error\",\"error\":\"" + error + "\",\"input\":\"" +
                            (input ? "ready" : "offline") + "\"" + mounted + ",\"message\":" +
                            json_string(message) + "}\n"};
}

// Keeps held keys alive on the emulator and drains its status frames from the line.
static void hid_keepalive_timer(void *) {
    hid_uart_keepalive();
    hid_uart_poll();
}

// Whether a netboot mutation is worth an audit record. A large image arrives as
// thousands of chunks, which would push every other event out of the log, so an
// accepted chunk is not recorded (the upload's start and completion are). A
// refused or failed chunk is, at most 10 times a minute for each user so that a
// client retrying in a loop cannot flood the log either. `reply_at` is where the
// handler's reply starts in the send buffer.
static bool netboot_audit_wanted(const struct mg_connection *c, const struct mg_http_message *hm,
                                 size_t reply_at, const std::string &user) {
    if (mg_strcmp(hm->uri, mg_str("/api/boot-images/upload/chunk")) != 0 ||
        mg_strcmp(hm->method, mg_str("POST")) != 0) return true;
    const bool accepted = c->send.len >= reply_at + 10 &&
                          std::memcmp(c->send.buf + reply_at, "HTTP/1.1 2", 10) == 0;
    return !accepted && boot_report_rate_ok("upload-chunk-audit", user);
}

static void reply_unauthorized(struct mg_connection *c) {
    mg_http_reply(c, 401, "Content-Type: application/json\r\n",
                  "{\"error\":\"unauthorized\",\"message\":\"authentication required\"}\n");
}

// --- Mongoose Event Handler ---
static void ev_handler(struct mg_connection *c, int ev, void *ev_data) {
    // Authenticate streaming uploads before HTTP_MSG routing can run, using
    // the same session and audit modules as the remaining application routes.
    static const UploadHooks upload_hooks = upload_access_hooks();
    if (deferred_handle_event(c, ev, ev_data)) return;
    if (upload_handle_event(c, ev, ev_data, s_upload_dir, upload_hooks)) return;
    if (ev == MG_EV_HTTP_HDRS) {
        struct mg_http_message *hm = (struct mg_http_message *) ev_data;
        if (netboot_handle_http_headers(c, hm)) return;
    }
    if (ev == MG_EV_CLOSE) {
        if (s_control_sockets.erase(c->id)) hid_release_closed_socket(c->id);
        kvm_on_close(c);
        return;
    }
    if (ev == MG_EV_HTTP_MSG) {
        struct mg_http_message *hm = (struct mg_http_message *) ev_data;

        if (inventory_handle_boot_report(c, hm)) return;
        if (experiment_handle_boot_report(c, hm)) return;
        // Local services append audit records with their own token, never a session.
        if (audit_handle_internal(c, hm)) return;

        // Auth routes (login/logout/me/verify) — login & verify are public
        if (auth_handle_http(c, hm)) {
            if (mg_match(hm->uri, mg_str("/api/auth/logout"), NULL)) close_ended_control_sockets();
            return;
        }

        bool nbd_client = false;
        // Gate APIs, WebSockets, and static files (except the login allowlist).
        // The netboot service credential is scoped to exactly the two menu writes; a bad
        // one on those paths is rejected outright, a valid one passes both gates below.
        const int netboot_service = netboot_service_auth(c, hm);
        if (netboot_service < 0) {
            reply_unauthorized(c);
            return;
        }
        if (!auth_is_public(hm)) {
            AuthUser user;
            const struct mg_str *nbd_header = mg_http_get_header(hm, "X-KVM-NBD-Authorized");
            char peer_ip[64];
            mg_snprintf(peer_ip, sizeof(peer_ip), "%M", mg_print_ip, &c->rem);
            nbd_client = mg_match(hm->uri, mg_str("/ws/client"), NULL) &&
                std::strcmp(peer_ip, "127.0.0.1") == 0 && nbd_header &&
                mg_strcmp(*nbd_header, mg_str("yes")) == 0;
            if (!nbd_client && netboot_service != 1 && !auth_check(hm, &user)) {
                if ((mg_strcasecmp(hm->method, mg_str("GET")) == 0 ||
                     mg_strcasecmp(hm->method, mg_str("HEAD")) == 0) &&
                    (mg_match(hm->uri, mg_str("/"), NULL) ||
                     mg_match(hm->uri, mg_str("/index.html"), NULL))) {
                    mg_http_reply(c, 302, "Location: /login.html\r\nCache-Control: no-store\r\n", "");
                } else {
                    reply_unauthorized(c);
                }
                return;
            }
            // A viewer reads only: every other method, and the keyboard/mouse and
            // disk sockets, need an operator or admin.
            const bool reads = (mg_strcasecmp(hm->method, mg_str("GET")) == 0 ||
                                mg_strcasecmp(hm->method, mg_str("HEAD")) == 0 ||
                                mg_strcasecmp(hm->method, mg_str("OPTIONS")) == 0) &&
                               !mg_match(hm->uri, mg_str("/control"), NULL) &&
                               !mg_match(hm->uri, mg_str("/ws/client"), NULL);
            if (!nbd_client && netboot_service != 1 && !reads && !auth_can_control(user)) {
                reply_json_error(c, 403, "forbidden", "operator role required");
                return;
            }
        }

        AuthUser session;
        bool have_session = auth_check(hm, &session);
        // A service write is not anonymous: the audit names the credential that authorized it.
        const std::string audit_user = have_session ? session.user
            : netboot_service == 1 ? "netboot-service" : "anonymous";

        if (audit_handle_http(c, hm)) return;
        if (memory_findings_handle_http(c, hm, audit_user)) return;
        if (mg_match(hm->uri, mg_str("/api/usb/profile"), NULL)) {
            if (mg_strcasecmp(hm->method, mg_str("GET")) == 0) {
                const std::string config_dir = usb_gadget_root() + "/configs/c.1";
                const std::vector<std::string> active = usb_config_links(config_dir);
                auto linked = [&active](const char *name) {
                    return std::find(active.begin(), active.end(), name) != active.end();
                };
                const std::set<std::string> managed = {"hid.usb0", "hid.usb1", "mass_storage.usb0", "ncm.usb0"};
                std::vector<std::string> unmanaged;
                for (const std::string &name : active) {
                    if (!managed.count(name)) unmanaged.push_back(name);
                }
                const bool hid = linked("hid.usb0") && linked("hid.usb1");
                const bool ncm = linked("ncm.usb0");
                const bool media = linked("mass_storage.usb0");
                const char *profile = !unmanaged.empty() ? "custom" : !hid ? "unavailable" :
                                      ncm ? (media ? "full" : "netboot") : media ? "kvm" : "unknown";
                std::string unmanaged_json = "[";
                for (size_t index = 0; index < unmanaged.size(); ++index) {
                    if (index) unmanaged_json += ",";
                    unmanaged_json += json_string(unmanaged[index]);
                }
                unmanaged_json += "]";
                const char *enabled = std::getenv("KVM_USB_PROFILE_ACTIONS");
                mg_http_reply(c, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                              "{\"profile\":\"%s\",\"actions_enabled\":%s,"
                              "\"unmanaged_functions\":%s,"
                              "\"network_configuration\":\"unchanged\","
                              "\"target_enumeration\":\"unverified\"}\n",
                              profile, enabled && std::strcmp(enabled, "1") == 0 ? "true" : "false",
                              unmanaged_json.c_str());
                return;
            }
            if (mg_strcasecmp(hm->method, mg_str("POST")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "GET or POST required");
                return;
            }
            if (!have_session || !auth_is_admin(session)) {
                reply_json_error(c, 403, "forbidden", "admin role required");
                return;
            }
            const char *enabled = std::getenv("KVM_USB_PROFILE_ACTIONS");
            if (!enabled || std::strcmp(enabled, "1") != 0) {
                reply_json_error(c, 503, "usb_profile_actions_disabled", "USB profile actions are disabled");
                return;
            }
            char *chosen = body_is_json_object(hm->body) ? mg_json_get_str(hm->body, "$.profile") : nullptr;
            const std::string profile = chosen ? chosen : "";
            if (chosen) mg_free(chosen);
            if (profile != "kvm" && profile != "netboot" && profile != "full") {
                reply_json_error(c, 400, "invalid_profile", "profile must be kvm|netboot|full");
                return;
            }
            const std::string user = audit_user;
            run_hardware_action(c, "USB profile switch", [profile, user] {
                if (access(s_usb_udc_file, F_OK) != 0)
                    return action_error(503, "usb_gadget_unavailable", "No USB gadget is set up");
                std::lock_guard<std::mutex> usb_lock(s_usb_mutex);
                {
                    std::lock_guard<std::mutex> hid_lock(s_hid_fd_mutex);
                    s_hid_switching = true;
                    if (g_kybd_fd >= 0) { close(g_kybd_fd); g_kybd_fd = -1; }
                    if (g_mouse_fd >= 0) { close(g_mouse_fd); g_mouse_fd = -1; }
                    hid_clear_held_locked();
                }
                const std::string command = "python3 /opt/pikvm/scripts/usb_gadget_apply.py " + profile +
                    " --apply --no-web-restart >/dev/null 2>&1";
                const bool changed = system(command.c_str()) == 0;
                bool input_lost = false;
                if (!hid_uart_enabled()) {
                    for (int attempt = 0; attempt < 5; ++attempt) {
                        if (attempt > 0) usleep(200000);
                        std::lock_guard<std::mutex> hid_lock(s_hid_fd_mutex);
                        hid_open_missing_locked();
                        input_lost = (s_hid_seen_keyboard && g_kybd_fd < 0) ||
                                     (s_hid_seen_mouse && g_mouse_fd < 0);
                        if (!input_lost) break;
                    }
                }
                {
                    std::lock_guard<std::mutex> hid_lock(s_hid_fd_mutex);
                    s_hid_switching = false;
                }
                audit_log(user, "usb_profile_change", profile, "usb",
                          !changed ? "error" : input_lost ? "input_offline" : "ok");
                if (!changed) return action_error(500, "usb_profile_failed", "Profile switch failed; previous profile restored where possible");
                if (input_lost) return action_error(503, "input_offline", "Profile changed but HID input did not reopen");
                return action_ok("{\"status\":\"ok\",\"profile\":" + json_string(profile) + "}");
            });
            return;
        }
        if (mg_match(hm->uri, mg_str("/api/bmc/fans"), NULL) &&
            mg_strcasecmp(hm->method, mg_str("POST")) == 0) {
            const char *verified = std::getenv("KVM_BMC_VERIFIED");
            if (!verified || std::strcmp(verified, "1") != 0) {
                reply_json_error(c, 503, "bmc_unavailable", "BMC not enabled");
                return;
            }
            char *mode_s = mg_json_get_str(hm->body, "$.mode");
            char *profile_s = mg_json_get_str(hm->body, "$.profile");
            const std::string mode = mode_s ? mode_s : "";
            const std::string profile = profile_s ? profile_s : "";
            if (mode_s) mg_free(mode_s);
            if (profile_s) mg_free(profile_s);
            const bool mode_ok = mode.empty() || mode == "bmc" || mode == "advise" || mode == "auto";
            const bool profile_ok = profile.empty() || profile == "quiet" || profile == "balanced" ||
                                    profile == "cool";
            if ((mode.empty() && profile.empty()) || !mode_ok || !profile_ok) {
                reply_json_error(c, 400, "invalid_fan_settings", "mode or profile required");
                return;
            }
            std::string summary;
            if (!mode.empty()) summary = "mode=" + mode;
            if (!profile.empty()) summary += (summary.empty() ? "profile=" : " profile=") + profile;
            // Letting the hub drive the fans can overheat the target if it goes
            // wrong, so only an admin may switch it on.
            if (mode == "auto" && (!have_session || !auth_is_admin(session))) {
                audit_log(audit_user, "fan_control", summary, "bmc", "denied");
                reply_json_error(c, 403, "forbidden", "admin role required");
                return;
            }
            std::string body = "{";
            if (!mode.empty()) body += "\"mode\":\"" + mode + "\"";
            if (!profile.empty()) body += std::string(mode.empty() ? "" : ",") + "\"profile\":\"" + profile + "\"";
            // The sidecar gates direction-dependent cooling changes on this flag
            // (fans.py set_policy); without it even an admin's loosening is refused.
            body += ",\"admin\":" + std::string(have_session && auth_is_admin(session) ? "true" : "false") + "}";
            bmc_proxy_fans(c, body, summary, audit_user);
            return;
        }
        if (bmc_proxy_handle_vmedia(c, hm)) return;
        if (bmc_proxy_handle_post(c, hm, audit_user, have_session && auth_is_admin(session))) return;
        if (bmc_proxy_handle_http(c, hm)) return;
        if (thermal_camera_handle_http(c, hm, audit_user)) return;
        if (component_map_handle_http(c, hm)) return;
        if (inventory_handle_http(c, hm, audit_user)) return;
        if (iscsi_handle_http(c, hm, have_session, session, audit_user)) return;

        // Alert state written by the hub monitor on every poll (services/kvm-monitor).
        if (mg_match(hm->uri, mg_str("/api/alerts"), NULL)) {
            if (mg_strcasecmp(hm->method, mg_str("GET")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "GET required");
                return;
            }
            const char *configured = std::getenv("KVM_ALERTS_PATH");
            const std::string path = configured && *configured ? configured : "/run/kvm/alerts.json";
            std::string data;
            if (FILE *file = std::fopen(path.c_str(), "rb")) {
                char buffer[8192];
                size_t count;
                while ((count = std::fread(buffer, 1, sizeof(buffer), file)) > 0 && data.size() <= 256 * 1024) {
                    data.append(buffer, count);
                }
                std::fclose(file);
            }
            cJSON *parsed = data.size() <= 256 * 1024 ? cJSON_ParseWithLength(data.data(), data.size()) : nullptr;
            const bool valid = cJSON_IsObject(parsed);
            cJSON_Delete(parsed);
            mg_http_reply(c, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n", "%s\n",
                          valid ? data.c_str() : "{\"running\":false}");
            return;
        }

        if (mg_match(hm->uri, mg_str("/api/capabilities"), NULL)) {
            // BMC support is advertised only after explicit hardware verification.
            const char *bmc_verified = std::getenv("KVM_BMC_VERIFIED");
            mg_http_reply(c, 200, "Content-Type: application/json\r\n",
                          "{\"gpio\":%s,\"bmc\":%s,\"netboot\":%s,"
                          "\"iscsi\":%s,\"nfs\":false,\"usb_ncm\":%s,"
                          "\"thermal_camera\":%s,\"agent\":%s,\"wireguard\":%s}\n",
                          g_gpio.power_pin.configured() ? "true" : "false",
                          bmc_verified && std::strcmp(bmc_verified, "1") == 0 ? "true" : "false",
                          netboot_enabled() ? "true" : "false",
                          iscsi_configured() ? "true" : "false",
                          usb_ncm_configured() ? "true" : "false",
                          thermal_camera_enabled() ? "true" : "false",
                          agent_configured() ? "true" : "false",
                          wireguard_configured() ? "true" : "false");
            return;
        }

        if (mg_match(hm->uri, mg_str("/api/agent/observation"), NULL)) {
            if (mg_strcasecmp(hm->method, mg_str("GET")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "GET required");
                return;
            }
            PowerStateResult power = power_led_current();
            const std::string running_action = deferred_hardware_label();
            struct timespec now{};
            const bool have_time = clock_gettime(CLOCK_REALTIME, &now) == 0;
            // The latest recorded finding keeps its recorded_at/recorded_by provenance;
            // it is stored evidence, not a live measurement.
            char head[256];
            std::snprintf(head, sizeof(head),
                          "{\"observed_at_unix_ms\":%lld,\"power\":{\"state\":\"%s\",\"source\":\"%s\"},",
                          have_time ? static_cast<long long>(now.tv_sec) * 1000 + now.tv_nsec / 1000000 : 0LL,
                          power_led_state_str(power.state), power.source);
            const std::string video = "\"video_health\":" + video_health_json() + ",";
            // Input readiness is transport evidence only. The nested evidence
            // keeps binding, host attachment and target-side effect separate.
            const std::string input = hid_uart_enabled()
                ? hid_uart_observation_json()
                : usb_gadget_input_observation_json();
            std::string body = std::string(head) + video +
                               "\"input\":" + input + "," +
                               "\"hardware\":" + []() {
                                   const bool capture = capture_device_present();
                                   const std::string udc_state = usb_udc_state_summary();
                                   std::string iface;
                                   std::ifstream config("/etc/pikvm/netboot.conf");
                                   for (std::string line; std::getline(config, line); ) {
                                       if (line.rfind("IFACE=", 0) == 0) { iface = line.substr(6); break; }
                                   }
                                   return std::string("{\"capture_device\":") + (capture ? "true" : "false") +
                                       ",\"usb_udc_state\":" + json_string(udc_state) +
                                       ",\"netboot_interface\":" + json_string(iface) +
                                       ",\"netboot_interface_present\":" +
                                       // No name, no lookup: SIOCGIFINDEX on "" fails anyway, but as root
                                       // the kernel first tries to load a netdev module for it (~2 ms).
                                       (!iface.empty() && if_nametoindex(iface.c_str()) ? "true" : "false") + "}";
                               }() + "," +
                               "\"action_in_progress\":" +
                               (running_action.empty() ? std::string("null") : json_string(running_action)) + "," +
                               "\"memory_finding\":" + memory_findings_latest_json() + "}\n";
            mg_http_reply(c, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                          "%s", body.c_str());
            return;
        }

        if (mg_match(hm->uri, mg_str("/api/video/health"), NULL)) {
            if (mg_strcasecmp(hm->method, mg_str("GET")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "GET required");
                return;
            }
            const std::string health = video_health_json();
            mg_http_reply(c, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                          "%s\n", health.c_str());
            return;
        }

        if (mg_match(hm->uri, mg_str("/api/device/storage"), NULL)) {
            if (mg_strcasecmp(hm->method, mg_str("GET")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "GET required");
                return;
            }
            const char *configured = std::getenv("KVM_STORAGE_STATUS_PATH");
            const char *path = configured && *configured ? configured : "/run/kvm/storage.json";
            struct stat info{};
            struct timespec now{};
            if (stat(path, &info) != 0 || !S_ISREG(info.st_mode) || info.st_size < 2 ||
                info.st_size > 65536 || clock_gettime(CLOCK_REALTIME, &now) != 0 ||
                now.tv_sec < info.st_mtim.tv_sec || now.tv_sec - info.st_mtim.tv_sec > 300) {
                reply_json_error(c, 503, "storage_unavailable", "No recent storage scan");
                return;
            }
            std::ifstream input(path);
            std::string body((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>());
            cJSON *parsed = cJSON_Parse(body.c_str());
            if (!parsed || !cJSON_IsObject(parsed)) {
                cJSON_Delete(parsed);
                reply_json_error(c, 503, "storage_unavailable", "Invalid storage scan");
                return;
            }
            cJSON_Delete(parsed);
            mg_http_reply(c, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                          "%s", body.c_str());
            return;
        }

        if (mg_match(hm->uri, mg_str("/api/agent/snapshot"), NULL)) {
            if (mg_strcasecmp(hm->method, mg_str("GET")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "GET required");
                return;
            }
            const char *configured = std::getenv("KVM_FRAME_SNAPSHOT");
            const char *path = configured && *configured ? configured : "/run/kvm/last_frame.jpg";
            struct stat frame{};
            struct timespec now{};
            bool fresh = stat(path, &frame) == 0 && S_ISREG(frame.st_mode) &&
                         frame.st_size > 0 && clock_gettime(CLOCK_REALTIME, &now) == 0;
            double age = fresh ? static_cast<double>(now.tv_sec - frame.st_mtim.tv_sec) +
                                 static_cast<double>(now.tv_nsec - frame.st_mtim.tv_nsec) / 1e9 : 0.0;
            if (!fresh || age < 0 || age > 3.0) {
                reply_json_error(c, 503, "snapshot_unavailable", "No recent video frame");
                return;
            }
            struct mg_http_serve_opts opts{};
            opts.mime_types = "jpg=image/jpeg";
            opts.extra_headers = "Cache-Control: no-store\r\n";
            mg_http_serve_file(c, hm, path, &opts);
            return;
        }

        if (kvm_try_handle_http(c, hm, audit_user.c_str(), nbd_client)) return;
        const size_t reply_at = c->send.len;
        if (netboot_try_handle_http(c, hm)) {
            if ((mg_strcasecmp(hm->method, mg_str("POST")) == 0 ||
                 mg_strcasecmp(hm->method, mg_str("DELETE")) == 0 ||
                 mg_strcasecmp(hm->method, mg_str("PATCH")) == 0) &&
                netboot_audit_wanted(c, hm, reply_at, audit_user)) {
                audit_log(audit_user, "netboot_request", std::string(hm->uri.buf, hm->uri.len),
                          "api", "submitted");
            }
            return;
        }

        struct mg_http_serve_opts opts = {.root_dir = s_root_dir};

        if (mg_match(hm->uri, mg_str("/control"), NULL)) {
            if (!ws_origin_matches_host(hm)) {
                mg_http_reply(c, 403, "Content-Type: application/json\r\n", "{\"status\":\"error\",\"error\":\"cross-origin request refused\"}\n");
                return;
            }
            mg_ws_upgrade(c, hm, NULL);
            if (c->is_websocket) s_control_sockets[c->id] = auth_session_token(hm);
        }
        else if (mg_match(hm->uri, mg_str("/api/mount_file"), NULL)) {
            if (mg_strcasecmp(hm->method, mg_str("POST")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "POST required");
                return;
            }
            struct mg_str json = hm->body;
            char *fname = mg_json_get_str(json, "$.filename");
            // An explicit empty filename ejects; a missing one is a malformed request.
            if (fname == NULL) {
                mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
                return;
            }
            std::string filename = fname;
            mg_free(fname);
            if (!filename.empty() && !upload_name_is_safe(filename)) {
                audit_log(audit_user, "mount_file", "(rejected name)", "usb", "denied");
                mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
                return;
            }
            // A missing image is the request's fault, not the hardware's: say so
            // before the gadget is touched.
            struct stat image{};
            if (!filename.empty() && (stat((std::string(s_upload_dir) + "/" + filename).c_str(), &image) != 0 ||
                                      !S_ISREG(image.st_mode))) {
                audit_log(audit_user, "mount_file", filename, "usb", "not_found");
                mg_http_reply(c, 404, "Content-Type: application/json\r\n",
                              "{\"status\":\"error\",\"error\":\"not_found\",\"message\":\"No such image\"}\n");
                return;
            }
            const std::string action = filename.empty() ? "unmount_file" : "mount_file";
            const std::string user = audit_user;
            run_hardware_action(c, filename.empty() ? "image eject" : "image mount",
                                [filename, action, user] {
                const std::string target = filename.empty() ? "(eject)" : filename;
                const UsbSwitch result = usb_switch_image(filename);
                if (result == UsbSwitch::Ok) {
                    audit_log(user, action, target, "usb", "ok");
                    return action_ok("{\"status\":\"ok\",\"mounted\":" + json_string(filename) + "}");
                }
                if (result == UsbSwitch::GadgetUnavailable) {
                    audit_log(user, action, target, "usb", "unavailable");
                    return ActionReply{503, "{\"status\":\"error\",\"error\":\"usb_gadget_unavailable\","
                                            "\"message\":\"No USB gadget is set up on this board; check kvm-usb.service\"}\n"};
                }
                // A switch that lost the keyboard and mouse still changed the media.
                audit_log(user, action, target, "usb",
                          result == UsbSwitch::InputOffline ? "input_offline" : "error");
                if (result == UsbSwitch::Refused) return ActionReply{500, "{\"status\":\"error\"}\n"};
                return usb_switch_failure_reply(result, filename);
            });
        }
        else if (mg_match(hm->uri, mg_str("/api/delete"), NULL)) {
            if (mg_strcasecmp(hm->method, mg_str("POST")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "POST required");
                return;
            }
            struct mg_str json = hm->body;
            char *fname = mg_json_get_str(json, "$.filename");
            std::string filename = (fname == NULL) ? "" : fname;
            if (fname) mg_free(fname);
            if (!upload_name_is_safe(filename)) {
                 mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
            } else {
                std::string full_path = std::string(s_upload_dir) + "/" + filename;
                if (remove(full_path.c_str()) == 0) {
                    audit_log(audit_user, "delete", filename, "usb", "ok");
                    mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"status\":\"ok\",\"deleted\":%s}\n", json_string(filename).c_str());
                } else if (errno == ENOENT) {
                    audit_log(audit_user, "delete", filename, "usb", "not_found");
                    mg_http_reply(c, 404, "Content-Type: application/json\r\n",
                                  "{\"status\":\"error\",\"error\":\"not_found\",\"message\":\"No such file\"}\n");
                } else {
                    audit_log(audit_user, "delete", filename, "usb", "error");
                    mg_http_reply(c, 500, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
                }
            }
        }
        else if (mg_match(hm->uri, mg_str("/api/files"), NULL)) {
             std::string json = get_file_list_json();
             mg_http_reply(c, 200, "Content-Type: application/json\r\n", "%s", json.c_str());
        }
        else if (mg_match(hm->uri, mg_str("/api/client_config"), NULL)) {
            // Need to retrieve HOST but handle dynamic port
            struct mg_str *host_header = mg_http_get_header(hm, "Host");
             char peer[64];
             mg_snprintf(peer, sizeof(peer), "%M", mg_print_ip, &c->rem);
             struct mg_str *forwarded_proto = mg_http_get_header(hm, "X-Forwarded-Proto");
             const char *scheme = (auth_is_loopback_address(peer) && forwarded_proto &&
                                   mg_strcasecmp(*forwarded_proto, mg_str("https")) == 0) ? "wss" : "ws";
            if (host_header) {
                 std::string url = std::string(scheme) + "://" +
                                   std::string(host_header->buf, host_header->len) + "/ws/client";
                mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"ws_url\":%s}\n", json_string(url).c_str());
            } else {
                 // Fallback if Host header is missing
                 std::string server_ip = get_server_ip();
                 mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"ws_url\":\"%s://%s/ws/client\"}\n",
                               scheme, server_ip.c_str());
            }
        }
        else if (mg_match(hm->uri, mg_str("/api/ip"), NULL)) {
             std::string ip = get_server_ip();
             mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"ip\": \"%s\"}", ip.c_str());
        }
        else if (mg_match(hm->uri, mg_str("/api/power/state"), NULL)) {
            PowerStateResult st = power_led_current();
            mg_http_reply(c, 200, "Content-Type: application/json\r\n",
                          "{\"state\":\"%s\",\"source\":\"%s\"}\n",
                          power_led_state_str(st.state), st.source);
        }
        else if (mg_match(hm->uri, mg_str("/api/reset"), NULL)) {
            if (mg_strcasecmp(hm->method, mg_str("POST")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "POST required");
                return;
            }
            if (!g_gpio.reset_pin.configured()) {
                reply_json_error(c, 503, "not_configured", "RESET_PIN not set");
                return;
            }
            const std::string user = audit_user;
            run_hardware_action(c, "reset", [user] {
                bool ok = gpio_pulse_low(g_gpio, g_gpio.reset_pin, g_gpio.reset_pulse_ms);
                audit_log(user, "reset", "", "gpio", ok ? "ok" : "error");
                if (!ok) return action_error(500, "gpio_error", "reset pulse failed");
                power_led_changed();
                return action_ok("{\"status\":\"ok\",\"action\":\"reset\"}");
            });
        }
        else if (mg_match(hm->uri, mg_str("/api/cmos-clear"), NULL)) {
            if (mg_strcasecmp(hm->method, mg_str("POST")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "POST required");
                return;
            }
            if (!have_session || !auth_is_admin(session)) {
                reply_json_error(c, 403, "forbidden", "admin role required");
                return;
            }
            if (!g_gpio.cmos_pin.configured()) {
                reply_json_error(c, 503, "not_configured", "CMOS_CLEAR_PIN not set");
                return;
            }
            char *tok = mg_json_get_str(hm->body, "$.confirm_token");
            std::string confirm = tok ? tok : "";
            if (tok) {
                memset(tok, 0, strlen(tok));
                mg_free(tok);
            }
            // Preflight only: a valid token is not consumed here. A busy hardware
            // worker must not burn it, and the worker rechecks actor, role and
            // expiry immediately before dispatch.
            if (!auth_confirm_token_valid(confirm, session.user, "cmos_clear")) {
                audit_log(audit_user, "cmos_clear", "", "gpio", "denied_token");
                reply_json_error(c, 403, "confirm_required",
                                 "valid confirm_token required");
                return;
            }
            const std::string user = audit_user;
            const std::string session_token = auth_session_token(hm);
            run_hardware_action(c, "CMOS clear", [user, session_token, confirm] {
                auto identity_valid = [&user, &session_token](AuthUser *fresh) {
                    return auth_session_token_valid(session_token, fresh) &&
                           fresh->user == user && auth_is_admin(*fresh);
                };
                auto denied_identity = [&user] {
                    audit_log(user, "cmos_clear", "", "gpio", "denied_identity");
                    return action_error(403, "forbidden", "admin session is no longer valid");
                };

                AuthUser fresh;
                if (!identity_valid(&fresh)) return denied_identity();

                // The interlock reads the LED inside the hardware worker, never a
                // cached status value. Identity and the one-time token are then
                // checked again after that read and immediately before the pulse:
                // logout, demotion, expiry or replay while the read was in progress
                // leaves the line untouched.
                PowerStateResult st = gpio_read_power_state(g_gpio);
                if (!identity_valid(&fresh)) return denied_identity();
                if (!auth_consume_confirm_token(confirm, fresh.user, "cmos_clear")) {
                    audit_log(fresh.user, "cmos_clear", "", "gpio", "denied_token");
                    return action_error(403, "confirm_required",
                                        "valid confirm_token required");
                }
                if (st.state == PowerLedState::On) {
                    audit_log(user, "cmos_clear", "", "gpio", "denied_power_on");
                    return action_error(409, "power_led_on", "CMOS clear refused while powered on");
                }
                if (st.state == PowerLedState::Unknown) {
                    audit_log(user, "cmos_clear", "", "gpio", "denied_state_unknown");
                    return action_error(409, "power_state_unknown",
                                        "CMOS clear refused while power state unknown");
                }
                bool ok = gpio_pulse_low(g_gpio, g_gpio.cmos_pin, g_gpio.cmos_pulse_ms);
                audit_log(user, "cmos_clear", "", "gpio", ok ? "ok" : "error");
                if (!ok) return action_error(500, "gpio_error", "CMOS pulse failed");
                return action_ok("{\"status\":\"ok\",\"action\":\"cmos_clear\"}");
            });
        }
        else if (mg_match(hm->uri, mg_str("/api/power"), NULL)) {
            // A GET (a link, a prefetch, a crawler) must never press the button.
            if (mg_strcasecmp(hm->method, mg_str("POST")) != 0) {
                reply_json_error(c, 405, "method_not_allowed", "POST required");
                return;
            }
            // Legacy: empty / non-JSON body → GPIO short-press pulse
            if (!body_is_json_object(hm->body)) {
                const std::string user = audit_user;
                run_hardware_action(c, "power button press", [user] {
                    return power_pulse_reply(user, "{\"status\": \"triggered\"}");
                });
                return;
            }

            char *action = mg_json_get_str(hm->body, "$.action");
            char *via_s = mg_json_get_str(hm->body, "$.via");
            std::string act = action ? action : "";
            std::string via = via_s ? via_s : "auto";
            if (action) mg_free(action);
            if (via_s) mg_free(via_s);
            if (act.empty()) {
                reply_json_error(c, 400, "invalid_action", "action required");
                return;
            }
            if (via.empty()) via = "auto";

            // The BMC is used only when asked for by name and verified on this target;
            // "auto" stays on the hub's own pins.
            if (via == "bmc") {
                const char *verified = std::getenv("KVM_BMC_VERIFIED");
                if (!verified || std::strcmp(verified, "1") != 0) {
                    reply_json_error(c, 503, "bmc_unavailable", "BMC not enabled");
                    return;
                }
                if (act != "on" && act != "off" && act != "force_off" && act != "cycle" && act != "reset") {
                    reply_json_error(c, 400, "invalid_action", "unknown power action");
                    return;
                }
                bmc_proxy_power(c, act, audit_user);
                return;
            }
            if (via != "auto" && via != "gpio") {
                reply_json_error(c, 400, "invalid_via", "via must be auto|gpio|bmc");
                return;
            }

            if (act == "reset") {
                reply_json_error(c, 400, "use_reset_endpoint", "use POST /api/reset");
                return;
            }

            if (act != "pulse" && act != "on" && act != "off" && act != "cycle") {
                reply_json_error(c, 400, "invalid_action", "unknown power action");
                return;
            }

            const std::string user = audit_user;
            if (act == "pulse") {
                run_hardware_action(c, "power button press", [user] {
                    return power_pulse_reply(user, "{\"status\":\"ok\",\"action\":\"pulse\",\"via\":\"gpio\"}");
                });
                return;
            }

            if (act == "on" || act == "off") {
                const bool want_on = act == "on";
                run_hardware_action(c, want_on ? "power on" : "power off", [user, want_on] {
                    // The pin only toggles, so on/off needs a fresh LED reading first.
                    PowerStateResult st = gpio_read_power_state(g_gpio);
                    if (st.state == PowerLedState::Unknown) {
                        return action_error(409, "state_unknown", want_on
                                            ? "cannot on via gpio without power LED state"
                                            : "cannot off via gpio without power LED state");
                    }
                    if (want_on && st.state == PowerLedState::On)
                        return action_error(409, "already_on", "target already powered on");
                    if (!want_on && st.state == PowerLedState::Off)
                        return action_error(409, "already_off", "target already powered off");
                    return power_pulse_reply(user, want_on
                                             ? "{\"status\":\"ok\",\"action\":\"on\",\"via\":\"gpio\"}"
                                             : "{\"status\":\"ok\",\"action\":\"off\",\"via\":\"gpio\"}");
                });
                return;
            }

            // cycle. GPIO honesty: the pulse toggles, so when on it is pressed
            // twice with a settle between; when off or unknown, once (best effort).
            run_hardware_action(c, "power cycle", [user] {
                PowerStateResult st = gpio_read_power_state(g_gpio);
                if (!gpio_power_pulse(user.c_str()))
                    return action_error(500, "gpio_error", "power pulse failed");
                if (st.state == PowerLedState::On) {
                    usleep(2000000);  // settle before the second press
                    if (!gpio_power_pulse(user.c_str()))
                        return action_error(500, "gpio_error", "power pulse failed");
                }
                power_led_changed();
                return action_ok("{\"status\":\"ok\",\"action\":\"cycle\",\"via\":\"gpio\"}");
            });
        }
        else {
            mg_http_serve_dir(c, hm, &opts);
        }
    }
    // WEBSOCKET (HID)
    else if (ev == MG_EV_WS_MSG) {
        if (kvm_try_handle_ws(c, ev, ev_data)) return;
        // Input comes only from /control. The disk socket is authorized for disk
        // use (an nbd token is enough), even after another client replaces it.
        if (!s_control_sockets.count(c->id)) return;

        struct mg_ws_message *wm = (struct mg_ws_message *) ev_data;
        mg_str json = mg_str_n(wm->data.buf, wm->data.len);

        char *type = mg_json_get_str(json, "$.type");
        if (type) {
            if (strcmp(type, "keyboard") == 0) {
                uint8_t modifiers = 0;
                uint8_t keys[6] = {0};
                double m = 0;
                if (mg_json_get_num(json, "$.modifiers", &m)) modifiers = (uint8_t)control_number(m, 0, 255);
                for(int i=0; i<6; ++i) {
                    char p[32]; snprintf(p,32,"$.keys[%d]",i);
                    double v=0; if(mg_json_get_num(json,p,&v)) keys[i]=(uint8_t)control_number(v, 0, 255);
                }
                const bool down = modifiers || std::any_of(keys, keys + 6, [](uint8_t key) { return key != 0; });
                hid_note_report(HID_DEV_KEYBOARD, c->id, down, send_kybd_report(modifiers, keys));
            }
            else if (strcmp(type, "mouse") == 0) {
                uint8_t buttons = 0;
                int8_t dx=0, dy=0, wheel=0;
                double v=0;
                // Get buttons
                if (mg_json_get_num(json, "$.buttons", &v)) buttons = (uint8_t)control_number(v, 0, 255);
                
                // Get movement (Cleaned up logic)
                if (mg_json_get_num(json, "$.movementX", &v)) dx = (int8_t)control_number(v, -127, 127);
                if (mg_json_get_num(json, "$.movementY", &v)) dy = (int8_t)control_number(v, -127, 127);
                if (mg_json_get_num(json, "$.deltaY", &v))    wheel = (int8_t)control_number(v, -127, 127);

                hid_note_report(HID_DEV_MOUSE, c->id, buttons != 0, send_mouse_report(buttons, dx, dy, wheel));
            }
            else if (strcmp(type, "mouse_abs") == 0 && hid_uart_enabled()) {
                // Only the input emulator has an absolute pointer; the gadget's mouse is relative.
                // x and y are 0..32767 across the target's screen.
                uint8_t buttons = 0;
                uint16_t x = 0, y = 0;
                int8_t wheel = 0;
                double v = 0;
                if (mg_json_get_num(json, "$.buttons", &v)) buttons = (uint8_t)control_number(v, 0, 255);
                if (mg_json_get_num(json, "$.x", &v)) x = (uint16_t)control_number(v, 0, 32767);
                if (mg_json_get_num(json, "$.y", &v)) y = (uint16_t)control_number(v, 0, 32767);
                if (mg_json_get_num(json, "$.deltaY", &v)) wheel = (int8_t)control_number(v, -127, 127);
                if (hid_uart_mouse_absolute(buttons, x, y, wheel)) {
                    s_pointer_x = x;
                    s_pointer_y = y;
                    hid_note_report(HID_DEV_POINTER, c->id, buttons != 0, true);
                }
            }
            mg_free(type);
        }
    }
}

int main(int argc, char *argv[]) {
    (void)argc;
    (void)argv;
    // Mongoose logs a character at a time to stdout, which is fully buffered into the journal or a file:
    // a line from the NBD thread could wait there until some later std::endl. Each line goes out whole.
    std::setvbuf(stdout, nullptr, _IOLBF, 0);
    std::signal(SIGINT, stop_server);
    std::signal(SIGTERM, stop_server);
    mkdir(s_upload_dir, 0755);
    UploadDirectory upload_storage;
    std::string storage_error;
    if (!upload_storage.open(s_upload_dir, storage_error)) {
        std::cerr << storage_error << std::endl;
        return 1;
    }
    if (upload_storage.recovered_files() != 0)
        std::cout << "Removed " << upload_storage.recovered_files()
                  << " abandoned upload(s)." << std::endl;
    gpio_configure_at_startup();
    auth_init();
    audit_init();
    
    // --- Environment Variables ---
    
    // 1. Handle LOG_LEVEL (from service file)
    const char* env_log = std::getenv("LOG_LEVEL");
    int log_level = MG_LL_DEBUG; // Default fallback
    if (env_log) {
        std::string lvl = env_log;
        if (lvl == "error") log_level = MG_LL_ERROR;
        else if (lvl == "info") log_level = MG_LL_INFO;
        else if (lvl == "debug") log_level = MG_LL_DEBUG;
        else if (lvl == "verbose") log_level = MG_LL_VERBOSE;
    }
    mg_log_set(log_level); 

    // 2. Handle PORT / LISTEN_ADDR
    // Default to loopback behind Caddy; external lab access requires an explicit override.
    const char* env_port = std::getenv("PORT");
    std::string port = env_port ? env_port : "8000";
    const char* env_listen = std::getenv("LISTEN_ADDR");
    std::string listen = env_listen && env_listen[0] ? env_listen : "127.0.0.1";
    // An IPv6 address needs brackets in the URL (LISTEN_ADDR=:: or [::] both work). On [::] Linux
    // also accepts IPv4 (as ::ffff:a.b.c.d, unless net.ipv6.bindv6only is set).
    if (listen.find(':') != std::string::npos && listen.front() != '[') listen = "[" + listen + "]";
    std::string http_addr = "http://" + listen + ":" + port;

    // Initial Open
    if (hid_uart_init()) {
        std::cout << "HID output: input emulator over " << std::getenv("KVM_HID_UART") << std::endl;
    } else {
        std::lock_guard<std::mutex> lock(s_hid_fd_mutex);
        hid_open_missing_locked();
        if (g_kybd_fd < 0) std::cerr << "Warning: Failed to open /dev/hidg0" << std::endl;
        if (g_mouse_fd < 0) std::cerr << "Warning: Failed to open /dev/hidg1" << std::endl;
    }

    struct mg_mgr mgr;
    mg_mgr_init(&mgr);
    if (!netboot_init()) {
        std::cerr << "Failed to initialize the netboot image catalog" << std::endl;
        return 1;
    }
    kvm_startup();
    mg_timer_add(&mgr, 1000, MG_TIMER_REPEAT, kvm_recheck_disk, nullptr);
    if (hid_uart_enabled()) {
        mg_timer_add(&mgr, HID_KEEPALIVE_MS, MG_TIMER_REPEAT, hid_keepalive_timer, NULL);
    }
    s_mgr = &mgr;
    // How often open keyboard and mouse sockets are checked against their session.
    const char *recheck = std::getenv("KVM_SESSION_RECHECK_S");
    int recheck_s = recheck && *recheck ? std::atoi(recheck) : 30;
    if (recheck_s < 1 || recheck_s > 3600) recheck_s = 30;
    mg_timer_add(&mgr, static_cast<uint64_t>(recheck_s) * 1000, MG_TIMER_REPEAT, session_recheck_timer, NULL);
    // Finished URL imports join the catalog within a second, watched or not.
    mg_timer_add(&mgr, 1000, MG_TIMER_REPEAT, netboot_timer, NULL);

    struct mg_connection *listener = mg_http_listen(&mgr, http_addr.c_str(), ev_handler, NULL);
    if (listener == NULL) {
        std::cerr << "Failed to listen on " << http_addr << std::endl;
        return 1;
    }
    // PORT=0 takes a free port. KVM_PORT_FILE, if set, receives the port bound, written whole
    // (by rename), so whoever started the server knows where it is without racing for a port.
    const unsigned bound_port = mg_ntohs(listener->loc.port);
    if (const char *port_file = std::getenv("KVM_PORT_FILE"); port_file && *port_file) {
        const std::string temp = std::string(port_file) + ".tmp";
        std::ofstream out(temp, std::ios::trunc);
        out << bound_port << "\n";
        out.close();
        if (!out || std::rename(temp.c_str(), port_file) != 0) {
            std::cerr << "Failed to write the listening port to " << port_file << std::endl;
            return 1;
        }
    }
    deferred_init(&mgr, listener->id);
    power_led_start();

    std::cout << "PiKVM Server Started on http://" << listen << ":" << bound_port << std::endl;
    if (listen != "127.0.0.1" && !auth_disabled()) {
        std::cout << "Note: listening on " << listen
                  << " with auth enabled. Prefer LISTEN_ADDR=127.0.0.1 behind Caddy.\n";
    }
    std::cout << "GPIO (" << gpio_backend_name(g_gpio.backend) << ") Power: " << g_gpio.power_pin.describe()
              << " Reset: " << g_gpio.reset_pin.describe()
              << " CMOS: " << g_gpio.cmos_pin.describe()
              << " LED: " << g_gpio.power_led_pin.describe() << std::endl;

    while (s_running) mg_mgr_poll(&mgr, upload_poll_timeout_ms());

    kvm_shutdown();  // the network drive's last writes, while its client is still there
    // Let a running pulse or rebind finish so no pin is left driven low.
    deferred_shutdown();
    power_led_stop();
    mg_mgr_free(&mgr);
    upload_shutdown();
    hid_uart_close();
    if (g_kybd_fd >= 0) close(g_kybd_fd);
    if (g_mouse_fd >= 0) close(g_mouse_fd);
    return 0;
}
