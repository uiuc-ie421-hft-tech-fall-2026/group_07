# Hardware and software fit review · 16 December 2026

Hardware branch 1fafca8 and the uncommitted S:/kvm-wt/nvme-bracket revision. Cross-checked the software checkout at .claude/worktrees/main. This report supersedes the earlier impression from the software branch that there was no USB selector design. The hardware branch has a prototype design and transition logic. Integration is still outstanding.

## X10DRU-XLL cooler clearance

**Both NH-D9DX i4 3U towers fit nominally. Retain the measurement hold.** The [Noctua data sheet](https://noctua.at/pub/media/blfa_files/infosheet/noctua_nh_d9dx_i4_3u_datasheet_en.pdf) and [specifications](https://www.noctua.at/en/products/nh-d9dx-i4-3u/specifications) match the modeled 95 × 95 × 110 mm single-fan envelope. The manufacturer specifies square and narrow LGA2011-3 support. Its generic RAM clearance statement covers square ILM, so use the actual X10 slot clearances.

[Try the installed-height calculator and top view](X10-cooler-fit.html). All four parameter combinations (Rev C.4 and C.5, metal and printed) give the same result. I loaded each params.py and compared against each saved checks.json. No geometry was edited or regenerated.

| Stack from outer bottom | mm |
|---|---:|
| Inside lid, 131.35 minus 0.79375 | 130.55625 |
| Inner floor | 0.79375 |
| Standoff + PCB + CPU contact surface above PCB | 8 + 2 + 8 |
| Cooler top including 110 mm cooler | 128.79375 |
| Free height | 1.76250 |
| Excess above project's 1.5 mm minimum | 0.26250 |

With the board on its final supports, compare the top of each installed cooler to the lowest lid surface directly above it. Relative to the **inner floor**, the maximum acceptable top is 128.2625 mm at nominal lid position. Equivalently, the CPU contact face must be at most 18.2625 mm above the inner floor for a 110 mm cooler. A 0.5 mm increase in the installed stack leaves 1.2625 mm. The rack body plus 1 mm fastener protrusion above and below already totals 133.35 mm. Avoid adding height or moving the motherboard alone. Check with the lid supported and fastened in its normal position.

- CPU1 on the right has 4.5 mm to the nearest DIMM bank and 12.5 mm to bridge 2. CPU2 on the left has 6.5 mm to the nearest bank and 16.65 mm to bridge 1. The generator's cooler_1 is CPU2 because the coordinate array lists CPU2 first. Socket and DIMM placement comes from a photo with about 3–4 mm uncertainty. Close M03, M04 and M13 before finalizing. Include the clips, cable routing and any actual lid bow. The modeled lower 25 mm is a simplified 44 mm square base.
- The front plane of the 266.7 mm full-height card envelopes sits 18.8 mm behind CPU2 and 7.8 mm behind CPU1 measured along chassis depth. These projections are conservative and do not imply both cards line up with both sockets. The saved C.5 NVMe-to-cooler separation is 117.851 mm.
- The C.4 measurement sheet has 21 HOLD entries and C.5 has 22. Both C.5 build reports say fabrication_release false. Check M02 before floor cutting because the actual motherboard hole table is empty. Check M09 and M22 with the actual riser and bracket. P09 has 1 mm nominal clearance to the card against a 0.8 mm goal and 1 mm to the riser against 0.5 mm. The NVMe worktree identifies an SSD 750 while the main plan infers a P3600/P3700 family from the PCI ID. Confirm the model string, low-profile bracket, orientation and perforation before using the thermal assumptions.
- C.5 nvme_airflow estimates 109–200 LFM at the card, versus a borrowed 300 LFM design reference. This reference is not a verified SSD 750 requirement. The area ratio passes the geometry check but does not establish cooling. Record inlet temperature, SSD temperature and throttle indicators with the case closed under a representative load. Confirm CPU temperatures with both sockets loaded too.

## KVM16 hardware findings

| Priority | Evidence | Decision |
|---|---|---|
| Hold | kvm16/appliance/pcb/reports/drc.json contains 147 unconnected items and one isolated copper violation. The shop report's zero rivets reflects an unrouted board. | Keep the carrier at prototype stage. Resolve the R4/R7 input-sense concern in pcb/README.md before Pi connection. Revisit connector order and buffer placement, then rerun routing, parity, ERC, DRC and shop checks. |
| Hold | kvm16/usb-16in/drc-placement.json records 425 unconnected items, 32 courtyard overlaps and 31 clearance violations. This is a saved placement report dated November 5. | Recheck against the latest board, resolve placement and qualify the routed differential paths, stackup and actual enumeration across all ports. |
| High | kvm16/usb-16in/docs/WIRING.md specifies self-powered 0xC0 and MaxPower 2. Main scripts/usb_gadget.sh:76–78 advertises 0xA0 and 250. | Add a separate KVM16 gadget profile and verify the observed descriptors. Preserve existing single-host profiles. |
| High | The carrier uses BCM22 for USB host absence, BCM23 for S2 and BCM27 for AUX presence. Main config/gpio_pinout.conf suggests those lines as optional CMOS, LED and reset examples. All three examples are commented out today. | Reject conflicting assignments for this carrier at startup. Do not assume the sample GPIO numbering applies to other boards. |
| High | The combined control_sequence.py is a plan only. Main has no matching USB_REQUEST or EN_B1 executor. The standalone VGA plan has no USB interlock. | Use one exclusive selector owner. Verify media detached, keys released, old channel disconnected, new identity and enumeration confirmed before permitting input. Reject stale frame and input events after every change. Make this a prerequisite for unattended switching. |
| Medium | The power guide claims uninterrupted source handover while the carrier README still requires sequencing verification. The 1U and 2U budgets use estimated loads. | Label handover as a design objective until verified under load. Check both source orders, loss of either source and startup, then log actual current and resets. |

## Tests performed

The USB transition test passed 256 old/new selections. The USB circuit checker passed 128 signal cases, 16 VBUS domains and seven injected wiring faults. The VGA verifier passed 32 selection states, 224 signal cases, 256 transitions and six injected faults. The enclosure checker caught all 29 injected faults. The two circuit report writers were suppressed to preserve the checked-in reports. The calculator passed nominal, reduced-clearance, interference and missing-input checks.

The review used repository data, recorded board reports and software simulations. It did not repeat KiCad DRC, regenerate STEP assemblies, measure physical components, test electrical isolation or qualify real video, USB or thermal behavior.
