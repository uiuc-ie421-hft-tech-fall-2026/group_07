// INV05: the pure reconciliation of imported clock/EDAC history. No browser, no hub.
const assert = require("node:assert/strict");
const test = require("node:test");

const { reconcileEdacHistory } = require("../../web/edac_finding.js");
const { orderClockHistory } = require("../../web/clock_observations_ui.js");

function edac(machine, observedAt, corrected, uncorrected = 0, status = "observed") {
  return { machine_id: machine, source: "linux_edac", observed_at: observedAt, status,
           controllers: status === "observed"
             ? [{ id: "mc0", corrected, uncorrected, dimms: [{ id: "dimm0", label: "A2", corrected, uncorrected }] }]
             : [] };
}

test("counts 5, 5, 7, 1 read as no event, a rise of two, then a reset boundary", () => {
  const { sequences } = reconcileEdacHistory([
    edac("t1", "2026-12-01T00:00:00Z", 5),
    edac("t1", "2026-12-02T00:00:00Z", 5),
    edac("t1", "2026-12-03T00:00:00Z", 7),
    edac("t1", "2026-12-04T00:00:00Z", 1),
  ]);
  const entries = sequences[0].entries;
  assert.equal(entries[0].derived.length, 0, "the first sample has no baseline");
  assert.equal(entries[1].derived.length, 0, "5 to 5 is no new event");
  assert.equal(entries[2].derived.length, 1);
  assert.equal(entries[2].derived[0].delta, 2, "5 to 7 is a rise of two");
  assert.equal(entries[2].derived[0].kind, "corrected");
  assert.equal(entries[3].derived.length, 0, "nothing is derived across the reset");
  assert.equal(entries[3].boundaries.length, 1, "7 down to 1 is a reset boundary, not negative errors");
  assert.match(entries[3].boundaries[0], /reset boundary/);
});

test("a counter reset re-baselines: the sample after it is compared to the post-reset count", () => {
  const { sequences } = reconcileEdacHistory([
    edac("t1", "2026-12-01T00:00:00Z", 7),
    edac("t1", "2026-12-02T00:00:00Z", 1),
    edac("t1", "2026-12-03T00:00:00Z", 3),
  ]);
  const entries = sequences[0].entries;
  assert.equal(entries[1].boundaries.length, 1);
  assert.equal(entries[2].derived.length, 1);
  assert.equal(entries[2].derived[0].delta, 2, "3 minus the post-reset 1, never minus the pre-reset 7");
});

test("out-of-order input is sorted before anything is derived", () => {
  const { sequences } = reconcileEdacHistory([
    edac("t1", "2026-12-03T00:00:00Z", 7),
    edac("t1", "2026-12-01T00:00:00Z", 5),
    edac("t1", "2026-12-02T00:00:00Z", 5),
  ]);
  assert.deepEqual(sequences[0].entries.map((entry) => entry.observed_at.slice(8, 10)), ["01", "02", "03"]);
  assert.equal(sequences[0].entries[2].derived[0].delta, 2);
});

test("another target with the same locator never joins the sequence", () => {
  const { sequences } = reconcileEdacHistory([
    edac("x9", "2026-12-01T00:00:00Z", 2),
    edac("x10", "2026-12-02T00:00:00Z", 9),
    edac("x9", "2026-12-03T00:00:00Z", 4),
  ]);
  assert.equal(sequences.length, 2);
  const x9 = sequences.find((sequence) => sequence.machine_id === "x9");
  assert.equal(x9.entries.length, 2);
  assert.equal(x9.entries[1].derived[0].delta, 2, "the x9 delta is 2→4; x10's 9 never enters it");
  const x10 = sequences.find((sequence) => sequence.machine_id === "x10");
  assert.equal(x10.entries[0].derived.length, 0, "x10 has no baseline of its own");
});

test("an unavailable observation measures nothing and breaks comparability across the gap", () => {
  const { sequences } = reconcileEdacHistory([
    edac("t1", "2026-12-01T00:00:00Z", 5),
    edac("t1", "2026-12-02T00:00:00Z", 0, 0, "unavailable"),
    edac("t1", "2026-12-03T00:00:00Z", 5),
  ]);
  const entries = sequences[0].entries;
  assert.match(entries[1].boundaries[0], /unavailable/);
  assert.equal(entries[2].derived.length, 0,
    "5 before the gap and 5 after it derive nothing: the machine may have rebooted inside it");
});

test("uncorrected rises are derived separately and unreadable counters derive nothing", () => {
  const first = edac("t1", "2026-12-01T00:00:00Z", 0, 1);
  const second = edac("t1", "2026-12-02T00:00:00Z", 0, 3);
  second.controllers[0].dimms[0].corrected = null;
  first.controllers[0].dimms[0].corrected = null;
  const { sequences } = reconcileEdacHistory([first, second]);
  assert.equal(sequences[0].entries[1].derived.length, 1);
  assert.equal(sequences[0].entries[1].derived[0].kind, "uncorrected");
  assert.equal(sequences[0].entries[1].derived[0].delta, 2);
});


test("a rise on one counter with a fall on the other is a reset, not new errors", () => {
  // The reboot zeroed uncorrected while corrected kept climbing in the new boot: deriving the
  // corrected rise would subtract a pre-reboot baseline from a post-reboot count.
  const before = edac("t1", "2026-12-01T00:00:00Z", 5, 4);
  const after = edac("t1", "2026-12-02T00:00:00Z", 7, 0);
  const { sequences } = reconcileEdacHistory([before, after]);
  const entry = sequences[0].entries[1];
  assert.equal(entry.derived.length, 0, "no increase is derivable once any counter fell");
  assert.equal(entry.boundaries.length, 1);
  assert.match(entry.boundaries[0], /reset boundary/);
});

test("records that are not rescue EDAC observations are excluded", () => {
  const { sequences } = reconcileEdacHistory([
    edac("t1", "2026-12-01T00:00:00Z", 1),
    { machine_id: "t1", source: "linux_ptp_sysfs", observed_at: "2026-12-02T00:00:00Z" },
    { observed_at: "2026-12-03T00:00:00Z" },
  ]);
  assert.equal(sequences.length, 1);
  assert.equal(sequences[0].entries.length, 1);
});

test("clock history renders newest first, unavailable distinct from discovered, never measured", () => {
  const entries = orderClockHistory([
    { machine_id: "t1", source: "linux_ptp_sysfs", observed_at: "2026-12-01T00:00:00Z",
      clocks: [{ id: "ptp0", name: "eth0 PHC" }] },
    { machine_id: "t1", source: "linux_ptp_sysfs", observed_at: "2026-12-03T00:00:00Z", clocks: [] },
    { machine_id: "t2", source: "linux_ptp_sysfs", observed_at: "2026-12-02T00:00:00Z",
      clocks: [{ id: "ptp1" }], recorded_by: "rescue_block" },
  ]);
  assert.deepEqual(entries.map((entry) => entry.observed_at.slice(8, 10)), ["03", "02", "01"]);
  assert.equal(entries[0].state, "unavailable", "no devices is unavailable, not a zero offset");
  assert.equal(entries[1].state, "discovered");
  assert.equal(entries[1].recorded_by, "rescue_block");
  for (const entry of entries) assert.equal(entry.measured, null, "discovery never becomes a measurement");
});

test("clock entries from other sources or without identity are excluded", () => {
  const entries = orderClockHistory([
    { machine_id: "t1", source: "linux_edac", observed_at: "2026-12-01T00:00:00Z", clocks: [] },
    { source: "linux_ptp_sysfs", observed_at: "2026-12-02T00:00:00Z", clocks: [] },
  ]);
  assert.equal(entries.length, 0);
});
