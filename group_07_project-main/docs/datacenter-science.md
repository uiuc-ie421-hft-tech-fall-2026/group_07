# The science behind the management hub

This primer explains why the hub measures first, preserves source evidence, and
keeps risky recovery actions under operator control. It is a design rationale,
not a claim that the lab target has passed hardware acceptance. Sources are
listed in [references.md](references.md); evaluation rules are in
[eval-methodology.md](eval-methodology.md).

## Outage time is an operational measurement

An outage has several intervals: detection, diagnosis, approval, action, and
verification. A remote power button can shorten only the action interval if
the cause is already known. The hub therefore records a suggested first test,
the operator's choice, and a later observation. Its evaluation measures time
to recovery and whether the first test matched the injected fault. Uptime
Institute's 2024 survey reports that 54% of respondents said their most recent
significant, serious, or severe outage cost more than $100,000. That is a
survey of substantial outages, **not** a cost estimate for this lab or a
promise of savings from this hub [Uptime 2024].

## Heat is local, while many sensors are not

Server power becomes heat that must leave the chassis and room. Facility
airflow and equipment intake temperature matter: the U.S. Department of
Energy recommends measuring at equipment intake and controlling fan speed to
match actual load [DOE 2024]. A chassis inlet or CPU sensor does not measure
an individual DIMM. The hub displays a DIMM temperature only when the BMC
reports a named DIMM reading; its X9 test target currently reports no such
temperature. Fan advice uses observed temperatures and preserves the BMC's
safety authority. A thermal image would add spatial evidence, but a hotspot
cannot be assigned to a slot without a reviewed camera view and board map.

## Memory counters are evidence, not a replacement instruction

ECC can correct some errors and detect others. Linux EDAC exposes corrected
and uncorrected counts, but a controller may have no reliable DIMM label.
The Linux kernel documentation says a `dimm_label` must be matched to the
motherboard's physical silkscreen by platform-specific user-space knowledge
[Linux RAS]. Large field studies also show that real DRAM error patterns are
more complex than a single transient bit flip [DRAM study]. The rescue image
therefore stores the raw EDAC observation; a person reviews its target, time,
counter, and label before recording a memory finding. A reported label is not
yet proof of the slot to pull. Replacing a DIMM or claiming chip-level repair
requires additional platform evidence.

## Out-of-band paths fail differently

The BMC is a separate management controller. Redfish defines a standard
out-of-band interface, but implementations may expose different capabilities
[DMTF Redfish]. The hub can read X9 IPMI sensors and events even when the host
OS is unavailable; its browser console still depends on the BMC capturing a
complete video frame. The separate capture node and Pico input path have
their own wiring and link requirements. Agreement between independent paths
is stronger evidence than a single readiness indicator. A bridge answering
HTTP 200 proves the bridge is listening; it does not prove the host sent video.

## Rescue storage has a failure domain

A RAM rescue image can boot without writing the target disk, but its volatile
state disappears at restart. NFS provides a remote file system; iSCSI carries
SCSI commands over TCP [NFSv4.1, iSCSI]. Both depend on a working network and
server. For that reason, the rescue workflow checks a specific mounted export
and writes a marker before claiming persistence. The boot network must remain
isolated to avoid advertising DHCP to the wrong machines. The software path
exists, but this lab still needs a dedicated boot interface or VLAN, storage,
and a target boot before persistence can be accepted.

## Feature to phenomenon map

| Feature | Physical or operational reason | Evidence required |
|---|---|---|
| 1, 7 network boot and rescue storage | Boot and persistence use different network and storage failure domains. | Isolated target boot and marker after reboot. |
| 2, 10 BMC and fans | Management controller remains accessible when the host OS is not; cooling depends on real temperatures. | Capability probe and guarded target action. |
| 3, 4 GPIO and security | An electrical pulse can change machine state; remote access needs attribution. | Pin polarity and interlock checks, authenticated audit. |
| 5, 11 agent triage | Diagnosis and verification contribute to recovery time. | First-test correctness and post-action observation. |
| 6 USB gadget | USB device modes depend on controller and firmware enumeration. | Target enumeration and HID recovery after changes. |
| 8, 9 memory and thermal view | Counters and heat need a verified physical locator. | Reviewed DIMM label, board map, and sensor provenance. |
| 12, 13 science and console | Clear source labels reduce wrong-target and wrong-part decisions. | Operator can distinguish observed, inferred, and unavailable states. |

[Uptime 2024]: https://intelligence.uptimeinstitute.com/index.php/resource/annual-outage-analysis-2024
[DOE 2024]: https://www.energy.gov/sites/default/files/2024-07/best-practice-guide-data-center-design_0.pdf
[Linux RAS]: https://docs.kernel.org/admin-guide/RAS/main.html
[DRAM study]: https://research.google.com/pubs/archive/35162.pdf
[DMTF Redfish]: https://www.dmtf.org/sites/default/files/standards/documents/DSP0266_1.21.0.pdf
[NFSv4.1]: https://www.rfc-editor.org/rfc/rfc8881.html
[iSCSI]: https://www.rfc-editor.org/rfc/rfc7143.html
