// Every element id a console script looks up must exist on a page that loads the script, and every
// script must be loaded by some page: a renamed id or a module never wired in breaks a card silently.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const WEB = path.join(__dirname, "../web");
const pages = fs.readdirSync(WEB).filter((name) => name.endsWith(".html"));
const scripts = fs.readdirSync(WEB).filter((name) => name.endsWith(".js"));

const pageIds = {};
const loadedBy = {};
for (const page of pages) {
  const html = fs.readFileSync(path.join(WEB, page), "utf8");
  pageIds[page] = new Set([...html.matchAll(/\bid="([^"]+)"/g)].map((match) => match[1]));
  for (const match of html.matchAll(/<script[^>]*\bsrc="\/?([^"?]+)/g)) (loadedBy[match[1]] ||= []).push(page);
}
// A script fetched later with import("./x.js") (rack_3d.js) belongs to the pages of the script that imports it.
for (const [script, where] of Object.entries({ ...loadedBy })) {
  if (!fs.existsSync(path.join(WEB, script))) continue;
  const source = fs.readFileSync(path.join(WEB, script), "utf8");
  for (const match of source.matchAll(/\bimport\(\s*["'`]\.\/([A-Za-z0-9_.-]+\.js)/g)) {
    loadedBy[match[1]] = [...new Set([...(loadedBy[match[1]] || []), ...where])];
  }
}

// Ids a script builds from a prefix, e.g. $(prefix + "-select") in hub.js.
const BUILT = {
  "hub.js": ["agent-model", "agent-watch-model"].flatMap((prefix) =>
    ["", "-select", "-other", "-provider", "-key"].map((suffix) => prefix + suffix)),
};

// Ids a script looks up in another page it frames: console_frames.js reads the BMC console's canvas.
const FRAMED = { "console_frames.js": { screen: "bmc-console.html" } };

function lookedUp(source) {
  const ids = new Set();
  for (const match of source.matchAll(/(?:getElementById|\$)\(\s*["'`]([A-Za-z0-9_-]+)["'`]\s*\)/g)) ids.add(match[1]);
  // querySelector("#id ...") and querySelectorAll("#id ...")
  for (const match of source.matchAll(/querySelector(?:All)?\(\s*["'`]#([A-Za-z0-9_-]+)/g)) ids.add(match[1]);
  return ids;
}

test("every console script is loaded by a page", () => {
  assert.deepEqual(scripts.filter((name) => !loadedBy[name]), []);
});

test("every id a script looks up exists on a page that loads it", () => {
  const missing = [];
  for (const name of scripts) {
    const where = loadedBy[name] || [];
    const ids = lookedUp(fs.readFileSync(path.join(WEB, name), "utf8"));
    (BUILT[name] || []).forEach((id) => ids.add(id));
    for (const id of ids) {
      const framed = (FRAMED[name] || {})[id];
      if (framed ? pageIds[framed].has(id) : where.some((page) => pageIds[page].has(id))) continue;
      missing.push(`${name}: #${id} (in ${where.join(", ") || "no page"})`);
    }
  }
  assert.deepEqual(missing, []);
});

test("no page repeats an id", () => {
  const repeated = [];
  for (const page of pages) {
    const html = fs.readFileSync(path.join(WEB, page), "utf8");
    const seen = new Set();
    for (const [, id] of html.matchAll(/\bid="([^"]+)"/g)) {
      if (seen.has(id)) repeated.push(`${page}: #${id}`);
      seen.add(id);
    }
  }
  assert.deepEqual(repeated, []);
});

test("the new cards' controls are on their pages", () => {
  const need = {
    "hub.html": ["screen-provider", "screen-model", "screen-model-list", "screen-key", "screen-max-per-hour",
      "screen-min-interval", "screen-usage"],
    "servers.html": ["screen-card", "screen-read", "screen-settings", "screen-raw-toggle", "screen-raw-box", "screen-raw",
      "screen-raw-copy", "screen-raw-copied", "vmedia-card", "vmedia-mount", "vmedia-eject"],
    "index.html": ["fan-tuning", "fan-tuning-text", "fan-tuning-propose", "fan-tuning-allow", "bmc-vmedia-insert"],
  };
  for (const [page, ids] of Object.entries(need)) {
    assert.deepEqual(ids.filter((id) => !pageIds[page].has(id)), [], page);
  }
});
