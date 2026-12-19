// Power supply lines, the "info needed" marker text, the fleet line, source badges (hardware_ui.js),
// the rack view's marker label (rack.js) and the AI banner's choice (ai_banner.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const { sourceLabel, psuText, psuTone, supplyTone, supplyLine, infoLabel, fleetLine, guessText, lookupText } = require("../web/hardware_ui.js");
const { bannerFor } = require("../web/ai_banner.js");
const { rackInfoLabel } = require("../web/rack.js");

test("power supply lines separate intended count, bay capacity and severity", () => {
  const short = { expected: 2, expected_source: "manual", expected_confirmed: true, bay_count: 2, detected: 1,
    ok: 1, fault: 0, warning: 0, redundancy: "unverified",
    text: "1 of 2 intended detected in 2 bays · 1 OK, 1 not detected" };
  assert.equal(psuText(short), "Power supplies: 1 of 2 intended detected in 2 bays · 1 OK, 1 not detected");
  assert.equal(psuTone(short), "warn");
  const intentional = { expected: 1, bay_count: 2, detected: 1, ok: 1, fault: 0, warning: 0,
    redundancy: "satisfied", text: "1 of 1 intended detected in 2 bays · 1 OK" };
  assert.equal(psuTone(intentional), "ok");
  const guessed = { ...short, expected_source: "ai", expected_confirmed: false };
  assert.equal(psuText(guessed), "Power supplies: 1 of 2 intended detected in 2 bays · 1 OK, 1 not detected (intended count: AI guess, unconfirmed)");
  assert.equal(psuTone({ expected: 2, detected: 2, ok: 1, fault: 1 }), "fault");
  assert.equal(psuTone({ expected: null, detected: 1, ok: 1, fault: 0, redundancy: "unknown" }), "ok");
  assert.equal(psuTone({ expected: 2, detected: 1, ok: 1, fault: 0 }), "warn");  // legacy payload fallback
  assert.equal(psuTone({ expected: 2, bay_count: 1, detected: 1, ok: 1, expectation_conflict: true }), "warn");
  assert.equal(psuText({ error: "no answer" }), "Power supplies: not readable (no answer)");
  assert.equal(psuTone({ error: "no answer" }), "unknown");
  assert.equal(psuText(null), "");
});

test("per-supply presence and health render independently and unused bays stay neutral", () => {
  const absentHealthyUnknown = { name: "PSU2", status: "not_detected", presence: false, health: null,
    affects_redundancy: true, detail: "reported absent" };
  assert.equal(supplyLine(absentHealthyUnknown), "PSU2: Not detected · absent · health unknown · reported absent");
  assert.equal(supplyTone(absentHealthyUnknown), "warn");
  const spare = { ...absentHealthyUnknown, affects_redundancy: false };
  assert.equal(supplyTone(spare), "unknown");
  const inputLost = { name: "PSU1", status: "fault", presence: true, health: "fault", detail: "input lost" };
  assert.equal(supplyLine(inputLost), "PSU1: Fault · present · health fault · input lost");
  assert.equal(supplyTone(inputLost), "fault");
  const legacy = { name: "PS1 Status", status: "ok" };
  assert.equal(supplyLine(legacy), "PS1 Status: OK");
});

test("the info marker, fleet line and badges", () => {
  assert.equal(infoLabel({ open: 2 }), "Info needed: 2 questions");
  assert.equal(infoLabel({ open: 1 }), "Info needed: 1 question");
  assert.equal(infoLabel({ open: 0 }), "");
  assert.equal(infoLabel(undefined), "");
  assert.equal(fleetLine({ power_supplies: { servers_with_fault: 1, servers_lost: 1, servers_unverified: 2 },
    info_needed: 1 }),
    "1 server with a power supply fault · 1 server with lost power supply redundancy · 2 servers with unverified power supply redundancy · 1 server needs info from an admin");
  assert.equal(fleetLine({ power_supplies: { servers_short: 2 }, info_needed: 0 }),
    "2 servers with fewer power supplies than intended");
  assert.equal(fleetLine({ power_supplies: {}, info_needed: 0 }), "");
  assert.equal(sourceLabel({ source: "ai", state: "guessed" }), "AI guess · unconfirmed");
  assert.equal(sourceLabel({ source: "ai", state: "known", confirmed: true }), "AI guess · confirmed");
  assert.equal(sourceLabel({ source: "fru", state: "known" }), "FRU");
  assert.equal(sourceLabel({ source: "manual", state: "known", confirmed: true }), "Admin");
  assert.equal(sourceLabel({ source: null }), "Unknown");
  assert.equal(guessText({ guess: 2, guess_source: "ai", state: "guessed", confidence: 0.8, reason: "R chassis" }),
    "Current guess: 2 · AI guess · unconfirmed · 80% sure (R chassis)");
  assert.equal(guessText({ guess: null }), "Not known yet.");
  assert.equal(lookupText({ last: "t", status: "filled", filled: ["psu_expected"], model: "m" }),
    "Last AI lookup t by m: 1 fact guessed");
  assert.equal(lookupText({}), "");
});

test("the rack marker reads as info, not a fault", () => {
  assert.equal(rackInfoLabel(1), "info needed: 1 question (Servers page)");
  assert.equal(rackInfoLabel(3), "info needed: 3 questions (Servers page)");
});

test("the AI banner: admins get the Hub link, others are told to ask", () => {
  assert.equal(bannerFor({ usable: true, can_configure: true }), null);
  assert.equal(bannerFor(null), null);
  const admin = bannerFor({ usable: false, can_configure: true });
  assert.match(admin.text, /^To turn on AI features \(hardware lookups, screen reading, the hub agent\)/);
  assert.equal(admin.link.href, "/hub.html#agent-keys");
  const viewer = bannerFor({ usable: false, can_configure: false });
  assert.equal(viewer.link, null);
  assert.match(viewer.text, /Ask an admin/);
});

// ---- the card marker and the "Fill in server info" panel, against DOM doubles ----
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

function walk(node, match, found = []) {
  for (const child of node.children || []) {
    if (match(child)) found.push(child);
    walk(child, match, found);
  }
  return found;
}

function richElement(tag) {
  const node = element(tag);
  node.querySelectorAll = (selector) => walk(node, selector === "[data-field]" ? (child) => child.dataset.field
    : (child) => child.tag === selector);
  node.querySelector = (selector) => walk(node, (child) => ("." + child.className) === selector)[0] || null;
  node.insertBefore = (item, before) => {
    const index = before ? node.children.indexOf(before) : -1;
    if (index < 0) node.children.push(item); else node.children.splice(index, 0, item);
    return item;
  };
  node.showModal = () => { node.open = true; };
  node.close = () => { node.open = false; };
  return node;
}

function load(view, replies = {}) {
  const body = richElement("body");
  const calls = [];
  const document = documentDouble({}, { body, createElement: richElement, createElementNS: (_ns, tag) => richElement(tag) });
  const context = { document, encodeURIComponent, CustomEvent: CustomEventDouble, location: { hash: "" },
    fetch: async (url, options = {}) => {
      calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
      const reply = url.endsWith("/ai-status") ? { usable: true } : replies[url] || view;
      return { ok: true, status: 200, json: async () => reply };
    } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/hardware_ui.js"), "utf8"), context);
  return { ui: context.hardwareUi, body, calls };
}

const VIEW = (canEdit) => ({ server: "x9-lab", version: 3, can_edit: canEdit, info_needed: 2, notes: [], skipped: [],
  lookup: {}, fields: { psu_expected: { label: "Power supply bays", value: 2, source: "ai", state: "guessed" },
    psu_desired: { label: "Power supplies intended", value: null, source: null, state: "unknown" } },
  questions: [{ id: "psu_expected", prompt: "How many power supply bays does x9-lab have?", help: "Count the bays.",
    guess: 2, guess_source: "ai", state: "guessed",
    fields: [{ field: "psu_expected", label: "Power supply bays", type: "int", min: 1, max: 8, value: 2 }] },
    { id: "psu_desired", prompt: "How many power supplies are intended to be installed?",
      help: "Enter 1 for an intentional single supply.", guess: null, state: "unknown",
      fields: [{ field: "psu_desired", label: "Power supplies intended", type: "int", min: 1, max: 8, value: null }] }] });

test("a card gets the power supply line and the info marker; no marker without open questions", () => {
  const { ui } = load(VIEW(true));
  const card = richElement("article");
  const title = richElement("div");
  title.className = "fleet-card-title";
  card.appendChild(title);
  ui.decorateCard(card, { name: "x9-lab", info_needed: { open: 2 }, power_supplies: { expected: 2, expected_source: "manual",
    expected_confirmed: true, bay_count: 2, detected: 1, ok: 1, redundancy: "unverified",
    text: "1 of 2 intended detected in 2 bays · 1 OK, 1 not detected",
    supplies: [{ name: "PS1 Status", status: "ok", presence: true, health: "ok" },
      { name: "bay 2 (no bay-specific evidence)", status: "not_detected", presence: null, health: null,
        affects_redundancy: true }] } });
  const marker = walk(title, (node) => node.className === "info-needed-btn")[0];
  assert.ok(marker, "info marker");
  assert.match(marker.attributes["aria-label"], /Info needed: 2 questions about x9-lab/);
  const shown = text(card);
  assert.match(shown, /Power supplies: 1 of 2 intended detected in 2 bays · 1 OK, 1 not detected/);
  assert.match(shown, /PS1 Status: OK · present · health ok/);
  assert.match(shown, /bay 2 \(no bay-specific evidence\): Not detected · presence unknown · health unknown/);

  const quiet = richElement("article");
  const quietTitle = richElement("div");
  quietTitle.className = "fleet-card-title";
  quiet.appendChild(quietTitle);
  ui.decorateCard(quiet, { name: "x10", info_needed: { open: 0 }, power_supplies: null });
  assert.equal(walk(quietTitle, (node) => node.className === "info-needed-btn").length, 0);

  const unknownIntent = richElement("article");
  ui.decorateCard(unknownIntent, { name: "x11", info_needed: { open: 0 }, power_supplies: {
    expected: null, detected: 1, ok: 1, redundancy: "unknown", text: "1 detected (intent unknown) · 1 OK",
    supplies: [] } });
  assert.match(text(unknownIntent), /reviewed intended supply count is not known/);
});

test("an admin confirms the guess with the profile's version; a viewer reads only", async () => {
  const admin = load(VIEW(true), { "/hub/api/hardware/x9-lab/answer": { ...VIEW(true), version: 4, questions: [] } });
  await admin.ui.openPanel("x9-lab");
  await settle();
  const bayInput = walk(admin.body, (node) => node.dataset.field === "psu_expected")[0];
  const desiredInput = walk(admin.body, (node) => node.dataset.field === "psu_desired")[0];
  assert.equal(bayInput.attributes.value, "2");
  assert.equal(desiredInput.attributes.value, "");       // intent is never prefilled from capacity
  const confirm = walk(admin.body, (node) => node.tag === "button" && node.textContent === "Confirm 2")[0];
  assert.ok(confirm, "confirm button");
  await confirm.listeners.click();
  await settle();
  const post = admin.calls.find((call) => call.method === "POST");
  assert.deepEqual(post.body, { version: 3, question: "psu_expected", action: "confirm" });
  assert.match(text(admin.body), /Nothing to fill in/);

  const viewer = load(VIEW(false));
  await viewer.ui.openPanel("x9-lab");
  await settle();
  const shown = text(viewer.body);
  assert.match(shown, /ask an admin/);
  assert.match(shown, /How many power supply bays does x9-lab have\?/);
  assert.match(shown, /How many power supplies are intended to be installed\?/);
  assert.equal(walk(viewer.body, (node) => node.tag === "button" && /Save|Don't know|Confirm|Look up/.test(node.textContent)).length, 0);
});

test("BMC population uses physical capacity only when independently known", () => {
  const {inventoryLines} = require("../web/hardware_ui.js");
  const view = {fields: {}, smbios: {dimms_mb: {A1: 8192, B1: 16384},
    supplies: [{name: "PSU1", present: false}, {name: "PSU2", present: true, capacity_w: 750}]}};
  assert.deepEqual(inventoryLines(view), ["24 GB installed · 2 DIMMs populated", "PSU1 · Absent", "PSU2 · Present · 750 W"]);
  view.fields.dimm_slots = {state: "guessed", value: 12};
  assert.doesNotMatch(inventoryLines(view)[0], /of/);
  view.fields.dimm_slots = {state: "known", value: 16};
  assert.match(inventoryLines(view)[0], /2 of 16/);
  assert.equal(sourceLabel({source: "spec"}), "Board spec");
});

test("opening an unscanned server requests its inventory once and shows the result", async () => {
  const view = {...VIEW(false), first_scan: true};
  const h = load(view, {"/hub/api/hardware/x9-lab/observe": {...view, first_scan: false,
    smbios: {supplies: [{name: "PSU1", present: false}, {name: "PSU2", present: true, capacity_w: 750}]}}});
  await h.ui.openPanel("x9-lab");
  assert.equal(h.calls.filter(c => c.method === "POST" && c.url.endsWith("/observe")).length, 1);
  assert.match(text(h.body), /PSU1 · Absent/);
  assert.match(text(h.body), /PSU2 · Present · 750 W/);
});
