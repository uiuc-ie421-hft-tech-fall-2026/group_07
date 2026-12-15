#pragma once

#include <string>

struct GpioConfig {
  std::string backend = "pinctrl";  // pinctrl or chardev
  std::string chip = "/dev/gpiochip0";
  int power_pin = 17;
  int reset_pin = -1;       // unset
  int cmos_pin = -1;        // unset
  int power_led_pin = -1;   // unset → state unknown
  bool power_led_active_high = true;
  int power_press_ms = 200;
  int reset_pulse_ms = 200;
  int cmos_pulse_ms = 500;
};

enum class PowerLedState { On, Off, Unknown };

struct PowerStateResult {
  PowerLedState state = PowerLedState::Unknown;
  const char *source = "none";  // gpio_led | none (bmc later)
};

// Parse config/gpio_pinout.conf (or path). Keeps power-only configs working.
bool gpio_load_config(const char *path, GpioConfig *out);

// Configure output pins high (released) and LED as input. Safe defaults.
void gpio_init_pins(const GpioConfig &cfg);

// Active-low pulse: always attempt idle-high after setup/low/wait failures.
// Retry a failed release once; log release failures and return false on any error.
// Software cleanup cannot protect against process termination or loss of power.
bool gpio_pulse_low(int pin, int ms);

PowerStateResult gpio_read_power_state(const GpioConfig &cfg);

const char *power_led_state_str(PowerLedState s);
