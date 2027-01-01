const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");
const { planStateLabel, planTone, itemStatusLabel, valueLabel, pendingLabel, sourceLine, recordPayload, changeLine,
  summaryLine, planActions } = require("../web/bios_optimize.js");

test("plan and item states read naturally", () => {
  assert.equal(planStateLabel("pending_reboot"), "Pending reset");
  assert.equal(planStateLabel("odd"), "odd");
  assert.equal(planTone("verified"), "ok");
  assert.equal(planStateLabel("apply_failed"), "Stopped");
  assert.equal(planTone("apply_failed"), "fault");
  assert.equal(planTone("awaiting_approval"), "warn");
  assert.equal(itemStatusLabel("unsupported"), "Not on this board");
  assert.equal(valueLabel("power_saving"), "power saving");
  assert.equal(valueLabel(null), "—");
  assert.equal(pendingLabel({ pending: "enabled", pending_raw: "Enabled" }), "enabled");
  assert.equal(pendingLabel({ pending: null, pending_raw: "FirmwareFutureValue" }),
    'unknown ("FirmwareFutureValue")');
  assert.equal(pendingLabel({}), "—");
});

test("the record form sends only the values a person picked", () => {
  assert.deepEqual(recordPayload({ vt_x: "enabled", vt_d: "", turbo: "disabled" }, " 2.3a ", ""),
    { settings: { vt_x: "enabled", turbo: "disabled" }, bios_version: "2.3a" });
});

test("sources, changes and summaries say what will happen", () => {
  assert.match(sourceLine({ source: "redfish", attribute_count: 120, registry: true, pending: { A: 1 } }),
    /Redfish BIOS attributes \(120 attributes, with its attribute registry\)\. 1 change\(s\) already pending/);
  assert.match(sourceLine({ source: "record", record: { recorded_by: "agent", recorded_at: 1800000000, reviewed: false } }),
    /nobody has confirmed them/);
  assert.equal(changeLine({ label: "VT-x", from: "disabled", to: "enabled", attribute: "ProcVirtualization",
    raw_from: "Disabled", raw_to: "Enabled" }), 'VT-x: disabled → enabled (ProcVirtualization: "Disabled" → "Enabled")');
  assert.match(changeLine({ label: "IPv4 PXE", to: "enabled", check_only: true }), /not recorded/);
  assert.match(summaryLine({ server: "x9", method: "checklist", changes: [{}], source: { kind: "record" } }),
    /follows the checklist/);
  assert.match(summaryLine({ server: "r", method: "redfish", changes: [{}, {}], source: { kind: "redfish" } }),
    /2 change\(s\).*next reset/);
  assert.match(summaryLine({ changes: [], source: { kind: "none" } }), /record them/);
});

test("plan cards offer only the actions their state allows", () => {
  const changes = [{ from: "disabled", to: "enabled" }];
  assert.deepEqual(planActions({ state: "awaiting_approval", method: "redfish", changes }), ["withdraw"]);
  assert.deepEqual(planActions({ state: "pending_reboot", method: "redfish", changes }), ["verify", "rollback"]);
  assert.deepEqual(planActions({ state: "approved", method: "checklist", changes }), ["verify", "rollback"]);
  assert.deepEqual(planActions({ state: "approved", method: "redfish", changes }), ["rollback"]);
  assert.deepEqual(planActions({ state: "declined", method: "checklist", changes }), []);
  assert.deepEqual(planActions({ state: "verified", method: "checklist", changes: [{ to: "enabled", check_only: true }] }),
    ["verify"]);
});

const script = fs.readFileSync(path.join(__dirname, "../web/bios_optimize.js"), "utf8");
const IDS = ["bios-error", "bios-mode-text", "bios-mode-toggle", "bios-server", "bios-profile", "bios-read",
  "bios-preview", "bios-profile-about", "bios-source", "bios-settings-body", "bios-record-body",
  "bios-record-version", "bios-record-note", "bios-record-save", "bios-record-status", "bios-plan-summary",
  "bios-plan-warnings", "bios-plan-body", "bios-plan-steps", "bios-propose", "bios-propose-status", "bios-plans"];

const STATE = {
  mode: { enabled: false, changed_by: null },
  settings: { vt_x: { label: "Intel VT-x", choices: ["enabled", "disabled"], aptio: { path: ["Advanced", "CPU Configuration"], item: "Intel Virtualization Technology" } } },
  profiles: { virtualization: { label: "Virtualization host", about: "Run virtual machines." } },
  servers: [{ name: "x9-lab", redfish_detected: false, record: null }],
  plans: [
    { id: "b0000000001", server: "x9-lab", profile: "virtualization", method: "checklist", state: "awaiting_approval",
      conversation: "0123456789ab", created_at: 1800000000, changes: [{ id: "vt_x", label: "Intel VT-x", from: "disabled", to: "enabled" }],
      warnings: [{ kind: "cmos_battery", severity: "high", text: "VBAT is low" }] },
    { id: "b0000000002", server: "x9-lab", profile: "virtualization", method: "checklist", state: "approved",
      created_at: 1800000000, changes: [{ id: "vt_x", label: "Intel VT-x", from: "disabled", to: "enabled" }],
      warnings: [], steps: [{ n: 1, kind: "precheck", text: "Open the console", how: null, check: null, done: false }] },
  ],
};

function page(responses) {
  const nodes = Object.fromEntries(IDS.map((id) => [id, element(id === "bios-server" || id === "bios-profile" ? "select" : "div")]));
  const document = documentDouble(nodes);
  const calls = [];
  vm.runInNewContext(script, {
    document,
    setTimeout() { return 1; },
    clearTimeout() {},
    fetch: async (url, options = {}) => {
      calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : undefined });
      const key = `${options.method || "GET"} ${url}`;
      const value = typeof responses[key] === "function" ? responses[key]() : responses[key];
      return { ok: value !== undefined, status: value !== undefined ? 200 : 404, json: async () => value || { error: "not found" } };
    },
  });
  return { nodes, document, calls };
}

// Every button rendered inside a node, depth first.
function buttons(node, found = []) {
  if (node.tag === "button") found.push(node);
  for (const child of node.children || []) buttons(child, found);
  return found;
}

function links(node, found = []) {
  if (node.tag === "a") found.push(node);
  for (const child of node.children || []) links(child, found);
  return found;
}

test("the page loads, previews a plan, and proposes it only while the mode is on", async () => {
  let enabled = false;
  const preview = () => ({ plan: { server: "x9-lab", method: "checklist", mode_enabled: enabled, source: { kind: "record" },
    changes: [{ id: "vt_x" }], items: [{ label: "Intel VT-x", current: "disabled", pending: "enabled",
      pending_raw: "Enabled", target: "enabled", status: "change", importance: "required",
      why: "Hypervisors need it." }], warnings: [{ severity: "high", text: "VBAT is low" }],
    notes: [], steps: [{ n: 1, text: "Open the console", how: ["Delete"], check: "Setup opens", done: false }] } });
  const { nodes, document, calls } = page({
    "GET /hub/api/bios": () => ({ ...STATE, mode: { enabled, changed_by: "alice" } }),
    "POST /hub/api/bios/servers/x9-lab/preview": preview,
    "POST /hub/api/bios/plans": { plan: { id: "b0000000003", state: "awaiting_approval" } },
    "PUT /hub/api/bios/mode": () => { enabled = true; return { mode: { enabled } }; },
    "POST /hub/api/bios/plans/b0000000002/step": { plan: {} },
  });
  await document.ready();
  await settle();
  assert.match(nodes["bios-mode-text"].textContent, /^Off/);
  assert.equal(nodes["bios-mode-toggle"].disabled, false);
  assert.equal(nodes["bios-server"].value, "x9-lab");
  assert.equal(nodes["bios-profile"].value, "virtualization");
  assert.equal(nodes["bios-profile-about"].textContent, "Run virtual machines.");
  const cards = nodes["bios-plans"].children;
  assert.equal(cards.length, 2);
  assert.equal(links(cards[0])[0].href, "/hub.html?conversation=0123456789ab");
  assert.match(text(cards[0]), /Waiting for approval/);
  assert.match(text(cards[0]), /VBAT is low/);
  const stepButton = buttons(cards[1]).find((b) => b.textContent === "Mark done");
  await stepButton.listeners.click();
  await settle();
  const step = calls.find((c) => c.url.endsWith("/step"));
  assert.deepEqual(step.body, { step: 1, done: true });

  await nodes["bios-preview"].listeners.click();
  assert.deepEqual(calls.find((c) => c.url.endsWith("/preview")).body, { profile: "virtualization" });
  assert.match(nodes["bios-plan-summary"].textContent, /1 change\(s\) for x9-lab/);
  assert.match(text(nodes["bios-plan-body"]), /Intel VT-x \| disabled \| enabled \| enabled \| Change/);
  assert.equal(nodes["bios-plan-warnings"].children[0].dataset.severity, "high");
  assert.equal(nodes["bios-plan-steps"].hidden, false);
  assert.equal(nodes["bios-propose"].disabled, true);
  assert.match(nodes["bios-propose-status"].textContent, /Turn BIOS optimize mode on/);

  await nodes["bios-mode-toggle"].listeners.click();
  assert.deepEqual(calls.find((c) => c.method === "PUT").body, { enabled: true });
  assert.match(nodes["bios-mode-text"].textContent, /^On \(turned on by alice\)/);
  await nodes["bios-preview"].listeners.click();
  assert.equal(nodes["bios-propose"].disabled, false);
  await nodes["bios-propose"].listeners.click();
  assert.deepEqual(calls.find((c) => c.url === "/hub/api/bios/plans" && c.method === "POST").body,
    { server: "x9-lab", profile: "virtualization" });
  assert.match(nodes["bios-propose-status"].textContent, /b0000000003 is waiting for an admin's approval/);
});

test("reading settings fills the table and the record form, and a record posts only chosen values", async () => {
  const { nodes, document, calls } = page({
    "GET /hub/api/bios": STATE,
    "GET /hub/api/bios/servers/x9-lab/settings": { server: "x9-lab", source: "record",
      record: { id: "r1", recorded_by: "bob", recorded_at: 1800000000, reviewed: true, bios_version: "2.3a",
        settings: { vt_x: "disabled" } }, settings: { vt_x: { status: "recorded", value: "disabled" } } },
    "POST /hub/api/bios/servers/x9-lab/record": { record: { id: "r2", settings: { vt_x: "enabled" } } },
  });
  await document.ready();
  await settle();
  await nodes["bios-read"].listeners.click();
  assert.match(nodes["bios-source"].textContent, /From a record by bob .* BIOS 2\.3a\./);
  assert.match(text(nodes["bios-settings-body"]), /Intel VT-x \| disabled \| — \| recorded/);
  const select = nodes["bios-record-body"].children[0].children[1].children[0];
  assert.equal(select.value, "disabled");
  select.value = "enabled";
  nodes["bios-record-version"].value = "2.3a";
  await nodes["bios-record-save"].listeners.click();
  const posted = calls.find((c) => c.method === "POST" && c.url.endsWith("/record"));
  assert.deepEqual(posted.body, { settings: { vt_x: "enabled" }, bios_version: "2.3a" });
  assert.match(nodes["bios-record-status"].textContent, /Saved record r2 \(1 settings\)/);
});

test("Redfish settings render current and pending side by side without calling pending applied", async () => {
  const { nodes, document } = page({
    "GET /hub/api/bios": STATE,
    "GET /hub/api/bios/servers/x9-lab/settings": { server: "x9-lab", source: "redfish", attribute_count: 1,
      registry: true, pending: { ProcVirtualization: "Enabled" },
      settings: { vt_x: { status: "found", value: "disabled", attribute: "ProcVirtualization", raw: "Disabled",
        pending: "enabled", pending_raw: "Enabled" } } },
  });
  await document.ready();
  await settle();
  await nodes["bios-read"].listeners.click();
  const rendered = text(nodes["bios-settings-body"]);
  assert.match(rendered, /Intel VT-x \| disabled \| enabled \| ProcVirtualization = "Disabled"; pending "Enabled"/);
  assert.doesNotMatch(rendered, /applied/i);
});

test("an API error is shown, not thrown", async () => {
  const { nodes, document } = page({});
  await document.ready();
  await settle();
  assert.equal(nodes["bios-error"].hidden, false);
  assert.match(nodes["bios-error"].textContent, /not found/);
});

// ---- the dropdowns change under what is on screen ---------------------------------------------

// Two servers, two profiles. `hold(url)` keeps that request's reply back until it is released.
async function twoServers() {
  const nodes = {};
  const document = documentDouble(nodes);
  document.getElementById = (id) => (nodes[id] ||= element(id === "bios-server" || id === "bios-profile" ? "select" : "div"));
  const posts = [];
  const held = new Map();
  const releases = [];
  const data = { ...STATE, mode: { enabled: true }, plans: [], servers: [{ name: "x9" }, { name: "x10" }],
    profiles: { p: { label: "P", about: "" }, q: { label: "Q", about: "" } } };
  const bodies = {
    "/hub/api/bios": data,
    "/hub/api/bios/servers/x9/settings": { server: "x9", source: "record",
      record: { settings: { vt_x: "disabled" } }, settings: {} },
    "/hub/api/bios/servers/x9/preview": { plan: { server: "x9", method: "checklist", mode_enabled: true,
      source: { kind: "record" }, changes: [{ id: "vt_x" }], items: [] } },
    "/hub/api/bios/servers/x9/record": { record: { id: "r2", settings: { vt_x: "disabled" } } },
    "/hub/api/bios/plans": { plan: { id: "b1", state: "awaiting_approval" } },
  };
  vm.runInNewContext(script, {
    document, setTimeout: () => 1, clearTimeout() {},
    fetch: async (url, options = {}) => {
      if (options.method === "POST") posts.push({ url, body: JSON.parse(options.body) });
      const answer = () => {
        const body = held.get(url)?.body || bodies[url];
        return { ok: Boolean(body) && !body.error, status: body && !body.error ? 200 : 500, json: async () => body || {} };
      };
      if (held.has(url)) return new Promise((resolve) => releases.push(() => resolve(answer())));
      return answer();
    },
  });
  await document.ready();
  await settle();
  return {
    nodes, posts, data,
    hold: (url, body) => held.set(url, { body }),
    async release() { releases.splice(0).forEach((go) => go()); await settle(); await settle(); },
    select(id, value) { nodes[id].value = value; nodes[id].listeners.change?.({ target: nodes[id] }); },
    async click(id) { nodes[id].listeners.click(); await settle(); await settle(); },
    planPosts: () => posts.filter((post) => post.url === "/hub/api/bios/plans"),
  };
}

test("changing the server or profile drops the preview, and nothing else can be proposed", async () => {
  for (const [id, value] of [["bios-server", "x10"], ["bios-profile", "q"]]) {
    const p = await twoServers();
    await p.click("bios-preview");
    assert.equal(p.nodes["bios-propose"].disabled, false);
    p.select(id, value);
    assert.equal(p.nodes["bios-propose"].disabled, true);
    assert.doesNotMatch(p.nodes["bios-plan-summary"].textContent, /x9/);
    await p.click("bios-mode-toggle");  // reloads the page's data
    assert.equal(p.nodes["bios-propose"].disabled, true);
    await p.click("bios-propose");
    assert.deepEqual(p.planPosts(), []);
  }
});

test("a proposal posts the previewed server and profile", async () => {
  const p = await twoServers();
  await p.click("bios-preview");
  p.nodes["bios-server"].value = "x10";  // moved without a change event
  await p.click("bios-propose");
  assert.deepEqual(p.planPosts().map((post) => post.body), [{ server: "x9", profile: "p" }]);
});

test("a refused proposal for a left selection does not re-enable Propose", async () => {
  const p = await twoServers();
  await p.click("bios-preview");
  p.hold("/hub/api/bios/plans", { error: "refused" });
  await p.click("bios-propose");
  p.select("bios-server", "x10");
  await p.release();
  assert.equal(p.nodes["bios-propose"].disabled, true);
  assert.doesNotMatch(p.nodes["bios-error"].textContent, /refused/);
});

test("changing the server clears the settings and record form, which are never saved onto another server", async () => {
  const p = await twoServers();
  await p.click("bios-read");
  p.nodes["bios-record-version"] = Object.assign(element("input"), { value: "2.3a" });
  p.select("bios-server", "x10");
  assert.equal(p.nodes["bios-settings-body"].children.length, 0);
  assert.equal(p.nodes["bios-record-body"].children.length, 0);
  assert.equal(p.nodes["bios-record-version"].value, "");
  await p.click("bios-record-save");
  assert.deepEqual(p.posts, []);
  assert.match(p.nodes["bios-record-status"].textContent, /Read this server's settings first/);
});

test("late replies and errors for a left server are dropped", async () => {
  const replies = [
    ["bios-read", "/hub/api/bios/servers/x9/settings"],
    ["bios-read", "/hub/api/bios/servers/x9/settings", { error: "BMC timed out" }],
    ["bios-preview", "/hub/api/bios/servers/x9/preview"],
    ["bios-preview", "/hub/api/bios/servers/x9/preview", { error: "BMC timed out" }],
  ];
  for (const [button, url, body] of replies) {
    const p = await twoServers();
    p.hold(url, body);
    await p.click(button);
    p.select("bios-server", "x10");
    await p.release();
    assert.equal(p.nodes["bios-settings-body"].children.length, 0);
    assert.equal(p.nodes["bios-record-body"].children.length, 0);
    assert.doesNotMatch(p.nodes["bios-plan-summary"].textContent, /x9/);
    assert.equal(p.nodes["bios-propose"].disabled, true);
    assert.doesNotMatch(p.nodes["bios-error"].textContent, /timed out/);
  }
});

test("a server that disappears from the list takes its preview with it", async () => {
  const p = await twoServers();
  await p.click("bios-preview");
  p.data.servers = [{ name: "x10" }];
  // Unlike the double, a <select> loses its value when its options are replaced.
  const server = p.nodes["bios-server"];
  server.replaceChildren = (...options) => {
    server.children = options;
    let value = "";
    Object.defineProperty(server, "value", { configurable: true, get: () => value,
      set: (next) => { value = options.some((o) => o.value === next) ? next : ""; } });
  };
  await p.click("bios-mode-toggle");
  assert.equal(server.value, "x10");
  assert.equal(p.nodes["bios-propose"].disabled, true);
  await p.click("bios-propose");
  assert.deepEqual(p.planPosts(), []);
});
