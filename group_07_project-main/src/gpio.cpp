#include "gpio.hpp"

#include <cctype>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <iostream>
#include <map>
#include <mutex>
#include <set>
#include <sstream>
#include <string>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>

#if __has_include(<linux/gpio.h>)
#include <linux/gpio.h>
#endif

namespace {

std::string trim(std::string s) {
  auto a = s.find_first_not_of(" \t\r\n");
  if (a == std::string::npos) return "";
  auto b = s.find_last_not_of(" \t\r\n");
  return s.substr(a, b - a + 1);
}

bool all_digits(const std::string &s) {
  if (s.empty()) return false;
  for (char ch : s)
    if (!std::isdigit(static_cast<unsigned char>(ch))) return false;
  return true;
}

// "gpiochip3" or "/dev/gpiochip3" → "/dev/gpiochip3"; anything else → "".
std::string chip_path(const std::string &value) {
  std::string bare = value.rfind("/dev/", 0) == 0 ? value.substr(5) : value;
  if (bare.rfind("gpiochip", 0) != 0 || !all_digits(bare.substr(8))) return "";
  return "/dev/" + bare;
}

// Parse one pin value. Empty values are malformed here: an omitted key is the
// backward-compatible disabled form, and -1 is the explicit disabled form.
bool parse_pin(const std::string &value, GpioPin *out) {
  *out = GpioPin{};
  if (value.empty()) return false;
  if (value == "-1") return true;
  if (all_digits(value)) {
    if (value.size() > 6) return false;
    out->line = std::stoi(value);
    return true;
  }
  auto colon = value.rfind(':');
  if (colon != std::string::npos) {
    std::string chip = chip_path(value.substr(0, colon));
    std::string line = value.substr(colon + 1);
    if (chip.empty() || !all_digits(line) || line.size() > 6) return false;
    out->chip = chip;
    out->line = std::stoi(line);
    return true;
  }
  // A bare chip name is a truncated chip:line reference, not a line name to
  // look up. Refusing it prevents a typo from selecting a different line.
  if (!chip_path(value).empty()) return false;
  if (value.size() >= 32) return false;  // kernel line names are at most 31 characters
  for (char ch : value)
    if (!std::isalnum(static_cast<unsigned char>(ch)) && ch != '_' && ch != '-' && ch != '.')
      return false;
  out->name = value;
  return true;
}

bool parse_pulse_ms(const std::string &value, int *out) {
  if (!all_digits(value) || value.size() > 4) return false;
  int parsed = std::stoi(value);
  if (parsed < 1 || parsed > 5000) return false;
  *out = parsed;
  return true;
}

bool parse_bool(const std::string &value, bool *out) {
  std::string lower;
  for (char ch : value) lower.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(ch))));
  if (lower == "1" || lower == "true") {
    *out = true;
    return true;
  }
  if (lower == "0" || lower == "false") {
    *out = false;
    return true;
  }
  return false;
}

bool on_path(const char *tool) {
  const char *path = std::getenv("PATH");
  if (!path) return false;
  std::stringstream dirs(path);
  std::string dir;
  while (std::getline(dirs, dir, ':')) {
    if (dir.empty()) continue;
    std::string candidate = dir + "/" + tool;
    struct stat st;
    if (stat(candidate.c_str(), &st) == 0 && S_ISREG(st.st_mode) && access(candidate.c_str(), X_OK) == 0)
      return true;
  }
  return false;
}

// --- pinctrl backend (Raspberry Pi) ---

bool run_cmd(const std::string &cmd) {
  int rc = system(cmd.c_str());
  if (rc != 0) {
    std::cerr << "gpio: command failed (" << rc << "): " << cmd << std::endl;
    return false;
  }
  return true;
}

// pinctrl addresses pins by BCM number only.
bool pinctrl_pin(const GpioPin &pin) {
  if (pin.chip.empty() && pin.name.empty() && pin.line >= 0) return true;
  std::cerr << "gpio: pin " << pin.describe()
            << " needs GPIO_BACKEND=chardev; pinctrl takes BCM numbers only" << std::endl;
  return false;
}

// Returns 0 or 1 for level, or -1 on parse failure.
int pinctrl_get_level(int pin) {
  std::string cmd = "pinctrl get " + std::to_string(pin) + " 2>/dev/null";
  FILE *pipe = popen(cmd.c_str(), "r");
  if (!pipe) return -1;
  char buf[256] = {0};
  if (!fgets(buf, sizeof(buf), pipe)) {
    pclose(pipe);
    return -1;
  }
  pclose(pipe);
  std::string line(buf);
  // Examples: "23: ip    pu | hi // GPIO23 = input"
  //           "23: op dh | hi"
  if (line.find("| hi") != std::string::npos || line.find("|hi") != std::string::npos)
    return 1;
  if (line.find("| lo") != std::string::npos || line.find("|lo") != std::string::npos)
    return 0;
  // Fallback: trailing hi/lo token
  if (line.find(" hi") != std::string::npos) return 1;
  if (line.find(" lo") != std::string::npos) return 0;
  return -1;
}

// A read-only probe is the only evidence that this BCM number exists on the
// host running kvm-web. Validate every line before arming any output: numeric
// parsing alone cannot distinguish an unexposed or impossible GPIO number.
bool pinctrl_line_exists(int pin) {
  return run_cmd("pinctrl get " + std::to_string(pin) + " 2>/dev/null");
}

bool pinctrl_pulse(int pin, int ms) {
  // Prepare commands before touching hardware. A failed command can have
  // changed the pin before it exited, so every attempted pulse needs cleanup.
  const std::string prefix = "pinctrl set " + std::to_string(pin);
  const std::string idle = prefix + " op dh";
  const std::string low = prefix + " dl";
  const std::string high = prefix + " dh";
  bool ok = run_cmd(idle);
  if (ok) {
    ok = run_cmd(low);
    if (ok && usleep((useconds_t)ms * 1000) != 0) {
      std::cerr << "gpio: pulse wait interrupted on pin " << pin << std::endl;
      ok = false;
    }
  }

  // Always release, even when setup or drive-low reported an error. Retry once
  // with the output mode explicitly restored if the normal release fails.
  if (!run_cmd(high)) {
    std::cerr << "gpio: release failed on pin " << pin
              << "; retrying output-high" << std::endl;
    if (!run_cmd(idle)) {
      std::cerr << "gpio: RELEASE FAILED on pin " << pin
                << "; idle-high could not be restored" << std::endl;
    }
    ok = false;  // report the release failure even if the retry recovered
  }
  return ok;
}

// --- chardev backend (Linux GPIO character device, uAPI v2) ---
//
// Each line is requested once and the request is kept for the life of the
// process, so outputs stay driven released between pulses. Requests are kept
// in one table; a pulse and an LED reading touch different lines, and only one
// pulse runs at a time (deferred.cpp), so the lock covers table changes only.

std::mutex g_lines_mutex;
std::map<std::string, int> g_lines;  // "chip:line:out|in" → request fd

std::string line_key(const std::string &chip, int line, bool output) {
  return chip + ":" + std::to_string(line) + (output ? ":out" : ":in");
}

#ifdef GPIO_V2_GET_LINE_IOCTL

int chardev_request(const std::string &chip, int line, bool output) {
  int chip_fd = open(chip.c_str(), O_RDWR | O_CLOEXEC);
  if (chip_fd < 0) {
    std::cerr << "gpio: cannot open " << chip << ": " << std::strerror(errno) << std::endl;
    return -1;
  }
  struct gpio_v2_line_request request;
  std::memset(&request, 0, sizeof request);
  request.offsets[0] = static_cast<__u32>(line);
  request.num_lines = 1;
  std::strncpy(request.consumer, "kvm-web", sizeof request.consumer - 1);
  if (output) {
    // Ask for the released level in the request itself, so the line never
    // passes through low on its way to becoming an output.
    request.config.flags = GPIO_V2_LINE_FLAG_OUTPUT;
    request.config.num_attrs = 1;
    request.config.attrs[0].attr.id = GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES;
    request.config.attrs[0].attr.values = 1;
    request.config.attrs[0].mask = 1;
  } else {
    request.config.flags = GPIO_V2_LINE_FLAG_INPUT;
  }
  int rc = ioctl(chip_fd, GPIO_V2_GET_LINE_IOCTL, &request);
  int saved = errno;
  close(chip_fd);
  if (rc < 0) {
    std::cerr << "gpio: cannot request " << chip << " line " << line << ": "
              << std::strerror(saved) << std::endl;
    return -1;
  }
  return request.fd;
}

bool chardev_set(int fd, int value) {
  struct gpio_v2_line_values values;
  std::memset(&values, 0, sizeof values);
  values.mask = 1;
  values.bits = value ? 1 : 0;
  return ioctl(fd, GPIO_V2_LINE_SET_VALUES_IOCTL, &values) == 0;
}

int chardev_get(int fd) {
  struct gpio_v2_line_values values;
  std::memset(&values, 0, sizeof values);
  values.mask = 1;
  if (ioctl(fd, GPIO_V2_LINE_GET_VALUES_IOCTL, &values) < 0) return -1;
  return (values.bits & 1) ? 1 : 0;
}

// Find the one line with this kernel name across /dev/gpiochip0..63.
bool chardev_find(const std::string &name, std::string *chip_out, int *line_out) {
  int matches = 0;
  std::string found_chip;
  int found_line = -1;
  for (int index = 0; index < 64; ++index) {
    std::string chip = "/dev/gpiochip" + std::to_string(index);
    int fd = open(chip.c_str(), O_RDWR | O_CLOEXEC);
    if (fd < 0) continue;
    struct gpiochip_info info;
    std::memset(&info, 0, sizeof info);
    if (ioctl(fd, GPIO_GET_CHIPINFO_IOCTL, &info) == 0) {
      for (__u32 offset = 0; offset < info.lines; ++offset) {
        struct gpio_v2_line_info line;
        std::memset(&line, 0, sizeof line);
        line.offset = offset;
        if (ioctl(fd, GPIO_V2_GET_LINEINFO_IOCTL, &line) != 0) continue;
        if (std::strncmp(line.name, name.c_str(), sizeof line.name) != 0) continue;
        if (++matches == 1) {
          found_chip = chip;
          found_line = static_cast<int>(offset);
        }
      }
    }
    close(fd);
  }
  if (matches == 1) {
    *chip_out = found_chip;
    *line_out = found_line;
    return true;
  }
  // A repeated name is refused rather than guessed: the wrong line could be wired to anything.
  std::cerr << "gpio: " << (matches ? "more than one GPIO line is" : "no GPIO line is")
            << " named " << name << std::endl;
  return false;
}

// Numeric forms still have to identify a line that exists. Line-info lookup is
// read-only: unlike an output request, it cannot arm or drive anything while the
// rest of the mapping is still being validated.
bool chardev_line_exists(const std::string &chip, int line) {
  int chip_fd = open(chip.c_str(), O_RDWR | O_CLOEXEC);
  if (chip_fd < 0) {
    std::cerr << "gpio: cannot open " << chip << ": " << std::strerror(errno) << std::endl;
    return false;
  }
  struct gpio_v2_line_info info;
  std::memset(&info, 0, sizeof info);
  info.offset = static_cast<__u32>(line);
  bool exists = ioctl(chip_fd, GPIO_V2_GET_LINEINFO_IOCTL, &info) == 0;
  int saved = errno;
  close(chip_fd);
  if (!exists)
    std::cerr << "gpio: " << chip << " line " << line << " does not exist: "
              << std::strerror(saved) << std::endl;
  return exists;
}

#else  // kernel headers without the GPIO v2 interface (before Linux 5.10)

int chardev_request(const std::string &chip, int line, bool) {
  std::cerr << "gpio: built without GPIO v2 kernel headers; cannot use " << chip
            << " line " << line << std::endl;
  return -1;
}
bool chardev_set(int, int) { return false; }
int chardev_get(int) { return -1; }
bool chardev_find(const std::string &name, std::string *, int *) {
  std::cerr << "gpio: built without GPIO v2 kernel headers; cannot look up " << name << std::endl;
  return false;
}
bool chardev_line_exists(const std::string &chip, int line) {
  std::cerr << "gpio: built without GPIO v2 kernel headers; cannot validate " << chip
            << " line " << line << std::endl;
  return false;
}

#endif

std::string chardev_chip(const GpioConfig &cfg, const GpioPin &pin) {
  return pin.chip.empty() ? cfg.default_chip : pin.chip;
}

void disable_all_gpio_pins(GpioConfig &cfg) {
  cfg.power_pin = GpioPin{};
  cfg.reset_pin = GpioPin{};
  cfg.cmos_pin = GpioPin{};
  cfg.power_led_pin = GpioPin{};
}

bool read_config_file(const char *path, std::string *contents) {
  contents->clear();
  // O_NONBLOCK keeps a writerless FIFO from parking kvm-web before its HTTP
  // listener starts. fstat then rejects the FIFO anyway; the flag is only the
  // nonblocking open boundary. Once opened, the fd pins the file actually read.
  int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
  if (fd < 0) {
    std::cerr << "GPIO config error: could not open " << path << std::endl;
    return false;
  }
  struct stat st {};
  bool okay = fstat(fd, &st) == 0 && S_ISREG(st.st_mode);
  if (!okay) {
    std::cerr << "GPIO config error: " << path << " is not a regular file" << std::endl;
    close(fd);
    return false;
  }
  char block[4096];
  while (true) {
    ssize_t count = read(fd, block, sizeof block);
    if (count < 0 && errno == EINTR) continue;
    if (count < 0) {
      std::cerr << "GPIO config error: could not finish reading " << path << std::endl;
      okay = false;
      break;
    }
    if (count == 0) break;
    if (contents->size() + static_cast<size_t>(count) > 65536) {
      std::cerr << "GPIO config error: " << path << " is too large" << std::endl;
      okay = false;
      break;
    }
    contents->append(block, static_cast<size_t>(count));
  }
  close(fd);
  return okay;
}

// Every configured role must be compatible with the selected backend and name
// a distinct electrical line. This validation is deliberately independent of
// whether a role is an input or an output: sharing one line would make a
// harmless-looking LED sense change the meaning of a button line, and sharing
// power with reset would actuate the wrong control.
bool valid_gpio_mapping(const GpioConfig &cfg) {
  const std::pair<const GpioPin *, const char *> roles[] = {
      {&cfg.power_pin, "POWER_PIN"},
      {&cfg.reset_pin, "RESET_PIN"},
      {&cfg.cmos_pin, "CMOS_CLEAR_PIN"},
      {&cfg.power_led_pin, "POWER_LED_PIN"},
  };
  std::map<std::string, const char *> owners;
  for (const auto &entry : roles) {
    const GpioPin &pin = *entry.first;
    const char *role = entry.second;
    if (!pin.configured()) continue;
    std::string identity;
    if (cfg.backend == GpioBackend::Pinctrl) {
      if (!pin.chip.empty() || !pin.name.empty()) {
        std::cerr << "GPIO config error: " << role << "=" << pin.describe()
                  << " is incompatible with GPIO_BACKEND=pinctrl (BCM numbers only)" << std::endl;
        return false;
      }
      if (pin.line < 0) {
        std::cerr << "GPIO config error: " << role << " has no usable BCM number" << std::endl;
        return false;
      }
      identity = "pinctrl:" + std::to_string(pin.line);
    } else {
      if (pin.line < 0) {
        std::cerr << "GPIO config error: " << role << "=" << pin.describe()
                  << " could not be resolved to one line" << std::endl;
        return false;
      }
      identity = chardev_chip(cfg, pin) + ":" + std::to_string(pin.line);
    }
    auto owner = owners.find(identity);
    if (owner != owners.end()) {
      std::cerr << "GPIO config error: " << role << " duplicates the line already assigned to "
                << owner->second << " (" << identity << ")" << std::endl;
      return false;
    }
    owners[identity] = role;
  }
  return true;
}

// The held request for this line, made now if there is none yet.
int chardev_line(const GpioConfig &cfg, const GpioPin &pin, bool output) {
  if (pin.line < 0) {
    std::cerr << "gpio: pin " << pin.describe() << " was not found at startup" << std::endl;
    return -1;
  }
  const std::string chip = chardev_chip(cfg, pin);
  const std::string key = line_key(chip, pin.line, output);
  std::lock_guard<std::mutex> lock(g_lines_mutex);
  auto found = g_lines.find(key);
  if (found != g_lines.end()) return found->second;
  int fd = chardev_request(chip, pin.line, output);
  if (fd >= 0) g_lines[key] = fd;
  return fd;
}

// Give the request back and ask again, which drives the released level anew.
int chardev_rerequest(const GpioConfig &cfg, const GpioPin &pin) {
  const std::string chip = chardev_chip(cfg, pin);
  const std::string key = line_key(chip, pin.line, true);
  std::lock_guard<std::mutex> lock(g_lines_mutex);
  auto found = g_lines.find(key);
  if (found != g_lines.end()) {
    close(found->second);
    g_lines.erase(found);
  }
  int fd = chardev_request(chip, pin.line, true);
  if (fd >= 0) g_lines[key] = fd;
  return fd;
}

bool chardev_pulse(const GpioConfig &cfg, const GpioPin &pin, int ms) {
  int fd = chardev_line(cfg, pin, true);
  if (fd < 0) return false;  // nothing was requested, so nothing was driven
  const std::string where = pin.describe();
  bool ok = chardev_set(fd, 0);
  if (!ok) std::cerr << "gpio: drive-low failed on " << where << std::endl;
  if (ok && usleep((useconds_t)ms * 1000) != 0) {
    std::cerr << "gpio: pulse wait interrupted on " << where << std::endl;
    ok = false;
  }

  // Always release, even when drive-low reported an error. Retry once with a
  // fresh request, which sets the released level as it is granted.
  if (!chardev_set(fd, 1)) {
    std::cerr << "gpio: release failed on " << where << "; requesting the line again" << std::endl;
    if (chardev_rerequest(cfg, pin) < 0) {
      std::cerr << "gpio: RELEASE FAILED on " << where
                << "; idle-high could not be restored" << std::endl;
    }
    ok = false;  // report the release failure even if the retry recovered
  }
  return ok;
}

}  // namespace

std::string GpioPin::describe() const {
  if (!configured()) return "-1";
  std::string text;
  if (!name.empty()) text = name;
  if (line >= 0) {
    std::string where = (chip.empty() ? "" : chip.substr(5) + ":") + std::to_string(line);
    text = text.empty() ? where : text + " (" + where + ")";
  }
  return text;
}

const char *gpio_backend_name(GpioBackend backend) {
  return backend == GpioBackend::Pinctrl ? "pinctrl" : "chardev";
}

bool gpio_load_config(const char *path, GpioConfig *out) {
  if (!out) return false;
  *out = GpioConfig{};
  GpioConfig parsed;
  std::string backend = "auto";
  std::string contents;
  if (!read_config_file(path, &contents)) return false;
  std::istringstream infile(contents);

  bool valid = true;
  int line_number = 0;
  std::set<std::string> seen;
  auto error = [&](int number, const std::string &message) {
    valid = false;
    std::cerr << "GPIO config error: " << path << ":" << number << ": " << message << std::endl;
  };

  std::string line;
  while (std::getline(infile, line)) {
    ++line_number;
    line = trim(line);
    if (line.empty() || line[0] == '#') continue;
    auto eq = line.find('=');
    if (eq == std::string::npos) {
      error(line_number, "expected KEY=VALUE");
      continue;
    }
    std::string key = trim(line.substr(0, eq));
    std::string value = trim(line.substr(eq + 1));
    if (key.empty()) {
      error(line_number, "empty key");
      continue;
    }
    if (value.empty()) {
      error(line_number, key + " has no value (omit the key or use -1 for a disabled pin)");
      continue;
    }

    const bool pin_key = key == "POWER_PIN" || key == "RESET_PIN" ||
                         key == "CMOS_CLEAR_PIN" || key == "POWER_LED_PIN";
    const bool scalar_key = key == "GPIO_BACKEND" || key == "GPIO_CHIP" ||
                            key == "POWER_LED_ACTIVE_HIGH" || key == "POWER_PRESS_MS" ||
                            key == "RESET_PULSE_MS" || key == "CMOS_PULSE_MS";
    if (!pin_key && !scalar_key) {
      error(line_number, "unknown key " + key);
      continue;
    }
    if (!seen.insert(key).second) {
      error(line_number, "duplicate key " + key);
      continue;
    }

    if (pin_key) {
      GpioPin *pin = nullptr;
      if (key == "POWER_PIN") pin = &parsed.power_pin;
      else if (key == "RESET_PIN") pin = &parsed.reset_pin;
      else if (key == "CMOS_CLEAR_PIN") pin = &parsed.cmos_pin;
      else pin = &parsed.power_led_pin;
      if (!parse_pin(value, pin)) error(line_number, "invalid pin for " + key + ": " + value);
      continue;
    }

    if (key == "GPIO_BACKEND") {
      if (value == "auto" || value == "pinctrl" || value == "chardev") backend = value;
      else error(line_number, "GPIO_BACKEND must be auto, pinctrl or chardev");
    } else if (key == "GPIO_CHIP") {
      std::string chip = chip_path(value);
      if (chip.empty()) error(line_number, "invalid GPIO_CHIP: " + value);
      else parsed.default_chip = chip;
    } else if (key == "POWER_LED_ACTIVE_HIGH") {
      bool enabled = true;
      if (!parse_bool(value, &enabled))
        error(line_number, "POWER_LED_ACTIVE_HIGH must be 0, 1, false or true");
      else parsed.power_led_active_high = enabled;
    } else {
      int pulse_ms = 0;
      if (!parse_pulse_ms(value, &pulse_ms)) {
        error(line_number, key + " must be a whole number from 1 to 5000 milliseconds");
      } else if (key == "POWER_PRESS_MS") {
        parsed.power_press_ms = pulse_ms;
      } else if (key == "RESET_PULSE_MS") {
        parsed.reset_pulse_ms = pulse_ms;
      } else {
        parsed.cmos_pulse_ms = pulse_ms;
      }
    }
  }
  if (infile.bad()) {
    valid = false;
    std::cerr << "GPIO config error: could not finish reading " << path << std::endl;
  }
  if (!valid) {
    std::cerr << "GPIO config error: " << path
              << " rejected; no line from it will be activated" << std::endl;
    return false;
  }

  if (backend == "pinctrl") parsed.backend = GpioBackend::Pinctrl;
  else if (backend == "chardev") parsed.backend = GpioBackend::Chardev;
  else parsed.backend = on_path("pinctrl") ? GpioBackend::Pinctrl : GpioBackend::Chardev;

  std::cout << "GPIO config (" << gpio_backend_name(parsed.backend) << "): POWER="
            << parsed.power_pin.describe() << " RESET=" << parsed.reset_pin.describe()
            << " CMOS=" << parsed.cmos_pin.describe() << " LED=" << parsed.power_led_pin.describe()
            << " (active_high=" << (parsed.power_led_active_high ? 1 : 0) << ")" << std::endl;
  *out = parsed;
  return true;
}

void gpio_init_pins(GpioConfig &cfg) {
  auto reject_mapping = [&cfg] {
    disable_all_gpio_pins(cfg);
    std::cerr << "GPIO config error: mapping rejected; every GPIO control is disabled" << std::endl;
  };

  if (cfg.backend == GpioBackend::Pinctrl) {
    if (!valid_gpio_mapping(cfg)) {
      reject_mapping();
      return;
    }
    bool lines_exist = true;
    for (const GpioPin *pin : {&cfg.power_pin, &cfg.reset_pin, &cfg.cmos_pin, &cfg.power_led_pin}) {
      if (pin->configured() && !pinctrl_line_exists(pin->line)) lines_exist = false;
    }
    if (!lines_exist) {
      std::cerr << "GPIO config error: a BCM line was missing" << std::endl;
      reject_mapping();
      return;
    }
    // Outputs: driven high = button released (fail-safe idle)
    auto init_out = [](const GpioPin &pin, const char *what) {
      if (!pin.configured()) return;
      run_cmd("pinctrl set " + std::to_string(pin.line) + " op dh");
      std::cout << "GPIO: " << what << " pin " << pin.line << " set output high (idle)\n";
    };
    init_out(cfg.power_pin, "POWER");
    init_out(cfg.reset_pin, "RESET");
    init_out(cfg.cmos_pin, "CMOS");
    if (cfg.power_led_pin.configured()) {
      run_cmd("pinctrl set " + std::to_string(cfg.power_led_pin.line) + " ip");
      std::cout << "GPIO: POWER_LED pin " << cfg.power_led_pin.line << " set input\n";
    }
    return;
  }

  // Resolve every named pin before requesting even one output. If the hardware
  // no longer matches the chosen mapping, nothing from that mapping is armed.
  bool resolved = true;
  for (GpioPin *pin : {&cfg.power_pin, &cfg.reset_pin, &cfg.cmos_pin, &cfg.power_led_pin}) {
    if (!pin->name.empty() && pin->line < 0 && !chardev_find(pin->name, &pin->chip, &pin->line))
      resolved = false;
  }
  if (!resolved) {
    std::cerr << "GPIO config error: a named line was missing or ambiguous" << std::endl;
    reject_mapping();
    return;
  }
  if (!valid_gpio_mapping(cfg)) {
    reject_mapping();
    return;
  }

  bool lines_exist = true;
  for (const GpioPin *pin : {&cfg.power_pin, &cfg.reset_pin, &cfg.cmos_pin, &cfg.power_led_pin}) {
    if (pin->configured() && !chardev_line_exists(chardev_chip(cfg, *pin), pin->line))
      lines_exist = false;
  }
  if (!lines_exist) {
    std::cerr << "GPIO config error: a numbered line was missing" << std::endl;
    reject_mapping();
    return;
  }

  auto init_out = [&cfg](const GpioPin &pin, const char *what) {
    if (!pin.configured()) return;
    if (chardev_line(cfg, pin, true) >= 0)
      std::cout << "GPIO: " << what << " " << pin.describe() << " held output high (idle)\n";
  };
  init_out(cfg.power_pin, "POWER");
  init_out(cfg.reset_pin, "RESET");
  init_out(cfg.cmos_pin, "CMOS");
  if (cfg.power_led_pin.configured() && chardev_line(cfg, cfg.power_led_pin, false) >= 0)
    std::cout << "GPIO: POWER_LED " << cfg.power_led_pin.describe() << " held input\n";
}

bool gpio_pulse_low(const GpioConfig &cfg, const GpioPin &pin, int ms) {
  if (!pin.configured()) return false;
  if (ms < 1) ms = 1;
  if (ms > 5000) ms = 5000;  // hard cap — never hold reset/CMOS for minutes
  if (cfg.backend == GpioBackend::Pinctrl)
    return pinctrl_pin(pin) && pinctrl_pulse(pin.line, ms);
  return chardev_pulse(cfg, pin, ms);
}

PowerStateResult gpio_read_power_state(const GpioConfig &cfg) {
  PowerStateResult r;
  const GpioPin &led = cfg.power_led_pin;
  if (!led.configured()) {
    r.state = PowerLedState::Unknown;
    r.source = "none";
    return r;
  }

  int fd = -1;
  bool usable = cfg.backend == GpioBackend::Pinctrl ? pinctrl_pin(led)
                                                    : (fd = chardev_line(cfg, led, false)) >= 0;
  // 5 samples over ~100ms
  int hi = 0, lo = 0, bad = 0;
  for (int i = 0; usable && i < 5; ++i) {
    int lvl = cfg.backend == GpioBackend::Pinctrl ? pinctrl_get_level(led.line) : chardev_get(fd);
    if (lvl < 0) bad++;
    else if (lvl == 1) hi++;
    else lo++;
    usleep(20000);
  }

  if (!usable || bad >= 3 || (hi + lo) == 0) {
    r.state = PowerLedState::Unknown;
    r.source = "gpio_led";
    return r;
  }

  bool electrical_high = hi >= lo;
  bool powered_on = cfg.power_led_active_high ? electrical_high : !electrical_high;
  r.state = powered_on ? PowerLedState::On : PowerLedState::Off;
  r.source = "gpio_led";
  return r;
}

const char *power_led_state_str(PowerLedState s) {
  switch (s) {
    case PowerLedState::On: return "on";
    case PowerLedState::Off: return "off";
    default: return "unknown";
  }
}
