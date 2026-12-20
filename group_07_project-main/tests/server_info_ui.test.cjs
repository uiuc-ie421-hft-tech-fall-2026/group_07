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

test("fan rows come only from fan sensors and carry their status", () => {
  const rows = rowsFor("fans", { sensors: [
    { name: "FAN1", kind: "fan", value: 3375, units: "RPM", status: "ok" },
    { name: "FANA", kind: "fan", value: null, status: "critical" },
    { name: "12V", kind: "voltage", value: 12.1 },
  ] });
  assert.deepEqual(rows, [["FAN1", "3375 RPM"], ["FANA", "unavailable — critical"]]);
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
    "bmc/x9-lab/sensors": { status: 200, body: { sensors: [{ name: "FAN1", kind: "fan", value: 1000, units: "RPM", status: "ok" }] } },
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
