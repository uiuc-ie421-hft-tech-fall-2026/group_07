const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { stateLabel, stateTone, headline, ago, metaLine, fieldLines, frameUrl, modelName, settingsLine, readHint, rawJson,
  consoleLink } = require("../web/screen_read.js");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");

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
    "Screen model: claude-opus-5-5 (anthropic), at most 30 reads an hour (3 used) and one per server every 20 s. Blank screens and frames read before cost nothing. Edit limits in Settings or on the Hub page.");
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

// `options.controls` loads page_controls.js first, as servers.html does; `options.focus` is the server
// servers.js focused the page on.
function page(canRead, servers, options = {}) {
  const ids = ["screen-card", "screen-server", "screen-read", "screen-state", "screen-meta", "screen-fields",
    "screen-text", "screen-text-box", "screen-frame", "screen-settings", "screen-hint", "screen-error",
    "screen-raw-toggle", "screen-raw-box", "screen-raw", "screen-raw-copy", "screen-raw-copied", "screen-console"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["screen-card"].hidden = true;
  nodes["screen-raw-box"].hidden = true;
  const copied = [];
  const document = documentDouble(nodes);
  const requests = [];
  let reads = 0;   // the model calls the hub reports: one more after each screen read
  const context = vm.createContext({
    document, kvmServerFocus: options.focus,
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
  for (const name of options.controls ? ["page_controls.js", "screen_read.js"] : ["screen_read.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../web", name), "utf8"), context);
  }
  return { nodes, document, requests, copied, context };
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

  assert.match(text(nodes["screen-settings"]), /\(0 used\)/);
  const link = nodes["screen-settings"].children.find((child) => child.tag === "a");
  assert.ok(link);
  assert.equal(link.attributes.href, "/hub.html");
  assert.equal(link.textContent, "Hub page");
  await nodes["screen-read"].listeners.click();
  assert.deepEqual(requests.at(-2), ["/hub/api/screen/x9", "POST", "{}"]);
  // The read may have called the model, so the calls used are read again.
  assert.deepEqual(requests.at(-1), ["/hub/api/screen", "GET", undefined]);
  assert.match(text(nodes["screen-settings"]), /\(1 used\)/);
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
  assert.equal(nodes["screen-raw-box"].hidden, false);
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
  assert.equal(nodes["screen-raw-copied"].textContent, "");
});

// The labels a stacked button holds, and the one it shows.
function labels(button) {
  return { all: button.children.map((span) => [span.dataset.label, span.textContent]),
    current: button.children.filter((span) => /\bis-current\b/.test(span.className)).map((span) => span.textContent),
    hidden: button.children.filter((span) => span.attributes["aria-hidden"] === "true").map((span) => span.dataset.label) };
}

test("the console link opens the selected server's BMC console, view only where it must be", async () => {
  assert.deepEqual(consoleLink({ server: "x10", access: "control" }, true),
    { href: "/#console=x10", viewOnly: false, key: "control", label: "Take control" });
  assert.equal(consoleLink({ server: "x10", access: "full" }, true).label, "Take control");
  assert.deepEqual(consoleLink({ server: "x9-lab", access: "read" }, true),
    { href: "/#console=x9-lab", viewOnly: true, key: "view", label: "Open console (view only)" });
  assert.equal(consoleLink({ server: "x10", access: "control" }, false).label, "Open console (view only)");  // a viewer
  assert.equal(consoleLink({ server: "x10" }, true).label, "Take control");   // an older hub: the console decides
  assert.equal(consoleLink({ server: "../x" }, true), null);                  // not a bmc-targets.ini name
  assert.equal(consoleLink(null, true), null);

  const { nodes, document } = page(true, [
    { server: "x10", reading: BIOS, has_frame: true, access: "control" },
    { server: "x9-lab", reading: null, has_frame: false, access: "read" },
  ], { controls: true });
  await document.ready();
  await settle();
  const open = nodes["screen-console"];
  assert.equal(open.hidden, false);
  assert.equal(open.attributes.href, "/#console=x10");
  const both = [["control", "Take control"], ["view", "Open console (view only)"]];
  assert.deepEqual(labels(open), { all: both, current: ["Take control"], hidden: ["view"] });
  assert.match(open.className, /\bbtn-stack\b/);   // one width for both labels, so it does not change size between servers
  nodes["screen-server"].value = "x9-lab";
  nodes["screen-server"].listeners.change();
  assert.equal(open.attributes.href, "/#console=x9-lab");
  assert.deepEqual(labels(open), { all: both, current: ["Open console (view only)"], hidden: ["control"] });
});

test("viewers get a view-only console link, and the panel follows the page's focus", async () => {
  const servers = [{ server: "x10", reading: BIOS, has_frame: true, access: "control" },
    { server: "x9-lab", reading: null, has_frame: false, access: "control" }];
  const { nodes, document } = page(false, servers, { focus: "x9-lab" });
  await document.ready();
  await settle();
  assert.equal(nodes["screen-server"].value, "x9-lab");       // the focused server, not the first with a reading
  assert.equal(nodes["screen-read"].hidden, true);
  assert.equal(nodes["screen-console"].textContent, "Open console (view only)");
  assert.equal(nodes["screen-console"].attributes.href, "/#console=x9-lab");
  document.dispatchEvent({ type: "servers:focus", detail: { server: "x10" } });
  assert.equal(nodes["screen-server"].value, "x10");
  assert.equal(nodes["screen-console"].attributes.href, "/#console=x10");
  document.dispatchEvent({ type: "servers:focus", detail: { server: "nope" } });  // not one of these: no change
  assert.equal(nodes["screen-server"].value, "x10");
});

test("saving screen limits from Settings updates the footer immediately and refreshes usage", async () => {
  const ids = ["screen-card", "screen-server", "screen-read", "screen-state", "screen-meta", "screen-fields",
    "screen-text", "screen-text-box", "screen-frame", "screen-settings", "screen-hint", "screen-error",
    "screen-raw-toggle", "screen-raw-box", "screen-raw", "screen-raw-copy", "screen-raw-copied", "screen-console"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["screen-card"].hidden = true;
  const document = documentDouble(nodes);
  let settings = { provider: "openai", model: "", effective_model: "gpt-6-luna", vision: true,
    max_per_hour: 30, min_interval_s: 20, model_calls_last_hour: 2 };
  const fetches = [];
  const context = vm.createContext({
    document,
    fetch: async (url) => {
      fetches.push(url);
      return { ok: true, status: 200, json: async () => ({ can_read: true,
        servers: [{ server: "x9", reading: BIOS, has_frame: true }], settings: { ...settings } }) };
    },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../web/screen_read.js"), "utf8"), context);
  await document.ready();
  await settle();
  assert.match(text(nodes["screen-settings"]), /at most 30 reads an hour \(2 used\) and one per server every 20 s/);
  settings = { ...settings, max_per_hour: 12, min_interval_s: 5, model_calls_last_hour: 3 };
  document.dispatchEvent({ type: "kvm-screen-settings", detail: { max_per_hour: 12, min_interval_s: 5 } });
  await settle();
  assert.equal(fetches.length, 2);
  assert.match(text(nodes["screen-settings"]), /at most 12 reads an hour \(3 used\) and one per server every 5 s/);
});

test("a delayed screen failure cannot follow focus and a mismatched success is rejected", async () => {
  const { nodes, context, document } = page(true, [{ server: "b" }, { server: "x9" }]);
  await document.ready();
  await settle();
  const pending = nodes["screen-read"].listeners.click();
  document.dispatchEvent({ type: "servers:focus", detail: { server: "x9" } });
  await pending;
  assert.equal(nodes["screen-error"].hidden, true);
  context.fetch = async () => ({ ok: true, json: async () => ({ server: "b", reading: BIOS }) });
  await nodes["screen-read"].listeners.click();
  assert.match(nodes["screen-error"].textContent, /another server/);
  assert.equal(nodes["screen-frame"].hidden, true);
  assert.doesNotMatch(nodes["screen-raw"].textContent, /Aptio/);
});
