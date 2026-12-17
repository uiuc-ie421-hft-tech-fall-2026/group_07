// The home page's dashboard (docs/RACK.md): one tile per server with its latest screen snapshot,
// its state, power, hottest sensor and what needs attention. Clicking a tile opens that server's
// BMC console (#console=<name>); "Details" opens its card on the Servers page.
//
// Server state comes from console_status.js ("console:status", /hub/api/fleet). Snapshots come from
// kvm-hub (snapshots.py): GET /hub/api/snapshots lists what the hub holds without asking any BMC;
// GET /hub/api/snapshots/<name> takes a new one when the hub's per-server interval allows (it never
// calls the screen model); the image is /hub/api/snapshots/<name>/image. Refreshes run only while
// the dashboard is on screen and the tab is visible (poll.js). The IP-KVM console ("@console") is a
// connection, not a server, so it never gets a tile.

const DASH_CONSOLE_ID = "@console";
const DASH_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;  // bmc-targets.ini names
const DASH_REFRESH_MS = 60000;
const DASH_LABELS = { unreachable: "Unreachable", attention: "Needs attention", off: "Powered off", ok: "Healthy",
  unknown: "Not checked yet" };
const DASH_SOURCES = { "bmc preview": "BMC preview", "hub browser console": "browser console", capture: "hub capture" };

// --- pure helpers (exported for tests) ---------------------------------------------------------

// The same states and tones as the Servers page (servers.js toneFor and stateLabel).
function dashTone(server) {
  if (!server) return "unknown";
  if (server.state === "unreachable") return "fault";
  if (server.state === "attention") {
    return (server.attention || []).some((item) => /critical|fault|non-recoverable/i.test(item)) ? "fault" : "warn";
  }
  if (server.state === "ok") return "ok";
  if (server.state === "off") return "off";
  return "unknown";
}

function dashStateLabel(server) {
  if (!server) return DASH_LABELS.unknown;
  if (server.checking && !server.checked) return "Checking…";
  return DASH_LABELS[server.state] || server.state || "Unknown";
}

function dashAge(seconds) {
  if (typeof seconds !== "number" || !(seconds >= 0)) return "";
  if (seconds < 45) return "just now";
  if (seconds < 5400) return `${Math.max(1, Math.round(seconds / 60))} min ago`;
  if (seconds < 129600) return `${Math.round(seconds / 3600)} h ago`;
  return `${Math.round(seconds / 86400)} d ago`;
}

// The servers to show, in the fleet's order (the hub sorts by state), then any only the snapshot
// list knows. "@console" and anything that is not a bmc-targets.ini name are left out.
function dashServerNames(fleet, snapshots) {
  const names = [];
  const add = (name) => {
    if (typeof name === "string" && name !== DASH_CONSOLE_ID && DASH_NAME.test(name) && !names.includes(name)) names.push(name);
  };
  for (const server of Array.isArray(fleet?.servers) ? fleet.servers : []) add(server?.name);
  for (const snap of Array.isArray(snapshots?.servers) ? snapshots.servers : []) add(snap?.server);
  return names;
}

function dashHottest(server) {
  const hottest = server?.hottest;
  if (!hottest || hottest.value === undefined || hottest.value === null) return null;
  return `${hottest.name || "Hottest"} ${hottest.value} °C`;
}

// What needs attention: the hub's error first, then its attention list.
function dashAttention(server, limit = 3) {
  const lines = [];
  if (server?.error) lines.push(String(server.error));
  for (const item of Array.isArray(server?.attention) ? server.attention : []) lines.push(String(item));
  return { shown: lines.slice(0, limit), more: Math.max(0, lines.length - limit) };
}

// "Taken 2 min ago · BMC preview", with why it is an older frame when it is. `elapsed` is the
// seconds since the hub answered (the age it gave was right then).
function dashSnapshotLine(snap, elapsed = 0) {
  if (!snap || !snap.has_frame) {
    if (snap?.error) return `No snapshot: ${snap.error}`;
    return snap ? "No snapshot yet" : "Checking for a snapshot…";
  }
  const parts = [`Taken ${dashAge((snap.age_s || 0) + Math.max(0, elapsed))}`];
  parts.push(DASH_SOURCES[snap.source] || snap.source || "unknown source");
  if (snap.kept_by === "screen reading") parts.push("from the last screen reading");
  if (snap.error) parts.push(`new snapshot failed: ${snap.error}`);
  return parts.join(" · ");
}

function dashImageUrl(name, snap) {
  if (!snap?.has_frame || !DASH_NAME.test(name || "")) return null;
  const version = String(snap.sha256 || snap.taken_at || "").slice(0, 16);
  return `/hub/api/snapshots/${encodeURIComponent(name)}/image${version ? `?v=${encodeURIComponent(version)}` : ""}`;
}

// Everything one tile shows.
function dashTileModel(name, server, snap, elapsed = 0) {
  const attention = dashAttention(server);
  const age = snap?.has_frame ? (snap.age_s || 0) + Math.max(0, elapsed) : null;
  return {
    name,
    tone: dashTone(server),
    label: dashStateLabel(server),
    power: server?.power || null,
    hottest: dashHottest(server),
    attention: attention.shown,
    more: attention.more,
    image: dashImageUrl(name, snap),
    shotLine: dashSnapshotLine(snap, elapsed),
    // An old picture, or one kept because the last try failed, is dimmed so it is not read as live.
    shotStale: !!snap?.has_frame && (age > 600 || !!snap.error),
    console: { href: `#console=${encodeURIComponent(name)}`, label: "Open console" },
    details: { href: `/servers.html#server-${encodeURIComponent(name)}`, label: "Details" },
  };
}

function dashCountsLine(models) {
  const total = models.length;
  if (!total) return "No servers configured";
  const count = (tone) => models.filter((model) => model.tone === tone).length;
  const parts = [`${total} server${total === 1 ? "" : "s"}`];
  const faults = count("fault"), warns = count("warn");
  if (faults) parts.push(`${faults} with a fault`);
  if (warns) parts.push(`${warns} need${warns === 1 ? "s" : ""} attention`);
  return parts.join(" · ");
}

// --- the page --------------------------------------------------------------------------------

// env: {document, fetch, poll (poll.js), now}. Returns the dashboard's handle; start() begins.
function createDashboard(env) {
  const doc = env.document;
  const now = env.now || (() => Date.now());
  const $ = (id) => doc.getElementById(id);
  const section = $("dashboard"), grid = $("dashboard-grid"), count = $("dashboard-count"), note = $("dashboard-note");
  if (!section || !grid) return null;
  const rackView = $("rack-view");
  let fleet = null;           // /hub/api/fleet, from console:status
  let fleetFailed = false;
  const snaps = new Map();    // name -> {meta, at}
  let listed = false;         // GET /hub/api/snapshots answered once
  const tiles = new Map();    // name -> {node, img, src}
  let loop = null;

  function el(tag, props = {}, ...children) {
    const node = doc.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key.startsWith("data-") || key.startsWith("aria-") || key === "title" || key === "role") node.setAttribute(key, value === true ? "" : value);
      else node[key] = value;
    }
    node.append(...children.filter((child) => child !== null && child !== undefined && child !== false));
    return node;
  }

  const shown = () => !doc.hidden && !section.hidden && !(rackView && rackView.hidden);

  function models() {
    const servers = new Map((fleet?.servers || []).map((server) => [server.name, server]));
    return dashServerNames(fleet, { servers: [...snaps.keys()].map((server) => ({ server })) }).map((name) => {
      const held = snaps.get(name);
      return dashTileModel(name, servers.get(name), held?.meta, held ? (now() - held.at) / 1000 : 0);
    });
  }

  function tileNode(model) {
    const previous = tiles.get(model.name);
    let img = previous?.img || null;
    if (model.image && (!img || previous.src !== model.image)) {
      img = el("img", { src: model.image, alt: `${model.name}'s screen`, loading: "lazy", decoding: "async" });
    }
    const shot = el("a", { class: `dash-shot${model.shotStale ? " stale" : ""}`, href: model.console.href,
      "aria-label": `Open ${model.name}'s BMC console` },
      model.image ? img : el("span", { class: "dash-noshot", text: "No snapshot" }));
    const facts = [model.power ? `Power ${model.power}` : "Power unknown", model.hottest ? `Hottest ${model.hottest}` : null]
      .filter(Boolean);
    const node = el("article", { class: "dash-tile", "data-tone": model.tone, "data-server": model.name },
      shot,
      el("p", { class: "dash-shot-meta", text: model.shotLine }),
      el("header", { class: "dash-tile-head" },
        el("span", { class: "dash-dot", "data-tone": model.tone, "aria-hidden": "true" }),
        el("h3", { text: model.name }),
        el("span", { class: "status-badge", "data-tone": model.tone, text: model.label })),
      el("p", { class: "dash-facts", text: facts.join(" · ") }),
      model.attention.length ? el("ul", { class: "dash-attention", "aria-label": `${model.name} needs attention` },
        ...model.attention.map((line) => el("li", { text: line })),
        model.more ? el("li", { class: "dash-more", text: `and ${model.more} more` }) : null) : null,
      el("div", { class: "dash-actions" },
        el("a", { class: "btn btn-primary", href: model.console.href, text: model.console.label }),
        el("a", { class: "btn-text", href: model.details.href, text: model.details.label })));
    tiles.set(model.name, { node, img, src: model.image });
    return node;
  }

  let signature = null;
  function render() {
    const list = models();
    // Redraw only when something shown changed, so a focused tile keeps its focus between polls.
    const next = JSON.stringify([list, !!fleet, listed, fleetFailed]);
    if (next === signature) return list;
    signature = next;
    for (const name of [...tiles.keys()]) if (!list.some((model) => model.name === name)) tiles.delete(name);
    grid.replaceChildren(...list.map(tileNode));
    if (count) count.textContent = fleet || listed ? dashCountsLine(list) : "…";
    if (note) {
      note.hidden = list.length > 0 && !fleetFailed;
      note.textContent = fleetFailed ? "The hub is not answering; server states may be out of date." :
        fleet || listed ? "No servers configured. Add them to bmc-targets.ini on the hub." : "Loading the servers…";
    }
    return list;
  }

  async function getJson(path) {
    const response = await env.fetch(path, { credentials: "same-origin", cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }

  // One refresh: the hub's list once, then each server in turn (one BMC at a time).
  async function refresh() {
    let ok = 0, failed = 0;
    if (!listed) {
      try {
        const listing = await getJson("/hub/api/snapshots");
        listed = true;
        for (const meta of listing.servers || []) {
          if (meta?.server && meta.server !== DASH_CONSOLE_ID) snaps.set(meta.server, { meta, at: now() });
        }
        render();
      } catch (error) {
        return false;
      }
    }
    for (const name of dashServerNames(fleet, { servers: [...snaps.keys()].map((server) => ({ server })) })) {
      if (!shown()) break;  // hidden or left mid-way: stop asking
      try {
        snaps.set(name, { meta: await getJson(`/hub/api/snapshots/${encodeURIComponent(name)}`), at: now() });
        ok += 1;
      } catch (error) {
        failed += 1;
      }
      render();
    }
    return failed === 0 || ok > 0;
  }

  function start() {
    doc.addEventListener("console:status", (event) => {
      const state = event.detail || {};
      if (state.fleet) { fleet = state.fleet; fleetFailed = false; }
      else if (state.failed?.fleet) fleetFailed = true;
      render();
    });
    render();
    if (env.poll && typeof env.poll.every === "function") {
      loop = env.poll.every(DASH_REFRESH_MS, refresh, { immediate: true, when: shown, wakeOn: ["rack:view", "rack:home-mode"] });
    } else if (shown()) {
      refresh();
    }
    return api;
  }

  const api = { start, render, refresh, shown, get loop() { return loop; } };
  return api;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { dashTone, dashStateLabel, dashAge, dashServerNames, dashHottest, dashAttention, dashSnapshotLine,
    dashImageUrl, dashTileModel, dashCountsLine, createDashboard, DASH_CONSOLE_ID, DASH_REFRESH_MS };
}

if (typeof document !== "undefined" && typeof document.getElementById === "function" && typeof window !== "undefined") {
  document.addEventListener("DOMContentLoaded", () => {
    const dashboard = createDashboard({ document, fetch: (...args) => window.fetch(...args),
      poll: window.kvmPoll || null, now: () => Date.now() });
    dashboard?.start();
  });
}
