#!/usr/bin/env python3
"""Check the four-input draft's manifest and ideal static switch connectivity.

These checks do not establish video bandwidth, impedance, transient behavior,
ESD performance, EDID behavior, electrical margins, or fabrication qualification.
Native KiCad ERC and PCB DRC are separate checks.
"""
import argparse
import json
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SIGNALS = {1: "R", 2: "G", 3: "B", 13: "HS", 14: "VS", 15: "SCL", 12: "SDA"}
CHANNEL_PINS = [(2, 3, 4), (5, 6, 7), (11, 10, 9), (14, 13, 12)]


def check(design):
    parts = {p["ref"]: p for p in design["parts"]}
    assert len(parts) == len(design["parts"]) == 71, "Reference count or uniqueness"
    expected = ({f"J{i}" for i in range(1, 8)} | {f"U{i}" for i in range(1, 8)} |
                {f"D{i}" for i in range(1, 36)} | {f"C{i}" for i in range(1, 10)} |
                {f"R{i}" for i in range(1, 8)} | {f"H{i}" for i in range(1, 5)} |
                {"Q1", "F1"})
    assert set(parts) == expected, "Expected full four-input component set"

    def net(ref, pin):
        return parts[ref]["pins"][str(pin)]["net"]

    for ref, p in parts.items():
        numbered = {a["num"] for a in p["pads"] if a["num"]}
        assert numbered == set(p["pins"]), (ref, "Pin-to-pad parity")
        if p["group"] == "mechanical":
            assert all(a["kind"] == "np_thru_hole" and a["drill"] == 3.2
                       for a in p["pads"]), (ref, "NPTH mounting")
        else:
            assert all(a["kind"] == "smd" and a["drill"] == 0
                       for a in p["pads"]), (ref, "No plated component holes")
    for port in range(1, 6):
        ref = f"J{port}"
        assert set(parts[ref]["pins"]) == {str(i) for i in range(1, 17)}
        for pin in (4, 11):
            assert net(ref, pin) is None, (ref, pin, "Reserved must be NC")
        for pin in (5, 6, 7, 8, 10, 16):
            assert net(ref, pin) == "GND", (ref, pin, "Returns/shell ground")
        assert net(ref, 9) == ("5V_FUSED" if port == 5 else None), (ref, "5 V isolation")
        prefix = f"I{port}" if port < 5 else "OUT"
        for pin, signal in SIGNALS.items():
            assert net(ref, pin) == f"{prefix}_{signal}"
        assert len(parts[ref]["pads"]) == 16
        assert all(sorted((a["w"],a["h"])) == [1.6,2.8] for a in parts[ref]["pads"])

    # Verify exact TS3V340 SOIC-16 pin grouping and the balanced tree independently
    # of whichever nets the graph traversal encounters later.
    expected_tree = [("I1", "I2", "PAIR_A", "SEL_A"),
                     ("I1", "I2", "PAIR_A", "SEL_A"),
                     ("I3", "I4", "PAIR_B", "SEL_A"),
                     ("I3", "I4", "PAIR_B", "SEL_A"),
                     ("PAIR_A", "PAIR_B", "OUT", "SEL_B"),
                     ("PAIR_A", "PAIR_B", "OUT", "SEL_B")]
    for number, (a, b, out, select) in enumerate(expected_tree, 1):
        ref = f"U{number}"
        assert parts[ref]["mpn"] == "TS3V340DR"
        assert net(ref, 1) == select
        assert net(ref, 8) == "GND" and net(ref, 15) == "OE_N" and net(ref, 16) == "3V3"
        channels = ["R", "G", "B", "HS"] if number % 2 else ["VS", "SCL", "SDA", None]
        for signal, pins in zip(channels, CHANNEL_PINS):
            for pin, prefix in zip(pins, (a, b, out)):
                assert net(ref, pin) == (f"{prefix}_{signal}" if signal else None), (ref, pin)
        assert parts[f"C{number}"]["value"] == "100nF 16V X7R"
        assert (net(f"C{number}", 1), net(f"C{number}", 2)) == ("3V3", "GND")

    assert [net("Q1", i) for i in (1, 2, 3)] == ["EN_GATE", "GND", "OE_N"]
    assert [net("R7", i) for i in (1, 2)] == ["3V3", "OE_N"]
    for index, (source, target) in enumerate([("GPIO_A", "SEL_A"),
                                            ("GPIO_B", "SEL_B"),
                                            ("GPIO_EN", "EN_GATE")], 1):
        assert [net(f"R{index}", i) for i in (1, 2)] == [source, target]
        assert [net(f"R{index + 3}", i) for i in (1, 2)] == [target, "GND"]
    assert [net("J7", i) for i in range(1, 7)] == ["GND", "GPIO_A", "GPIO_B", "GPIO_EN", "GND", None]
    assert [net("J6", i) for i in (1, 2)] == ["5V_IN", "GND"]
    assert [net("F1", i) for i in (1, 2)] == ["5V_IN", "5V_FUSED"]
    assert [net("U7", i) for i in range(1, 6)] == ["5V_FUSED", "GND", "5V_FUSED", None, "3V3"]
    for ref, supply in [("C7", "5V_FUSED"), ("C8", "3V3"), ("C9", "5V_FUSED")]:
        assert [net(ref, i) for i in (1, 2)] == [supply, "GND"]
    for port in range(1, 6):
        prefix = f"I{port}" if port < 5 else "OUT"
        for index, signal in enumerate(["R", "G", "B", "HS", "VS", "SCL", "SDA"], 1):
            ref = f"D{(port - 1) * 7 + index}"
            assert [net(ref, i) for i in (1, 2)] == [f"{prefix}_{signal}", "GND"]

    cases = []
    for enabled in (False, True):
        for a in (0, 1):
            for b in (0, 1):
                controls = {"SEL_A": a, "SEL_B": b}
                graph = {}
                if enabled:
                    for number in range(1, 7):
                        ref = f"U{number}"
                        select = controls[net(ref, 1)]
                        for p0, p1, pd in CHANNEL_PINS:
                            x, y = net(ref, p1 if select else p0), net(ref, pd)
                            if x is not None and y is not None:
                                graph.setdefault(x, set()).add(y)
                                graph.setdefault(y, set()).add(x)

                def distances(start):
                    result, queue = {start: 0}, deque([start])
                    while queue:
                        node = queue.popleft()
                        for neighbor in graph.get(node, ()):
                            if neighbor not in result:
                                result[neighbor] = result[node] + 1
                                queue.append(neighbor)
                    return result

                target = 1 + a + 2 * b
                for pin, signal in SIGNALS.items():
                    paths = distances(net("J5", pin))
                    for port in range(1, 5):
                        input_net = net(f"J{port}", pin)
                        assert (input_net in paths) == (enabled and port == target), (enabled, a, b, port, signal)
                        if enabled and port == target:
                            assert paths[input_net] == 2, (port, signal, "Must cross exactly two muxes")
                    for other_pin in SIGNALS:
                        if other_pin != pin:
                            assert net("J5", other_pin) not in paths, (signal, "Cross-channel output short")
                            for port in range(1, 5):
                                assert net(f"J{port}", other_pin) not in paths, (signal, "Cross-channel input short")
                    assert "GND" not in paths and "5V_FUSED" not in paths and "3V3" not in paths
                cases.append(dict(enable=int(enabled), select_a=a, select_b=b,
                                  connected_input=target if enabled else None,
                                  channels=7, muxes_in_each_enabled_path=2 if enabled else 0,
                                  result="PASS"))
    return dict(result="PASS", component_count=67, mounting_holes=4,
                selection_cases=cases, state_channel_cases=len(cases) * 7,
                source_5v_isolation="PASS", reserved_and_spare_nc="PASS",
                balanced_two_switch_paths="PASS", control_and_power_nets="PASS",
                component_pad_pin_parity="PASS", no_plated_component_holes="PASS",
                limits="Ideal static connectivity only; no signal-integrity, dynamic, physical or fabrication qualification.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "design.json")
    parser.add_argument("--report", type=Path, help="Optional JSON report output")
    args = parser.parse_args()
    result = check(json.loads(args.manifest.read_text(encoding="utf-8")))
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("PASS: 8 control states x 7 channels; every active path uses two muxes; "
          "source-power isolation; 67 component pin/pad maps; all component pads SMT")


if __name__ == "__main__":
    main()
