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
async function hubPage() {
  const nodes = new Proxy({}, { get: (all, id) => (all[id] ||= hubNode()) });
  const document = documentDouble(nodes, { createTextNode: (value) => Object.assign(element(), { textContent: value }) });
  const timers = new Map();
  let nextTimer = 1;
  const waiting = [];  // conversation fetches still in flight
  const agent = { config: { PROVIDER: "off", keys: [] }, efforts: [], role: "operator", alerts: [], memory: [],
    conversations: [{ id: "aaaaaaaaaaaa", title: "A" }, { id: "bbbbbbbbbbbb", title: "B" }], watch: {} };
  const reply = (body) => ({ ok: true, status: 200, json: async () => body });
  vm.runInNewContext(hubScript, {
    document, URLSearchParams, location: { search: "", href: "" },
    localStorage: { getItem: () => null, setItem() {} },
    setTimeout(fn) { timers.set(nextTimer, fn); return nextTimer++; },
    clearTimeout(id) { timers.delete(id); },
    fetch: async (url) => {
      const match = /\/hub\/api\/agent\/conversations\/(\w+)$/.exec(url);
      if (match) return new Promise((resolve) => waiting.push({ id: match[1], resolve }));
      if (url === "/hub/api/agent") return reply(agent);
      return reply({ hosts: [], snippets: {}, tokens: [], uplink: {}, management: {} });
    },
  });
  await document.ready();
  await settle();
  nodes["hub-error"].hidden = true;
  return {
    nodes, waiting,
    // Answers a conversation fetch (the oldest, or the one for `id`) with that conversation.
    async answer(busy, id) {
      const at = id ? waiting.findIndex((call) => call.id === id) : 0;
      const [call] = waiting.splice(at, 1);
      call.resolve(reply({ id: call.id, kind: "chat", busy, events: [{ type: "user", text: "about " + call.id }] }));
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
