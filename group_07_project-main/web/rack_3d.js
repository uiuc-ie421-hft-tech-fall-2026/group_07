// The 3D rack room: racks arranged according to the configured grid (depth x width)
// and per-rack (row, col), with every server drawn at its real U range.
//
// rack.js sends the layout ("rack:layout" on .rack-scene, also kept as scene.rackLayout)
// with each server's name and state; cabinets are as tall as their U height and every
// server sits at its U range and can be clicked ("rack:select" {server}).
//
// Cost: this module is not on the page until the 3D view is first shown with a saved
// rack layout: rack.js imports it then (through app.js's window.kvmLoadRack3d where that
// exists) and calls init(), which imports three.js and makes the WebGL context. A frame
// is drawn only when something changed (a new layout, a drag, the wheel, a resize, a
// selection, or while W/A/S/D is held); no animation loop runs otherwise, and nothing
// runs while the page is hidden, the console is open or the dashboard is on. Geometry
// and materials are shared, labels are cached textures, and the pixel ratio is capped.

// Pure placement rules so fixture tests can verify exact grid and U-range positions.
const SPACING = 4.6, FIRST_Z = 1.5, ROW_X = 3.55, COL_SPACING = 3.6, LAMPS = 6;
const RACK_BASE = 0.2;
function rack3dRackPosition(index, grid, rack) {
  if (grid && grid.depth >= 1 && grid.width >= 1) {
    const row = Number.isInteger(rack?.row) && rack.row >= 1 ? rack.row : Math.floor(index / grid.width) + 1;
    const col = Number.isInteger(rack?.col) && rack.col >= 1 ? rack.col : (index % grid.width) + 1;
    return {
      x: (col - 1 - (grid.width - 1) / 2) * COL_SPACING,
      z: FIRST_Z - (row - 1) * SPACING,
    };
  }
  return { x: index % 2 === 0 ? -ROW_X : ROW_X, z: FIRST_Z - Math.floor(index / 2) * SPACING };
}
function rack3dUnitScale(tallestU) {
  return Math.min(0.1, 4.6 / Math.max(1, tallestU || 0));
}
function rack3dItemBox(item, unit) {
  return { height: item.height * unit - 0.012,
    y: RACK_BASE + (item.bottom - 1 + item.height / 2) * unit };
}
// Only server entries can be picked. Equipment is visible but has no console/server destination;
// "@console" remains pickable because it is the legacy way to open the hub console.
function rack3dPickable(item) {
  return !!item?.server;
}
function rack3dClickDetail(face) {
  const server = face?.userData?.item?.server;
  return server ? { server } : null;
}

let host = null, aisle = null, starting = null, failed = false, layout = null, selected = null;

function noWebgl(error) {
  failed = true;
  if (error) console.warn("3D rack unavailable; showing the dashboard", error);
  host.dispatchEvent(new CustomEvent("rack:no-webgl"));
}

function start() {
  if (aisle || failed) return Promise.resolve(aisle);
  starting ||= import("./vendor/three.module.min.js").then((THREE) => {
    try {
      aisle = createAisle(THREE);
    } catch (error) {
      noWebgl(error);
      return null;
    }
    if (selected) aisle.select(selected);
    if (layout) aisle.build(layout);
    aisle.request();
    return aisle;
  }, (error) => { noWebgl(error); return null; });
  return starting;
}

// Safe to call more than once. Starts the aisle at once if the 3D view is already showing
// (rack.js only loads this module when it is).
export function init() {
  if (host) return start();
  const scene = document.querySelector(".rack-scene");
  // Another copy of this module (imported under another URL) already owns the scene.
  if (!scene || scene.dataset.rack3d === "on") return Promise.resolve(null);
  host = scene;
  host.dataset.rack3d = "on";
  layout = host.rackLayout || null;
  host.addEventListener("rack:layout", (event) => {
    layout = event.detail;
    if (aisle) { aisle.build(layout); aisle.request(); }
  });
  host.addEventListener("rack:mode", (event) => {
    if (event.detail?.mode === "3d") start().then((ready) => ready?.request());
  });
  host.addEventListener("rack:selected", (event) => {
    selected = event.detail?.server || null;
    aisle?.select(selected);
  });
  return host.classList.contains("two-d") ? Promise.resolve(null) : start();
}

// Loaded by a plain <script type="module"> (or imported before the page has parsed):
// start once the page is ready. A dynamic import later finds the page ready already.
if (typeof document !== "undefined") {
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => init());
  else init();
}

function createAisle(THREE) {
  const renderer = new THREE.WebGLRenderer({ antialias: (window.devicePixelRatio || 1) < 2, alpha: false,
    powerPreference: "low-power" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.5;
  host.prepend(renderer.domElement);
  renderer.domElement.setAttribute("aria-label", "3D data center aisle; drag to look, scroll to move, click a server");
  host.classList.add("webgl");

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0a111a);
  scene.fog = new THREE.Fog(0x0a111a, 19, 52);
  const camera = new THREE.PerspectiveCamera(57, 1, 0.1, 90);
  const metal = new THREE.MeshStandardMaterial({ color: 0x354657, metalness: 0.72, roughness: 0.46 });
  const edge = new THREE.MeshStandardMaterial({ color: 0x526476, metalness: 0.62, roughness: 0.42 });
  const dark = new THREE.MeshStandardMaterial({ color: 0x101923, metalness: 0.35, roughness: 0.68 });
  const tile = new THREE.MeshStandardMaterial({ color: 0x1a2733, metalness: 0.22, roughness: 0.83 });
  const wall = new THREE.MeshStandardMaterial({ color: 0x14202c, roughness: 0.9, side: THREE.DoubleSide });
  const lightStrip = new THREE.MeshBasicMaterial({ color: 0xc4e9ff, toneMapped: false });
  const cable = new THREE.MeshStandardMaterial({ color: 0x435666, metalness: 0.45, roughness: 0.7 });
  const unitBox = new THREE.BoxGeometry(1, 1, 1);
  const unitPlane = new THREE.PlaneGeometry(1, 1);

  function box(parent, material, w, h, d, x, y, z) {
    const mesh = new THREE.Mesh(unitBox, material);
    mesh.scale.set(w, h, d);
    mesh.position.set(x, y, z);
    parent.add(mesh);
    return mesh;
  }

  // --- labels: one cached canvas texture per distinct face ----------------------
  const STATE_COLORS = { ok: ["#1d3a2b", "#5fe39a"], attention: ["#3d2f17", "#e6a23c"], unreachable: ["#3f1a20", "#ed5960"],
    missing: ["#3f1a20", "#ed5960"], off: ["#1a2129", "#56626e"], unknown: ["#1a2531", "#7b8c9b"] };
  const textures = new Map();
  let usedTextures = new Set();
  function faceTexture(item, aspect, selected) {
    const height = Math.max(24, Math.min(256, Math.round(512 / aspect)));
    const key = [item.server ? "s" : item.kind, item.name, item.state, item.power, item.info ? 1 : 0, selected ? 1 : 0,
      height].join("|");
    usedTextures.add(key);
    if (textures.has(key)) return textures.get(key);
    const canvas = document.createElement("canvas");
    canvas.width = 512; canvas.height = height;
    const ctx = canvas.getContext("2d");
    const [fill, led] = item.server ? STATE_COLORS[item.state] || STATE_COLORS.unknown : ["#141c22", "#3b4a57"];
    ctx.fillStyle = selected ? "#861d31" : fill;
    ctx.fillRect(0, 0, 512, height);
    ctx.strokeStyle = selected ? "#ff7886" : item.server ? led : "#3b4d5e";
    ctx.lineWidth = Math.max(2, Math.min(6, height / 12));
    ctx.strokeRect(2, 2, 508, height - 4);
    if (item.server) {
      ctx.fillStyle = "#0b111a";
      ctx.fillRect(40, height * 0.2, 150, height * 0.6);
      ctx.fillStyle = "#526575";
      for (let x = 44; x < 186; x += 6) ctx.fillRect(x, height * 0.24, 2, height * 0.52);
      ctx.fillStyle = led;
      ctx.beginPath(); ctx.arc(22, height / 2, Math.min(7, height / 4), 0, Math.PI * 2); ctx.fill();
    } else if (item.kind === "switch" || item.kind === "patch-panel") {
      ctx.fillStyle = "#26323d";
      for (let x = 30; x < 200; x += 14) ctx.fillRect(x, height * 0.3, 10, height * 0.4);
    }
    const size = Math.max(11, Math.min(34, height * 0.55));
    ctx.font = `bold ${size}px monospace`;
    ctx.textBaseline = "middle";
    ctx.fillStyle = selected ? "#ffffff" : item.server ? "#e8f2ec" : "#8fa1b0";
    const text = String(item.name || "").slice(0, 22).toUpperCase();
    ctx.fillText(text, item.server || item.kind === "switch" || item.kind === "patch-panel" ? 206 : 20, height / 2);
    if (item.server && item.info) {
      // "Info needed" (open hardware questions): the accent colour, never a state colour, since it is not a fault.
      ctx.fillStyle = "#3db8de";
      ctx.textAlign = "right";
      ctx.fillText("⚠", 500, height / 2);
      ctx.textAlign = "left";
    }
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.anisotropy = Math.min(renderer.capabilities.getMaxAnisotropy(), 4);
    const material = new THREE.MeshBasicMaterial({ map: texture });
    textures.set(key, material);
    return material;
  }
  function dropUnusedTextures() {
    for (const [key, material] of textures) {
      if (usedTextures.has(key)) continue;
      material.map.dispose(); material.dispose(); textures.delete(key);
    }
  }

  // --- the room, sized to the number of rows -------------------------------------
  const room = new THREE.Group();
  scene.add(room);
  const lamps = [];
  for (let n = 0; n < LAMPS; n++) {
    const lamp = new THREE.PointLight(0xb4deff, 15, 12, 1.8);
    scene.add(lamp); lamps.push(lamp);
  }
  scene.add(new THREE.HemisphereLight(0x9bc4e6, 0x26313a, 2.2));
  for (const x of [-3.3, 3.3]) {
    const fill = new THREE.PointLight(0x89b8df, 7, 11);
    fill.position.set(x, 3.1, 5.2); scene.add(fill);
  }
  const redLamp = new THREE.PointLight(0xf04b63, 0, 4);
  scene.add(redLamp);
  let roomRows = 0, roomCols = 0, roomWidth = 14, lastZ = FIRST_Z;
  function buildRoom(rows, cols) {
    if (rows === roomRows && cols === roomCols) return;
    roomRows = rows;
    roomCols = cols;
    room.traverse((node) => { if (node.type === "GridHelper") { node.geometry.dispose(); node.material.dispose(); } });
    room.clear();
    lastZ = FIRST_Z - (rows - 1) * SPACING;
    roomWidth = Math.max(14, cols * COL_SPACING + 6);
    const halfW = roomWidth / 2;
    const front = 6.8, back = lastZ - 5;
    const length = front - back, middle = (front + back) / 2;
    box(room, tile, roomWidth, 0.12, length, 0, -0.08, middle);
    const gridHelper = new THREE.GridHelper(Math.ceil(length), Math.ceil(length), 0x496071, 0x304453);
    gridHelper.scale.x = roomWidth / Math.ceil(length);
    gridHelper.position.set(0, 0.002, middle); gridHelper.material.transparent = true; gridHelper.material.opacity = 0.44;
    room.add(gridHelper);
    box(room, wall, 0.12, 5.7, length, -halfW, 2.8, middle);
    box(room, wall, 0.12, 5.7, length, halfW, 2.8, middle);
    box(room, dark, roomWidth, 0.18, length, 0, 5.65, middle);
    box(room, edge, roomWidth - 0.2, 4.9, 0.2, 0, 2.55, back);
    box(room, dark, 2.6, 3.7, 0.07, 0, 1.87, back + 0.15);
    for (const side of [-1, 1]) {
      box(room, edge, 0.08, 0.08, length - 1, side * (halfW - 1.5), 4.85, middle);
      box(room, cable, 0.48, 0.12, length - 2, side * (halfW - 1.2), 4.67, middle);
    }
    lamps.forEach((lamp, n) => {
      const z = front - 2.5 - n * (length - 5) / (LAMPS - 1);
      lamp.position.set(0, 5.25, z);
      box(room, lightStrip, 1.1, 0.035, 2.2, 0, 5.48, z);
      box(room, edge, Math.max(8, roomWidth - 3), 0.09, 0.09, 0, 5.05, z);
    });
  }

  // --- racks and their contents -------------------------------------------------
  const racks = new THREE.Group();
  scene.add(racks);
  let pickables = [];
  let picked = null;
  let current = null;
  function build(next) {
    current = next;
    const list = next?.racks || [];
    const layoutGrid = next?.grid && next.grid.depth >= 1 && next.grid.width >= 1 ? next.grid : null;
    if (!list.length) {
      racks.clear();
      pickables = [];
      usedTextures = new Set();
      dropUnusedTextures();
      placeRedLamp();
      return;
    }
    const rows = layoutGrid ? Math.max(2, layoutGrid.depth) : Math.max(4, Math.ceil(list.length / 2));
    const cols = layoutGrid ? Math.max(2, layoutGrid.width) : 2;
    buildRoom(rows, cols);
    racks.clear();
    pickables = [];
    usedTextures = new Set();
    const tallest = Math.max(12, ...list.map((rack) => rack.height || 0));
    const unit = rack3dUnitScale(tallest);
    list.forEach((rack, index) => {
      const { x, z } = rack3dRackPosition(index, layoutGrid, rack);
      const group = new THREE.Group(); group.position.set(x, 0, z); racks.add(group);
      const inner = rack.height * unit, base = RACK_BASE, total = inner + 0.4;
      box(group, metal, 2.35, total, 1.6, 0, total / 2, 0);
      box(group, dark, 2.13, inner + 0.05, 0.06, 0, base + inner / 2, 0.805);
      for (const railX of [-1.1, 1.1]) box(group, edge, 0.11, total - 0.1, 1.68, railX, total / 2, 0);
      box(group, edge, 2.32, 0.11, 1.7, 0, total - 0.055, 0);
      box(group, edge, 2.32, 0.16, 1.7, 0, 0.09, 0);
      const label = new THREE.Mesh(unitPlane, faceTexture({ kind: "label", name: `${rack.name} · ${rack.height}U` }, 1.7 / 0.14, false));
      label.scale.set(1.7, 0.14, 1); label.position.set(0, total - 0.14, 0.84); group.add(label);
      for (const item of rack.items || []) {
        const placed = rack3dItemBox(item, unit);
        const height = placed.height, y = placed.y;
        box(group, dark, 2.0, height, 1.32, 0, y, 0.06);
        const isSelected = !!item.server && item.server === picked;
        const face = new THREE.Mesh(unitPlane, faceTexture(item, 1.95 / height, isSelected));
        face.scale.set(1.95, height, 1);
        face.position.set(0, y, 0.855);
        face.userData = { item, rackIndex: index };
        group.add(face);
        if (rack3dPickable(item)) pickables.push(face);
      }
    });
    dropUnusedTextures();
    placeRedLamp();
  }
  function placeRedLamp() {
    const face = pickables.find((mesh) => mesh.userData.item.server === picked);
    if (!face) { redLamp.intensity = 0; return; }
    face.getWorldPosition(redLamp.position);
    redLamp.position.z += 0.6;
    redLamp.intensity = 12;
  }
  function select(server) {
    if (server === picked) return;
    picked = server;
    if (current) build(current);
    request();
  }

  // --- camera and input --------------------------------------------------------
  const raycaster = new THREE.Raycaster();
  const mouse = new THREE.Vector2();
  const target = new THREE.Vector3(0, 2.1, -5.2);
  let yaw = 0.04, pitch = 0.11, distance = 19.2;
  let drag = null;
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const pressed = new Set();
  const moveKeys = new Set(["w", "a", "s", "d"]);
  const visible = () => !document.hidden && !host.classList.contains("two-d") && !host.closest("[hidden]") &&
    host.clientWidth > 0 && host.clientHeight > 0;
  document.addEventListener("keydown", (event) => {
    if (!moveKeys.has(event.key.toLowerCase()) || event.ctrlKey || event.metaKey || event.altKey ||
        /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "") ||
        document.activeElement?.isContentEditable || !visible()) return;
    pressed.add(event.key.toLowerCase());
    event.preventDefault();
    request();
  });
  document.addEventListener("keyup", (event) => pressed.delete(event.key.toLowerCase()));
  window.addEventListener("blur", () => pressed.clear());
  host.addEventListener("rack:mode", () => { pressed.clear(); request(); });
  document.addEventListener("rack:view", () => request());
  document.addEventListener("visibilitychange", () => { if (!document.hidden && stale) request(); });

  function setCamera() {
    camera.position.set(target.x + Math.sin(yaw) * Math.cos(pitch) * distance,
      target.y + Math.sin(pitch) * distance,
      target.z + Math.cos(yaw) * Math.cos(pitch) * distance);
    camera.lookAt(target);
  }
  // One frame at most per display refresh, and only when asked for.
  let frame = 0, stale = true, lastStep = 0;
  function request() {
    if (!frame) frame = requestAnimationFrame(draw);
  }
  function draw(now) {
    frame = 0;
    if (!visible()) { stale = true; pressed.clear(); lastStep = 0; return; }
    if (pressed.size) {
      const dt = lastStep ? Math.min((now - lastStep) / 1000, 0.05) : 1 / 60;
      lastStep = now;
      const forward = Number(pressed.has("w")) - Number(pressed.has("s"));
      const side = Number(pressed.has("d")) - Number(pressed.has("a"));
      const scale = 4.2 * dt / (Math.hypot(forward, side) || 1);
      const limitX = Math.max(2.4, roomWidth / 2 - 2.5);
      target.x = clamp(target.x + (-Math.sin(yaw) * forward + Math.cos(yaw) * side) * scale, -limitX, limitX);
      target.z = clamp(target.z + (-Math.cos(yaw) * forward - Math.sin(yaw) * side) * scale, lastZ - 1.5, 2.0);
    } else {
      lastStep = 0;
    }
    const width = host.clientWidth, height = host.clientHeight;
    const ratio = renderer.getPixelRatio();
    if (renderer.domElement.width !== Math.floor(width * ratio) || renderer.domElement.height !== Math.floor(height * ratio)) {
      renderer.setSize(width, height, false);
      camera.aspect = width / height; camera.updateProjectionMatrix();
    }
    setCamera();
    renderer.render(scene, camera);
    stale = false;
    if (pressed.size) request();
  }

  function hit(event) {
    const bounds = renderer.domElement.getBoundingClientRect();
    mouse.set((event.clientX - bounds.left) / bounds.width * 2 - 1, -(event.clientY - bounds.top) / bounds.height * 2 + 1);
    raycaster.setFromCamera(mouse, camera);
    // Pick what is visibly foremost, not merely the nearest server face along the ray.
    // Equipment, rack metal and the room itself are not destinations, but they do occlude
    // servers in rows behind them; testing only `pickables` made clicks pass through them.
    return raycaster.intersectObjects([room, racks], true)[0]?.object || null;
  }
  const canvas = renderer.domElement;
  canvas.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || drag) return;
    drag = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, yaw, pitch,
      targetX: target.x, targetZ: target.z, shift: event.shiftKey, moved: false,
      detail: rack3dClickDetail(hit(event)) };
    canvas.setPointerCapture(event.pointerId);
    host.classList.add("dragging");
  });
  let hoverPending = false;
  canvas.addEventListener("pointermove", (event) => {
    if (!drag) {
      // Hover picking at most once a frame; it does not redraw.
      if (hoverPending) return;
      hoverPending = true;
      requestAnimationFrame(() => { hoverPending = false; canvas.style.cursor = rack3dClickDetail(hit(event)) ? "pointer" : "grab"; });
      return;
    }
    if (event.pointerId !== drag.pointerId) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 5) drag.moved = true;
    if (!drag.moved) return;
    if (drag.shift) {
      const limitX = Math.max(2.4, roomWidth / 2 - 2.5);
      target.x = clamp(drag.targetX - dx * 0.018, -limitX, limitX);
      target.z = clamp(drag.targetZ + dy * 0.035, lastZ - 1.5, 2.0);
    } else {
      yaw = clamp(drag.yaw - dx * 0.004, -0.7, 0.7);
      pitch = clamp(drag.pitch + dy * 0.003, -0.08, 0.38);
    }
    request();
  });
  canvas.addEventListener("pointerup", (event) => {
    if (!drag || event.pointerId !== drag.pointerId || event.button !== 0) return;
    const wasMoved = drag.moved, detail = drag.detail;
    drag = null; host.classList.remove("dragging");
    if (wasMoved) return;
    if (detail) host.dispatchEvent(new CustomEvent("rack:select", { detail }));
  });
  const cancelDrag = (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    drag = null; host.classList.remove("dragging");
  };
  canvas.addEventListener("pointercancel", cancelDrag);
  canvas.addEventListener("lostpointercapture", cancelDrag);
  canvas.addEventListener("wheel", (event) => {
    event.preventDefault();
    distance = clamp(distance + Math.sign(event.deltaY) * 1.1, 9.5, 26);
    request();
  }, { passive: false });
  document.getElementById("rack-reset")?.addEventListener("click", () => {
    target.set(0, 2.1, -5.2); yaw = 0.04; pitch = 0.11; distance = 19.2; request();
  });
  new ResizeObserver(() => request()).observe(host);
  canvas.addEventListener("webglcontextlost", (event) => { event.preventDefault(); stale = true; });
  canvas.addEventListener("webglcontextrestored", () => request());

  return { build, select, request };
}
