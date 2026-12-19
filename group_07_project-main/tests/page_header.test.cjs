// Every page with a top bar links home from its logo and has the Settings gear, and the 3D rack is
// loaded on demand rather than by a <script> tag (ids in general: page_ids.test.cjs).
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const WEB = path.join(__dirname, "../web");
const pages = fs.readdirSync(WEB).filter((name) => name.endsWith(".html"));
const html = Object.fromEntries(pages.map((page) => [page, fs.readFileSync(path.join(WEB, page), "utf8")]));
const idsOf = (text) => new Set([...text.matchAll(/\bid="([^"]+)"/g)].map((match) => match[1]));

test("ids looked up by a page's scripts exist in the page (or are made by a script it loads)", () => {
  const loadedBy = {};
  for (const page of pages) {
    for (const match of html[page].matchAll(/<script[^>]*\bsrc="\/?([^"?]+)/g)) (loadedBy[match[1]] ||= []).push(page);
  }
  // A script fetched later with import("./x.js") (rack_3d.js) belongs to the same pages.
  for (const [script, where] of Object.entries({ ...loadedBy })) {
    const source = fs.readFileSync(path.join(WEB, script), "utf8");
    for (const match of source.matchAll(/\bimport\(\s*["'`]\.\/([A-Za-z0-9_.-]+\.js)/g)) {
      if (fs.existsSync(path.join(WEB, match[1]))) loadedBy[match[1]] = [...new Set([...(loadedBy[match[1]] || []), ...where])];
    }
  }
  const scriptIds = {};
  for (const script of Object.keys(loadedBy)) {
    const source = fs.readFileSync(path.join(WEB, script), "utf8");
    scriptIds[script] = { wanted: [...source.matchAll(/(?:getElementById|\$)\(\s*["'`]([A-Za-z0-9_-]+)["'`]\s*\)/g)].map((m) => m[1]),
      made: new Set([...source.matchAll(/\.id = "([A-Za-z0-9_-]+)"|\bid="([A-Za-z0-9_-]+)"/g)].map((m) => m[1] || m[2])) };
  }
  // A script shared by several pages (servers.js) looks up each page's own parts, so an id
  // must be in at least one of the pages that load it.
  const missing = [];
  for (const [script, where] of Object.entries(loadedBy)) {
    const present = where.map((page) => {
      const ids = idsOf(html[page]);
      for (const other of Object.keys(loadedBy)) if (loadedBy[other].includes(page)) for (const id of scriptIds[other].made) ids.add(id);
      return ids;
    });
    for (const id of new Set(scriptIds[script].wanted)) if (!present.some((ids) => ids.has(id))) missing.push(`${script} in ${where.join("+")}: #${id}`);
  }
  assert.deepEqual(missing, []);
  assert.ok(loadedBy["rack.js"].includes("index.html"));
  assert.deepEqual(loadedBy["rack_3d.js"], ["index.html"]);   // loaded on demand, not by a <script> tag
  assert.doesNotMatch(html["index.html"], /<script[^>]*rack_3d\.js/);
});

test("every page with a top bar links home from its logo and has the Settings gear", () => {
  const withTopbar = pages.filter((page) => /<header class="topbar"/.test(html[page]));
  assert.deepEqual(withTopbar.sort(), ["bios.html", "experiments.html", "hub.html", "index.html", "servers.html"]);
  for (const page of withTopbar) {
    const ids = idsOf(html[page]);
    assert.ok(ids.has("brand-home"), `${page} has no home link`);
    assert.ok(ids.has("ui-settings-btn"), `${page} has no Settings gear`);
    assert.match(html[page], /<a id="brand-home" class="brand-home" href="\/#rack"/, page);
    assert.match(html[page], /aria-haspopup="dialog" aria-expanded="false"/, page);
    // ui_prefs.js runs before anything else, without defer, so preferences apply before paint.
    const first = html[page].match(/<script[^>]*src="([^"]+)"[^>]*>/);
    assert.match(first[1], /^ui_prefs\.js(\?v=[A-Za-z0-9]+)?$/, page);
    assert.doesNotMatch(first[0], /defer|async|module/, page);
    assert.doesNotMatch(html[page], /href="\/">Back to console/, page);
  }
});
