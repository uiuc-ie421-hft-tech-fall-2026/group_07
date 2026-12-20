// The home page (docs/RACK.md): the dashboard (dashboard.js) by default, or the 3D rack room
// (rack_3d.js) when a rack layout is configured.
//
// The layout comes from the hub (GET /hub/api/racks): an optional floor grid {depth, width}
// plus racks with name, height in U, optional floor cell (row, col), and items (servers from
// bmc-targets.ini, legacy "@console", or other equipment), each occupying a U range
// (bottom..bottom+height-1). There is no 2D rack elevation view; admins configure the floor
// grid, rack count, rack heights, rack cells, and server U ranges right here when opening
// 3D rack or clicking Configure racks.
// The pure functions at the top are the layout validation and draft state; the DOM code
// below them only renders.

const RACK_CONSOLE_ID = "@console";
const RACK_KINDS = { switch: "Switch", pdu: "PDU", "patch-panel": "Patch panel", blank: "Blank panel", other: "Other" };
const RACK_LIMITS = { racks: 16, items: 240, min: 1, max: 60, minGrid: 1, maxGrid: 8, name: 48 };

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

function rackUnitScale(tallestU, availablePx) {
  return Math.max(10, Math.min(22, Math.floor(availablePx / Math.max(1, tallestU))));
}

function rackItemName(item) {
  if (item.server === RACK_CONSOLE_ID) return "IP-KVM console";
  if (item.server) return item.server;
  return item.label || RACK_KINDS[item.kind] || "Equipment";
}

function rackRangeText(item) {
  const end = item.bottom + item.height - 1;
  return item.height > 1 ? `U${item.bottom}–U${end} (${item.height}U)` : `U${item.bottom} (1U)`;
}

function rackInfoLabel(open) {
  return `info needed: ${open} question${open === 1 ? "" : "s"} (Servers page)`;
}

function rackWholeNumber(value) {
  return typeof value === "number" && Number.isInteger(value) ? value : null;
}

function rackDefaultGrid(racks) {
  const list = Array.isArray(racks) ? racks : [];
  if (!list.length) return { depth: 1, width: 1 };
  const maxRow = list.reduce((m, r) => Math.max(m, rackWholeNumber(r?.row) || 0), 0);
  const maxCol = list.reduce((m, r) => Math.max(m, rackWholeNumber(r?.col) || 0), 0);
  if (maxRow > 0 || maxCol > 0) {
    return {
      depth: Math.min(RACK_LIMITS.maxGrid, Math.max(1, maxRow || 1)),
      width: Math.min(RACK_LIMITS.maxGrid, Math.max(1, maxCol || 1)),
    };
  }
  const width = Math.min(2, list.length);
  return { depth: Math.min(RACK_LIMITS.maxGrid, Math.max(1, Math.ceil(list.length / width))), width };
}

function rackGridProblems(grid, racks) {
  const problems = [];
  if (grid === null || grid === undefined) return problems;
  const depth = rackWholeNumber(grid?.depth);
  const width = rackWholeNumber(grid?.width);
  if (depth === null || depth < RACK_LIMITS.minGrid || depth > RACK_LIMITS.maxGrid) {
    problems.push({ message: `Grid depth must be ${RACK_LIMITS.minGrid}–${RACK_LIMITS.maxGrid}.` });
  }
  if (width === null || width < RACK_LIMITS.minGrid || width > RACK_LIMITS.maxGrid) {
    problems.push({ message: `Grid width must be ${RACK_LIMITS.minGrid}–${RACK_LIMITS.maxGrid}.` });
  }
  if (problems.length) return problems;
  if (racks.length > depth * width) {
    problems.push({ message: `Grid ${depth}×${width} cannot hold ${racks.length} racks.` });
  }
  const cells = new Map();
  for (const rack of racks) {
    const where = String(rack.name || "").trim() || "Unnamed rack";
    if (rack.row === undefined && rack.col === undefined) continue;
    if (rack.row === null && rack.col === null) continue;
    const row = rackWholeNumber(rack.row);
    const col = rackWholeNumber(rack.col);
    if (row === null || col === null) {
      problems.push({ rack: rack.key, message: `${where}: specify both row and column.` });
    } else if (row < 1 || row > depth || col < 1 || col > width) {
      problems.push({ rack: rack.key, message: `${where}: cell (${row}, ${col}) is outside grid ${depth}×${width}.` });
    } else {
      const id = `${row},${col}`;
      if (cells.has(id)) {
        problems.push({ rack: rack.key, message: `${where}: cell (${row}, ${col}) is already used by ${cells.get(id)}.` });
      } else {
        cells.set(id, where);
      }
    }
  }
  return problems;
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
  if (layout?.grid !== undefined && layout?.grid !== null) {
    problems.push(...rackGridProblems(layout.grid, racks));
  }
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

function rackMachines(servers) {
  return (servers || []).filter((server) => server !== RACK_CONSOLE_ID);
}

function rackUnplaced(servers, layout) {
  const placed = new Set(rackPlacedServers(layout));
  return rackMachines(servers).filter((server) => !placed.has(server));
}

function rackMissing(servers, layout) {
  const known = new Set(servers || []);
  return rackMachines(rackPlacedServers(layout)).filter((server) => !known.has(server));
}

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

// 3D rack requires explicit configuration: never invent placeholder racks.
function rackFallbackLayout() {
  return { configured: false, fallback: true, grid: null, racks: [] };
}

// Only "dashboard" (default) and "3d" exist; legacy "2d" and unknown values open Dashboard.
function rackHomeMode(rackView, perfMode) {
  if (rackView === "3d") return perfMode ? "dashboard" : "3d";
  return "dashboard";
}

function rackOpenTarget(item) {
  if (!item?.server) return null;
  if (item.server === RACK_CONSOLE_ID || item.console) {
    const server = item.server === RACK_CONSOLE_ID ? null : item.server;
    return { kind: "console", server, href: rackConsoleHash(server), label: "Open console" };
  }
  return { kind: "servers", href: `/servers.html#server-${encodeURIComponent(item.server)}`, label: "Open server details" };
}

const RACK_SERVER_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
function rackConsoleHash(server) {
  return server && RACK_SERVER_NAME.test(server) ? `#console=${encodeURIComponent(server)}` : "#console";
}

function rackHashView(hash) {
  const match = /^#console(?:=(.*))?$/.exec(hash || "");
  if (!match) return { view: "rack", server: null };
  let server = null;
  try { server = match[1] ? decodeURIComponent(match[1]) : null; } catch { server = null; }
  return { view: "console", server: server && RACK_SERVER_NAME.test(server) ? server : null };
}

// --- the editor's draft ------------------------------------------------------------

function firstFreeRackCell(grid, taken) {
  for (let row = 1; row <= grid.depth; row++) {
    for (let col = 1; col <= grid.width; col++) {
      if (!taken.has(`${row},${col}`)) return { row, col };
    }
  }
  return null;
}

function placeAutomaticRacks(view) {
  const racks = view?.racks || [];
  const grid = rackWholeNumber(view?.grid?.depth) && rackWholeNumber(view?.grid?.width)
    ? { depth: view.grid.depth, width: view.grid.width }
    : rackDefaultGrid(racks);
  const explicit = (rack) => rackWholeNumber(rack.row) !== null && rackWholeNumber(rack.col) !== null;
  // Reserve every configured cell before assigning the automatic racks in list order.
  const taken = new Set(racks.filter(explicit).map((rack) => `${rack.row},${rack.col}`));
  return {
    grid,
    racks: racks.map((rack) => {
      if (explicit(rack)) return rack;
      const cell = firstFreeRackCell(grid, taken);
      if (!cell) return rack;
      taken.add(`${cell.row},${cell.col}`);
      return { ...rack, ...cell };
    }),
  };
}

function createRackDraft(view) {
  let counter = 0;
  const key = (prefix) => `${prefix}${++counter}`;
  const placement = placeAutomaticRacks(view);
  const { grid } = placement;
  const racks = placement.racks.map((rack) => {
    return {
      key: key("r"),
      id: rack.id || null,
      name: rack.name || "",
      height: rack.height,
      row: rackWholeNumber(rack.row),
      col: rackWholeNumber(rack.col),
      items: (rack.items || []).map((item) => ({ ...item, key: key("i") })),
    };
  });
  function strip() {
    return {
      grid: { depth: grid.depth, width: grid.width },
      racks: racks.map((rack) => {
        const out = {
          name: String(rack.name || "").trim(),
          height: rack.height,
          row: rack.row,
          col: rack.col,
          items: rack.items.map(({ key: _key, ...item }) => item).sort((a, b) => a.bottom - b.bottom),
        };
        if (rack.id) out.id = rack.id;
        return out;
      }),
    };
  }
  const original = JSON.stringify(strip());
  const findRack = (rackKey) => racks.find((rack) => rack.key === rackKey) || null;
  function findItem(itemKey) {
    for (const rack of racks) {
      const item = rack.items.find((entry) => entry.key === itemKey);
      if (item) return { rack, item };
    }
    return null;
  }
  function nextFreeCell() {
    return firstFreeRackCell(grid, new Set(racks.map((rack) => `${rack.row},${rack.col}`)));
  }
  const sort = (rack) => rack.items.sort((a, b) => a.bottom - b.bottom);
  return {
    grid,
    racks,
    findRack, findItem, nextFreeCell,
    setGrid(depth, width) {
      grid.depth = depth;
      grid.width = width;
      return grid;
    },
    addRack(name, height = 42, row = undefined, col = undefined) {
      if (racks.length >= RACK_LIMITS.racks) return null;
      let cell = row !== undefined && col !== undefined ? { row, col } : nextFreeCell();
      if (!cell) {
        if (grid.depth < RACK_LIMITS.maxGrid) {
          grid.depth += 1;
          cell = nextFreeCell();
        } else if (grid.width < RACK_LIMITS.maxGrid) {
          grid.width += 1;
          cell = nextFreeCell();
        } else {
          return null;
        }
      }
      const rack = {
        key: key("r"),
        id: null,
        name: name || `Rack ${racks.length + 1}`,
        height,
        row: cell.row,
        col: cell.col,
        items: [],
      };
      racks.push(rack);
      return rack;
    },
    updateRack(rackKey, changes) {
      const rack = findRack(rackKey);
      if (!rack) return null;
      if ("name" in changes) rack.name = String(changes.name ?? "");
      if ("height" in changes) rack.height = changes.height;
      if ("row" in changes) rack.row = changes.row;
      if ("col" in changes) rack.col = changes.col;
      return rack;
    },
    removeRack(rackKey) {
      const index = racks.findIndex((rack) => rack.key === rackKey);
      if (index < 0) return false;
      racks.splice(index, 1);
      return true;
    },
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
    problems: () => rackProblems({ grid, racks }),
    dirty: () => JSON.stringify(strip()) !== original,
    payload: (version) => ({ version, ...strip() }),
  };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { rackAlertEntries, rackItemBox, rackUnitAt, rackUnitScale, rackRangeProblem, rackFreeBottom,
    rackProblems, rackGridProblems, rackDefaultGrid, rackUnplaced, rackMissing, rackCounts, rackLegendText,
    rackFallbackLayout, rackOpenTarget, rackConsoleMachine, rackConsoleHash, rackHashView, rackHomeMode,
    createRackDraft, rackItemName, rackRangeText, rackInfoLabel, RACK_CONSOLE_ID };
}

// --- the page -------------------------------------------------------------------

if (typeof document !== "undefined" && typeof document.getElementById === "function") document.addEventListener("DOMContentLoaded", () => {
  const $ = (id) => document.getElementById(id);
  const consoleMachineOf = rackConsoleMachine;
  const rackView = $("rack-view");
  const consoleView = $("console-view");
  const back = $("rack-back");
  if (!rackView || !consoleView || !back) return;
  const scene = document.querySelector(".rack-scene");
  const mode3d = $("rack-mode-3d"), modeDash = $("rack-mode-dash"), dashboard = $("dashboard");
  const configPanel = $("rack-config"), configBody = $("rack-config-body");
  const gridDepthInput = $("rack-grid-depth"), gridWidthInput = $("rack-grid-width");
  const gridSummary = $("rack-grid-summary"), gridPreview = $("rack-grid-preview");
  const rackList = $("rack-list");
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

  let view = null;
  let status = {};
  let fleetSignature = "";
  let draft = null;
  let selectedKey = null;
  let pickedRack = null;
  let selected3d = null;
  let alertSignature = null;

  function show(which) {
    const inConsole = which === "console";
    rackView.hidden = inConsole;
    consoleView.hidden = !inConsole;
    back.hidden = !inConsole;
    document.body.classList.toggle("rack-mode", !inConsole);
    document.dispatchEvent(new CustomEvent("rack:view", { detail: { view: which } }));
    if (inConsole) $("capture-area")?.focus?.();
    else applyMode();
  }
  function openConsole(server) { location.hash = rackConsoleHash(server).slice(1); show("console"); }
  function openItem(item) {
    const target = rackOpenTarget(item);
    if (!target) return;
    if (target.kind === "console") openConsole(target.server); else location.href = target.href;
  }

  function hasConfiguredRacks() {
    return Array.isArray(view?.racks) && view.racks.length > 0;
  }
  function currentMode() {
    return draft ? "3d" : rackHomeMode(prefs.get("rackView"), !!prefs.get("perfMode"));
  }
  function applyMode() {
    const mode = currentMode();
    const configured = hasConfiguredRacks();
    const showConfig = mode === "3d" && (!!draft || !configured);
    const flat = mode !== "3d" || showConfig;
    scene.classList.toggle("two-d", flat);
    rackView.classList.toggle("two-d", flat);
    rackView.classList.toggle("dash-mode", mode === "dashboard");
    if (dashboard) dashboard.hidden = mode !== "dashboard";
    if (configPanel) configPanel.hidden = !showConfig;
    if (configBody) configBody.hidden = !draft;
    if (modeDash) {
      modeDash.setAttribute("aria-pressed", String(mode === "dashboard"));
      modeDash.disabled = !!draft;
    }
    mode3d.setAttribute("aria-pressed", String(mode === "3d"));
    mode3d.disabled = !!prefs.get("perfMode") || !!draft;
    mode3d.title = prefs.get("perfMode") ? "Performance mode turns the 3D view off (Settings)" : "";
    editButton.hidden = mode !== "3d" || !view?.can_edit || !!draft;
    scene.dispatchEvent(new CustomEvent("rack:mode", { detail: { mode: showConfig ? "config" : mode } }));
    document.dispatchEvent(new CustomEvent("rack:home-mode", { detail: { mode } }));
    renderEyebrow();
    if (showConfig) renderConfig();
    else if (mode === "3d" && configured) load3d();
  }

  let loading3d = null;
  function load3d() {
    if (loading3d || prefs.get("perfMode") || !hasConfiguredRacks()) return;
    const load = typeof window.kvmLoadRack3d === "function" ? () => window.kvmLoadRack3d() : () => import("./rack_3d.js?v=grid1");
    loading3d = Promise.resolve().then(load).then((module) => module?.init?.()).catch((error) => {
      loading3d = null;
      console.warn("3D rack could not be loaded", error);
      scene.dispatchEvent(new CustomEvent("rack:no-webgl"));
    });
  }
  mode3d.addEventListener("click", () => { if (draft) return; prefs.set("rackView", "3d"); applyMode(); });
  modeDash?.addEventListener("click", () => { if (draft) return; prefs.set("rackView", "dashboard"); applyMode(); });
  document.addEventListener("kvm-ui-prefs", (event) => {
    const changed = event.detail?.changed || [];
    if (changed.includes("rackView") || changed.includes("perfMode")) applyMode();
    if (changed.includes("showUnplaced")) renderSide();
  });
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

  // --- 3D rack configuration panel ----------------------------------------------

  function renderGridPreview(problems) {
    if (!draft || !gridPreview) return;
    const depth = rackWholeNumber(draft.grid.depth) && draft.grid.depth >= 1 ? Math.min(RACK_LIMITS.maxGrid, draft.grid.depth) : 1;
    const width = rackWholeNumber(draft.grid.width) && draft.grid.width >= 1 ? Math.min(RACK_LIMITS.maxGrid, draft.grid.width) : 1;
    if (gridDepthInput) gridDepthInput.value = String(draft.grid.depth);
    if (gridWidthInput) gridWidthInput.value = String(draft.grid.width);
    if (gridSummary) gridSummary.textContent = `${draft.grid.depth} × ${draft.grid.width} floor grid (${depth * width} slots, ${draft.racks.length} used)`;
    gridPreview.style.gridTemplateColumns = `repeat(${width}, minmax(86px, 1fr))`;
    const byCell = new Map();
    for (const rack of draft.racks) {
      const id = `${rack.row},${rack.col}`;
      const list = byCell.get(id) || [];
      list.push(rack);
      byCell.set(id, list);
    }
    const cells = [];
    for (let r = 1; r <= depth; r++) {
      for (let c = 1; c <= width; c++) {
        const occupants = byCell.get(`${r},${c}`) || [];
        const clash = occupants.length > 1;
        if (occupants.length) {
          const rack = occupants[0];
          const btn = el("button", {
            type: "button",
            class: `rack-grid-cell filled${rack.key === pickedRack ? " picked" : ""}${clash ? " bad" : ""}`,
            title: clash ? `Overlap at row ${r}, col ${c}` : `${rack.name || "Unnamed"} · ${rack.height}U · row ${r}, col ${c}`,
            text: clash ? `${occupants.length} racks (${r},${c})` : `${rack.name || "Unnamed"}\n${rack.height}U`,
          });
          btn.addEventListener("click", () => { pickedRack = rack.key; rackSelect.value = rack.key; renderConfig(); });
          cells.push(btn);
        } else {
          cells.push(el("div", { class: "rack-grid-cell", text: `R${r}C${c}` }));
        }
      }
    }
    gridPreview.replaceChildren(...cells);
    if (problems) renderProblems(problems);
  }

  function renderRackCards(badItems, badRacks) {
    if (!draft || !rackList) return;
    const cards = draft.racks.map((rack, index) => {
      const name = el("input", { class: "rack-name-input", value: rack.name, maxLength: RACK_LIMITS.name, "aria-label": `Name of rack ${index + 1}` });
      name.addEventListener("input", () => {
        draft.updateRack(rack.key, { name: name.value });
        renderGridPreview(draft.problems());
        refreshRackSelects();
      });
      const size = el("input", { class: "rack-height-input", type: "number", min: 1, max: 60, step: 1, value: rack.height,
        "aria-label": `Height of ${rack.name || "rack " + (index + 1)} in U` });
      size.setAttribute("list", "rack-heights");
      size.addEventListener("change", () => { draft.updateRack(rack.key, { height: Number(size.value) }); renderConfig(); });
      const rowInput = el("input", { class: "rack-cell-input", type: "number", min: 1, max: RACK_LIMITS.maxGrid, step: 1, value: rack.row,
        "aria-label": `Grid row of ${rack.name || "rack " + (index + 1)}` });
      rowInput.addEventListener("change", () => { draft.updateRack(rack.key, { row: Number(rowInput.value) }); renderConfig(); });
      const colInput = el("input", { class: "rack-cell-input", type: "number", min: 1, max: RACK_LIMITS.maxGrid, step: 1, value: rack.col,
        "aria-label": `Grid column of ${rack.name || "rack " + (index + 1)}` });
      colInput.addEventListener("change", () => { draft.updateRack(rack.key, { col: Number(colInput.value) }); renderConfig(); });
      const remove = el("button", { type: "button", class: "rack-delete", text: "Delete", "aria-label": `Delete ${rack.name || "this rack"}` });
      remove.addEventListener("click", () => {
        if (rack.items.length && !confirm(`Delete ${rack.name || "this rack"}? Its ${rack.items.length} item(s) become unplaced (until you save).`)) return;
        draft.removeRack(rack.key);
        if (selectedKey && !draft.findItem(selectedKey)) selectedKey = null;
        renderConfig(); fillEditor();
      });
      const head = el("div", { class: "rack-cfg-head" },
        name,
        el("label", { class: "rack-height-label" }, el("span", { text: "U" }), size),
        el("label", { class: "rack-height-label" }, el("span", { text: "Row" }), rowInput),
        el("label", { class: "rack-height-label" }, el("span", { text: "Col" }), colInput),
        remove,
      );
      const items = el("ul", { class: "rack-cfg-items" },
        ...rack.items.map((item) => {
          const btn = el("button", {
            type: "button",
            class: `rack-cfg-item${item.key === selectedKey ? " selected" : ""}${badItems.has(item.key) ? " bad" : ""}`,
            "aria-label": `Edit ${rackItemName(item)}, ${rackRangeText(item)}`,
          },
          el("span", { text: `${rackItemName(item)}${item.console ? " · KVM" : ""}` }),
          el("small", { text: rackRangeText(item) }));
          btn.addEventListener("click", () => { selectedKey = item.key; pickedRack = rack.key; renderConfig(); fillEditor(); bottomInput.focus(); });
          return el("li", {}, btn);
        }));
      return el("section", { class: `rack-cfg-card${rack.key === pickedRack ? " picked" : ""}${badRacks.has(rack.key) ? " bad" : ""}`,
        "data-rack": rack.key, "aria-label": `${rack.name || "Unnamed rack"}, ${rack.height}U` },
      head,
      rack.items.length ? items : el("p", { class: "rack-cfg-empty", text: "No servers placed in this rack yet." }));
    });
    rackList.replaceChildren(...cards);
  }

  function renderConfig() {
    if (!configPanel || configPanel.hidden || rackView.hidden) return;
    const empty = $("rack-empty");
    if (!draft) {
      empty.hidden = false;
      empty.textContent = !view ? "The rack layout could not be loaded from the hub." :
        view.can_edit ? "3D rack requires configuration. Click Configure racks to set the floor grid (depth × width), number of racks, rack heights, and each server's U range." :
        "3D rack has not been configured yet. An admin can set the floor grid, racks, and server U ranges; the Dashboard shows every server meanwhile.";
      return;
    }
    const problems = draft.problems();
    const badItems = new Set(problems.map((problem) => problem.item).filter(Boolean));
    const badRacks = new Set(problems.filter((problem) => problem.rack && !problem.item).map((problem) => problem.rack));
    if (!draft.racks.some((rack) => rack.key === pickedRack)) pickedRack = draft.racks[0]?.key || null;
    empty.hidden = draft.racks.length > 0;
    empty.textContent = "No racks yet: click + Add rack to begin.";
    renderGridPreview(problems);
    renderRackCards(badItems, badRacks);
    renderSide();
    renderProblems(problems);
    syncEditorFields();
  }

  gridDepthInput?.addEventListener("change", () => {
    if (!draft) return;
    draft.setGrid(Number(gridDepthInput.value), draft.grid.width);
    renderConfig();
  });
  gridWidthInput?.addEventListener("change", () => {
    if (!draft) return;
    draft.setGrid(draft.grid.depth, Number(gridWidthInput.value));
    renderConfig();
  });

  // --- unplaced and missing lists -----------------------------------------------

  function renderSide() {
    if (!draft) return;
    const servers = view?.servers || [];
    const unplaced = rackUnplaced(servers, draft);
    const missing = rackMissing(servers, draft);
    $("rack-unplaced-box").hidden = false;
    $("rack-unplaced-count").textContent = String(unplaced.length);
    $("rack-unplaced").replaceChildren(...unplaced.map((server) => {
      const info = serverInfo(server);
      const chip = el("button", { type: "button", class: "rack-chip", "data-state": info.state,
        title: "Click to place in a rack", "aria-label": `Place ${info.name}` },
        el("i", { class: "rack-led", "aria-hidden": "true" }), el("span", { text: info.name }));
      chip.addEventListener("click", () => { selectedKey = null; fillEditor(`server:${server}`); bottomInput.focus(); });
      return el("li", {}, chip);
    }));
    $("rack-unplaced-hint").textContent = unplaced.length ? "Click a server to fill the form below and set its rack and U range." : "Every server is placed.";
    $("rack-missing-box").hidden = !missing.length;
    $("rack-missing").replaceChildren(...missing.map((server) => el("li", { text: server })));
    $("rack-side").hidden = false;
  }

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
    rackSelect.replaceChildren(...draft.racks.map((rack) => el("option", { value: rack.key, text: `${rack.name || "Unnamed rack"} (${rack.height}U)` })));
    if (draft.findRack(current)) rackSelect.value = current;
    else if (draft.findRack(pickedRack)) rackSelect.value = pickedRack;
  }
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
    if (!rack) { feedback(draft.racks.length ? "Pick a rack." : "Add a rack first.", true); return; }
    const bottom = Number(bottomInput.value), height = Number(heightInput.value);
    const problem = rackRangeProblem(rack, bottom, height, found?.item.key);
    feedback(problem || `Occupies ${rack.name || "the rack"} at ${rackRangeText({ bottom, height })}.`, !!problem);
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
    renderConfig();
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
    renderConfig();
    fillEditor();
    feedback(`${found ? "Moved" : "Placed"} ${rackItemName(result.item)} (${rackRangeText(result.item)}). Save to keep it.`);
  });
  $("rack-item-remove").addEventListener("click", () => {
    if (!selectedKey) return;
    draft.remove(selectedKey);
    selectedKey = null;
    renderConfig(); fillEditor();
    feedback("Removed. Save to keep it.");
  });
  $("rack-item-clear").addEventListener("click", () => { selectedKey = null; renderConfig(); fillEditor(); });
  addRackButton.addEventListener("click", () => {
    const rack = draft?.addRack(`Rack ${(draft?.racks.length || 0) + 1}`, 42);
    if (!rack) { $("rack-save-status").textContent = `At most ${RACK_LIMITS.racks} racks (or grid is full at ${RACK_LIMITS.maxGrid}×${RACK_LIMITS.maxGrid}).`; return; }
    pickedRack = rack.key;
    renderConfig(); fillEditor();
    rackList.querySelector(`.rack-cfg-card[data-rack="${rack.key}"] .rack-name-input`)?.focus();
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
    refreshLayout();
    applyMode();
  }

  function setEditing(on) {
    draft = on ? createRackDraft(view) : null;
    selectedKey = null;
    rackView.classList.toggle("rack-editing", on);
    editor.hidden = !on;
    addRackButton.hidden = !on;
    $("rack-save-status").textContent = "";
    if (on && !draft.racks.length) draft.addRack("Rack 1", 42);
    applyMode();
    if (on) { fillEditor(); rackList?.querySelector(".rack-name-input")?.focus(); } else editButton.focus();
  }
  editButton.addEventListener("click", async () => {
    await loadLayout();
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
        note.textContent = `${reply.error || "Someone else saved the layout."} Your edits are still here: Cancel, then Configure racks again to start from the saved version.`;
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
    if (event.key === "Escape" && selectedKey) { event.preventDefault(); selectedKey = null; renderConfig(); fillEditor(); }
  });
  window.addEventListener("beforeunload", (event) => { if (draft?.dirty()) event.preventDefault(); });

  // --- 3D, legend and the detail panel ------------------------------------------

  function layoutFor3d() {
    if (!hasConfiguredRacks()) return rackFallbackLayout();
    const placement = placeAutomaticRacks(view);
    const racks = placement.racks.map((rack) => ({
      ...rack,
      key: rack.id,
      items: (rack.items || []).map((item) => {
        const info = item.server ? serverInfo(item.server) : null;
        return { ...item, name: info ? info.name : rackItemName(item), state: info?.state || null, power: info?.power || null,
          info: info?.infoNeeded || 0 };
      }),
    }));
    return { configured: true, fallback: false, grid: placement.grid, racks };
  }
  function announceConsoleMachine() {
    const machine = view ? consoleMachineOf(view) : null;
    window.rackConsoleMachine = { machine, loaded: !!view };
    document.dispatchEvent(new CustomEvent("rack:console-machine", { detail: window.rackConsoleMachine }));
  }
  function renderEyebrow() {
    const counts = view ? rackCounts(view) : null;
    $("rack-eyebrow").textContent = currentMode() === "dashboard" ? "SYS://FLEET / DASHBOARD" :
      counts?.racks ? `SYS://FLEET / ${counts.racks} RACK${counts.racks === 1 ? "" : "S"}` : "SYS://FLEET / UNCONFIGURED";
  }
  function refreshLayout() {
    announceConsoleMachine();
    const counts = view ? rackCounts(view) : null;
    $("rack-legend").textContent = rackLegendText(view);
    if ($("rack-config-count")) {
      $("rack-config-count").textContent = counts ? `${counts.racks} RACK${counts.racks === 1 ? "" : "S"} · ${counts.placed} PLACED` : "OFFLINE";
    }
    renderEyebrow();
    const layout = layoutFor3d();
    scene.rackLayout = layout;
    scene.dispatchEvent(new CustomEvent("rack:layout", { detail: layout }));
    $("rack-floor-label").textContent = !layout.configured ? "CONFIGURATION REQUIRED" :
      `${layout.grid.depth}×${layout.grid.width} GRID · ${layout.racks.length} RACK${layout.racks.length === 1 ? "" : "S"}`;
    renderDetail();
    renderConfig();
  }

  function selectedItem() {
    for (const rack of view?.racks || []) {
      const item = rack.items.find((entry) => entry.server && entry.server === selected3d);
      if (item) return { rack, item };
    }
    return { rack: null, item: null };
  }
  function renderDetail() {
    const fallback = !hasConfiguredRacks();
    const { rack, item } = selectedItem();
    const info = item ? serverInfo(item.server) : null;
    $("rack-detail-kicker").textContent = rack ? rack.name.toUpperCase() : "RACK LAYOUT";
    $("rack-detail-name").textContent = item ? info.name : fallback ? "Not configured" : "Pick a server";
    $("rack-detail-slot").textContent = item && rack ? rackRangeText(item) : fallback ? "No rack layout" : "No server picked";
    $("rack-power").textContent = item ? `Power ${info.power || "unknown"}` : "Power —";
    $("rack-bmc").textContent = item ? `State ${info.state}` : "State —";
    const target = rackOpenTarget(item);
    $("rack-open").disabled = !target;
    $("rack-open-label").textContent = target?.label || "Open console";
    $("rack-info").hidden = !info?.infoNeeded;
    if (info?.infoNeeded) $("rack-info").href = `/servers.html#info-${encodeURIComponent(item.server)}`;
    $("rack-hint").textContent = item ? (info.attention.length ? info.attention.slice(0, 2).join("; ") : `${info.name} selected.`) +
      (info.infoNeeded ? ` · ⚠ ${rackInfoLabel(info.infoNeeded)}` : "") :
      fallback ? (view?.can_edit ? "Click Configure racks to set up the 3D layout." :
        "3D rack has not been configured yet. Use Dashboard to view servers.") :
      "Click a server in the 3D room to inspect or open it.";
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
    const signature = JSON.stringify([(status.fleet?.servers || []).map((s) => [s.name, s.state, s.power, (s.attention || []).length,
      s.info_needed?.open || 0]),
      typeof consolePower === "function" ? consolePower(status)?.state : null]);
    if (signature !== fleetSignature) {
      fleetSignature = signature;
      if (draft) { renderConfig(); } else refreshLayout();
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

  if (!location.hash && prefs.get("landing") === "servers") { location.replace("/servers.html"); return; }
  show(rackHashView(location.hash).view === "console" || (!location.hash && prefs.get("landing") === "console") ? "console" : "rack");
  applyMode();
  loadLayout();
});
