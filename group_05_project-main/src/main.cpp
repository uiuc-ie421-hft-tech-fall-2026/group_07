#include "vendor/mongoose.h"
#include "vendor/cJSON.h"
#include "kvm_server.hpp" 
#include "netboot.hpp"

#define MG_IO_SIZE 262144  // 256KB
#define MG_MAX_RECV_SIZE (10ULL * 1024 * 1024 * 1024) 
#define MG_MAX_HTTP_SIZE (10ULL * 1024 * 1024 * 1024) 

#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <iostream>
#include <fstream>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <dirent.h>
#include <vector>
#include <algorithm>
#include <sstream> 
#include <cstdlib>

// --- Network Headers ---
#include <ifaddrs.h>
#include <netinet/in.h>
#include <arpa/inet.h>

// --- Configuration ---

static const char *s_root_dir  = "web";         
static const char *s_upload_dir = "uploads";    
static const char *s_config_file = "config/gpio_pinout.conf"; 

static const char *s_usb_lun_file = "/sys/kernel/config/usb_gadget/pikvm/functions/mass_storage.usb0/lun.0/file";

// HTTP upload and mount requests only accept plain upload basenames. Keep
// set_usb_image's /dev handling intact for the internal NBD path.
static bool is_safe_upload_filename(const std::string& filename) {
    if (filename.empty() || filename.size() > 180 || filename == "." || filename == "..") return false;
    for (unsigned char ch : filename) {
        const bool alphanumeric = (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') ||
                                  (ch >= '0' && ch <= '9');
        if (!alphanumeric && ch != ' ' && ch != '.' && ch != '_' && ch != '-' &&
            ch != '(' && ch != ')' && ch != '"') return false;
    }
    return true;
}

static std::string serialize_json(cJSON *value) {
    if (value == NULL) return "{}";
    char *serialized = cJSON_PrintUnformatted(value);
    cJSON_Delete(value);
    if (serialized == NULL) return "{}";
    std::string result(serialized);
    std::free(serialized);
    return result;
}

static void reply_json(struct mg_connection *c, int status, cJSON *value) {
    std::string body = serialize_json(value);
    mg_http_reply(c, status, "Content-Type: application/json\r\n", "%s\n", body.c_str());
}

static cJSON *filename_response(const char *status, const char *field, const std::string& filename) {
    cJSON *body = cJSON_CreateObject();
    if (body == NULL) return NULL;
    cJSON_AddStringToObject(body, "status", status);
    cJSON_AddStringToObject(body, field, filename.c_str());
    return body;
}

// Global HID file descriptors
int g_kybd_fd = -1;
int g_mouse_fd = -1;

// Global GPIO Config
int g_power_pin = 17; 

// --- Helper: Load GPIO Config ---
void load_gpio_config() {
    std::ifstream infile(s_config_file);
    if (!infile.is_open()) {
        std::cerr << "Warning: Could not open " << s_config_file << ". Using default PIN " << g_power_pin << std::endl;
        return;
    }

    std::string line;
    while (std::getline(infile, line)) {
        if (line.empty() || line[0] == '#') continue;
        std::istringstream is_line(line);
        std::string key;
        if (std::getline(is_line, key, '=')) {
            std::string value;
            if (std::getline(is_line, value)) {
                key.erase(0, key.find_first_not_of(" \t"));
                key.erase(key.find_last_not_of(" \t") + 1);
                value.erase(0, value.find_first_not_of(" \t"));
                value.erase(value.find_last_not_of(" \t") + 1);

                if (key == "POWER_PIN") {
                    try {
                        g_power_pin = std::stoi(value);
                        std::cout << "Config: Loaded POWER_PIN=" << g_power_pin << std::endl;
                    } catch (...) {
                        std::cerr << "Config Error: Invalid number for POWER_PIN: " << value << std::endl;
                    }
                }
            }
        }
    }
    infile.close();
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
// What the last media switch did, for the HTTP reply. The mongoose loop is
// single-threaded, so switches never overlap.
struct UsbSwitchReport {
    std::string error;          // empty when the media switch completed
    bool hid_was_open = false;  // keyboard or mouse was open before the switch
    bool hid_open = false;      // both are open after it
};
static UsbSwitchReport g_last_usb_switch;

static bool bind_udc() {
    return system("ls /sys/class/udc | head -n 1 > /sys/kernel/config/usb_gadget/pikvm/UDC") == 0;
}

static void reopen_hid() {
    if (g_kybd_fd < 0) g_kybd_fd = open("/dev/hidg0", O_WRONLY);
    if (g_kybd_fd < 0) std::cerr << "Warning: Failed to reopen /dev/hidg0" << std::endl;
    if (g_mouse_fd < 0) g_mouse_fd = open("/dev/hidg1", O_WRONLY);
    if (g_mouse_fd < 0) std::cerr << "Warning: Failed to reopen /dev/hidg1" << std::endl;
}

// Returns true when the requested media is attached and the gadget is bound
// again. Every failure path still rebinds the gadget and reopens keyboard and
// mouse, so a failed switch never leaves the host without input;
// g_last_usb_switch records whether that worked.
bool set_usb_image(const std::string& filename) {
    g_last_usb_switch = UsbSwitchReport();
    std::string full_path = "";

    if (!filename.empty()) {
        if (filename[0] == '/') full_path = filename;
        else full_path = std::string(s_upload_dir) + "/" + filename;

        if (full_path.find("/dev/") != 0 && access(full_path.c_str(), F_OK) == -1) {
            std::cerr << "Error: File does not exist: " << full_path << std::endl;
            g_last_usb_switch.error = "missing_file";
            g_last_usb_switch.hid_was_open = g_last_usb_switch.hid_open = g_kybd_fd >= 0 && g_mouse_fd >= 0;
            return false;
        }
    }

    std::cout << "Initiating USB Cycle..." << std::endl;
    g_last_usb_switch.hid_was_open = g_kybd_fd >= 0 || g_mouse_fd >= 0;

    // 1. Close the HID devices; the gadget is about to go away under them.
    if (g_kybd_fd >= 0) { close(g_kybd_fd); g_kybd_fd = -1; }
    if (g_mouse_fd >= 0) { close(g_mouse_fd); g_mouse_fd = -1; }

    // 2. Unbind UDC
    int ret = system("echo '' > /sys/kernel/config/usb_gadget/pikvm/UDC");
    if (ret != 0) std::cerr << "Warning: Failed to unbind UDC.\n";

    usleep(500000);

    // 3. Switch LUN. On failure the LUN keeps its old media; carry on to rebind.
    std::string cmd;
    if (full_path.empty()) cmd = "echo > " + std::string(s_usb_lun_file);
    else cmd = "echo '" + full_path + "' > " + std::string(s_usb_lun_file);

    if (system(cmd.c_str()) != 0) {
        std::cerr << "Error: Failed to update LUN file; keeping the previous media.\n";
        g_last_usb_switch.error = "lun_write_failed";
    }

    // 4. Rebind UDC, once more after a pause if the first attempt fails.
    if (!bind_udc()) {
        usleep(500000);
        if (!bind_udc()) {
            std::cerr << "Error: Failed to rebind UDC.\n";
            if (g_last_usb_switch.error.empty()) g_last_usb_switch.error = "udc_rebind_failed";
        }
    }

    usleep(1000000); // Wait for stabilization

    std::cout << "Reopening HID devices..." << std::endl;
    reopen_hid();
    g_last_usb_switch.hid_open = g_kybd_fd >= 0 && g_mouse_fd >= 0;

    if (!g_last_usb_switch.error.empty()) return false;
    if (full_path.empty()) std::cout << "Success: Drive Ejected.\n";
    else std::cout << "Success: Drive Mounted: " << full_path << "\n";
    return true;
}

// The keyboard and mouse state after the last switch: "restored", "lost" (open
// before, not after) or "unavailable" (not open before either).
static const char *last_switch_hid_state() {
    if (g_last_usb_switch.hid_open) return "restored";
    return g_last_usb_switch.hid_was_open ? "lost" : "unavailable";
}

// --- Helper: Store an upload ---
// Write to a hidden temporary file beside the destination, check every write,
// fsync and close, and only then rename it over the final name. A full disk or
// any other error leaves an existing file of the same name untouched.
static bool write_upload_atomically(const std::string& filepath, const char *data, size_t len) {
    std::string tmp = std::string(s_upload_dir) + "/.upload-XXXXXX";
    std::vector<char> tmpl(tmp.begin(), tmp.end());
    tmpl.push_back('\0');
    int fd = mkstemp(tmpl.data());
    if (fd < 0) {
        perror("Upload: cannot create temporary file");
        return false;
    }
    bool ok = true;
    size_t done = 0;
    while (done < len) {
        ssize_t n = write(fd, data + done, len - done);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) {
            perror("Upload: write failed");
            ok = false;
            break;
        }
        done += static_cast<size_t>(n);
    }
    if (ok && fsync(fd) != 0) { perror("Upload: fsync failed"); ok = false; }
    if (close(fd) != 0) { perror("Upload: close failed"); ok = false; }
    if (ok && chmod(tmpl.data(), 0644) == 0 && rename(tmpl.data(), filepath.c_str()) == 0) return true;
    if (ok) perror("Upload: rename failed");
    unlink(tmpl.data());
    return false;
}

// --- Helper: List files ---
std::string get_file_list_json() {
    cJSON *files = cJSON_CreateArray();
    if (files == NULL) return "[]";
    DIR *dir;
    struct dirent *ent;
    if ((dir = opendir(s_upload_dir)) != NULL) {
        while ((ent = readdir(dir)) != NULL) {
            if (ent->d_name[0] == '.') continue;
            cJSON_AddItemToArray(files, cJSON_CreateString(ent->d_name));
        }
        closedir(dir);
    }
    return serialize_json(files);
}

// --- HID Helper Functions ---
void send_mouse_report(uint8_t buttons, int8_t dx, int8_t dy, int8_t wheel) {
    if (g_mouse_fd < 0) return;
    uint8_t report[4] = {buttons, (uint8_t)dx, (uint8_t)dy, (uint8_t)wheel};
    
    ssize_t sent = write(g_mouse_fd, report, sizeof(report));
    if (sent < 0) {
        perror("Error writing to mouse HID");
    } else if (sent != sizeof(report)) {
        std::cerr << "Warning: Short write to mouse HID" << std::endl;
    }
}

void send_kybd_report(uint8_t modifiers, const uint8_t keys[6]) {
    if (g_kybd_fd < 0) return;
    uint8_t report[8] = {0};
    report[0] = modifiers;
    memcpy(&report[2], keys, 6);
    
    if (write(g_kybd_fd, report, sizeof(report)) < 0) {
        perror("Error writing to keyboard HID");
    }
}

// --- Mongoose Event Handler ---
static void ev_handler(struct mg_connection *c, int ev, void *ev_data) {
    if (ev == MG_EV_CLOSE) {
        kvm_on_close(c);
        return;
    }
    if (ev == MG_EV_HTTP_HDRS) {
        struct mg_http_message *hm = (struct mg_http_message *) ev_data;
        if (netboot_handle_http_headers(c, hm)) return;
    }
    if (ev == MG_EV_HTTP_MSG) {
        struct mg_http_message *hm = (struct mg_http_message *) ev_data;
        if (kvm_try_handle_http(c, hm)) return;
        if (netboot_try_handle_http(c, hm)) return;

        struct mg_http_serve_opts opts = {.root_dir = s_root_dir};

        if (mg_match(hm->uri, mg_str("/control"), NULL)) {
            mg_ws_upgrade(c, hm, NULL);
        }
        else if (mg_match(hm->uri, mg_str("/api/upload"), NULL)) {
            struct mg_http_part part;
            size_t pos = 0;
            while ((pos = mg_http_next_multipart(hm->body, pos, &part)) > 0) {
                if (part.name.len > 0) {
                    std::string filename;
                    if (part.filename.len > 0) filename.assign(part.filename.buf, part.filename.len);
                    if (!filename.empty() && filename.front() == '"') filename.erase(0, 1);
                    if (!filename.empty() && filename.back() == '"') filename.pop_back();

                    if (!is_safe_upload_filename(filename)) {
                        mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
                        return;
                    }
                    
                    std::string filepath = std::string(s_upload_dir) + "/" + filename;
                    std::cout << "Receiving upload: " << filepath << " (" << part.body.len << " bytes)" << std::endl;
                    
                    if (write_upload_atomically(filepath, part.body.buf, part.body.len)) {
                        cJSON *response = filename_response("ok", "filename", filename);
                        if (response != NULL) {
                            cJSON_AddNumberToObject(response, "size", static_cast<double>(part.body.len));
                            reply_json(c, 200, response);
                        } else {
                            mg_http_reply(c, 500, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
                        }
                    } else {
                        mg_http_reply(c, 500, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
                    }
                    return;
                }
            }
            mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
        }
        else if (mg_match(hm->uri, mg_str("/api/mount_file"), NULL)) {
            struct mg_str json = hm->body;
            char *fname = mg_json_get_str(json, "$.filename");
            if (fname == NULL) {
                mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
                return;
            }
            std::string filename = fname;
            if (fname) mg_free(fname);
            if (!filename.empty() && !is_safe_upload_filename(filename)) {
                mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
                return;
            }
            bool switched = set_usb_image(filename);
            bool hid_lost = std::strcmp(last_switch_hid_state(), "lost") == 0;
            cJSON *body = switched && !hid_lost ? filename_response("ok", "mounted", filename)
                                                : cJSON_CreateObject();
            if (body == NULL) {
                mg_http_reply(c, 500, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
                return;
            }
            if (!switched || hid_lost) {
                cJSON_AddStringToObject(body, "status", "error");
                cJSON_AddStringToObject(body, "error", switched ? "hid_not_restored"
                                                                : g_last_usb_switch.error.c_str());
                if (switched) cJSON_AddStringToObject(body, "mounted", filename.c_str());
            }
            cJSON_AddStringToObject(body, "keyboardMouse", last_switch_hid_state());
            reply_json(c, switched && !hid_lost ? 200 : 500, body);
        }
        else if (mg_match(hm->uri, mg_str("/api/delete"), NULL)) {
            struct mg_str json = hm->body;
            char *fname = mg_json_get_str(json, "$.filename");
            std::string filename = (fname == NULL) ? "" : fname;
            if (fname) mg_free(fname);
            if (!is_safe_upload_filename(filename)) {
                 mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
            } else {
                std::string full_path = std::string(s_upload_dir) + "/" + filename;
                if (remove(full_path.c_str()) == 0) reply_json(c, 200, filename_response("ok", "deleted", filename));
                else mg_http_reply(c, 500, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
            }
        }
        else if (mg_match(hm->uri, mg_str("/api/files"), NULL)) {
             std::string json = get_file_list_json();
             mg_http_reply(c, 200, "Content-Type: application/json\r\n", "%s", json.c_str());
        }
        else if (mg_match(hm->uri, mg_str("/api/client_config"), NULL)) {
            // Need to retrieve HOST but handle dynamic port
            struct mg_str *host_header = mg_http_get_header(hm, "Host");
            if (host_header) {
                mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"ws_url\":\"ws://%.*s/ws/client\"}\n", (int) host_header->len, host_header->buf);
            } else {
                 // Fallback if Host header is missing
                 std::string server_ip = get_server_ip();
                 mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"ws_url\":\"ws://%s/ws/client\"}\n", server_ip.c_str());
            }
        }
        else if (mg_match(hm->uri, mg_str("/api/ip"), NULL)) {
             std::string ip = get_server_ip();
             mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"ip\": \"%s\"}", ip.c_str());
        }
        else if (mg_match(hm->uri, mg_str("/api/power"), NULL)) {
             // Report the press only if every GPIO step ran; always try to release.
             std::string pin_str = std::to_string(g_power_pin);
             bool ok = system(("pinctrl set " + pin_str + " op dh").c_str()) == 0;
             if (ok) {
                 ok = system(("pinctrl set " + pin_str + " dl").c_str()) == 0;
                 usleep(200000);
             }
             bool released = system(("pinctrl set " + pin_str + " dh").c_str()) == 0;
             if (ok && released) {
                 mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"status\": \"triggered\"}");
             } else {
                 std::cerr << "Power: GPIO " << pin_str << " command failed" << std::endl;
                 mg_http_reply(c, 500, "Content-Type: application/json\r\n",
                               "{\"status\":\"error\",\"error\":\"gpio_failed\"}\n");
             }
        }
        else {
            mg_http_serve_dir(c, hm, &opts);
        }
    }
    // WEBSOCKET (HID)
    else if (ev == MG_EV_WS_MSG) {
        if (kvm_try_handle_ws(c, ev, ev_data)) return;

        struct mg_ws_message *wm = (struct mg_ws_message *) ev_data;
        mg_str json = mg_str_n(wm->data.buf, wm->data.len);

        char *type = mg_json_get_str(json, "$.type");
        if (type) {
            if (strcmp(type, "keyboard") == 0) {
                uint8_t modifiers = 0;
                uint8_t keys[6] = {0};
                double m = 0;
                if (mg_json_get_num(json, "$.modifiers", &m)) modifiers = (uint8_t)m;
                for(int i=0; i<6; ++i) {
                    char p[32]; snprintf(p,32,"$.keys[%d]",i);
                    double v=0; if(mg_json_get_num(json,p,&v)) keys[i]=(uint8_t)v;
                }
                send_kybd_report(modifiers, keys);
            }
            else if (strcmp(type, "mouse") == 0) {
                uint8_t buttons = 0;
                int8_t dx=0, dy=0, wheel=0;
                double v=0;
                // Get buttons
                if (mg_json_get_num(json, "$.buttons", &v)) buttons = (uint8_t)v;
                
                // Get movement (Cleaned up logic)
                if (mg_json_get_num(json, "$.movementX", &v)) dx = (int8_t)std::max(-127, std::min(127, (int)v));
                if (mg_json_get_num(json, "$.movementY", &v)) dy = (int8_t)std::max(-127, std::min(127, (int)v));
                if (mg_json_get_num(json, "$.deltaY", &v))    wheel = (int8_t)std::max(-127, std::min(127, (int)v));

                send_mouse_report(buttons, dx, dy, wheel);
            }
            mg_free(type);
        }
    }
}

int main(int argc, char *argv[]) {
    mkdir(s_upload_dir, 0755);
    load_gpio_config();
    
    // --- UPDATED: Handle Environment Variables ---
    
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

    // 2. Handle PORT (from service file)
    const char* env_port = std::getenv("PORT");
    std::string port = env_port ? env_port : "8000";
    // 3. Handle LISTEN_ADDR. This historical server has no login, so it
    // listens on loopback unless told otherwise.
    const char* env_listen = std::getenv("LISTEN_ADDR");
    std::string listen = (env_listen && *env_listen) ? env_listen : "127.0.0.1";
    std::string http_addr = "http://" + listen + ":" + port;
    if (listen != "127.0.0.1" && listen != "localhost" && listen != "::1") {
        std::cerr << "WARNING: listening on " << listen << " with no login: anyone who can reach "
                  << "this port controls the server. The deployable hub is on the main branch." << std::endl;
    }

    // --- End Updates ---

    // Initial Open
    g_kybd_fd = open("/dev/hidg0", O_WRONLY);
    if (g_kybd_fd < 0) std::cerr << "Warning: Failed to open /dev/hidg0" << std::endl;
    
    g_mouse_fd = open("/dev/hidg1", O_WRONLY);
    if (g_mouse_fd < 0) std::cerr << "Warning: Failed to open /dev/hidg1" << std::endl;

    struct mg_mgr mgr;
    mg_mgr_init(&mgr);
    if (!netboot_init()) {
        std::cerr << "Failed to initialize the netboot image catalog" << std::endl;
        return 1;
    }
    kvm_startup(); 

    // Use the dynamic http_addr
    if (mg_http_listen(&mgr, http_addr.c_str(), ev_handler, NULL) == NULL) {
        std::cerr << "Failed to listen on " << http_addr << std::endl;
        return 1;
    }

    std::cout << "PiKVM Server Started on " << http_addr << std::endl;
    std::cout << "Power Pin: " << g_power_pin << std::endl;

    for (;;) mg_mgr_poll(&mgr, 1000);

    mg_mgr_free(&mgr);
    if (g_kybd_fd >= 0) close(g_kybd_fd);
    if (g_mouse_fd >= 0) close(g_mouse_fd);
    return 0;
}
