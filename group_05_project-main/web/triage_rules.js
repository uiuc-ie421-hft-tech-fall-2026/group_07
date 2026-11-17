// Read-only first-test recommendation for the console.
// Mirrors agent/triage.py rule for rule; both are checked against
// agent/triage-cases.json so the two cannot drift apart silently.

const TRIAGE_TESTS = {
  check_power_state: { method: "GET", path: "/api/power/state", risk: "low" },
  read_bmc_events: { method: "GET", path: "/api/bmc/events", risk: "low" },
  collect_edac: { method: "manual", command: "rescue-edac", risk: "low" },
};

function triageRecommend(observation) {
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  if (!isObject(observation)) throw new Error("observation must be an object");
  const field = (name) => {
    const value = observation[name];
    if (value === undefined || value === null) return null;
    if (!isObject(value)) throw new Error(`${name} must be an object or null`);
    return value;
  };
  const power = field("power");
  const video = field("video_health");
  const memory = field("memory_finding");
  const bmc = field("bmc_health");

  let hypothesis;
  let first;
  if (power && power.state === "off") {
    hypothesis = { cause: "power_path", evidence: ["power state reported off"],
                   uncertainty: "The source may be stale or miswired." };
    first = "check_power_state";
  } else if (video && video.ok === false) {
    hypothesis = { cause: "no_signal_capture", evidence: ["video frame heartbeat stale"],
                   uncertainty: "A stale capture does not establish target power state." };
    first = "check_power_state";
  } else if (memory && typeof memory.confidence === "number" && memory.confidence >= 0.7 &&
             Array.isArray(memory.evidence) && memory.evidence.length > 0) {
    hypothesis = { cause: "dimm_ecc", evidence: ["recorded memory finding"],
                   uncertainty: "The finding is operator or tool supplied; verify raw counters or SEL." };
    first = bmc && bmc.reachable === true && bmc.stale === false ? "read_bmc_events" : "collect_edac";
  } else {
    hypothesis = { cause: "unknown", evidence: [],
                   uncertainty: "Observations do not yet distinguish a fault." };
    first = "check_power_state";
  }

  return {
    state: "triage",
    hypotheses: [hypothesis],
    next_test: { id: first, ...TRIAGE_TESTS[first], approval_required: false },
    automatic_actions: [],
    destructive_actions_enabled: false,
    source: "deterministic-observation-rules",
  };
}
