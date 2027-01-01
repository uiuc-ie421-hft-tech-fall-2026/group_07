// Power supply lines, the "info needed" marker text, the fleet line, source badges (hardware_ui.js),
// the rack view's marker label (rack.js) and the AI banner's choice (ai_banner.js).
const test = require("node:test");
const assert = require("node:assert/strict");
const { sourceLabel, psuText, psuTone, infoLabel, fleetLine, guessText, lookupText } = require("../web/hardware_ui.js");
const { bannerFor } = require("../web/ai_banner.js");
const { rackInfoLabel } = require("../web/rack.js");

test("power supply lines say present against intended, and where the count came from", () => {
  const short = { expected: 2, expected_source: "manual", expected_confirmed: true, detected: 1, ok: 1, fault: 0,
    warning: 0, text: "1 of 2 intended supplies present · 1 OK, 1 not detected" };
  assert.equal(psuText(short), "Power supplies: 1 of 2 intended supplies present · 1 OK, 1 not detected");
  assert.equal(psuTone(short), "warn");
  const guessed = { ...short, expected_source: "ai", expected_confirmed: false };
  assert.equal(psuText(guessed), "Power supplies: 1 of 2 intended supplies present · 1 OK, 1 not detected (intended count: AI guess, unconfirmed)");
  assert.equal(psuTone({ expected: 2, detected: 2, ok: 1, fault: 1 }), "fault");
  assert.equal(psuTone({ expected: null, detected: 1, ok: 1, fault: 0 }), "ok");
  assert.equal(psuTone({ desired: 2, detected: 1, ok: 1, fault: 0 }), "warn");
  assert.equal(psuTone({ desired: null, expected: 2, detected: 1, ok: 1, fault: 0 }), "warn");
  const single = { expected: 1, detected: 1, ok: 1, fault: 0, assessment: "intentional_single",
    text: "1 of 1 intended supply present · 1 OK, 1 not detected" };
  assert.equal(psuText(single), "Power supplies: 1 of 1 intended supply present · 1 OK, 1 not detected (intentional single supply)");
  assert.equal(psuTone(single), "ok");
  assert.equal(psuText({ error: "no answer" }), "Power supplies: not readable (no answer)");
  assert.equal(psuTone({ error: "no answer" }), "unknown");
  assert.equal(psuText(null), "");
});

test("the info marker, fleet line and badges", () => {
  assert.equal(infoLabel({ open: 2 }), "Info needed: 2 questions");
  assert.equal(infoLabel({ open: 1 }), "Info needed: 1 question");
  assert.equal(infoLabel({ open: 0 }), "");
  assert.equal(infoLabel(undefined), "");
  assert.equal(fleetLine({ power_supplies: { servers_with_fault: 1, servers_short: 2 }, info_needed: 1 }),
    "1 server with a power supply fault · 2 servers with fewer power supplies than intended · 1 server needs info from an admin");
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

const VIEW = (canEdit) => ({ server: "x9-lab", version: 3, can_edit: canEdit, info_needed: 1, notes: [], skipped: [],
  lookup: {}, fields: { psu_expected: { label: "Power supply bays", value: 2, source: "ai", state: "guessed" },
    psu_desired: { label: "Power supplies intended", value: null, source: null, state: "unknown" } },
  questions: [{ id: "psu_expected", prompt: "How many power supplies should x9-lab have?", help: "Count the bays.",
    guess: 2, guess_source: "ai", state: "guessed",
    fields: [{ field: "psu_expected", label: "Power supply bays", type: "int", min: 1, max: 8, value: 2 },
      { field: "psu_desired", label: "Power supplies intended", type: "int", min: 1, max: 8, value: null }] }] });

test("a card gets the power supply line and the info marker; no marker without open questions", () => {
  const { ui } = load(VIEW(true));
  const card = richElement("article");
  const title = richElement("div");
  title.className = "fleet-card-title";
  card.appendChild(title);
  ui.decorateCard(card, { name: "x9-lab", info_needed: { open: 2 }, power_supplies: { expected: 2, expected_source: "manual",
    expected_confirmed: true, detected: 1, ok: 1, text: "1 of 2 intended supplies present · 1 OK, 1 not detected",
    supplies: [{ name: "PS1 Status", status: "ok" }, { name: "bay 2 (no sensor)", status: "not_detected" }] } });
  const marker = walk(title, (node) => node.className === "info-needed-btn")[0];
  assert.ok(marker, "info marker");
  assert.match(marker.attributes["aria-label"], /Info needed: 2 questions about x9-lab/);
  const shown = text(card);
  assert.match(shown, /Power supplies: 1 of 2 intended supplies present · 1 OK, 1 not detected/);
  assert.match(shown, /bay 2 \(no sensor\): Not detected/);

  const quiet = richElement("article");
  const quietTitle = richElement("div");
  quietTitle.className = "fleet-card-title";
  quiet.appendChild(quietTitle);
  ui.decorateCard(quiet, { name: "x10", info_needed: { open: 0 }, power_supplies: null });
  assert.equal(walk(quietTitle, (node) => node.className === "info-needed-btn").length, 0);
});

test("an admin confirms the guess with the profile's version; a viewer reads only", async () => {
  const admin = load(VIEW(true), { "/hub/api/hardware/x9-lab/answer": { ...VIEW(true), version: 4, questions: [] } });
  await admin.ui.openPanel("x9-lab");
  await settle();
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
  assert.match(shown, /How many power supplies should x9-lab have\?/);
  assert.equal(walk(viewer.body, (node) => node.tag === "button" && /Save|Don't know|Confirm|Look up/.test(node.textContent)).length, 0);
});

test("a chassis suggestion stays a placeholder and never fills the intended count", async () => {
  const view = VIEW(true);
  view.questions[0].suggested = 2;
  Object.assign(view.questions[0], { guess: null, guess_source: null, state: "unknown" });
  view.questions[0].fields.forEach((field) => { field.value = null; });
  const h = load(view);
  await h.ui.openPanel("x9-lab");
  await settle();
  const inputs = Object.fromEntries(walk(h.body, (node) => node.dataset.field)
    .map((node) => [node.dataset.field, node.attributes.value]));
  assert.equal(inputs.psu_expected, "");
  assert.equal(walk(h.body, (node) => node.dataset.field === "psu_expected")[0].attributes.placeholder, "2");
  assert.equal(inputs.psu_desired, "");
});

test("saving only intent does not make the untouched bay estimate manual", async () => {
  const view = VIEW(true);
  view.questions[0].suggested = 2;
  Object.assign(view.questions[0], { guess: null, guess_source: null, state: "unknown" });
  view.questions[0].fields.forEach((field) => { field.value = null; });
  const h = load(view);
  await h.ui.openPanel("x9-lab");
  await settle();
  const inputs = walk(h.body, (node) => node.dataset.field);
  inputs.forEach((node) => { node.value = node.attributes.value || ""; });
  inputs.find((node) => node.dataset.field === "psu_desired").value = "1";
  const save = walk(h.body, (node) => node.tag === "button" && node.textContent === "Save")[0];
  await save.listeners.click();
  await settle();
  const post = h.calls.find((call) => call.method === "POST" && call.url.endsWith("/answer"));
  assert.deepEqual(post.body.values, { psu_desired: 1 });
});

test("an unchanged or undone bay count is not submitted with the intent", async () => {
  const view = VIEW(true);
  Object.assign(view.questions[0], { guess: null, guess_source: null, state: "unknown" });
  const h = load(view);
  await h.ui.openPanel("x9-lab");
  await settle();
  const inputs = walk(h.body, (node) => node.dataset.field);
  inputs.forEach((node) => { node.value = node.attributes.value || ""; });
  const bays = inputs.find((node) => node.dataset.field === "psu_expected");
  bays.value = "3";
  bays.value = "2";
  inputs.find((node) => node.dataset.field === "psu_desired").value = "1";
  const save = walk(h.body, (node) => node.tag === "button" && node.textContent === "Save")[0];
  await save.listeners.click();
  await settle();
  const post = h.calls.find((call) => call.method === "POST" && call.url.endsWith("/answer"));
  assert.deepEqual(post.body.values, { psu_desired: 1 });
});

test("retyping the suggested bay count saves it", async () => {
  const view = VIEW(true);
  view.questions[0].suggested = 2;
  Object.assign(view.questions[0], { guess: null, guess_source: null, state: "unknown" });
  view.questions[0].fields.forEach((field) => { field.value = null; });
  const h = load(view);
  await h.ui.openPanel("x9-lab");
  await settle();
  const inputs = walk(h.body, (node) => node.dataset.field);
  inputs.forEach((node) => { node.value = node.attributes.value || ""; });
  const bays = inputs.find((node) => node.dataset.field === "psu_expected");
  bays.value = "2";
  inputs.find((node) => node.dataset.field === "psu_desired").value = "1";
  const save = walk(h.body, (node) => node.tag === "button" && node.textContent === "Save")[0];
  await save.listeners.click();
  await settle();
  const post = h.calls.find((call) => call.method === "POST" && call.url.endsWith("/answer"));
  assert.deepEqual(post.body.values, { psu_expected: 2, psu_desired: 1 });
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

// ---- typed values that are not saved yet ----------------------------------------------------

// An element that behaves as a browser's where it matters here: assigning textContent removes the
// children, and a control shows its value attribute until it is typed into.
function browserElement(tag) {
  const node = richElement(tag);
  let own = "", typed;
  Object.defineProperty(node, "textContent", { get: () => own, set: (value) => { own = String(value); node.children = []; } });
  Object.defineProperty(node, "value", { get: () => typed ?? node.attributes.value ?? "", set: (value) => { typed = String(value); } });
  return node;
}

// The panel with two questions. POSTs wait for reply(status, body).
async function typingPanel() {
  const field = (name) => ({ field: name, label: name, type: "int", value: null });
  const question = (id, name) => ({ id, prompt: id + "?", help: "", state: "unknown", guess: null, fields: [field(name)] });
  const view = { server: "x9", version: 3, can_edit: true, notes: [], skipped: [], lookup: {}, fields: {},
    questions: [question("psu", "psu_desired"), question("cpu", "cpu_sockets")] };
  const body = browserElement("body");
  const document = documentDouble({}, { body, createElement: browserElement });
  let answer;
  const context = { document, encodeURIComponent, CustomEvent: CustomEventDouble, location: { hash: "" },
    fetch: async (url, options = {}) => {
      const [status, data] = options.method === "POST"
        ? await new Promise((resolve) => { answer = resolve; }) : [200, view];
      return { ok: status === 200, status, json: async () => data };
    } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/hardware_ui.js"), "utf8"), context);
  await context.hardwareUi.openPanel("x9");
  await settle();
  const input = (name) => walk(body, (node) => node.dataset.field === name)[0];
  return { view, input,
    type: (name, value) => { input(name).value = value; },
    shown: (name) => input(name).value,
    save: async (index) => {
      walk(body, (node) => node.tag === "button" && node.textContent === "Save")[index].listeners.click();
      await settle();
    },
    reply: async (status, data) => { answer([status, data]); await settle(); },
    open: async (server) => { await context.hardwareUi.openPanel(server); await settle(); },
    close: () => walk(body, (node) => node.tag === "dialog")[0].listeners.close() };
}

test("typed values stay while a save is in flight and after it fails", async () => {
  const h = await typingPanel();
  h.type("psu_desired", "1");
  h.type("cpu_sockets", "2");
  await h.save(0);
  assert.equal(h.shown("psu_desired"), "1");
  assert.equal(h.shown("cpu_sockets"), "2");
  await h.reply(502, {});
  assert.equal(h.shown("psu_desired"), "1");
  assert.equal(h.shown("cpu_sockets"), "2");
});

test("saving one question keeps the other's entry and lets go of the saved value", async () => {
  const h = await typingPanel();
  h.type("psu_desired", "1");
  h.type("cpu_sockets", "2");
  await h.save(0);
  const saved = JSON.parse(JSON.stringify(h.view));
  saved.version = 4;
  saved.questions[0].fields[0].value = 4;  // the hub's answer is what counts once saved
  await h.reply(200, saved);
  assert.equal(h.shown("psu_desired"), "4");
  assert.equal(h.shown("cpu_sockets"), "2");
});

test("typed values are dropped when the panel closes or shows another server", async () => {
  for (const leave of ["close", "switch"]) {
    const h = await typingPanel();
    h.type("psu_desired", "1");
    await h.save(0);
    await h.reply(502, {});
    if (leave === "close") h.close();
    await h.open(leave === "close" ? "x9" : "x10");
    assert.equal(h.shown("psu_desired"), "", leave);
  }
});
