const test = require("node:test");
const assert = require("node:assert/strict");
const { snippetFor, describeEvent, modelGroups, parseChoice, keyOptions, autoLabel } = require("../web/hub.js");

test("setup snippets get the new token filled in", () => {
  const snippets = { linux: "claude mcp add hub https://h/mcp --header \"Authorization: Bearer <TOKEN>\"" };
  assert.match(snippetFor(snippets, "linux", "khub_abc"), /Bearer khub_abc"/);
  assert.match(snippetFor(snippets, "linux", null), /<TOKEN>/);
  assert.equal(snippetFor(snippets, "windows", "x"), "");
});

test("agent events render as chat lines", () => {
  assert.equal(describeEvent({ type: "user", text: "hi" }).cls, "chat-msg chat-user");
  const ok = describeEvent({ type: "tool", name: "power", arguments: { server: "x9" }, ok: true, summary: "{}" });
  assert.match(ok.text, /^✓ power\(\{"server":"x9"\}\) → \{\}$/);
  const failed = describeEvent({ type: "tool", name: "power", ok: false, summary: "denied" });
  assert.match(failed.cls, /chat-error/);
  assert.match(describeEvent({ type: "approval", title: "Power control" }).text, /Waiting for approval/);
  assert.match(describeEvent({ type: "declined", user: "alice", name: "power" }).text, /alice declined power/);
});

test("model lists group every keyed provider and show only the newest per tier unless asked", () => {
  const catalog = { active: { openai: "k1", local: "k2" }, models: [
    { provider: "openai", id: "gpt-6-sol", latest: true }, { provider: "openai", id: "gpt-5-sol", latest: false },
    { provider: "openai", id: "gpt-6-luna", latest: true }, { provider: "local", id: "qwen3:14b", latest: true }] };
  const groups = modelGroups(catalog, false, { provider: "openai", model: "" }, "chat", "openai");
  assert.deepEqual(groups.map((g) => g.label), ["OpenAI", "OpenAI-compatible API"]);
  assert.deepEqual(groups[0].options.map((o) => o.value), ["openai|", "openai|gpt-6-sol", "openai|gpt-6-luna"]);
  assert.equal(groups[0].options[0].label, "Automatic (newest Sol)");
  const older = modelGroups(catalog, true, null, "watch", "openai");
  assert.ok(older[0].options.some((o) => o.value === "openai|gpt-5-sol"));
  assert.equal(older[0].options[0].label, "Automatic (newest Luna)");
  // A saved model stays offered even when it is not the newest.
  const kept = modelGroups(catalog, false, { provider: "openai", model: "gpt-5-sol" }, "chat", "openai");
  assert.equal(kept[0].options[1].value, "openai|gpt-5-sol");
  assert.deepEqual(modelGroups({ active: {}, models: [] }, false, null, "chat", ""), []);
});

test("choices carry their provider, and keys are offered per provider", () => {
  assert.deepEqual(parseChoice("local|llama3.1:8b"), { provider: "local", model: "llama3.1:8b" });
  assert.deepEqual(parseChoice("anthropic|"), { provider: "anthropic", model: "" });
  const keys = [{ id: "k1", provider: "openai", label: "work", hint: "…abcd" }, { id: "k2", provider: "anthropic", label: "a" }];
  assert.deepEqual(keyOptions(keys, "openai").map((o) => o.value), ["", "k1"]);
  assert.equal(keyOptions(keys, "openai")[1].label, "Key: work (…abcd)");
  assert.equal(autoLabel("anthropic", "watch", "anthropic"), "same as chat");
  assert.equal(autoLabel("anthropic", "watch", "openai"), "claude-opus-5-5");
});

test("health checks keep their tag after a person replies, with a note on what replying does", () => {
  const { conversationLabel, runReplyNote } = require("../web/hub.js");
  assert.equal(conversationLabel({ kind: "chat", started_as: "watch", title: "Health check" }), "[check] Health check");
  assert.equal(conversationLabel({ kind: "chat", title: "hi" }), "hi");
  assert.match(runReplyNote({ kind: "watch" }), /chat model takes over/);
  assert.equal(conversationLabel({ kind: "recovery", title: "BMC power reset of x9" }), "[recovery] BMC power reset of x9");
  assert.match(runReplyNote({ kind: "recovery" }), /this recovery's findings/);
  assert.equal(conversationLabel({ kind: "bios", title: "Plan for X9" }), "[BIOS] Plan for X9");
  assert.equal(conversationLabel({ kind: "chat", started_as: "routine", title: "SEL full" }), "[routine] SEL full");
  assert.match(runReplyNote({ kind: "bios" }), /this BIOS plan's findings/);
  assert.match(runReplyNote({ kind: "routine" }), /this routine proposal's findings/);
  assert.equal(conversationLabel({ kind: "thermal", title: "Fan tuning: CPU target 65 °C" }),
    "[fans] Fan tuning: CPU target 65 °C");
  assert.match(runReplyNote({ kind: "thermal" }), /this fan tuning plan's findings/);
  assert.equal(conversationLabel({ kind: "experiment", title: "Experiment x1: boot baseline run 1" }),
    "[experiment] Experiment x1: boot baseline run 1");
  assert.match(runReplyNote({ kind: "experiment" }), /this experiment step proposal's findings/);
});

test("memory notes show their server, who added them and when", () => {
  const { memoryLine } = require("../web/hub.js");
  assert.equal(memoryLine({ server: "x9-lab", note: "FAN5 is empty", by: "bob", time: "2026-12-07T23:40:00-0600" }),
    "x9-lab: FAN5 is empty  (bob, 2026-12-07)");
  assert.equal(memoryLine({ server: "", note: "Racks are in room 2", by: "alice", time: "" }), "Racks are in room 2  (alice, )");
});

// ---- chat polling on the page --------------------------------------------------------------

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");

const hubScript = fs.readFileSync(path.join(__dirname, "../web/hub.js"), "utf8");

function hubNode() {
  const node = element();
  node.options = [];
  node.querySelector = () => hubNode();
  node.querySelectorAll = () => [];
  node.scrollIntoView = () => {};
  // Like the DOM, setting textContent replaces whatever the node held.
  let own = "";
  Object.defineProperty(node, "textContent", {
    get: () => own,
    set(value) { own = value; node.children = []; },
  });
  return node;
}

// Runs hub.js with manual timers and conversation replies the test releases one at a time.
async function hubPage(options = {}) {
  const nodes = new Proxy({}, { get: (all, id) => (all[id] ||= hubNode()) });
  const document = documentDouble(nodes, { createTextNode: (value) => Object.assign(element(), { textContent: value }) });
  const timers = new Map();
  let nextTimer = 1;
  const waiting = [];  // conversation fetches still in flight
  const agent = { config: { PROVIDER: "off", keys: [] }, efforts: [], role: "operator", alerts: [], memory: [],
    conversations: [{ id: "aaaaaaaaaaaa", title: "A" }, { id: "bbbbbbbbbbbb", title: "B" }], watch: {},
    ...(options.agent || {}) };
  const sent = [];  // [url, method, parsed body] of every request but the conversation polls
  const reply = (body) => ({ ok: true, status: 200, json: async () => body });
  vm.runInNewContext(hubScript, {
    document, URLSearchParams, location: { search: "", href: "" }, confirm: () => true,
    localStorage: { getItem: () => null, setItem() {} },
    setTimeout(fn) { timers.set(nextTimer, fn); return nextTimer++; },
    clearTimeout(id) { timers.delete(id); },
    fetch: async (url, init) => {
      const match = /\/hub\/api\/agent\/conversations\/(\w+)$/.exec(url);
      if (match) return new Promise((resolve) => waiting.push({ id: match[1], resolve }));
      sent.push([url, (init && init.method) || "GET", init && init.body ? JSON.parse(init.body) : undefined]);
      if (options.routes && options.routes[url]) return options.routes[url]();
      if (url === "/hub/api/agent") return reply(agent);
      if (url === "/hub/api/screen") return reply({ servers: [], settings: options.screen || null });
      return reply({ hosts: [], snippets: {}, tokens: [], uplink: {}, management: {} });
    },
  });
  await document.ready();
  await settle();
  nodes["hub-error"].hidden = true;
  return {
    nodes, waiting, sent,
    // Answers a conversation fetch (the oldest, or the one for `id`) with that conversation.
    async answer(busy, id, extra) {
      const at = id ? waiting.findIndex((call) => call.id === id) : 0;
      const [call] = waiting.splice(at, 1);
      call.resolve(reply({ id: call.id, kind: "chat", busy, events: [{ type: "user", text: "about " + call.id }],
        ...(extra || {}) }));
      await settle();
      await settle();
    },
    async fireTimers() {
      const due = [...timers.values()];
      timers.clear();
      due.forEach((fn) => fn());
      await settle();
    },
    timerCount: () => timers.size,
    async pick(id) {
      const done = nodes["chat-conversation"].listeners.change({ target: { value: id } });
      await settle();
      return done;
    },
  };
}

test("starting a new conversation stops the poll of a busy one", async () => {
  const page = await hubPage();
  const picked = page.pick("aaaaaaaaaaaa");
  await page.answer(true);
  await picked;
  assert.equal(page.timerCount(), 1);
  page.nodes["chat-new"].listeners.click();
  await page.fireTimers();
  assert.equal(page.waiting.length, 0);
  assert.equal(page.nodes["hub-error"].hidden, true);
  assert.equal(page.nodes["chat-log"].children.length, 0);
});

test("a poll answer for the old conversation is dropped after switching", async () => {
  const page = await hubPage();
  const first = page.pick("aaaaaaaaaaaa");
  await page.answer(true);
  await first;
  await page.fireTimers();  // A's poll is now in flight
  assert.equal(page.waiting[0].id, "aaaaaaaaaaaa");
  const second = page.pick("bbbbbbbbbbbb");
  assert.equal(page.waiting[1].id, "bbbbbbbbbbbb");
  await page.answer(false, "bbbbbbbbbbbb");  // B opens
  await second;
  await page.answer(true, "aaaaaaaaaaaa");  // A's poll answer arrives late
  assert.match(text(page.nodes["chat-log"]), /about bbbbbbbbbbbb/);
  assert.doesNotMatch(text(page.nodes["chat-log"]), /about aaaaaaaaaaaa/);
  assert.equal(page.timerCount(), 0);  // B is idle, and nothing keeps polling A
  assert.equal(page.nodes["hub-error"].hidden, true);
});

test("screen reading settings: provider, model hint, warnings and the calls used", () => {
  const { screenProvider, screenModelPlaceholder, screenWarning, screenUsageLine, screenBody } = require("../web/hub.js");
  assert.equal(screenProvider("", "anthropic"), "anthropic");      // empty follows the chat model
  assert.equal(screenProvider("", ""), "off");                      // ... and nothing while the agent is off
  assert.equal(screenProvider("openai", ""), "openai");             // its own provider works without the chat agent
  assert.equal(screenModelPlaceholder("anthropic", "anthropic"), "automatic (the chat model)");
  assert.equal(screenModelPlaceholder("anthropic", "openai"), "automatic (claude-opus-5-5)");
  assert.equal(screenModelPlaceholder("openai", ""), "automatic (newest Luna)");
  assert.match(screenModelPlaceholder("local", ""), /vision model/);
  assert.match(screenWarning("local", " "), /only when you name its vision model/);
  assert.equal(screenWarning("local", "qwen2.5vl:7b"), "");
  assert.equal(screenWarning("anthropic", ""), "");
  assert.equal(screenUsageLine(null), "");
  assert.equal(screenUsageLine({ provider: "anthropic", model: "claude-opus-5-5", vision: true, max_per_hour: 30,
    model_calls_last_hour: 4 }), "Screens are read by claude-opus-5-5 (Claude). 4 of 30 model reads used in the last hour.");
  assert.match(screenUsageLine({ provider: "off", max_per_hour: 30 }), /^No screen model.*0 of 30/);
  assert.match(screenUsageLine({ provider: "local", vision: false, max_per_hour: 5, model_calls_last_hour: 0 }),
    /OpenAI-compatible API model cannot read images/);
  assert.deepEqual(screenBody({ provider: "local", model: " qwen2.5vl:7b ", key: "k1", maxPerHour: "12", minInterval: "" }),
    { SCREEN_PROVIDER: "local", SCREEN_MODEL: "qwen2.5vl:7b", SCREEN_KEY: "k1", SCREEN_MAX_PER_HOUR: "12",
      SCREEN_MIN_INTERVAL_S: "20" });
  assert.equal(screenBody({ provider: "off", model: "", key: "k1", maxPerHour: "", minInterval: "0" }).SCREEN_KEY, "");
  assert.equal(screenBody({ provider: "off", model: "", key: "", maxPerHour: "", minInterval: "0" }).SCREEN_MAX_PER_HOUR, "30");
});

test("approval buttons follow what the hub lets each role decide", () => {
  const { approvalView } = require("../web/hub.js");
  const fans = { name: "apply_thermal_plan", level: "full" };
  assert.deepEqual(approvalView(fans, "admin"), { approve: true, decline: true, note: "" });
  assert.deepEqual(approvalView(fans, "operator"),
    { approve: false, decline: true, note: "Only an admin can approve this; you can decline it." });
  assert.deepEqual(approvalView(fans, "viewer"), { approve: false, decline: false, note: "An operator or admin decides this." });
  assert.equal(approvalView({ name: "power_control", level: "control" }, "operator").approve, true);
  assert.equal(approvalView({ name: "change_hub_settings", level: "control" }, "operator").approve, false);
});

test("an admin sees the saved screen settings and saves them with the agent's", async () => {
  const keys = [{ id: "k1", provider: "anthropic", label: "main", hint: "…aaaa" },
    { id: "k2", provider: "anthropic", label: "screens", hint: "…bbbb" }];
  const page = await hubPage({
    agent: { role: "admin", config: { PROVIDER: "off", keys, SCREEN_PROVIDER: "anthropic", SCREEN_MODEL: "claude-haiku-5",
      SCREEN_KEY: "k2", SCREEN_MAX_PER_HOUR: "12", SCREEN_MIN_INTERVAL_S: "5" } },
    screen: { provider: "anthropic", model: "claude-haiku-5", vision: true, max_per_hour: 12, model_calls_last_hour: 3 },
  });
  const { nodes } = page;
  assert.equal(nodes["screen-provider"].value, "anthropic");
  assert.equal(nodes["screen-model"].value, "claude-haiku-5");
  assert.equal(nodes["screen-model"].placeholder, "automatic (claude-opus-5-5)");  // the chat agent is off
  assert.deepEqual(nodes["screen-key"].children.map((option) => option.attributes.value), ["", "k1", "k2"]);
  assert.equal(nodes["screen-key"].value, "k2");
  assert.equal(nodes["screen-key"].hidden, false);
  assert.equal(nodes["screen-usage"].textContent,
    "Screens are read by claude-haiku-5 (Claude). 3 of 12 model reads used in the last hour.");

  nodes["screen-provider"].value = "local";
  nodes["screen-provider"].listeners.change();
  assert.equal(nodes["screen-key"].hidden, true);   // no local keys: the provider's active key
  assert.equal(nodes["screen-key"].value, "");
  nodes["screen-model"].value = "";
  nodes["screen-model"].listeners.input();
  assert.match(nodes["screen-usage"].textContent, /^A local endpoint reads screens only when/);
  nodes["screen-model"].value = "qwen2.5vl:7b";
  nodes["screen-max-per-hour"].value = "6";
  await nodes["agent-form"].listeners.submit({ preventDefault() {} });
  await settle();
  const [, method, body] = page.sent.find(([url, verb]) => url === "/hub/api/agent" && verb === "PUT");
  assert.equal(method, "PUT");
  assert.equal(body.PROVIDER, "off");
  assert.deepEqual([body.SCREEN_PROVIDER, body.SCREEN_MODEL, body.SCREEN_KEY, body.SCREEN_MAX_PER_HOUR,
    body.SCREEN_MIN_INTERVAL_S], ["local", "qwen2.5vl:7b", "", "6", "5"]);
});

test("viewers get no chat, memory or check controls, and operators keep them", async () => {
  const viewer = await hubPage({ agent: { role: "viewer" } });
  assert.deepEqual(["chat-form", "memory-form", "agent-watch-now"].map((id) => viewer.nodes[id].hidden), [true, true, true]);
  const operator = await hubPage({ agent: { role: "operator" } });
  assert.deepEqual(["chat-form", "memory-form", "agent-watch-now"].map((id) => operator.nodes[id].hidden),
    [false, false, false]);
});

// ---- approvals and the settings' scope (review findings A3, A8, A9) -------------------------

function findButton(node, label) {
  if (node.tag === "button" && node.textContent === label) return node;
  for (const child of node.children || []) {
    const found = findButton(child, label);
    if (found) return found;
  }
  return null;
}

test("a decision names the proposal it was made on, with a literal boolean", () => {
  const { decisionBody } = require("../web/hub.js");
  const card = { id: "p1234", digest: "abcd", name: "power", level: "control" };
  assert.deepEqual(decisionBody("aaaaaaaaaaaa", card, true),
    { conversation: "aaaaaaaaaaaa", proposal: "p1234", digest: "abcd", approve: true });
  assert.equal(decisionBody("aaaaaaaaaaaa", card, "yes").approve, false);
});

test("the Approve button decides the card it was drawn for, and a stale card reloads", async () => {
  const conflict = () => ({ ok: false, status: 409,
    json: async () => ({ error: "that approval request is out of date" }) });
  const page = await hubPage({ routes: { "/hub/api/agent/decide": conflict } });
  const first = { id: "p-first", digest: "d1", name: "identify_led", level: "control", title: "Chassis identify LED",
    arguments: { seconds: 5 } };
  const picked = page.pick("aaaaaaaaaaaa");
  await page.answer(false, "aaaaaaaaaaaa", { awaiting: first });
  await picked;
  const approve = findButton(page.nodes["chat-log"], "Approve");
  assert.ok(approve);
  approve.listeners.click();
  await settle();
  const [, method, body] = page.sent.find(([url]) => url === "/hub/api/agent/decide");
  assert.equal(method, "POST");
  assert.deepEqual(body, { conversation: "aaaaaaaaaaaa", proposal: "p-first", digest: "d1", approve: true });
  // The hub refused it as stale: the page shows the error and fetches the conversation as it is now.
  assert.equal(page.nodes["hub-error"].hidden, false);
  assert.match(page.nodes["hub-error"].textContent, /out of date/);
  assert.equal(page.waiting.at(-1).id, "aaaaaaaaaaaa");
});

// ---- display integrity: bidi/zero-width characters and bounded rendering (review finding) --------

// Invisible in the strings they are smuggled into: the replacement character must show instead.
const BIDI = String.fromCharCode(0x202E);   // right-to-left override
const ZWSP = String.fromCharCode(0x200B);   // zero-width space
const LRI = String.fromCharCode(0x2066);    // left-to-right isolate
const BOM = String.fromCharCode(0xFEFF);    // zero-width no-break space
const REPLACEMENT = "�";

test("bidi-override and zero-width characters render as the replacement character", () => {
  const { sanitizeDisplay, describeEvent } = require("../web/hub.js");
  assert.equal(sanitizeDisplay("power off x9" + BIDI + ZWSP + LRI + BOM), "power off x9" + REPLACEMENT.repeat(4));
  assert.equal(sanitizeDisplay("plain ascii"), "plain ascii");
  // Every chat line passes through it: what the model or a tool output says cannot visually reshape.
  assert.equal(describeEvent({ type: "user", text: "hi" + ZWSP }).text, "hi" + REPLACEMENT);
  assert.equal(describeEvent({ type: "assistant", text: "ok" + BIDI }).text, "ok" + REPLACEMENT);
  assert.equal(describeEvent({ type: "error", text: "bad" + BOM }).text, "bad" + REPLACEMENT);
  const tool = describeEvent({ type: "tool", name: "power", ok: true,
    arguments: { server: "x9" + ZWSP }, summary: "done" + BIDI });
  assert.doesNotMatch(tool.text, new RegExp(ZWSP + "|" + BIDI));
  assert.match(describeEvent({ type: "approval", title: "Power" + LRI }).text, new RegExp("Power" + REPLACEMENT));
});

test("the approval card's arguments are display-safe and bounded with a truncation indicator", () => {
  const { approvalArguments, ARGUMENTS_DISPLAY_LIMIT } = require("../web/hub.js");
  assert.equal(approvalArguments({ server: "x9" }), '{\n "server": "x9"\n}');
  assert.equal(approvalArguments({ note: ZWSP + BIDI }), '{\n "note": "' + REPLACEMENT.repeat(2) + '"\n}');
  const big = approvalArguments({ note: "n".repeat(ARGUMENTS_DISPLAY_LIMIT * 2) });
  assert.ok(big.length <= ARGUMENTS_DISPLAY_LIMIT + 20);
  assert.match(big, /… \(truncated\)$/);
  assert.equal(approvalArguments({ note: "short" }).includes("truncated"), false);
});

test("the approval card renders its title and arguments display-safe and bounded", async () => {
  const page = await hubPage({ agent: { role: "admin" } });
  const awaiting = { id: "p-bidi", digest: "d-bidi", name: "power", level: "control",
    title: "Power off x9" + BIDI + "-lab", arguments: { server: "x9", note: "n".repeat(6000) } };
  const picked = page.pick("aaaaaaaaaaaa");
  await page.answer(false, "aaaaaaaaaaaa", { awaiting });
  await picked;
  const shown = text(page.nodes["chat-log"]);
  assert.ok(shown.includes("Power off x9" + REPLACEMENT + "-lab"), shown.slice(0, 200));
  assert.ok(!shown.includes(BIDI));
  assert.ok(!shown.includes("n".repeat(6000)));
  assert.ok(shown.includes("… (truncated)"));
});

test("the settings say what is in effect, scope by scope, and never 'fully autonomous'", async () => {
  const { scopeLines } = require("../web/hub.js");
  const scopes = [
    { scope: "chat", title: "Chat with a person", lines: ["Server tools up to access=control.", "More."] },
    { scope: "timer", title: "Health checks", lines: ["Every 15 minutes: read-only."] }];
  assert.deepEqual(scopeLines(scopes),
    ["Chat with a person: Server tools up to access=control. More.", "Health checks: Every 15 minutes: read-only."]);
  assert.deepEqual(scopeLines(undefined), []);
  const page = await hubPage({ agent: { role: "admin", scopes } });
  assert.match(text(page.nodes["agent-scopes"]), /Health checks: Every 15 minutes: read-only\./);
  const html = fs.readFileSync(path.join(__dirname, "../web/hub.html"), "utf8");
  assert.doesNotMatch(html, /fully autonomous/);
  assert.match(html, /id="agent-scopes"/);
});

test("a settings save names the revision it was loaded from", async () => {
  const page = await hubPage({ agent: { role: "admin", config: { PROVIDER: "off", keys: [], REVISION: "rev-1" } } });
  await page.nodes["agent-form"].listeners.submit({ preventDefault() {} });
  await settle();
  const [, , body] = page.sent.find(([url, verb]) => url === "/hub/api/agent" && verb === "PUT");
  assert.equal(body.REVISION, "rev-1");
});

test("the Hub camera button opens the authenticated reader on demand", () => {
  const html = fs.readFileSync(path.join(__dirname, "../web/hub.html"), "utf8");
  const link = html.match(/<a\b[^>]*\bid="hub-camera-view"[^>]*>View camera<\/a>/);
  assert.ok(link, "Hub camera link is present");
  assert.match(link[0], /\bhref="\/camera\.html"/);
  assert.match(link[0], /\btarget="_blank"/);
  assert.match(link[0], /\brel="noopener"/);
});

test("routine clear approvals hide Approve/Decline for viewers, restrict operators, and drop stale pending loads", async () => {
  const awaiting = { id: "p-sel", digest: "d-sel", name: "clear_event_log", level: "full",
    title: "Clear the BMC event log of x9", arguments: { server: "x9" } };
  for (const role of ["viewer", undefined]) {
    const page = await hubPage({ agent: { role } });
    const picked = page.pick("aaaaaaaaaaaa");
    await page.answer(false, "aaaaaaaaaaaa", { kind: "routine", awaiting });
    await picked;
    assert.equal(findButton(page.nodes["chat-log"], "Approve"), null);
    assert.equal(findButton(page.nodes["chat-log"], "Decline"), null);
    assert.match(text(page.nodes["chat-log"]), /operator or admin decides this/);
  }
  const opPage = await hubPage({ agent: { role: "operator" } });
  const opPicked = opPage.pick("aaaaaaaaaaaa");
  await opPage.answer(false, "aaaaaaaaaaaa", { kind: "routine", awaiting });
  await opPicked;
  assert.equal(findButton(opPage.nodes["chat-log"], "Approve"), null);
  assert.ok(findButton(opPage.nodes["chat-log"], "Decline"));

  // A newer declined routine conversation resolved before an older pending load never restores Approve/Decline.
  const adminPage = await hubPage({ agent: { role: "admin" } });
  const staleLoad = adminPage.pick("aaaaaaaaaaaa");
  assert.equal(adminPage.waiting.length, 1);
  const freshLoad = adminPage.pick("aaaaaaaaaaaa");
  assert.equal(adminPage.waiting.length, 2);
  adminPage.waiting[1].resolve({ ok: true, status: 200, json: async () => ({
    id: "aaaaaaaaaaaa", kind: "routine", busy: false, awaiting: null,
    events: [{ type: "declined", user: "alice", name: "clear_event_log" }],
  }) });
  await settle();
  await settle();
  await freshLoad;
  assert.equal(findButton(adminPage.nodes["chat-log"], "Approve"), null);
  assert.equal(findButton(adminPage.nodes["chat-log"], "Decline"), null);
  assert.match(text(adminPage.nodes["chat-log"]), /alice declined clear_event_log/);
  adminPage.waiting[0].resolve({ ok: true, status: 200, json: async () => ({
    id: "aaaaaaaaaaaa", kind: "routine", busy: false, awaiting,
    events: [{ type: "approval", title: "Clear the BMC event log of x9" }],
  }) });
  await settle();
  await settle();
  await staleLoad;
  assert.equal(findButton(adminPage.nodes["chat-log"], "Approve"), null);
  assert.equal(findButton(adminPage.nodes["chat-log"], "Decline"), null);
  assert.match(text(adminPage.nodes["chat-log"]), /alice declined clear_event_log/);
});

test("grant summaries show review reasons without target identifiers", () => {
  const { grantSummary } = require("../web/hub.js");
  const text = grantSummary({ revision: 3, paused: true, binding: "private",
    decisions: { read_sensors: "target_revision_changed", collect_inventory: "paused" } });
  assert.match(text, /Paused.*Sensors — target revision changed.*Inventory — paused/);
  assert.doesNotMatch(text, /private/);
});

// ---- unsaved agent settings survive the page's own reloads --------------------------------------

const SETTINGS = { PROVIDER: "off", MODEL: "", ACCESS: "full", CONFIRM: "never", WATCH_INTERVAL_MIN: "0",
  KEY_ANTHROPIC: "", KEY_OPENAI: "", KEY_LOCAL: "", CHAT_KEY: "", WATCH_KEY: "", SCREEN_KEY: "",
  SCREEN_PROVIDER: "", SCREEN_MODEL: "", keys: [], REVISION: "r1" };
const ok = (body) => ({ ok: true, status: 200, json: async () => body });

// An admin's Hub page over a hub whose settings the test can change. `put` replaces the save's answer.
async function adminPage(settings = {}) {
  const hub = { role: "admin", efforts: [], alerts: [], memory: [], watch: {},
    conversations: [{ id: "aaaaaaaaaaaa", title: "A" }], config: { ...SETTINGS, ...settings } };
  const routes = {
    "/hub/api/agent": () => (hub.method === "PUT" && hub.put ? hub.put() : ok(JSON.parse(JSON.stringify(hub)))),
    "/hub/api/agent/memory": () => ok({ note: {} }),
    "/hub/api/agent/memory/m1": () => ok({ forgot: "m1" }),
    "/hub/api/agent/catalog": () => ok({ models: [], active: {}, errors: {} }),
    "/hub/api/agent/keys": () => ok(hub.addKey()),
    "/hub/api/agent/keys/k1": () => ok(hub.removeKey()),
  };
  const page = await hubPage({ routes, agent: hub });
  const { nodes, sent } = page;
  const push = sent.push.bind(sent);
  sent.push = (call) => { hub.method = call[1]; return push(call); };
  const saves = () => sent.filter(([url, verb]) => url === "/hub/api/agent" && verb === "PUT").map((call) => call[2]);
  return Object.assign(page, {
    hub, saves,
    edit(id, value) {
      nodes[id].id = id;
      nodes[id].value = value;
      nodes["agent-form"].listeners.input?.({ target: nodes[id] });
    },
    async save() {
      await nodes["agent-form"].listeners.submit({ preventDefault() {} });
      await settle();
      return saves().at(-1);
    },
    // Any background reload: here the one after a memory note is added.
    async reload() {
      await nodes["memory-form"].listeners.submit({ preventDefault() {} });
      await settle();
    },
  });
}

test("a finishing chat reply keeps unsaved settings and the revision they were made on", async () => {
  const page = await adminPage();
  const picked = page.pick("aaaaaaaaaaaa");
  await page.answer(true);
  await picked;
  page.edit("agent-access", "read");
  page.hub.config = { ...page.hub.config, CONFIRM: "control", REVISION: "r2" };  // another admin saves
  await page.fireTimers();
  await page.answer(false);
  await settle();
  assert.equal(page.nodes["agent-access"].value, "read");
  const body = await page.save();
  assert.equal(body.ACCESS, "read");
  assert.equal(body.REVISION, "r1");  // so the hub refuses it instead of undoing the other change
});

test("an untouched form still follows changes made elsewhere", async () => {
  const page = await adminPage();
  page.hub.config = { ...page.hub.config, ACCESS: "control", REVISION: "r2" };
  await page.reload();
  assert.equal(page.nodes["agent-access"].value, "control");
  assert.equal((await page.save()).REVISION, "r2");
});

test("adding and forgetting memory notes keeps unsaved settings", async () => {
  const page = await adminPage();
  page.hub.memory = [{ id: "m1", note: "n" }];
  await page.reload();
  page.edit("agent-access", "read");
  await page.reload();
  await findButton(page.nodes["agent-memory"], "Forget").listeners.click();
  await settle();
  assert.equal(page.nodes["agent-access"].value, "read");
});

test("the person's own key changes keep the edits and move to the new revision", async () => {
  const key = { id: "k1", provider: "openai", label: "main" };
  const page = await adminPage();
  page.hub.addKey = () => {
    page.hub.config = { ...page.hub.config, keys: [key], KEY_OPENAI: "k1", REVISION: "r2" };
    return { key, models: 1 };
  };
  page.hub.removeKey = () => {
    page.hub.config = { ...page.hub.config, keys: [], KEY_OPENAI: "", REVISION: "r3" };
    return { removed: "k1" };
  };
  page.edit("agent-access", "read");
  page.nodes["key-provider"].value = "openai";
  await page.nodes["key-add"].listeners.click();
  await settle();
  assert.equal(page.nodes["agent-access"].value, "read");
  assert.equal((await page.save()).REVISION, "r2");

  page.edit("agent-access", "control");
  findButton(page.nodes["agent-keys"], "Delete").listeners.click();
  await settle();
  await settle();
  assert.equal(page.nodes["agent-access"].value, "control");
  assert.equal((await page.save()).REVISION, "r3");
});

test("a key change does not hide another admin's change", async () => {
  const page = await adminPage();
  page.hub.addKey = () => {
    page.hub.config = { ...page.hub.config, KEY_OPENAI: "k1", CONFIRM: "control", REVISION: "r3" };
    return { key: { id: "k1", provider: "openai", label: "main" }, models: 1 };
  };
  page.edit("agent-access", "read");
  page.nodes["key-provider"].value = "openai";
  await page.nodes["key-add"].listeners.click();
  await settle();
  assert.equal((await page.save()).REVISION, "r1");
});

test("reloading the model lists keeps an unsaved model choice and a name being typed", async () => {
  const keys = [{ id: "k1", provider: "openai", label: "main" }];
  const page = await adminPage({ PROVIDER: "openai", MODEL: "old", keys });
  page.edit("agent-model-select", "__other__");
  page.edit("agent-model", "my-model");
  page.nodes["agent-model-provider"].value = "openai";
  await page.reload();
  assert.equal(page.nodes["agent-model-select"].value, "__other__");
  assert.equal(page.nodes["agent-model-other"].hidden, false);
  assert.equal((await page.save()).MODEL, "my-model");
});

test("a change made while saving is neither lost nor called saved", async () => {
  const page = await adminPage();
  let release;
  page.hub.put = () => new Promise((resolve) => { release = resolve; });
  page.edit("agent-access", "read");
  const first = page.save();
  await settle();
  page.edit("agent-confirm", "control");
  await page.save();                        // ignored while the first is on its way
  assert.equal(page.saves().length, 1);
  page.hub.config = { ...page.hub.config, ACCESS: "read", REVISION: "r2" };
  const saved = JSON.parse(JSON.stringify(page.hub.config));
  page.hub.method = "GET";
  release(ok({ config: saved }));
  await first;
  assert.match(page.nodes["agent-status"].textContent, /changed while saving: press Save again/);
  assert.equal(page.nodes["agent-confirm"].value, "control");
  page.hub.put = null;
  const body = await page.save();
  assert.deepEqual([body.CONFIRM, body.REVISION], ["control", "r2"]);
  assert.equal(page.nodes["agent-status"].textContent, "Saved.");
});

test("a refused save shows the other change and follows the hub again", async () => {
  const page = await adminPage();
  page.hub.put = () => ({ ok: false, status: 409, json: async () => ({ error: "changed elsewhere" }) });
  page.edit("agent-access", "read");
  page.hub.config = { ...page.hub.config, ACCESS: "control", REVISION: "r2" };
  await page.save();
  await settle();
  assert.equal(page.nodes["agent-access"].value, "control");
  assert.match(page.nodes["agent-status"].textContent, /^Not saved/);
  page.hub.config = { ...page.hub.config, ACCESS: "full", REVISION: "r3" };
  await page.reload();
  assert.equal(page.nodes["agent-access"].value, "full");
});

test("losing the admin role disables the form even with unsaved edits", async () => {
  const page = await adminPage();
  const field = hubNode();
  page.nodes["agent-form"].querySelectorAll = () => [field];
  page.edit("agent-access", "read");
  page.hub.role = "operator";
  await page.reload();
  assert.equal(field.disabled, true);
});
