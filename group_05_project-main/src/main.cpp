#include "vendor/mongoose.h"
#include "kvm_server.hpp"
#include "auth.hpp"
#include "audit.hpp"

#define MG_IO_SIZE 262144  // 256KB
#define MG_MAX_RECV_SIZE (10ULL * 1024 * 1024 * 1024) 
#define MG_MAX_HTTP_SIZE (10ULL * 1024 * 1024 * 1024) 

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
bool set_usb_image(const std::string& filename) {
    std::string full_path = "";
    
    if (!filename.empty()) {
        if (filename[0] == '/') full_path = filename;
        else full_path = std::string(s_upload_dir) + "/" + filename;

        if (full_path.find("/dev/") != 0 && access(full_path.c_str(), F_OK) == -1) {
            std::cerr << "Error: File does not exist: " << full_path << std::endl;
            return false;
        }
    }

    std::cout << "Initiating USB Cycle..." << std::endl;

    // 1. Close FDs only once
    if (g_kybd_fd >= 0) { close(g_kybd_fd); g_kybd_fd = -1; }
    if (g_mouse_fd >= 0) { close(g_mouse_fd); g_mouse_fd = -1; }

    // 2. Unbind UDC
    int ret = system("echo '' > /sys/kernel/config/usb_gadget/pikvm/UDC");
    if (ret != 0) std::cerr << "Warning: Failed to unbind UDC.\n";
    
    usleep(500000); 

    // 3. Switch LUN
    std::string cmd;
    if (full_path.empty()) cmd = "echo > " + std::string(s_usb_lun_file);
    else cmd = "echo '" + full_path + "' > " + std::string(s_usb_lun_file);
    
    ret = system(cmd.c_str());
    if (ret != 0) {
        std::cerr << "Error: Failed to update LUN file.\n";
        return false;
    }

    // 4. Rebind UDC
    ret = system("ls /sys/class/udc | head -n 1 > /sys/kernel/config/usb_gadget/pikvm/UDC");
    if (ret != 0) {
        std::cerr << "Error: Failed to rebind UDC.\n";
        return false;
    }

    usleep(1000000); // Wait for stabilization
    
    std::cout << "Reopening HID devices..." << std::endl;
    g_kybd_fd = open("/dev/hidg0", O_WRONLY);
    if (g_kybd_fd < 0) std::cerr << "Warning: Failed to reopen /dev/hidg0" << std::endl;
    
    g_mouse_fd = open("/dev/hidg1", O_WRONLY);
    if (g_mouse_fd < 0) std::cerr << "Warning: Failed to reopen /dev/hidg1" << std::endl;

    if (full_path.empty()) std::cout << "Success: Drive Ejected.\n";
    else std::cout << "Success: Drive Mounted: " << full_path << "\n";

    return true;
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
            json += "\"" + std::string(ent->d_name) + "\"";
            first = false;
        }
        closedir(dir);
    }
    json += "]";
    return json;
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

static void reply_unauthorized(struct mg_connection *c) {
    mg_http_reply(c, 401, "Content-Type: application/json\r\n",
                  "{\"error\":\"unauthorized\",\"message\":\"authentication required\"}\n");
}

// --- Mongoose Event Handler ---
static void ev_handler(struct mg_connection *c, int ev, void *ev_data) {
    if (ev == MG_EV_CLOSE) {
        kvm_on_close(c);
        return;
    }
    if (ev == MG_EV_HTTP_MSG) {
        struct mg_http_message *hm = (struct mg_http_message *) ev_data;

        // Auth routes (login/logout/me/verify) — login & verify are public
        if (auth_handle_http(c, hm)) return;

        // Gate /api/*, /control, /ws* (except public auth paths above)
        if (!auth_is_public(hm)) {
            AuthUser user;
            if (!auth_check(hm, &user)) {
                reply_unauthorized(c);
                return;
            }
            // Stash for mutation handlers via re-check; user available below
            (void)user;
        }

        AuthUser session;
        bool have_session = auth_check(hm, &session);
        const std::string audit_user = have_session ? session.user : "anonymous";

        if (audit_handle_http(c, hm)) return;

        if (mg_match(hm->uri, mg_str("/api/capabilities"), NULL)) {
            // Current truth for this prototype: GPIO power only
            mg_http_reply(c, 200, "Content-Type: application/json\r\n",
                          "{\"gpio\":true,\"bmc\":false,\"netboot\":false,"
                          "\"iscsi\":false,\"nfs\":false,\"usb_ncm\":false,"
                          "\"thermal_camera\":false,\"agent\":false,\"wireguard\":false}\n");
            return;
        }

        if (kvm_try_handle_http(c, hm, audit_user.c_str())) return;

        struct mg_http_serve_opts opts = {.root_dir = s_root_dir};

        if (mg_match(hm->uri, mg_str("/control"), NULL)) {
            mg_ws_upgrade(c, hm, NULL);
        }
        else if (mg_match(hm->uri, mg_str("/api/upload"), NULL)) {
            struct mg_http_part part;
            size_t pos = 0;
            while ((pos = mg_http_next_multipart(hm->body, pos, &part)) > 0) {
                if (part.name.len > 0) {
                    std::string filename = "upload.img";
                    if (part.filename.len > 0) filename = std::string(part.filename.buf, part.filename.len);
                    if (!filename.empty() && filename.front() == '"') filename.erase(0, 1);
                    if (!filename.empty() && filename.back() == '"') filename.pop_back();
                    
                    std::string filepath = std::string(s_upload_dir) + "/" + filename;
                    std::cout << "Receiving upload: " << filepath << " (" << part.body.len << " bytes)" << std::endl;
                    
                    std::ofstream outfile(filepath, std::ios::binary);
                    if (outfile.is_open()) {
                        char* buffer = new char[1024 * 1024];
                        outfile.rdbuf()->pubsetbuf(buffer, 1024 * 1024);
                        outfile.write(part.body.buf, part.body.len);
                        outfile.close();
                        delete[] buffer;
                        audit_log(audit_user, "upload", filename, "usb", "ok");
                        mg_http_reply(c, 200, "Content-Type: application/json\r\n", 
                                    "{\"status\":\"ok\", \"filename\":\"%s\", \"size\":%zu}\n", filename.c_str(), part.body.len);
                    } else {
                        audit_log(audit_user, "upload", filename, "usb", "error");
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
            std::string filename = (fname == NULL) ? "" : fname;
            if (fname) mg_free(fname);
            std::string action = filename.empty() ? "unmount_file" : "mount_file";
            if (set_usb_image(filename)) {
                audit_log(audit_user, action, filename.empty() ? "(eject)" : filename, "usb", "ok");
                mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"status\":\"ok\", \"mounted\":\"%s\"}\n", filename.c_str());
            } else {
                audit_log(audit_user, action, filename.empty() ? "(eject)" : filename, "usb", "error");
                mg_http_reply(c, 500, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
            }
        }
        else if (mg_match(hm->uri, mg_str("/api/delete"), NULL)) {
            struct mg_str json = hm->body;
            char *fname = mg_json_get_str(json, "$.filename");
            std::string filename = (fname == NULL) ? "" : fname;
            if (fname) mg_free(fname);
            if (filename.empty() || filename.find("..") != std::string::npos || filename.find("/") != std::string::npos) {
                 mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"status\":\"error\"}\n");
            } else {
                std::string full_path = std::string(s_upload_dir) + "/" + filename;
                if (remove(full_path.c_str()) == 0) {
                    audit_log(audit_user, "delete", filename, "usb", "ok");
                    mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"status\":\"ok\", \"deleted\":\"%s\"}\n", filename.c_str());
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
             // Legacy empty-body power = GPIO short-press pulse
             std::string pin_str = std::to_string(g_power_pin);
             system(("pinctrl set " + pin_str + " op dh").c_str());
             system(("pinctrl set " + pin_str + " dl").c_str()); 
             usleep(200000); 
             system(("pinctrl set " + pin_str + " dh").c_str());
             audit_log(audit_user, "power", "pulse", "gpio", "ok");
             mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"status\": \"triggered\"}");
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
    (void)argc;
    (void)argv;
    mkdir(s_upload_dir, 0755);
    load_gpio_config();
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
    // Default remains 0.0.0.0:8000 for existing lab access.
    // Production cutover: LISTEN_ADDR=127.0.0.1 behind Caddy (see config/Caddyfile).
    const char* env_port = std::getenv("PORT");
    std::string port = env_port ? env_port : "8000";
    const char* env_listen = std::getenv("LISTEN_ADDR");
    std::string listen = env_listen && env_listen[0] ? env_listen : "0.0.0.0";
    std::string http_addr = "http://" + listen + ":" + port;

    // Initial Open
    g_kybd_fd = open("/dev/hidg0", O_WRONLY);
    if (g_kybd_fd < 0) std::cerr << "Warning: Failed to open /dev/hidg0" << std::endl;
    
    g_mouse_fd = open("/dev/hidg1", O_WRONLY);
    if (g_mouse_fd < 0) std::cerr << "Warning: Failed to open /dev/hidg1" << std::endl;

    struct mg_mgr mgr;
    mg_mgr_init(&mgr);
    kvm_startup(); 

    if (mg_http_listen(&mgr, http_addr.c_str(), ev_handler, NULL) == NULL) {
        std::cerr << "Failed to listen on " << http_addr << std::endl;
        return 1;
    }

    std::cout << "PiKVM Server Started on " << http_addr << std::endl;
    if (listen != "127.0.0.1" && !auth_disabled()) {
        std::cout << "Note: listening on " << listen
                  << " with auth enabled. Prefer LISTEN_ADDR=127.0.0.1 behind Caddy.\n";
    }
    std::cout << "Power Pin: " << g_power_pin << std::endl;

    for (;;) mg_mgr_poll(&mgr, 1000);

    mg_mgr_free(&mgr);
    if (g_kybd_fd >= 0) close(g_kybd_fd);
    if (g_mouse_fd >= 0) close(g_mouse_fd);
    return 0;
}