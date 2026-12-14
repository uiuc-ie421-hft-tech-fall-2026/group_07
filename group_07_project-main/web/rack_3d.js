import * as THREE from "./vendor/three.module.min.js";

// A small, self-contained WebGL room. Only the highlighted server is pickable;
// the other cabinets are context for the aisle, not configured targets.
document.addEventListener("DOMContentLoaded", () => {
  const host = document.querySelector(".rack-scene");
  if (!host) return;

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "low-power" });
  } catch (error) {
    console.warn("3D rack unavailable; showing the accessible rack view", error);
    return;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.5;
  host.prepend(renderer.domElement);
  renderer.domElement.setAttribute("aria-label", "3D data center aisle; drag to look, scroll to move, click the lit server");

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0a111a);
  scene.fog = new THREE.Fog(0x0a111a, 19, 47);
  const camera = new THREE.PerspectiveCamera(57, 1, 0.1, 75);
  const metal = new THREE.MeshStandardMaterial({ color: 0x354657, metalness: 0.72, roughness: 0.46 });
  const edge = new THREE.MeshStandardMaterial({ color: 0x526476, metalness: 0.62, roughness: 0.42 });
  const dark = new THREE.MeshStandardMaterial({ color: 0x101923, metalness: 0.35, roughness: 0.68 });
  const tile = new THREE.MeshStandardMaterial({ color: 0x1a2733, metalness: 0.22, roughness: 0.83 });
  const wall = new THREE.MeshStandardMaterial({ color: 0x14202c, roughness: 0.9, side: THREE.DoubleSide });
  const lightStrip = new THREE.MeshBasicMaterial({ color: 0xc4e9ff, toneMapped: false });
  const cable = new THREE.MeshStandardMaterial({ color: 0x435666, metalness: 0.45, roughness: 0.7 });
  const unitBox = new THREE.BoxGeometry(1, 1, 1);

  function box(parent, material, w, h, d, x, y, z) {
    const mesh = new THREE.Mesh(unitBox, material);
    mesh.scale.set(w, h, d);
    mesh.position.set(x, y, z);
    parent.add(mesh);
    return mesh;
  }
  function panelTexture(active, selected = false) {
    const canvas = document.createElement("canvas");
    canvas.width = 512; canvas.height = 128;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = selected ? "#861d31" : active ? "#392430" : "#172430";
    ctx.fillRect(0, 0, 512, 128);
    ctx.strokeStyle = selected ? "#ff7886" : active ? "#ae6069" : "#3b4d5e";
    ctx.lineWidth = 6; ctx.strokeRect(3, 3, 506, 122);
    ctx.fillStyle = selected ? "#250d16" : "#0b111a";
    ctx.fillRect(72, 24, 255, 80);
    ctx.fillStyle = selected ? "#c66672" : "#526575";
    for (let i = 0; i < 43; i++) ctx.fillRect(77 + i * 5.7, 29, 2, 70);
    ctx.font = "bold 26px monospace";
    ctx.fillStyle = selected ? "#ffffff" : active ? "#f3cdd1" : "#96a9b7";
    ctx.fillText(active ? "SERVER 01" : "EMPTY", 346, 75);
    ctx.fillStyle = active ? "#61eba6" : "#536879";
    ctx.beginPath(); ctx.arc(48, 64, 7, 0, Math.PI * 2); ctx.fill();
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.anisotropy = Math.min(renderer.capabilities.getMaxAnisotropy(), 4);
    return texture;
  }
  const standardPanel = new THREE.MeshBasicMaterial({ map: panelTexture(false), side: THREE.DoubleSide });
  const activePanel = new THREE.MeshBasicMaterial({ map: panelTexture(true), side: THREE.DoubleSide });
  const selectedPanel = new THREE.MeshBasicMaterial({ map: panelTexture(true, true), side: THREE.DoubleSide });
  const panelGeometry = new THREE.PlaneGeometry(1.95, 0.51);
  let activeFace;

  // The raised floor, two equipment rows, cable trays and overhead lights make
  // the aisle a navigable 3D room rather than a flat rack illustration.
  box(scene, tile, 14, 0.12, 33, 0, -0.08, -5.7);
  const grid = new THREE.GridHelper(32, 32, 0x496071, 0x304453);
  grid.position.set(0, 0.002, -5.7); grid.material.transparent = true; grid.material.opacity = 0.44;
  scene.add(grid);
  box(scene, wall, 0.12, 5.7, 33, -7, 2.8, -5.7);
  box(scene, wall, 0.12, 5.7, 33, 7, 2.8, -5.7);
  box(scene, dark, 14, 0.18, 33, 0, 5.65, -5.7);
  box(scene, edge, 13.8, 4.9, 0.2, 0, 2.55, -21.8);
  box(scene, dark, 2.6, 3.7, 0.07, 0, 1.87, -21.65);
  box(scene, edge, 0.08, 0.08, 32, -5.5, 4.85, -5.7);
  box(scene, edge, 0.08, 0.08, 32, 5.5, 4.85, -5.7);
  for (let z = 4; z >= -20; z -= 4) {
    box(scene, edge, 11, 0.09, 0.09, 0, 5.05, z);
    box(scene, lightStrip, 1.1, 0.035, 2.2, 0, 5.48, z);
    const lamp = new THREE.PointLight(0xb4deff, 15, 12, 1.8);
    lamp.position.set(0, 5.25, z); scene.add(lamp);
  }
  for (const side of [-1, 1]) {
    box(scene, cable, 0.48, 0.12, 31, side * 5.8, 4.67, -5.7);
    for (let z = 3; z >= -19; z -= 2.2) {
      box(scene, edge, 0.07, 4.5, 0.07, side * 6.3, 2.3, z);
    }
  }
  scene.add(new THREE.HemisphereLight(0x9bc4e6, 0x26313a, 2.2));
  for (const x of [-3.3, 3.3]) {
    const fill = new THREE.PointLight(0x89b8df, 7, 11);
    fill.position.set(x, 3.1, 5.2); scene.add(fill);
  }
  const redLamp = new THREE.PointLight(0xf04b63, 0, 4);
  redLamp.position.set(3.4, 2.2, 1.9); scene.add(redLamp);

  function addRack(x, z, connected) {
    const rack = new THREE.Group(); rack.position.set(x, 0, z); scene.add(rack);
    box(rack, metal, 2.35, 4.75, 1.6, 0, 2.375, 0);
    box(rack, dark, 2.13, 4.4, 0.06, 0, 2.38, 0.805);
    for (const railX of [-1.1, 1.1]) box(rack, edge, 0.11, 4.55, 1.68, railX, 2.39, 0);
    box(rack, edge, 2.32, 0.11, 1.7, 0, 4.69, 0);
    box(rack, edge, 2.32, 0.16, 1.7, 0, 0.09, 0);
    for (let slot = 0; slot < 6; slot++) {
      const y = 0.6 + slot * 0.65;
      const active = connected && slot === 2;
      box(rack, dark, 2.0, 0.55, 1.32, 0, y, 0.06);
      const face = new THREE.Mesh(panelGeometry, active ? activePanel : standardPanel);
      face.position.set(0, y, 0.855); rack.add(face);
      if (active) activeFace = face;
    }
    box(rack, edge, 1.7, 0.2, 0.035, 0, 4.43, 0.833);
    return rack;
  }
  for (const z of [1.5, -3.1, -7.7, -12.3]) {
    addRack(-3.55, z, false);
    addRack(3.55, z, z === 1.5);
  }

  const raycaster = new THREE.Raycaster();
  const mouse = new THREE.Vector2();
  const target = new THREE.Vector3(0, 2.1, -5.2);
  let yaw = 0.04, pitch = 0.11, distance = 19.2;
  let drag = null;
  let selected = false;
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const pressed = new Set();
  const moveKeys = new Set(["w", "a", "s", "d"]);
  document.addEventListener("keydown", (event) => {
    if (!moveKeys.has(event.key.toLowerCase()) ||
        /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "") ||
        document.activeElement?.isContentEditable || host.closest("[hidden]") || host.classList.contains("two-d")) return;
    pressed.add(event.key.toLowerCase());
    event.preventDefault();
  });
  document.addEventListener("keyup", (event) => pressed.delete(event.key.toLowerCase()));
  window.addEventListener("blur", () => pressed.clear());
  host.addEventListener("rack:mode", () => pressed.clear());
  function setCamera() {
    camera.position.set(target.x + Math.sin(yaw) * Math.cos(pitch) * distance,
      target.y + Math.sin(pitch) * distance,
      target.z + Math.cos(yaw) * Math.cos(pitch) * distance);
    camera.lookAt(target);
  }
  function render() {
    const width = host.clientWidth, height = host.clientHeight;
    if (!width || !height) return;
    if (renderer.domElement.width !== Math.floor(width * renderer.getPixelRatio()) ||
        renderer.domElement.height !== Math.floor(height * renderer.getPixelRatio())) {
      renderer.setSize(width, height, false);
      camera.aspect = width / height; camera.updateProjectionMatrix();
    }
    setCamera();
    renderer.render(scene, camera);
  }
  function hitActive(event) {
    const bounds = renderer.domElement.getBoundingClientRect();
    mouse.set((event.clientX - bounds.left) / bounds.width * 2 - 1,
      -(event.clientY - bounds.top) / bounds.height * 2 + 1);
    raycaster.setFromCamera(mouse, camera);
    return raycaster.intersectObject(activeFace, false).length > 0;
  }
  function selectServer() {
    selected = true;
    activeFace.material = selectedPanel;
    redLamp.intensity = 12;
    render();
  }
  host.addEventListener("rack:selected", selectServer);
  renderer.domElement.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    drag = { x: event.clientX, y: event.clientY, yaw, pitch,
      targetX: target.x, targetZ: target.z, shift: event.shiftKey, moved: false };
    renderer.domElement.setPointerCapture(event.pointerId);
    host.classList.add("dragging");
  });
  renderer.domElement.addEventListener("pointermove", (event) => {
    if (!drag) {
      renderer.domElement.style.cursor = hitActive(event) ? "pointer" : "grab";
      return;
    }
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 5) drag.moved = true;
    if (!drag.moved) return;
    if (drag.shift) {
      target.x = clamp(drag.targetX - dx * 0.018, -2.4, 2.4);
      target.z = clamp(drag.targetZ + dy * 0.035, -13, -1);
    } else {
      yaw = clamp(drag.yaw - dx * 0.004, -0.7, 0.7);
      pitch = clamp(drag.pitch + dy * 0.003, -0.08, 0.38);
    }
    render();
  });
  renderer.domElement.addEventListener("pointerup", (event) => {
    if (!drag) return;
    const wasMoved = drag.moved;
    drag = null; host.classList.remove("dragging");
    if (!wasMoved && hitActive(event)) host.dispatchEvent(new CustomEvent("rack:select"));
  });
  renderer.domElement.addEventListener("pointercancel", () => { drag = null; host.classList.remove("dragging"); });
  renderer.domElement.addEventListener("wheel", (event) => {
    event.preventDefault();
    distance = clamp(distance + Math.sign(event.deltaY) * 1.1, 9.5, 24);
    render();
  }, { passive: false });
  document.getElementById("rack-reset")?.addEventListener("click", () => {
    target.set(0, 2.1, -5.2); yaw = 0.04; pitch = 0.11; distance = 19.2; render();
  });
  const resize = new ResizeObserver(render);
  resize.observe(host);
  let lastFrame = performance.now();
  function animate(now) {
    const dt = Math.min((now - lastFrame) / 1000, 0.05);
    lastFrame = now;
    if (pressed.size && !host.closest("[hidden]") && !host.classList.contains("two-d")) {
      const forward = Number(pressed.has("w")) - Number(pressed.has("s"));
      const side = Number(pressed.has("d")) - Number(pressed.has("a"));
      const scale = 4.2 * dt / (Math.hypot(forward, side) || 1);
      target.x = clamp(target.x + (-Math.sin(yaw) * forward + Math.cos(yaw) * side) * scale, -2.4, 2.4);
      target.z = clamp(target.z + (-Math.cos(yaw) * forward - Math.sin(yaw) * side) * scale, -14, -1);
      render();
    }
    requestAnimationFrame(animate);
  }
  requestAnimationFrame(animate);
  renderer.domElement.addEventListener("webglcontextlost", (event) => {
    event.preventDefault(); host.classList.remove("webgl");
  });
  render();
  host.classList.add("webgl");
});
