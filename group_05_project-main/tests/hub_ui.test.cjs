const test = require("node:test");
const assert = require("node:assert/strict");
const { snippetFor, describeEvent, providerHints, modelOptions, OTHER_MODEL } = require("../web/hub.js");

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

test("provider choice shows the right fields", () => {
  assert.deepEqual([providerHints("anthropic").base, providerHints("anthropic").key], [false, true]);
  assert.deepEqual([providerHints("openai").base, providerHints("openai").key], [false, true]);
  assert.match(providerHints("openai").autoChat, /Sol/);
  assert.match(providerHints("openai").autoWatch, /Luna/);
  assert.equal(providerHints("openai").effort, true);
  assert.equal(providerHints("local").base, true);
  assert.equal(providerHints("local").effort, false);
  assert.equal(providerHints("off").key, false);
  assert.equal(providerHints("off").models, false);
});

test("model lists offer automatic, the listed models, a saved one, and a typed name", () => {
  const options = modelOptions(["gpt-6-sol", "gpt-6-luna"], "my-custom-model", "the listed Sol model");
  assert.deepEqual(options.map((o) => o.value), ["", "my-custom-model", "gpt-6-sol", "gpt-6-luna", OTHER_MODEL]);
  assert.equal(options[0].label, "Automatic (the listed Sol model)");
  assert.deepEqual(modelOptions([], "", "").map((o) => o.value), ["", OTHER_MODEL]);
  assert.equal(modelOptions(["a"], "a", "").filter((o) => o.value === "a").length, 1);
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
