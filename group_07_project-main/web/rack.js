// The home page (docs/RACK.md): the dashboard (dashboard.js) by default, or every server at its
// real place in the rack, drawn flat (2D) or as an aisle (3D).
//
// The layout comes from the hub (GET /hub/api/racks): racks with a height in U, each
// holding servers (bmc-targets.ini names, or "@console" for the IP-KVM console's machine)
// and other equipment, each a U range. The 2D view draws every rack to scale; the 3D
// view (rack_3d.js) builds the same racks as an aisle. Admins edit the layout here and
// save it with the version they started from, so two editors cannot overwrite each other.
// The pure functions at the top are the layout maths and the editor's state; the DOM
// code below them only draws.

const RACK_CONSOLE_ID = "@console";
const RACK_KINDS = { switch: "Switch", pdu: "PDU", "patch-panel": "Patch panel", blank: "Blank panel", other: "Other" };
const RACK_LIMITS = { racks: 16, items: 240, min: 1, max: 60, name: 48 };

function rackAlertEntries(fleet, selected) {
  return (Array.isArray(fleet?.servers) ? fleet.servers : [])
    .filter((server) => server && (server.state === "attention" || server.state === "unreachable"))
    .sort((a, b) => Number(b.name === selected) - Number(a.name === selected))
    .map((server) => {
      const tone = server.state === "unreachable" ||
        (Array.isArray(server.attention) ? server.attention : []).some((item) =>
          /critical|fault|non-recoverable/i.test(item)) ? "fault" : "warn";
      return { name: String(server.name || "Unknown server"), tone,
        label: server.state === "unreachable" ? "Unreachable" : tone === "fault" ? "Error" : "Warning" };
    });
}

// --- layout maths ------------------------------------------------------------------

// Where an item sits in a rack drawn `unitPx` per U, top down: U1 is at the bottom.
function rackItemBox(rackHeight, item, unitPx) {
  return { top: (rackHeight - (item.bottom + item.height - 1)) * unitPx, height: item.height * unitPx };
}

// The U under a point `offsetY` pixels below the top of the rack, clamped to the rack.
function rackUnitAt(rackHeight, offsetY, unitPx) {
  const unit = rackHeight - Math.floor(offsetY / unitPx);
  return Math.max(1, Math.min(rackHeight, unit));
}

// Pixels per U so the tallest rack fits `availablePx`; every rack shares it, so they are to scale.
function rackUnitScale(tallestU, availablePx) {
  return Math.max(10, Math.min(22, Math.floor(availablePx / Math.max(1, tallestU))));
}

function rackItemName(item) {
  if (item.server === RACK_CONSOLE_ID) return "IP-KVM console";
  if (item.server) return item.server;
  return item.label || RACK_KINDS[item.kind] || "Equipment";
}

// The "info needed" marker: the hub has open questions about a server's hardware (hardware_ui.js).
// It is not a fault, so it never changes the item's state colour.
function rackInfoLabel(open) {
  return `info needed: ${open} question${open === 1 ? "" : "s"} (Servers page)`;
}

function rackWholeNumber(value) {
  return typeof value === "number" && Number.isInteger(value) ? value : null;
}

// Why a U range cannot go in this rack (null when it can). `skipKey` is the item being moved.
function rackRangeProblem(rack, bottom, height, skipKey) {
  bottom = rackWholeNumber(bottom); height = rackWholeNumber(height);
  if (height === null || height < RACK_LIMITS.min || height > RACK_LIMITS.max) return `Height must be ${RACK_LIMITS.min}–${RACK_LIMITS.max} U.`;
  if (bottom === null || bottom < 1) return "The bottom U must be 1 or more.";
  const rackHeight = rackWholeNumber(rack?.height);
  if (rackHeight !== null && bottom + height - 1 > rackHeight) {
    return `U${bottom}–U${bottom + height - 1} does not fit a ${rackHeight}U rack.`;
  }
  for (const other of rack?.items || []) {
    if (skipKey !== undefined && other.key === skipKey) continue;
    if (bottom <= other.bottom + other.height - 1 && other.bottom <= bottom + height - 1) {
      return `Overlaps ${rackItemName(other)} at U${Math.max(bottom, other.bottom)}.`;
    }
  }
  return null;
}

// The lowest bottom U where `height` U fit, or null.
function rackFreeBottom(rack, height) {
  for (let bottom = 1; bottom + height - 1 <= (rack?.height || 0); bottom++) {
    if (!rackRangeProblem(rack, bottom, height)) return bottom;
  }
  return null;
}

// Every problem in a layout, as the hub would report it: [{rack, item, message}].
function rackProblems(layout) {
  const problems = [];
  const racks = layout?.racks || [];
  if (racks.length > RACK_LIMITS.racks) problems.push({ message: `At most ${RACK_LIMITS.racks} racks.` });
  const count = racks.reduce((sum, rack) => sum + (rack.items || []).length, 0);
  if (count > RACK_LIMITS.items) problems.push({ message: `At most ${RACK_LIMITS.items} items in all.` });
  const placed = new Map();
  let consoles = 0;
  for (const rack of racks) {
    const where = String(rack.name || "").trim() || "Unnamed rack";
    if (!String(rack.name || "").trim()) problems.push({ rack: rack.key, message: "A rack needs a name." });
    else if (String(rack.name).trim().length > RACK_LIMITS.name) problems.push({ rack: rack.key, message: `${where}: name is too long.` });
    const height = rackWholeNumber(rack.height);
    if (height === null || height < RACK_LIMITS.min || height > RACK_LIMITS.max) {
      problems.push({ rack: rack.key, message: `${where}: height must be ${RACK_LIMITS.min}–${RACK_LIMITS.max} U.` });
    }
    const seen = [];
    for (const item of rack.items || []) {
      const problem = rackRangeProblem({ height, items: seen }, item.bottom, item.height);
      if (problem) problems.push({ rack: rack.key, item: item.key, message: `${where}: ${rackItemName(item)}: ${problem}` });
      seen.push(item);
      if (item.server) {
        if (placed.has(item.server)) {
          problems.push({ rack: rack.key, item: item.key, message: `${item.server} is placed twice.` });
        }
        placed.set(item.server, rack.key);
        if (item.server === RACK_CONSOLE_ID || item.console) consoles += 1;
      }
    }
  }
  if (consoles > 1) problems.push({ message: "Only one server can be the IP-KVM console's machine." });
  return problems;
}

function rackPlacedServers(layout) {
  return (layout?.racks || []).flatMap((rack) => (rack.items || []).filter((item) => item.server).map((item) => item.server));
}

// The machines in a server list: "@console" is a way to reach the console, not a machine,
// so it is never counted (an older hub listed it among the servers).
function rackMachines(servers) {
  return (servers || []).filter((server) => server !== RACK_CONSOLE_ID);
}

// Servers that exist but have no place yet, in the hub's order.
function rackUnplaced(servers, layout) {
  const placed = new Set(rackPlacedServers(layout));
  return rackMachines(servers).filter((server) => !placed.has(server));
}

// Servers in the layout that no longer exist (renamed or removed from bmc-targets.ini).
function rackMissing(servers, layout) {
  const known = new Set(servers || []);
  return rackMachines(rackPlacedServers(layout)).filter((server) => !known.has(server));
}

// The item the IP-KVM console shows: the server marked "console", else "@console" when that
// entry is placed, else null (the console can still be placed or assigned).
function rackConsoleMachine(layout) {
  const items = (layout?.racks || []).flatMap((rack) => rack.items || []).filter((item) => item.server);
  const marked = items.find((item) => item.console && item.server !== RACK_CONSOLE_ID);
  if (marked) return marked.server;
  return items.some((item) => item.server === RACK_CONSOLE_ID) ? RACK_CONSOLE_ID : null;
}

function rackCounts(view) {
  const racks = view?.racks || [];
  const units = racks.reduce((sum, rack) => sum + (rack.height || 0), 0);
  const used = racks.reduce((sum, rack) => sum + (rack.items || []).reduce((n, item) => n + item.height, 0), 0);
  return { racks: racks.length, placed: rackMachines(rackPlacedServers(view)).length,
    unplaced: rackUnplaced(view?.servers, view).length, missing: rackMissing(view?.servers, view).length,
    units, used };
}

function rackLegendText(view) {
  if (!view) return "Rack layout unavailable";
  const counts = rackCounts(view);
  const servers = rackMachines(view.servers).length;
  if (!counts.racks) return `No rack layout yet · ${servers} server${servers === 1 ? "" : "s"}`;
  const parts = [`${counts.racks} rack${counts.racks === 1 ? "" : "s"}`, `${counts.placed} placed`];
  if (counts.unplaced) parts.push(`${counts.unplaced} unplaced`);
  if (counts.missing) parts.push(`${counts.missing} missing`);
  parts.push(`${counts.used}/${counts.units} U used`);
  return parts.join(" · ");
}

// When nothing is laid out, the 3D aisle shows empty racks. The IP-KVM console is a connection,
// not a server, so it is not drawn as one.
function rackFallbackLayout() {
  const racks = [];
  for (let n = 0; n < 8; n++) racks.push({ key: `fallback-${n}`, name: `Rack ${String(n + 1).padStart(2, "0")}`, height: 42, items: [] });
  return { fallback: true, racks };
}

// The home view a preference names: "dashboard" (the default), "2d" or "3d". Performance mode
// never shows 3D; an older or unknown value shows the dashboard.
function rackHomeMode(rackView, perfMode) {
  if (rackView === "3d") return perfMode ? "dashboard" : "3d";
  return rackView === "2d" ? "2d" : "dashboard";
}

// What opening a server does: the console view for the IP-KVM machine, else its Servers card.
// The console is told which server it is (null for the bare "@console" entry), so it shows that
// server's BMC video and says so, rather than whichever BMC is the default.
function rackOpenTarget(item) {
  if (!item?.server) return null;
  if (item.server === RACK_CONSOLE_ID || item.console) {
    const server = item.server === RACK_CONSOLE_ID ? null : item.server;
    return { kind: "console", server, href: rackConsoleHash(server), label: "Open console" };
  }
  return { kind: "servers", href: `/servers.html#server-${encodeURIComponent(item.server)}`, label: "Open server details" };
}

// The console view's URL fragment: #console, or #console=<server> to show that server.
const RACK_SERVER_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;  // bmc-targets.ini names
function rackConsoleHash(server) {
  return server && RACK_SERVER_NAME.test(server) ? `#console=${encodeURIComponent(server)}` : "#console";
}

// Which view a fragment opens, and the server it names: {view: "console" | "rack", server}.
// A name that is not a bmc-targets.ini name is dropped, never shown or sent on.
function rackHashView(hash) {
  const match = /^#console(?:=(.*))?$/.exec(hash || "");
  if (!match) return { view: "rack", server: null };
  let server = null;
  try { server = match[1] ? decodeURIComponent(match[1]) : null; } catch { server = null; }
  return { view: "console", server: server && RACK_SERVER_NAME.test(server) ? server : null };
}

// --- the editor's draft ------------------------------------------------------------

// A working copy of the layout. Racks and items get local keys so a selection survives
// sorting; the keys are dropped when the layout is sent.
function createRackDraft(view) {
  let counter = 0;
  const key = (prefix) => `${prefix}${++counter}`;
  const racks = (view?.racks || []).map((rack) => ({
    key: key("r"), id: rack.id || null, name: rack.name || "", height: rack.height,
    items: (rack.items || []).map((item) => ({ ...item, key: key("i") })),
  }));
  function strip(list) {
    return list.map((rack) => {
      const out = { name: String(rack.name || "").trim(), height: rack.height,
        items: rack.items.map(({ key: _key, ...item }) => item).sort((a, b) => a.bottom - b.bottom) };
      if (rack.id) out.id = rack.id;
      return out;
    });
  }
  const original = JSON.stringify(strip(racks));
  const findRack = (rackKey) => racks.find((rack) => rack.key === rackKey) || null;
  function findItem(itemKey) {
    for (const rack of racks) {
      const item = rack.items.find((entry) => entry.key === itemKey);
      if (item) return { rack, item };
    }
    return null;
  }
  const sort = (rack) => rack.items.sort((a, b) => a.bottom - b.bottom);
  return {
    racks,
    findRack, findItem,
    addRack(name, height = 42) {
      if (racks.length >= RACK_LIMITS.racks) return null;
      const rack = { key: key("r"), id: null, name: name || `Rack ${racks.length + 1}`, height, items: [] };
      racks.push(rack);
      return rack;
    },
    updateRack(rackKey, changes) {
      const rack = findRack(rackKey);
      if (!rack) return null;
      if ("name" in changes) rack.name = String(changes.name ?? "");
      if ("height" in changes) rack.height = changes.height;
      return rack;
    },
    removeRack(rackKey) {
      const index = racks.findIndex((rack) => rack.key === rackKey);
      if (index < 0) return false;
      racks.splice(index, 1);
      return true;
    },
    // Place a server or a piece of equipment; returns {item} or {error}.
    place(rackKey, fields) {
      const rack = findRack(rackKey);
      if (!rack) return { error: "Pick a rack first." };
      const problem = rackRangeProblem(rack, fields.bottom, fields.height);
      if (problem) return { error: problem };
      let item;
      if (fields.server) {
        if (rackPlacedServers({ racks }).includes(fields.server)) return { error: `${fields.server} is already in a rack.` };
        item = { key: key("i"), server: fields.server, bottom: fields.bottom, height: fields.height };
        if (fields.console && fields.server !== RACK_CONSOLE_ID) item.console = true;
      } else if (RACK_KINDS[fields.kind]) {
        item = { key: key("i"), kind: fields.kind, label: String(fields.label || "").trim(), bottom: fields.bottom, height: fields.height };
      } else {
        return { error: "Pick a server or a kind of equipment." };
      }
      rack.items.push(item);
      sort(rack);
      return { item };
    },
    // Move or resize an item, possibly into another rack; returns {item} or {error}.
    move(itemKey, changes) {
      const found = findItem(itemKey);
      if (!found) return { error: "That item is no longer in the layout." };
      const target = changes.rack ? findRack(changes.rack) : found.rack;
      if (!target) return { error: "Pick a rack first." };
      const bottom = changes.bottom ?? found.item.bottom;
      const height = changes.height ?? found.item.height;
      const problem = rackRangeProblem(target, bottom, height, itemKey);
      if (problem) return { error: problem };
      Object.assign(found.item, { bottom, height });
      if ("label" in changes && !found.item.server) found.item.label = String(changes.label || "").trim();
      if ("kind" in changes && !found.item.server && RACK_KINDS[changes.kind]) found.item.kind = changes.kind;
      if ("console" in changes && found.item.server && found.item.server !== RACK_CONSOLE_ID) {
        if (changes.console) found.item.console = true; else delete found.item.console;
      }
      if (target !== found.rack) {
        found.rack.items.splice(found.rack.items.indexOf(found.item), 1);
        target.items.push(found.item);
      }
      sort(target);
      return { item: found.item };
    },
    remove(itemKey) {
      const found = findItem(itemKey);
      if (!found) return false;
      found.rack.items.splice(found.rack.items.indexOf(found.item), 1);
      return true;
    },
    problems: () => rackProblems({ racks }),
    dirty: () => JSON.stringify(strip(racks)) !== original,
    payload: (version) => ({ version, racks: strip(racks) }),
  };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { rackAlertEntries, rackItemBox, rackUnitAt, rackUnitScale, rackRangeProblem, rackFreeBottom,
    rackProblems, rackUnplaced, rackMissing, rackCounts, rackLegendText, rackFallbackLayout, rackOpenTarget,
    rackConsoleMachine, rackConsoleHash, rackHashView, rackHomeMode,
    createRackDraft, rackItemName, rackInfoLabel, RACK_CONSOLE_ID };
}

// --- the page -------------------------------------------------------------------

if (typeof document !== "undefined" && typeof document.getElementById === "function") document.addEventListener("DOMContentLoaded", () => {
  const $ = (id) => document.getElementById(id);
  // announceConsoleMachine() sets window.rackConsoleMachine (an object app.js reads), which in a
  // plain script replaces the global function of that name: keep the function here first.
  const consoleMachineOf = rackConsoleMachine;
  const rackView = $("rack-view");
  const consoleView = $("console-view");
  const back = $("rack-back");
  if (!rackView || !consoleView || !back) return;
  const scene = document.querySelector(".rack-scene");
  const mode3d = $("rack-mode-3d"), mode2d = $("rack-mode-2d"), modeDash = $("rack-mode-dash"), dashboard = $("dashboard");
  const elevation = $("rack-elevation"), elevations = $("rack-elevations"), picker = $("rack-picker");
  const editButton = $("rack-edit"), addRackButton = $("rack-add"), editor = $("rack-editor");
  const fallbackPrefs = { rackView: "dashboard", perfMode: false, landing: "rack", showUnplaced: true };
  const prefs = window.uiPrefs || { get: (name) => fallbackPrefs[name], set() {} };
  const el = (tag, props = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (name === "class") node.className = value;
      else if (name === "text") node.textContent = value;
      else if (name === "style") Object.assign(node.style, value);
      else if (name.startsWith("data-") || name.startsWith("aria-") || name === "role" || name === "title") node.setAttribute(name, value === true ? "" : value);
      else node[name] = value;
    }
    node.append(...children.filter((child) => child !== null && child !== undefined && child !== false));
    return node;
  };

  let view = null;            // GET /hub/api/racks
  let status = {};            // the latest console:status
  let fleetSignature = "";
  let draft = null;           // the editor's working copy, while editing
  let selectedKey = null;     // the item being edited
  let pickedRack = null;      // the rack shown on narrow screens
  let selected3d = null;      // the server picked in the 3D aisle
  let alertSignature = null;

  // --- view switching -----------------------------------------------------------

  function show(which) {
    const inConsole = which === "console";
    rackView.hidden = inConsole;
    consoleView.hidden = !inConsole;
    back.hidden = !inConsole;
    document.body.classList.toggle("rack-mode", !inConsole);
    document.dispatchEvent(new CustomEvent("rack:view", { detail: { view: which } }));
    if (inConsole) $("capture-area")?.focus?.();
    else renderElevations();
  }
  // The fragment names the server (#console=x10), so the console shows it and a reload keeps it.
  function openConsole(server) { location.hash = rackConsoleHash(server).slice(1); show("console"); }
  function openItem(item) {
    const target = rackOpenTarget(item);
    if (!target) return;
    if (target.kind === "console") openConsole(target.server); else location.href = target.href;
  }

  // Editing the layout always shows the 2D rack.
  function currentMode() {
    return draft ? "2d" : rackHomeMode(prefs.get("rackView"), !!prefs.get("perfMode"));
  }
  function applyMode() {
    const mode = currentMode();
    const flat = mode !== "3d";  // the dashboard and the 2D rack share the flat page layout
    scene.classList.toggle("two-d", flat);
    rackView.classList.toggle("two-d", flat);
    rackView.classList.toggle("dash-mode", mode === "dashboard");
    elevation.hidden = mode !== "2d";
    if (dashboard) dashboard.hidden = mode !== "dashboard";
    for (const [button, which] of [[modeDash, "dashboard"], [mode2d, "2d"], [mode3d, "3d"]]) {
      button?.setAttribute("aria-pressed", String(mode === which));
    }
    if (modeDash) modeDash.disabled = !!draft;
    mode3d.disabled = !!prefs.get("perfMode") || !!draft;
    mode3d.title = prefs.get("perfMode") ? "Performance mode turns the 3D view off (Settings)" : "";
    scene.dispatchEvent(new CustomEvent("rack:mode", { detail: { mode } }));
    document.dispatchEvent(new CustomEvent("rack:home-mode", { detail: { mode } }));
    renderEyebrow();
    if (mode === "2d") renderElevations(); else if (mode === "3d") load3d();
  }
  // The 3D aisle (rack_3d.js, and three.js behind it) is fetched only when 3D is first shown.
  let loading3d = null;
  function load3d() {
    if (loading3d || prefs.get("perfMode")) return;
    const load = typeof window.kvmLoadRack3d === "function" ? () => window.kvmLoadRack3d() : () => import("./rack_3d.js?v=psu1");
    loading3d = Promise.resolve().then(load).then((module) => module?.init?.()).catch((error) => {
      loading3d = null;
      console.warn("3D rack could not be loaded", error);
      scene.dispatchEvent(new CustomEvent("rack:no-webgl"));
    });
  }
  mode3d.addEventListener("click", () => { if (draft) return; prefs.set("rackView", "3d"); applyMode(); });
  mode2d.addEventListener("click", () => { prefs.set("rackView", "2d"); applyMode(); });
  modeDash?.addEventListener("click", () => { if (draft) return; prefs.set("rackView", "dashboard"); applyMode(); });
  document.addEventListener("kvm-ui-prefs", (event) => {
    const changed = event.detail?.changed || [];
    if (changed.includes("rackView") || changed.includes("perfMode")) applyMode();
    if (changed.includes("showUnplaced")) renderSide();
  });
  // WebGL is unavailable: the 3D view cannot be drawn, so show the dashboard.
  scene.addEventListener("rack:no-webgl", () => {
    mode3d.disabled = true;
    mode3d.title = "3D needs WebGL, which this browser has turned off";
    if (currentMode() === "3d") { prefs.set("rackView", "dashboard"); applyMode(); }
  });

  back.addEventListener("click", () => { location.hash = "rack"; show("rack"); });
  window.addEventListener("hashchange", () => show(rackHashView(location.hash).view));

  // --- fleet state per server ---------------------------------------------------

  function serverInfo(id) {
    if (id === RACK_CONSOLE_ID) {
      const power = typeof consolePower === "function" ? consolePower(status) : null;
      const state = power?.state === "on" ? "ok" : power?.state === "off" ? "off" : "unknown";
      return { name: "IP-KVM console", state, power: power?.state || null, attention: [] };
    }
    if (view && !(view.servers || []).includes(id)) return { name: id, state: "missing", power: null, attention: ["not in bmc-targets.ini"] };
    const server = (status.fleet?.servers || []).find((entry) => entry.name === id);
    if (!server) return { name: id, state: "unknown", power: null, attention: [] };
    return { name: id, state: server.state || "unknown", power: server.power || null,
      attention: Array.isArray(server.attention) ? server.attention : [], description: server.description || "",
      infoNeeded: server.info_needed?.open || 0 };
  }
  function itemTitle(item, info) {
    const range = item.height > 1 ? `U${item.bottom}–U${item.bottom + item.height - 1}` : `U${item.bottom}`;
    if (!item.server) return `${rackItemName(item)} (${RACK_KINDS[item.kind] || item.kind}), ${range}`;
    const bits = [item.height ? `${info.name}, ${range}, ${item.height}U` : info.name, `state ${info.state}`];
    if (info.power) bits.push(`power ${info.power}`);
    if (info.attention.length) bits.push(info.attention.slice(0, 3).join("; "));
    if (item.console && item.server !== RACK_CONSOLE_ID) bits.push("IP-KVM console");
    if (info.infoNeeded) bits.push(rackInfoLabel(info.infoNeeded));
    return bits.join(" · ");
  }

  // --- the 2D elevation ---------------------------------------------------------

  function layoutNow() { return draft ? draft : { racks: (view?.racks || []).map((rack) => ({ ...rack, key: rack.id })) }; }

  function renderElevations() {
    if (elevation.hidden || rackView.hidden) return;
    const layout = layoutNow();
    const racks = layout.racks;
    const tallest = Math.max(12, ...racks.map((rack) => rackWholeNumber(rack.height) || 1));
    const unitPx = rackUnitScale(tallest, Math.max(320, (window.innerHeight || 800) - 290));
    elevations.style.setProperty("--u", `${unitPx}px`);
    if (!racks.some((rack) => rack.key === pickedRack)) pickedRack = racks[0]?.key || null;
    picker.replaceChildren(...racks.map((rack) => el("option", { value: rack.key, text: `${rack.name || "Unnamed"} · ${rack.height}U`, selected: rack.key === pickedRack })));
    picker.closest("label").hidden = racks.length < 2;
    const problems = draft ? draft.problems() : [];
    const badItems = new Set(problems.map((problem) => problem.item).filter(Boolean));
    const badRacks = new Set(problems.filter((problem) => problem.rack && !problem.item).map((problem) => problem.rack));
    elevations.replaceChildren(...racks.map((rack, index) => rackColumn(rack, index, unitPx, badItems, badRacks.has(rack.key))));
    const empty = $("rack-empty");
    empty.hidden = racks.length > 0;
    empty.textContent = !view ? "The rack layout could not be loaded from the hub." :
      draft ? "No racks yet: add one with Add rack." :
      view.can_edit ? "No rack layout yet. Choose Edit layout, add a rack with its height, then place each server at its U position." :
      "No rack layout has been set up yet. An admin can map the servers to their racks.";
    renderSide();
    renderProblems(problems);
    if (draft) syncEditorFields();
  }

  function rackColumn(rack, index, unitPx, badItems, badRack) {
    const height = rackWholeNumber(rack.height) && rack.height >= 1 && rack.height <= 60 ? rack.height : 42;
    const head = el("header", { class: "rack-elev-head" });
    if (draft) {
      const name = el("input", { class: "rack-name-input", value: rack.name, maxLength: RACK_LIMITS.name, "aria-label": `Name of rack ${index + 1}` });
      name.addEventListener("input", () => { draft.updateRack(rack.key, { name: name.value }); renderProblems(draft.problems()); refreshRackSelects(); });
      const size = el("input", { class: "rack-height-input", type: "number", min: 1, max: 60, step: 1, value: rack.height,
        "aria-label": `Height of ${rack.name || "rack " + (index + 1)} in U` });
      size.setAttribute("list", "rack-heights");
      size.addEventListener("change", () => { draft.updateRack(rack.key, { height: Number(size.value) }); renderElevations(); });
      const remove = el("button", { type: "button", class: "rack-delete", text: "Delete", "aria-label": `Delete ${rack.name || "this rack"}` });
      remove.addEventListener("click", () => {
        if (rack.items.length && !confirm(`Delete ${rack.name || "this rack"}? Its ${rack.items.length} item(s) become unplaced (until you save).`)) return;
        draft.removeRack(rack.key);
        if (selectedKey && !draft.findItem(selectedKey)) selectedKey = null;
        renderElevations(); fillEditor();
      });
      head.append(name, el("label", { class: "rack-height-label" }, size, el("span", { text: "U" })), remove);
    } else {
      const servers = rack.items.filter((item) => item.server).length;
      head.append(el("strong", { text: rack.name }), el("span", { text: `${rack.height}U · ${servers} server${servers === 1 ? "" : "s"}` }));
    }
    const units = el("ol", { class: "rack-elev-units", "aria-hidden": "true" });
    const labelEvery = unitPx >= 13 ? 1 : 2;
    for (let unit = height; unit >= 1; unit--) units.append(el("li", { text: unit % labelEvery === 0 || unit === 1 ? String(unit) : "" }));
    const slots = el("div", { class: "rack-elev-slots", style: { height: `${height * unitPx}px` } });
    for (const item of rack.items) slots.append(itemNode({ ...rack, height }, item, unitPx, badItems.has(item.key)));
    if (draft) wireDrop(slots, rack, unitPx);
    return el("section", { class: `rack-elev${rack.key === pickedRack ? " picked" : ""}${badRack ? " bad" : ""}`, "data-rack": rack.key,
      "aria-label": `${rack.name || "Unnamed rack"}, ${rack.height}U` },
      head, el("div", { class: "rack-elev-body" }, units, slots));
  }

  // The "info needed" triangle: opens the Servers page's "Fill in server info" panel for the server.
  // (The whole item stays the console button; keyboard users get the same panel on the Servers page.)
  function infoMarker(server, open) {
    const marker = el("span", { class: "rack-item-info", text: "⚠", title: `${rackInfoLabel(open)}: click to fill in`, "aria-hidden": "true" });
    marker.addEventListener("click", (event) => {
      event.stopPropagation();
      location.assign(`/servers.html#info-${encodeURIComponent(server)}`);
    });
    return marker;
  }

  function itemNode(rack, item, unitPx, bad) {
    const box = rackItemBox(rack.height, item, unitPx);
    const info = item.server ? serverInfo(item.server) : null;
    const range = item.height > 1 ? `U${item.bottom}–${item.bottom + item.height - 1}` : `U${item.bottom}`;
    const meta = item.server ? [`${item.height}U`, info.power ? `power ${info.power}` : null].filter(Boolean).join(" · ")
      : `${RACK_KINDS[item.kind] || item.kind} · ${item.height}U`;
    const interactive = !!(draft || item.server);
    const node = el(interactive ? "button" : "div", {
      class: `rack-item${item.server ? " server" : " device"}${bad ? " bad" : ""}${item.key === selectedKey ? " selected" : ""}${item.height === 1 ? " one-u" : ""}`,
      type: interactive ? "button" : undefined, title: itemTitle(item, info || {}),
      "data-state": info?.state, "data-kind": item.kind, "data-key": item.key,
      "aria-label": draft ? `Edit ${rackItemName(item)}, ${range}` : item.server ? `${itemTitle(item, info)}. ${rackOpenTarget(item).label}` : undefined,
      style: { top: `${box.top}px`, height: `${box.height}px` } },
      item.server ? el("i", { class: "rack-led", "aria-hidden": "true" }) : null,
      el("span", { class: "rack-item-name", text: item.server ? info.name : rackItemName(item) }),
      el("span", { class: "rack-item-meta", text: meta }),
      info?.infoNeeded && !draft ? infoMarker(item.server, info.infoNeeded) : null,
      item.console || item.server === RACK_CONSOLE_ID ? el("span", { class: "rack-item-tag", text: "KVM" }) : null);
    if (draft) {
      node.draggable = true;
      node.addEventListener("dragstart", (event) => startDrag(event, { item: item.key, height: item.height }));
      node.addEventListener("click", () => { selectedKey = item.key; renderElevations(); fillEditor(); bottomInput.focus(); });
    } else if (item.server) {
      node.addEventListener("click", () => openItem(item));
    }
    return node;
  }

  picker.addEventListener("change", () => {
    pickedRack = picker.value;
    for (const column of elevations.querySelectorAll(".rack-elev")) column.classList.toggle("picked", column.dataset.rack === pickedRack);
  });
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(renderElevations, 150);
  });

  // --- unplaced and missing lists -----------------------------------------------

  function renderSide() {
    const layout = layoutNow();
    const servers = view?.servers || [];
    const unplaced = rackUnplaced(servers, layout);
    const missing = rackMissing(servers, layout);
    const showUnplaced = !!draft || prefs.get("showUnplaced") !== false;
    $("rack-unplaced-box").hidden = !showUnplaced || (!unplaced.length && !draft);
    $("rack-unplaced-count").textContent = String(unplaced.length);
    $("rack-unplaced").replaceChildren(...unplaced.map((server) => {
      const info = serverInfo(server);
      const chip = el("button", { type: "button", class: "rack-chip", "data-state": info.state,
        title: draft ? "Drag into a rack, or pick it in the form" : itemTitle({ server, bottom: 0, height: 0 }, info),
        "aria-label": draft ? `Place ${info.name}` : `${info.name}, not in a rack, state ${info.state}. Open it` },
        el("i", { class: "rack-led", "aria-hidden": "true" }), el("span", { text: info.name }));
      if (draft) {
        chip.draggable = true;
        chip.addEventListener("dragstart", (event) => startDrag(event, { server, height: Number(heightInput.value) || 2 }));
        chip.addEventListener("click", () => { selectedKey = null; fillEditor(`server:${server}`); bottomInput.focus(); });
      } else {
        chip.addEventListener("click", () => openItem({ server }));
      }
      return el("li", {}, chip);
    }));
    $("rack-unplaced-hint").textContent = draft ? "Drag a server into a rack, or choose it in the form below." :
      unplaced.length ? "Not in a rack yet. Click one to open it." : "";
    $("rack-missing-box").hidden = !missing.length;
    $("rack-missing").replaceChildren(...missing.map((server) => el("li", { text: server })));
    $("rack-side").hidden = $("rack-unplaced-box").hidden && $("rack-missing-box").hidden && !draft;
  }

  // --- drag and drop --------------------------------------------------------------

  let dragging = null;
  function startDrag(event, what) {
    dragging = what;
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", what.server || what.item);
  }
  function dropRange(event, slots, rack, unitPx) {
    const offset = event.clientY - slots.getBoundingClientRect().top;
    const height = dragging.height || 1;
    const top = rackUnitAt(rack.height, offset, unitPx);
    return { bottom: Math.max(1, top - height + 1), height };
  }
  function wireDrop(slots, rack, unitPx) {
    const ghost = el("div", { class: "rack-ghost", hidden: true, "aria-hidden": "true" });
    slots.append(ghost);
    slots.addEventListener("dragover", (event) => {
      if (!dragging) return;
      event.preventDefault();
      const range = dropRange(event, slots, rack, unitPx);
      const problem = rackRangeProblem(rack, range.bottom, range.height, dragging.item);
      const box = rackItemBox(rack.height, range, unitPx);
      Object.assign(ghost.style, { top: `${box.top}px`, height: `${box.height}px` });
      ghost.hidden = false;
      ghost.classList.toggle("bad", !!problem);
      ghost.textContent = problem || `U${range.bottom}${range.height > 1 ? `–${range.bottom + range.height - 1}` : ""}`;
      event.dataTransfer.dropEffect = problem ? "none" : "move";
    });
    slots.addEventListener("dragleave", (event) => { if (!slots.contains(event.relatedTarget)) ghost.hidden = true; });
    slots.addEventListener("drop", (event) => {
      event.preventDefault();
      ghost.hidden = true;
      if (!dragging) return;
      const range = dropRange(event, slots, rack, unitPx);
      const result = dragging.item ? draft.move(dragging.item, { rack: rack.key, ...range })
        : draft.place(rack.key, { server: dragging.server, ...range });
      dragging = null;
      if (result.error) { feedback(result.error, true); return; }
      selectedKey = result.item.key;
      pickedRack = rack.key;
      renderElevations();
      fillEditor();
    });
  }
  document.addEventListener("dragend", () => { dragging = null; for (const ghost of document.querySelectorAll(".rack-ghost:not(.preview)")) ghost.hidden = true; });

  // --- the editor form ------------------------------------------------------------

  const what = $("rack-item-what"), rackSelect = $("rack-item-rack");
  const bottomInput = $("rack-item-bottom"), heightInput = $("rack-item-height");
  const labelInput = $("rack-item-label"), consoleBox = $("rack-item-console");
  function feedback(text, bad = false) {
    const node = $("rack-item-feedback");
    node.textContent = text || "";
    node.classList.toggle("bad", !!bad);
  }
  function refreshRackSelects() {
    if (!draft) return;
    const current = rackSelect.value;
    rackSelect.replaceChildren(...draft.racks.map((rack) => el("option", { value: rack.key, text: rack.name || "Unnamed rack" })));
    if (draft.findRack(current)) rackSelect.value = current;
    else if (draft.findRack(pickedRack)) rackSelect.value = pickedRack;
  }
  // Fill the form for the selected item, or for a new one (`choice`: "server:<id>" or "kind:<kind>").
  function fillEditor(choice) {
    if (!draft) return;
    refreshRackSelects();
    const found = selectedKey ? draft.findItem(selectedKey) : null;
    if (!found) selectedKey = null;
    const unplaced = rackUnplaced(view?.servers || [], draft);
    const options = [];
    if (found) {
      options.push(el("option", { value: `item:${found.item.key}`, text: `Selected: ${rackItemName(found.item)}` }));
      if (!found.item.server) options.push(...Object.entries(RACK_KINDS).map(([kind, label]) => el("option", { value: `kind:${kind}`, text: `Change to: ${label}` })));
    } else {
      const kinds = el("optgroup", { label: "Other equipment" }, ...Object.entries(RACK_KINDS).map(([kind, label]) => el("option", { value: `kind:${kind}`, text: label })));
      // The IP-KVM console is a connection, not a server, so it is not offered: tick "The IP-KVM
      // console shows this server" on the server it is cabled to instead.
      if (unplaced.length) options.push(el("optgroup", { label: "Unplaced servers" }, ...unplaced.map((server) => el("option", { value: `server:${server}`, text: serverInfo(server).name }))));
      options.push(kinds);
    }
    const previous = what.value;
    what.replaceChildren(...options);
    what.disabled = !!found && !!found.item.server;
    if (found) {
      what.value = `item:${found.item.key}`;
      rackSelect.value = found.rack.key;
      bottomInput.value = found.item.bottom;
      heightInput.value = found.item.height;
      labelInput.value = found.item.label || "";
      consoleBox.checked = !!found.item.console;
    } else {
      if (choice) what.value = choice;
      else if (previous && [...what.querySelectorAll("option")].some((option) => option.value === previous)) what.value = previous;
      const isServer = what.value.startsWith("server:");
      if (!heightInput.value || choice) heightInput.value = isServer ? 2 : 1;
      const rack = draft.findRack(rackSelect.value);
      if (!bottomInput.value || choice) bottomInput.value = rack ? rackFreeBottom(rack, Number(heightInput.value)) || 1 : 1;
      if (choice) { labelInput.value = ""; consoleBox.checked = false; }
    }
    $("rack-item-apply").textContent = found ? "Update" : "Place";
    $("rack-item-remove").hidden = !found;
    $("rack-item-clear").hidden = !found;
    syncEditorFields();
  }
  function syncEditorFields() {
    if (!draft) return;
    const found = selectedKey ? draft.findItem(selectedKey) : null;
    const choice = what.value || "";
    const isServer = found ? !!found.item.server : choice.startsWith("server:");
    const server = found?.item.server || (choice.startsWith("server:") ? choice.slice(7) : null);
    $("rack-item-label-row").hidden = isServer;
    $("rack-item-console-row").hidden = !isServer || server === RACK_CONSOLE_ID;
    const rack = draft.findRack(rackSelect.value);
    $("rack-item-apply").disabled = !rack || !choice;
    for (const ghost of elevations.querySelectorAll(".rack-ghost.preview")) ghost.remove();
    if (!rack) { feedback(draft.racks.length ? "Pick a rack." : "Add a rack first.", true); return; }
    const bottom = Number(bottomInput.value), height = Number(heightInput.value);
    const problem = rackRangeProblem(rack, bottom, height, found?.item.key);
    feedback(problem || `Fits ${rack.name || "the rack"} at U${bottom}${height > 1 ? `–U${bottom + height - 1}` : ""}.`, !!problem);
    // Show the range being typed in the rack itself.
    const slots = elevations.querySelector(`.rack-elev[data-rack="${rack.key}"] .rack-elev-slots`);
    if (!slots || !Number.isInteger(bottom) || !Number.isInteger(height) || height < 1 || bottom < 1) return;
    const unitPx = parseFloat(elevations.style.getPropertyValue("--u")) || 16;
    const shownBottom = Math.min(bottom, rack.height), shownHeight = Math.min(height, rack.height - shownBottom + 1);
    const box = rackItemBox(rack.height, { bottom: shownBottom, height: shownHeight }, unitPx);
    slots.append(el("div", { class: `rack-ghost preview${problem ? " bad" : ""}`, "aria-hidden": "true",
      style: { top: `${Math.max(0, box.top)}px`, height: `${box.height}px` } }));
  }
  for (const input of [bottomInput, heightInput]) input.addEventListener("input", syncEditorFields);
  what.addEventListener("change", () => {
    if (selectedKey && draft.findItem(selectedKey)) syncEditorFields();
    else fillEditor(what.value);
  });
  rackSelect.addEventListener("change", () => {
    if (!(selectedKey && draft.findItem(selectedKey))) {
      const rack = draft.findRack(rackSelect.value);
      bottomInput.value = rack ? rackFreeBottom(rack, Number(heightInput.value) || 1) || 1 : 1;
    }
    pickedRack = rackSelect.value;
    renderElevations();
  });
  editor.addEventListener("submit", (event) => {
    event.preventDefault();
    const fields = { bottom: Number(bottomInput.value), height: Number(heightInput.value) };
    const found = selectedKey ? draft.findItem(selectedKey) : null;
    let result;
    if (found) {
      const changes = { rack: rackSelect.value, ...fields, label: labelInput.value, console: consoleBox.checked };
      if (what.value.startsWith("kind:")) changes.kind = what.value.slice(5);
      result = draft.move(found.item.key, changes);
    } else if (what.value.startsWith("server:")) {
      result = draft.place(rackSelect.value, { server: what.value.slice(7), console: consoleBox.checked, ...fields });
    } else {
      result = draft.place(rackSelect.value, { kind: what.value.slice(5), label: labelInput.value, ...fields });
    }
    if (result.error) { feedback(result.error, true); return; }
    selectedKey = null;
    bottomInput.value = "";
    renderElevations();
    fillEditor();
    feedback(`${found ? "Moved" : "Placed"} ${rackItemName(result.item)}. Save to keep it.`);
  });
  $("rack-item-remove").addEventListener("click", () => {
    if (!selectedKey) return;
    draft.remove(selectedKey);
    selectedKey = null;
    renderElevations(); fillEditor();
    feedback("Removed. Save to keep it.");
  });
  $("rack-item-clear").addEventListener("click", () => { selectedKey = null; renderElevations(); fillEditor(); });
  addRackButton.addEventListener("click", () => {
    const rack = draft?.addRack(`Rack ${(draft?.racks.length || 0) + 1}`, 42);
    if (!rack) { $("rack-save-status").textContent = `At most ${RACK_LIMITS.racks} racks.`; return; }
    pickedRack = rack.key;
    renderElevations(); fillEditor();
    elevations.querySelector(`.rack-elev[data-rack="${rack.key}"] .rack-name-input`)?.focus();
  });

  function renderProblems(problems) {
    const list = $("rack-problems");
    list.replaceChildren(...(draft ? problems : []).map((problem) => el("li", { text: problem.message })));
    if (!draft) return;
    const save = $("rack-save");
    save.disabled = problems.length > 0 || !draft.dirty();
    save.title = problems.length ? "Fix the problems listed first" : draft.dirty() ? "" : "Nothing has changed";
  }

  async function loadLayout() {
    try {
      const response = await fetch("/hub/api/racks", { credentials: "same-origin", cache: "no-store" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      view = await response.json();
    } catch (error) {
      view = null;
    }
    editButton.hidden = !view?.can_edit || !!draft;
    refreshLayout();
  }

  function setEditing(on) {
    draft = on ? createRackDraft(view) : null;
    selectedKey = null;
    rackView.classList.toggle("rack-editing", on);
    editor.hidden = !on;
    addRackButton.hidden = !on;
    editButton.hidden = on || !view?.can_edit;
    $("rack-save-status").textContent = "";
    if (on && !draft.racks.length) draft.addRack("Rack 1", 42);
    applyMode();
    if (on) { fillEditor(); elevations.querySelector(".rack-name-input")?.focus(); } else editButton.focus();
  }
  editButton.addEventListener("click", async () => {
    await loadLayout(); // start from the newest version
    if (view?.can_edit) setEditing(true);
  });
  $("rack-cancel").addEventListener("click", () => {
    if (draft?.dirty() && !confirm("Discard your rack changes?")) return;
    setEditing(false);
  });
  $("rack-save").addEventListener("click", async () => {
    if (!draft) return;
    const save = $("rack-save"), note = $("rack-save-status");
    save.disabled = true;
    note.textContent = "Saving…";
    try {
      const response = await fetch("/hub/api/racks", { method: "PUT", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft.payload(view?.version ?? 0)) });
      const reply = await response.json().catch(() => ({}));
      if (response.status === 409) {
        note.textContent = `${reply.error || "Someone else saved the layout."} Your edits are still here: Cancel, then Edit layout again to start from the saved version.`;
        return;
      }
      if (!response.ok) {
        note.textContent = reply.error || `Save failed (HTTP ${response.status}).`;
        if (Array.isArray(reply.problems)) $("rack-problems").replaceChildren(...reply.problems.map((text) => el("li", { text })));
        return;
      }
      view = reply;
      setEditing(false);
      refreshLayout();
      const notes = Array.isArray(reply.notes) && reply.notes.length ? ` Note: ${reply.notes.join("; ")}.` : "";
      $("rack-legend").textContent = `${rackLegendText(view)} · saved${notes}`;
    } catch (error) {
      note.textContent = `Save failed: ${error.message}`;
    } finally {
      if (draft) renderProblems(draft.problems());
    }
  });
  editor.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && selectedKey) { event.preventDefault(); selectedKey = null; renderElevations(); fillEditor(); }
  });
  window.addEventListener("beforeunload", (event) => { if (draft?.dirty()) event.preventDefault(); });

  // --- 3D, legend and the detail panel ------------------------------------------

  function layoutFor3d() {
    const racks = view?.racks?.length ? view.racks.map((rack) => ({ ...rack, key: rack.id })) : null;
    const layout = racks ? { fallback: false, racks } : rackFallbackLayout();
    for (const rack of layout.racks) {
      rack.items = rack.items.map((item) => {
        const info = item.server ? serverInfo(item.server) : null;
        return { ...item, name: info ? info.name : rackItemName(item), state: info?.state || null, power: info?.power || null,
          info: info?.infoNeeded || 0 };
      });
    }
    return layout;
  }
  // Tells the console (app.js) which machine the IP-KVM is cabled to, so it knows whether capture
  // video and its keyboard and mouse belong to the server it shows. machine is null with no layout
  // or none marked; loaded is false when the layout could not be read.
  function announceConsoleMachine() {
    const machine = view ? consoleMachineOf(view) : null;
    window.rackConsoleMachine = { machine, loaded: !!view };
    document.dispatchEvent(new CustomEvent("rack:console-machine", { detail: window.rackConsoleMachine }));
  }
  function renderEyebrow() {
    const counts = view ? rackCounts(view) : null;
    $("rack-eyebrow").textContent = currentMode() === "dashboard" ? "SYS://FLEET / DASHBOARD" :
      counts?.racks ? `SYS://FLEET / ${counts.racks} RACK${counts.racks === 1 ? "" : "S"}` : "SYS://FLEET / UNMAPPED";
  }
  function refreshLayout() {
    announceConsoleMachine();
    const counts = view ? rackCounts(view) : null;
    $("rack-legend").textContent = rackLegendText(view);
    $("rack-2d-count").textContent = counts ? `${counts.racks} RACK${counts.racks === 1 ? "" : "S"} · ${counts.placed} PLACED` : "OFFLINE";
    renderEyebrow();
    const layout = layoutFor3d();
    scene.rackLayout = layout;
    scene.dispatchEvent(new CustomEvent("rack:layout", { detail: layout }));
    $("rack-floor-label").textContent = layout.fallback ? "NO LAYOUT · CONNECTED SERVER ONLY" : `${layout.racks.length} RACK${layout.racks.length === 1 ? "" : "S"} · AISLE VIEW`;
    renderDetail();
    renderElevations();
  }

  function selectedItem() {
    for (const rack of view?.racks || []) {
      const item = rack.items.find((entry) => entry.server && entry.server === selected3d);
      if (item) return { rack, item };
    }
    return { rack: null, item: null };
  }
  function renderDetail() {
    const fallback = !view?.racks?.length;
    const { rack, item } = selectedItem();
    const info = item ? serverInfo(item.server) : null;
    $("rack-detail-kicker").textContent = rack ? rack.name.toUpperCase() : "RACK LAYOUT";
    $("rack-detail-name").textContent = item ? info.name : fallback ? "No rack layout" : "Pick a server";
    $("rack-detail-slot").textContent = item && rack ? `U${item.bottom}${item.height > 1 ? `–U${item.bottom + item.height - 1}` : ""} · ${item.height}U` : fallback ? "No rack layout" : "No server picked";
    $("rack-power").textContent = item ? `Power ${info.power || "unknown"}` : "Power —";
    $("rack-bmc").textContent = item ? `State ${info.state}` : "State —";
    const target = rackOpenTarget(item);
    $("rack-open").disabled = !target;
    $("rack-open-label").textContent = target?.label || "Open console";
    $("rack-info").hidden = !info?.infoNeeded;
    if (info?.infoNeeded) $("rack-info").href = `/servers.html#info-${encodeURIComponent(item.server)}`;
    $("rack-hint").textContent = item ? (info.attention.length ? info.attention.slice(0, 2).join("; ") : `${info.name} selected.`) +
      (info.infoNeeded ? ` · ⚠ ${rackInfoLabel(info.infoNeeded)}` : "") :
      fallback ? (view?.can_edit ? "No rack layout yet: switch to 2D and choose Edit layout to map servers to racks." :
        "No rack layout yet. The dashboard lists every server.") :
      "Click a server in the aisle, or use the 2D view.";
  }
  function select3d(server) {
    selected3d = server;
    renderDetail();
    renderRackAlerts();
    scene.dispatchEvent(new CustomEvent("rack:selected", { detail: { server } }));
  }
  scene.addEventListener("rack:select", (event) => { if (event.detail?.server) select3d(event.detail.server); });
  $("rack-open").addEventListener("click", () => openItem(selectedItem().item));

  document.addEventListener("console:status", (event) => {
    status = event.detail || {};
    // Redraw only when something the rack shows has changed.
    const signature = JSON.stringify([(status.fleet?.servers || []).map((s) => [s.name, s.state, s.power, (s.attention || []).length,
      s.info_needed?.open || 0]),
      typeof consolePower === "function" ? consolePower(status)?.state : null]);
    if (signature !== fleetSignature) {
      fleetSignature = signature;
      if (draft) { renderElevations(); } else refreshLayout();
    }

    renderRackAlerts();
  });

  function renderRackAlerts() {
    const entries = rackAlertEntries(status.fleet, selectedItem().item?.server);
    const alerts = JSON.stringify({ loaded: !!status.fleet, entries });
    if (alerts === alertSignature) return;
    alertSignature = alerts;
    const list = $("rack-alerts-list");
    const empty = $("rack-alerts-empty");
    list.replaceChildren();
    empty.hidden = entries.length > 0;
    empty.textContent = status.fleet ? "No servers need attention." : "Fleet status unavailable.";
    for (const entry of entries) {
      const link = el("a", { href: `/servers.html#server-${encodeURIComponent(entry.name)}` },
        el("span", { text: entry.name }), el("small", { text: entry.label + " ↗" }));
      list.append(el("li", { "data-tone": entry.tone }, link));
    }
  }

  // "/" opens the home page chosen in Settings; a #rack or #console link opens that view.
  if (!location.hash && prefs.get("landing") === "servers") { location.replace("/servers.html"); return; }
  show(rackHashView(location.hash).view === "console" || (!location.hash && prefs.get("landing") === "console") ? "console" : "rack");
  applyMode();
  loadLayout();
});
