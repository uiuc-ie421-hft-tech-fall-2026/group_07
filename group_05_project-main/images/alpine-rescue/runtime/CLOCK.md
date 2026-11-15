# Rescue clock capability probe

Run `rescue-clock` from the Alpine console to list PTP hardware clock devices visible at `/sys/class/ptp/ptpN`, including their `clock_name`, `max_adjustment`, and `n_pins` attributes. The fields follow the [Linux PTP sysfs ABI](https://kernel.org/doc/html/v6.15/admin-guide/abi-testing-files.html). Missing values are `null`; no PTP device is `status:unavailable`.

This is a capability inventory, not a timing-health measurement. It does not read an offset or drift, verify synchronization, adjust a clock, or modify a physical reference clock. Those steps need a supported target NIC/clock source, a reference, and a documented synchronization procedure. Host tests use `RESCUE_CLOCK_TEST_MODE=1` with synthetic sysfs paths; the image does not set that mode.
