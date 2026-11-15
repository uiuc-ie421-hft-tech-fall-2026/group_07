# JTAG feasibility inventory

After selecting a target-specific USB JTAG adapter, copy `config/jtag-probes.json.example` to a private local allowlist and enter its reviewed vendor/product IDs. Run `python3 scripts/jtag_probe.py --allowlist PATH` on the Pi. The tool reads the Linux USB device inventory and reports an allowlisted match as `candidate_unverified`. A VID/PID match does not prove that the adapter is connected to the server, that the target exposes a supported JTAG chain, or that any diagnostic command is safe.

The `diagnostic_operations` array is always empty. Before implementing the alternate plan's JTAG workflow, record the actual adapter, target header/pinout, voltage, toolchain, and a verified read-only command. This probe never opens a USB device or drives JTAG pins.
