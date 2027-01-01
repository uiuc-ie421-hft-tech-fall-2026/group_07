const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

test("rack shortcuts include only servers needing attention", () => {
  const source = fs.readFileSync(path.join(__dirname, "../web/rack.js"), "utf8");
  const context = vm.createContext({ document: { addEventListener() {} } });
  vm.runInContext(source, context);
  const fleet = {servers: [{name: "x9", state: "attention"}, {name: "x10", state: "unreachable"}]};
  assert.deepEqual(Array.from(context.rackAlertEntries(fleet, "x10"), row => row.name), ["x10", "x9"]);
  assert.equal(fleet.servers[0].name, "x9");
  const entries = context.rackAlertEntries({ servers: [
    { name: "healthy", state: "ok" },
    { name: "x9-lab", state: "attention", attention: ["VBAT warning"] },
    { name: "offline", state: "unreachable" },
    { name: "critical", state: "attention", attention: ["Fan fault"] },
  ] });
  assert.deepEqual(Array.from(entries, ({ name, tone, label }) => ({ name, tone, label })), [
    { name: "x9-lab", tone: "warn", label: "Warning" },
    { name: "offline", tone: "fault", label: "Unreachable" },
    { name: "critical", tone: "fault", label: "Error" },
  ]);
});

const rack = require("../web/rack.js");
const roundtripFixture = JSON.parse(fs.readFileSync(path.join(__dirname, "fixtures/rack_layout_roundtrip.json"), "utf8"));
const clone = (value) => JSON.parse(JSON.stringify(value));

function rack3dTestModule() {
  const source = fs.readFileSync(path.join(__dirname, "../web/rack_3d.js"), "utf8");
  const context = vm.createContext({ console: { warn() {} } });
  vm.runInContext(source.replace("export function init()", "function init()"), context, { filename: "web/rack_3d.js" });
  return { context, source };
}

// A WebGL-less 3D aisle. It is not a rendering test: the fake three.js records the meshes and
// controls which one a ray hits, so the test can exercise the aisle's real build/click wiring.
function rack3dHarness() {
  const events = [];
  const frames = [];

  class Vector3 {
    constructor(x = 0, y = 0, z = 0) { this.x = x; this.y = y; this.z = z; }
    set(x, y, z) { this.x = x; this.y = y; this.z = z; return this; }
  }
  class Vector2 {
    constructor(x = 0, y = 0) { this.x = x; this.y = y; }
    set(x, y) { this.x = x; this.y = y; return this; }
  }
  class Object3D {
    constructor(type = "Object3D") {
      this.type = type;
      this.children = [];
      this.position = new Vector3();
      this.scale = new Vector3(1, 1, 1);
      this.userData = {};
    }
    add(...children) { this.children.push(...children); }
    clear() { this.children = []; }
    traverse(callback) {
      callback(this);
      for (const child of [...this.children]) child.traverse(callback);
    }
    getWorldPosition(target) { return target.set(this.position.x, this.position.y, this.position.z); }
  }
  class Group extends Object3D { constructor() { super("Group"); } }
  class Scene extends Group { constructor() { super("Scene"); } }
  class Mesh extends Object3D {
    static instances = [];
    constructor(geometry, material) {
      super("Mesh");
      this.geometry = geometry;
      this.material = material;
      Mesh.instances.push(this);
    }
  }
  class Geometry { dispose() { this.disposed = true; } }
  class Material {
    constructor(values = {}) { Object.assign(this, values); }
    dispose() { this.disposed = true; }
  }
  class CanvasTexture {
    constructor(canvas) { this.image = canvas; }
    dispose() { this.disposed = true; }
  }
  class PointLight extends Object3D {
    constructor(color, intensity) {
      super("PointLight");
      this.color = color;
      this.intensity = intensity;
    }
  }
  class HemisphereLight extends Object3D { constructor() { super("HemisphereLight"); } }
  class PerspectiveCamera extends Object3D {
    constructor() { super("PerspectiveCamera"); this.aspect = 1; }
    lookAt() {}
    updateProjectionMatrix() {}
  }
  class GridHelper extends Object3D {
    constructor() {
      super("GridHelper");
      this.geometry = new Geometry();
      this.material = new Material();
    }
  }
  class Raycaster {
    static hit = null;
    static hits = null;
    setFromCamera(mouse, camera) { this.mouse = mouse; this.camera = camera; }
    intersectObjects(objects, recursive = false) {
      const candidates = [];
      const visit = (object) => {
        candidates.push(object);
        if (recursive) for (const child of object.children || []) visit(child);
      };
      for (const object of objects) visit(object);
      const hits = Raycaster.hits || (Raycaster.hit ? [Raycaster.hit] : []);
      return hits.filter((object) => candidates.includes(object)).map((object) => ({ object }));
    }
  }

  function canvasElement() {
    const listeners = new Map();
    return {
      listeners,
      style: {},
      width: 0,
      height: 0,
      clientWidth: 800,
      clientHeight: 600,
      addEventListener(type, callback) { listeners.set(type, [...(listeners.get(type) || []), callback]); },
      fire(type, properties = {}) {
        const event = { type, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, ...properties };
        for (const callback of listeners.get(type) || []) callback(event);
        return event;
      },
      setPointerCapture(pointerId) { this.pointerId = pointerId; },
      getBoundingClientRect() { return { left: 0, top: 0, width: 800, height: 600 }; },
      setAttribute(name, value) { (this.attributes ||= {})[name] = String(value); },
      getContext() {
        return {
          fillRect() {}, strokeRect() {}, beginPath() {}, arc() {}, fill() {}, fillText() {},
          fillStyle: "", strokeStyle: "", lineWidth: 1, font: "", textBaseline: "", textAlign: "",
        };
      },
    };
  }

  class WebGLRenderer {
    static instances = [];
    constructor() {
      this.domElement = canvasElement();
      this.capabilities = { getMaxAnisotropy: () => 4 };
      this.pixelRatio = 1;
      WebGLRenderer.instances.push(this);
    }
    setPixelRatio(value) { this.pixelRatio = value; }
    getPixelRatio() { return this.pixelRatio; }
    setSize(width, height) { this.width = width; this.height = height; }
    render() { this.rendered = (this.rendered || 0) + 1; }
  }

  const THREE = {
    Vector2, Vector3, Group, Scene, Mesh, Raycaster, PerspectiveCamera, GridHelper, PointLight, HemisphereLight,
    WebGLRenderer, CanvasTexture,
    BoxGeometry: Geometry, PlaneGeometry: Geometry,
    MeshStandardMaterial: Material, MeshBasicMaterial: Material,
    Color: class { constructor(value) { this.value = value; } },
    Fog: class { constructor(...values) { this.values = values; } },
    SRGBColorSpace: "srgb", ACESFilmicToneMapping: "aces", DoubleSide: 2,
  };

  const hostClasses = new Set(["two-d"]);
  const host = {
    dataset: {},
    clientWidth: 800,
    clientHeight: 600,
    classList: {
      add: (name) => hostClasses.add(name),
      remove: (name) => hostClasses.delete(name),
      contains: (name) => hostClasses.has(name),
    },
    prepend(canvas) { this.canvas = canvas; },
    addEventListener() {},
    dispatchEvent(event) { events.push(event); return true; },
    closest() { return null },
  };
  const documentListeners = new Map();
  const document = {
    readyState: "loading",
    hidden: false,
    querySelector: (selector) => selector === ".rack-scene" ? host : null,
    getElementById: () => null,
    createElement: () => canvasElement(),
    addEventListener(type, callback) { documentListeners.set(type, [...(documentListeners.get(type) || []), callback]); },
  };
  const window = { devicePixelRatio: 1, addEventListener() {} };
  class ResizeObserver { constructor() {} observe() {} }
  const source = fs.readFileSync(path.join(__dirname, "../web/rack_3d.js"), "utf8");
  const context = vm.createContext({
    document, window, console: { warn() {} }, ResizeObserver,
    CustomEvent: class { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } },
    requestAnimationFrame: (callback) => { frames.push(callback); return frames.length; },
  });
  vm.runInContext(source.replace("export function init()", "function init()"), context, { filename: "web/rack_3d.js" });
  context.init();
  host.classList.remove("two-d");
  const aisle = context.createAisle(THREE);
  const canvas = WebGLRenderer.instances[0].domElement;

  function click(face, { dx = 0, through = null, pointerId = 7 } = {}) {
    events.length = 0;
    Raycaster.hit = face;
    Raycaster.hits = through || (face ? [face] : []);
    canvas.fire("pointerdown", { button: 0, clientX: 100, clientY: 100, pointerId });
    if (dx) canvas.fire("pointermove", { clientX: 100 + dx, clientY: 100, pointerId });
    canvas.fire("pointerup", { button: 0, clientX: 100 + dx, clientY: 100, pointerId });
    return events.filter((event) => event.type === "rack:select").map((event) => ({ ...event.detail }));
  }

  return { aisle, canvas, events, frames, host, Mesh, Raycaster, click };
}

// Enough of index.html for rack.js's real page wiring. The point is not layout rendering;
// the recorded nodes let the test click the exact item the 2D elevation emitted.
function rackPageElement(tag = "div") {
  const classes = new Set();
  return {
    tag, id: "", textContent: "", className: "", children: [], dataset: {}, listeners: {},
    hidden: false, disabled: false, value: "", checked: false, title: "", attributes: {},
    style: {
      values: {},
      setProperty(name, value) { this.values[name] = String(value); },
      getPropertyValue(name) { return this.values[name] || ""; },
    },
    classList: {
      add: (...names) => names.forEach((name) => classes.add(name)),
      remove: (...names) => names.forEach((name) => classes.delete(name)),
      contains: (name) => classes.has(name),
      toggle(name, force) {
        const on = force === undefined ? !classes.has(name) : !!force;
        if (on) classes.add(name); else classes.delete(name);
        return on;
      },
    },
    append(...items) { this.children.push(...items.filter((item) => item !== null && item !== undefined && item !== false)); },
    replaceChildren(...items) { this.children = [...items]; },
    addEventListener(type, callback) { (this.listeners[type] ||= []).push(callback); },
    removeEventListener(type) { delete this.listeners[type]; },
    click() { for (const callback of this.listeners.click || []) callback({ preventDefault() {} }); },
    setAttribute(name, value) { this.attributes[name] = String(value); },
    getAttribute(name) { return this.attributes[name]; },
    removeAttribute(name) { delete this.attributes[name]; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest(selector) { return selector === "label" ? { hidden: false } : null; },
    focus() { this.focused = true; },
    dispatchEvent(event) {
      for (const callback of this.listeners[event.type] || []) callback(event);
      return true;
    },
  };
}

function findNode(node, predicate) {
  if (predicate(node)) return node;
  for (const child of node.children) {
    const found = findNode(child, predicate);
    if (found) return found;
  }
  return null;
}

async function openRackPage(view) {
  const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
  const nodes = {};
  for (const match of html.matchAll(/<([a-z0-9]+)([^>]*\sid="([^"]+)"[^>]*)>/gi)) {
    const node = rackPageElement(match[1].toLowerCase());
    node.id = match[3];
    node.hidden = /\shidden(?:\s|=|>)/i.test(match[2]);
    nodes[node.id] = node;
  }
  const scene = rackPageElement("div");
  scene.classList.add("rack-scene");
  const listeners = new Map();
  const document = {
    hidden: false,
    body: rackPageElement("body"),
    getElementById: (id) => nodes[id] || null,
    querySelector: (selector) => selector === ".rack-scene" ? scene : null,
    querySelectorAll: () => [],
    createElement: (tag) => rackPageElement(tag),
    addEventListener(type, callback) {
      const list = listeners.get(type) || [];
      list.push(callback);
      listeners.set(type, list);
    },
    dispatchEvent(event) {
      for (const callback of listeners.get(event.type) || []) callback(event);
      return true;
    },
    async ready() { for (const callback of listeners.get("DOMContentLoaded") || []) await callback(); },
  };
  let hashValue = "";
  const location = {
    href: "",
    get hash() { return hashValue; },
    set hash(value) { hashValue = value ? (String(value).startsWith("#") ? String(value) : `#${value}`) : ""; },
    assign(url) { this.href = url; },
    replace(url) { this.replaced = url; },
  };
  const fetches = [];
  const context = vm.createContext({
    document, location, console,
    CustomEvent: class { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } },
    fetch: async (url, options = {}) => {
      fetches.push([url, options.method || "GET"]);
      return { ok: true, status: 200, json: async () => clone(view) };
    },
    confirm: () => true,
    window: {
      innerHeight: 800,
      uiPrefs: { get: (name) => ({ rackView: "3d", perfMode: false, landing: "rack", showUnplaced: true })[name], set() {} },
      addEventListener() {},
      kvmLoadRack3d: async () => ({ init: async () => null }),
    },
  });
  const source = fs.readFileSync(path.join(__dirname, "../web/rack.js"), "utf8");
  vm.runInContext(source, context, { filename: "web/rack.js" });
  await document.ready();
  const settle = async () => { for (let n = 0; n < 10; n++) await new Promise((resolve) => setImmediate(resolve)); };
  await settle();
  return { nodes, scene, location, fetches, settle };
}

test("U ranges map to pixels top-down, and back", () => {
  assert.deepEqual(rack.rackItemBox(42, { bottom: 1, height: 1 }, 16), { top: 41 * 16, height: 16 });
  assert.deepEqual(rack.rackItemBox(42, { bottom: 41, height: 2 }, 16), { top: 0, height: 32 });
  assert.deepEqual(rack.rackItemBox(12, { bottom: 3, height: 4 }, 10), { top: 60, height: 40 });
  assert.equal(rack.rackUnitAt(42, 0, 16), 42);
  assert.equal(rack.rackUnitAt(42, 41 * 16 + 5, 16), 1);
  assert.equal(rack.rackUnitAt(42, 9999, 16), 1);
  assert.equal(rack.rackUnitAt(42, -50, 16), 42);
  assert.equal(rack.rackUnitScale(42, 672), 16);
  assert.equal(rack.rackUnitScale(60, 300), 10);   // never below 10 px per U
  assert.equal(rack.rackUnitScale(12, 900), 22);   // nor above 22
});

test("ranges are checked against the rack's bounds and other items", () => {
  const r = { height: 12, items: [{ key: "a", server: "x9-lab", bottom: 5, height: 2 }] };
  assert.equal(rack.rackRangeProblem(r, 1, 4), null);
  assert.equal(rack.rackRangeProblem(r, 7, 6), null);          // top U is usable
  assert.match(rack.rackRangeProblem(r, 8, 6), /does not fit a 12U rack/);
  assert.match(rack.rackRangeProblem(r, 0, 1), /bottom U/);
  assert.match(rack.rackRangeProblem(r, 4, 2), /Overlaps x9-lab at U5/);
  assert.match(rack.rackRangeProblem(r, 6, 1), /Overlaps x9-lab at U6/);
  assert.equal(rack.rackRangeProblem(r, 6, 1, "a"), null);    // moving itself
  assert.match(rack.rackRangeProblem(r, 1, 0), /Height must be/);
  assert.match(rack.rackRangeProblem(r, 1, 1.5), /Height must be/);
  assert.equal(rack.rackFreeBottom(r, 4), 1);
  assert.equal(rack.rackFreeBottom(r, 5), 7);
  assert.equal(rack.rackFreeBottom(r, 7), null);
});

test("whole-layout problems match the hub's rules", () => {
  const problems = rack.rackProblems({ racks: [
    { key: "r1", name: "A", height: 12, items: [
      { key: "i1", server: "x9-lab", bottom: 1, height: 2, console: true },
      { key: "i2", kind: "pdu", label: "PDU", bottom: 2, height: 1 },
      { key: "i3", server: "@console", bottom: 11, height: 3 }] },
    { key: "r2", name: " ", height: 70, items: [{ key: "i4", server: "x9-lab", bottom: 1, height: 1 }] }] });
  const text = problems.map((p) => p.message).join("\n");
  assert.match(text, /PDU: Overlaps x9-lab at U2/);
  assert.match(text, /IP-KVM console: U11–U13 does not fit a 12U rack/);
  assert.match(text, /A rack needs a name/);
  assert.match(text, /height must be 1–60 U/);
  assert.match(text, /x9-lab is placed twice/);
  assert.match(text, /Only one server can be the IP-KVM console/);
  assert.deepEqual(problems.filter((p) => p.item).map((p) => p.item).sort(), ["i2", "i3", "i4"]);
  assert.deepEqual(rack.rackProblems({ racks: [{ key: "r", name: "A", height: 42, items: [] }] }), []);
});

test("unplaced, missing and counts come from the hub's server list", () => {
  const view = { servers: ["x9-lab", "x10-db"], racks: [
    { id: "rack-1", name: "A", height: 42, items: [{ server: "x9-lab", bottom: 1, height: 2 },
      { server: "old-name", bottom: 5, height: 1 }, { kind: "switch", label: "ToR", bottom: 42, height: 1 }] }] };
  assert.deepEqual(rack.rackUnplaced(view.servers, view), ["x10-db"]);
  assert.deepEqual(rack.rackMissing(view.servers, view), ["old-name"]);
  assert.deepEqual(rack.rackCounts(view), { racks: 1, placed: 2, unplaced: 1, missing: 1, units: 42, used: 4 });
  assert.equal(rack.rackLegendText(view), "1 rack · 2 placed · 1 unplaced · 1 missing · 4/42 U used");
  assert.equal(rack.rackLegendText({ servers: ["a"], racks: [] }), "No rack layout yet · 1 server");
  assert.equal(rack.rackLegendText(null), "Rack layout unavailable");
});

test("the shared two-BMC physical fixture round-trips into counts, dimensions and destinations", () => {
  const view = { servers: ["x10-db", "x9-lab"], ...clone(roundtripFixture) };
  assert.deepEqual(rack.rackCounts(view), { racks: 1, placed: 2, unplaced: 0, missing: 0, units: 42, used: 8 });
  assert.equal(rack.rackLegendText(view), "1 rack · 2 placed · 8/42 U used");
  assert.deepEqual(rack.rackUnplaced(view.servers, view), []);
  assert.deepEqual(rack.rackMissing(view.servers, view), []);
  assert.equal(rack.rackConsoleMachine(view), "@console");

  const physical = view.racks[0];
  assert.equal(physical.name, "Apartment rack");
  const item = (predicate) => physical.items.find(predicate);
  const legacyConsole = item((entry) => entry.server === "@console");
  const x9 = item((entry) => entry.server === "x9-lab");
  const x10 = item((entry) => entry.server === "x10-db");
  const pdu = item((entry) => entry.kind === "pdu");
  const panel = item((entry) => entry.kind === "patch-panel");
  const switchItem = item((entry) => entry.kind === "switch");
  assert.deepEqual(physical.items.map((entry) => rack.rackItemName(entry)), [
    "IP-KVM console", "PDU A", "x9-lab", "x10-db", "Patch panel A", "ToR switch",
  ]);

  // The flat elevation uses the real dimensions: touching U10–11 and U12–13 stay distinct,
  // and the peripherals occupy their own U positions rather than being decoration.
  assert.deepEqual(rack.rackItemBox(42, legacyConsole, 10), { top: 410, height: 10 });
  assert.deepEqual(rack.rackItemBox(42, pdu, 10), { top: 400, height: 10 });
  assert.deepEqual(rack.rackItemBox(42, x9, 10), { top: 310, height: 20 });
  assert.deepEqual(rack.rackItemBox(42, x10, 10), { top: 290, height: 20 });
  assert.deepEqual(rack.rackItemBox(42, panel, 10), { top: 10, height: 10 });
  assert.deepEqual(rack.rackItemBox(42, switchItem, 10), { top: 0, height: 10 });
  assert.ok(rack.rackItemBox(42, x10, 10).top < rack.rackItemBox(42, x9, 10).top,
    "x10-db sits above x9-lab in the shared physical layout");

  // In a legacy layout the two BMC machines open their server cards, while @console opens only
  // the bare console route. It must not turn into the first available server by implication.
  assert.equal(rack.rackOpenTarget(x9).href, "/servers.html#server-x9-lab");
  assert.equal(rack.rackOpenTarget(x10).href, "/servers.html#server-x10-db");
  const shortcut = rack.rackOpenTarget(legacyConsole);
  assert.deepEqual({ ...shortcut }, { kind: "console", server: null, href: "#console", label: "Open console" });
  assert.notEqual(shortcut.href, rack.rackConsoleHash("x9-lab"));
  assert.deepEqual({ ...rack.rackHashView(shortcut.href) }, { view: "console", server: null });
  assert.equal(rack.rackOpenTarget(pdu), null);
  assert.equal(rack.rackOpenTarget(panel), null);
  assert.equal(rack.rackOpenTarget(switchItem), null);

  // The modern migration keeps the same two machines and peripheral positions, removes the legacy
  // shortcut and names the explicit console machine in the navigation target.
  const modern = clone(view);
  modern.racks[0].items = modern.racks[0].items.filter((entry) => entry.server !== "@console");
  const modernX9 = modern.racks[0].items.find((entry) => entry.server === "x9-lab");
  const modernX10 = modern.racks[0].items.find((entry) => entry.server === "x10-db");
  modernX9.console = true;
  assert.equal(rack.rackConsoleMachine(modern), "x9-lab");
  assert.deepEqual(rack.rackCounts(modern), { racks: 1, placed: 2, unplaced: 0, missing: 0, units: 42, used: 7 });
  assert.deepEqual({ ...rack.rackOpenTarget(modernX9) },
    { kind: "console", server: "x9-lab", href: "#console=x9-lab", label: "Open console" });
  assert.equal(rack.rackOpenTarget(modernX10).href, "/servers.html#server-x10-db");
  for (const server of ["x9-lab", "x10-db"]) {
    assert.deepEqual({ ...rack.rackHashView(rack.rackConsoleHash(server)) }, { view: "console", server });
  }

  // The same fixture with one BMC still outside the rack exposes the visible unplaced count;
  // the legacy shortcut still does not count as a placed or unplaced machine.
  const partial = clone(view);
  partial.racks[0].items = partial.racks[0].items.filter((entry) => entry.server !== "x10-db");
  assert.deepEqual(rack.rackCounts(partial), { racks: 1, placed: 1, unplaced: 1, missing: 0, units: 42, used: 6 });
  assert.equal(rack.rackLegendText(partial), "1 rack · 1 placed · 1 unplaced · 6/42 U used");
  assert.deepEqual(rack.rackUnplaced(partial.servers, partial), ["x10-db"]);
});

test("the 3D rack requires config, detail click-through preserves exact targets, and viewer editing stays closed", async () => {
  const emptyPage = await openRackPage({ version: 0, can_edit: true, servers: ["x10-db", "x9-lab"], racks: [] });
  assert.equal(emptyPage.nodes["rack-config"].hidden, false, "unconfigured 3D opens the configuration prompt");
  assert.equal(emptyPage.nodes["rack-config-body"].hidden, true);
  assert.match(emptyPage.nodes["rack-empty"].textContent, /3D rack requires configuration/);
  assert.equal(emptyPage.nodes["rack-edit"].hidden, false);

  const view = { version: 2, can_edit: false, servers: ["x10-db", "x9-lab"], ...clone(roundtripFixture) };
  const page = await openRackPage(view);
  const { nodes, scene, location } = page;

  assert.equal(nodes["rack-config"].hidden, true, "configured 3D shows the 3D view directly");
  assert.equal(nodes["rack-edit"].hidden, true, "a viewer is not offered layout editing");
  nodes["rack-edit"].click();
  await page.settle();
  assert.equal(nodes["rack-editor"].hidden, true, "even a forged click cannot open the viewer editor");
  assert.ok(page.fetches.length >= 1, "the page loaded the layout");
  assert.deepEqual(page.fetches.map(([, method]) => method), page.fetches.map(() => "GET"),
    "the viewer page only reads the layout; the forged click writes nothing");
  assert.equal(nodes["rack-legend"].textContent, "1 rack · 2 placed · 8/42 U used");

  // A 3D pick reaches the page as rack:select; the detail action then uses the exact target.
  location.href = "";
  scene.dispatchEvent({ type: "rack:select", detail: { server: "x10-db" } });
  assert.equal(nodes["rack-detail-name"].textContent, "x10-db");
  assert.equal(nodes["rack-open"].disabled, false);
  nodes["rack-open"].click();
  assert.equal(location.href, "/servers.html#server-x10-db");
  scene.dispatchEvent({ type: "rack:select", detail: { server: "@console" } });
  nodes["rack-open"].click();
  assert.equal(location.hash, "#console",
    "the unmapped detail target stays @console; it does not become either BMC machine");
  assert.equal(nodes["console-view"].hidden, false);
  assert.equal(nodes["rack-view"].hidden, true);
  nodes["rack-back"].click();
  assert.equal(location.hash, "#rack");
  assert.equal(nodes["rack-view"].hidden, false);

  // With the modern explicit marker instead, selecting that same physical x9-lab face names x9-lab.
  const modernView = clone(view);
  modernView.racks[0].items = modernView.racks[0].items.filter((entry) => entry.server !== "@console");
  modernView.racks[0].items.find((entry) => entry.server === "x9-lab").console = true;
  const modernPage = await openRackPage(modernView);
  modernPage.scene.dispatchEvent({ type: "rack:select", detail: { server: "x9-lab" } });
  modernPage.nodes["rack-open"].click();
  assert.equal(modernPage.location.hash, "#console=x9-lab");
  assert.equal(modernPage.nodes["console-view"].hidden, false);
});

test("the 3D aisle uses the same U placement and only server entries click through", () => {
  const { context, source } = rack3dTestModule();
  assert.match(source, /if \(rack3dPickable\(item\)\) pickables\.push\(face\)/);
  assert.match(source, /detail: rack3dClickDetail\(hit\(event\)\)/);
  assert.match(source, /if \(detail\) host\.dispatchEvent/);

  const physical = clone(roundtripFixture).racks[0];
  const x9 = physical.items.find((entry) => entry.server === "x9-lab");
  const x10 = physical.items.find((entry) => entry.server === "x10-db");
  const legacyConsole = physical.items.find((entry) => entry.server === "@console");
  const pdu = physical.items.find((entry) => entry.kind === "pdu");
  const unit = context.rack3dUnitScale(physical.height);
  assert.equal(unit, 0.1);
  const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-9, `${actual} != ${expected}`);
  assert.deepEqual({ ...context.rack3dRackPosition(0) }, { x: -3.55, z: 1.5 });
  assert.deepEqual({ ...context.rack3dRackPosition(0, { depth: 2, width: 3 }, { row: 1, col: 1 }) }, { x: -3.6, z: 1.5 });
  const backRight = context.rack3dRackPosition(1, { depth: 2, width: 3 }, { row: 2, col: 3 });
  near(backRight.x, 3.6);
  near(backRight.z, -3.1);
  const x9Box = context.rack3dItemBox(x9, unit);
  const x10Box = context.rack3dItemBox(x10, unit);
  const consoleBox = context.rack3dItemBox(legacyConsole, unit);
  near(x9Box.height, 0.188);
  near(x9Box.y, 1.2);
  near(x10Box.height, 0.188);
  near(x10Box.y, 1.4);
  near(consoleBox.height, 0.088);
  near(consoleBox.y, 0.25);
  assert.ok(x10Box.y > x9Box.y, "x10-db sits above x9-lab in the aisle, as it does in the elevation");

  assert.equal(context.rack3dPickable(x9), true);
  assert.equal(context.rack3dPickable(x10), true);
  assert.equal(context.rack3dPickable(legacyConsole), true, "the legacy shortcut still opens the console");
  assert.equal(context.rack3dPickable(pdu), false, "peripherals are drawn but have no server destination");
  assert.deepEqual({ ...context.rack3dClickDetail({ userData: { item: x10 } }) }, { server: "x10-db" });
  assert.deepEqual({ ...context.rack3dClickDetail({ userData: { item: legacyConsole } }) }, { server: "@console" });
  assert.equal(context.rack3dClickDetail({ userData: { item: pdu } }), null);
  assert.equal(context.rack3dClickDetail(null), null);
});

test("the 3D aisle's click wiring emits the picked server and never a peripheral", () => {
  const harness = rack3dHarness();
  harness.aisle.build(clone(roundtripFixture));
  const meshes = harness.Mesh.instances;
  const faceFor = (server) => meshes.find((mesh) => mesh.userData?.item?.server === server);
  const x10 = faceFor("x10-db");
  const legacyConsole = faceFor("@console");
  const pdu = meshes.find((mesh) => mesh.userData?.item?.kind === "pdu");
  assert.ok(x10, "x10-db has a clickable face");
  assert.ok(legacyConsole, "the legacy @console entry has a clickable face");
  assert.ok(pdu, "the PDU is drawn");

  assert.deepEqual(harness.click(x10), [{ server: "x10-db" }]);
  assert.deepEqual(harness.click(legacyConsole), [{ server: "@console" }],
    "the unmapped shortcut stays @console; it does not become x9-lab or x10-db");
  assert.deepEqual(harness.click(pdu), [], "equipment is visible but not a server destination");
  assert.deepEqual(harness.click(x10, { dx: 12 }), [], "dragging the aisle is not a click-through");
});

test("a visible rack or equipment face occludes servers behind it when picking", () => {
  const harness = rack3dHarness();
  harness.aisle.build({ grid: { depth: 2, width: 1 }, racks: [
    { id: "front", name: "Front", height: 12, row: 1, col: 1, items: [{ kind: "pdu", label: "Front PDU", bottom: 4, height: 2 }] },
    { id: "rear", name: "Rear", height: 12, row: 2, col: 1, items: [{ server: "x10-db", bottom: 4, height: 2 }] },
  ] });
  const meshes = harness.Mesh.instances;
  const x10 = meshes.find((mesh) => mesh.userData?.item?.server === "x10-db");
  const pdu = meshes.find((mesh) => mesh.userData?.item?.kind === "pdu");
  assert.ok(x10 && pdu);
  assert.deepEqual(harness.click(x10, { through: [pdu, x10] }), [],
    "the nearer non-server face must block the pick instead of clicking through to x10-db");
});

test("the 3D aisle ignores non-primary and additional-pointer click releases", () => {
  const harness = rack3dHarness();
  harness.aisle.build(clone(roundtripFixture));
  const x10 = harness.Mesh.instances.find((mesh) => mesh.userData?.item?.server === "x10-db");
  assert.ok(x10);
  harness.Raycaster.hit = x10;
  harness.Raycaster.hits = [x10];
  harness.events.length = 0;
  harness.canvas.fire("pointerdown", { button: 0, clientX: 100, clientY: 100, pointerId: 7 });
  harness.canvas.fire("pointerup", { button: 2, clientX: 100, clientY: 100, pointerId: 7 });
  assert.deepEqual(harness.events.filter((event) => event.type === "rack:select"), [],
    "releasing another button must not complete a left-click pick");
  harness.canvas.fire("pointercancel", { pointerId: 7 });

  harness.events.length = 0;
  harness.canvas.fire("pointerdown", { button: 0, clientX: 100, clientY: 100, pointerId: 7 });
  harness.canvas.fire("pointerdown", { button: 0, clientX: 200, clientY: 100, pointerId: 8 });
  harness.canvas.fire("pointerup", { button: 0, clientX: 200, clientY: 100, pointerId: 8 });
  assert.deepEqual(harness.events.filter((event) => event.type === "rack:select"), [],
    "a second simultaneous pointer must not hijack the first pointer's drag or click");
  harness.canvas.fire("pointercancel", { pointerId: 7 });
});

test("a sub-threshold 3D click activates the server pressed, not a neighbor under release", () => {
  const harness = rack3dHarness();
  harness.aisle.build(clone(roundtripFixture));
  const meshes = harness.Mesh.instances;
  const x9 = meshes.find((mesh) => mesh.userData?.item?.server === "x9-lab");
  const x10 = meshes.find((mesh) => mesh.userData?.item?.server === "x10-db");
  assert.ok(x9 && x10);
  harness.events.length = 0;
  harness.Raycaster.hit = x10;
  harness.Raycaster.hits = [x10];
  harness.canvas.fire("pointerdown", { button: 0, clientX: 100, clientY: 100, pointerId: 7 });
  harness.canvas.fire("pointermove", { clientX: 103, clientY: 100, pointerId: 7 });
  harness.Raycaster.hit = x9;
  harness.Raycaster.hits = [x9];
  harness.canvas.fire("pointerup", { button: 0, clientX: 103, clientY: 100, pointerId: 7 });
  assert.deepEqual(harness.events.filter((event) => event.type === "rack:select").map((event) => ({ ...event.detail })),
    [{ server: "x10-db" }], "small handheld/touch jitter must not slip onto the adjacent U row");
});

test("losing 3D pointer capture does not leave the aisle stuck in drag state", () => {
  const harness = rack3dHarness();
  harness.aisle.build(clone(roundtripFixture));
  const x10 = harness.Mesh.instances.find((mesh) => mesh.userData?.item?.server === "x10-db");
  assert.ok(x10);
  harness.canvas.fire("pointerdown", { button: 0, clientX: 100, clientY: 100, pointerId: 7 });
  harness.canvas.fire("lostpointercapture", { pointerId: 7 });
  assert.deepEqual(harness.click(x10, { pointerId: 9 }), [{ server: "x10-db" }],
    "the next click remains a pick instead of being swallowed by the stale drag");
});

test("3D informational overlays never intercept scene clicks", () => {
  const css = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
  const rule = (selector) => {
    const match = css.match(new RegExp(`(?:^|\\n)${selector.replaceAll(".", "\\.")}\\s*\\{([^}]*)`));
    return match?.[1] || "";
  };
  assert.match(rule(".rack-floor-label"), /pointer-events:\s*none/);
  assert.match(rule(".rack-camera-help"), /pointer-events:\s*none/);
});

test("the IP-KVM console is never counted as a server", () => {
  // An older hub listed "@console" among the servers; with x10 and x9-lab that read as three.
  for (const servers of [["x10", "x9-lab"], ["x10", "x9-lab", "@console"]]) {
    const empty = { servers, racks: [] };
    assert.equal(rack.rackLegendText(empty), "No rack layout yet · 2 servers");
    assert.deepEqual(rack.rackUnplaced(servers, empty), ["x10", "x9-lab"]);
    assert.equal(rack.rackConsoleMachine(empty), null);
    // Both machines placed, x10 marked as the console's: nothing is left unplaced.
    const assigned = { servers, racks: [{ id: "rack-1", name: "A", height: 42, items: [
      { server: "x10", bottom: 1, height: 2, console: true }, { server: "x9-lab", bottom: 3, height: 2 }] }] };
    assert.deepEqual(rack.rackUnplaced(servers, assigned), []);
    assert.deepEqual(rack.rackMissing(servers, assigned), []);
    assert.equal(rack.rackLegendText(assigned), "1 rack · 2 placed · 4/42 U used");
    assert.equal(rack.rackConsoleMachine(assigned), "x10");
    // A layout saved with the @console entry keeps working: placed, but not a server and not missing.
    const legacy = { servers, racks: [{ id: "rack-1", name: "A", height: 42, items: [
      { server: "@console", bottom: 1, height: 2 }, { server: "x9-lab", bottom: 3, height: 2 }] }] };
    assert.deepEqual(rack.rackUnplaced(servers, legacy), ["x10"]);
    assert.deepEqual(rack.rackMissing(servers, legacy), []);
    assert.equal(rack.rackLegendText(legacy), "1 rack · 1 placed · 1 unplaced · 4/42 U used");
    assert.equal(rack.rackConsoleMachine(legacy), "@console");
    assert.equal(rack.rackOpenTarget(legacy.racks[0].items[0]).kind, "console");
  }
});

test("opening the console names the server it shows", () => {
  assert.deepEqual({ ...rack.rackOpenTarget({ server: "x10", console: true }) },
    { kind: "console", server: "x10", href: "#console=x10", label: "Open console" });
  assert.deepEqual({ ...rack.rackOpenTarget({ server: "@console" }) },
    { kind: "console", server: null, href: "#console", label: "Open console" });
  assert.deepEqual({ ...rack.rackHashView("#console=x9-lab") }, { view: "console", server: "x9-lab" });
  assert.deepEqual({ ...rack.rackHashView("#console") }, { view: "console", server: null });
  assert.deepEqual({ ...rack.rackHashView("#rack") }, { view: "rack", server: null });
  assert.deepEqual({ ...rack.rackHashView("") }, { view: "rack", server: null });
  // A name that is not a bmc-targets.ini name is dropped, not passed on.
  for (const hash of ["#console=..%2Fx10", "#console=%E0%A4%A", "#console=a%20b", "#console=" + "a".repeat(65)]) {
    assert.deepEqual({ ...rack.rackHashView(hash) }, { view: "console", server: null }, hash);
  }
  assert.equal(rack.rackConsoleHash("x 10"), "#console");
});

test("opening a server goes to the console or to its Servers card", () => {
  assert.equal(rack.rackOpenTarget({ server: "@console" }).kind, "console");
  assert.equal(rack.rackOpenTarget({ server: "x9-lab", console: true }).kind, "console");
  assert.equal(rack.rackOpenTarget({ server: "x 10" }).href, "/servers.html#server-x%2010");
  assert.equal(rack.rackOpenTarget({ kind: "pdu" }), null);
  // With no layout there are no placeholder racks: 3D rack requires configuration.
  const fallback = rack.rackFallbackLayout();
  assert.equal(fallback.configured, false);
  assert.equal(fallback.racks.length, 0);
  assert.equal(fallback.grid, null);
});

test("the home page opens on the dashboard; 2D rack is removed and 3D requires config", () => {
  assert.equal(rack.rackHomeMode(undefined, false), "dashboard");
  assert.equal(rack.rackHomeMode("dashboard", false), "dashboard");
  assert.equal(rack.rackHomeMode("2d", false), "dashboard");
  assert.equal(rack.rackHomeMode("3d", false), "3d");
  assert.equal(rack.rackHomeMode("3d", true), "dashboard");   // performance mode: no 3D
  assert.equal(rack.rackHomeMode("2d", true), "dashboard");
  assert.equal(rack.rackHomeMode("4d", false), "dashboard");
  // The page itself: dashboard is default and pressed, 2D rack button is gone.
  const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
  assert.match(html, /<button id="rack-mode-dash" type="button" aria-pressed="true">\[ DASHBOARD \]<\/button>\s*<button id="rack-mode-3d" type="button" aria-pressed="false">\[ 3D RACK \]<\/button>/);
  assert.doesNotMatch(html, /rack-mode-2d|rack-elevation/);
  assert.match(html, /<section id="rack-config"/);
  assert.match(html, /<section id="dashboard" class="dash"/);
  assert.match(html, /<script src="dashboard\.js\?v=[a-z0-9]+" defer><\/script>/);
});

test("the layout editor no longer offers the IP-KVM console as an item to place", () => {
  const source = fs.readFileSync(path.join(__dirname, "../web/rack.js"), "utf8");
  assert.doesNotMatch(source, /label: "Connection"/);
  assert.doesNotMatch(source, /value: `server:\$\{RACK_CONSOLE_ID\}`/);
});

test("the editor and 3D scene reserve explicit rack cells before automatic placement", async () => {
  const automatic = { id: "rack-auto", name: "Auto", height: 12, items: [] };
  const explicit = { id: "rack-explicit", name: "Explicit", height: 12, items: [], row: 1, col: 2 };
  const cells = (racks) => clone(racks.map(({ id, row, col }) => ({ id, row, col })));
  const expected = [ { id: automatic.id, row: 1, col: 1 }, { id: explicit.id, row: 1, col: 2 } ];
  for (const racks of [[automatic, explicit], [explicit, automatic]]) {
    const view = { version: 3, can_edit: true, servers: [], grid: { depth: 1, width: 2 }, racks };
    const order = racks.map(({ id }) => expected.find((cell) => cell.id === id));
    const draft = rack.createRackDraft(view);
    assert.deepEqual(cells(draft.racks), order);
    assert.deepEqual(draft.problems(), []);
    assert.equal(draft.dirty(), false);
    const page = await openRackPage(view);
    assert.deepEqual(cells(page.scene.rackLayout.racks), order);
    assert.equal(automatic.row, undefined);
  }
});

test("the editor's draft places, moves and removes, and sends a clean layout", () => {
  const draft = rack.createRackDraft({ version: 3, racks: [
    { id: "rack-1", name: "A", height: 12, items: [{ server: "x9-lab", bottom: 1, height: 2 }] }] });
  assert.equal(draft.dirty(), false);
  const [a] = draft.racks;
  assert.match(draft.place(a.key, { server: "x9-lab", bottom: 5, height: 1 }).error, /already in a rack/);
  assert.match(draft.place(a.key, { server: "x10-db", bottom: 2, height: 2 }).error, /Overlaps x9-lab/);
  const placed = draft.place(a.key, { server: "x10-db", bottom: 3, height: 2, console: true });
  assert.equal(placed.item.console, true);
  assert.match(draft.place(a.key, { kind: "toaster", bottom: 8, height: 1 }).error, /Pick a server/);
  const pdu = draft.place(a.key, { kind: "pdu", label: "  PDU A ", bottom: 12, height: 1 }).item;
  const b = draft.addRack("B", 24);
  assert.match(draft.move(placed.item.key, { rack: b.key, bottom: 24, height: 2 }).error, /does not fit a 24U rack/);
  assert.equal(draft.move(placed.item.key, { rack: b.key, bottom: 10, height: 4, console: false }).item.console, undefined);
  assert.deepEqual(a.items.map((i) => i.server || i.kind), ["x9-lab", "pdu"]);
  assert.equal(b.items[0].server, "x10-db");
  draft.updateRack(a.key, { height: 10 });     // the PDU at U12 no longer fits
  assert.equal(draft.problems().length, 1);
  assert.equal(draft.problems()[0].item, pdu.key);
  draft.remove(pdu.key);
  assert.deepEqual(draft.problems(), []);
  assert.equal(draft.dirty(), true);
  assert.deepEqual(draft.payload(3), {
    version: 3,
    grid: { depth: 2, width: 1 },
    racks: [
      { id: "rack-1", name: "A", height: 10, row: 1, col: 1, items: [{ server: "x9-lab", bottom: 1, height: 2 }] },
      { name: "B", height: 24, row: 2, col: 1, items: [{ server: "x10-db", bottom: 10, height: 4 }] },
    ],
  });
  draft.setGrid(1, 1);
  assert.match(draft.problems().map((p) => p.message).join("\n"), /cannot hold 2 racks/);
  draft.setGrid(2, 2);
  draft.updateRack(b.key, { row: 1, col: 1 });
  assert.match(draft.problems().map((p) => p.message).join("\n"), /already used by A/);
  draft.updateRack(b.key, { row: 2, col: 1 });
  assert.deepEqual(draft.problems(), []);
  assert.equal(draft.removeRack(b.key), true);
  assert.equal(draft.racks.length, 1);
  for (let n = 0; n < 15; n++) draft.addRack();
  assert.equal(draft.addRack(), null);           // at most 16 racks
});

test("the page keeps the console-machine function it publishes an object under", () => {
  // window.rackConsoleMachine = {...} replaces the global function of that name in a plain script,
  // so the page must not call it by that name after the first announcement.
  const source = fs.readFileSync(path.join(__dirname, "../web/rack.js"), "utf8");
  const page = source.slice(source.indexOf("// --- the page"));
  assert.match(page, /window\.rackConsoleMachine = /);
  assert.doesNotMatch(page, /[^.\w]rackConsoleMachine\(/);
});
