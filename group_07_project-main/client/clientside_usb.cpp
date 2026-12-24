// clientside_usb.cpp

// 1. Define these BEFORE any includes to prevent conflicts and enable modern Windows features
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0600

#include "vendor/mongoose.h" 
#include "vendor/cJSON.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iterator>
#include <string>
#include <vector>

// -----------------------------------------------------------------------------
// HELPER FUNCTIONS (Renamed to avoid conflicts)
// -----------------------------------------------------------------------------
static uint64_t my_swap64(uint64_t val) {
    val = ((val << 8) & 0xFF00FF00FF00FF00ULL) | ((val >> 8) & 0x00FF00FF00FF00FFULL);
    val = ((val << 16) & 0xFFFF0000FFFF0000ULL) | ((val >> 16) & 0x0000FFFF0000FFFFULL);
    return (val << 32) | (val >> 32);
}

static uint64_t my_ntohll(uint64_t n) {
#if defined(_MSC_VER)
    return _byteswap_uint64(n);
#elif defined(__GNUC__) || defined(__clang__)
    return __builtin_bswap64(n);
#else
    return my_swap64(n);
#endif
}

static uint64_t my_htonll(uint64_t n) {
    return my_ntohll(n);
}
// -----------------------------------------------------------------------------

#ifdef _WIN32
  #include <windows.h>
  #include <winioctl.h>
  #include <shellapi.h>
  #include <shlobj.h>
  #include <ws2tcpip.h>

  static HANDLE g_hDrive = INVALID_HANDLE_VALUE;

  static bool has_admin_rights() {
    return IsUserAnAdmin() != FALSE;
  }

static bool open_drive_exclusive(const char *path, uint64_t *size) {
    printf("[DEBUG] Attempting to open drive path: [%s]\n", path);
    
    // Open the volume/drive
g_hDrive = CreateFileA(path, GENERIC_READ | GENERIC_WRITE,
                           FILE_SHARE_READ | FILE_SHARE_WRITE,
                           NULL, OPEN_EXISTING, FILE_FLAG_WRITE_THROUGH, NULL);

    if (g_hDrive == INVALID_HANDLE_VALUE) {
      DWORD err = GetLastError();
      printf("[DEBUG] CreateFileA failed! Error Code: %lu\n", err);
      return false;
    }

    DWORD bytes = 0;

    // The lock keeps Windows and every other program off the volume while the
    // target writes to it; it lasts as long as this handle, i.e. the session.
    // A volume something still has open is refused rather than dismounted
    // under it, which would corrupt it from both sides.
    if (!DeviceIoControl(g_hDrive, FSCTL_LOCK_VOLUME, NULL, 0, NULL, 0, &bytes, NULL)) {
        printf("[ERROR] Could not lock %s (Error %lu): close any program or window using it and try again.\n",
               path, GetLastError());
        CloseHandle(g_hDrive);
        g_hDrive = INVALID_HANDLE_VALUE;
        return false;
    }

    // Dismount to flush filesystem buffers
    if (!DeviceIoControl(g_hDrive, FSCTL_DISMOUNT_VOLUME, NULL, 0, NULL, 0, &bytes, NULL)) {
         printf("[DEBUG] Warning: Could not dismount volume (Error %lu).\n", GetLastError());
    }

    // METHOD 1: IOCTL_DISK_GET_LENGTH_INFO (Preferred for raw Volumes/Disks)
    GET_LENGTH_INFORMATION diskLength;
    if (DeviceIoControl(g_hDrive, IOCTL_DISK_GET_LENGTH_INFO, NULL, 0, &diskLength, sizeof(diskLength), &bytes, NULL)) {
        *size = (uint64_t)diskLength.Length.QuadPart;
    } 
    // METHOD 2: GetFileSizeEx (Fallback - often fails for volumes)
    else {
        DWORD err = GetLastError();
        printf("[DEBUG] IOCTL_DISK_GET_LENGTH_INFO failed (Error %lu). Trying GetFileSizeEx...\n", err);
        
        LARGE_INTEGER sz;
        if (GetFileSizeEx(g_hDrive, &sz)) {
            *size = (uint64_t) sz.QuadPart;
        } else {
            printf("[DEBUG] GetFileSizeEx failed! Error Code: %lu\n", GetLastError());
            CloseHandle(g_hDrive);
            g_hDrive = INVALID_HANDLE_VALUE;
            return false;
        }
    }

    printf("[DEBUG] Drive opened successfully. Size: %llu bytes\n", (unsigned long long)*size);
    return true;
  }

  static void close_drive() {
    if (g_hDrive != INVALID_HANDLE_VALUE) {
      DWORD bytes = 0;
      DeviceIoControl(g_hDrive, FSCTL_UNLOCK_VOLUME, NULL, 0, NULL, 0, &bytes, NULL);
      CloseHandle(g_hDrive);
      g_hDrive = INVALID_HANDLE_VALUE;
    }
  }

  static int read_sector(uint64_t off, void *buf, uint32_t len) {
    LARGE_INTEGER li; li.QuadPart = (LONGLONG) off;
    if (!SetFilePointerEx(g_hDrive, li, NULL, FILE_BEGIN)) return 0;
    DWORD r = 0;
    return ReadFile(g_hDrive, buf, len, &r, NULL) ? (int) r : 0;
  }

  static int write_sector(uint64_t off, const void *buf, uint32_t len) {
    LARGE_INTEGER li; li.QuadPart = (LONGLONG) off;
    if (!SetFilePointerEx(g_hDrive, li, NULL, FILE_BEGIN)) return 0;
    DWORD w = 0;
    return WriteFile(g_hDrive, buf, len, &w, NULL) ? (int) w : 0;
  }

#else
  #include <unistd.h>
  #include <netdb.h>
  #include <arpa/inet.h>
  #include <fcntl.h>
  #include <sys/stat.h>
  
  static int g_fd = -1;
  static bool has_admin_rights() { return geteuid() == 0; }

  static bool open_drive_exclusive(const char *path, uint64_t *size) {
    // O_EXCL on a block device fails while it, or any of its partitions, is
    // mounted or otherwise claimed, and keeps others off it while we hold it.
    g_fd = open(path, O_RDWR | O_SYNC | O_EXCL);
    if (g_fd < 0) return false;
    off_t end = lseek(g_fd, 0, SEEK_END);
    if (end < 0) { close(g_fd); g_fd = -1; return false; }
    *size = (uint64_t) end;
    return true;
  }

  static void close_drive() { if (g_fd >= 0) { close(g_fd); g_fd = -1; } }

  // Whether the open drive is a disk, as opposed to a file or anything else.
  static bool open_drive_is_block_device() {
    struct stat st{};
    return g_fd >= 0 && fstat(g_fd, &st) == 0 && S_ISBLK(st.st_mode);
  }

  static int read_sector(uint64_t off, void *buf, uint32_t len) {
    if (lseek(g_fd, (off_t) off, SEEK_SET) < 0) return 0;
    int r = (int) read(g_fd, buf, len);
    return r < 0 ? 0 : r;
  }

  static int write_sector(uint64_t off, const void *buf, uint32_t len) {
    if (lseek(g_fd, (off_t) off, SEEK_SET) < 0) return 0;
    int w = (int) write(g_fd, buf, len);
    return w < 0 ? 0 : w;
  }
#endif

// -----------------------------------------------------------------------------
// NBD Protocol
// -----------------------------------------------------------------------------
#define NBD_MAGIC_REQ 0x25609513
#define NBD_MAGIC_REP 0x67446698
#pragma pack(push, 1)
struct nbd_req { uint32_t magic; uint32_t type; char h[8]; uint64_t from; uint32_t len; };
struct nbd_rep { uint32_t magic; uint32_t err; char h[8]; };
#pragma pack(pop)

static std::string g_server_url = "ws://127.0.0.1:8000/ws/client";
static std::string g_hub_token;
static std::string g_hub_ca;
static std::string g_tls_name;
static bool g_use_tls = false;
static bool g_client_done = false;
// The hub accepted the current WebSocket (it answered the upgrade).
static bool g_hub_opened = false;
static std::string g_active_drive;
// --drive: offer only this drive, instead of the ones the scan finds.
static std::string g_configured_drive;
// The paths in the drive list last sent to the hub. The hub may ask for one of
// these and for nothing else: a served path is opened read-write with this
// program's rights (root or Administrator, for real disks), so any other path
// would let whoever controls the hub read and overwrite files on this PC.
static std::vector<std::string> g_offered_drives;

static bool drive_was_offered(const std::string &path) {
  return std::find(g_offered_drives.begin(), g_offered_drives.end(), path) != g_offered_drives.end();
}
static struct mg_connection *g_nbd_listener = nullptr;
static struct mg_connection *g_nbd_listener6 = nullptr;
// Listen on 0.0.0.0 so WSL can connect, and on [::] (IPv6 only: mongoose is
// built with MG_IPV6_V6ONLY) for a hub that reaches this PC over IPv6. Tests
// use free ports of their own.
static const char *g_nbd_listen_url = "tcp://0.0.0.0:10809";
static const char *g_nbd_listen6_url = "tcp://[::]:10809";
static bool g_mock_drives = false;
static constexpr uint64_t kMockDriveBytes = 16ULL * 1024 * 1024;
static std::vector<unsigned char> g_mock_data;

static bool serving_mock_drive() {
  return g_mock_drives && g_active_drive == "MOCK:\\\\USB0";
}

static int mock_read(uint64_t off, void *buf, uint32_t len) {
  if (off >= g_mock_data.size()) return 0;
  const size_t count = std::min<size_t>(len, g_mock_data.size() - static_cast<size_t>(off));
  std::memcpy(buf, g_mock_data.data() + off, count);
  return static_cast<int>(count);
}

static int mock_write(uint64_t off, const void *buf, uint32_t len) {
  if (off >= g_mock_data.size()) return 0;
  const size_t count = std::min<size_t>(len, g_mock_data.size() - static_cast<size_t>(off));
  std::memcpy(g_mock_data.data() + off, buf, count);
  return static_cast<int>(count);
}

// NBD replies carry Linux errno values, whatever this client runs on.
static constexpr uint32_t kNbdEIO = 5;
static constexpr uint32_t kNbdENOMEM = 12;
static constexpr uint32_t kNbdEINVAL = 22;

// The largest request the hub's kernel may send: its nbd driver allows 32 MiB
// (max_hw_sectors 65536). A write is buffered whole, so the build must give
// mongoose a receive limit (MG_MAX_RECV_SIZE, 3 MiB by default) that holds one.
static constexpr uint32_t kNbdMaxRequest = 32u * 1024u * 1024u;
static_assert(MG_MAX_RECV_SIZE >= kNbdMaxRequest + 65536u,
              "build mongoose and this file with -DMG_MAX_RECV_SIZE=34603008");

// Transfer all of len bytes at off, retrying partial transfers. False when the
// drive fails or ends first: the hub must then see an error, not zeros.
static bool drive_read_all(uint64_t off, char *buf, uint32_t len) {
  uint32_t done = 0;
  while (done < len) {
    const int r = serving_mock_drive() ? mock_read(off + done, buf + done, len - done)
                                       : read_sector(off + done, buf + done, len - done);
    if (r <= 0) return false;
    done += static_cast<uint32_t>(r);
  }
  return true;
}

static bool drive_write_all(uint64_t off, const char *buf, uint32_t len) {
  uint32_t done = 0;
  while (done < len) {
    const int w = serving_mock_drive() ? mock_write(off + done, buf + done, len - done)
                                       : write_sector(off + done, buf + done, len - done);
    if (w <= 0) return false;
    done += static_cast<uint32_t>(w);
  }
  return true;
}

// Track all NBD client connections
static struct mg_connection *g_nbd_clients[8] = {nullptr};
static int g_nbd_client_count = 0;

// The served drive is opened, and on Windows locked, when the hub asks for it,
// and stays open until the session ends, whatever its NBD connections do.
static uint64_t g_drive_size = 0;
static bool g_drive_is_open = false;
// The hub asked to stop while its NBD connection was up: the session ends
// when that connection does (NBD_CMD_DISC), and takes no new connections.
static bool g_session_ending = false;

static bool open_session_drive() {
  if (serving_mock_drive()) {
    if (g_mock_data.empty()) g_mock_data.resize(kMockDriveBytes);
    g_drive_size = g_mock_data.size();
  } else if (!open_drive_exclusive(g_active_drive.c_str(), &g_drive_size)) {
    printf("[ERROR] Failed to open drive: %s\n", g_active_drive.c_str());
    return false;
  }
  g_drive_is_open = true;
  printf("[DEBUG] Drive opened with size: %llu bytes\n", (unsigned long long)g_drive_size);
  return true;
}

static void close_session_drive() {
  close_drive();
  g_drive_is_open = false;
  g_drive_size = 0;
  g_session_ending = false;
}

static void usage(const char *argv0) {
  std::printf(
    "Usage:\n"
    "  %s --server wss://HOST/ws/client --token-file TOKEN_FILE --ca-file CA_FILE [--mock-drives]\n"
    "  %s --server wss://HOST/ws/client --token-file TOKEN_FILE --ca-file CA_FILE --drive <PATH>\n"
    "\n"
    "Examples:\n"
    "  %s --server wss://192.168.1.50/ws/client --token-file hub-token.txt --ca-file hub-ca.crt --mock-drives\n"
    "  %s --server wss://192.168.1.50/ws/client --token-file hub-token.txt --ca-file hub-ca.crt --drive \"\\\\\\\\.\\\\E:\"\n",
    argv0, argv0, argv0, argv0);
}

static std::string read_file(const std::string &path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) return {};
  return std::string(std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>());
}

#ifndef _WIN32
// Whether /proc/mounts or /proc/swaps text names /dev/<disk> or one of its
// partitions (sda1, nvme0n1p2) as a source: such a disk is in use here.
static bool mount_table_uses_disk(const std::string &table, const std::string &disk) {
  const std::string dev = "/dev/" + disk;
  size_t line = 0;
  while (line < table.size()) {
    size_t end = table.find('\n', line);
    if (end == std::string::npos) end = table.size();
    if (table.compare(line, dev.size(), dev) == 0 && line + dev.size() <= end) {
      size_t i = line + dev.size();
      if (i < end && table[i] == 'p') ++i;
      while (i < end && table[i] >= '0' && table[i] <= '9') ++i;
      if (i == end || table[i] == ' ' || table[i] == '\t') return true;
    }
    line = end + 1;
  }
  return false;
}

// A disk is in use when a filesystem or swap on it is active or another
// device (LVM, RAID, dm-crypt) is built on it or on one of its partitions.
static bool linux_disk_in_use(const char *name) {
  if (mount_table_uses_disk(read_file("/proc/mounts"), name) ||
      mount_table_uses_disk(read_file("/proc/swaps"), name))
    return true;
  const std::string base = std::string("/sys/block/") + name;
  auto has_holders = [](const std::string &dir) {
    DIR *holders = opendir((dir + "/holders").c_str());
    if (!holders) return false;
    bool any = false;
    while (struct dirent *ent = readdir(holders)) {
      if (ent->d_name[0] != '.') { any = true; break; }
    }
    closedir(holders);
    return any;
  };
  if (has_holders(base)) return true;
  DIR *dir = opendir(base.c_str());
  if (!dir) return false;
  bool used = false;
  while (struct dirent *ent = readdir(dir)) {
    if (std::strncmp(ent->d_name, name, std::strlen(name)) == 0 && has_holders(base + "/" + ent->d_name)) {
      used = true;
      break;
    }
  }
  closedir(dir);
  return used;
}
#endif

static char *scan_drives_json() {
  cJSON *arr = cJSON_CreateArray();
  int found_count = 0;

  printf("--- Scanning for drives ---\n");

  if (g_mock_drives) {
    printf("[DEBUG] Using Mock Drives\n");
    cJSON *item = cJSON_CreateObject();
    cJSON_AddStringToObject(item, "label", "Mock USB Drive");
    cJSON_AddStringToObject(item, "path", "MOCK:\\\\USB0");
    cJSON_AddItemToArray(arr, item);
    found_count++;
  } else if (!g_configured_drive.empty()) {
    printf("[DEBUG] Offering only the drive given with --drive\n");
    cJSON *item = cJSON_CreateObject();
    cJSON_AddStringToObject(item, "label", ("Configured drive (" + g_configured_drive + ")").c_str());
    cJSON_AddStringToObject(item, "path", g_configured_drive.c_str());
    cJSON_AddItemToArray(arr, item);
    found_count++;
  } else {
#ifdef _WIN32
    DWORD mask = GetLogicalDrives();
    char root[] = "A:\\";
    char vol[256];

    for (int i = 0; i < 26; i++) {
      if (mask & (1u << i)) {
        root[0] = (char)('A' + i);
        
        UINT type = GetDriveTypeA(root);
        printf("[DEBUG] Checking Drive %s - Type: %u", root, type);

        // DRIVE_REMOVABLE = 2, DRIVE_FIXED = 3
        if ((type == DRIVE_REMOVABLE || type == DRIVE_FIXED) && root[0] != 'C') {
          printf(" -> CANDIDATE\n");
            
          std::memset(vol, 0, sizeof(vol));
          // Best effort volume name
          if (!GetVolumeInformationA(root, vol, sizeof(vol), NULL, NULL, NULL, NULL, 0)) {
              printf("[DEBUG] Failed to get volume label for %s, using default.\n", root);
          }

          cJSON *item = cJSON_CreateObject();
          const char* label = vol[0] ? vol : "USB Drive";
          cJSON_AddStringToObject(item, "label", label);

          char raw[32];
          std::snprintf(raw, sizeof(raw), "\\\\.\\%c:", root[0]);
          cJSON_AddStringToObject(item, "path", raw);

          cJSON_AddItemToArray(arr, item);
          printf("[DEBUG] Added: %s (%s)\n", label, raw);
          found_count++;
        } else {
          printf(" -> SKIPPED (Not removable/fixed or is C:)\n");
        }
      }
    }
#else
    // --- LINUX SCANNING IMPLEMENTATION ---
    DIR *dir = opendir("/sys/block");
    if (dir) {
      struct dirent *ent;
      while ((ent = readdir(dir)) != NULL) {
        // Skip current/parent dirs and loopback devices
        if (ent->d_name[0] == '.' || strncmp(ent->d_name, "loop", 4) == 0 || strncmp(ent->d_name, "ram", 3) == 0) {
            continue;
        }

        // We usually want sd* (SCSI/USB) or nvme* (SSD)
        // Adjust filter as needed. Accepting sd* and nvme* here.
        bool is_disk = (strncmp(ent->d_name, "sd", 2) == 0) || (strncmp(ent->d_name, "nvme", 4) == 0);
        // The system disk, and any other disk this PC is using, is not offered.
        if (is_disk && linux_disk_in_use(ent->d_name)) {
            printf("[DEBUG] Skipping /dev/%s: in use on this PC\n", ent->d_name);
            continue;
        }
        
        if (is_disk) {
            
            cJSON *item = cJSON_CreateObject();
            
            // Label is hard to get without root/libblkid, using name
            const std::string label = std::string("Linux Drive (") + ent->d_name + ")";
            cJSON_AddStringToObject(item, "label", label.c_str());

            const std::string path = std::string("/dev/") + ent->d_name;
            cJSON_AddStringToObject(item, "path", path.c_str());

            cJSON_AddItemToArray(arr, item);
            printf("[DEBUG] Found Linux Drive: %s\n", path.c_str());
            found_count++;
        }
      }
      closedir(dir);
    }
#endif
  }

  printf("--- Found %d drives ---\n", found_count);

  // This list is what the hub may now ask for (drive_was_offered).
  g_offered_drives.clear();
  const cJSON *offered = nullptr;
  cJSON_ArrayForEach(offered, arr) {
    const cJSON *path = cJSON_GetObjectItemCaseSensitive(offered, "path");
    if (cJSON_IsString(path) && path->valuestring) g_offered_drives.push_back(path->valuestring);
  }

  cJSON *msg = cJSON_CreateObject();
  cJSON_AddStringToObject(msg, "type", "drives");
  cJSON_AddItemToObject(msg, "data", arr);

  char *str = cJSON_PrintUnformatted(msg);
  printf("[DEBUG] Sending JSON: %s\n", str);
  cJSON_Delete(msg);
  return str; 
}

// Helper to close all NBD client connections
static void close_all_nbd_clients() {
  printf("[DEBUG] Closing all NBD client connections...\n");
  for (int i = 0; i < g_nbd_client_count; i++) {
    if (g_nbd_clients[i]) {
      g_nbd_clients[i]->is_closing = 1;
      g_nbd_clients[i] = nullptr;
    }
  }
  g_nbd_client_count = 0;
}

// End the NBD session: close its connections and unlock and close the drive.
// The listener stays up for the next session: closing it only marks it, and
// the port is not free again until a later poll, so listening anew at once
// would fail.
static void end_nbd_session() {
  printf("[DEBUG] Ending NBD session...\n");
  close_all_nbd_clients();
  close_session_drive();
}

// The hub's address as this client reached it; set when it asks to serve.
static struct mg_addr g_hub_addr{};

// An IPv4-mapped IPv6 address (::ffff:a.b.c.d) as the IPv4 address it maps,
// so that a hub reached one way and connecting back the other is the same.
static struct mg_addr unmapped(struct mg_addr a) {
  static const uint8_t v4_mapped[12] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xff};
  if (a.is_ip6 && std::memcmp(a.ip, v4_mapped, sizeof(v4_mapped)) == 0) {
    uint32_t v4;
    std::memcpy(&v4, a.ip + 12, sizeof(v4));
    std::memset(a.ip, 0, sizeof(a.ip));
    a.ip4 = v4;
    a.is_ip6 = false;
    a.scope_id = 0;
  }
  return a;
}

// The zone is not compared: it is this PC's interface either way.
static bool same_ip(const struct mg_addr &first, const struct mg_addr &second) {
  const struct mg_addr a = unmapped(first), b = unmapped(second);
  if (a.is_ip6 != b.is_ip6) return false;
  return a.is_ip6 ? std::memcmp(a.ip, b.ip, sizeof(a.ip)) == 0 : a.ip4 == b.ip4;
}

static bool is_loopback(const struct mg_addr &address) {
  const struct mg_addr a = unmapped(address);
  if (!a.is_ip6) return (ntohl(a.ip4) >> 24) == 127;
  static const uint8_t v6_loopback[16] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1};
  return std::memcmp(a.ip, v6_loopback, sizeof(v6_loopback)) == 0;
}

static void nbd_handler(struct mg_connection *c, int ev, void *ev_data) {
  (void) ev_data;
  
  if (ev == MG_EV_ACCEPT) {
    // The drive was opened when the hub asked to serve it; with no session
    // (never served, or already ended) there is nothing to offer.
    if (!g_drive_is_open || g_session_ending) {
      printf("[ERROR] NBD connection with no drive being served; closing it\n");
      c->is_closing = 1;
      return;
    }
    // The port is open to the network and NBD has no authentication: only
    // the hub that asked for the drive gets it. A hub on this PC (in WSL,
    // say) may come from another local address, so it is not checked.
    if (!same_ip(c->rem, g_hub_addr) && !is_loopback(g_hub_addr)) {
      char from[64];
      mg_snprintf(from, sizeof(from), "%M", mg_print_ip, &c->rem);
      printf("[ERROR] Refusing NBD connection from %s: not the hub\n", from);
      c->is_closing = 1;
      return;
    }
    // One connection per session: the drive is not shared.
    if (g_nbd_client_count > 0) {
      printf("[ERROR] Refusing a second NBD connection to the drive\n");
      c->is_closing = 1;
      return;
    }
    g_nbd_clients[g_nbd_client_count++] = c;
    printf("[DEBUG] NBD client connected\n");

    // Send NBD handshake to this client
    uint64_t h[2] = { my_htonll(0x4e42444d41474943ULL), my_htonll(0x00420281861253ULL) };
    uint64_t net_size = my_htonll(g_drive_size);
    uint32_t f_net = htonl(1);
    char pad[124] = {0};

    mg_send(c, h, 16);
    mg_send(c, &net_size, 8);
    mg_send(c, &f_net, 4);
    mg_send(c, pad, 124);
    
    printf("[DEBUG] Sent NBD handshake to client\n");

  } else if (ev == MG_EV_READ) {
    struct mg_iobuf *io = &c->recv;

    while (io->len >= sizeof(struct nbd_req)) {
      struct nbd_req req;
      std::memcpy(&req, io->buf, sizeof(req));

      if (ntohl(req.magic) != NBD_MAGIC_REQ) {
        printf("[ERROR] Invalid NBD magic: 0x%08x\n", (unsigned)ntohl(req.magic));
        c->is_closing = 1;
        return;
      }

      const uint32_t len  = ntohl(req.len);
      const uint32_t type = ntohl(req.type);

      if (type == 1 && len <= kNbdMaxRequest && io->len < sizeof(req) + len) {
        // Room for the whole write at once: grown a read at a time, a large
        // one would be copied over and over.
        if (io->size < sizeof(req) + len) mg_iobuf_resize(io, sizeof(req) + len);
        return;
      }

      struct nbd_rep rep;
      rep.magic = htonl(NBD_MAGIC_REP);
      rep.err = 0;
      std::memcpy(rep.h, req.h, 8);

      const uint64_t off = my_ntohll(req.from);

      if ((type == 0 || type == 1) && len > kNbdMaxRequest) {
        printf("[ERROR] Refusing an NBD request of %u bytes\n", (unsigned)len);
        rep.err = htonl(kNbdEINVAL);
        mg_send(c, &rep, sizeof(rep));
        if (type == 0) {
          mg_iobuf_del(io, 0, sizeof(req));
          continue;
        }
        // A write's payload follows and is not taken, so the connection ends.
        mg_iobuf_del(io, 0, io->len);
        c->is_draining = 1;
        return;
      }

      if (type == 0) {  // READ
        mg_iobuf_del(io, 0, sizeof(req));
        // The reply header goes out after the read, so a failed or short read
        // is an error with no payload rather than zeros reported as data.
        char *buf = len ? static_cast<char *>(std::malloc(len)) : nullptr;
        const bool ok = len == 0 || (buf && drive_read_all(off, buf, len));
        if (!ok) rep.err = htonl(len && !buf ? kNbdENOMEM : kNbdEIO);
        mg_send(c, &rep, sizeof(rep));
        if (ok && len) mg_send(c, buf, len);
        std::free(buf);
      } else if (type == 1) {  // WRITE
        if (!drive_write_all(off, reinterpret_cast<const char *>(io->buf) + sizeof(req), len))
          rep.err = htonl(kNbdEIO);
        mg_iobuf_del(io, 0, sizeof(req) + len);
        mg_send(c, &rep, sizeof(rep));
      } else if (type == 2) {  // DISC: the hub has finished with the drive
        // Replies already queued still go out, then the connection closes
        // and with it the session.
        printf("[DEBUG] NBD disconnect requested; finishing the session\n");
        mg_iobuf_del(io, 0, sizeof(req));
        c->is_draining = 1;
        return;
      } else {
        printf("[ERROR] Unknown NBD command type: %u\n", type);
        c->is_closing = 1;
        return;
      }
    }
  } else if (ev == MG_EV_CLOSE) {
    if (c == g_nbd_listener || c == g_nbd_listener6) {
      printf("[ERROR] NBD listener closed; the next serve request listens again\n");
      if (c == g_nbd_listener) g_nbd_listener = nullptr;
      if (c == g_nbd_listener6) g_nbd_listener6 = nullptr;
      return;
    }
    // Remove this client from tracking.
    bool tracked = false;
    for (int i = 0; i < g_nbd_client_count; i++) {
      if (g_nbd_clients[i] == c) {
        tracked = true;
        // Shift remaining clients down
        for (int j = i; j < g_nbd_client_count - 1; j++) {
          g_nbd_clients[j] = g_nbd_clients[j + 1];
        }
        g_nbd_clients[--g_nbd_client_count] = nullptr;
        printf("[DEBUG] NBD client disconnected (remaining: %d)\n", g_nbd_client_count);
        break;
      }
    }
    
    // The session ends with its last connection: unlock and close the drive.
    if (tracked && g_nbd_client_count == 0 && g_drive_is_open) {
      close_session_drive();
      printf("[DEBUG] All NBD clients gone, drive closed\n");
    }
  }
}

// Helper to strip quotes from JSON strings (e.g., "list" -> list)
static struct mg_str unquote(struct mg_str s) {
  if (s.len >= 2 && s.buf[0] == '"' && s.buf[s.len - 1] == '"') {
    s.buf++;
    s.len -= 2;
  }
  return s;
}

// Tells the hub why it will get no "ready" for its serve request.
static void send_serve_error(struct mg_connection *c, const char *message) {
  cJSON *msg = cJSON_CreateObject();
  cJSON_AddStringToObject(msg, "type", "error");
  cJSON_AddStringToObject(msg, "message", message);
  char *text = cJSON_PrintUnformatted(msg);
  cJSON_Delete(msg);
  if (text) {
    mg_ws_send(c, text, std::strlen(text), WEBSOCKET_OP_TEXT);
    std::free(text);
  }
}

static void ws_handler(struct mg_connection *c, int ev, void *ev_data) {
  if (ev == MG_EV_ERROR) {
    std::fprintf(stderr, "Hub connection failed: %s\n", ev_data ? static_cast<const char *>(ev_data) : "unknown error");
    g_client_done = true;
  }
  if (ev == MG_EV_CLOSE) g_client_done = true;
  if (ev == MG_EV_WS_OPEN) {
    g_hub_opened = true;
    // This connection has been sent no drive list yet; the hub asks for one first.
    g_offered_drives.clear();
    printf("Connected to the hub.\n");
  }
  if (ev == MG_EV_CONNECT && g_use_tls) {
    struct mg_tls_opts opts{};
    opts.ca = mg_str_n(g_hub_ca.data(), g_hub_ca.size());
    opts.name = mg_str_n(g_tls_name.data(), g_tls_name.size());
    mg_tls_init(c, &opts);
  }
  if (ev == MG_EV_WS_MSG) {
    struct mg_ws_message *wm = (struct mg_ws_message *) ev_data;

    // 1. Get the cmd token
    struct mg_str raw_cmd = mg_json_get_tok(wm->data, "$.cmd");
    
    // Manually unquote cmd for comparison
    struct mg_str cmd = raw_cmd;
    if (cmd.len >= 2 && cmd.buf[0] == '"') { cmd.buf++; cmd.len -= 2; }

    if (mg_strcmp(cmd, mg_str("list")) == 0) {
      printf("[DEBUG] Received list command. Scanning drives...\n");
      char *json = scan_drives_json();
      mg_ws_send(c, json, std::strlen(json), WEBSOCKET_OP_TEXT);
      std::free(json);

    } else if (mg_strcmp(cmd, mg_str("serve")) == 0) {
      char *p = mg_json_get_str(wm->data, "$.path");
      if (!p) {
        printf("[ERROR] Could not parse 'path' from JSON\n");
        return;
      }
      const std::string requested = p;
      std::free(p);

      // Only a drive from the list this client sent is served (see
      // g_offered_drives). A refused request changes nothing: a session
      // already running goes on.
      if (!drive_was_offered(requested)) {
        printf("[ERROR] Refusing to serve [%s]: not a drive this client offered\n", requested.c_str());
        send_serve_error(c, "That path is not a drive this PC offered; refresh the drive list");
        return;
      }
      g_active_drive = requested;

      printf("[DEBUG] Serving path: [%s]\n", g_active_drive.c_str());

      // A new request replaces any session still running.
      end_nbd_session();
      g_hub_addr = c->rem;

      // Open (and lock) the drive now, so a drive in use is refused here
      // and stays ours from now until the session ends.
      if (!open_session_drive()) {
        send_serve_error(c, "Cannot open the drive: it is in use on this PC, missing, or not permitted");
        return;
      }
#ifndef _WIN32
      // A drive the scan found is a disk. Only a path this PC's own user named
      // with --drive may be something else, such as a disk image file.
      if (!serving_mock_drive() && g_active_drive != g_configured_drive && !open_drive_is_block_device()) {
        printf("[ERROR] Refusing to serve [%s]: not a disk\n", g_active_drive.c_str());
        close_session_drive();
        send_serve_error(c, "That path is not a disk on this PC");
        return;
      }
#endif

      // One listener per address family serves every session; each is
      // opened by the first request. The hub connects back over the family
      // it reached this PC with, so only that one must be listening.
      if (!g_nbd_listener) g_nbd_listener = mg_listen(c->mgr, g_nbd_listen_url, nbd_handler, NULL);
      if (!g_nbd_listener6) g_nbd_listener6 = mg_listen(c->mgr, g_nbd_listen6_url, nbd_handler, NULL);
      const bool hub_on_ipv6 = unmapped(g_hub_addr).is_ip6;

      if (hub_on_ipv6 ? g_nbd_listener6 != nullptr : g_nbd_listener != nullptr) {
        printf("[DEBUG] NBD Server listening on port 10809. Sending ready signal.\n");
        mg_ws_send(c, "{\"type\":\"ready\"}", 16, WEBSOCKET_OP_TEXT);
      } else {
        printf("[ERROR] Failed to listen on port 10809 (Is it already in use?)\n");
        close_session_drive();
        send_serve_error(c, "Cannot listen on NBD port 10809 on this PC: is another disk client running?");
      }

    } else if (mg_strcmp(cmd, mg_str("stop")) == 0) {
      printf("[DEBUG] Received stop command\n");
      // Cutting a live NBD connection would lose the target's last writes:
      // the hub ejects the drive, then disconnects, and the session ends
      // with that. With no connection there is nothing to wait for.
      if (g_nbd_client_count > 0 && g_drive_is_open) {
        g_session_ending = true;
      } else {
        end_nbd_session();
      }
    }
  }
}

// Mongoose resolves host names itself, by asking 8.8.8.8, which knows
// nothing of kvm.lab, *.local or Tailscale names. Ask the system resolver
// instead: the address to connect to, as it goes in a URL ([v6]), IPv4
// preferred, or "" when the name does not resolve.
static std::string resolve_host(const std::string &host) {
  struct addrinfo hints{};
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_STREAM;
  struct addrinfo *found = nullptr;
  if (getaddrinfo(host.c_str(), nullptr, &hints, &found) != 0 || !found) return {};
  std::string v4, v6;
  for (struct addrinfo *ai = found; ai; ai = ai->ai_next) {
    char text[INET6_ADDRSTRLEN] = {0};
    if (ai->ai_family == AF_INET && v4.empty() &&
        inet_ntop(AF_INET, &reinterpret_cast<struct sockaddr_in *>(ai->ai_addr)->sin_addr, text, sizeof(text)))
      v4 = text;
    else if (ai->ai_family == AF_INET6 && v6.empty()) {
      const auto *sin6 = reinterpret_cast<struct sockaddr_in6 *>(ai->ai_addr);
      // Mongoose cannot connect to a link-local address: it drops the zone.
      if (sin6->sin6_scope_id == 0 && inet_ntop(AF_INET6, &sin6->sin6_addr, text, sizeof(text)))
        v6 = std::string("[") + text + "]";
    }
  }
  freeaddrinfo(found);
  return v4.empty() ? v6 : v4;
}

// Whether a URL's host is an IPv4 or IPv6 address ([v6], with or without a
// zone) rather than a name.
static bool is_ip_literal(std::string host) {
  if (host.size() > 2 && host.front() == '[' && host.back() == ']') {
    host = host.substr(1, host.size() - 2);
    host = host.substr(0, host.find('%'));
    struct in6_addr v6{};
    return inet_pton(AF_INET6, host.c_str(), &v6) == 1;
  }
  struct in_addr v4{};
  return inet_pton(AF_INET, host.c_str(), &v4) == 1;
}

// The hub URL with its host name replaced by the address it resolves to; the
// URL itself when it already names an address or the name does not resolve;
// "" for an IPv6 address with a zone (fe80::1%25eth0), which mongoose cannot
// connect to.
static std::string hub_connect_url(const std::string &url) {
  const struct mg_str host = mg_url_host(url.c_str());
  if (host.len == 0) return url;
  const std::string name(host.buf, host.len);
  if (name[0] == '[' && name.find('%') != std::string::npos) {
    std::fprintf(stderr, "Cannot connect to a link-local hub address (%s): use the hub's name or "
                         "another of its addresses.\n", name.c_str());
    return {};
  }
  if (is_ip_literal(name)) return url;
  const std::string address = resolve_host(name);
  if (address.empty()) {
    std::fprintf(stderr, "Cannot resolve %s; trying the built-in resolver.\n", name.c_str());
    return url;
  }
  const size_t at = static_cast<size_t>(host.buf - url.c_str());
  return url.substr(0, at) + address + url.substr(at + host.len);
}

// Put the hub's name back into a request's Host header, which mongoose wrote
// from the address it connected to: the hub's web server picks its site by it.
static std::string with_host_header(const std::string &request, const std::string &address,
                                    const std::string &name) {
  const std::string from = "\r\nHost: " + address + "\r\n";
  const size_t at = request.find(from);
  if (at == std::string::npos) return request;
  return request.substr(0, at) + "\r\nHost: " + name + "\r\n" + request.substr(at + from.size());
}

// Open the hub WebSocket: to the address the hub's name resolves to, with the
// name kept for the Host header and (g_tls_name) TLS verification.
static struct mg_connection *connect_hub(struct mg_mgr *mgr) {
  const std::string url = hub_connect_url(g_server_url);
  if (url.empty()) return nullptr;
  struct mg_connection *c = mg_ws_connect(mgr, url.c_str(), ws_handler, NULL,
      g_hub_token.empty() ? NULL : "Authorization: Bearer %s\r\n", g_hub_token.c_str());
  if (c && url != g_server_url) {
    const struct mg_str address = mg_url_host(url.c_str());
    const struct mg_str name = mg_url_host(g_server_url.c_str());
    const std::string request = with_host_header(
        std::string(reinterpret_cast<const char *>(c->send.buf), c->send.len),
        std::string(address.buf, address.len), std::string(name.buf, name.len));
    mg_iobuf_del(&c->send, 0, c->send.len);
    mg_iobuf_add(&c->send, 0, request.data(), request.size());
  }
  return c;
}

// Stay connected to the hub. A connection that was up and is lost (the hub
// restarted, the network dropped) is opened again every retry_ms; a drive
// being served stays served meanwhile. A hub that cannot be reached or
// refuses this client from the start is reported, and the client stops.
// max_connections bounds the attempts for tests; 0 means no bound.
static int run_hub_client(struct mg_mgr *mgr, unsigned retry_ms, int max_connections) {
  bool was_connected = false;
  for (int attempt = 0; max_connections == 0 || attempt < max_connections; ++attempt) {
    if (attempt > 0) {
      printf("Lost the hub connection; reconnecting in %u s...\n", retry_ms / 1000);
      const uint64_t until = mg_millis() + retry_ms;
      while (mg_millis() < until) mg_mgr_poll(mgr, 100);
    }
    g_client_done = false;
    g_hub_opened = false;
    if (!connect_hub(mgr)) {
      std::fprintf(stderr, "Cannot open a hub connection.\n");
      if (!was_connected) return 1;
      continue;
    }
    printf("Client running. Connecting to %s...\n", g_server_url.c_str());
    while (!g_client_done) mg_mgr_poll(mgr, 1000);
    if (g_hub_opened) was_connected = true;
    if (!was_connected) return 1;
  }
  return 1;
}

int main(int argc, char **argv) {
  std::string token_file, ca_file;
  for (int i = 1; i < argc; i++) {
    if ((std::strcmp(argv[i], "--server") == 0 || std::strcmp(argv[i], "-s") == 0) && i + 1 < argc) {
      g_server_url = argv[++i];
    } else if (std::strcmp(argv[i], "--mock-drives") == 0) {
      g_mock_drives = true;
    } else if (std::strcmp(argv[i], "--drive") == 0 && i + 1 < argc) {
      g_configured_drive = argv[++i];
    } else if (std::strcmp(argv[i], "--token-file") == 0 && i + 1 < argc) {
      token_file = argv[++i];
    } else if (std::strcmp(argv[i], "--ca-file") == 0 && i + 1 < argc) {
      ca_file = argv[++i];
    } else if (std::strcmp(argv[i], "--help") == 0 || std::strcmp(argv[i], "-h") == 0) {
      usage(argv[0]);
      return 0;
    }
  }

  g_use_tls = g_server_url.compare(0, 6, "wss://") == 0;
  if (!g_use_tls && !token_file.empty()) {
    std::fprintf(stderr, "Hub tokens may only be sent over WSS.\n");
    return 1;
  }
  if (g_use_tls && (token_file.empty() || ca_file.empty())) {
    std::fprintf(stderr, "A hub connection needs --token-file and --ca-file.\n");
    return 1;
  }
  if (!token_file.empty()) {
    g_hub_token = read_file(token_file);
    while (!g_hub_token.empty() && (g_hub_token.back() == '\n' || g_hub_token.back() == '\r'))
      g_hub_token.pop_back();
    if (g_hub_token.empty() || g_hub_token.find_first_of("\r\n") != std::string::npos) {
      std::fprintf(stderr, "Token file must contain one token.\n");
      return 1;
    }
  }
  if (g_use_tls) {
    g_hub_ca = read_file(ca_file);
    if (g_hub_ca.empty()) {
      std::fprintf(stderr, "Cannot read the hub CA file.\n");
      return 1;
    }
    const struct mg_str host = mg_url_host(g_server_url.c_str());
    g_tls_name.assign(host.buf, host.len);
    // Mongoose's built-in verifier cannot parse Caddy's IP SAN. For an IP URL,
    // verify against the hub's explicitly supplied private CA instead.
    if (is_ip_literal(g_tls_name)) g_tls_name.clear();
  }

#ifdef _WIN32
  if (!g_mock_drives && !has_admin_rights()) {
    std::printf("ERROR: Run as Administrator to access raw physical drives.\n");
    std::printf("Or use --mock-drives to test connection without admin.\n");
    return 1;
  }
#endif

  struct mg_mgr mgr;
  mg_mgr_init(&mgr);

  // The token stays in memory: reconnecting sends it again.
  const int status = run_hub_client(&mgr, 5000, 0);

  mg_mgr_free(&mgr);
  return status;
}
