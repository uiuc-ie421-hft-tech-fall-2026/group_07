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


# A fourth field marks the entire observation (including any OS probe) as stale.
TRACES = {
    "baseline": TRACE,
    "no-device": TRACE[:1],
    "unrelated": (("2026-12-01T12:00:05Z", "Booting from disk", False), TRACE[-1]),
    "blank": (("2026-12-01T12:00:05Z", "", False), TRACE[-1]),
    "stale-error": ((*TRACE[0], True), TRACE[-1]),
    "stale-login": (TRACE[0], (*TRACE[-1], True)),
    "kernel-only": TRACE[:2],
    "healthy": (TRACE[0], ("2026-12-01T12:00:45Z", "login:", True, True), TRACE[-1]),
}


SCREEN_STATES = {"": "blank_or_asleep", "login:": "login_prompt", "Loading kernel": "kernel_boot",
                 "Booting from disk": "bootloader", "No bootable device": "error_screen"}


def replay(trace=TRACE, name="baseline"):
    scenario = "wont-boot-replay" if name == "baseline" else f"wont-boot-replay-{name}"
    record = {"scenario_id": scenario, "mode": "replay", "fault": "wont_boot",
              "fault_injected_at": "2026-12-01T12:00:00Z",
              "expected_first_tests": ["read_bmc_events"],
              "recovery_criterion": "Simulated SSH login banner observed",
              "evidence": [f"evaluation/replay_boot.py#TRACES/{name}"]}
    observations = []
    previous = score.timestamp(record["fault_injected_at"], "injection")
    for at, screen, ssh_banner, *flags in trace:
        stale = flags[0] if flags else False
        if type(ssh_banner) is not bool or type(stale) is not bool or len(flags) > 1:
            raise ValueError("ssh_banner and stale must be boolean")
        when = score.timestamp(at, "observation time")
        if when <= previous:
            raise ValueError("observations must follow injection in increasing time order")
        previous = when
        state = SCREEN_STATES.get(screen, "unknown")
        observation = {"power": {"state": "on"}, "video_health": {"ok": True},
                       "bmc_health": {"reachable": True, "stale": False},
                       "screen": {"state": state, "text_lines": [screen], "stale": stale}}
        decision = triage.recommend(observation)
        observations.append({"at": at, "screen": screen, "ssh_banner": ssh_banner, "stale": stale,
                             "first_test": decision["next_test"]["id"],
                             "cause": decision["hypotheses"][0]["cause"]})
        if stale:
            continue
        if "detected_at" not in record:
            # Ground truth is independent of the agent's choice, which may be incorrect.
            if screen == "No bootable device" and not ssh_banner:
                record.update(detected_at=at, observation=observation, triage=decision,
                              agent_first_test=decision["next_test"]["id"])
        elif ssh_banner:
            record.update(recovered_at=at, outcome="recovered")
            return {"runs": [record], "replay_trace": observations}
    reason = "no fresh simulated SSH banner" if "detected_at" in record else "boot failure not observed"
    return {"runs": [], "incomplete": [{"scenario_id": scenario, "mode": "replay",
                                         "reasons": [reason], "record": record}],
            "replay_trace": observations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="save raw replay records to a new file")
    parser.add_argument("--trace", choices=sorted(TRACES), default="baseline", help="synthetic observation sequence")
    args = parser.parse_args()
    document = replay(TRACES[args.trace], args.trace)
    report = score.score(document)
    if args.output:
        try:
            write_new(args.output, document)
        except OSError as error:
            parser.error(str(error))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
