"""Rule-based thermal tuning: read the fan controller's history and suggest a policy change.

The controller (fans.py) keeps a sample of every zone and sensor class every 30 seconds for six
hours: the hottest sensor of each class against its target and limit, each zone's duty and fan
speed, and whether anything forced full speed. `propose` reads the samples taken since the policy
last changed and suggests at most one step per rule:

- cooler   a class that reached its limit, or sat over its target for HOT_OVER_PCT % of the time
           within HOT_HEADROOM °C of its limit, gets a target TARGET_STEP °C lower (never under
           the class's lowest allowed target). This tightens cooling.
- undo     a class whose target was lowered earlier, that keeps a zone working above its floor while
           its hottest reading stays QUIET_MARGIN °C under the built-in target, gets TARGET_STEP °C
           back, never above the built-in target. This loosens cooling.
- quieter  when every class stays QUIET_MARGIN °C under its target as the next quieter profile
           would set it, and every zone sits at its floor nearly all the time, the next quieter
           profile (cool -> balanced -> quiet), whose lower floor is what lowers the duty. This loosens
           cooling.

Nothing here writes anything: the hub (services/kvm-hub/thermal_tuning.py) puts a suggestion up
for an admin's approval, applies it through the sidecar's /thermal-policy and later calls `check`
to see whether the temperatures stayed in bounds. Targets are always inside fans.target_bounds,
and limits, the 100 % overrides and the hand-back rules are never touched.
"""

from fans import CLASS_NAMES, PROFILES, class_defaults, target_bounds

MIN_SAMPLES = 20        # ten minutes at the default 30 s spacing
CHECK_MIN_SAMPLES = 5
TARGET_STEP = 5         # °C per suggestion
HOT_OVER_PCT = 20
HOT_HEADROOM = 5        # °C between the hottest reading and the limit
QUIET_MARGIN = 10       # °C
QUIET_FLOOR_PCT = 90
DRIVER_ABOVE_FLOOR = 10  # duty points over the floor that count as "working"
QUIETER = {"cool": "balanced", "balanced": "quiet"}


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))] if ordered else None


def summarize(samples):
    """Per class and per zone figures over the samples."""
    classes, zones = {}, {}
    for sample in samples:
        for name, reading in (sample.get("classes") or {}).items():
            entry = classes.setdefault(name, {"values": [], "target": None, "limit": None, "at_limit": 0,
                                              "over": 0, "sensor": None})
            entry["values"].append(reading["value"])
            entry.update(target=reading["target"], limit=reading["limit"], sensor=reading.get("sensor"))
            entry["at_limit"] += reading["value"] >= reading["limit"]
            entry["over"] += reading["value"] > reading["target"]
        for zone in sample.get("zones") or []:
            entry = zones.setdefault(zone["zone"], {"duties": [], "rpm": [], "floor": 0, "full": 0, "drivers": {},
                                                    "working": 0})
            duty = zone.get("duty")
            if duty is None:
                continue
            entry["duties"].append(duty)
            entry["floor"] += duty <= sample["floor"]
            entry["full"] += duty >= 100
            entry["working"] += duty >= sample["floor"] + DRIVER_ABOVE_FLOOR
            if zone.get("rpm") is not None:
                entry["rpm"].append(zone["rpm"])
            if zone.get("driver"):
                entry["drivers"][zone["driver"]] = entry["drivers"].get(zone["driver"], 0) + 1
    result = {"samples": len(samples), "from": samples[0]["t"] if samples else None,
              "to": samples[-1]["t"] if samples else None,
              "overrides": sum(1 for sample in samples if sample.get("override")),
              "classes": {}, "zones": {}}
    for name in CLASS_NAMES:
        entry = classes.get(name)
        if not entry:
            continue
        values, count = entry["values"], len(entry["values"])
        result["classes"][name] = {
            "sensor": entry["sensor"], "samples": count, "min": min(values), "max": max(values),
            "mean": round(sum(values) / count, 1), "p95": percentile(values, 0.95),
            "target": entry["target"], "limit": entry["limit"],
            "headroom": round(entry["limit"] - max(values), 1),
            "over_target_pct": round(100 * entry["over"] / count), "at_limit": entry["at_limit"]}
    for number, entry in sorted(zones.items()):
        count = len(entry["duties"])
        if not count:
            continue
        result["zones"][str(number)] = {
            "samples": count, "duty_mean": round(sum(entry["duties"]) / count, 1), "duty_max": max(entry["duties"]),
            "at_floor_pct": round(100 * entry["floor"] / count), "at_full_pct": round(100 * entry["full"] / count),
            "working_pct": round(100 * entry["working"] / count),
            "rpm_mean": round(sum(entry["rpm"]) / len(entry["rpm"])) if entry["rpm"] else None,
            "driver": max(entry["drivers"], key=entry["drivers"].get) if entry["drivers"] else None}
    return result


def label(name):
    return name.upper() if name in ("cpu", "vrm", "pch") else name.capitalize()


def propose(samples, policy, min_samples=MIN_SAMPLES):
    """A suggested thermal-policy change, or why there is none. Pure: reads, never writes."""
    since = policy.get("policy_at") or 0
    # A sample in the same second as the change was taken before it.
    window = [sample for sample in samples if sample["t"] > since and sample.get("profile") == policy["profile"]]
    current = {item["class"]: item for item in policy["classes"]}
    result = {"status": "no_change", "changes": {}, "loosens": False, "reasons": [], "warnings": [],
              "policy": {"mode": policy["mode"], "profile": policy["profile"],
                         "targets": dict(policy.get("targets") or {})},
              "since": since, "summary": summarize(window)}
    if policy["mode"] == "bmc":
        result["warnings"].append("In BMC mode the temperatures follow the BMC's own fan control, and the hub's "
                                  "duties are only what it would set.")
    elif policy["mode"] == "advise":
        result["warnings"].append("In advise mode the temperatures follow the BMC's own fan control; the duties "
                                  "are what the hub would set. A change takes effect on the fans only in auto mode.")
    if len(window) < min_samples:
        result["status"] = "not_enough_data"
        result["reasons"].append(f"Only {len(window)} samples since the policy last changed; {min_samples} are needed "
                                 f"(about {min_samples // 2} minutes).")
        return result
    summary = result["summary"]
    if summary["overrides"]:
        result["warnings"].append(f"A critical sensor or failed fan forced every zone to 100 % in "
                                  f"{summary['overrides']} of {summary['samples']} samples. That is a hardware matter, "
                                  "not a tuning one: check the BMC's sensors and event log first.")
    targets, profile, reasons = {}, None, result["reasons"]
    hot = []
    for name, stats in summary["classes"].items():
        item = current.get(name)
        if item is None:
            continue
        if stats["at_limit"] or (stats["over_target_pct"] >= HOT_OVER_PCT and stats["headroom"] <= HOT_HEADROOM):
            hot.append(name)
            new = max(item["min_target"], min(item["target"] - TARGET_STEP, item["default_target"]))
            why = (f"reached its {stats['limit']:g} °C limit in {stats['at_limit']} samples" if stats["at_limit"] else
                   f"was over its {stats['target']:g} °C target {stats['over_target_pct']} % of the time, peaking "
                   f"{stats['headroom']:g} °C under its limit")
            if new < item["target"]:
                targets[name] = new
                reasons.append(f"{label(name)} ({stats['sensor']}) {why}: lower its target from {item['target']} to "
                               f"{new} °C so the fans react sooner.")
            else:
                result["warnings"].append(f"{label(name)} ({stats['sensor']}) {why}, and its target is already at the "
                                          f"lowest allowed ({item['min_target']} °C): check the airflow or the load.")
    if not hot and not summary["overrides"]:
        for name, stats in summary["classes"].items():
            item = current.get(name)
            if item is None or item["target"] >= item["default_target"]:
                continue
            driven = [zone for zone in summary["zones"].values()
                      if zone["driver"] == name and zone["working_pct"] >= 50]
            raised = min(item["default_target"], item["target"] + TARGET_STEP)
            built_in = stats["target"] + item["default_target"] - item["target"]   # with the profile's offset
            if driven and stats["max"] <= built_in - QUIET_MARGIN:
                targets[name] = raised
                reasons.append(f"{label(name)} ({stats['sensor']}) peaked at {stats['max']:g} °C, at least "
                               f"{QUIET_MARGIN} °C under its built-in {item['default_target']} °C target, yet its "
                               f"lowered {item['target']} °C target keeps the fans above their floor: raise it to "
                               f"{raised} °C.")
        quieter = QUIETER.get(policy["profile"])
        if quieter and not targets:
            delta = PROFILES[quieter]["offset"] - PROFILES[policy["profile"]]["offset"]
            floor_now = max(policy["fan_min_duty"], PROFILES[policy["profile"]]["floor"])
            floor_next = max(policy["fan_min_duty"], PROFILES[quieter]["floor"])
            cool = summary["classes"] and all(
                stats["p95"] <= stats["target"] + delta - QUIET_MARGIN and stats["max"] < stats["target"] + delta
                for stats in summary["classes"].values())
            idle = summary["zones"] and all(zone["at_floor_pct"] >= QUIET_FLOOR_PCT for zone in summary["zones"].values())
            if cool and idle and floor_next < floor_now:
                profile = quieter
                reasons.append(f"Every sensor stayed at least {QUIET_MARGIN} °C under its target as the {quieter} "
                               f"profile would set it (targets {delta:+d} °C), and the fans sat at their "
                               f"{floor_now} % floor: the {quieter} profile lowers the floor to {floor_next} %.")
            elif cool and idle and floor_next >= floor_now:
                result["warnings"].append(f"The fans sit at their floor; FAN_MIN_DUTY={policy['fan_min_duty']} in "
                                          "bmc.conf keeps them there, so a quieter profile would not lower them.")
    for name in list(targets):  # never outside what the controller accepts, nor above the built-in target
        low, high = target_bounds(name)
        if not low <= targets[name] <= min(high, max(class_defaults(name)[0], current[name]["target"])):
            del targets[name]
    if targets:
        result["changes"]["targets"] = targets
    if profile:
        result["changes"]["profile"] = profile
    if result["changes"]:
        result["status"] = "change"
        result["loosens"] = bool(profile) or any(value > current[name]["target"] for name, value in targets.items())
    elif not reasons:
        reasons.append("Temperatures and duties are where the policy wants them; nothing to change.")
    return result


def check(samples, incidents, since, min_samples=CHECK_MIN_SAMPLES):
    """After a change: did every class stay under its limit, with nothing forced to full speed and no
    hand-back, since `since`?"""
    window = [sample for sample in samples if sample["t"] > since]
    events = [item for item in incidents if item["at"] > since]
    summary = summarize(window)
    problems = []
    for name, stats in summary["classes"].items():
        if stats["at_limit"]:
            problems.append(f"{label(name)} ({stats['sensor']}) reached {stats['max']:g} °C, at or over its "
                            f"{stats['limit']:g} °C limit")
    problems += [item["text"] for item in events[:10]]
    if problems:
        status = "out_of_bounds"
    elif len(window) < min_samples:
        status = "not_enough_data"
    else:
        status = "in_bounds"
    return {"status": status, "since": since, "problems": problems, "incidents": events[:20], "summary": summary,
            "samples": len(window), "needed": min_samples}


def report(controller, since=None):
    """What the sidecar's GET /thermal-tuning answers."""
    data = controller.tuning_data()
    samples = data["samples"]
    result = {"policy": data["policy"], "fault": data["fault"], "engaged": data["engaged"],
              "history": {"interval_s": data["interval_s"], "points": len(samples),
                          "from": samples[0]["t"] if samples else None, "to": samples[-1]["t"] if samples else None},
              "proposal": propose(samples, data["policy"])}
    if since is not None:
        result["check"] = check(samples, data["incidents"], since)
    return result
