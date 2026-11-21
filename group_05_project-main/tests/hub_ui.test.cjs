const test = require("node:test");
const assert = require("node:assert/strict");
const { snippetFor, describeEvent, providerHints } = require("../web/hub.js");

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
  assert.equal(providerHints("openai").base, true);
  assert.equal(providerHints("openai").effort, false);
  assert.equal(providerHints("off").key, false);
});
