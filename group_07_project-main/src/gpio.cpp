#include "gpio.hpp"

#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <unistd.h>

namespace {

std::string trim(std::string s) {
  auto a = s.find_first_not_of(" \t\r\n");
  if (a == std::string::npos) return "";
  auto b = s.find_last_not_of(" \t\r\n");
  return s.substr(a, b - a + 1);
}

bool run_cmd(const std::string &cmd) {
  int rc = system(cmd.c_str());
  if (rc != 0) {
    std::cerr << "gpio: command failed (" << rc << "): " << cmd << std::endl;
    return false;
  }
  return true;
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

}  // namespace

bool gpio_load_config(const char *path, GpioConfig *out) {
  if (!out) return false;
  *out = GpioConfig{};
  std::ifstream infile(path);
  if (!infile.is_open()) {
    std::cerr << "Warning: Could not open " << path
              << ". Using default POWER_PIN=" << out->power_pin << std::endl;
    return false;
  }

  std::string line;
  while (std::getline(infile, line)) {
    line = trim(line);
    if (line.empty() || line[0] == '#') continue;
    auto eq = line.find('=');
    if (eq == std::string::npos) continue;
    std::string key = trim(line.substr(0, eq));
    std::string value = trim(line.substr(eq + 1));
    try {
      if (key == "POWER_PIN") out->power_pin = std::stoi(value);
      else if (key == "RESET_PIN") out->reset_pin = std::stoi(value);
      else if (key == "CMOS_CLEAR_PIN") out->cmos_pin = std::stoi(value);
      else if (key == "POWER_LED_PIN") out->power_led_pin = std::stoi(value);
      else if (key == "POWER_LED_ACTIVE_HIGH")
        out->power_led_active_high = (value == "1" || value == "true" || value == "TRUE");
      else if (key == "POWER_PRESS_MS") out->power_press_ms = std::stoi(value);
      else if (key == "RESET_PULSE_MS") out->reset_pulse_ms = std::stoi(value);
      else if (key == "CMOS_PULSE_MS") out->cmos_pulse_ms = std::stoi(value);
    } catch (...) {
      std::cerr << "Config Error: invalid value for " << key << ": " << value << std::endl;
    }
  }

  std::cout << "GPIO config: POWER=" << out->power_pin
            << " RESET=" << out->reset_pin
            << " CMOS=" << out->cmos_pin
            << " LED=" << out->power_led_pin
            << " (active_high=" << (out->power_led_active_high ? 1 : 0) << ")"
            << std::endl;
  return true;
}

void gpio_init_pins(const GpioConfig &cfg) {
  // Outputs: driven high = button released (fail-safe idle)
  auto init_out = [](int pin, const char *name) {
    if (pin < 0) return;
    run_cmd("pinctrl set " + std::to_string(pin) + " op dh");
    std::cout << "GPIO: " << name << " pin " << pin << " set output high (idle)\n";
  };
  init_out(cfg.power_pin, "POWER");
  init_out(cfg.reset_pin, "RESET");
  init_out(cfg.cmos_pin, "CMOS");

  if (cfg.power_led_pin >= 0) {
    run_cmd("pinctrl set " + std::to_string(cfg.power_led_pin) + " ip");
    std::cout << "GPIO: POWER_LED pin " << cfg.power_led_pin << " set input\n";
  }
}

bool gpio_pulse_low(int pin, int ms) {
  if (pin < 0) return false;
  if (ms < 1) ms = 1;
  if (ms > 5000) ms = 5000;  // hard cap — never hold reset/CMOS for minutes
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

PowerStateResult gpio_read_power_state(const GpioConfig &cfg) {
  PowerStateResult r;
  if (cfg.power_led_pin < 0) {
    r.state = PowerLedState::Unknown;
    r.source = "none";
    return r;
  }

  // 5 samples over ~100ms
  int hi = 0, lo = 0, bad = 0;
  for (int i = 0; i < 5; ++i) {
    int lvl = pinctrl_get_level(cfg.power_led_pin);
    if (lvl < 0) bad++;
    else if (lvl == 1) hi++;
    else lo++;
    usleep(20000);
  }

  if (bad >= 3 || (hi + lo) == 0) {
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
