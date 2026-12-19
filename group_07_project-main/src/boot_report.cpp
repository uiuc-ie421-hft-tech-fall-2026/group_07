#include "boot_report.hpp"

#include <cctype>
#include <chrono>
#include <cstring>
#include <arpa/inet.h>
#include <fcntl.h>
#include <fstream>
#include <map>
#include <mutex>
#include <sys/stat.h>
#include <unistd.h>

namespace {
std::mutex g_report_mutex;
std::map<std::string, std::pair<std::chrono::steady_clock::time_point, unsigned>> g_report_rates;
}  // namespace

std::string boot_report_client(mg_connection *c, mg_http_message *hm) {
    (void)c;
    const mg_str *forwarded = mg_http_get_header(hm, "X-KVM-Boot-IP");
    return forwarded && forwarded->len < 64 ? std::string(forwarded->buf, forwarded->len) : "";
}

bool boot_subnet_contains(const std::string &client) {
    const char *configured = std::getenv("KVM_BOOT_NETBOOT_CONFIG");
    std::ifstream file(configured && *configured ? configured : "/etc/pikvm/netboot.conf");
    std::string line, cidr;
    while (std::getline(file, line)) {
        if (line.rfind("ADDR=", 0) == 0) { cidr = line.substr(5); break; }
    }
    if (cidr.size() >= 2 && (cidr.front() == '\'' || cidr.front() == '"') &&
        cidr.back() == cidr.front()) cidr = cidr.substr(1, cidr.size() - 2);
    auto slash = cidr.find('/');
    if (slash == std::string::npos) return false;
    std::string prefix_text = cidr.substr(slash + 1);
    if (prefix_text.empty() || prefix_text.size() > 2 ||
        prefix_text.find_first_not_of("0123456789") != std::string::npos) return false;
    int prefix = std::atoi(prefix_text.c_str());
    if (prefix < 8 || prefix > 30) return false;
    in_addr network{}, address{};
    if (inet_pton(AF_INET, cidr.substr(0, slash).c_str(), &network) != 1 ||
        inet_pton(AF_INET, client.c_str(), &address) != 1) return false;
    uint32_t mask = 0xffffffffu << (32 - prefix);
    uint32_t host = ntohl(address.s_addr);
    return (ntohl(network.s_addr) & mask) == (host & mask) &&
           (host & ~mask) != 0 && (host & ~mask) != (~mask & 0xffffffffu);
}

bool boot_token_matches(const mg_str *header) {
    if (!header || header->len < 40 || header->len > 135 ||
        std::strncmp(header->buf, "Bearer ", 7) != 0) return false;
    const char *configured = std::getenv("KVM_BOOT_TOKEN_PATH");
    const char *file = configured && *configured ? configured : "/etc/kvm/boot_token";
    int fd = open(file, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return false;
    struct stat info{};
    char token[130]{};
    ssize_t count = read(fd, token, sizeof(token));
    bool valid = fstat(fd, &info) == 0 && S_ISREG(info.st_mode) &&
                 (info.st_mode & 0077) == 0 && count >= 32 && count <= 129;
    close(fd);
    if (!valid) return false;
    size_t length = static_cast<size_t>(count);
    while (length && (token[length - 1] == '\n' || token[length - 1] == '\r')) --length;
    if (length < 32 || length > 128 || header->len != length + 7) return false;
    unsigned char difference = 0;
    for (size_t i = 0; i < length; ++i)
        difference |= static_cast<unsigned char>(header->buf[i + 7] ^ token[i]);
    return difference == 0;
}

bool boot_report_rate_ok(const char *endpoint, const std::string &client) {
    std::lock_guard<std::mutex> lock(g_report_mutex);
    const auto now = std::chrono::steady_clock::now();
    if (g_report_rates.size() > 256) g_report_rates.clear();
    auto &entry = g_report_rates[std::string(endpoint) + "|" + client];
    if (entry.second == 0 || now - entry.first >= std::chrono::minutes(1)) entry = {now, 0};
    return ++entry.second <= 10;
}

bool boot_report_slug(const char *value) {
    if (!value || !*value || std::strlen(value) > 64 ||
        (!std::islower(static_cast<unsigned char>(*value)) &&
         !std::isdigit(static_cast<unsigned char>(*value)))) return false;
    for (const unsigned char *p = reinterpret_cast<const unsigned char *>(value); *p; ++p)
        if (!std::islower(*p) && !std::isdigit(*p) && *p != '-' && *p != '_') return false;
    return true;
}

bool boot_report_utc_timestamp(const char *value) {
    if (!value || std::strlen(value) != 20) return false;
    for (int i = 0; i < 20; ++i) {
        if (i == 4 || i == 7) { if (value[i] != '-') return false; }
        else if (i == 10) { if (value[i] != 'T') return false; }
        else if (i == 13 || i == 16) { if (value[i] != ':') return false; }
        else if (i == 19) { if (value[i] != 'Z') return false; }
        else if (!std::isdigit(static_cast<unsigned char>(value[i]))) return false;
    }
    return true;
}
