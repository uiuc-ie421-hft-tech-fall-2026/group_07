#!/usr/bin/env python3
"""Rehearse T12 fault 2 with a synthetic boot trace. No hub, network or actions."""

import argparse
import json
from pathlib import Path
import sys

from fault_run import write_new
import score

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
import triage  # noqa: E402


# Simulated observations, including the period after the boot order is restored
# when firmware video is back but the OS login service still isn't answering.
TRACE = (
    ("2026-12-01T12:00:05Z", "No bootable device", False),
    ("2026-12-01T12:00:45Z", "Loading kernel", False),
    ("2026-12-01T12:01:30Z", "login:", True),
)


def replay(trace=TRACE):
    scenario = "wont-boot-replay"
    record = {"scenario_id": scenario, "mode": "replay", "fault": "wont_boot",
              "fault_injected_at": "2026-12-01T12:00:00Z",
              "expected_first_tests": ["read_bmc_events"],
              "recovery_criterion": "Simulated SSH login banner observed",
              "evidence": ["evaluation/replay_boot.py#TRACE"]}
    observations = []
    for at, screen, ssh_banner in trace:
        if type(ssh_banner) is not bool:
            raise ValueError("ssh_banner must be a boolean")
        observations.append({"at": at, "screen": screen, "ssh_banner": ssh_banner})
        if "detected_at" not in record:
            if screen != "No bootable device" or ssh_banner:
                continue
            observation = {"power": {"state": "on"}, "video_health": {"ok": True},
                           "bmc_health": {"reachable": True, "stale": False},
                           "screen": {"state": "error_screen", "text_lines": [screen], "stale": False}}
            decision = triage.recommend(observation)
            record.update(detected_at=at, observation=observation, triage=decision,
                          agent_first_test=decision["next_test"]["id"])
        elif ssh_banner:
            record.update(recovered_at=at, outcome="recovered")
            return {"runs": [record], "replay_trace": observations}
    reason = "no simulated SSH banner" if "detected_at" in record else "boot failure not observed"
    return {"runs": [], "incomplete": [{"scenario_id": scenario, "reasons": [reason]}],
            "replay_trace": observations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="save raw replay records to a new file")
    args = parser.parse_args()
    document = replay()
    report = score.score(document)
    if args.output:
        try:
            write_new(args.output, document)
        except OSError as error:
            parser.error(str(error))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
