#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include "netboot.hpp"

#include "auth.hpp"

#include "iscsi.hpp"

#include "vendor/cJSON.h"

#include <algorithm>
#include <arpa/inet.h>
#include <atomic>
#include <array>
#include <cerrno>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <dirent.h>
#include <fcntl.h>
#include <filesystem>
#include <fstream>
#include <functional>
#include <limits>
#include <map>
#include <mutex>
#include <random>
#include <set>
#include <signal.h>
#include <sstream>
#include <string>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>
#include <vector>

namespace {
namespace fs = std::filesystem;

struct BootImage {
    std::string id;
    std::string name;
    std::string filename;
    std::string source;
    std::string source_url;
    std::string iscsi_target;
    uint64_t size = 0;
    int64_t created_at = 0;
};

static std::string g_image_root;
static std::string g_http_host = "192.168.66.1:8000";
// NETBOOT_HTTP_HOST=auto (proxy mode): netboot_setup.sh resolves the hub's LAN address and
// publishes the boot listener's host:port in this file each time kvm-netboot starts.
static bool g_http_host_auto = false;
static std::string g_http_host_file;
// The boot server the menu on disk names, so a newly published address rewrites the menu.
static std::string g_menu_host;
static std::string g_menu_failed_host;
static std::string g_menu_path;
static std::string g_catalog_path;
static std::string g_selected_id;
static uint64_t g_max_image_bytes = 8ULL * 1024 * 1024 * 1024;
static std::atomic<bool> g_enabled{false};
static std::mutex g_control_mutex;
static std::string g_control_status = "idle";
static std::string g_control_error;
static std::vector<BootImage> g_images;
static bool g_initialized = false;
// Set when startup could not load an existing catalog file. Until it is repaired and kvm-web
// restarts, neither that file nor the boot menu is rewritten, and catalog changes are refused.
static std::string g_catalog_error;

// Catalog entries for scripts the hub itself serves use this single-label authority. It is a
// stable alias in the catalog only; build_menu substitutes the current boot host:port, so a
// rescue entry does not freeze the lease it was registered with. This mirrors iscsi:hub.
static constexpr char kHubScriptPrefix[] = "http://hub/";

struct UploadSession {
    int fd = -1;
    std::string id;
    std::string name;
    std::string filename;
    std::string temp_name;
    uint64_t expected = 0;
    uint64_t received = 0;
    // Start or latest accepted chunk; monotonic, so a clock step cannot age it.
    std::chrono::steady_clock::time_point active_at;
};

// Keep each chunk below the secure server's 256 KiB receive cap.
static constexpr uint64_t kUploadChunkBytes = 128 * 1024;
static std::map<std::string, UploadSession> g_uploads;

struct DownloadJob {
    std::string id;
    std::string name;
    std::string filename;
    std::string source_url;
    std::string temp_name;
    std::string status = "downloading";
    std::string error;
    std::string image_id;
    uint64_t received = 0;
    uint64_t size = 0;
    int64_t created_at = 0;
    int64_t finished_at = 0;  // when it completed or failed; expiry counts from here
    bool finalizing = false;
};

static std::map<std::string, DownloadJob> g_downloads;
static std::mutex g_download_mutex;

static std::string env_or(const char *key, const std::string &fallback) {
    const char *value = std::getenv(key);
    return value && *value ? value : fallback;
}

static bool parse_unsigned_env(const char *key, uint64_t *value) {
    const char *raw = std::getenv(key);
    if (!raw || !*raw || !value) return false;
    for (const char *p = raw; *p; ++p) if (!std::isdigit(static_cast<unsigned char>(*p))) return false;
    char *end = nullptr;
    errno = 0;
    unsigned long long parsed = std::strtoull(raw, &end, 10);
    if (errno || end == raw || *end != '\0' || parsed == 0) return false;
    *value = static_cast<uint64_t>(parsed);
    return true;
}

static bool parse_bool_env(const char *key, bool fallback) {
    const char *value = std::getenv(key);
    if (!value) return fallback;
    std::string v(value);
    std::transform(v.begin(), v.end(), v.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    if (v == "1" || v == "true" || v == "yes" || v == "on") return true;
    if (v == "0" || v == "false" || v == "no" || v == "off") return false;
    return fallback;
}

static bool safe_basename(const std::string &name) {
    if (name.empty() || name.size() > 180 || name == "." || name == ".." || name.front() == '.') return false;
    if (name.find('/') != std::string::npos || name.find('\\') != std::string::npos || name.find("..") != std::string::npos) return false;
    for (unsigned char ch : name) {
        if (!(std::isalnum(ch) || ch == '.' || ch == '_' || ch == '-')) return false;
    }
    return true;
}

static bool valid_display_name(const std::string &name) {
    if (name.size() > 120) return false;
    for (unsigned char ch : name) if (ch < 0x20 || ch == 0x7f) return false;
    return true;
}

static std::string clean_filename(const std::string &raw) {
    std::string base = raw;
    size_t slash = base.find_last_of("/\\");
    if (slash != std::string::npos) base = base.substr(slash + 1);
    while (!base.empty() && (base.front() == ' ' || base.front() == '.')) base.erase(base.begin());
    if (base.size() > 180) {
        size_t dot = base.find_last_of('.');
        std::string ext = dot == std::string::npos ? "" : base.substr(dot);
        std::string stem = dot == std::string::npos ? base : base.substr(0, dot);
        size_t max_stem = ext.size() < 40 ? 180 - ext.size() : 140;
        stem.resize(std::min(stem.size(), max_stem));
        base = stem + ext;
    }
    for (char &ch : base) {
        unsigned char c = static_cast<unsigned char>(ch);
        if (!(std::isalnum(c) || ch == '.' || ch == '_' || ch == '-')) ch = '_';
    }
    if (base.empty() || base == "." || base == "..") base = "image.iso";
    if (base.find("..") != std::string::npos) {
        std::replace(base.begin(), base.end(), '.', '_');
        if (base.empty()) base = "image.iso";
    }
    return base;
}

static std::string clean_id(const std::string &raw) {
    std::string id;
    bool last_dash = false;
    for (unsigned char ch : raw) {
        if (std::isalnum(ch)) {
            id.push_back(static_cast<char>(std::tolower(ch)));
            last_dash = false;
        } else if (!id.empty() && !last_dash) {
            id.push_back('-');
            last_dash = true;
        }
        if (id.size() >= 48) break;
    }
    while (!id.empty() && id.back() == '-') id.pop_back();
    return id.empty() ? "image" : id;
}

static bool safe_id(const std::string &id) {
    if (id.empty() || id.size() > 64) return false;
    for (unsigned char ch : id) if (!(std::islower(ch) || std::isdigit(ch) || ch == '-')) return false;
    return id != "." && id != ".." && id != "shell" && id != "failed";
}

static std::string new_id(const std::string &seed) {
    std::string base = clean_id(seed);
    if (base == "shell" || base == "failed") base += "-image";
    std::set<std::string> used;
    for (const auto &image : g_images) used.insert(image.id);
    std::string candidate = base;
    for (unsigned n = 2; used.count(candidate); ++n) candidate = base + "-" + std::to_string(n);
    return candidate;
}

static std::string new_filename(const std::string &raw) {
    std::string base = clean_filename(raw);
    auto exists = [](const std::string &filename) {
        struct stat st{};
        return fstatat(AT_FDCWD, (g_image_root + "/" + filename).c_str(), &st, AT_SYMLINK_NOFOLLOW) == 0;
    };
    if (!exists(base)) return base;
    size_t dot = base.find_last_of('.');
    std::string stem = dot == std::string::npos ? base : base.substr(0, dot);
    std::string ext = dot == std::string::npos ? "" : base.substr(dot);
    for (unsigned n = 2; n < 100000; ++n) {
        std::string candidate = stem + "-" + std::to_string(n) + ext;
        if (safe_basename(candidate) && !exists(candidate)) return candidate;
    }
    return "image-" + std::to_string(static_cast<long long>(std::time(nullptr))) + ext;
}

static std::string json_string(const cJSON *object, const char *field) {
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(object, field);
    if (!cJSON_IsString(item) || !cJSON_GetStringValue(item)) return "";
    return cJSON_GetStringValue(item);
}

static void add_string(cJSON *obj, const char *key, const std::string &value) {
    cJSON_AddStringToObject(obj, key, value.c_str());
}

static bool file_size(const std::string &filename, uint64_t *size) {
    if (!safe_basename(filename)) return false;
    struct stat st{};
    if (fstatat(AT_FDCWD, (g_image_root + "/" + filename).c_str(), &st, AT_SYMLINK_NOFOLLOW) != 0 || !S_ISREG(st.st_mode) || st.st_size < 0) return false;
    if (size) *size = static_cast<uint64_t>(st.st_size);
    return true;
}

static bool image_available(const BootImage &image) {
    if (image.source == "iscsi") return !image.iscsi_target.empty();
    if (image.source == "ipxe") return !image.source_url.empty();
    uint64_t actual_size = 0;
    return file_size(image.filename, &actual_size) && actual_size == image.size;
}

static cJSON *image_to_json(const BootImage &image) {
    cJSON *obj = cJSON_CreateObject();
    if (!obj) return nullptr;
    bool available = image_available(image);
    add_string(obj, "id", image.id);
    add_string(obj, "name", image.name);
    add_string(obj, "filename", image.filename);
    cJSON_AddNumberToObject(obj, "size", static_cast<double>(image.size));
    add_string(obj, "source", image.source);
    add_string(obj, "sourceUrl", image.source_url);
    add_string(obj, "iscsiTarget", image.iscsi_target);
    cJSON_AddBoolToObject(obj, "available", available);
    add_string(obj, "availability", !available ? "missing" : image.source == "ipxe" ? "unverified" : "available");
    cJSON_AddNumberToObject(obj, "createdAt", static_cast<double>(image.created_at));
    if (image.source == "iscsi") add_string(obj, "url", image.iscsi_target);
    else if (image.source == "ipxe") add_string(obj, "url", image.source_url);
    else add_string(obj, "url", "/boot-images/" + image.filename);
    return obj;
}

static std::string print_json(cJSON *json) {
    char *text = cJSON_PrintUnformatted(json);
    std::string result = text ? text : "{}";
    if (text) std::free(text);
    cJSON_Delete(json);
    return result;
}

static void reply_json(struct mg_connection *c, int status, const std::string &body) {
    mg_http_reply(c, status, "Content-Type: application/json; charset=utf-8\r\nCache-Control: no-store\r\n", "%s", body.c_str());
}

static void reply_error(struct mg_connection *c, int status, const std::string &message) {
    cJSON *body = cJSON_CreateObject();
    cJSON_AddStringToObject(body, "error", message.c_str());
    reply_json(c, status, print_json(body));
}

static std::string catalog_json() {
    cJSON *root = cJSON_CreateObject();
    cJSON *items = cJSON_CreateArray();
    cJSON_AddItemToObject(root, "images", items);
    add_string(root, "currentId", g_selected_id);
    for (const auto &image : g_images) {
        cJSON *item = cJSON_CreateObject();
        add_string(item, "id", image.id);
        add_string(item, "name", image.name);
        add_string(item, "filename", image.filename);
        add_string(item, "source", image.source);
        add_string(item, "sourceUrl", image.source_url);
        add_string(item, "iscsiTarget", image.iscsi_target);
        cJSON_AddNumberToObject(item, "size", static_cast<double>(image.size));
        cJSON_AddNumberToObject(item, "createdAt", static_cast<double>(image.created_at));
        cJSON_AddItemToArray(items, item);
    }
    return print_json(root);
}

static bool write_atomic_file(const std::string &path, const std::string &contents, mode_t mode) {
    std::string temp = path + ".tmp." + std::to_string(static_cast<long long>(getpid())) + "." + std::to_string(static_cast<long long>(std::time(nullptr)));
    int fd = open(temp.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, mode);
    if (fd < 0) return false;
    size_t offset = 0;
    while (offset < contents.size()) {
        ssize_t n = write(fd, contents.data() + offset, contents.size() - offset);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) {
            close(fd);
            unlink(temp.c_str());
            return false;
        }
        offset += static_cast<size_t>(n);
    }
    bool ok = fsync(fd) == 0;
    if (close(fd) != 0) ok = false;
    if (ok && rename(temp.c_str(), path.c_str()) == 0) {
        int dirfd = open(fs::path(path).parent_path().c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        if (dirfd >= 0) { fsync(dirfd); close(dirfd); }
        return true;
    }
    unlink(temp.c_str());
    return false;
}

static bool persist_catalog() {
    if (!g_catalog_error.empty()) return false;
    return write_atomic_file(g_catalog_path, catalog_json() + "\n", 0640);
}

static void add_catalog_status(cJSON *body) {
    add_string(body, "catalogStatus", g_catalog_error.empty() ? "ok" : "degraded");
    if (!g_catalog_error.empty()) add_string(body, "catalogError", g_catalog_error);
}

static std::string ipxe_escape_label(const std::string &raw) {
    std::string out;
    for (unsigned char ch : raw) {
        if (std::isalnum(ch) || ch == ' ' || ch == '_' || ch == '-' || ch == '.') out.push_back(static_cast<char>(ch));
        else out.push_back(' ');
    }
    if (out.empty()) out = "Boot image";
    return out;
}

static std::string url_encode_path(const std::string &name) {
    static const char hex[] = "0123456789ABCDEF";
    std::string out;
    for (unsigned char ch : name) {
        if ((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9') || ch == '-' || ch == '_' || ch == '.' || ch == '~') {
            out.push_back(static_cast<char>(ch));
        } else {
            out.push_back('%');
            out.push_back(hex[ch >> 4]);
            out.push_back(hex[ch & 0x0f]);
        }
    }
    return out;
}

static bool valid_config_host(const std::string &host) {
    if (host.empty() || host.size() > 255 || host.find_first_of("/\\ \t\r\n") != std::string::npos) return false;
    for (unsigned char ch : host) if (!(std::isalnum(ch) || ch == '.' || ch == ':' || ch == '-' || ch == '[' || ch == ']')) return false;
    return true;
}

static bool valid_host_port(const std::string &value) {
    size_t colon = value.rfind(':');
    if (!valid_config_host(value) || colon == std::string::npos || colon == 0 || colon + 1 == value.size() ||
        value.size() - colon > 6) return false;
    unsigned long port = 0;
    for (size_t i = colon + 1; i < value.size(); ++i) {
        if (!std::isdigit(static_cast<unsigned char>(value[i]))) return false;
        port = port * 10 + static_cast<unsigned long>(value[i] - '0');
    }
    return port >= 1 && port <= 65535;
}

// The boot listener's host:port. With NETBOOT_HTTP_HOST=auto it is re-read from the file
// kvm-netboot publishes, so restarting kvm-netboot after a new lease is enough. Returns "" and
// says why in *error when there is no usable published address.
static std::string effective_http_host(std::string *error) {
    if (!g_http_host_auto) return g_http_host;
    int fd = open(g_http_host_file.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) {
        if (error) *error = "NETBOOT_HTTP_HOST is auto, and kvm-netboot has not published its address in " +
                            g_http_host_file + ". Start or restart kvm-netboot.";
        return "";
    }
    char buffer[128];
    ssize_t count = read(fd, buffer, sizeof(buffer));
    close(fd);
    std::string host = count > 0 ? std::string(buffer, static_cast<size_t>(count)) : "";
    while (!host.empty() && (host.back() == '\n' || host.back() == '\r')) host.pop_back();
    if (count >= static_cast<ssize_t>(sizeof(buffer)) || !valid_host_port(host)) {
        if (error) *error = g_http_host_file + " does not hold a valid host:port. Restart kvm-netboot.";
        return "";
    }
    return host;
}

static bool is_hub_script_url(const std::string &url) {
    return url.compare(0, sizeof(kHubScriptPrefix) - 1, kHubScriptPrefix) == 0;
}

// The URL as the menu uses it. http://hub/ is catalog shorthand for the hub's current boot
// listener; the iPXE variable carries host and port together.
static std::string menu_script_url(const std::string &url) {
    if (!is_hub_script_url(url)) return url;
    return "http://${boot-server}/" + url.substr(sizeof(kHubScriptPrefix) - 1);
}

// With ADDR=auto a copied URL whose authority is the currently published boot listener refers to
// the hub itself, not to that lease. Store the hub alias so later menu generations can substitute
// the then-current lease. Other HTTP(S) URLs stay literal.
static std::string catalog_script_url(const std::string &url) {
    if (!g_http_host_auto || is_hub_script_url(url)) return url;
    std::string host = effective_http_host(nullptr);
    if (host.empty()) return url;
    const std::string prefix = "http://" + host + "/";
    if (url.compare(0, prefix.size(), prefix) == 0)
        return std::string(kHubScriptPrefix) + url.substr(prefix.size());
    // Operators normally copy the rescue URL as it is printed: unlike the publication file,
    // that form omits the default port. Accept exactly that spelling too, never a different port.
    constexpr char default_port[] = ":80";
    constexpr size_t default_port_size = sizeof(default_port) - 1;
    if (host.size() > default_port_size && host.compare(host.size() - default_port_size, default_port_size, default_port) == 0) {
        const std::string default_prefix = "http://" + host.substr(0, host.size() - default_port_size) + "/";
        if (url.compare(0, default_prefix.size(), default_prefix) == 0)
            return std::string(kHubScriptPrefix) + url.substr(default_prefix.size());
    }
    return url;
}

// Identity stops at this generation step: the authenticated API actor chooses the default here,
// while the menu and image bytes are later fetched by firmware with no session. Such a fetch can
// show at most the network peer in the boot asset server's access log; it neither inherits the
// selector's identity nor proves that firmware executed the menu or that a target booted.
static std::string build_menu(const std::string &host) {
    std::ostringstream out;
    out << "#!ipxe\n";
    out << "set boot-server " << host << "\n";
    // The address alone, for iSCSI entries made with ADDR=auto (iscsi:hub:...) and the rescue's
    // NFS server: they follow the hub when its lease changes instead of keeping the old address.
    out << "set boot-host " << host.substr(0, host.rfind(':')) << "\n";
    // A target whose boot order puts the network first must still reach its own disk when nobody
    // picked an image, so local boot is the default. Image ids never contain '_', so these labels
    // cannot collide with one.
    if (g_images.empty()) {
        out << "echo No netboot images are registered. Booting from the local disk.\n";
        out << "goto boot_local\n";
    } else {
        out << "menu Network boot images\n";
        out << "item boot_local Boot from the local disk\n";
        out << "item shell iPXE shell\n";
        for (const auto &image : g_images) {
            if (!image_available(image)) continue;
            out << "item " << image.id << " " << ipxe_escape_label(image.name) << "\n";
        }
        std::string default_id = "boot_local";
        auto selected = std::find_if(g_images.begin(), g_images.end(), [&](const BootImage &image) { return image.id == g_selected_id; });
        if (selected != g_images.end() && image_available(*selected)) default_id = selected->id;
        out << "choose --default " << default_id << " --timeout 5000 selected || goto shell\n";
        out << "goto ${selected}\n";
        for (const auto &image : g_images) {
            if (!image_available(image)) continue;
            out << ':' << image.id << "\n";
            if (image.source == "iscsi") {
                if (image.iscsi_target.compare(0, 10, "iscsi:hub:") == 0) {
                    out << "sanboot iscsi:${boot-host}:" << image.iscsi_target.substr(10) << " || goto failed\n";
                } else {
                    out << "sanboot " << image.iscsi_target << " || goto failed\n";
                }
            } else if (image.source == "ipxe") {
                out << "chain " << menu_script_url(image.source_url) << " || goto failed\n";
            } else {
                out << "sanboot http://${boot-server}/boot-images/" << url_encode_path(image.filename) << " || goto failed\n";
            }
            out << "goto shell\n";
        }
        out << ":failed\necho Failed to boot the selected image.\ngoto shell\n";
    }
    // Legacy BIOS: boot the first hard disk directly. UEFI (or if that fails): leave iPXE so the
    // firmware moves on to the next device in its boot order.
    out << ":boot_local\n";
    out << "iseq ${platform} pcbios && sanboot --no-describe --drive 0x80 ||\n";
    out << "exit\n";
    out << ":shell\nshell\n";
    return out.str();
}

static bool write_menu() {
    // Without a loaded catalog the menu would list no images, so keep the one already there.
    if (!g_catalog_error.empty()) return false;
    std::string host = effective_http_host(nullptr);
    if (host.empty()) {
        // The menu cannot name its server yet. Leave the file alone: refresh_menu_host() writes it
        // once kvm-netboot publishes the address, and GET /api/netboot reports why until then.
        // Without that address dnsmasq is not running, so no target is sent to this menu.
        g_menu_host.clear();
        return true;
    }
    fs::path parent = fs::path(g_menu_path).parent_path();
    std::error_code ec;
    fs::create_directories(parent, ec);
    if (ec || !write_atomic_file(g_menu_path, build_menu(host), 0644)) return false;
    g_menu_host = host;
    return true;
}

// NETBOOT_HTTP_HOST=auto: rewrite the menu when kvm-netboot published a different address.
static void refresh_menu_host() {
    if (!g_initialized || !g_http_host_auto || !g_catalog_error.empty()) return;
    std::string host = effective_http_host(nullptr);
    if (host.empty() || host == g_menu_host) return;
    if (write_menu()) {
        g_menu_failed_host.clear();
        std::fprintf(stderr, "Netboot: boot server is now %s; iPXE menu rewritten\n", host.c_str());
    } else if (g_menu_failed_host != host) {
        g_menu_failed_host = host;
        std::fprintf(stderr, "Netboot: warning: could not rewrite the iPXE menu for boot server %s\n", host.c_str());
    }
}

// An import URL host may never be link-local or unspecified: 169.254.169.254 is cloud
// metadata on every platform and fe80::/10 is its IPv6 counterpart, and neither can
// legitimately serve a boot image. Loopback and private ranges stay allowed — in this
// homelab product the hub importing an image from another machine on its own LAN
// (or from a service on the hub itself) is ordinary use, not an attack. DNS names are
// not resolved here; a name pointing at a blocked address is accepted and documented.
static bool host_is_blocked(const std::string &host) {
    if (host.empty()) return false;
    // Numeric encodings curl's resolver accepts beyond dotted quads: decimal/octal
    // integers are digits-and-dots only, hex integers start with 0x. Anything that
    // shape must parse strictly or it is an encoding trick, never a real hostname.
    bool numericish = host.find_first_not_of("0123456789.") == std::string::npos ||
                      host.rfind("0x", 0) == 0 || host.rfind("0X", 0) == 0;
    if (host.front() == '[' && host.back() == ']') {
        struct in6_addr ip6{};
        // A bracketed authority is a literal or nothing — an unparseable one
        // (zone ids, truncation games) is never a legitimate image server.
        if (inet_pton(AF_INET6, host.substr(1, host.size() - 2).c_str(), &ip6) != 1) return true;
        if (IN6_IS_ADDR_UNSPECIFIED(&ip6) || IN6_IS_ADDR_LINKLOCAL(&ip6)) return true;
        // IPv4-mapped literals (e.g. [::ffff:169.254.169.254]) take the IPv4 path.
        if (IN6_IS_ADDR_V4MAPPED(&ip6)) {
            uint32_t ip4 = ntohl(*reinterpret_cast<const uint32_t *>(&ip6.s6_addr[12]));
            return (ip4 >> 16) == 0xa9fe || ip4 == 0;
        }
        return false;
    }
    struct in_addr ip{};
    if (numericish) {
        // Strict dotted-quad only — curl also accepts decimal/octal integer encodings
        // (e.g. http://2851995648/ is 169.254.169.254), which must not slip past.
        if (inet_pton(AF_INET, host.c_str(), &ip) != 1) return true;
        uint32_t addr = ntohl(ip.s_addr);
        return (addr >> 16) == 0xa9fe || addr == 0;
    }
    return false;
}

static bool valid_http_url(const std::string &url) {
    if (url.empty() || url.size() > 4096 || url.find('\r') != std::string::npos || url.find('\n') != std::string::npos) return false;
    for (unsigned char ch : url) if (ch <= 0x20 || ch == 0x7f || ch == '\\') return false;
    size_t scheme_end = url.find("://");
    if (scheme_end == std::string::npos) return false;
    std::string scheme = url.substr(0, scheme_end);
    std::transform(scheme.begin(), scheme.end(), scheme.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    if (scheme != "http" && scheme != "https") return false;
    size_t authority_begin = scheme_end + 3;
    size_t authority_end = url.find_first_of("/?#", authority_begin);
    if (authority_end == std::string::npos) authority_end = url.size();
    if (authority_end == authority_begin) return false;
    std::string authority = url.substr(authority_begin, authority_end - authority_begin);
    if (authority.find('@') != std::string::npos) return false;
    // Strip the port for the address checks (IPv6 literals are bracketed).
    std::string host = authority;
    if (!host.empty() && host.front() == '[') {
        size_t close = host.find(']');
        if (close != std::string::npos) host = host.substr(0, close + 1);
    } else {
        size_t colon = host.rfind(':');
        if (colon != std::string::npos && host.find(':') == colon) host = host.substr(0, colon);
    }
    if (host_is_blocked(host)) return false;
    return true;
}

static bool valid_ipxe_script_url(const std::string &url) {
    if (!valid_http_url(url) || url.size() > 512 ||
        url.size() < 5 || url.compare(url.size() - 5, 5, ".ipxe") != 0) return false;
    // iPXE interprets metacharacters in command lines. Accept a plain URL only.
    for (unsigned char ch : url) {
        if (!(std::isalnum(ch) || ch == ':' || ch == '/' || ch == '.' || ch == '_' || ch == '-')) return false;
    }
    return true;
}

static std::string redacted_source_url(const std::string &url) {
    size_t query_or_fragment = url.find_first_of("?#");
    return query_or_fragment == std::string::npos ? url : url.substr(0, query_or_fragment);
}

static bool valid_iscsi_target(const std::string &target) {
    if (target.size() < 10 || target.size() > 512 || target.compare(0, 6, "iscsi:") != 0) return false;
    for (unsigned char ch : target) if (!(std::isalnum(ch) || ch == ':' || ch == '.' || ch == '-' || ch == '_' || ch == '/')) return false;
    return true;
}

static void cleanup_stale_temp_files() {
    DIR *dir = opendir(g_image_root.c_str());
    if (!dir) return;
    int rootfd = dirfd(dir);
    struct dirent *entry = nullptr;
    while ((entry = readdir(dir)) != nullptr) {
        std::string name(entry->d_name);
        bool upload_temp = name.compare(0, 13, ".boot-upload-") == 0 && name.size() > 5 && name.compare(name.size() - 5, 5, ".part") == 0;
        bool download_temp = name.compare(0, 15, ".boot-download-") == 0 && name.size() > 5 && name.compare(name.size() - 5, 5, ".part") == 0;
        if (!upload_temp && !download_temp) continue;
        struct stat st{};
        if (fstatat(rootfd, name.c_str(), &st, AT_SYMLINK_NOFOLLOW) == 0 && S_ISREG(st.st_mode)) unlinkat(rootfd, name.c_str(), 0);
    }
    closedir(dir);
}

static void close_child_descriptors(long max_fd) {
    if (max_fd < 0 || max_fd > 65536) max_fd = 65536;
    for (int fd = 3; fd < max_fd; ++fd) close(fd);
}

static bool download_to_temp(const std::string &url, const std::string &temp_name, uint64_t *size_out, std::string *error,
                             const std::function<void(uint64_t)> &progress = {}) {
    int rootfd = open(g_image_root.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (rootfd < 0) { *error = "Image storage is unavailable"; return false; }
    int filefd = openat(rootfd, temp_name.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0644);
    if (filefd < 0) { close(rootfd); *error = "Could not create a temporary image file"; return false; }

    int pipefd[2];
    if (pipe(pipefd) != 0) {
        close(filefd); unlinkat(rootfd, temp_name.c_str(), 0); close(rootfd);
        *error = "Could not start the image download";
        return false;
    }
    long close_limit = sysconf(_SC_OPEN_MAX);
    if (close_limit < 0 || close_limit > 65536) close_limit = 65536;
    pid_t pid = fork();
    if (pid == 0) {
        close(pipefd[0]);
        if (dup2(pipefd[1], STDOUT_FILENO) < 0) _exit(126);
        close(pipefd[1]);
        int nullfd = open("/dev/null", O_RDONLY);
        if (nullfd >= 0) { dup2(nullfd, STDIN_FILENO); if (nullfd > STDERR_FILENO) close(nullfd); }
        close_child_descriptors(close_limit);
        execlp("curl", "curl", "--fail", "--location", "--silent", "--connect-timeout", "20", "--max-time", "7200", "--proto", "=http,https", "--proto-redir", "=http,https", "--output", "-", "--", url.c_str(), static_cast<char *>(nullptr));
        _exit(127);
    }
    close(pipefd[1]);
    if (pid < 0) {
        close(pipefd[0]); close(filefd); unlinkat(rootfd, temp_name.c_str(), 0); close(rootfd);
        *error = "Could not start the image download";
        return false;
    }

    uint64_t total = 0;
    bool ok = true;
    std::array<char, 64 * 1024> buf{};
    while (true) {
        ssize_t n = read(pipefd[0], buf.data(), buf.size());
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) { ok = false; *error = "The image download was interrupted"; break; }
        if (n == 0) break;
        if (static_cast<uint64_t>(n) > g_max_image_bytes - std::min(g_max_image_bytes, total)) {
            ok = false;
            *error = "The image exceeds the configured size limit";
            kill(pid, SIGTERM);
            break;
        }
        size_t offset = 0;
        while (offset < static_cast<size_t>(n)) {
            ssize_t wrote = write(filefd, buf.data() + offset, static_cast<size_t>(n) - offset);
            if (wrote < 0 && errno == EINTR) continue;
            if (wrote <= 0) { ok = false; *error = "Could not save the downloaded image"; break; }
            offset += static_cast<size_t>(wrote);
        }
        if (!ok) { kill(pid, SIGTERM); break; }
        total += static_cast<uint64_t>(n);
        if (progress) progress(total);
    }
    close(pipefd[0]);
    int status = 0;
    pid_t waited;
    do { waited = waitpid(pid, &status, 0); } while (waited < 0 && errno == EINTR);
    if (waited != pid || !WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        ok = false;
        if (error->empty()) *error = "The image server did not return a complete image";
    }
    if (total == 0) { ok = false; if (error->empty()) *error = "The downloaded image is empty"; }
    if (ok && fsync(filefd) != 0) { ok = false; *error = "Could not finish saving the image"; }
    close(filefd);
    if (!ok) unlinkat(rootfd, temp_name.c_str(), 0);
    close(rootfd);
    if (ok && size_out) *size_out = total;
    return ok;
}

static bool commit_temp_file(const std::string &temp_name, const std::string &filename) {
    if (!safe_basename(filename)) return false;
    int rootfd = open(g_image_root.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (rootfd < 0) return false;
    // linkat is atomic and fails with EEXIST if another writer claimed the name.
    // A check followed by renameat could replace that writer's image.
    bool ok = linkat(rootfd, temp_name.c_str(), rootfd, filename.c_str(), 0) == 0;
    if (ok) {
        unlinkat(rootfd, temp_name.c_str(), 0);
        fsync(rootfd);
    } else {
        unlinkat(rootfd, temp_name.c_str(), 0);
    }
    close(rootfd);
    return ok;
}

static bool read_local_regular_file(const std::string &filename, uint64_t *size) {
    if (!safe_basename(filename)) return false;
    int rootfd = open(g_image_root.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (rootfd < 0) return false;
    int fd = openat(rootfd, filename.c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    close(rootfd);
    if (fd < 0) return false;
    struct stat st{};
    bool ok = fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && st.st_size > 0 && static_cast<uint64_t>(st.st_size) <= g_max_image_bytes;
    if (ok && size) *size = static_cast<uint64_t>(st.st_size);
    close(fd);
    return ok;
}

static bool valid_catalog_record(const BootImage &image) {
    if (!safe_id(image.id) || image.name.empty() || !valid_display_name(image.name)) return false;
    if (image.source == "iscsi") return valid_iscsi_target(image.iscsi_target);
    if (image.source == "ipxe") return valid_ipxe_script_url(image.source_url);
    if (image.source != "upload" && image.source != "url" && image.source != "local") return false;
    return safe_basename(image.filename);
}

enum class CatalogLoad { missing, loaded, damaged };

// Parse into temporary state and publish it only when every record is usable. A missing
// file is a first start. Any other failure leaves the file and the in-memory catalog alone.
// A selection whose image is unknown or unavailable is dropped, and *selection_dropped says so.
// A legacy ipxe URL that exactly names the currently published hub is normalized in memory, with
// *hub_aliases asking startup to save that one-time migration.
static CatalogLoad read_catalog(std::string *error, bool *selection_dropped, bool *hub_aliases) {
    int fd = open(g_catalog_path.c_str(), O_RDONLY | O_CLOEXEC);
    int read_errno = fd < 0 ? errno : 0;
    if (read_errno == ENOENT) return CatalogLoad::missing;
    std::string data;
    char chunk[8192];
    while (fd >= 0) {
        ssize_t n = read(fd, chunk, sizeof(chunk));
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) read_errno = errno;
        if (n <= 0) break;
        data.append(chunk, static_cast<size_t>(n));
    }
    if (fd >= 0) close(fd);
    if (read_errno != 0) {
        *error = std::string("the file could not be read: ") + std::strerror(read_errno);
        return CatalogLoad::damaged;
    }
    if (data.empty()) {
        *error = "the file is empty";
        return CatalogLoad::damaged;
    }
    cJSON *root = cJSON_ParseWithLength(data.data(), data.size());
    if (!root) {
        *error = "the file is not valid JSON, so it may be truncated";
        return CatalogLoad::damaged;
    }
    const cJSON *items = cJSON_IsObject(root) ? cJSON_GetObjectItemCaseSensitive(root, "images") : nullptr;
    const cJSON *current = cJSON_IsObject(root) ? cJSON_GetObjectItemCaseSensitive(root, "currentId") : nullptr;
    if (!cJSON_IsArray(items) || (current && !cJSON_IsString(current))) {
        cJSON_Delete(root);
        *error = "the file is valid JSON but not a boot catalog";
        return CatalogLoad::damaged;
    }
    std::vector<BootImage> images;
    size_t index = 0;
    const cJSON *item = nullptr;
    cJSON_ArrayForEach(item, items) {
        ++index;
        BootImage image;
        image.id = json_string(item, "id");
        image.name = json_string(item, "name");
        image.filename = json_string(item, "filename");
        image.source = json_string(item, "source");
        image.source_url = json_string(item, "sourceUrl");
        image.iscsi_target = json_string(item, "iscsiTarget");
        const cJSON *size = cJSON_GetObjectItemCaseSensitive(item, "size");
        const cJSON *created = cJSON_GetObjectItemCaseSensitive(item, "createdAt");
        if (cJSON_IsNumber(size) && size->valuedouble >= 0) image.size = static_cast<uint64_t>(size->valuedouble);
        if (cJSON_IsNumber(created)) image.created_at = static_cast<int64_t>(created->valuedouble);
        bool valid = cJSON_IsObject(item) && valid_catalog_record(image);
        if (!valid || std::any_of(images.begin(), images.end(), [&](const BootImage &seen) { return seen.id == image.id; })) {
            cJSON_Delete(root);
            *error = "image record " + std::to_string(index) + (valid ? " repeats an earlier id" : " is not a valid boot image");
            return CatalogLoad::damaged;
        }
        if (image.source == "ipxe") {
            std::string catalog_url = catalog_script_url(image.source_url);
            if (catalog_url != image.source_url) {
                image.source_url = catalog_url;
                *hub_aliases = true;
            }
        }
        images.push_back(image);
    }
    std::string selected_id = json_string(root, "currentId");
    cJSON_Delete(root);
    auto selected = std::find_if(images.begin(), images.end(), [&](const BootImage &i) { return i.id == selected_id; });
    bool selection_usable = safe_id(selected_id) && selected != images.end() && image_available(*selected);
    *selection_dropped = !selected_id.empty() && !selection_usable;
    g_images = std::move(images);
    g_selected_id = selection_usable ? selected_id : "";
    return CatalogLoad::loaded;
}

static const BootImage *find_image(const std::string &id) {
    auto it = std::find_if(g_images.begin(), g_images.end(), [&](const BootImage &image) { return image.id == id; });
    return it == g_images.end() ? nullptr : &*it;
}

static bool register_image(BootImage image, BootImage *registered, std::string *error) {
    image.id = new_id(image.name.empty() ? image.filename : image.name);
    if (image.name.empty()) image.name = image.filename.empty() ? image.id : image.filename;
    if (image.name.size() > 120) image.name.resize(120);
    image.created_at = static_cast<int64_t>(std::time(nullptr));
    g_images.push_back(image);
    if (!persist_catalog() || !write_menu()) {
        g_images.pop_back();
        persist_catalog();
        write_menu();
        if (error) *error = "Could not save the image catalog or iPXE menu";
        return false;
    }
    if (registered) *registered = image;
    return true;
}

static bool add_image(BootImage image, struct mg_connection *c) {
    std::string error;
    BootImage registered;
    if (!register_image(image, &registered, &error)) {
        reply_error(c, 500, error);
        return false;
    }
    cJSON *body = cJSON_CreateObject();
    cJSON_AddItemToObject(body, "image", image_to_json(registered));
    reply_json(c, 201, print_json(body));
    return true;
}

static std::map<std::string, UploadSession>::iterator drop_upload_session(
        std::map<std::string, UploadSession>::iterator it) {
    if (it->second.fd >= 0) close(it->second.fd);
    unlink((g_image_root + "/" + it->second.temp_name).c_str());
    return g_uploads.erase(it);
}

static void expire_upload_sessions() {
    const auto now = std::chrono::steady_clock::now();
    for (auto it = g_uploads.begin(); it != g_uploads.end();) {
        if (now - it->second.active_at < std::chrono::hours(2)) ++it;
        else it = drop_upload_session(it);
    }
}

// For when every slot is taken: give up the session idle longest, if it has sent
// nothing for 10 minutes (a closed tab or a failed transfer, not a slow one).
static void evict_idle_upload_session() {
    uint64_t idle_s = 600;
    // Test servers (KVM_AUTH_DISABLED=1) may shorten the wait.
    const char *lab = std::getenv("KVM_AUTH_DISABLED");
    if (lab && std::strcmp(lab, "1") == 0) parse_unsigned_env("KVM_NETBOOT_UPLOAD_EVICT_S", &idle_s);
    auto oldest = std::min_element(g_uploads.begin(), g_uploads.end(), [](const auto &a, const auto &b) {
        return a.second.active_at < b.second.active_at;
    });
    if (oldest != g_uploads.end() &&
        std::chrono::steady_clock::now() - oldest->second.active_at >= std::chrono::seconds(idle_s))
        drop_upload_session(oldest);
}

static bool read_query_value(struct mg_http_message *hm, const char *key, std::string *value) {
    char buf[4096];
    int n = mg_http_get_var(&hm->query, key, buf, sizeof(buf));
    if (n < 0 || static_cast<size_t>(n) >= sizeof(buf)) return false;
    value->assign(buf, static_cast<size_t>(n));
    return true;
}

static bool valid_upload_id(const std::string &id) {
    if (id.size() != 32) return false;
    for (unsigned char ch : id) if (!std::isdigit(ch) && !(ch >= 'a' && ch <= 'f')) return false;
    return true;
}

static std::string make_upload_id() {
    std::random_device random;
    static const char hex[] = "0123456789abcdef";
    std::string id;
    id.reserve(32);
    for (int i = 0; i < 4; ++i) {
        uint32_t value = random();
        for (int n = 0; n < 8; ++n) {
            id.push_back(hex[value & 0xf]);
            value >>= 4;
        }
    }
    return id;
}

// own_id: the session asking, whose own reservation is not a clash.
static bool upload_filename_reserved(const std::string &filename, const std::string &own_id) {
    for (const auto &entry : g_uploads)
        if (entry.first != own_id && entry.second.filename == filename) return true;
    return false;
}

static std::string unique_upload_filename(const std::string &raw, const std::string &own_id = "") {
    std::string candidate = new_filename(raw);
    if (!upload_filename_reserved(candidate, own_id)) return candidate;
    size_t dot = candidate.find_last_of('.');
    std::string stem = dot == std::string::npos ? candidate : candidate.substr(0, dot);
    std::string ext = dot == std::string::npos ? "" : candidate.substr(dot);
    for (unsigned n = 2; n < 100000; ++n) {
        std::string next = stem + "-" + std::to_string(n) + ext;
        if (!upload_filename_reserved(next, own_id) && !file_size(next, nullptr)) return next;
    }
    return "image-" + std::to_string(static_cast<long long>(std::time(nullptr))) + ext;
}

static bool upload_start(struct mg_connection *c, struct mg_http_message *hm) {
    if (hm->body.len == 0 || hm->body.len > 65536) { reply_error(c, 400, "A small JSON upload description is required"); return true; }
    cJSON *body = cJSON_ParseWithLength(hm->body.buf, hm->body.len);
    if (!body || !cJSON_IsObject(body)) { cJSON_Delete(body); reply_error(c, 400, "Invalid JSON request"); return true; }
    std::string raw_filename = json_string(body, "filename");
    std::string name = json_string(body, "name");
    const cJSON *size_item = cJSON_GetObjectItemCaseSensitive(body, "size");
    uint64_t size = 0;
    bool size_valid = cJSON_IsNumber(size_item) && size_item->valuedouble > 0 && size_item->valuedouble <= static_cast<double>(g_max_image_bytes) && std::floor(size_item->valuedouble) == size_item->valuedouble;
    if (size_valid) size = static_cast<uint64_t>(size_item->valuedouble);
    cJSON_Delete(body);
    if (raw_filename.empty() || raw_filename.size() > 512 || !size_valid || !valid_display_name(name)) {
        reply_error(c, 400, "filename, optional name, and a positive size within the configured limit are required");
        return true;
    }
    expire_upload_sessions();
    if (g_uploads.size() >= 4) evict_idle_upload_session();
    if (g_uploads.size() >= 4) { reply_error(c, 429, "Too many upload sessions are active"); return true; }
    std::string filename = unique_upload_filename(raw_filename);
    std::string display_name = name.empty() ? clean_filename(raw_filename) : name;
    std::string upload_id;
    for (int attempt = 0; attempt < 5; ++attempt) {
        try { upload_id = make_upload_id(); } catch (...) { upload_id.clear(); }
        if (!g_uploads.count(upload_id)) break;
        upload_id.clear();
    }
    if (upload_id.empty()) { reply_error(c, 500, "Could not allocate an upload session"); return true; }
    std::string temp_name = ".boot-upload-" + upload_id + ".part";
    int rootfd = open(g_image_root.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    int fd = rootfd < 0 ? -1 : openat(rootfd, temp_name.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (rootfd >= 0) close(rootfd);
    if (fd < 0) { reply_error(c, 500, "Could not create upload temporary file"); return true; }
    UploadSession session;
    session.fd = fd;
    session.id = upload_id;
    session.name = display_name;
    session.filename = filename;
    session.temp_name = temp_name;
    session.expected = size;
    session.active_at = std::chrono::steady_clock::now();
    g_uploads.emplace(upload_id, session);
    cJSON *response = cJSON_CreateObject();
    add_string(response, "uploadId", upload_id);
    cJSON_AddNumberToObject(response, "chunkSize", static_cast<double>(kUploadChunkBytes));
    cJSON_AddNumberToObject(response, "size", static_cast<double>(size));
    reply_json(c, 201, print_json(response));
    return true;
}

static bool upload_chunk(struct mg_connection *c, struct mg_http_message *hm) {
    expire_upload_sessions();
    std::string id, offset_text;
    if (!read_query_value(hm, "uploadId", &id) || !valid_upload_id(id) || !read_query_value(hm, "offset", &offset_text) || offset_text.empty()) {
        reply_error(c, 400, "uploadId and offset query parameters are required");
        return true;
    }
    char *end = nullptr;
    errno = 0;
    unsigned long long parsed = std::strtoull(offset_text.c_str(), &end, 10);
    if (errno || end == offset_text.c_str() || *end != '\0') { reply_error(c, 400, "Upload offset is invalid"); return true; }
    auto found = g_uploads.find(id);
    if (found == g_uploads.end()) { reply_error(c, 404, "Upload session expired or was not found"); return true; }
    UploadSession &session = found->second;
    uint64_t offset = static_cast<uint64_t>(parsed);
    if (offset != session.received) { reply_error(c, 409, "Upload chunks must be sent in order at the exact next offset"); return true; }
    if (hm->body.len == 0 || hm->body.len > kUploadChunkBytes || hm->body.len > session.expected - session.received) {
        reply_error(c, 413, "Chunk must be between 1 byte and 1 MiB and must not exceed the declared image size");
        return true;
    }
    size_t written = 0;
    while (written < hm->body.len) {
        ssize_t n = pwrite(session.fd, hm->body.buf + written, hm->body.len - written, static_cast<off_t>(session.received + written));
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) { reply_error(c, 500, "Could not write upload chunk"); return true; }
        written += static_cast<size_t>(n);
    }
    session.received += hm->body.len;
    session.active_at = std::chrono::steady_clock::now();
    cJSON *response = cJSON_CreateObject();
    cJSON_AddNumberToObject(response, "received", static_cast<double>(session.received));
    cJSON_AddNumberToObject(response, "size", static_cast<double>(session.expected));
    cJSON_AddNumberToObject(response, "chunkSize", static_cast<double>(kUploadChunkBytes));
    reply_json(c, 200, print_json(response));
    return true;
}

static bool upload_complete(struct mg_connection *c, struct mg_http_message *hm) {
    if (hm->body.len == 0 || hm->body.len > 65536) { reply_error(c, 400, "A JSON upload id is required"); return true; }
    expire_upload_sessions();
    cJSON *body = cJSON_ParseWithLength(hm->body.buf, hm->body.len);
    std::string id = body ? json_string(body, "uploadId") : "";
    cJSON_Delete(body);
    if (!valid_upload_id(id)) { reply_error(c, 400, "uploadId is invalid"); return true; }
    auto found = g_uploads.find(id);
    if (found == g_uploads.end()) { reply_error(c, 404, "Upload session expired or was not found"); return true; }
    UploadSession session = found->second;
    if (session.received != session.expected) {
        reply_error(c, 409, "Upload is incomplete");
        return true;
    }
    struct stat st{};
    if (fsync(session.fd) != 0 || fstat(session.fd, &st) != 0 || !S_ISREG(st.st_mode) || static_cast<uint64_t>(st.st_size) != session.expected || fchmod(session.fd, 0644) != 0) {
        reply_error(c, 500, "Could not verify the completed upload");
        return true;
    }
    close(session.fd);
    found->second.fd = -1;
    session.filename = unique_upload_filename(session.filename, session.id);
    if (!commit_temp_file(session.temp_name, session.filename)) {
        g_uploads.erase(found);
        reply_error(c, 500, "Could not finalize the uploaded image");
        return true;
    }
    g_uploads.erase(found);
    BootImage image;
    image.name = session.name;
    image.filename = session.filename;
    image.source = "upload";
    image.size = session.expected;
    if (!add_image(image, c)) unlink((g_image_root + "/" + session.filename).c_str());
    return true;
}

static void expire_download_jobs() {
    int64_t now = static_cast<int64_t>(std::time(nullptr));
    std::vector<std::string> temp_files;
    {
        std::lock_guard<std::mutex> lock(g_download_mutex);
        for (auto it = g_downloads.begin(); it != g_downloads.end();) {
            int64_t since = it->second.finished_at ? it->second.finished_at : it->second.created_at;
            if (it->second.status != "downloading" && !it->second.finalizing && now - since >= 7200) {
                if (!it->second.temp_name.empty()) temp_files.push_back(it->second.temp_name);
                it = g_downloads.erase(it);
            } else {
                ++it;
            }
        }
    }
    for (const auto &temp : temp_files) unlink((g_image_root + "/" + temp).c_str());
}

static bool start_download_import(struct mg_connection *c, const std::string &url, const std::string &name) {
    size_t path_start = url.find('/', url.find("://") + 3);
    size_t path_end = url.find_first_of("?#", path_start);
    std::string url_name = path_start == std::string::npos ? "" : url.substr(path_start + 1, path_end == std::string::npos ? std::string::npos : path_end - path_start - 1);
    size_t last_slash = url_name.find_last_of('/');
    if (last_slash != std::string::npos) url_name = url_name.substr(last_slash + 1);
    if (url_name.empty()) url_name = "image.iso";

    expire_download_jobs();
    DownloadJob job;
    try { job.id = make_upload_id(); } catch (...) { reply_error(c, 500, "Could not allocate a download job"); return true; }
    job.name = name.empty() ? clean_filename(url_name) : name;
    job.filename = new_filename(clean_filename(url_name));
    job.source_url = redacted_source_url(url);
    job.temp_name = ".boot-download-" + job.id + ".part";
    job.created_at = static_cast<int64_t>(std::time(nullptr));
    {
        std::lock_guard<std::mutex> lock(g_download_mutex);
        size_t active = 0;
        for (const auto &entry : g_downloads) {
            if (entry.second.status == "downloading" || entry.second.status == "ready" || entry.second.finalizing) ++active;
        }
        if (active >= 2) { reply_error(c, 429, "Too many image downloads are active"); return true; }
        try {
            while (g_downloads.count(job.id)) job.id = make_upload_id();
        } catch (...) {
            reply_error(c, 500, "Could not allocate a download job");
            return true;
        }
        job.temp_name = ".boot-download-" + job.id + ".part";
        g_downloads.emplace(job.id, job);
    }

    try {
        std::thread([id = job.id, url, temp = job.temp_name]() {
            uint64_t size = 0;
            std::string error;
            auto progress = [id](uint64_t bytes) {
                std::lock_guard<std::mutex> lock(g_download_mutex);
                auto found = g_downloads.find(id);
                if (found != g_downloads.end()) found->second.received = bytes;
            };
            bool ok = false;
            try { ok = download_to_temp(url, temp, &size, &error, progress); }
            catch (...) { error = "Download failed while processing the image"; unlink((g_image_root + "/" + temp).c_str()); }
            std::lock_guard<std::mutex> lock(g_download_mutex);
            auto found = g_downloads.find(id);
            if (found == g_downloads.end()) {
                if (ok) unlink((g_image_root + "/" + temp).c_str());
                return;
            }
            found->second.received = ok ? size : found->second.received;
            found->second.size = size;
            found->second.status = ok ? "ready" : "failed";
            found->second.error = ok ? "" : (error.empty() ? "Could not download the image" : error);
            if (!ok) found->second.finished_at = static_cast<int64_t>(std::time(nullptr));
        }).detach();
    } catch (...) {
        std::lock_guard<std::mutex> lock(g_download_mutex);
        g_downloads.erase(job.id);
        unlink((g_image_root + "/" + job.temp_name).c_str());
        reply_error(c, 500, "Could not start the image download");
        return true;
    }

    cJSON *body = cJSON_CreateObject();
    cJSON *entry = cJSON_CreateObject();
    add_string(entry, "id", job.id);
    add_string(entry, "status", "downloading");
    cJSON_AddNumberToObject(entry, "received", 0);
    cJSON_AddItemToObject(body, "job", entry);
    reply_json(c, 202, print_json(body));
    return true;
}

// Moves a downloaded image into the catalog. Runs on the event loop, from netboot_poll() so an
// import lands even when no browser is watching it, and from the status route.
static void finalize_download(const std::string &id) {
    DownloadJob job;
    {
        std::lock_guard<std::mutex> lock(g_download_mutex);
        auto found = g_downloads.find(id);
        if (found == g_downloads.end() || found->second.status != "ready" || found->second.finalizing) return;
        found->second.finalizing = true;
        job = found->second;
    }
    job.filename = new_filename(job.filename);
    if (!commit_temp_file(job.temp_name, job.filename)) {
        std::lock_guard<std::mutex> lock(g_download_mutex);
        auto found = g_downloads.find(id);
        if (found != g_downloads.end()) {
            found->second.status = "failed";
            found->second.finalizing = false;
            found->second.error = "Could not finalize the downloaded image";
            found->second.finished_at = static_cast<int64_t>(std::time(nullptr));
        }
    } else {
        BootImage image;
        image.name = job.name;
        image.filename = job.filename;
        image.source = "url";
        image.source_url = job.source_url;
        image.size = job.size;
        std::string error;
        BootImage registered;
        bool ok = register_image(image, &registered, &error);
        if (!ok) unlink((g_image_root + "/" + job.filename).c_str());
        std::lock_guard<std::mutex> lock(g_download_mutex);
        auto found = g_downloads.find(id);
        if (found != g_downloads.end()) {
            found->second.finalizing = false;
            found->second.status = ok ? "completed" : "failed";
            found->second.error = ok ? "" : error;
            found->second.filename = job.filename;
            found->second.image_id = ok ? registered.id : "";
            found->second.finished_at = static_cast<int64_t>(std::time(nullptr));
        }
    }
}

static bool route_download_status(struct mg_connection *c, const std::string &id) {
    if (!valid_upload_id(id)) { reply_error(c, 404, "Download job not found"); return true; }
    expire_download_jobs();
    finalize_download(id);
    DownloadJob job;
    {
        std::lock_guard<std::mutex> lock(g_download_mutex);
        auto found = g_downloads.find(id);
        if (found == g_downloads.end()) { reply_error(c, 404, "Download job not found or expired"); return true; }
        job = found->second;
    }

    cJSON *body = cJSON_CreateObject();
    cJSON *entry = cJSON_CreateObject();
    add_string(entry, "id", job.id);
    add_string(entry, "status", job.status == "ready" ? "downloading" : job.status.c_str());
    cJSON_AddNumberToObject(entry, "received", static_cast<double>(job.received));
    if (job.size > 0) cJSON_AddNumberToObject(entry, "size", static_cast<double>(job.size));
    if (!job.error.empty()) add_string(entry, "error", job.error);
    if (job.status == "completed") {
        const BootImage *image = find_image(job.image_id);
        if (image) cJSON_AddItemToObject(entry, "image", image_to_json(*image));
        else cJSON_AddNullToObject(entry, "image");
    }
    cJSON_AddItemToObject(body, "job", entry);
    reply_json(c, 200, print_json(body));
    return true;
}

static bool route_import(struct mg_connection *c, struct mg_http_message *hm) {
    if (hm->body.len == 0 || hm->body.len > 65536) { reply_error(c, 400, "A small JSON import request is required"); return true; }
    cJSON *body = cJSON_ParseWithLength(hm->body.buf, hm->body.len);
    if (!body || !cJSON_IsObject(body)) { cJSON_Delete(body); reply_error(c, 400, "Invalid JSON request"); return true; }
    std::string source = json_string(body, "source");
    std::string name = json_string(body, "name");
    std::string url = json_string(body, "url");
    std::string filename = json_string(body, "filename");
    std::string target = json_string(body, "target");
    cJSON_Delete(body);
    if (!valid_display_name(name)) { reply_error(c, 400, "Image name is invalid or too long"); return true; }

    BootImage image;
    image.name = name;
    image.source = source;
    if (source == "url") {
        if (!valid_http_url(url)) { reply_error(c, 400, "URL must use http or https and must not contain credentials or control characters"); return true; }
        return start_download_import(c, url, name);
    } else if (source == "local") {
        if (!safe_basename(filename)) { reply_error(c, 400, "Local filename must be a plain filename inside the configured image storage root"); return true; }
        // Deleting an uploaded or downloaded entry removes its file, so two
        // entries must never share one: the other would be left pointing at nothing.
        for (const auto &existing : g_images) {
            if (existing.source != "iscsi" && existing.source != "ipxe" && existing.filename == filename) {
                reply_error(c, 409, "Another boot image already uses this file");
                return true;
            }
        }
        if (!read_local_regular_file(filename, &image.size)) { reply_error(c, 404, "Local image is missing, empty, not a regular file, or exceeds the size limit"); return true; }
        image.filename = filename;
    } else if (source == "iscsi") {
        if (!valid_iscsi_target(target)) { reply_error(c, 400, "iSCSI target must be an iPXE iscsi: URI using safe URI characters"); return true; }
        image.iscsi_target = target;
    } else if (source == "ipxe") {
        if (!valid_ipxe_script_url(url)) { reply_error(c, 400, "iPXE script URL must be a plain HTTP(S) .ipxe URL without credentials or command characters"); return true; }
        image.source_url = catalog_script_url(url);
    } else {
        reply_error(c, 400, "source must be url, local, iscsi, or ipxe");
        return true;
    }
    add_image(image, c);
    return true;
}

static std::string current_image_json() {
    cJSON *obj = cJSON_CreateObject();
    const BootImage *image = find_image(g_selected_id);
    if (image) cJSON_AddItemToObject(obj, "image", image_to_json(*image));
    else cJSON_AddNullToObject(obj, "image");
    return print_json(obj);
}

static bool route_list(struct mg_connection *c) {
    cJSON *body = cJSON_CreateObject();
    cJSON *images = cJSON_CreateArray();
    cJSON_AddItemToObject(body, "images", images);
    for (const auto &image : g_images) cJSON_AddItemToArray(images, image_to_json(image));

    cJSON *local_files = cJSON_CreateArray();
    cJSON_AddItemToObject(body, "localFiles", local_files);
    std::set<std::string> registered;
    for (const auto &image : g_images) if (image.source != "iscsi" && image.source != "ipxe") registered.insert(image.filename);
    DIR *dir = opendir(g_image_root.c_str());
    if (dir) {
        struct dirent *entry = nullptr;
        while ((entry = readdir(dir)) != nullptr) {
            std::string filename(entry->d_name);
            if (!safe_basename(filename) || registered.count(filename)) continue;
            uint64_t size = 0;
            if (!file_size(filename, &size) || size == 0 || size > g_max_image_bytes) continue;
            cJSON *item = cJSON_CreateObject();
            add_string(item, "filename", filename);
            cJSON_AddNumberToObject(item, "size", static_cast<double>(size));
            cJSON_AddItemToArray(local_files, item);
        }
        closedir(dir);
    }
    cJSON_AddNumberToObject(body, "maxImageBytes", static_cast<double>(g_max_image_bytes));
    add_catalog_status(body);
    reply_json(c, 200, print_json(body));
    return true;
}

static bool route_select(struct mg_connection *c, struct mg_http_message *hm) {
    if (hm->body.len == 0 || hm->body.len > 65536) { reply_error(c, 400, "A JSON image id is required"); return true; }
    cJSON *body = cJSON_ParseWithLength(hm->body.buf, hm->body.len);
    std::string id = body ? json_string(body, "id") : "";
    cJSON_Delete(body);
    const BootImage *image = find_image(id);
    if (!image || !image_available(*image)) { reply_error(c, 404, "Image was not found or is unavailable"); return true; }
    std::string previous = g_selected_id;
    g_selected_id = id;
    if (!write_menu() || !persist_catalog()) {
        g_selected_id = previous;
        write_menu();
        persist_catalog();
        reply_error(c, 500, "Could not update the current boot target");
        return true;
    }
    cJSON *response = cJSON_CreateObject();
    cJSON_AddStringToObject(response, "status", "ok");
    cJSON_AddItemToObject(response, "current", image_to_json(*image));
    reply_json(c, 200, print_json(response));
    return true;
}

static bool route_clear(struct mg_connection *c) {
    // Empty the selection: the menu falls back to local-disk boot. The same write/persist
    // rollback discipline as route_select -- a failed write restores the previous selection.
    std::string previous = g_selected_id;
    g_selected_id.clear();
    if (!write_menu() || !persist_catalog()) {
        g_selected_id = previous;
        write_menu();
        persist_catalog();
        reply_error(c, 500, "Could not update the current boot target");
        return true;
    }
    cJSON *response = cJSON_CreateObject();
    cJSON_AddStringToObject(response, "status", "ok");
    add_string(response, "currentId", g_selected_id);
    reply_json(c, 200, print_json(response));
    return true;
}

static bool route_netboot(struct mg_connection *c) {
    cJSON *body = cJSON_CreateObject();
    cJSON_AddBoolToObject(body, "enabled", g_enabled.load());
    add_string(body, "status", g_enabled.load() ? "enabled" : "disabled");
    {
        std::lock_guard<std::mutex> lock(g_control_mutex);
        add_string(body, "controlStatus", g_control_status);
        if (!g_control_error.empty()) add_string(body, "controlError", g_control_error);
    }
    refresh_menu_host();
    std::string host_error;
    std::string host = effective_http_host(&host_error);
    add_string(body, "hostStatus", host.empty() ? "unresolved" : "ok");
    if (host.empty()) {
        add_string(body, "hostError", host_error);
    } else {
        add_string(body, "host", host);
        add_string(body, "menuUrl", "http://" + host + "/boot/menu.ipxe");
    }
    add_string(body, "imageRoot", g_image_root);
    cJSON_AddNumberToObject(body, "imageCount", static_cast<double>(g_images.size()));
    add_catalog_status(body);
    cJSON *current = nullptr;
    const BootImage *image = find_image(g_selected_id);
    if (image) current = image_to_json(*image);
    else current = cJSON_CreateNull();
    cJSON_AddItemToObject(body, "current", current);
    reply_json(c, 200, print_json(body));
    return true;
}

static bool route_netboot_patch(struct mg_connection *c, struct mg_http_message *hm) {
    if (hm->body.len == 0 || hm->body.len > 1024) { reply_error(c, 400, "A small JSON enabled flag is required"); return true; }
    cJSON *body = cJSON_ParseWithLength(hm->body.buf, hm->body.len);
    const cJSON *enabled = body ? cJSON_GetObjectItemCaseSensitive(body, "enabled") : nullptr;
    bool valid = cJSON_IsObject(body) && cJSON_GetArraySize(body) == 1 && cJSON_IsBool(enabled);
    bool desired = cJSON_IsTrue(enabled);
    cJSON_Delete(body);
    if (!valid) { reply_error(c, 400, "Expected only a boolean enabled field"); return true; }
    bool unchanged = false;
    {
        std::lock_guard<std::mutex> lock(g_control_mutex);
        if (g_control_status == "applying") { reply_error(c, 409, "A netboot change is already in progress"); return true; }
        unchanged = g_enabled.load() == desired;
        if (!unchanged) {
            g_control_status = "applying";
            g_control_error.clear();
        }
    }
    if (unchanged) return route_netboot(c);
    std::thread([desired]() {
        const char *override = std::getenv("KVM_NETBOOT_CONTROL_SCRIPT");
        const char *lab = std::getenv("KVM_AUTH_DISABLED");
        const char *script = override && lab && std::strcmp(lab, "1") == 0
                           ? override : "/opt/pikvm/scripts/netboot_control.py";
        pid_t child = fork();
        if (child == 0) {
            int null_fd = open("/dev/null", O_WRONLY);
            if (null_fd >= 0) { dup2(null_fd, STDOUT_FILENO); dup2(null_fd, STDERR_FILENO); close(null_fd); }
            execl(script, script, desired ? "enable" : "disable", static_cast<char *>(nullptr));
            _exit(127);
        }
        int status = 0;
        bool okay = child > 0 && waitpid(child, &status, 0) == child &&
                    WIFEXITED(status) && WEXITSTATUS(status) == 0;
        std::lock_guard<std::mutex> lock(g_control_mutex);
        if (okay) g_enabled.store(desired);
        g_control_status = okay ? "succeeded" : "failed";
        g_control_error = okay ? "" : "Service control failed; inspect kvm-netboot and kvm-boot-http logs";
    }).detach();
    mg_http_reply(c, 202, "Content-Type: application/json\r\n", "{\"status\":\"applying\",\"enabled\":%s}\n",
                  desired ? "true" : "false");
    return true;
}

static bool regular_nonempty(const fs::path &path) {
    struct stat st{};
    return lstat(path.c_str(), &st) == 0 && S_ISREG(st.st_mode) && st.st_size > 0;
}

struct RescueBundle {
    std::string backend = "unknown";
    std::string metadata = "invalid";
    std::string package = "unknown";
    std::string iqn, client, target, server;
};

static bool unique_fields(const cJSON *object) {
    if (!cJSON_IsObject(object)) return false;
    std::set<std::string> keys;
    const cJSON *item = nullptr;
    cJSON_ArrayForEach(item, object) {
        if (!item->string || !keys.insert(item->string).second) return false;
    }
    return true;
}

// Evidence that the builder listed open-iscsi and the APK is still present.
// This does not verify a package signature or that iscsistart ran on a target.
static std::string initiator_package(const fs::path &root, const cJSON *meta) {
    const cJSON *sources = cJSON_GetObjectItemCaseSensitive(meta, "sources");
    const cJSON *packages = cJSON_GetObjectItemCaseSensitive(sources, "packages");
    const cJSON *files = cJSON_GetObjectItemCaseSensitive(packages, "files");
    if (!unique_fields(sources) || !unique_fields(packages) || !unique_fields(files)) return "unknown";
    const std::string prefix = "x86_64/open-iscsi-";
    const cJSON *file = nullptr;
    cJSON_ArrayForEach(file, files) {
        std::string name = file->string;
        if (name.compare(0, prefix.size(), prefix) != 0 || name.size() <= prefix.size() + 4 ||
            !std::isdigit(static_cast<unsigned char>(name[prefix.size()])) ||
            name.compare(name.size() - 4, 4, ".apk") || name.find('/', prefix.size()) != std::string::npos) continue;
        if (!cJSON_IsString(file) || std::strlen(file->valuestring) != 64 ||
            std::strspn(file->valuestring, "0123456789abcdef") != 64) return "unknown";
        if (regular_nonempty(root / "repository" / name)) return "present";
    }
    return "missing";
}

static RescueBundle rescue_bundle(const fs::path &root, bool bundle) {
    RescueBundle result;
    const fs::path path = root / "meta.json";
    struct stat st{};
    if (lstat(path.c_str(), &st) != 0) {
        if (errno == ENOENT) {
            result.backend = "nfs";
            result.metadata = bundle ? "legacy" : "missing";
        }
        return result;
    }
    if (!S_ISREG(st.st_mode) || st.st_size <= 0 || st.st_size > 256 * 1024) return result;
    std::ifstream input(path, std::ios::binary);
    std::string data(static_cast<size_t>(st.st_size), '\0');
    if (!input.read(data.data(), st.st_size) || input.peek() != EOF ||
        data.find('\0') != std::string::npos || data.find("\\u0000") != std::string::npos) return result;
    cJSON *meta = cJSON_ParseWithOpts(data.c_str(), nullptr, true);
    const cJSON *config = cJSON_GetObjectItemCaseSensitive(meta, "config");
    const cJSON *schema = cJSON_GetObjectItemCaseSensitive(meta, "schema_version");
    // Older manifests omit these fields. A supplied identity must agree with the builder.
    auto compatible = [meta](const char *key, const char *expected) {
        return !cJSON_GetObjectItemCaseSensitive(meta, key) || json_string(meta, key) == expected;
    };
    if (unique_fields(meta) && (!config || unique_fields(config)) &&
        (!schema || (cJSON_IsNumber(schema) && schema->valuedouble == 1)) &&
        compatible("id", "alpine-rescue") && compatible("arch", "x86_64") && compatible("mode", "ram")) {
        const std::string kind = json_string(meta, "persistence");
        if (kind == "nfs-work" && !cJSON_GetObjectItemCaseSensitive(config, "iscsi_iqn")) {
            result.backend = "nfs";
            result.metadata = "valid";
        } else if (kind == "iscsi-work") {
            result.iqn = json_string(config, "iscsi_iqn");
            result.client = json_string(config, "target_ip");
            result.target = json_string(config, "target_id");
            result.server = json_string(config, "boot_server");
            in_addr address{};
            if (result.iqn.rfind("iqn.", 0) == 0 && result.iqn.size() <= 223 && !result.target.empty() &&
                inet_pton(AF_INET, result.client.c_str(), &address) == 1 &&
                inet_pton(AF_INET, result.server.c_str(), &address) == 1 && result.server != result.client) {
                result.backend = "iscsi";
                result.metadata = "valid";
                result.package = initiator_package(root, meta);
            }
        }
    }
    cJSON_Delete(meta);
    return result;
}

// The boot menu supplies the current IPv4 address, overriding a stale build-time
// address. As in rescue-work, a hostname cannot override the bundle's IPv4 default.
static std::string rescue_portal(const RescueBundle &bundle) {
    const std::string host = effective_http_host(nullptr);
    if (host.empty()) return "";
    const std::string address = host.substr(0, host.rfind(':'));
    in_addr ip{};
    return (inet_pton(AF_INET, address.c_str(), &ip) == 1 ? address : bundle.server) + ":3260";
}

static std::string iscsi_prerequisite(cJSON *rescue, const RescueBundle &bundle, const cJSON *listing) {
    if (!listing) return "inventory";
    if (!cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(listing, "configurationValid"))) return "configuration";
    if (!cJSON_IsFalse(cJSON_GetObjectItemCaseSensitive(listing, "backingProblem"))) return "backing";
    const bool daemon = cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(listing, "daemonRunning"));
    cJSON_AddBoolToObject(rescue, "daemonRunning", daemon);
    if (!daemon) return "service";
    const cJSON *portals = cJSON_GetObjectItemCaseSensitive(listing, "actualPortals");
    const std::string portal = json_string(listing, "portal");
    const bool matched = !portal.empty() && portal == rescue_portal(bundle) && cJSON_IsArray(portals) &&
                         cJSON_GetArraySize(portals) == 1 && cJSON_IsString(portals->child) &&
                         portal == portals->child->valuestring;
    cJSON_AddBoolToObject(rescue, "portalMatched", matched);
    if (!matched) return "portal";
    const cJSON *exports = cJSON_GetObjectItemCaseSensitive(listing, "exports");
    if (!cJSON_IsArray(exports)) return "inventory";
    const cJSON *lun = nullptr, *item = nullptr;
    cJSON_ArrayForEach(item, exports) {
        if (json_string(item, "iqn") == bundle.iqn) {
            if (lun) return "lun";
            lun = item;
        }
    }
    cJSON_AddBoolToObject(rescue, "lunExported", lun != nullptr);
    if (!lun) return "lun";
    const bool client = json_string(lun, "initiator") == bundle.client;
    const bool session = client && json_string(lun, "sessionTarget") == bundle.target;
    cJSON_AddBoolToObject(rescue, "initiatorMatched", client);
    cJSON_AddBoolToObject(rescue, "sessionConfirmed", session);
    if (!client) return "initiator";
    return session ? "target_mount" : "session";
}

static bool route_netdisk_status(struct mg_connection *c) {
    fs::path root = env_or("NETBOOT_RESCUE_ROOT", "/var/lib/kvm/rescue/alpine");
    fs::path exports = env_or("NETBOOT_NFS_EXPORTS_FILE", "/etc/exports.d/kvm-rescue.exports");
    const bool bundle = regular_nonempty(root / "boot.ipxe") && regular_nonempty(root / "vmlinuz-lts") &&
                        regular_nonempty(root / "initramfs-lts") && regular_nonempty(root / "modloop-lts") &&
                        regular_nonempty(root / "repository/x86_64/APKINDEX.tar.gz");
    const bool complete = bundle && regular_nonempty(root / "rescue.apkovl.tar.gz");
    const bool export_config = regular_nonempty(exports);
    const RescueBundle info = rescue_bundle(root, bundle);
    const bool enabled = iscsi_configured();
    const bool block = info.backend == "iscsi";
    const bool configured = block ? enabled : info.backend == "nfs" && export_config;
    auto finish = [=](struct mg_connection *conn, const cJSON *listing) {
        cJSON *body = cJSON_CreateObject();
        cJSON *nfs = cJSON_AddObjectToObject(body, "nfs");
        const bool nfs_bundle = bundle && info.backend == "nfs";
        cJSON_AddBoolToObject(nfs, "bundlePresent", nfs_bundle);
        cJSON_AddBoolToObject(nfs, "exportConfigured", export_config);
        cJSON_AddBoolToObject(nfs, "targetMountVerified", false);
        cJSON_AddBoolToObject(nfs, "persistenceVerified", false);
        add_string(nfs, "status", nfs_bundle && export_config ? "ready_for_validation" :
                                 nfs_bundle || export_config ? "incomplete" : "not_configured");
        cJSON *iscsi = cJSON_AddObjectToObject(body, "iscsi");
        add_string(iscsi, "status", enabled ? "configured" : "not_configured");
        cJSON *rescue = cJSON_AddObjectToObject(body, "rescue");
        add_string(rescue, "backend", info.backend);
        add_string(rescue, "metadata", info.metadata);
        add_string(rescue, "initiatorPackage", info.package);
        cJSON_AddBoolToObject(rescue, "bundlePresent", complete);
        cJSON_AddBoolToObject(rescue, "storageConfigured", configured);
        cJSON_AddBoolToObject(rescue, "targetMountVerified", false);
        cJSON_AddBoolToObject(rescue, "persistenceVerified", false);
        std::string next;
        if (info.backend == "unknown") next = "metadata";
        else if (!complete) next = "bundle";
        else if (block && info.package != "present") next = "initiator_package";
        else if (!configured) next = block ? "configuration" : "nfs_export";
        else next = block ? iscsi_prerequisite(rescue, info, listing) : "target_mount";
        add_string(rescue, "prerequisite", next);
        add_string(rescue, "status", next == "metadata" ? "unknown" :
                   next == "target_mount" ? "ready_for_validation" :
                   bundle || configured || block ? "incomplete" : "not_configured");
        reply_json(conn, 200, print_json(body));
    };
    if (block && complete && info.package == "present" && enabled) iscsi_rescue_status(c, finish);
    else finish(c, nullptr);
    return true;
}

static bool method_is(struct mg_http_message *hm, const char *method) {
    return mg_strcmp(hm->method, mg_str(method)) == 0;
}

static std::string uri_string(struct mg_http_message *hm) {
    return std::string(hm->uri.buf ? hm->uri.buf : "", hm->uri.len);
}

static bool starts_with(const std::string &value, const std::string &prefix) {
    return value.size() >= prefix.size() && value.compare(0, prefix.size(), prefix) == 0;
}

static bool serve_image(struct mg_connection *c, struct mg_http_message *hm, const std::string &uri) {
    if (!method_is(hm, "GET") && !method_is(hm, "HEAD")) { reply_error(c, 405, "Only GET and HEAD are supported for image files"); return true; }
    constexpr const char *prefix = "/boot-images/";
    std::string encoded = uri.substr(std::strlen(prefix));
    char decoded[512];
    int decoded_len = mg_url_decode(encoded.data(), encoded.size(), decoded, sizeof(decoded), 0);
    if (decoded_len <= 0 || decoded_len >= static_cast<int>(sizeof(decoded))) { reply_error(c, 404, "Image not found"); return true; }
    std::string filename(decoded, static_cast<size_t>(decoded_len));
    if (!safe_basename(filename)) { reply_error(c, 404, "Image not found"); return true; }
    uint64_t size = 0;
    if (!file_size(filename, &size)) { reply_error(c, 404, "Image not found"); return true; }
    std::string path = g_image_root + "/" + filename;
    struct mg_http_serve_opts opts{};
    opts.mime_types = "iso=application/octet-stream,img=application/octet-stream,raw=application/octet-stream,bin=application/octet-stream,efi=application/octet-stream";
    opts.extra_headers = "Accept-Ranges: bytes\r\nCache-Control: no-store\r\n";
    mg_http_serve_file(c, hm, path.c_str(), &opts);
    return true;
}

}  // namespace

bool netboot_init() {
    g_image_root = env_or("NETBOOT_IMAGE_ROOT", "netboot/images");
    g_http_host = env_or("NETBOOT_HTTP_HOST", "192.168.66.1:8000");
    g_http_host_auto = g_http_host == "auto" || g_http_host.rfind("auto:", 0) == 0;
    g_http_host_file = env_or("NETBOOT_RUN_DIR", "/run/kvm-netboot") + "/http-host";
    g_menu_host.clear();
    g_menu_path = env_or("NETBOOT_MENU_PATH", "netboot/http/boot/menu.ipxe");
    g_max_image_bytes = 8ULL * 1024 * 1024 * 1024;
    parse_unsigned_env("NETBOOT_MAX_IMAGE_BYTES", &g_max_image_bytes);
    g_enabled = parse_bool_env("NETBOOT_ENABLED", parse_bool_env("ENABLE", false));
    if (!g_http_host_auto && !valid_config_host(g_http_host)) {
        std::fprintf(stderr, "Netboot: invalid NETBOOT_HTTP_HOST; using 192.168.66.1:8000\n");
        g_http_host = "192.168.66.1:8000";
    }
    std::error_code ec;
    fs::create_directories(g_image_root, ec);
    if (ec) {
        std::fprintf(stderr, "Netboot: could not create image root %s: %s\n", g_image_root.c_str(), ec.message().c_str());
        return false;
    }
    g_image_root = fs::canonical(g_image_root, ec).string();
    if (ec || g_image_root.empty()) return false;
    cleanup_stale_temp_files();
    g_menu_path = fs::absolute(g_menu_path, ec).string();
    if (ec) return false;
    fs::path menu_parent = fs::path(g_menu_path).parent_path();
    if (!menu_parent.empty()) fs::create_directories(menu_parent, ec);
    if (ec) {
        std::fprintf(stderr, "Netboot: could not create menu directory: %s\n", ec.message().c_str());
        return false;
    }
    g_catalog_path = g_image_root + "/.boot-catalog.json";
    g_catalog_error.clear();
    std::string catalog_error;
    bool selection_dropped = false;
    bool hub_aliases = false;
    CatalogLoad load = read_catalog(&catalog_error, &selection_dropped, &hub_aliases);
    // Startup writes the catalog only to create it, to save that it dropped a selection whose
    // image is gone, or to save a legacy hub URL once while that URL still identifies the current
    // listener. A catalog it loaded is otherwise left exactly as it was.
    if ((load == CatalogLoad::missing || selection_dropped || hub_aliases) && !persist_catalog())
        std::fprintf(stderr, "Netboot: warning: could not persist initial catalog\n");
    // A catalog that did not load keeps the menu it last produced, so PXE clients still get the
    // previous menu and default while an operator repairs it. Only a missing or empty menu is
    // replaced, by one that lists no images.
    struct stat menu_st{};
    bool menu_usable = stat(g_menu_path.c_str(), &menu_st) == 0 && S_ISREG(menu_st.st_mode) && menu_st.st_size > 0;
    if ((load != CatalogLoad::damaged || !menu_usable) && !write_menu())
        std::fprintf(stderr, "Netboot: warning: could not generate iPXE menu\n");
    g_initialized = true;
    if (load == CatalogLoad::damaged) {
        // From here on persist_catalog() and write_menu() refuse, and the API refuses catalog changes.
        g_catalog_error = catalog_error;
        std::fprintf(stderr, "Netboot: boot catalog %s was not loaded: %s. It is left unchanged, and catalog changes are refused until it is repaired and kvm-web restarts.\n",
                     g_catalog_path.c_str(), catalog_error.c_str());
    } else {
        std::printf("Netboot catalog ready: %s (%zu images)\n", g_image_root.c_str(), g_images.size());
    }
    return true;
}

bool netboot_enabled() { return g_enabled; }

int netboot_check_iscsi_entry(const std::string &name, std::string *error) {
    if (!g_catalog_error.empty()) {
        *error = "The boot catalog could not be loaded (" + g_catalog_error + "), so no boot entry can be added";
        return 503;
    }
    if (name.empty() || !valid_display_name(name)) { *error = "Boot entry name is invalid or too long"; return 400; }
    return 0;
}

cJSON *netboot_add_iscsi_entry(const std::string &name, const std::string &target, std::string *error) {
    if (netboot_check_iscsi_entry(name, error) != 0) return nullptr;
    if (!valid_iscsi_target(target)) { *error = "The LUN's iSCSI URI is not one the boot catalog accepts"; return nullptr; }
    BootImage image;
    image.name = name;
    image.source = "iscsi";
    image.iscsi_target = target;
    BootImage registered;
    if (!register_image(image, &registered, error)) return nullptr;
    return image_to_json(registered);
}

bool netboot_remove_iscsi_entries(const std::string &iqn, std::vector<std::string> *removed, std::string *error) {
    if (!g_catalog_error.empty()) { *error = "The boot catalog is not loaded, so its entries were left alone"; return false; }
    // The URI ends with the target name, whatever address it was made with.
    const std::string suffix = ":" + iqn;
    auto names_lun = [&](const BootImage &image) {
        return image.source == "iscsi" && image.iscsi_target.size() > suffix.size() &&
               image.iscsi_target.compare(image.iscsi_target.size() - suffix.size(), suffix.size(), suffix) == 0;
    };
    std::vector<BootImage> before = g_images;
    std::string previous = g_selected_id;
    std::vector<std::string> ids;
    for (const auto &image : g_images) if (names_lun(image)) ids.push_back(image.id);
    if (ids.empty()) return true;
    g_images.erase(std::remove_if(g_images.begin(), g_images.end(), names_lun), g_images.end());
    if (std::find(ids.begin(), ids.end(), g_selected_id) != ids.end()) g_selected_id.clear();
    if (!persist_catalog() || !write_menu()) {
        g_images = before;
        g_selected_id = previous;
        persist_catalog(); write_menu();
        *error = "Could not update the image catalog";
        return false;
    }
    *removed = ids;
    return true;
}

void netboot_poll() {
    refresh_menu_host();
    std::vector<std::string> ready;
    {
        std::lock_guard<std::mutex> lock(g_download_mutex);
        for (const auto &entry : g_downloads)
            if (entry.second.status == "ready" && !entry.second.finalizing) ready.push_back(entry.first);
    }
    for (const auto &id : ready) finalize_download(id);
}

bool netboot_try_handle_http(struct mg_connection *c, struct mg_http_message *hm) {
    if (!g_initialized) netboot_init();
    std::string uri = uri_string(hm);
    bool changes_catalog = (method_is(hm, "POST") && (uri == "/api/boot-images/import" || uri == "/api/boot/select" ||
                                                      uri == "/api/boot/clear" ||
                                                      starts_with(uri, "/api/boot-images/upload/"))) ||
                           (method_is(hm, "DELETE") && starts_with(uri, "/api/boot-images/"));
    if (changes_catalog && !g_catalog_error.empty()) {
        reply_error(c, 503, "The boot catalog could not be loaded (" + g_catalog_error +
                    "). It was left unchanged. Repair or restore " + g_catalog_path + ", then restart kvm-web.");
        return true;
    }
    if (uri == "/api/boot-images") {
        if (method_is(hm, "GET")) return route_list(c);
        reply_error(c, 405, "Method not allowed");
        return true;
    }
    if (uri == "/api/boot-images/import") {
        if (method_is(hm, "POST")) return route_import(c, hm);
        reply_error(c, 405, "Method not allowed");
        return true;
    }
    if (starts_with(uri, "/api/boot-images/import/")) {
        if (method_is(hm, "GET")) return route_download_status(c, uri.substr(std::strlen("/api/boot-images/import/")));
        reply_error(c, 405, "Method not allowed");
        return true;
    }
    if (uri == "/api/boot-images/upload/start") {
        if (method_is(hm, "POST")) return upload_start(c, hm);
        reply_error(c, 405, "Method not allowed");
        return true;
    }
    if (uri == "/api/boot-images/upload/chunk") {
        if (method_is(hm, "POST")) return upload_chunk(c, hm);
        reply_error(c, 405, "Method not allowed");
        return true;
    }
    if (uri == "/api/boot-images/upload/complete") {
        if (method_is(hm, "POST")) return upload_complete(c, hm);
        reply_error(c, 405, "Method not allowed");
        return true;
    }
    if (starts_with(uri, "/api/boot-images/") && method_is(hm, "DELETE")) {
        std::string id = uri.substr(std::strlen("/api/boot-images/"));
        const BootImage *found = find_image(id);
        if (!found) { reply_error(c, 404, "Image not found"); return true; }
        BootImage removed = *found;
        size_t index = static_cast<size_t>(found - g_images.data());
        g_images.erase(g_images.begin() + static_cast<std::ptrdiff_t>(index));
        std::string previous = g_selected_id;
        if (g_selected_id == id) g_selected_id.clear();
        if (!persist_catalog() || !write_menu()) {
            g_images.insert(g_images.begin() + static_cast<std::ptrdiff_t>(index), removed);
            g_selected_id = previous;
            persist_catalog(); write_menu();
            reply_error(c, 500, "Could not update the image catalog");
            return true;
        }
        if ((removed.source == "upload" || removed.source == "url") && !removed.filename.empty()) unlink((g_image_root + "/" + removed.filename).c_str());
        mg_http_reply(c, 200, "Content-Type: application/json\r\n", "{\"status\":\"ok\"}");
        return true;
    }
    if (uri == "/api/boot/select") {
        if (method_is(hm, "POST")) return route_select(c, hm);
        reply_error(c, 405, "Method not allowed");
        return true;
    }
    if (uri == "/api/boot/clear") {
        if (method_is(hm, "POST")) return route_clear(c);
        reply_error(c, 405, "Method not allowed");
        return true;
    }
    if (uri == "/api/boot/current") {
        if (!method_is(hm, "GET")) { reply_error(c, 405, "Method not allowed"); return true; }
        reply_json(c, 200, current_image_json());
        return true;
    }
    if (uri == "/api/netboot") {
        if (method_is(hm, "GET")) return route_netboot(c);
        if (method_is(hm, "PATCH")) return route_netboot_patch(c, hm);
        reply_error(c, 405, "Method not allowed"); return true;
    }
    if (uri == "/api/netdisk/status") {
        if (!method_is(hm, "GET")) { reply_error(c, 405, "Method not allowed"); return true; }
        return route_netdisk_status(c);
    }
    if (uri == "/boot/menu.ipxe") {
        if (!method_is(hm, "GET") && !method_is(hm, "HEAD")) { reply_error(c, 405, "Method not allowed"); return true; }
        struct mg_http_serve_opts opts{};
        opts.mime_types = "ipxe=text/plain";
        opts.extra_headers = "Cache-Control: no-store\r\n";
        mg_http_serve_file(c, hm, g_menu_path.c_str(), &opts);
        return true;
    }
    if (starts_with(uri, "/boot-images/")) return serve_image(c, hm, uri);
    return false;
}

bool netboot_handle_http_headers(struct mg_connection *c, struct mg_http_message *hm) {
    std::string uri = uri_string(hm);
    if (!starts_with(uri, "/api/boot-images") && uri != "/api/boot/select" && uri != "/api/netboot") return false;

    uint64_t limit = uri == "/api/boot-images/upload/chunk" ? kUploadChunkBytes :
                     uri == "/api/netboot" ? 1024 : 65536;
    struct mg_str *transfer_encoding = mg_http_get_header(hm, "Transfer-Encoding");
    if (transfer_encoding && mg_strcasecmp(*transfer_encoding, mg_str("chunked")) == 0) {
        mg_http_reply(c, 413, "Connection: close\r\nContent-Type: application/json\r\n", "{\"error\":\"Chunked request bodies are not accepted for netboot APIs\"}");
        c->recv.len = 0;
        c->is_draining = 1;
        return true;
    }
    struct mg_str *content_length = mg_http_get_header(hm, "Content-Length");
    if (content_length) {
        std::string raw(content_length->buf, content_length->len);
        bool digits = !raw.empty() && std::all_of(raw.begin(), raw.end(), [](unsigned char ch) { return std::isdigit(ch); });
        char *end = nullptr;
        errno = 0;
        unsigned long long length = std::strtoull(raw.c_str(), &end, 10);
        if (!digits || errno || end == raw.c_str() || *end != '\0' || length > limit) {
            mg_http_reply(c, 413, "Connection: close\r\nContent-Type: application/json\r\n", "{\"error\":\"Netboot request body exceeds its limit\"}");
            c->recv.len = 0;
            c->is_draining = 1;
            return true;
        }
    }
    return false;
}

// The netboot service credential's exact scope: POST /api/boot/select and POST /api/boot/clear,
// nothing else, and only from a service on this machine talking to kvm-web directly -- the same
// discipline as the internal audit token, because a session-bypassing write credential must not
// work through anything Caddy forwards. 0 — no X-KVM-Netboot-Token header, or the header on any
// other request: the token is meaningless there and the normal session flow decides. 1 — a valid
// service write. -1 — the header is present on one of the two writes but the request is forwarded
// or off-loopback or the token is wrong: reject rather than fall through to session auth, because
// an explicit bad credential must surface, not silently degrade.
int netboot_service_auth(struct mg_connection *c, const struct mg_http_message *hm) {
  struct mg_str *token = mg_http_get_header((struct mg_http_message *)hm, "X-KVM-Netboot-Token");
  if (!token) return 0;
  const bool scoped = mg_match(hm->uri, mg_str("/api/boot/select"), NULL) ||
                      mg_match(hm->uri, mg_str("/api/boot/clear"), NULL);
  if (!scoped || mg_strcasecmp(hm->method, mg_str("POST")) != 0) return 0;
  char peer[64];
  mg_snprintf(peer, sizeof(peer), "%M", mg_print_ip, &c->rem);
  if (!auth_is_loopback_address(peer) ||
      mg_http_get_header((struct mg_http_message *)hm, "X-Forwarded-For") ||
      mg_http_get_header((struct mg_http_message *)hm, "X-Forwarded-Host") ||
      mg_http_get_header((struct mg_http_message *)hm, "Forwarded")) return -1;
  return auth_netboot_token_valid(hm) ? 1 : -1;
}
