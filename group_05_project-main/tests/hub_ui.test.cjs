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
});

test("memory notes show their server, who added them and when", () => {
  const { memoryLine } = require("../web/hub.js");
  assert.equal(memoryLine({ server: "x9-lab", note: "FAN5 is empty", by: "bob", time: "2026-12-07T23:40:00-0600" }),
    "x9-lab: FAN5 is empty  (bob, 2026-12-07)");
  assert.equal(memoryLine({ server: "", note: "Racks are in room 2", by: "alice", time: "" }), "Racks are in room 2  (alice, )");
});
