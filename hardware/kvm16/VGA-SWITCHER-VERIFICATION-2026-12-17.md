# Independent verification results — kvm16 16-input VGA switcher tree

**Verdict:** static independent review **passes the VGA tree's ideal connectivity, selection-table, wiring-schedule, arithmetic and break-before-make logic with important qualifications**. I found no confirmed critical VGA miswire, wrong channel mapping, unintended server pin-9 tie, regulator-output join or arithmetic error. However, this is **not** a fabrication release and not a complete KVM integration release. There are major USB-integration/documentation contradictions, an explicitly unmet USB controller-failure disconnect requirement, missing software/descriptor integration, and important limits in what the passing checkers actually prove.

**Execution limitation:** this audit could not execute Python, KiCad, git, PowerShell, `certutil` or `sha256sum` in the background-agent sandbox. Therefore the documented generators/verifiers were **not rerun**, and the module SHA-256 values were **not independently recomputed**. All conclusions about pass/fail execution are static analyses of the checker logic and the checked-in reports, plus internal consistency evidence. This limitation is material and is separated from product defects below.

## 1. Scope, source identity and provenance

### Requested source was unavailable

The requested evidence root `/s/kvm-wt/nvme-bracket` does not exist. `/s/hw-verify` also does not exist and could not be created from this background agent. Consequently the mandated copy/read-only method could not be followed literally.

The audited proxy was:

`C:/Users/alans/Downloads/IE421FA26/hardware/kvm16/vga-16in`

with its reorganized module at:

`C:/Users/alans/Downloads/IE421FA26/hardware/vga-switcher/4in-no-esd`

This is the layout matching the current system references (`../../vga-switcher/4in-no-esd`). The containing checkout is on `refs/heads/hardware` at commit `5398d49ab680ef132d000f6ddae5f02b606b94dd` (`.git/HEAD`, `.git/refs/heads/hardware`). I could not run `git status`, so I cannot certify that the working tree is clean or that it exactly represents that commit. No `nvme-bracket` ref/worktree exists in the visible repository metadata.

Several older flat-layout copies exist under `S:/claude-wt/*/hardware/vga-switcher-16in` and `S:/kvm-wt/console-snapshots/hardware/vga-switcher-16in`; they still use `../vga-switcher-4in-no-esd` and are not the reorganized target layout.

### Prior corroborating, but not independent, evidence

`hardware/KVM-HARDWARE-REVIEW-2026-12-16.md` line 40 says a prior reviewer ran the VGA verifier and observed 32 states, 224 signal cases, 256 transitions and six detected faults. That is useful corroboration but was **not** treated as a substitute for independent execution in this audit.

## 2. Reproduction/execution attempt record

The documented VGA flow is now only three commands (`README.md` lines 52–58):

```text
python tools/build_system.py
python tools/verify_system.py
python tools/render_system.py
```

All three referenced scripts exist. No missing-script defect was found in the current reorganized tree.

Nevertheless, none could be run here. Even `python --version` was denied by sandbox policy. Read-only hash commands were also denied, including `sha256sum`, PowerShell `Get-FileHash`, and `certutil -hashfile`. Directory creation/write operations on `S:` were denied. As a result:

- no fresh `system.json`, CSVs, SVGs or `reports/system-checks.json` were generated;
- no fresh verifier exit status was captured;
- no independent SHA-256 recomputation was performed;
- the report therefore distinguishes **statically verified logic** from **reported checker execution**.

## 3. Severity-ranked findings

## CRITICAL

### None confirmed

No critical defect was confirmed in the VGA selection/wiring model. In particular, the lack of independent hash recomputation is a verification limitation, not evidence of a hash mismatch.

## MAJOR

### M1 — USB implementation status is internally contradictory and several generated artifacts are stale

The actual USB selector prototype exists and is substantial. `docs/USB-INTEGRATION.md` line 3 correctly says it has a schematic, preliminary placement and ideal circuit checks; line 23 identifies fifteen TC7USB40FT switches with four devices in the selected path. `../../usb-16in/README.md` lines 5–15 describe the prototype circuit, and its `design.json`, schematic, placement, BOM and circuit report exist.

Despite that, the VGA package still says the selector has not been designed or implemented in multiple places:

- `README.md` line 5: “USB switching hardware is not yet implemented.”
- `README.md` line 22: “a separate USB selector still to be designed.”
- `system.json` lines 94–105: `implementation_status` says “NOT IMPLEMENTED: USB selector schematic, PCB, power isolation and controller pending.”
- `usb-provisional-allowances.csv` lines 5–7: USB selector subsystem, Pi device-side interface and mounting/cabling all remain `NOT DESIGNED`.
- `tools/render_system.py` lines 25, 81 and 111 still generate “not yet designed” statements; the same text is present in `preview/system-overview.svg` line 5, `preview/rear-panel-2u.svg` line 319 and `preview/rear-panel-concept.svg` line 353.

This is not merely wording drift. `system.json` and the SVGs are generated artifacts consumed as the system model and visual integration documentation. A user reading the BOM/mechanical package could reasonably omit or re-plan an already existing prototype. Meanwhile `docs/ASSEMBLY.md` line 3 and `docs/USB-INTEGRATION.md` line 3 have been partially updated, proving the document set is internally inconsistent rather than simply old.

**Required correction:** update the generator source (`tools/build_system.py` lines 35–38), README, allowances CSV and renderer text, then regenerate `system.json` and previews. The correct status is approximately: **circuit prototype / preliminary placement / unrouted and unqualified / software integration incomplete** — not “not designed,” but also not production hardware.

### M2 — The USB selector does not satisfy the stated controller-failure default-disconnect requirement

`docs/USB-INTEGRATION.md` line 20 requires the USB selector to default disconnected “at power-up, on invalid selection and on controller failure.”

The actual selector documentation explicitly says this is not true for a frozen controller: `usb-16in/README.md` line 17 states there is no independent watchdog and that a controller frozen with `REQUEST` high can leave the currently selected powered host connected. `docs/QUALIFICATION.md` line 17 repeats the absence of a watchdog.

Power-up default disconnect and invalid-input rejection are much better handled: each switch's active-low enable is pulled high, the control plan rejects invalid channels, and host absence disconnects. But the explicit controller-failure requirement remains unmet. The failure does not appear to join two hosts; it can, however, leave keyboard/mouse/virtual-media attachment alive when the controlling application is no longer sane, contrary to the stated fail-closed requirement.

**Required correction:** either add/validate an independent watchdog or hardware timeout that forces disconnect on loss of controller activity, or explicitly downgrade the requirement and document the accepted risk. Until then the USB selector cannot be represented as meeting the integration requirements.

### M3 — Coordinated software control is not implemented, and the existing gadget descriptor contradicts the selector power model

The combined USB/VGA `control_sequence.py` is explicitly a pure plan with no GPIO/configfs side effects (`usb-16in/tools/control_sequence.py` lines 1–5). The USB wiring document says application integration and host-loss monitoring still need implementation (`usb-16in/docs/WIRING.md` line 44), and the VGA assembly document says the standalone VGA control plan is not wired into the KVM application (`docs/ASSEMBLY.md` line 36). A search of the current `group_07_project-main` software tree found no references to `USB_REQUEST`, `EN_B1`, `EN_OUT` or `control_sequence`. The prior hardware review reaches the same conclusion at `hardware/KVM-HARDWARE-REVIEW-2026-12-16.md` line 35.

There is also a direct descriptor mismatch. The USB selector requires a self-powered gadget configuration: `usb-16in/docs/WIRING.md` line 44 specifies `bmAttributes=0xC0` and `MaxPower=2` mA. The existing application script still writes 250 mA and bus-powered plus remote wake:

- `group_07_project-main/scripts/usb_gadget.sh` line 64: `echo 250 > configs/c.1/MaxPower`
- line 66: `echo 0xa0 > configs/c.1/bmAttributes`

The pure control plan does correctly block switching while media is attached (`usb-16in/tools/control_sequence.py` lines 8–12) and sequences disconnect before address changes (lines 13–27). But until an exclusive executor implements it and the deployed descriptors are corrected, virtual-media safety and USB power behavior are not actually enforced in the running appliance.

**Required correction:** implement one exclusive selector owner/service; wire the BCM map from the carrier; unbind/rebind the gadget around transitions; enforce media ejection and host presence; and add a separate KVM16 gadget profile using `0xC0`/`MaxPower=2` while preserving existing single-host profiles.

### M4 — The VGA verifier does not validate the artifacts humans assemble from, and build-then-verify can mask stale checked-in outputs

`verify_system.py` reads only `system.json` and module-side validation/copper reports (line 121 and following). It builds an ideal graph from the machine model, checks connectivity and transitions, then writes `reports/system-checks.json`. It never re-reads or validates:

- `harness-wiring.csv`
- `control-power-wiring.csv`
- `selection-table.csv`
- `system-bom.csv`
- `tools/control_sequence.py`
- generated SVGs or text claims in them

Those artifacts are written by `build_system.py` (notably lines 72–81) but are not independently parsed back. Consequently, a hand edit or generation regression in a CSV/BOM/control artifact can coexist with a perfect `PASS` in `system-checks.json`.

The documented flow compounds this by running `build_system.py` immediately before `verify_system.py`. The build rewrites `system.json` and re-pins module hashes from whatever files are currently present (`build_system.py` lines 28–29), then the verifier checks that fresh model. This proves internal consistency of a regenerated model, not necessarily correctness or freshness of the checked-in artifacts a user downloaded. The module validation-run binding remains useful, but the flow is not an artifact audit.

The injected faults are also mutations of the in-memory machine model (`verify_system.py` lines 122–130), not mutations of the CSV schedules or executable control sequence. They demonstrate graph sensitivity, not end-to-end detection of documentation/assembly-artifact corruption.

**Required correction:** add an artifact verifier that parses the CSVs and control sequence and compares them pin-by-pin/state-by-state with `system.json`, the module truth table and the transition contract. Also provide a check-only mode that verifies checked-in artifacts before any regeneration, or a reproducibility test that hashes artifacts before and after build.

## MINOR

### m1 — The module hash/validation binding is useful but incomplete

The system verifier does compare the current module board/design/circuit/DRC/ERC hashes with `validation-run.json` (`verify_system.py` lines 136–146). This is the real staleness guard. However:

- `validation-run.json` records schematic and project hashes at lines 13–14, but `verify_system.py` does not compare those two hashes.
- `verify_system.py` reads `copper-audit.json` and checks its embedded board hash, but does not explicitly require the audit's own `result` to be `PASS` or require empty `dangling_endpoints`, `split_nets` and `incomplete_vias` (`copper-audit.json` lines 2, 15–18).
- `validation-run.json` does not pin a hash of the copper-audit report itself.

Current evidence does **not** show a mismatch: board hash `52ce189a…131b` and design hash `8892335b…94b3` agree across `system.json`, `reports/system-checks.json`, `validation-run.json`, `copper-audit.json` and `shop-checks.json`. File times are also consistent with validation: the module board and native reports are dated 2026-11-05 03:12 locally, matching `validation-run.json` UTC 2026-11-05T09:12:56+00:00, while the schematic/design/project inputs are older. This is corroborating metadata only, not a substitute for a SHA-256 recompute.

### m2 — Negative-control coverage is meaningful but not comprehensive

The six present negative controls are logically valid within the ideal model:

- `swapped_banks` changes the channel reachability and should fail;
- `joined_ddc` joins otherwise module-prefixed input nets and should make unselected inputs reachable;
- `server_5v_connected` creates an otherwise absent power tie;
- `supply_ground_short` creates direct LOCAL_5V/CTRL_GND connectivity through the fixed power graph;
- `joined_3v3` and `joined_oe_n` join module-prefixed power/control nets and are caught by the fixed-power/nonmodule-net reachability logic at `verify_system.py` lines 86–90.

The checked-in report records all six detected (`reports/system-checks.json` lines 174–198). But important assembly errors are not exercised, including input-harness permutation/server-number swaps, selector-bit reversal, swapped bank enables, control-connector pin offset, coax core/shield reversal, wrong coax-shield pairing, omitted shell drain, omitted output pin 9, duplicate rows, wrong construction type and stale CSV text. Some would be caught by the existing graph if represented in `system.json`; several are invisible to an ideal pin-connectivity model.

### m3 — VGA control documentation still denies the physical BCM assignment that the appliance now defines

`README.md` line 42 says physical Pi pin assignments are deliberately not chosen. The appliance carrier now assigns them explicitly: `appliance/docs/BMC-BOARD.md` lines 56–61 assign S0/S1 to BCM5/6, S2/S3 to BCM23/24, enables to BCM16/18/19/26/20 and USB lines to BCM21/22. Line 92 even tells bring-up to run the VGA sequence with those BCM numbers.

This is less severe than the USB-status contradiction because the VGA subsystem can be documented independently of a host, but in the reorganized `kvm16` package it is misleading. It should say that standalone VGA hardware is host-agnostic while the kvm16 appliance uses the specified carrier map.

### m4 — No executable test ties the standalone VGA control artifact to the independently verified transition model

The verifier implements its own transition loop (`verify_system.py` lines 149–159). `tools/control_sequence.py` is a separate artifact users are expected to adapt. I manually found the two consistent, but no current VGA-side test imports `control_sequence.py` and proves every emitted sequence satisfies the verifier's break-before-make contract. The USB tree does have such a test (`usb-16in/tools/test_control_sequence.py`), making the VGA-side omission conspicuous.

## NOTES / non-defects

- `reports/system-checks.json` line 173 has been updated to say the USB selector has separate circuit/transition checks. The report scope is therefore more accurate than the stale README/system/SVG text.
- The appliance carrier's control-buffer architecture means the simple VGA-only GPIO loading calculation is not the whole appliance control network. This is not an error in the VGA-only review; the buffer outputs are much stronger than a bare GPIO. It should still be captured in the integrated power/control documentation.
- `hardware/KVM-HARDWARE-REVIEW-2026-12-16.md` already identifies the descriptor mismatch, missing executor and carrier prototype state. The present audit independently confirms those items and adds the artifact-verification/hash-binding details.

## 4. Independent VGA correctness audit — items that checked out

### 4.1 Module discovery and identity

The reorganized target resolves the module correctly. From `hardware/kvm16/vga-16in`, `../../vga-switcher/4in-no-esd` resolves to `hardware/vga-switcher/4in-no-esd`. `tools/build_system.py` line 12 uses `ROOT.parents[1]/'vga-switcher'/'4in-no-esd'`, and `system.json` lines 4–6 contain matching relative paths. This is correct for the reorganized tree.

The module manifest declares active-high enable and selection `1 + SEL_A + 2 * SEL_B` (`4in-no-esd/design.json` lines 17–23), matching the module README truth table lines 36–42.

### 4.2 Cascaded architecture and switch count

The module uses two cascaded TS3V340 elements in each selected signal path on each board. The system then cascades one input-bank board and M1, so the selected path crosses four switch elements. This agrees with `reports/system-checks.json` line 6 and `docs/ELECTRICAL-REVIEW.md` line 5. The use of five physical boards and 30 total switch packages is consistent.

### 4.3 Selection table and channel mapping

I independently re-derived the required mapping:

- zero-based index `i=n-1`;
- local input `i%4+1`;
- bank `1+floor(i/4)`;
- S0/S1 are low bits for the bank-local selection;
- S2/S3 are the next bits selecting B1/B2/B3/B4 at M1;
- exactly one `EN_Bn` plus `EN_OUT` is high.

Every row of `selection-table.csv` lines 2–17 matches this mapping and the module truth table. The harness topology maps B1→M1.J1, B2→M1.J2, B3→M1.J3 and B4→M1.J4, matching the same zero-based master selection. No bit reversal, bank reversal or off-by-one error was found.

### 4.4 Harness wiring and pin-9 isolation

The target `harness-wiring.csv` has 274 data rows plus its header:

- each `HIN01`…`HIN16` group has exactly 13 rows;
- each `HLINK1`…`HLINK4` group has exactly 13 rows;
- `HOUT` has exactly 14 rows;
- each carried pin 1,2,3,5,6,7,8,10,12,13,14,15,16 occurs exactly 21 times across the 21 harnesses;
- pin 9 occurs exactly once, on `HOUT` line 275;
- pins 4 and 11 do not occur as source pins anywhere.

The first-input rows (`harness-wiring.csv` lines 2–14), interlink rows (lines 210–261) and output rows (lines 262–275) implement the standard VGA identities: 1/2/3 RGB; 5/6/7/8/10 returns/ground; 12 SDA; 13 HS; 14 VS; 15 SCL; 16 shell/drain. RGB rows are coax cores and rows 6/7/8 are the corresponding coax shields. There are 21 harnesses × 3 RGB coax sections = 63 coax sections, matching `docs/ASSEMBLY.md` line 24 and `system-bom.csv` line 20.

Input pin 9 and internal-link pin 9 are correctly omitted. Only output pin 9 carries fused local 5 V. This agrees with `docs/ASSEMBLY.md` lines 21–24 and line 28.

### 4.5 Control and power distribution

`control-power-wiring.csv` contains exactly 25 control rows and 10 power rows. Each of the five modules receives:

- J7.1/J7.5 ground,
- J7.2 selector A,
- J7.3 selector B,
- J7.4 its active-high enable,
- J6.1 LOCAL_5V and J6.2 CTRL_GND.

B1–B4 receive S0/S1 and EN_Bn; M1 receives S2/S3 and EN_OUT. There is no J7.6, OE_N or 3V3 connection in the distribution schedule. This matches the module J7 pinout and the warnings not to join regulator outputs or internal OE_N nodes.

### 4.6 Break-before-make control sequence

`tools/control_sequence.py` lines 7–27 correctly:

- rejects booleans, non-integers and channels outside 1–16;
- encodes `n-1` into S0–S3;
- chooses bank `index//4`;
- drives `EN_OUT` low and all bank enables low;
- waits 1 ms;
- changes selectors only while disabled;
- waits 1 ms;
- enables only the selected bank;
- waits 1 ms;
- then enables `EN_OUT`.

This is valid break-before-make ordering for the ideal module model. It is not a GPIO executor and does not claim to be one.

### 4.7 Electrical arithmetic and stated limits

The cascaded lumped-loss examples in `docs/ELECTRICAL-REVIEW.md` line 9 are arithmetically correct:

- `150/(150+4×3)=0.9259`, about 92.6%, or 0.648 V from 0.700 V;
- `150/(150+4×6)=0.8621`, about 86.2%, or 0.603 V.

The control loading arithmetic is also correct:

- four parallel selector inputs per shared line: `4 × 3.3/101k ≈ 0.131 mA` (line 23);
- each enable input: `3.3/(4.7k+100) ≈ 0.688 mA` (line 25).

The document properly caveats these as DC/sensitivity examples, not bandwidth or worst-case analog qualification. It does not claim a 500 MHz cascaded rating, does not claim universal persistent EDID emulation, and requires bench tests before scaling. These caveats are appropriate.

### 4.8 BOM arithmetic

The system BOM arithmetic checks out:

- 6 TS3V340 + 6×100nF + 1 regulator + 2×1uF + 1×10uF + 1 PTC + 2×1k + 2×100k + 1×100R + 1×4.7k + 1×10k + 1 DMN2056U = 25 SMD parts per board;
- 25 × 5 = 125 fitted SMD devices;
- 49 rivets × 5 = 245;
- 16 input sockets + 1 output socket = 17 external sockets;
- 63 coax sections = 21 harnesses × 3 RGB links.

These agree with `system-bom.csv` lines 2–20 and `docs/ASSEMBLY.md` line 9. No multiplication error was found.

### 4.9 Mechanical arithmetic

The mechanical package is internally consistent:

- rotated board footprint: 145 mm wide × 135 mm deep;
- two columns plus one 10 mm gap: 2×145+10 = 300 mm;
- three rows plus two 10 mm gaps: 3×135+2×10 = 425 mm;
- side allowances: 300+2×15 = 330 mm;
- depth allowances: 425+50+25 = 500 mm.

These match `docs/MECHANICAL.md` line 7. The rear-panel socket centers x=14+24n end at 374 mm; with the stated 22 mm envelope half-width of 11 mm the last envelope ends at 385 mm, before the USB region beginning at 388 mm. The 24 mm pitch and 22 mm envelope indeed leave only 2 mm between envelopes. The height arithmetic 6+1.6+20=27.6 mm also matches line 21.

These are only internal-consistency checks. The documentation itself clearly states that connector/cable dimensions, enclosure selection, lips, rails, coax bend radius and actual fit remain unverified (`docs/MECHANICAL.md` lines 13–17, 21 and 25–29). No hidden contradiction was found in the arithmetic, but no mechanical release is implied.

## 5. Provisional USB allowances versus the actual USB design

| Allowance/requirement | Actual status |
| --- | --- |
| 16 shielded server USB leads | Consistent requirement. `usb-16in/docs/WIRING.md` lines 5–15 uses sixteen five-land host leads, shielded USB 2.0 cable and twisted D+/D−. Actual cable length/entry/restraint remain unresolved. |
| Rear cable entry and individual restraint | Still unresolved. Both VGA and USB documents agree a grommet alone is inadequate. |
| USB selector “NOT DESIGNED” | Stale. A prototype exists with fifteen TC7USB40FT switches and four devices per selected data path (`usb-16in/README.md` line 9; BOM line 22). It is unrouted/unqualified, not absent. |
| Host VBUS separation | The ideal circuit check explicitly constrains every host VBUS net to only its host lead and sensing resistor (`usb-16in/tools/check_circuit.py` lines 46–50) and the saved report passes 16 domains. This satisfies the isolation model at the schematic level, pending physical testing. |
| Default disconnected | Power-up/request-off behavior is modeled and pulled inactive, but controller-failure behavior fails the stated requirement because there is no watchdog (`usb-16in/README.md` line 17). |
| Media detach before switch | Present in the pure control plan (`usb-16in/tools/control_sequence.py` lines 8–12) and covered by its transition test, but not implemented in the running application. |
| Correct gadget power descriptors | Not deployed in the current software tree; the existing script remains bus-powered 250 mA (`usb_gadget.sh` lines 64–66) versus required self-powered 0xC0/2 mA. |
| Internal space | The VGA allowances still leave space TBD. The USB README gives a provisional 170 × 160 mm outline (`usb-16in/README.md` line 28), and the appliance README line 45 says the 590 mm depth is driven by that outline. The VGA package has not incorporated this into its own floor arithmetic; it correctly warns that USB is additional, but the allowance table is outdated and unquantified. |

## 6. What the existing VGA checker does prove — and what it does not

### It plausibly proves, within its ideal model

- selected input reaches output only when the correct bank and M1 are enabled;
- unselected inputs are not reachable through ideal disabled switches;
- the active path crosses four ideal switch elements;
- power nets do not reach signal endpoint nets;
- output pin 9 does not reach server input pin 9;
- all 16×16 logical transitions use the encoded disable/select/enable sequence;
- the six implemented injected model faults are detectable.

### It does not prove

- correctness of the actual CSVs after generation or editing;
- correctness of `control_sequence.py` as an executable artifact;
- analog bandwidth, impedance, reflections, EDID rise time, sync compatibility or hot-plug behavior;
- real GPIO timing, boot state or application locking;
- mechanical fit, cable bend radius, connector accessibility, strain relief or panel fabrication correctness;
- ESD immunity;
- correct USB descriptors or running software behavior;
- fresh module hashes in this audit, because independent recomputation was blocked.

## 7. Required completion steps when execution is available

Run these in a copy, not the evidence root:

```sh
mkdir -p /s/hw-verify/vga16sys/src-copy
cp -a /c/Users/alans/Downloads/IE421FA26/hardware/kvm16/vga-16in/. /s/hw-verify/vga16sys/src-copy/
cp -a /c/Users/alans/Downloads/IE421FA26/hardware/vga-switcher /s/hw-verify/vga16sys/vga-switcher
cd /s/hw-verify/vga16sys/src-copy

# Preserve/check pre-build artifact identity first.
sha256sum system.json harness-wiring.csv control-power-wiring.csv selection-table.csv system-bom.csv > ../artifact-sha-before.txt

python tools/build_system.py
python tools/verify_system.py
python tools/render_system.py

sha256sum system.json harness-wiring.csv control-power-wiring.csv selection-table.csv system-bom.csv > ../artifact-sha-after.txt
diff -u ../artifact-sha-before.txt ../artifact-sha-after.txt || true

# Independently recompute the module pins.
sha256sum ../../vga-switcher/4in-no-esd/vga4.kicad_pcb \
         ../../vga-switcher/4in-no-esd/design.json \
         ../../vga-switcher/4in-no-esd/vga4.kicad_sch \
         ../../vga-switcher/4in-no-esd/vga4.kicad_pro
```

Expected board/design hashes from the pinned reports are:

```text
52ce189a9a6fb53183d170477fe5ba7fd3cee803b658aa3d145860aa5eff131b  vga4.kicad_pcb
8892335bfb738ee52b0de86b1feb7191a31a808a3f848f4581f672670b7394b3  design.json
```

Any mismatch must be treated as a critical staleness/integrity finding until explained. Also verify whether the post-build artifact hashes are byte-identical to the pre-build checked-in artifacts; if not, the checked-in artifacts were stale or generation is nondeterministic.

## 8. Final assessment

The VGA modular design is unusually well documented about its limitations, and the core static engineering audited here is coherent: selection mapping, harness pinout, pin-9 isolation, control/power distribution, BOM arithmetic, electrical arithmetic, mechanical arithmetic and break-before-make logic all check out. I found no evidence that the checked-in VGA `PASS` is hiding a wrong-channel or direct power-short defect in the model.

The main risk is assurance scope and integration state, not the basic VGA wiring: generated documents still contradict the existing USB prototype, the USB fail-closed requirement is not fully met, the running software/descriptors are not integrated, and the VGA verifier does not audit several artifacts humans actually use. These should be corrected before treating the combined kvm16 appliance as an integrated hardware release.
