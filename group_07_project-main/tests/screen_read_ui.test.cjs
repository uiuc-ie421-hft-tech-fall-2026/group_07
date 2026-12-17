const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { stateLabel, stateTone, headline, ago, metaLine, fieldLines, frameUrl, modelName, settingsLine, readHint, rawJson } =
  require("../web/screen_read.js");
const { element, documentDouble, settle } = require("./dom_double.cjs");

const NOW = Date.parse("2026-12-15T12:00:00Z");
const BIOS = {
  state: "bios_setup", summary: "Aptio Setup Utility on the Boot tab.", confidence: 0.9, method: "model",
  model: "claude-opus-5-5", provider: "anthropic", source: "bmc preview", read_at: "2026-12-15T11:58:00Z",
  cached: false, text_lines: ["Aptio Setup Utility", "Main  Advanced  Boot"], fields: { selected_item: "Boot Option #1" },
  frame: { sha256: "abcdef0123456789ffff", mime: "image/png", bytes: 1234 },
};

test("states read as words and tones", () => {
  assert.equal(stateLabel("bootloader"), "Bootloader (GRUB)");
  assert.equal(stateLabel("nonsense"), "Unknown");
  assert.equal(stateTone(null), "empty");
  assert.equal(stateTone({ state: "kernel_panic" }), "fault");
  assert.equal(stateTone({ state: "blank_or_asleep" }), "warn");
  assert.equal(stateTone({ state: "login_prompt" }), "ok");
  assert.equal(headline(null), "Not read yet.");
  assert.equal(headline(BIOS), "BIOS setup: Aptio Setup Utility on the Boot tab.");
});

test("the meta line says when, from where, how and whether it is stale", () => {
  assert.equal(ago("2026-12-15T11:59:30Z", NOW), "30 s ago");
  assert.equal(ago("2026-12-15T09:00:00Z", NOW), "3 h ago");
  assert.equal(ago("", NOW), "");
  assert.equal(metaLine(BIOS, NOW), "Read 2 min ago · from the bmc preview · by claude-opus-5-5 · confidence 90%");
  assert.equal(metaLine({ state: "blank_or_asleep", method: "local", read_at: "2026-12-15T11:59:50Z", confidence: 0.95 }, NOW),
    "Read 10 s ago · recognised on the hub, no model");
  assert.match(metaLine(Object.assign({}, BIOS, { cached: true }), NOW), /cached/);
  assert.match(metaLine(Object.assign({}, BIOS, { cached: true, stale: true, rate_limited: true }), NOW),
    /an earlier reading: the screen model is rate limited$/);
  assert.equal(metaLine(null), "");
});

test("fields, frame links, settings and the read hint", () => {
  assert.deepEqual(fieldLines(BIOS), ["Selected: Boot Option #1"]);
  assert.deepEqual(fieldLines({ fields: { panic_reason: "VFS", error_codes: ["0x7B", "E1"], hostname: "x9" } }),
    ["Panic: VFS", "Codes: 0x7B, E1", "Host name: x9"]);
  assert.equal(frameUrl("x9 lab", BIOS), "/hub/api/screen/x9%20lab/frame?v=abcdef012345");
  assert.equal(frameUrl("x9", { read_at: "2026-12-15T11:58:00Z" }), "/hub/api/screen/x9/frame?v=2026-12-15T11%3A58%3A00Z");
  assert.match(settingsLine({ provider: "off" }), /No screen model/);
  assert.match(settingsLine({ provider: "local", vision: false }), /cannot read images: set SCREEN_MODEL/);
  assert.equal(settingsLine({ provider: "anthropic", model: "claude-opus-5-5", vision: true, max_per_hour: 30,
    min_interval_s: 20, model_calls_last_hour: 3 }),
    "Screen model: claude-opus-5-5 (anthropic), at most 30 reads an hour (3 used) and one per server every 20 s. Blank screens and frames read before cost nothing.");
  assert.match(readHint(false), /Only operators and admins/);
  assert.equal(readHint(true), "");
});

test("the settings line names the model in use, not only the provider", () => {
  // OpenAI with no model set: the hub reports the model the provider picked at the last read.
  const openai = { provider: "openai", model: "", effective_model: "gpt-6-luna", vision: true, max_per_hour: 30,
    min_interval_s: 20, model_calls_last_hour: 2 };
  assert.match(settingsLine(openai), /^Screen model: gpt-6-luna \(openai\), at most 30 reads an hour \(2 used\)/);
  // An older hub without effective_model: the selected reading names it when it came from the same provider.
  const older = Object.assign({}, openai, { effective_model: undefined });
  assert.equal(modelName(older, { provider: "openai", model: "gpt-6-luna" }), "gpt-6-luna");
  assert.equal(modelName(older, { provider: "anthropic", model: "claude-opus-5-5" }), "the openai default");
  assert.equal(modelName(older, null), "the openai default");
  assert.equal(modelName({ provider: "anthropic", model: "claude-haiku-5", effective_model: "claude-haiku-5" }), "claude-haiku-5");
});

test("raw JSON is the API's answer for one server, pretty-printed", () => {
  const entry = { server: "x10", reading: BIOS, has_frame: true, capture: false };
  const settings = { provider: "openai", model: "", effective_model: "gpt-6-luna" };
  const text = rawJson(entry, settings, true);
  assert.deepEqual(JSON.parse(text), { servers: [entry], settings, can_read: true });
  assert.match(text, /\n  "servers": \[/);
  assert.equal(rawJson(null, settings, true), "");
});

function page(canRead, servers) {
  const ids = ["screen-card", "screen-server", "screen-read", "screen-state", "screen-meta", "screen-fields",
    "screen-text", "screen-text-box", "screen-frame", "screen-settings", "screen-hint", "screen-error",
    "screen-raw-toggle", "screen-raw-box", "screen-raw", "screen-raw-copy", "screen-raw-copied"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["screen-card"].hidden = true;
  nodes["screen-raw-box"].hidden = true;
  const copied = [];
  const document = documentDouble(nodes);
  const requests = [];
  let reads = 0;   // the model calls the hub reports: one more after each screen read
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/screen_read.js"), "utf8"), {
    document,
    navigator: { clipboard: { writeText: async (text) => { copied.push(text); } } },
    fetch: async (url, options) => {
      const method = (options && options.method) || "GET";
      requests.push([url, method, options && options.body]);
      if (url === "/hub/api/screen") {
        return { ok: true, status: 200, json: async () => ({ can_read: canRead, servers,
          settings: { provider: "anthropic", model: "claude-opus-5-5", vision: true, max_per_hour: 30, min_interval_s: 20,
            model_calls_last_hour: reads } }) };
      }
      if (url === "/hub/api/screen/b") return { ok: false, status: 409, json: async () => ({ error: "b has no screen source" }) };
      reads += 1;
      return { ok: true, status: 200, json: async () => ({ server: "x9", reading: BIOS }) };
    },
  });
  return { nodes, document, requests, copied };
}

test("operators read a screen and see the reading next to its frame", async () => {
  const { nodes, document, requests } = page(true, [
    { server: "b", reading: null, has_frame: false },
    { server: "x9", reading: { state: "blank_or_asleep", summary: "Dark.", method: "local", read_at: "2026-12-15T11:00:00Z" }, has_frame: true },
  ]);
  await document.ready();
  await settle();
  assert.equal(nodes["screen-card"].hidden, false);
  assert.deepEqual(nodes["screen-server"].children.map((option) => option.value), ["b", "x9"]);
  assert.equal(nodes["screen-server"].value, "x9");          // the first server with a reading
  assert.equal(nodes["screen-state"].textContent, "Blank or asleep: Dark.");
  assert.equal(nodes["screen-card"].dataset.state, "warn");
  assert.equal(nodes["screen-frame"].hidden, false);
  assert.match(nodes["screen-frame"].src, /^\/hub\/api\/screen\/x9\/frame\?v=/);
  assert.equal(nodes["screen-read"].hidden, false);
  assert.equal(nodes["screen-text-box"].hidden, true);

  assert.match(nodes["screen-settings"].textContent, /\(0 used\)/);
  await nodes["screen-read"].listeners.click();
  assert.deepEqual(requests.at(-2), ["/hub/api/screen/x9", "POST", "{}"]);
  // The read may have called the model, so the calls used are read again.
  assert.deepEqual(requests.at(-1), ["/hub/api/screen", "GET", undefined]);
  assert.match(nodes["screen-settings"].textContent, /\(1 used\)/);
  assert.equal(nodes["screen-state"].textContent, "BIOS setup: Aptio Setup Utility on the Boot tab.");
  assert.equal(nodes["screen-card"].dataset.state, "ok");
  assert.equal(nodes["screen-text"].textContent, "Aptio Setup Utility\nMain  Advanced  Boot");
  assert.equal(nodes["screen-text-box"].hidden, false);
  assert.equal(nodes["screen-fields"].textContent, "Selected: Boot Option #1");
  assert.match(nodes["screen-frame"].src, /v=abcdef012345$/);

  nodes["screen-server"].value = "b";
  nodes["screen-server"].listeners.change();
  assert.equal(nodes["screen-state"].textContent, "Not read yet.");
  assert.equal(nodes["screen-frame"].hidden, true);
  await nodes["screen-read"].listeners.click();
  assert.equal(nodes["screen-error"].hidden, false);
  assert.equal(nodes["screen-error"].textContent, "b has no screen source");
});

test("viewers see readings but no Read screen button", async () => {
  const { nodes, document, requests } = page(false, [{ server: "x9", reading: BIOS, has_frame: true }]);
  await document.ready();
  await settle();
  assert.equal(nodes["screen-read"].hidden, true);
  assert.match(nodes["screen-hint"].textContent, /Only operators and admins/);
  assert.equal(nodes["screen-state"].textContent, "BIOS setup: Aptio Setup Utility on the Boot tab.");
  assert.deepEqual(requests.map(([url]) => url), ["/hub/api/screen"]);
});

test("Raw JSON shows and copies the selected server's API answer", async () => {
  const unusable = { state: "unknown", summary: "The screen model's reply could not be used.", method: "model",
    provider: "openai", model: "gpt-6-luna", error: "the model ran out of output tokens before it finished its reply",
    read_at: "2026-12-17T17:12:04Z", frame: { sha256: "f62379110b9f", mime: "image/png", bytes: 17245 } };
  const { nodes, document, copied } = page(true, [
    { server: "x10", reading: unusable, has_frame: true, capture: false },
    { server: "x9-lab", reading: null, has_frame: false, capture: false },
  ]);
  await document.ready();
  await settle();
  assert.equal(nodes["screen-raw-box"].hidden, true);
  assert.equal(nodes["screen-raw-toggle"].textContent, "");     // the page's own label until opened
  nodes["screen-raw-toggle"].listeners.click();
  assert.equal(nodes["screen-raw-box"].hidden, false);
  assert.equal(nodes["screen-raw-toggle"].getAttribute("aria-expanded"), "true");
  assert.equal(nodes["screen-raw-toggle"].textContent, "Hide raw JSON");
  const shown = JSON.parse(nodes["screen-raw"].textContent);
  assert.deepEqual(shown.servers.map((entry) => entry.server), ["x10"]);
  assert.equal(shown.servers[0].reading.error, unusable.error);
  assert.equal(shown.can_read, true);
  assert.equal(shown.settings.provider, "anthropic");
  await nodes["screen-raw-copy"].listeners.click();
  assert.deepEqual(copied, [nodes["screen-raw"].textContent]);
  assert.equal(nodes["screen-raw-copied"].textContent, "Copied.");

  nodes["screen-server"].value = "x9-lab";                      // follows the selected server
  nodes["screen-server"].listeners.change();
  assert.deepEqual(JSON.parse(nodes["screen-raw"].textContent).servers, [
    { server: "x9-lab", reading: null, has_frame: false, capture: false }]);
  nodes["screen-raw-toggle"].listeners.click();
  assert.equal(nodes["screen-raw-box"].hidden, true);
  assert.equal(nodes["screen-raw-toggle"].textContent, "Raw JSON");
});
