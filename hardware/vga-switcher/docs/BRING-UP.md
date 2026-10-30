# Prototype bring-up and acceptance record

No physical tests below have been performed as part of generating the CAD files. Record actual board serial/revision, server model/firmware, converter model, capture interface, cable lengths, mode, and result when testing.

## Before connecting a server

1. Check the exact NorComp connector sample against a 1:1 footprint print. Inspect the assembled board for shorts, orientation errors, solder bridges, and connector-shell clearance.
2. With all power disconnected, confirm J1/J2/J3 pin 9 are isolated from local 5 V and from each other; J4 pin 9 connects to the fused local supply. Check each RGB, sync, and DDC net for unintended cross-port continuity. Do not interpret ESD-diode meter readings as a copper short without checking polarity.
3. Use a current-limited regulated 5 V +/-2% supply at J5: pin 1 positive, pin 2 ground. Verify local 3.3 V is between 3.0 and 3.6 V and measure unloaded J4 pin 9. Confirm no unexpected heating.
4. Leave J6 disconnected. Measure `OE_N` high. Connect a 3.3 V control source and ground; ENABLE low must keep it high. ENABLE high must pull it below 0.8 V. Disconnect or power off the controller while the board stays powered and verify `OE_N` returns high. Observe a full Pi reboot: the selected ENABLE GPIO must stay low until software deliberately enables the path; an actively driven high boot state overrides the pulldown.
5. Measure J4 pin 9 under the actual converter identification load (50 mA maximum design budget), including 4.90 V at J5 and the expected temperature range. Verify the converter does not source voltage back into J4 pin 9 with the board off. A backfeeding converter is not compatible with this direct pin-9 connection.

## Establish the capture baseline

Connect the selected server directly to the separately powered VGA-to-HDMI converter and Pi capture device. Verify capture through power-on, firmware setup, bootloader, and operating system, including the earliest screen of interest. Include legacy 720x400 near 70 Hz if the server emits it. A mode absent in the direct baseline is not a switch failure and requires a converter/capture-path change.

Read the converter's VGA EDID if practical and record its bytes/checksum. Confirm the advertised resolutions and refresh rates are supported by both converter and capture device. An HDMI-side EDID may differ from the EDID exposed at the converter's VGA input.

## Test the switching board

| J6 ENABLE | SEL_B | SEL_A | Expected result |
| --- | --- | --- | --- |
| Low | Either | Either | All signal paths disconnected |
| High | Low | Low | J1 to J4 |
| High | Low | High | J2 to J4 |
| High | High | Either | J3 to J4 |

For every selection change, drive ENABLE low, wait 1 ms, set the selectors, wait 1 ms, then enable. Allow converter lock time before evaluating capture.

Repeat the direct-baseline boot sequence through each input, selecting the port before server power-on. Compare color amplitude, sharpness, ghosting, sync lock, and DDC reads. Inputs 1/2 pass through two switches and input 3 through one, so they need separate comparison. Verify unselected-source activity does not create a visible overlay or disturb the selected DDC bus.

Disconnect/reconnect the control cable and restart the Pi while the board remains powered. Capture must remain disconnected until ENABLE is deliberately asserted. Then test server-off and board-off cases for unintended supply paths. Keep tests within device voltage limits; these checks do not require applying an ESD pulse.

For a fabrication or product release, also confirm the actual board stackup/trace impedance, measure analog integrity at the highest required mode, verify mechanical cable retention, and perform any required complete-system EMC/ESD testing. Passing CAD ERC/DRC is necessary but does not replace these measurements.
