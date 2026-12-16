# P, D and S software correctness sweep — 2026-12-16

This checks the software portions of the platform, direction and stretch rows in
[SEMESTER-MVP.md](SEMESTER-MVP.md). It is not live hardware acceptance. The full
`make test` suite passed in Ubuntu WSL before this sweep. After the S5 fix below,
`python3 -m unittest -v tests.test_uplink_failover` passed as root, including its
isolated network-namespace switch-over test (6 tests).

| Row | Software finding | Still to verify or build |
| --- | --- | --- |
| P1 | Installer, release activation, service units, web server and netboot have host tests. | Release on the Orange Pi with all intended services and interfaces. |
| P2 | Capture-node scripts, hub RTSP receiver, heartbeat and snapshot paths exist; video health and snapshot tests pass. | Actual capture device, link, stream and stale-frame behavior on the hub. |
| P3 | Pico firmware protocol and UART HID host tests cover framing, keepalive and release on silence. | Pico wiring, USB enumeration and target input. |
| P4 | GPIO interlocks and pulse ordering have mock-hardware tests. | Opto board, pin polarity, LED state and release on silence on the chosen board. |
| P5 | BMC and boot network setup and isolation have host tests. | Dedicated boot and capture interfaces and forwarding policy on the hub. |
| D1 | BMC drivers, power, console and virtual-media paths have fake-BMC tests; X9 virtual CD was inserted and ejected live on 2026-12-15. | Other vendors and board generations, and any untried power mutation. |
| D2 | Monitor rules, debounce, retries, token scope and formats have tests. | A real delivery destination and notification receipt. |
| D3 | Routine sweeps, approval gates and audit have tests; a manual sweep ran on the hub on 2026-12-15. | Review the live finding and verify the approved task end to end. |
| D4 | Fan decisions, hand-back protections, X9/X10/Dell command drivers and tuning plans have fake-BMC tests. | Advise-only comparison and controlled live tuning on a supported BMC. |
| S1 | USB-NCM profile, apply helper and API have host tests. | Gadget enumeration and cable-free PXE on a target. |
| S2 | Redfish inspection and fan policy code have fake-BMC tests. | Redfish dump and fan behavior against the intended BMC. |
| S3 | Memory findings, reviewed component regions and SVG highlight have tests. | A reviewed physical slot/CAD map for the target. |
| S4 | The capability is explicitly false in the console API; thermal-camera preview is not implemented. | Camera, ingest path and preview UI. |
| S5 | Route failover and status have fake-command tests and a passing isolated network-namespace test. The service now reconciles saved status with the actual endpoint route if another actor moves it to the other configured interface (`84c1964`). | Modem, VPS and real WireGuard handshake recovery over carrier NAT. |
| S6 | Screen-reading routes, provider calls, reply validation, blank-frame rejection and rate limits have tests. | Real capture frames and model assessment on target screens. |
| S7 | BIOS catalog, plans, approval, Redfish writes, checklists and UI have fake-BMC tests. | Live plan after the X9 CMOS battery is addressed; vendor-specific BIOS behavior. |
| S8 | Rack layout persistence, validation, API and UI have tests. | Actual rack inventory and placement review. |
| S9 | The existing single gadget LUN and iSCSI targets do not provide the planned dual gadget LUN or ACM function. | Implement and test those optional gadget extensions if retained in scope. |

The S5 issue found by this sweep could show an incorrect active uplink after an
external route change to the other configured interface. The fix checks the
endpoint's real route each round and selects the best reachable interface when
it differs from saved state. The test covers that case; the namespace test covers
LAN cut and restore without touching the host's default namespace.
