// Read-only first-test recommendation for the console.
// Mirrors agent/triage.py rule for rule; both are checked against
// agent/triage-cases.json so the two cannot drift apart silently.

const TRIAGE_TESTS = {
  check_power_state: { method: "GET", path: "/api/power/state", risk: "low" },
  read_bmc_events: { method: "GET", path: "/api/bmc/events", risk: "low" },
  read_bmc_sensors: { method: "GET", path: "/api/bmc/sensors", risk: "low" },
  collect_edac: { method: "manual", command: "rescue-edac", risk: "low" },
};

const TRIAGE_SENSOR_RULES = [
  // [level, kind, cause, first test, uncertainty]
  ["fault", "fan", "fan_failure", "read_bmc_events",
   "A stopped tachometer can also be a failed sensor or an unpopulated header."],
  ["fault", "temperature", "overtemp", "read_bmc_sensors",
   "One hot sensor does not identify the cause; compare fans and neighbouring sensors."],
  ["fault", "power", "power_supply", "read_bmc_events",
   "A rail or supply reading can be a sensor fault; confirm against the event log."],
  ["warn", "temperature", "overtemp", "read_bmc_sensors",
   "One hot sensor does not identify the cause; compare fans and neighbouring sensors."],
  ["warn", "fan", "fan_failure", "read_bmc_events",
   "A stopped tachometer can also be a failed sensor or an unpopulated header."],
  ["warn", "power", "power_supply", "read_bmc_sensors",
   "A low voltage warning can be a sensor or battery issue; compare current readings."],
];

// Flagged BMC sensors as { level, kind, name, status }.
function triageSensorFaults(sensors) {
  if (sensors === undefined || sensors === null) return [];
  if (!Array.isArray(sensors)) throw new Error("bmc_sensors must be a list or null");
  const faults = [];
  for (const sensor of sensors.slice(0, 256)) {
    if (sensor === null || typeof sensor !== "object" || typeof sensor.status !== "string") continue;
    const status = sensor.status.toLowerCase();
    let level;
    if (status.includes("crit") || status.includes("fail") || status.includes("fatal") || status === "error") {
      level = "fault";
    } else if (status.includes("warn") || status.includes("degrad")) {
      level = "warn";
    } else {
      continue;
    }
    const name = typeof sensor.name === "string" && sensor.name ? sensor.name : "sensor";
    const unit = typeof sensor.unit === "string" ? sensor.unit.toLowerCase() : "";
    const label = name.toLowerCase();
    let kind = "other";
    if (unit === "rpm" || label.includes("fan")) kind = "fan";
    else if (unit === "cel" || unit === "c" || unit === "degc" || label.includes("temp")) kind = "temperature";
    else if (unit === "v" || unit === "w" || unit === "a" || label.includes("psu") ||
             label.includes("volt") || label.includes("vbat")) kind = "power";
    faults.push({ level, kind, name, status: sensor.status });
  }
  return faults;
}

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
  const screen = field("screen");

  // Sensor readings are only trusted while the BMC is answering with fresh data.
  const bmcLive = Boolean(bmc) && bmc.reachable === true && bmc.stale === false;
  const faults = bmcLive ? triageSensorFaults(observation.bmc_sensors) : [];
  let sensorMatch = null;
  for (const [level, kind, cause, test, uncertainty] of TRIAGE_SENSOR_RULES) {
    const found = faults.find((fault) => fault.level === level && fault.kind === kind);
    if (found) {
      sensorMatch = { cause, test, uncertainty, fault: found };
      break;
    }
  }

  let hypothesis;
  let first;
  if (power && power.state === "off") {
    hypothesis = { cause: "power_path", evidence: ["power state reported off"],
                   uncertainty: "The source may be stale or miswired." };
    first = "check_power_state";
  } else if (sensorMatch) {
    hypothesis = { cause: sensorMatch.cause,
                   evidence: [`BMC sensor ${sensorMatch.fault.name} reports ${sensorMatch.fault.status}`],
                   uncertainty: sensorMatch.uncertainty };
    first = sensorMatch.test;
  } else if (video && video.ok === false) {
    hypothesis = { cause: "no_signal_capture", evidence: ["video frame heartbeat stale"],
                   uncertainty: "A stale capture does not establish target power state." };
    first = "check_power_state";
  } else if (memory && typeof memory.confidence === "number" && memory.confidence >= 0.7 &&
             Array.isArray(memory.evidence) && memory.evidence.length > 0) {
    hypothesis = { cause: "dimm_ecc", evidence: ["recorded memory finding"],
                   uncertainty: "The finding is operator or tool supplied; verify raw counters or SEL." };
    first = bmc && bmc.reachable === true && bmc.stale === false ? "read_bmc_events" : "collect_edac";
  } else if (bmcLive && power?.state === "on" && video?.ok === true &&
             screen?.state === "error_screen" && (screen.stale === undefined || screen.stale === false) &&
             Array.isArray(screen.text_lines) && screen.text_lines.slice(0, 40).some((line) =>
               typeof line === "string" && ["no bootable device", "no bootable device found."].includes(line.trim().toLowerCase()))) {
    hypothesis = { cause: "boot_device", evidence: ["firmware reports no bootable device"],
                   uncertainty: "Check the event log before attributing this to boot order or storage." };
    first = "read_bmc_events";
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
