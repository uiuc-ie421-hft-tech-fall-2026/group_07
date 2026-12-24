const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/iscsi_luns.js"), "utf8");
const MiB = 1024 * 1024;

const listing = {
  configured: true, daemonRunning: true, portal: "192.168.66.1:3260", allowedInitiators: ["192.168.66.20"],
  maxLunBytes: 1024 * MiB,
  luns: [
    { name: "proxmox", size: 32 * 1024 * MiB, allocated: 3 * 1024 * MiB, exported: true, sessions: 1,
      target: "iscsi:192.168.66.1:::1:iqn.2026-12.lan.kvm-hub:proxmox" },
    { name: "spare", size: 512 * MiB, allocated: 0, exported: true, sessions: 0,
      target: "iscsi:192.168.66.1:::1:iqn.2026-12.lan.kvm-hub:spare" },
  ],
};

function pure() {
  const context = {};
  vm.runInNewContext(script, context);
  return context;
}

test("summary, rows and form checks describe the LUNs", () => {
  const { iscsiSummary, lunRows, validateLunForm, describeIscsiError } = pure();
  assert.deepEqual({ ...iscsiSummary(listing) }, { text: "2 LUNs", tone: "ok" });
  assert.equal(iscsiSummary({ configured: false }).text, "Not configured");
  assert.equal(iscsiSummary({ ...listing, daemonRunning: false }).tone, "fault");
  const rows = lunRows(listing);
  assert.deepEqual(rows.map((row) => [row.name, row.detail, row.deletable]), [
    ["proxmox", "32 GiB, 3.0 GiB written · 1 session open", false],
    ["spare", "512 MiB, 0 MiB written · idle", true],
  ]);
  assert.equal(validateLunForm("spare-2", 64, listing.maxLunBytes), "");
  assert.match(validateLunForm("Bad", 64), /lowercase/);
  assert.match(validateLunForm("ok", 8), /16 MiB/);
  assert.match(validateLunForm("ok", 2048, listing.maxLunBytes), /ISCSI_MAX_LUN_BYTES/);
  assert.match(describeIscsiError(403, { error: "forbidden" }), /Only an admin/);
  assert.equal(describeIscsiError(409, { error: "conflict", message: "in use" }), "in use");
});

async function harness({ role = "admin", replies = {} } = {}) {
  const ids = ["iscsi-status", "iscsi-details", "iscsi-lun-list", "iscsi-message", "refresh-boot-images"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  const inputs = [element("input"), element("input"), element("input"), element("button")];
  const form = Object.assign(element("form"), {
    elements: { name: { value: "" }, sizeMiB: { value: "512" }, bootEntry: { checked: true } },
    querySelectorAll: () => inputs,
  });
  nodes["iscsi-create-form"] = form;
  const calls = [];
  const document = documentDouble(nodes);
  const fetch = async (url, options = {}) => {
    const method = options.method || "GET";
    calls.push({ url, method, body: options.body ? JSON.parse(options.body) : undefined });
    const [status, payload] = replies[`${method} ${url}`] || [200, listing];
    return { ok: status < 300, status, json: async () => payload };
  };
  const context = { document, fetch, setInterval: () => 0, console, CustomEvent: CustomEventDouble,
                    prompt: () => "spare", encodeURIComponent };
  vm.runInNewContext(script, context);
  await document.ready();
  await settle();
  document.dispatchEvent(new CustomEventDouble("console:status", { detail: { me: { role } } }));
  return { nodes, form, inputs, calls };
}

test("an admin sees delete buttons only for idle LUNs and creates with a boot entry", async () => {
  const h = await harness({ replies: { "POST /api/iscsi/luns": [201, { lun: {}, image: { id: "x" } }] } });
  assert.equal(h.nodes["iscsi-status"].textContent, "2 LUNs");
  assert.match(h.nodes["iscsi-details"].textContent, /192\.168\.66\.20 may connect to 192\.168\.66\.1:3260/);
  const buttons = h.nodes["iscsi-lun-list"].children.map((item) => item.children.find((c) => c.tag === "button"));
  assert.deepEqual(buttons.map((button) => button.disabled), [true, false]);
  assert.ok(h.inputs.every((input) => !input.disabled));

  h.form.elements.name.value = "Bad Name";
  await h.form.listeners.submit({ preventDefault() {} });
  assert.match(h.nodes["iscsi-message"].textContent, /lowercase/);
  h.form.elements.name.value = "fresh";
  await h.form.listeners.submit({ preventDefault() {} });
  const post = h.calls.find((call) => call.method === "POST");
  assert.deepEqual(post.body, { name: "fresh", sizeMiB: 512, bootEntry: true });
  assert.equal(h.nodes["iscsi-message"].textContent, "Created fresh and added it to the boot menu.");
});

test("deleting asks for the name, then a confirm token, then sends it", async () => {
  const h = await harness({ replies: {
    "POST /api/auth/confirm": [200, { confirm_token: "t0ken" }],
    "DELETE /api/iscsi/luns/spare": [200, { deleted: "spare", removedImages: ["spare"] }],
  } });
  const spare = h.nodes["iscsi-lun-list"].children[1].children.find((c) => c.tag === "button");
  await spare.listeners.click();
  await settle();
  const sent = h.calls.filter((call) => call.method !== "GET").map((call) => [call.method, call.url, call.body]);
  assert.deepEqual(sent, [["POST", "/api/auth/confirm", { action: "iscsi_lun_delete" }],
                          ["DELETE", "/api/iscsi/luns/spare", { confirm_token: "t0ken" }]]);
  assert.equal(h.nodes["iscsi-message"].textContent, "Deleted spare and 1 boot entry.");
});

test("an operator sees the LUNs but cannot change them, and a missing setup says why", async () => {
  const h = await harness({ role: "operator" });
  assert.ok(h.nodes["iscsi-lun-list"].children.every((item) => !item.children.some((c) => c.tag === "button")));
  assert.ok(h.inputs.every((input) => input.disabled));
  const off = await harness({ replies: { "GET /api/iscsi/luns": [200, { configured: false, reason: "ISCSI_ENABLE is not 1", luns: [] }] } });
  assert.equal(off.nodes["iscsi-status"].textContent, "Not configured");
  assert.match(text(off.nodes["iscsi-details"]), /ISCSI_ENABLE is not 1\. See docs\/ISCSI\.md/);
  assert.ok(off.inputs.every((input) => input.disabled));
});

test("a LUN still served under another name says so and cannot be deleted while connected", () => {
  const { lunRows } = pure();
  const old = "iqn.2026-12.lan.old:disk";
  const base = { size: 16 * MiB, allocated: 0, target: "iscsi:x", servedAs: [old] };
  const rows = lunRows({ luns: [
    { ...base, name: "held", exported: false, sessions: 1 },
    { ...base, name: "both", exported: true, sessions: 0 },
  ] });
  assert.deepEqual(rows.map((row) => [row.detail, row.tone, row.deletable]), [
    [`16 MiB, 0 MiB written · still served as ${old} · 1 session open`, "warn", false],
    [`16 MiB, 0 MiB written · also served as ${old}`, "warn", true],
  ]);
});
