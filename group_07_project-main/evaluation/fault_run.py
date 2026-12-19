#!/usr/bin/env python3
"""Run the T12 fault-injection evaluation (M8) as a few commands, and keep its evidence.

  plan     Freeze a reviewed plan in a new evidence folder without contacting a target.
  hung-os  Fault 1, through the hub's hung-host recovery playbook (docs/HUNG-HOST-RECOVERY.md):
           record the reviewed first tests, inject the fault with the command you give, record the
           injection time, wait while the hub detects the hang and a person approves the reset on
           the Hub page, then save only the matching episode.
  record   A fault the hub has no playbook for (fault 2, won't boot): write one run record from the
           times and tests you give, after reviewing them.
  score    Merge run files and score them with evaluation/score.py.

This script never approves anything: the reset waits for a person on the Hub page. It injects only
with --yes, and only the command you pass. Run it from a machine that can reach the hub; the hub
session cookie comes from KVM_SESSION_COOKIE or --cookie-file (never the command line).
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import shlex
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import score  # noqa: E402

FINAL = {"recovered", "not_recovered", "declined", "expired", "blocked", "not_run", "action_failed",
         "recovered_without_action", "interrupted"}


class RunError(Exception):
    pass


def utc(seconds=None):
    return datetime.fromtimestamp(time.time() if seconds is None else seconds, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def write_new(path, document):
    """Write JSON to a path that must not exist yet: evidence is never overwritten."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        stream.write(json.dumps(document, indent=2, sort_keys=True) + "\n")


class Hub:
    """The few /hub/api routes the run needs, with a console session cookie."""

    def __init__(self, base, cookie, ca=None, timeout=20):
        self.base = base.rstrip("/")
        self.cookie = cookie
        self.timeout = timeout
        self.context = ssl.create_default_context(cafile=ca) if ca else None

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + "/hub/api/" + path, data=data, method=method,
                                         headers={"Cookie": self.cookie, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout, context=self.context) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            detail = error.read(2000).decode(errors="replace")
            error.close()
            try:
                detail = json.loads(detail).get("error") or detail
            except ValueError:
                pass
            if error.code == 401:
                raise RunError("the hub refused the session cookie: sign in to the console again and copy a fresh "
                               "one") from error
            raise RunError(f"{method} /hub/api/{path}: HTTP {error.code}: {detail}") from error
        except (OSError, ValueError) as error:
            raise RunError(f"{method} /hub/api/{path}: {error}") from error


def read_cookie(args):
    if args.cookie_file:
        text = Path(args.cookie_file).read_text().strip()
    else:
        text = os.environ.get("KVM_SESSION_COOKIE", "").strip()
    if not text:
        raise RunError("set KVM_SESSION_COOKIE to the console's session cookie (session=...), or pass --cookie-file")
    return text if "=" in text else "session=" + text


def normalize_id(value, field):
    if isinstance(value, str):
        value = value.strip().lower().replace("-", "_")
    return score.slug(value, field)


def validate_plan(document, catalog):
    """Normalize a reviewed plan without contacting a target or modifying the input."""
    aliases = ("scenario_id", "server", "scope_ref", "observer")
    criteria = ("recovery_criterion", "abort_condition")
    fields = {*aliases, *criteria, "fault", "reviewed_at", "expected_first_tests"}
    if not isinstance(document, dict) or set(document) != fields:
        raise RunError("plan fields must match evaluation/plan.schema.json")
    plan = dict(document)
    for field in aliases:
        score.slug(plan[field], field)
    for field in criteria:
        value = plan[field]
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 256:
            raise RunError(f"{field} needs 1 to 256 characters")
        plan[field] = value.strip()
    reviewed = score.timestamp(plan["reviewed_at"], "reviewed_at")
    if reviewed.strftime("%Y-%m-%dT%H:%M:%SZ") != plan["reviewed_at"]:
        raise RunError("reviewed_at must be a UTC timestamp with seconds")
    plan["fault"] = normalize_id(plan["fault"], "fault")
    items = plan["expected_first_tests"]
    if not isinstance(items, list) or not 1 <= len(items) <= 16:
        raise RunError("expected_first_tests needs 1 to 16 IDs")
    tests = {normalize_id(item, "expected_first_tests") for item in items}
    if not catalog or tests.difference(catalog):
        raise RunError("expected first tests must be in the current triage catalog")
    plan["expected_first_tests"] = sorted(tests)
    return plan


def reviewed_plan(args, folder, *, freeze=False):
    plan = validate_plan(json.loads(Path(args.plan).read_text()), score.known_test_ids())
    canonical = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
    plan_id = "sha256:" + hashlib.sha256(canonical).hexdigest()
    snapshot = {"plan_id": plan_id, "plan": plan}
    path = folder / "reviewed-plan.json"
    if freeze:
        folder.mkdir(parents=True, exist_ok=False)
        write_new(path, snapshot)
        path.chmod(0o444)
    else:
        if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o222:
            raise RunError("freeze a read-only plan in this run folder with the plan command first")
        if json.loads(path.read_text()) != snapshot:
            raise RunError("reviewed plan mismatch for this run")
        if args.server != plan["server"] or normalize_id(args.fault, "fault") != plan["fault"]:
            raise RunError("wrong target or fault for the reviewed plan")
        if args.command == "record" and args.scenario != plan["scenario_id"]:
            raise RunError("wrong scenario for the reviewed plan")
    return plan, plan_id


# Fault 1 ----------------------------------------------------------------------------------------

def episodes(history):
    for entry in history.get("runs") or []:
        yield "runs", entry, entry
    for entry in history.get("incomplete") or []:
        yield "incomplete", entry, entry.get("record") or {}


def select_episode(history, session, known, old_scenarios, plan, injected, stopped, failure=None):
    """Require a unique join across the status and evidence endpoints. Never trim hub history in place."""
    def incomplete(reason):
        return {"runs": [], "incomplete": [{"scenario_id": plan["scenario_id"], "reasons": [reason]}]}

    if failure or not session:
        return incomplete(failure or "no matching recovery session")
    candidates = []
    for kind, entry, record in episodes(history):
        if (not record.get("session_id") or record["session_id"] in known
                or record.get("scenario_id") in old_scenarios
                or record.get("server") != plan["server"] or record.get("fault") != plan["fault"]
                or record.get("fault_injected_at") != injected):
            continue
        try:
            detected = score.timestamp(record.get("detected_at"), "detected_at")
        except score.EvaluationError:
            continue
        if injected <= utc(detected.timestamp()) <= stopped:
            candidates.append((kind, entry, record))
    if len(candidates) != 1:
        return incomplete("ambiguous recovery records" if candidates else "no matching recovery record")
    kind, entry, record = candidates[0]
    if (record["session_id"] != session["id"] or record.get("scenario_id") != session.get("scenario_id")
            or entry.get("scenario_id") != record.get("scenario_id")
            or entry.get("session_id") != record["session_id"]
            or record["detected_at"] != utc(session["detected_at"])
            or record.get("expected_first_tests") != plan["expected_first_tests"]):
        return incomplete("recovery record differs from the observed session or reviewed plan")
    if kind == "runs":
        if (session.get("state") not in ("recovered", "recovered_without_action")
                or record.get("outcome") != session["state"]):
            return incomplete("recovery not confirmed by both endpoints")
        try:
            score.score_run(record)
        except score.EvaluationError:
            return incomplete("invalid recovery evidence")
        if (record["recovered_at"] > stopped or session.get("recovered_at") is None
                or record["recovered_at"] != utc(session["recovered_at"])):
            return incomplete("recovery outside the observation window")
    return {"runs": [entry] if kind == "runs" else [], "incomplete": [entry] if kind == "incomplete" else []}


def hung_os(args, hub, say=print, sleep=time.sleep, clock=time.time, run=subprocess.run):
    out = Path(args.out)
    plan, plan_id = reviewed_plan(args, out)
    if any(item.name != "reviewed-plan.json" for item in out.iterdir()):
        raise RunError(f"{out} already holds a run; pick a new --out folder")
    if plan["reviewed_at"] > utc(clock()):
        raise RunError("plan review is in the future")
    expected = plan["expected_first_tests"]
    say(f"Reviewed {plan['scenario_id']} {plan_id}")
    status = hub.call("GET", "agent/recovery")
    watched = (status.get("monitor") or {}).get(args.server)
    if watched is None:
        raise RunError(f"the hub does not watch {args.server}: give it os_check and access = control in "
                       "bmc-targets.ini (docs/HUNG-HOST-RECOVERY.md, Setup)")
    last = watched.get("last_check") or {}
    if not last.get("ok") and not args.force:
        raise RunError(f"{args.server}'s OS check is not passing now ({last.get('detail') or 'not checked yet'}); "
                       "the run would start from a host that already looks hung (--force to go on anyway)")
    before = {session.get("id") for session in status.get("sessions") or []}
    check = "passing" if last.get("ok") else "failing (override)"
    say(f"{args.server}: OS check {check}; expected first tests {', '.join(expected)}")
    if not args.yes:
        say("Dry run: no plan posted or intervention attempted. Execution requires --yes.")
        return None

    previous = hub.call("GET", "agent/recovery/runs")
    old_scenarios = {s.get("scenario_id") for s in status.get("sessions") or []}
    for _, entry, record in episodes(previous):
        before.add(record.get("session_id"))
        old_scenarios.add(entry.get("scenario_id"))
    write_new(out / "started.json", {"plan_id": plan_id, "started_at": utc(clock())})
    hub.call("POST", "agent/recovery/plan", {"server": args.server, "expected_first_tests": expected})
    if args.inject:
        say("Running the supplied injection command")
        started = clock()
        try:
            # A crashing host often drops the SSH session that crashed it: the exit code means little.
            result = run(shlex.split(args.inject), timeout=args.inject_timeout, capture_output=True, text=True)
            say(f"injection command exited {result.returncode}")
        except subprocess.TimeoutExpired:
            say(f"injection command still running after {args.inject_timeout} s; carrying on")
        injected = utc(started)
    else:
        say("No --inject: inject the fault by hand now. Recording the time when you press Enter.")
        input()
        injected = utc(clock())
    hub.call("POST", "agent/recovery/plan", {"server": args.server, "fault_injected_at": injected})
    say(f"fault injected at {injected}; waiting for the hub to detect it (up to {args.timeout} s)")

    deadline = clock() + args.timeout
    session, last_state, failure = None, None, None
    observed = set()
    while clock() < deadline:
        sessions = [s for s in hub.call("GET", "agent/recovery").get("sessions") or []
                    if s.get("id") and s["id"] not in before and s.get("server") == args.server
                    and s.get("fault") == plan["fault"] and s.get("scenario_id")
                    and s["scenario_id"] not in old_scenarios and s.get("detected_at") is not None
                    and injected <= utc(s["detected_at"]) <= utc(clock())
                    and (s.get("plan") or {}).get("fault_injected_at") is not None
                    and utc(s["plan"]["fault_injected_at"]) == injected
                    and s["plan"].get("expected_first_tests") == expected]
        observed.update(s["id"] for s in sessions)
        if len(observed) > 1 or len(sessions) > 1:
            failure = "ambiguous recovery sessions"
            session = None
            break
        session = sessions[0] if sessions else None
        state = session.get("state") if session else "watching"
        if state != last_state:
            note = ""
            if state == "awaiting_approval":
                note = (f" -- approve or decline it on the Hub page: {hub.base}/hub.html?conversation="
                        f"{session.get('conversation')}")
            say(f"{utc(clock())} {state}{note}")
            last_state = state
        if state in FINAL:
            break
        sleep(args.poll)
    else:
        failure = "recovery observation timed out"
        say(f"stopped waiting after {args.timeout} s in state {last_state}")

    history = hub.call("GET", "agent/recovery/runs")
    runs = select_episode(history, session, before, old_scenarios, plan, injected, utc(min(deadline, clock())), failure)
    if runs["incomplete"]:
        say("Incomplete: " + ", ".join(runs["incomplete"][0]["reasons"]))
        if last_state in (None, "recovered", "watching") or failure:
            last_state = "incomplete"
    write_new(out / "runs.json", runs)
    write_new(out / "session.json", session or {})
    write_new(out / "meta.json", {"server": args.server, "fault": "hung_os", "expected_first_tests": expected,
                                  "plan_id": plan_id, "fault_injected_at": injected,
                                  "final_state": last_state, "saved_at": utc(clock())})
    say(f"saved {out / 'runs.json'} ({len(runs.get('runs') or [])} complete, "
        f"{len(runs.get('incomplete') or [])} incomplete). Review them, then: "
        f"python3 evaluation/fault_run.py score {out / 'runs.json'} --output {out / 'report.json'}")
    return last_state


# Fault 2 and anything else timed by hand --------------------------------------------------------

STOP_REASONS = {
    "declined": "operator declined intervention",
    "aborted": "trial aborted before confirmed recovery",
    "unobserved": "recovery was not observed",
}


def evidence_refs(items):
    # Keep references only. Never copy their contents or echo rejected text.
    if not 1 <= len(items) <= 32 or any(
            len(item) > 256 or not re.fullmatch(r"(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+(?:[.][a-zA-Z0-9_-]+)*", item)
            for item in items):
        raise RunError("use short redacted relative evidence references")
    return items


def record(args, say=print, clock=time.time):
    path = Path(args.runs)
    plan, plan_id = reviewed_plan(args, path.parent)
    if any(item.name != "reviewed-plan.json" for item in path.parent.iterdir()):
        raise RunError(f"{path.parent} already has a run named {args.scenario} or other evidence")
    complete = args.outcome == "recovered"
    if complete and (not args.injected or not args.recovered or args.stopped is not None):
        raise RunError("recovered runs need injection and recovery times without a stop time")
    if not complete and args.recovered is not None:
        raise RunError("unfinished attempts cannot have a recovery time")
    if args.first_test is not None and args.first_test not in (score.known_test_ids() or []):
        raise RunError("use a catalog ID for the observed first test")
    entry = {"scenario_id": args.scenario, "mode": "hardware", "fault": plan["fault"],
             "server": args.server, "plan_id": plan_id, "outcome": args.outcome,
             "expected_first_tests": plan["expected_first_tests"], "agent_first_test": args.first_test,
             "evidence": evidence_refs(args.evidence)}
    previous = score.timestamp(plan["reviewed_at"], "reviewed_at")
    for field, value in (("fault_injected_at", args.injected), ("stopped_at", args.stopped),
                         ("recovered_at", args.recovered)):
        if value is not None:
            entry[field] = utc(clock()) if value == "now" else value
            when = score.timestamp(entry[field], field)
            if when < previous:
                raise RunError(f"{field} is earlier than the previous event")
            previous = when
    if complete:
        entry["recovery_criterion"] = plan["recovery_criterion"]
        duration = score.score_run(entry)["time_to_recovery_s"]
        document = {"runs": [entry]}
        detail = f"{int(duration)} s to recovery"
    else:
        detail = STOP_REASONS[args.outcome]
        unfinished = {"scenario_id": args.scenario, "reasons": [detail], "record": entry}
        score.incomplete_run(unfinished)
        document = {"runs": [], "incomplete": [unfinished]}
    write_new(path, document)
    say(f"recorded {args.scenario} in {path}: {detail}")


def merge_and_score(paths, output, say=print):
    merged = {"runs": [], "incomplete": []}
    for path in paths:
        document = json.loads(Path(path).read_text())
        merged["runs"] += document.get("runs") or []
        merged["incomplete"] += document.get("incomplete") or []
    report = score.score(merged)
    if output:
        write_new(Path(output), report)
    summary = report["summary"]

    def coverage(mode, rate):
        count = summary[f"{mode}_first_test_count"]
        total = summary[f"{mode}_run_count"]
        accuracy = f"{rate:.1%}" if rate is not None else "n/a"
        return f"{mode} first tests recorded {count}/{total} (accuracy among recorded tests {accuracy})"

    median = summary["hardware_median_time_to_recovery_s"]
    say(coverage("hardware", summary["agent_first_test_correct_rate"]))
    say(coverage("replay", summary["replay_agent_first_test_correct_rate"]))
    say(f"Hardware median recovery {str(median) + ' s' if median is not None else 'n/a'}, "
        f"{summary['incomplete_run_count']} incomplete runs")
    review = report["review"]["hardware"]
    say(f"Hardware fault classes {review['distinct_fault_count']}, comparable first tests "
        f"{review['comparable_count']}/{review['run_count']}, pending operator reviews "
        f"{report['review']['human_review_count_pending']}")
    if not summary["minimum_hardware_runs_recorded"]:
        say("M8 requires at least two hardware runs with first tests.")
    elif not summary["agent_first_tests_recorded_for_hardware"]:
        say("Missing hardware first tests. Review the run records before reporting M8.")
    elif review["distinct_fault_count"] < 2:
        say("M8 requires review of two distinct hardware faults. Fewer than two classes are identified.")
    else:
        say("M8 still requires review of both fault classes, first choices and recovery evidence.")
    if summary.get("unrecognized_test_ids"):
        say("unrecognized test IDs (typo?): " + ", ".join(summary["unrecognized_test_ids"]))
    return report


def main(argv=None, hub_factory=Hub, **hooks):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("plan", help="freeze reviewed expectations offline")
    freeze.add_argument("--out", required=True, help="new run folder")
    one = commands.add_parser("hung-os", help="fault 1 through the hub's recovery playbook")
    one.add_argument("--hub", required=True, help="the hub's console address, e.g. https://hub.example.ts.net")
    one.add_argument("--server", required=True, help="the target's name in bmc-targets.ini, e.g. x9-lab")
    one.set_defaults(fault="hung_os")
    one.add_argument("--inject", help="command that injects the fault, e.g. \"ssh x9 'echo c | sudo tee "
                                      "/proc/sysrq-trigger'\" (without it, inject by hand and press Enter)")
    one.add_argument("--out", required=True, help="folder containing the frozen plan")
    one.add_argument("--yes", action="store_true", help="really record the plan and inject (default: dry run)")
    one.add_argument("--force", action="store_true", help="start even if the OS check is failing now")
    one.add_argument("--timeout", type=float, default=1200, help="seconds to wait for a final state")
    one.add_argument("--poll", type=float, default=5, help="seconds between status reads")
    one.add_argument("--inject-timeout", type=float, default=30)
    one.add_argument("--cookie-file", help="file holding the console session cookie")
    one.add_argument("--ca", help="CA file for the hub's HTTPS (the hub serves its own at /ca.crt)")
    two = commands.add_parser("record", help="write one run timed by hand (fault 2: won't boot)")
    two.add_argument("--runs", required=True, help="new JSON file beside the frozen plan")
    two.add_argument("--scenario", required=True, help="unique ID, e.g. wont-boot-1")
    two.add_argument("--fault", default="wont_boot")
    two.add_argument("--outcome", choices=["recovered", *STOP_REASONS], default="recovered")
    two.add_argument("--stopped", help="UTC end of observation for an unfinished attempt, or now")
    two.add_argument("--injected", help="YYYY-MM-DDTHH:MM:SSZ, or now")
    two.add_argument("--recovered", help="YYYY-MM-DDTHH:MM:SSZ, or now")
    two.add_argument("--server", required=True, help="observed target alias")
    two.add_argument("--first-test", help="the agent's first suggested test, if the agent was used")
    for command in (freeze, one, two):
        command.add_argument("--plan", required=True, help="reviewed plan JSON (evaluation/plan.schema.json)")
    two.add_argument("--evidence", action="append", required=True, help="redacted relative reference (repeat)")
    three = commands.add_parser("score", help="merge run files and score them")
    three.add_argument("runs", nargs="+")
    three.add_argument("--output", help="new report file (never overwritten)")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            plan, plan_id = reviewed_plan(args, Path(args.out), freeze=True)
            print(f"Frozen {plan['scenario_id']} for {plan['server']} {plan_id}")
            return 0
        if args.command == "hung-os":
            hub = hub_factory(args.hub, read_cookie(args), args.ca)
            state = hung_os(args, hub, **hooks)
            return 0 if state in (None, "recovered") else 3
        if args.command == "record":
            record(args)
        else:
            merge_and_score(args.runs, args.output)
        return 0
    except (RunError, score.EvaluationError, OSError, ValueError) as error:
        print(f"fault_run: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
