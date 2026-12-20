#pragma once

#include <string>

// One configured pin. In config/gpio_pinout.conf a pin is written as:
//   23              line 23: the BCM number with pinctrl, or line 23 of GPIO_CHIP with chardev
//   gpiochip1:12    line 12 of /dev/gpiochip1 (chardev only)
//   PH9             the line the kernel names PH9, on whichever chip has it (chardev only)
//   -1 or omitted   not wired
struct GpioPin {
  std::string chip;  // "/dev/gpiochipN"; empty means GPIO_CHIP (chardev) or none (pinctrl)
  int line = -1;     // offset on the chip, or the BCM number for pinctrl; -1 until resolved
  std::string name;  // kernel line name, when the pin was given by name

  bool configured() const { return line >= 0 || !name.empty(); }
  std::string describe() const;
};

enum class GpioBackend {
  Pinctrl,  // Raspberry Pi `pinctrl` tool, run once per change
  Chardev,  // Linux GPIO character device (/dev/gpiochipN), lines held while kvm-web runs
};

struct GpioConfig {
  GpioBackend backend = GpioBackend::Chardev;
  std::string default_chip = "/dev/gpiochip0";  // GPIO_CHIP, for bare line numbers on chardev
  GpioPin power_pin;
  GpioPin reset_pin;
  GpioPin cmos_pin;
  GpioPin power_led_pin;  // unset → state unknown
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

const char *gpio_backend_name(GpioBackend backend);

// Parse config/gpio_pinout.conf (or path). Keeps power-only configs working by
// treating omitted keys as disabled. The whole file must be valid: unknown,
// duplicate or malformed keys reject it. On rejection *out stays at the
// disabled defaults and returns false; callers must not initialize outputs.
// GPIO_BACKEND=auto (the default) picks pinctrl when that tool is on PATH, else chardev.
bool gpio_load_config(const char *path, GpioConfig *out);

// Validate the resolved mapping, then drive outputs high (released) and make
// the LED an input. A line name that is missing or ambiguous, a duplicate
// electrical line, or a pin incompatible with the selected backend disables
// every control before any output is requested. With chardev the lines stay
// requested, and so held released, until kvm-web exits.
void gpio_init_pins(GpioConfig &cfg);

// Active-low pulse: always attempt idle-high after setup/low/wait failures.
// Retry a failed release once; log release failures and return false on any error.
// Software cleanup cannot protect against process termination or loss of power.
bool gpio_pulse_low(const GpioConfig &cfg, const GpioPin &pin, int ms);

PowerStateResult gpio_read_power_state(const GpioConfig &cfg);

const char *power_led_state_str(PowerLedState s);
