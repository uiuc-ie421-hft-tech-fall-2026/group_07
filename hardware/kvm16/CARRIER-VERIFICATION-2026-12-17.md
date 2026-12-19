# KVM16 carrier/interface PCB — independent verification results

**Date:** 2026-12-17 · **Verifier:** independent subagent (Devin) · **Object under review:** `hardware/kvm16/appliance/pcb/` at the state checked out in `C:\Users\alans\Downloads\IE421FA26` (schematic Dec 9 14:18, board/design Dec 8 21:58, checked-in reports Dec 8 19:10 -0600).

---

## 0. Methodology and environmental constraints (read first)

This verification was planned to copy the tree to `/s/hw-verify/carrier/src-copy` and run fresh KiCad 9.0.8 ERC/DRC inside WSL. **None of that was possible in this sandbox:** every write/exec approval was auto-denied for the background agent — specifically:

- `mkdir -p /s/hw-verify/carrier` — **DENIED**
- `cp -r …/pcb /s/hw-verify/carrier/src-copy` — **DENIED**
- `wsl -d Ubuntu -- bash -lc "cd /mnt/s/hw-verify/carrier/src-copy && kicad-cli version"` — **DENIED** (and every other `wsl` invocation)
- `python --version`, `git --version`, `cat`, `find`, `wc` — **DENIED**
- write access to `S:\hw-verify` and to `%TEMP%` — **DENIED**

The only writable location is the session worktree (`.claude/worktrees/main`), which is why this report lives there; **it should be copied to `/s/hw-verify/carrier/VERIFICATION-RESULTS.md` by the parent agent** (a foreground shell can do it; nothing in this report depends on the copy location).

**Consequence:** fresh `kicad-cli sch erc` / `kicad-cli pcb drc` runs could not be executed. Instead, verification was performed by direct forensic parsing of the KiCad text files (`.kicad_sch`, `.kicad_pcb` are s-expressions), the generator scripts, the design manifest, and the checked-in reports — cross-validated by exact arithmetic and UUID provenance matching. Every quantitative claim below is derived from the files themselves with line-level evidence. Where a conclusion depends on a tool that could not be run, it is explicitly marked **[UNVERIFIED — needs kicad-cli]** and the exact command is given in §10.

This method has one advantage over a kicad-cli re-run: the checked-in reports were independently validated rather than merely reproduced (see §4 — the pad UUIDs in `reports/drc.json` match the committed board file exactly, proving the report describes the committed board; and the 147 count is reproduced from first principles).

---

## 1. What this board is

The **KVM16 BMC carrier board** (Rev A draft), a 120 × 100 mm 2-layer PCB that a Raspberry Pi 4B plugs into via a 2×20 IDC ribbon (J1). It is the power and control backbone of the 16-server KVM appliance:

1. **Power input OR-ing:** two 12 V inputs — AUX barrel adapter (J2) and PoE splitter output (J3) — each with an SMBJ15A TVS and an LM74700-Q1 ideal-diode controller + DMN3030LSS N-FET, joined into one 12 V bus. Design goal: either source or both at once, no reset when either is pulled.
2. **Bus protection/monitoring:** F1 (5 A fuse), 10 mΩ shunt + INA219 (I²C 0x40) for bus V/I/W telemetry; F2 (3 A) feeding the 2U-only switch rail output (J4).
3. **5 V rail:** Pololu D36V50F5 buck module (U1) feeding the Pi through J1 pins 2/4 plus harness connectors J5, J9, J61–J65.
4. **3.3 V rail:** AP2112K-3.3 (U8) for the on-board logic only (buffers, INA219, LM75B) — explicitly never tied to the Pi's own 3.3 V.
5. **Control buffering:** two SN74LVC244A octal buffers (U3/U4) between Pi GPIOs and the VGA/USB selector harnesses, with 100 kΩ pull-downs on every Pi-side input so all outputs are defined-low when the Pi is off or absent.
6. **Management extras:** 2× 4-pin PWM fan headers with 2N7002 open-drain PWM drivers and tach inputs, LM75B temperature sensor (0x48), front-panel LED drivers, source-presence detection into Pi GPIOs, I²C expansion header (J12), debug UART header (J14).

It is designed for a hobbyist shop process: two copper layers, **no plated holes, no solder mask, no silkscreen**, 0.30 mm minimum track/clearance, at most 50 rivets (0.9 mm drill / 1.4 mm land) as vias. Every land is on B.Cu (SMD bottom, THT bodies top soldered from below); F.Cu is the ground-pour/crossover layer. Sources: `pcb/README.md`, `docs/BMC-BOARD.md`, `tools/make_design.py` header comment.

---

## 2. Exact current state of the board — how unfinished is it?

### 2.1 Headline: the board is placed but completely unrouted

Direct evidence from `kvm16-bmc.kicad_pcb` (924 683 bytes):

| Object | Count | Evidence |
| --- | --- | --- |
| Track segments | **0** | grep for `(segment` in the board file: no matches |
| Vias/rivets | **0** | grep for `(via ` in the board file: no matches; consistent with `reports/shop-check.txt` ("0 rivets") |
| `routing.json` | **absent** | confirmed missing from the directory listing; `tools/make_board.py` only applies routing if this file exists |
| Copper zones | 2 board-wide `/GND` pours (F.Cu, B.Cu), both filled | zone records at `kvm16-bmc.kicad_pcb:12782` (F.Cu) and `:18416` (B.Cu), both with `(fill yes …)` and filled polygons present |
| Rule-area keepouts | hundreds (octagonal F.Cu keepouts at every unplated hole, body keepouts per component) | e.g. `kvm16-bmc.kicad_pcb:9779-9811` |
| Footprints | **81** = 77 electrical + 4 NPTH mounting holes | grep count of `^\t\(footprint`; matches `design.json` parts exactly |
| Mounting holes | 4 × NPTH 3.2 mm at (4,4) (116,4) (4,96) (116,96) | `kvm16-bmc.kicad_pcb:266/2306/2531/3955` — matches doc "four M3 holes 4 mm in from each corner" |

**The only net with any connectivity is `/GND`**, and only because the B.Cu pour connects all ground lands with thermal relief. Every other net — including the power inputs themselves — has zero copper beyond pad/land metal. If fabricated exactly as committed, the board would be a **completely non-functional circuit**: ground continuity only, no power path, no signals. It is a placement/mechanical prototype.

### 2.2 The 147 unconnected items, exactly enumerated

The checked-in `reports/drc.json` (dated 2026-12-08T19:10:44-0600, KiCad 9.0.8) contains:
- **147 × `unconnected_items` (severity error)** — verified by counting `"type": "unconnected_items"` occurrences (lines 35–3393);
- **1 × `isolated_copper` (severity warning)** — the entire F.Cu `/GND` pour, which connects to nothing because it is `connect_pads no` and there are no rivets yet (report lines 3396–3412; zone uuid `aad08cc0-…` matches the board file line 12786);
- **`schematic_parity: []`** — empty, i.e. no parity differences at report time (line 11);
- zero clearance/courtyard/other violations.

Each unconnected item is a "missing connection" pair (294 pad references = 180 SMD "Pad" + 114 "PTH pad" = 147 pairs × 2 — arithmetic exact). **Independent reproduction from `design.json`:** for a board with no copper, each net with P pads yields exactly P−1 missing pairs. Summing P−1 over all non-GND nets in the manifest gives **exactly 147** — the checked-in number is precisely what a zero-routing board must produce, neither better nor worse. Per-net breakdown (pads → missing pairs):

| Net | Pads | Pairs | Net | Pads | Pairs |
| --- | ---: | ---: | --- | ---: | ---: |
| 5V | 15 | 14 | POE_IN | 10 | 9 |
| BUS12_RAW | 11 | 10 | 3V3 | 10 | 9 |
| AUX_IN | 10 | 9 | BUS12 | 8 | 7 |
| PI_3V3 | 7 | 6 | S0 | 6 | 5 |
| S1 | 6 | 5 | SCL | 4 | 3 |
| SDA | 4 | 3 | P_S0..P_S3 | 3 ea | 2 ea (8) |
| P_EN_B1..B4 | 3 ea | 2 ea (8) | HOST_ABSENT | 3 | 2 |
| BUS12_F | 3 | 2 | AUX_DIV | 3 | 2 |
| POE_DIV | 3 | 2 | FAN1_TACH | 3 | 2 |
| FAN2_TACH | 3 | 2 | P_EN_OUT | 3 | 2 |
| P_LED_ACT | 3 | 2 | P_USB_REQ | 3 | 2 |
| P_FAN1/2_PWM | 3 ea | 2 ea (4) | S2, S3 | 3 ea | 2 ea (4) |
| EN_B1..B4 | 2 ea | 1 ea (4) | EN_OUT, SW12, USB_REQ, P_HOST_ABSENT, P_LED_ACT…(nets with 2 pads) | 2 | 1 each |
| AUX_PRESENT, POE_PRESENT, FAN1/2_PWM, GATE_AUX/POE, LED_ACT(+_A), LED_AUX/POE/PWR_A, P_TXD/RXD, P_FAN1/2_TACH, VCAP_AUX/POE | 2 ea | 1 ea (19) |

(`/GND` contributes 0 — it is the only connected net.) **Which nets matter:** all of them. The unconnected set is not a residue of nearly-complete routing; it is the entire circuit. In particular the power input nets (AUX_IN 9 pairs, POE_IN 9 pairs, BUS12_RAW 10 pairs, BUS12 7 pairs) mean the board currently cannot even pass power. **Bottom line: 0 % of the routing is done; the README's own "placed but not routed" statement is accurate, and the Dec 16 review's characterization is confirmed exact.**

### 2.3 Provenance of the checked-in reports — are they still valid?

Timestamps present a puzzle the parent task asked about: `reports/*.json` are dated Dec 8 19:10 while `kvm16-bmc.kicad_pcb`/`design.json` carry mtime Dec 8 21:58 and the schematic/symbols/README were regenerated Dec 9 14:17–14:18.

Resolved by UUID forensics:

- Pad UUID `25955873-fe05-…` (U6 pad 5) and `f9c9d9a3-…` (C10 pad 1) from `reports/drc.json` are present verbatim in the committed board (`kvm16-bmc.kicad_pcb:4565, :8063`), as is the isolated zone UUID `aad08cc0-…` (`:12786`). pcbnew randomizes pad UUIDs on every board regeneration, so **the committed board is byte-for-byte the same generation the DRC was run against** — the report is accurate for the committed board; the 21:58 mtime is a checkout artifact, not a content change.
- The schematic's root sheet UUID `1c5326c9-47d0-5b11-949b-717c8897e668` matches the ERC report's `uuid_path` and is the same UUID all 77 pcb footprints link to (grep: 77 `(path "/1c5326c9-…` entries in the board).

**However** — the schematic was regenerated on Dec 9, *after* both reports. See §3 for the parity verdict.

---

## 3. Schematic parity assessment (sch Dec 9 vs pcb Dec 8)

Could not run `--schematic-parity`; assessed structurally instead:

1. **Both artifacts are machine-generated from the same `design.json`** (single file, mtime Dec 8 21:58, predating both regeneration events). The schematic generator copies nets verbatim from the manifest into per-pin wire stubs + labels (`tools/make_schematic.py:117-133`); the board generator copies the same manifest into pad net assignments (`tools/make_board.py:162-165`). Connectivity-affecting divergence is impossible unless the manifest changed — it did not.
2. **Statistical cross-check, exact:** 310 pads carry net assignments in the board (grep count) = 293 pins with real nets + 17 no-connect pins (the NC pins get generated `unconnected-(…)` nets — all 17 present in the board net table, lines 139-155). The schematic has **297 net labels** = 293 connected pins + **4 PWR_FLAGs** (AUX_IN, BUS12, GND, POE_IN — flag labels verified at `kvm16-bmc.kicad_sch:3057,3071,3085,3099`), and **exactly 17 `(no_connect` markers** matching the 17 NC pins. Both sides reconcile to the pin with zero slack.
3. **Spot-verified pin-accurate agreement** for the most complex blocks: all 40 J1 pad nets (§6), all 20 pins each of U3/U4 including the five grounded unused inputs of U4, and the complete power chain — pcb pad nets match the manifest/design docs in every case.
4. Symbol↔footprint linkage intact: R2's schematic instance uuid `720e9206-…` appears in the board footprint path (`kvm16-bmc.kicad_pcb:4647`); same mechanism for all 77 electrical parts.

**Verdict: the PCB still matches the schematic — parity is intact, with high confidence but [UNVERIFIED — needs kicad-cli]** for a formal clean bill, because the checked-in parity-clean report predates the Dec 9 schematic regeneration. The Dec 9 edit was documentation-oriented (the on-sheet "Power sequencing HOLD…" annotation at `kvm16-bmc.kicad_sch:1294` and the README open item), so the risk of a hidden connectivity change is very low. Re-run both ERC and DRC before fabrication regardless (§10).

---

## 4. The R4/R7 input-sense concern — full analysis and verdict

### 4.1 The circuit as designed (verified in all three artifacts)

For each input (AUX: R2/R3/R4; PoE: R5/R6/R7), identical topology, values confirmed in `tools/make_design.py:200-204`, in the schematic symbols (`kvm16-bmc.kicad_sch:838/852/866/880/894/908`), and in the board pad nets:

```
AUX_IN (raw 10.8–14 V, BEFORE the ideal diode) ── R2 47 kΩ ──┬── AUX_DIV ── R4 1 kΩ ── AUX_PRESENT ── J1.13 (BCM27)
                                                             R3 10 kΩ to GND
POE_IN  ── R5 47 kΩ ──┬── POE_DIV ── R7 1 kΩ ── POE_PRESENT ── J1.7 (BCM4)
                      R6 10 kΩ to GND
```

The divider node is at 10/57 × V_in: **2.11 V @ 12 V, 1.89 V @ 10.8 V, 2.46 V @ 14 V, 2.81 V @ 16 V**. The Pi pin sits behind the divider Thévenin impedance (47k‖10k = 8.25 kΩ) plus the 1 kΩ series — about 9.25 kΩ total.

### 4.2 What happens in every power state

| State | Pin voltage/current | Assessment |
| --- | --- | --- |
| Pi running, source present | 1.89–2.46 V into a powered input, no injection | Valid logic high in the typical case (but see margin finding F-5) |
| Pi running, source absent | 0 V | Low — correct |
| **Pi off/halted (3.3 V rail down), source present** | Pin clamped by the SoC's upper ESD diode at ≈ dead-rail + 0.6–0.7 V; injection ≈ **150–190 µA per pin** ((2.1…2.46 − 0.7) V / 9.25 kΩ), up to ~230 µA at 16 V | **Out of spec** — see below |
| Power-up race | Input is live the moment power is applied; the Pi's I/O rail comes up much later. Every power-up drives these pins before the rail | Same violation, every boot |
| Overvoltage adapter (e.g. 19–24 V) | Node reaches 3.3–4.2 V; injection into a powered Pi stays small thanks to the 9.25 kΩ impedance, but the TVS dies first (F-6) | Marginal by luck, not design |

### 4.3 Verdict

**The concern in `pcb/README.md` open item 1 and `docs/BMC-BOARD.md` §Power path is real and correctly scoped — and it is confirmed as a design defect, not just an open question.** Whenever the Pi's 3.3 V rail is down and either input source is live, the circuit violates the BCM2711 absolute-maximum rule that pin voltage must not exceed the I/O rail by more than ~0.3–0.5 V — because the rail is at 0 V. The saving grace is the high impedance: worst-case injection is ≲0.23 mA/pin (≲0.46 mA total), below any plausible latch-up damage threshold, so this is **unlikely to destroy the Pi**, but it is a continuous out-of-spec stress in the *normal* operating state of an appliance whose inputs are meant to be permanently connected — and the injected charge backfeeds the unpowered 3.3 V domain, which is a documented cause of erratic power-up behaviour on Pi-class boards. Every other Pi-facing net was checked: HOST_ABSENT, both fan tachs and the I²C lines use Pi-domain pull-ups (R23/R27/R29 to PI_3V3) and are inert when the rail is down — the defect is confined to exactly these two inputs, as the authors suspected.

**Do not connect a Pi as designed.** The documented hold (bring-up step 3 in BMC-BOARD.md) is correct but insufficient as an end state — "qualify isolation" can measure the backfeed but cannot make the circuit in-spec, because the topology itself guarantees rail violation. Recommended fixes for rev A.1 (any one suffices):
1. Raise the divider impedance ~10× (470 kΩ/100 kΩ) and keep the 1 kΩ — cuts injection to ~20 µA (still technically out of spec, but benign in practice; also worsens noise immunity and the VIH margin problem F-5);
2. Buffer with a gate/comparator powered from PI_3V3 (e.g. a single LVC channel or an open-drain comparator with PI_3V3 pull-up) — clean, and the LM75/INA219 already show the board has a 3V3 domain independent of the Pi if inverted logic is acceptable;
3. Clamp the sense node with a low-leakage 2.7–3.0 V zener/TVS or a diode to PI_3V3 — simple, though the zener knee softens the threshold;
4. Switch the sensing to the *switched* side of the power path (after the ideal diodes/bus) so presence follows the powered state of the box — changes semantics (no longer detects a plugged-but-unloaded source), so it must be a conscious product decision.

---

## 5. Power architecture review

| Item | Result | Evidence |
| --- | --- | --- |
| LM74700-Q1 pin numbering (1 VCAP, 2 GND, 3 EN, 4 CATHODE, 5 GATE, 6 ANODE) | **Correct** — matches TI datasheet DBV top view exactly | design.json U2/U5 pins vs TI SNOSD17 §5; the README/datasheet cross-check passes |
| Ideal-diode MOSFET orientation | **Correct**: source pins 1-3 toward input (ANODE side), drain pins 5-8 toward bus (CATHODE side); gate on pin 4 | design.json Q1/Q2; TI datasheet pin text ("CATHODE → drain of MOSFET", "ANODE → source") and DMN3030LSS SO-8 pinout (1-3 S, 4 G, 5-8 D) both verified |
| VCAP capacitor | Correct topology (100 nF VCAP→ANODE), meets ≥ 10×CISS rule | design.json C2/C3 |
| **Input capacitance at ANODE (CIN ≥ 22 nF to GND)** | **MISSING on both channels — finding F-2** | no capacitor connects AUX_IN or POE_IN to GND anywhere in the manifest; TI lists "External capacitance ANODE 22 nF" in Recommended Operating Conditions |
| Output capacitance | Adequate in practice (C1 100 µF on BUS12; datasheet wants ≥ 100 nF at cathode side) | design.json C1 |
| INA219 pinout/wiring | **Correct** — SOIC pinout verified (1 A1, 2 A0, 3 SDA, 4 SCL, 5 VS, 6 GND, 7 IN−, 8 IN+); IN+ upstream of shunt, IN− downstream — positive power flow reads positive | design.json U6 vs TI SBOS448 §6 |
| INA219 address 0x40 (A0=A1=GND), LM75B 0x48 | Correct, no I²C conflicts | design.json U6/U7 |
| AP2112K-3.3 pinout & usage | Correct (1 VIN, 2 GND, 3 EN tied high, 4 NC, 5 VOUT); 1 µF in/out caps present | design.json U8/C6/C7 vs Diodes DS39724 |
| Pololu D36V50F5 usage | Correct: enabled by default (module 100 kΩ pull-up to VIN) so open EN is fine; VRP/PG open acceptable; pin order 1/2 VOUT, 3-6 GND, 7/8 VIN, 9/10 VRP, 11 EN, 12 PG consistent with Pololu documentation | design.json U1, pololu.com/product/4091 |
| Load feasibility | 5 V rail planned 2.27 A vs module ~5.5 A max; bus 14.1/30.1 W vs F1 5 A; F2 3 A on switch branch — all plausible; appliance-level checks.json independently passes the J1 pins 2/4 feed at "1.7 A of 2.0 A" | appliance `reports/checks.json:2439-2465` |
| Handover ("pulling either source does not reset the box") | Sound in principle for ideal-diode OR-ing, but **never tested on hardware** — the board doesn't exist yet. `POWER-AND-NETWORK.md` states it as fact; the Dec 16 review already flags this. Treat as design objective until measured (bring-up step 2 exists for this) | docs cross-read |
| TVS selection SMBJ15A | Standoff 15 V vs max input 14 V — correct in the normal range; breakdown 16.7–18.5 V. **But** clamp voltage 24.4 V at peak surge leaves thin margin to downstream ratings (DMN3030LSS 30 V, INA219 26 V abs max) — and see F-6 for the continuous-fault weakness | Littelfuse SMBJ datasheet |
| Fuse placement | F1 protects the combined bus downstream of the OR-ing; the ideal-diode branches themselves are unfused — a branch fault relies on the source's own current limiting. Acceptable for the power levels, worth recording | design review |

---

## 6. GPIO allocation — verified complete and consistent

All 24 functional J1 assignments were extracted from the board's pad net table (`kvm16-bmc.kicad_pcb` lines 805-1234) and compared against the Pi 4B header pinout, `BMC-BOARD.md` §GPIO map, `usb-16in/docs/WIRING.md` §J18, and the appliance-level machine checks (`reports/checks.json` gpio group — all `ok: true`). **Every assignment matches, zero discrepancies.** Key rows: BCM4/pin7 = POE_PRESENT, BCM27/pin13 = AUX_PRESENT, BCM22/pin15 = P_HOST_ABSENT, BCM23/pin16 = P_S2, BCM24/pin18 = P_S3, BCM5/6 pins 29/31 = P_S0/P_S1, BCM16/18/19/26 pins 36/12/35/37 = P_EN_B1–B4, BCM20/21 pins 38/40 = P_EN_OUT/P_USB_REQ, BCM12/13 pins 32/33 = fan PWM, BCM25/8 pins 22/24 = fan tachs, BCM7 pin 26 = LED_ACT, BCM14/15 pins 8/10 = UART, BCM2/3 pins 3/5 = I²C. The Dec 16 review's BCM22/23/27 statement is confirmed. Reserved pins are consistent across all docs: BCM17 (power button), BCM0/1 (HAT ID), BCM9/10/11 (SPI spare) are all unconnected on the carrier.

**Boot-state safety — verified correct in design:** all six interlock-critical enables/requests sit on BCM16/18/19/20/21/26 — all in the 9–27 range that boots pulled-down — and each buffer input additionally has a 100 kΩ pull-down (R12–R22). With the Pi off, absent, or booting, every enable and USB_REQUEST is defined low → VGA and USB stay disconnected. U4's five unused inputs are grounded; both /OE pins tied low.

**Two marginal boot-pin interactions (finding F-7):** BCM5/6/7 are in the 0–8 range that boots pulled-*up*. The Pi's ~50 kΩ internal pull-up against the carrier's 100 kΩ pull-down yields ≈2.2 V at the buffer input — inside the LVC244's indeterminate-to-high region (VIH min 2.0 V). For S0/S1 this is harmless (address bits are don't-care while enables are low). For LED_ACT (BCM7) it means the ACT LED may light during boot — cosmetic only.

**Software-config conflict check (review follow-up):** `config/gpio_pinout.conf` in the software tree still carries the commented examples `#CMOS_CLEAR_PIN=22`, `#POWER_LED_PIN=23`, `#RESET_PIN=27` — all commented out today, confirming the review's statement. The conflict risk is unchanged: if any are ever enabled on this carrier they collide with HOST_ABSENT/S2/AUX_PRESENT. The review's recommended startup rejection is still unimplemented advice, not hardware.

---

## 7. Connector/harness pinout consistency

| Link | Carrier side | Peripheral side | Verdict |
| --- | --- | --- | --- |
| USB control | J8: 1 GND, 2 S0, 3 S1, 4 S2, 5 S3, 6 USB_REQ, 7 HOST_ABSENT, 8 PI_3V3, 9 GND | selector J18: identical order (`usb-16in/docs/WIRING.md:29-36`) — "wire carrier J8 straight through to selector J18, pins 1–9" | **Consistent** (also machine-checked in appliance `reports/checks.json:2481-2535`, all ok) |
| USB power | J9: 1 5V, 2 GND | selector J19: same order (WIRING.md §Board power) | **Consistent** |
| VGA control ×5 | J71–J75: 1 GND, 2 SEL_A, 3 SEL_B, 4 ENABLE, 5 GND; B1–B4 get S0/S1/EN_Bn, M1 gets S2/S3/EN_OUT | module J7 in `vga-16in/control-power-wiring.csv`: identical land order and signal assignment | **Consistent** |
| VGA power ×5 | J61–J65: 1 5V, 2 GND | module J6: same | **Consistent** |
| Fan headers | J10/J11: 1 GND, 2 +12V, 3 tach, 4 PWM | Intel 4-wire spec order | **Consistent** |
| Pi ribbon | J1 pinout verified pin-by-pin (§6) | Pi 4B 40-pin | **Consistent** |
| Front LEDs J13 / UART J14 / I²C J12 | match BMC-BOARD.md table | — | **Consistent** |

No mismatches found anywhere in the harness design.

---

## 8. BOM / footprint / process sanity

- Purchasing list internally consistent: design refdes groups match `purchasing.csv` exactly (13× 100K, 5× 10K, 5× 1K, 2× 47K etc. — counts verified against the manifest). Variants correct: F2/J4 are the only 2U-only parts (`variant: "2U"` in the manifest, qty 0 in the 1U column).
- Footprint↔part pairing all plausible and correct on paper: DW=SOIC-20W for SN74LVC244ADWR; SOIC-8 for INA219AID/LM75BD/DMN3030LSS; SOT-23-6 DBV for LM74700; SOT-25 for AP2112K; SMB for SMBJ15A; 2512 for the shunt; KK254/Molex 22-27-20x1 series correct for the friction locks; Phoenix 1715721 = MKDS 1,5/2-5,08; Molex 47053-1000 fan header; Würth 61204021621 box header.
- **All Mouser prices/PNs are marked "check"** — the BOM is not orderable without a verification pass (the README says this itself).
- Physical-fit items remain open exactly as documented: print-check of THT footprints (especially the Pololu module's unusual two-column grid and the Molex 47053), 1.6 mm thickness unconfirmed.
- Trivial doc defects in purchasing.csv: rivet line value says "0.6 ID / 0.8 OD" while the note says "0.9 mm drill / 1.4 mm land"; the note references `reports/shop-checks.json` but the actual file is `reports/shop-check.txt`.
- **Process enforcement gap (finding F-1):** the committed `kvm16-bmc.kicad_pro` does **not** contain the shop rules. Its Default net class is clearance 0.2 mm / track 0.2 mm / via 0.6×0.3 mm, and its board rules are KiCad defaults (min_clearance 0.0, min_track_width 0.0) — versus the shop's required 0.30/0.30 mm and the rivet padstack 1.4/0.9 mm. The file also differs structurally from what `tools/make_board.py:write_project()` emits (which *does* specify min_clearance .3, via 1.4/0.9, class width/clearance 0.3) — i.e., the committed project file is not the generator's output (most likely rewritten by a KiCad GUI session with defaults). Additionally the board file's own `(setup)` section embeds no rules at all. Net effect: interactive or CLI DRC on the committed project would **pass** copper that violates the shop process. `check_shop.py` catches track width, via padstack, layer and rivet-count violations but **not copper clearance** — so the combined safety net has a hole exactly where routing is about to begin.
- Width-plan inconsistency (finding-level note): `design.json` declares a single POWER netclass of width 1.5 mm; `BMC-BOARD.md` and `route.py` specify per-net widths (12 V nets 2.0 mm, 5 V 1.2 mm, GND 0.8 mm); the committed `.kicad_pro` carries no power classes at all. The router-facing `route.py` is the only place the real widths are correctly encoded.
- Custom DRC rule `(rule "one_spoke_ok" (constraint min_resolved_spokes 1))` in `kvm16-bmc.kicad_dru` has no scope selector — it applies board-wide, not just to the SOT-23 middle pins the comment justifies. Low impact at these current levels (even one 0.5 mm spoke is ~0.4 mΩ), but it weakens thermal-relief checking everywhere.

---

## 9. Additional circuit review notes

1. **Fan PWM inversion is inherent and undocumented in software-facing terms:** the single 2N7002 open-drain stage inverts the duty cycle (Pi duty D → fan duty 1−D); software must invert. Boot default is gate-low → fan full speed, which is the correct fail-safe. 2N7002 at Vgs=3.3 V is not fully enhanced but is more than adequate against the fan's internal pull-up current.
2. **Input-sense logic threshold margin (finding F-5):** the divider outputs only 1.89 V at the minimum 10.8 V input. BCM2711 input high threshold is not officially specified; worst-case CMOS assumptions (up to ~0.65×VDD ≈ 2.1 V for strict interpretations) would make presence detection unreliable at the low end of the input range. Combined with F-4's fix, the divider ratio should be revisited.
3. **TVS-centric protection weaknesses (finding F-6):** there is no fuse upstream of the TVS/ideal-diode branches. A reverse-polarity or grossly overvoltage adapter drives the SMBJ15A into continuous conduction — it is a transient suppressor, not a continuous clamp — and the adapter's own limiter is the only protection. Reverse polarity does not reach the bus (the LM74700 correctly stays off, rated −60 V), so damage is confined to the TVS itself.
4. **Harness-facing buffer outputs have no series resistors or ESD hardening** — acceptable for a rev-A prototype on short internal harnesses; reconsider for rev B.
5. The I²C bus depends on the Pi's on-board 1.8 kΩ pull-ups (none on the carrier) — harmless in all power states because the carrier slaves never drive the bus unprompted; noted as a design dependency for the future J12 expander.
6. ERC hygiene by construction: exactly the 4 nets needing power flags have them (AUX_IN, BUS12, GND, POE_IN); no power_out/power_out conflicts exist anywhere in the manifest; all 17 NC pins are explicitly no-connected. Consistent with the checked-in clean ERC, which remains **[UNVERIFIED — needs kicad-cli]** for the Dec 9 schematic.

---

## 10. Checks run — complete list with results

| # | Check | Command / method | Result |
| --- | --- | --- | --- |
| 1 | Copy tree to /s scratch | `cp -r …/pcb /s/hw-verify/carrier/src-copy` | **DENIED by sandbox** — analysis performed read-only on the source tree instead; nothing was modified |
| 2 | Fresh ERC | `wsl -d Ubuntu -- bash -lc "cd /mnt/s/hw-verify/carrier/src-copy && kicad-cli sch erc …"` | **DENIED — could not run**. Manual ERC-style audit performed instead (§9.6) |
| 3 | Fresh DRC + parity | `kicad-cli pcb drc --all-track-errors --schematic-parity …` | **DENIED — could not run**. Full forensic parse of board + checked-in report instead (§2, §3) |
| 4 | `tools/check_shop.py` | requires pcbnew (WSL) | **DENIED — could not run**. Its premises verified by construction: 135 THT lands counted from the manifest match `reports/shop-check.txt` exactly; 0 vias confirmed by direct grep |
| 5 | Unconnected count | count `"type": "unconnected_items"` in `reports/drc.json` | **147 errors** confirmed; independently reproduced as exactly Σ(P−1) for zero-copper routing |
| 6 | Isolated copper | report tail read | 1 warning — entire F.Cu GND pour floats (expected pre-routing; needs rivets) |
| 7 | Report provenance | UUID cross-match report↔board | Proven same-generation artifacts — report is accurate for committed board |
| 8 | Parity | statistical + spot pin-level cross-check (§3) | Consistent — 310/297/17/77/81 all reconcile exactly; formal re-run still required |
| 9 | Datasheet verification | TI/diodes/Pololu/Littelfuse datasheets via web | LM74700 pinout+FET orientation correct; INA219 correct; AP2112 correct; DMN3030LSS correct; SMBJ15A margins assessed; **LM74700 CIN missing** |
| 10 | GPIO/harness consistency | pcb pad table vs docs vs appliance checks.json | 24/24 assignments consistent; harness pinouts all consistent |
| 11 | Input-sense analysis | circuit extraction + fault-state analysis (§4) | Concern confirmed real — verdict: do not connect Pi as designed |
| 12 | R4/R7 resistor values in schematic | read symbol properties | R2/R5 47K, R3/R6 10K, R4/R7 1K — as documented |

**Commands the parent should run when a permitted shell is available** (WSL, from a copied tree):

```
cp -r /c/Users/alans/Downloads/IE421FA26/hardware/kvm16/appliance/pcb /s/hw-verify/carrier/src-copy
wsl -d Ubuntu -- bash -lc "cd /mnt/s/hw-verify/carrier/src-copy && kicad-cli sch erc --severity-all --exit-code-violations --format json -o erc-fresh.json kvm16-bmc.kicad_sch"
wsl -d Ubuntu -- bash -lc "cd /mnt/s/hw-verify/carrier/src-copy && kicad-cli pcb drc --all-track-errors --schematic-parity --severity-all --exit-code-violations --format json -o drc-fresh.json kvm16-bmc.kicad_pcb"
wsl -d Ubuntu -- bash -lc "cd /mnt/s/hw-verify/carrier/src-copy && python3 tools/check_shop.py"
```

Expectation based on this analysis: ERC 0 violations; DRC exactly 147 unconnected + 1 isolated-copper warning + clean parity. Any deviation indicates the schematic/board diverged in the Dec 9 regeneration in a way invisible to structural analysis.

---

## 11. Findings — severity ranked

### CRITICAL

- **F-1 (CRITICAL) — The board has zero routing: fabrication as committed yields a non-functional assembly.** 147 unconnected connections spanning all 54 non-GND nets — including the complete power input path. The state is honestly documented ("placed but not routed"), and the autorouter trials documented in the README show the 50-rivet budget cannot be met with the current placement/topology (best trial 16 unrouted / ~90–129 rivets); the planned remedy (re-assign Pi GPIOs and buffer channels for a planar Pi→buffer→harness order, re-place buffers, route GND as a B.Cu plane) is a redesign step, not a finishing step. Evidence: §2.
- **F-2 (CRITICAL) — Input-sense circuit violates Pi input ratings in the appliance's normal operating state.** R4/R7 networks drive BCM27/BCM4 whenever an input source is live, including with the Pi rail down (halted, booting, or powered-off-but-connected), at up to ≈0.23 mA/pin injection into the ESD clamps and continuous backfeed of the unpowered 3.3 V domain. Not a likely killer, but permanently out of spec by topology, not just by missing measurement. Fix before any Pi is connected; options in §4.3. Evidence: §4; `docs/BMC-BOARD.md:35`; `pcb/README.md:64`.

### MAJOR

- **F-3 (MAJOR) — The committed project file does not enforce the shop process, and diverges from the generator.** `kvm16-bmc.kicad_pro` carries KiCad-default constraints (class clearance 0.2 mm, min track 0.0, via 0.6/0.3) instead of the shop's 0.30/0.30 mm and rivet 1.4/0.9 padstack that `write_project()` would emit; the pcb `(setup)` embeds nothing. DRC — the main pre-fab gate — would pass out-of-process copper, and `check_shop.py` cannot catch clearance violations. Regenerate/restore the project file and re-check the pipeline ordering before routing starts. Evidence: §8 bullet 7; `kvm16-bmc.kicad_pro:118-137, 236-256` vs `tools/make_board.py:213-224`.
- **F-4 (MAJOR) — Missing input capacitance at both LM74700 ANODE pins.** TI lists ≥22 nF at ANODE as a Recommended Operating Condition (decoupling for the internal regulator/charge pump; TI E2E confirmation); the design has no AUX_IN/POE_IN capacitance to GND at all — only downstream bulk C1. Add e.g. 100 nF/50 V ceramic per input near each U2/U5. Evidence: §5 table; TI SNOSD17 §6.3, §10.1.1.2.3.

### MINOR

- **F-5 (MINOR) — Presence-detection threshold margin at low input voltage.** Divider gives 1.89 V at 10.8 V input vs unspecified-but-worst-case CMOS VIH up to ~2.0–2.1 V; detection may be marginal exactly where the aux adapter is weakest. Rebalance when fixing F-2.
- **F-6 (MINOR) — Protection robustness gaps:** no fuse upstream of the TVS branches (continuous reverse/overvoltage input destroys the TVS); surge clamp 24.4 V leaves thin margin to DMN3030LSS (30 V) and INA219 inputs (26 V abs max).
- **F-7 (MINOR) — Boot-pull interaction on BCM5/6/7:** internal pull-ups vs the 100 kΩ pull-downs produce ≈2.2 V at buffer inputs during boot — benign for address lines, cosmetic LED_ACT glitch; keep in mind if buffers are re-assigned per the routing plan.
- **F-8 (MINOR) — `one_spoke_ok` DRC rule applies board-wide** (no selector), weakening starved-thermal checking beyond its SOT-23 justification.

### NOTE

- **F-9** — Schematic regenerated Dec 9 after the checked-in ERC/DRC; parity shown intact structurally, but re-run both formally before fabrication (commands §10).
- **F-10** — Net-width intent inconsistent across sources: design.json POWER class 1.5 mm vs docs/route.py 2.0/1.2/0.8 mm vs no classes in the committed project.
- **F-11** — Fan PWM duty is inverted by the open-drain stage; software must compensate (boot default full-speed is correct).
- **F-12** — purchasing.csv: rivet description inconsistent (0.6/0.8 vs 0.9/1.4), wrong report filename (`shop-checks.json`), every Mouser PN/price marked "check".
- **F-13** — No series/ESD hardening on harness-facing LVC244 outputs — acceptable for rev A, revisit for rev B.
- **F-14** — Carried physical-verification open items (unchanged, correctly documented): THT footprint print-check (Pololu grid, 47053, fuse pitch), 1.6 mm thickness confirmation.
- **F-15** — Software-side GPIO conflict risk (commented BCM22/23/27 examples in gpio_pinout.conf) remains a deployment hazard; review's startup-rejection advice unimplemented.
- **F-16** — Uninterrupted source handover remains an unverified claim in POWER-AND-NETWORK.md until bring-up step 2 is executed on hardware.

### Positive results (verified correct)

LM74700 pinout + FET orientation + VCAP topology; INA219/AP2112/LM75/DMN3030LSS pinouts; Pololu pin usage; all 24 J1 GPIO assignments; all harness pinouts (J8/J18, J9/J19, J6x, J7x, fans); boot interlock design (enables on pull-down pins + 100k + module-side pull-downs); unused buffer inputs grounded; power-domain hygiene everywhere except the two sense inputs; ERC power-flag placement; parity structure; report provenance; shop land count (135); mounting holes per doc.

---

*Report written to the session worktree because the sandbox denied writes to `S:\hw-verify`. Copy verbatim to `/s/hw-verify/carrier/VERIFICATION-RESULTS.md`.*
