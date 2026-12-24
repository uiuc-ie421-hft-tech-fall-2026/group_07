// The server information panel (PAR11): per-domain states, generation-tracked replies so a
// slow answer for server A can never render in server B's panel, denial states for revoked or
// insufficient roles, and field extraction that never passes unknown driver keys through.
const test = require("node:test");
const assert = require("node:assert/strict");
const { rowsFor, settle, createController, renderSection, mount, DOMAINS } = require("../web/server_info.js");
const { element, text, documentDouble, settle: settleDom } = require("./dom_double.cjs");

const domain = (key) => DOMAINS.find((d) => d.key === key);

test("boot rows separate device, persistence and consumed overrides", () => {
  assert.deepEqual(rowsFor("boot", { server: "x9-lab", device: "cdrom", persistent: false, efi: true, valid: true }), [
    ["Device", "cdrom"], ["Persistent", "no, one-time"], ["EFI", "yes"],
  ]);
  const consumed = rowsFor("boot", { device: "none", persistent: true, efi: false, valid: false });
  assert.ok(consumed.some(([label, value]) => label === "Valid" && /consumed/.test(value)));
  // An unmapped device label stays visible but unknown; extra driver keys do not render.
  const rows = rowsFor("boot", { device: null, device_label: "Force PXE", persistent: true, efi: false, secret: "x" });
  assert.match(rows[0][1], /^unknown/);
  assert.ok(!JSON.stringify(rows).includes("secret"));
});

test("network and users rows are built field by field", () => {
  const network = rowsFor("network", { lan: { ipv4: { address: "192.0.2.10", address_source: "Static Address" },
    "MAC Address": "00:25:90:aa:bb:cc", gateways: { default_ip: "192.0.2.1" } }, interface_mode: { mode: "dedicated", code: 1 },
    users: [{ name: "should-not-leak" }] });
  assert.deepEqual(network, [
    ["IPv4", "192.0.2.10 (static address)"], ["MAC", "00:25:90:aa:bb:cc"],
    ["Gateway", "192.0.2.1"], ["Interface mode", "dedicated"],
  ]);
  assert.ok(!JSON.stringify(network).includes("should-not-leak"));
  const users = rowsFor("users", { users: [{ id: 2, name: "ADMIN", privilege: "ADMINISTRATOR", callin: true },
    { id: 3, name: "auditor", privilege: "USER", callin: false, password_hash: "never" }] });
  assert.deepEqual(users, [["ADMIN", "ADMINISTRATOR"], ["auditor", "USER"]]);
  assert.ok(!JSON.stringify(users).includes("never"));
});

test("fan rows label readback apart from last-requested and carry ownership in words", () => {
  const rows = rowsFor("fans", {
    mode: "standard",
    zones: [
      { zone: 0, percent: 40 },
      { zone: 1, percent: 55, note: "X9 BMCs cannot report the duty; this is the last value this hub set, if any" },
      { zone: 2, percent: null, note: "refused" },
    ],
    fans: [
      { name: "FAN1", kind: "fan", value: 3375, units: "RPM", status: "ok" },
      { name: "FANA", kind: "fan", value: null, status: "critical" },
    ],
    ownership: { probe: "reached", controlled: true },
  });
  assert.deepEqual(rows, [
    ["Mode", "standard (readback)"],
    ["Zone 0 duty", "40% (readback)"],
    ["Zone 1 duty", "55% (last requested, not readback)"],
    ["Zone 2 duty", "unknown — the BMC cannot report it"],
    ["Automatic controller", "owns this target — manual writes would compete"],
    ["FAN1", "3375 RPM"],
    ["FANA", "unavailable — critical"],
  ]);
  const unknown = rowsFor("fans", { mode: "full", zones: [], fans: [], ownership: { probe: "unreachable", controlled: null } });
  assert.ok(unknown.some(([label, value]) => label === "Automatic controller" && value.includes("ownership unknown")));
  const missing = rowsFor("fans", { mode: "full", zones: [], fans: { error: "timeout" }, ownership: { probe: "reached", controlled: false } });
  assert.ok(missing.some(([label, value]) => label === "Fan sensors" && value.includes("no thermal evidence")));
});

test("settle explains denials and permanent incapability differently", () => {
  assert.equal(settle(domain("users"), 403, null).error, "requires the admin role");
  assert.equal(settle(domain("network"), 403, null).error, "requires the operator role");
  assert.equal(settle(domain("boot"), 403, null).error, "not permitted for this account");
  assert.equal(settle(domain("boot"), 401, null).state, "denied");
  assert.equal(settle(domain("network"), 409, { error: "driver unsupported" }).state, "unsupported");
  assert.equal(settle(domain("boot"), 404, null).error, "server is no longer configured");
  assert.equal(settle(domain("boot"), 503, null).state, "error");
  const empty = settle(domain("system"), 200, {});
  assert.equal(empty.state, "empty");
  assert.equal(settle(domain("system"), 200, { fru: { "Product Name": "X9DRi" } }).state, "ok");
  // the inventory shape the driver actually returns: fru and bmc blocks, not top-level keys
  const system = rowsFor("system", { server: "x9-lab", fru: { "Product Manufacturer": "Supermicro",
    "Product Name": "X9DRi-LN4+", "Product Serial": "S123456" }, bmc: { "Firmware Revision": "3.91" } });
  assert.deepEqual(system, [["Machine", "Supermicro X9DRi-LN4+"], ["Serial", "S123456"], ["BMC firmware", "3.91"]]);
  // manufacturer without a product name keeps the board model visible instead of dropping it
  const partial = rowsFor("system", { fru: { "Product Manufacturer": "Supermicro", "Board Product": "X9DRi-LN4+" } });
  assert.deepEqual(partial, [["Machine", "Supermicro / X9DRi-LN4+"]]);
  assert.deepEqual(rowsFor("system", { fru: { "Product Manufacturer": "Supermicro", "Product Name": "X9", "Board Product": "X9DRi" } }),
    [["Machine", "Supermicro X9 / X9DRi"]]);
  // a factory-default board placeholder never dilutes or impersonates a machine identifier
  assert.deepEqual(rowsFor("system", { fru: { "Product Name": "X9DRi", "Board Product": "To be filled by O.E.M." } }),
    [["Machine", "X9DRi"]]);
  assert.deepEqual(rowsFor("system", { fru: { "Board Product": "To Be Filled By O.E.M." } }), []);
});

test("a slow reply for server A never lands in server B's panel", async () => {
  const pending = new Map();
  const fetchJson = (path) => new Promise((resolve) => pending.set(path, resolve));
  const controller = createController({ fetchJson });
  controller.select("server-a");
  controller.select("server-b");
  // server-a's users read resolves last, after the switch. Every A reply must be dropped.
  for (const [path, resolve] of [...pending]) {
    if (path.includes("server-a")) resolve({ status: 200, body: { users: [{ id: 2, name: "A-ADMIN", privilege: "ADMINISTRATOR" }] } });
  }
  await settleDom();
  assert.equal(controller.state.server, "server-b");
  assert.equal(controller.state.domains.users.state, "loading");
  assert.ok(!JSON.stringify(controller.state.domains).includes("A-ADMIN"));
  // B's own reply does land.
  for (const [path, resolve] of [...pending]) {
    if (path.includes("users")) resolve({ status: 200, body: { users: [{ id: 2, name: "B-ADMIN", privilege: "ADMINISTRATOR" }] } });
  }
  await settleDom();
  assert.equal(controller.state.domains.users.state, "ok");
  assert.deepEqual(controller.state.domains.users.rows, [["B-ADMIN", "ADMINISTRATOR"]]);
});

test("one failed domain cannot blank the others", async () => {
  const replies = {
    "inventory/bmc/x9-lab": { status: 200, body: { fru: { "Product Name": "X9DRi", "Product Serial": "S123" } } },
    "bmc/x9-lab/boot-device": { status: 503, body: null },
    "bmc/x9-lab/network": { status: 403, body: null },
    "bmc/x9-lab/users": { status: 403, body: null },
    "bmc/x9-lab/fan-status": { status: 200, body: { mode: "standard", zones: [{ zone: 0, percent: 30 }], fans: [{ name: "FAN1", kind: "fan", value: 1000, units: "RPM", status: "ok" }], ownership: { probe: "reached", controlled: false } } },
  };
  const controller = createController({ fetchJson: async (path) => replies[path] });
  controller.select("x9-lab");
  await settleDom();
  assert.equal(controller.state.domains.system.state, "ok");
  assert.equal(controller.state.domains.boot.state, "error");
  assert.equal(controller.state.domains.network.state, "denied");
  assert.equal(controller.state.domains.users.state, "denied");
  assert.equal(controller.state.domains.fans.state, "ok");
});

test("a revoked admin session replaces user rows with the denial, never keeps them", async () => {
  let usersReply = { status: 200, body: { users: [{ id: 2, name: "ADMIN", privilege: "ADMINISTRATOR" }] } };
  const controller = createController({ fetchJson: async (path) => path.includes("users") ? usersReply : { status: 200, body: {} } });
  controller.select("x9-lab");
  await settleDom();
  assert.equal(controller.state.domains.users.rows.length, 1);
  usersReply = { status: 403, body: null };  // role revoked; the hub now refuses
  controller.select("x9-lab");  // refresh: same server, new generation
  await settleDom();
  assert.equal(controller.state.domains.users.state, "denied");
  assert.equal(controller.state.domains.users.rows.length, 0);
  assert.ok(!JSON.stringify(controller.state.domains.users).includes("ADMINISTRATOR"));
});

test("the panel renders one section per domain with independent states and refresh", () => {
  const mountPoint = element("div");
  const document = documentDouble({ "server-info-panel": mountPoint });
  const controller = createController({ fetchJson: async () => ({ status: 503, body: null }) });
  mount(document, mountPoint, controller);
  assert.equal(mountPoint.hidden, true);
  controller.select("x9-lab");
  assert.equal(mountPoint.hidden, false);
  const rendered = text(mountPoint);
  assert.match(rendered, /Server information/);
  assert.match(rendered, /Boot override/);
  assert.match(rendered, /Loading…/);
  const refresh = mountPoint.children[0].children[1];
  assert.equal(refresh.tag, "button");
  assert.equal(refresh.getAttribute("aria-label"), "Refresh server information");
  assert.equal(typeof refresh.listeners.click, "function");
});

test("denied and error states render as bounded notes, not raw errors", async () => {
  const mountPoint = element("div");
  const document = documentDouble({ "server-info-panel": mountPoint });
  const controller = createController({ fetchJson: async (path) =>
    path.includes("users") ? { status: 403, body: null } : { status: 0, body: null } });
  mount(document, mountPoint, controller);
  controller.select("x9-lab");
  await settleDom();
  const rendered = text(mountPoint);
  assert.match(rendered, /requires the admin role/);
  assert.match(rendered, /read failed/);
  assert.ok(!/undefined|null|\[object/.test(rendered));
});

// ---- PAR12: controlled boot editing ---------------------------------------------------------

const { reviewedFrom, readbackNote, bootEditForm, canEditBoot } = require("../web/server_info.js");

function bootPage({ bootBody, canControl = true, fleetServer = { host: "192.0.2.10", endpoint: { ipmi_port: 6623 } } } = {}) {
  const mountPoint = element("div");
  const document = documentDouble({ "server-info-panel": mountPoint });
  const posts = [];
  const boot = bootBody === undefined ? { device: "pxe", device_label: "Force PXE", persistent: false, efi: false, valid: true } : bootBody;
  const controller = createController({ fetchJson: async (path, options) => {
    if (options && options.method === "POST") { posts.push([path, JSON.parse(options.body)]); return bootPage.reply; }
    if (path.includes("boot-device")) return { status: 200, body: boot };
    return { status: 200, body: {} };
  } });
  const confirmMessages = [];
  const root = { kvmCanControl: canControl, kvmFleetServers: { "x9-lab": fleetServer },
    confirm: (message) => { confirmMessages.push(message); return root.answer; }, answer: true };
  mount(document, mountPoint, controller, { root });
  return { mountPoint, controller, posts, confirmMessages, root, document };
}


function fanPage({ fanBody, canControl = true, fleetServer = { host: "192.0.2.10", endpoint: { ipmi_port: 6623 } } } = {}) {
  const mountPoint = element("div");
  const document = documentDouble({ "server-info-panel": mountPoint });
  const posts = [];
  const fans = fanBody === undefined ? {
    mode: "standard", modes: ["standard", "full", "optimal"],
    zones: [{ zone: 0, percent: 40 }, { zone: 1, percent: 55, note: "last value this hub set" }],
    fans: [{ name: "FAN1", kind: "fan", value: 3375, units: "RPM", status: "ok" }],
    ownership: { probe: "reached", controlled: false },
    writes: { mode: { eligible: true, reasons: [] }, duty: { eligible: true, reasons: [] } },
  } : fanBody;
  const controller = createController({ fetchJson: async (path, options) => {
    if (options && options.method === "POST") { posts.push([path, JSON.parse(options.body)]); return fanPage.reply; }
    if (path.includes("fan-status")) return { status: 200, body: fans };
    return { status: 200, body: {} };
  } });
  const confirmMessages = [];
  const root = { kvmCanControl: canControl, kvmFleetServers: { "x9-lab": fleetServer },
    confirm: (message) => { confirmMessages.push(message); return root.answer; }, answer: true };
  mount(document, mountPoint, controller, { root });
  return { mountPoint, controller, posts, confirmMessages, root, document };
}

function findForm(node, className) {
  if (node.className === className) return node;
  for (const child of node.children) { const hit = findForm(child, className); if (hit) return hit; }
  return null;
}

test("fan controls post the reviewed echo and target-bound confirmation", async () => {
  const page = fanPage();
  fanPage.reply = { status: 200, body: { readback: { mode: "full" } } };
  page.controller.select("x9-lab");
  await settleDom();
  const form = findForm(page.mountPoint, "server-info-fan-edit");
  assert.ok(form, "the fan controls render under a successful read");
  const modeSelect = form.children[0].children[0];
  modeSelect.value = "full";
  const modeButton = form.children.filter((child) => child.tag === "button")[0];
  assert.equal(modeButton.disabled, false);
  modeButton.listeners.click();
  await settleDom();
  await settleDom();
  assert.equal(page.posts.length, 1);
  const [path, body] = page.posts[0];
  assert.equal(path, "bmc/x9-lab/fan-mode");
  assert.equal(body.mode, "full");
  assert.deepEqual(body.confirm, { server: "x9-lab", host: "192.0.2.10", endpoint: { ipmi_port: 6623 }, mode: "full" });
  assert.equal(body.reviewed.mode, "standard");
  assert.deepEqual(body.reviewed.zones, [{ zone: 0, percent: 40 }, { zone: 1, percent: 55 }]);
  assert.match(page.confirmMessages[0], /fan mode of x9-lab to full/);
  assert.match(page.confirmMessages[0], /never powers the server off/);
});

test("fan duty posts zone and percent; a declined confirmation sends nothing", async () => {
  const page = fanPage();
  fanPage.reply = { status: 200, body: { readback: { mode: "full" } } };
  page.controller.select("x9-lab");
  await settleDom();
  const form = findForm(page.mountPoint, "server-info-fan-edit");
  const dutyButton = form.children.filter((child) => child.tag === "button")[1];
  const zoneSelect = form.children[2].children[0];
  const percent = form.children[2].children[1];
  zoneSelect.value = "1";
  percent.value = "65";
  page.root.answer = false;  // operator declines: nothing may be sent
  dutyButton.listeners.click();
  await settleDom();
  assert.equal(page.posts.length, 0);
  page.root.answer = true;
  dutyButton.listeners.click();
  await settleDom();
  await settleDom();
  assert.equal(page.posts.length, 1);
  const [path, body] = page.posts[0];
  assert.equal(path, "bmc/x9-lab/fan-duty");
  assert.deepEqual(body.confirm, { server: "x9-lab", host: "192.0.2.10", endpoint: { ipmi_port: 6623 }, zone: 1, percent: 65 });
});

test("ineligible fan writes render dead with the gateway's own reasons", async () => {
  const page = fanPage({ fanBody: {
    mode: "full", modes: ["standard", "full"], zones: [{ zone: 0, percent: 80 }],
    fans: [{ name: "FAN1", kind: "fan", value: 9000, units: "RPM", status: "ok" }],
    ownership: { probe: "reached", controlled: true },
    writes: { mode: { eligible: false, reasons: ["the automatic fan controller owns this target; a manual write would compete with it"] },
              duty: { eligible: false, reasons: ["the automatic fan controller owns this target; a manual write would compete with it"] } },
  } });
  page.controller.select("x9-lab");
  await settleDom();
  const form = findForm(page.mountPoint, "server-info-fan-edit");
  assert.ok(form);
  const buttons = form.children.filter((child) => child.tag === "button");
  assert.equal(buttons[0].disabled, true);
  assert.equal(buttons[1].disabled, true);
  assert.match(buttons[0].title, /compete/);
  buttons[0].listeners.click();
  await settleDom();
  assert.equal(page.posts.length, 0, "a dead control sends nothing even when clicked");
  assert.match(text(page.mountPoint), /owns this target/);
});

test("viewers never see fan controls; ambiguous ownership deads them", async () => {
  const viewerPage = fanPage({ canControl: false });
  viewerPage.controller.select("x9-lab");
  await settleDom();
  assert.equal(findForm(viewerPage.mountPoint, "server-info-fan-edit"), null);
  const unknown = fanPage({ fanBody: {
    mode: "standard", modes: ["standard"], zones: [{ zone: 0, percent: null }],
    fans: [], ownership: { probe: "unreachable", controlled: null },
    writes: { mode: { eligible: false, reasons: ["the fan controller's ownership is unknown (its sidecar did not answer)"] },
              duty: { eligible: false, reasons: ["the fan controller's ownership is unknown (its sidecar did not answer)"] } },
  } });
  unknown.controller.select("x9-lab");
  await settleDom();
  const form = findForm(unknown.mountPoint, "server-info-fan-edit");
  const buttons = form.children.filter((child) => child.tag === "button");
  assert.equal(buttons[0].disabled, true);
  assert.match(buttons[0].title, /ownership is unknown/);
});

test("the boot editor applies once with the reviewed echo and readback comparison", async () => {
  const page = bootPage();
  bootPage.reply = { status: 200, body: { readback: { device: "cdrom", persistent: false, efi: true } } };
  page.controller.select("x9-lab");
  await settleDom();
  const form = (function find(node) {
    if (node.className === "server-info-boot-edit") return node;
    for (const child of node.children) { const hit = find(child); if (hit) return hit; }
    return null;
  })(page.mountPoint);
  assert.ok(form, "the edit form renders under a successful boot read");
  const select = form.children[0].children[0];
  select.value = "cdrom";
  const button = form.children.find((child) => child.tag === "button");
  const sent = button.listeners.click();
  await settleDom();
  await settleDom();
  assert.equal(page.posts.length, 1);
  const [path, body] = page.posts[0];
  assert.equal(path, "bmc/x9-lab/boot-device");
  assert.equal(body.device, "cdrom");
  assert.deepEqual(body.confirm, { server: "x9-lab", host: "192.0.2.10", endpoint: { ipmi_port: 6623 },
    device: "cdrom", persistent: false, efi: true });
  // the reviewed echo is exactly the displayed state, device/persistent/efi included
  assert.equal(body.reviewed.device, "pxe");
  assert.equal(body.reviewed.persistent, false);
  assert.match(page.confirmMessages[0], /Boot x9-lab from cdrom/);
  assert.match(page.confirmMessages[0], /never restarts/);
  assert.match(text(page.mountPoint), /Readback matches/);
});

test("a sent but unconfirmed boot override is never reported as matching or failed", async () => {
  const page = bootPage();
  bootPage.reply = { status: 200, body: { unconfirmed: true, readback: { error: "the BMC timed out" } } };
  page.controller.select("x9-lab");
  await settleDom();
  const form = (function find(node) {
    if (node.className === "server-info-boot-edit") return node;
    for (const child of node.children) { const hit = find(child); if (hit) return hit; }
    return null;
  })(page.mountPoint);
  form.children[0].children[0].value = "cdrom";
  form.children.find((child) => child.tag === "button").listeners.click();
  await settleDom();
  await settleDom();
  assert.match(text(page.mountPoint), /Sent, but unconfirmed: the readback failed \(the BMC timed out\)/);
  assert.doesNotMatch(text(page.mountPoint), /Readback matches|change failed/);
});

test("a sent but unconfirmed fan write says so instead of applied", async () => {
  const page = fanPage();
  fanPage.reply = { status: 200, body: { unconfirmed: true, readback: { error: "the BMC timed out" } } };
  page.controller.select("x9-lab");
  await settleDom();
  const form = findForm(page.mountPoint, "server-info-fan-edit");
  form.children[0].children[0].value = "full";
  form.children.find((child) => child.tag === "button").listeners.click();
  await settleDom();
  await settleDom();
  assert.equal(page.posts.length, 1);
  assert.match(text(page.mountPoint), /Sent, but unconfirmed: the readback failed \(the BMC timed out\)/);
  assert.doesNotMatch(text(page.mountPoint), /Applied;|change failed/);
});

test("a declined confirmation sends nothing; viewers never see the form", async () => {
  const page = bootPage();
  page.root.answer = false;
  page.controller.select("x9-lab");
  await settleDom();
  const form = (function find(node) {
    if (node.className === "server-info-boot-edit") return node;
    for (const child of node.children) { const hit = find(child); if (hit) return hit; }
    return null;
  })(page.mountPoint);
  form.children[0].children[0].value = "cdrom";
  const button = form.children.find((child) => child.tag === "button");
  await button.listeners.click();
  assert.equal(page.posts.length, 0);
  const viewer = bootPage({ canControl: false });
  viewer.controller.select("x9-lab");
  await settleDom();
  assert.ok(!text(viewer.mountPoint).includes("Review and apply"));
});

test("a stale-review 409 is explained and the domain refreshes instead of retrying", async () => {
  const page = bootPage();
  bootPage.reply = { status: 409, body: { error: "The current boot override changed since review; review it again." } };
  page.controller.select("x9-lab");
  await settleDom();
  const form = (function find(node) {
    if (node.className === "server-info-boot-edit") return node;
    for (const child of node.children) { const hit = find(child); if (hit) return hit; }
    return null;
  })(page.mountPoint);
  form.children[0].children[0].value = "cdrom";
  const button = form.children.find((child) => child.tag === "button");
  button.listeners.click();
  await settleDom();
  await settleDom();
  assert.equal(page.posts.length, 1);  // exactly one attempt, no automatic retry
  assert.match(text(page.mountPoint), /changed since review/);
});

test("readback mismatches are displayed, never hidden", () => {
  assert.match(readbackNote({ device: "cdrom", persistent: false, efi: true }, { device: "pxe", persistent: false, efi: true }), /MISMATCH.*device/);
  assert.equal(readbackNote({ device: "cdrom", persistent: false, efi: true }, { device: "cdrom", persistent: false, efi: true }),
    "Readback matches the requested override.");
  const requested = { device: "cdrom", persistent: false, efi: true };
  for (const readback of [undefined, null, {}, { device: "cdrom" }]) {
    assert.match(readbackNote(requested, readback), /^Sent, but unconfirmed/);
  }
  assert.deepEqual(reviewedFrom({ device: "pxe", persistent: false, efi: true, valid: true, extra: "dropped" }),
    { device: "pxe", persistent: false, efi: true, valid: true });
});

// Writes are slow (IPMI): their replies and results must stay with the server written to.
const WRITES = {
  boot: {
    form: "server-info-boot-edit",
    ok: { status: 200, body: { readback: { device: "cdrom", persistent: false, efi: true } } },
    okText: /Readback matches the requested override/,
    button: (form) => form.children.find((child) => child.tag === "button"),
    fill: (form) => { form.children[0].children[0].value = "cdrom"; },
  },
  fan: {
    form: "server-info-fan-edit",
    ok: { status: 200, body: { readback: { mode: "full" } } },
    okText: /Applied; mode reads back as full/,
    button: (form) => form.children.filter((child) => child.tag === "button")[0],
    fill: (form) => { form.children[0].children[0].value = "full"; },
  },
};

function writePage(kind) {
  const write = WRITES[kind];
  const mountPoint = element("div");
  const document = documentDouble({ "server-info-panel": mountPoint });
  const posts = [];
  const reads = [];
  const controller = createController({ fetchJson: async (path, options) => {
    if (options && options.method === "POST") {
      return new Promise((resolve) => posts.push({ path, resolve }));
    }
    reads.push(path);
    if (path.includes("boot-device")) return { status: 200, body: { device: "pxe", persistent: false, efi: true } };
    if (path.includes("fan-status")) {
      return { status: 200, body: { mode: "standard", modes: ["standard", "full"], zones: [{ zone: 0, percent: 40 }],
        writes: { mode: { eligible: true, reasons: [] }, duty: { eligible: true, reasons: [] } } } };
    }
    return { status: 200, body: {} };
  } });
  const target = { host: "192.0.2.10", endpoint: { ipmi_port: 623 } };
  const root = { kvmCanControl: true, kvmFleetServers: { "server-a": target, "server-b": target }, confirm: () => true };
  mount(document, mountPoint, controller, { root });
  const form = () => findForm(mountPoint, write.form);
  async function focus(server) { controller.select(server); await settleDom(); }
  async function submit() {
    write.fill(form());
    write.button(form()).listeners.click();
    await settleDom();
  }
  async function reply(index, value) { posts[index].resolve(value); await settleDom(); await settleDom(); }
  return { write, mountPoint, controller, posts, reads, form, focus, submit, reply,
    button: () => write.button(form()), shown: () => text(mountPoint) };
}

for (const kind of Object.keys(WRITES)) {
  const replies = [
    ["success", WRITES[kind].ok, WRITES[kind].okText],
    ["failure", { status: 502, body: null }, /change failed \(502\)/],
    ["409", { status: 409, body: { error: "state changed; review it again" } }, /state changed; review it again/],
  ];
  for (const [name, value, message] of replies) {
    test(`a late ${kind} ${name} for server A neither moves the panel nor shows under B`, async () => {
      const page = writePage(kind);
      await page.focus("server-a");
      await page.submit();
      await page.focus("server-b");
      const reads = page.reads.length;
      await page.reply(0, value);
      assert.equal(page.controller.state.server, "server-b");
      assert.equal(page.reads.length, reads, "no re-read for a server that is no longer focused");
      assert.doesNotMatch(page.shown(), message);
      await page.focus("server-a");
      assert.ok(page.reads.slice(reads).some((path) => path.includes("server-a")), "returning to A reads afresh");
      assert.match(page.shown(), message);
    });
  }

  test(`a finished ${kind} result for server A is not repeated under B`, async () => {
    const page = writePage(kind);
    await page.focus("server-a");
    await page.submit();
    await page.reply(0, page.write.ok);
    assert.match(page.shown(), page.write.okText);
    await page.focus("server-b");
    assert.doesNotMatch(page.shown(), page.write.okText);
  });

  test(`a pending ${kind} write stays busy on A after A, B, A, without blocking B`, async () => {
    const page = writePage(kind);
    await page.focus("server-a");
    await page.submit();
    await page.focus("server-b");
    assert.equal(page.button().disabled, false, "A's write does not disable B's form");
    await page.submit();
    assert.equal(page.posts.length, 2);
    await page.focus("server-a");
    assert.equal(page.button().disabled, true);
    page.button().listeners.click();
    await settleDom();
    assert.equal(page.posts.length, 2, "no double submit on A");
    await page.reply(1, { status: 502, body: null });  // B's reply, while A is focused
    assert.equal(page.controller.state.server, "server-a");
    assert.equal(page.button().disabled, true, "B's reply does not release A");
    assert.doesNotMatch(page.shown(), /change failed/);
    const reads = page.reads.length;
    await page.reply(0, page.write.ok);
    assert.ok(page.reads.length > reads, "A is focused again, so its reply re-reads");
    assert.match(page.shown(), page.write.okText);
    assert.equal(page.button().disabled, false);
  });
}

function editPage({ postStatus = 200 } = {}) {
  let fans;
  const fanBody = { mode: "standard", modes: ["standard", "full"], zones: [{ zone: 0, percent: 30 }, { zone: 1, percent: 30 }],
    writes: { mode: { eligible: true }, duty: { eligible: true } } };
  const held = { fans: false };
  const controller = createController({ fetchJson: async (route, options) => {
    if (options && options.method === "POST") return { status: postStatus, body: {} };
    if (route.endsWith("/fan-status") && held.fans) await new Promise((resolve) => { fans = resolve; });
    return { status: 200, body: route.endsWith("/boot-device") ? { device: "disk" }
      : route.endsWith("/fan-status") ? fanBody : {} };
  } });
  const mountPoint = element();
  const server = { host: "h", endpoint: "e" };
  const view = mount(documentDouble(), mountPoint, controller,
    { root: { kvmCanControl: true, confirm: () => true, kvmFleetServers: { x9: server, x10: server } } });
  const nodes = (node, match) => (match(node) ? [node] : []).concat(...(node.children || []).map((c) => nodes(c, match)));
  const labelled = (label) => nodes(mountPoint, (n) => n.attributes?.["aria-label"] === label)[0];
  const boot = () => ({ device: labelled("Boot device"),
    boxes: nodes(mountPoint, (n) => n.type === "checkbox" || (n.tag === "input" && "checked" in n)) });
  const button = (name) => nodes(mountPoint, (n) => n.tag === "button" && n.textContent === name)[0];
  const change = (node, value, event = "change") => { node.value = value; node.listeners[event](); };
  async function select(name) { controller.select(name); await settleDom(); await settleDom(); }
  function redraw() { view.draw(controller.state); }
  return { controller, held, releaseFans: () => fans(), labelled, boot, button, change, select, redraw };
}

test("a slow fan reading does not reset the boot override the operator chose", async () => {
  const page = editPage();
  page.held.fans = true;
  await page.select("x9");
  const { device, boxes } = page.boot();
  const [persistent, efi] = boxes;
  persistent.checked = true;
  persistent.listeners.change();
  efi.checked = false;
  efi.listeners.change();
  page.change(device, "pxe");
  page.releaseFans();
  await settleDom();
  const after = page.boot();
  assert.notEqual(after.device, device, "the form was redrawn");
  assert.equal(after.device.value, "pxe");
  assert.deepEqual(after.boxes.slice(0, 2).map((box) => box.checked), [true, false]);
});

test("chosen fan mode, zone and typed duty survive a redraw and a refresh", async () => {
  const page = editPage();
  await page.select("x9");
  page.change(page.labelled("Fan mode"), "full");
  page.change(page.labelled("Fan zone"), "1");
  page.change(page.labelled("Duty percent"), "55", "input");
  page.redraw();
  await page.select("x9");  // the Refresh button
  assert.deepEqual(["Fan mode", "Fan zone", "Duty percent"].map((label) => page.labelled(label).value), ["full", "1", "55"]);
});

test("switching server forgets the unsent boot and fan choices", async () => {
  const page = editPage();
  await page.select("x9");
  page.change(page.boot().device, "pxe");
  page.change(page.labelled("Duty percent"), "55", "input");
  await page.select("x10");
  assert.notEqual(page.boot().device.value, "pxe");
  assert.equal(page.labelled("Duty percent").value, "");
  await page.select("x9");
  assert.notEqual(page.boot().device.value, "pxe");
});

test("a successful apply clears that form's choice; a failed one keeps it", async () => {
  for (const [postStatus, kept] of [[200, false], [502, true]]) {
    const page = editPage({ postStatus });
    await page.select("x9");
    page.change(page.boot().device, "pxe");
    page.button("Review and apply").listeners.click();
    await settleDom();
    await settleDom();
    assert.equal(page.boot().device.value === "pxe", kept, "boot " + postStatus);
    page.change(page.labelled("Duty percent"), "55", "input");
    page.button("Review and set duty").listeners.click();
    await settleDom();
    await settleDom();
    assert.equal(page.labelled("Duty percent").value === "55", kept, "duty " + postStatus);
  }
});
