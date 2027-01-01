// Lazy 3D rack: three.js (703 KiB, 178 KiB gzipped) is only needed once the 3D walk is on screen.
// rack.js calls window.kvmLoadRack3d() when it shows the configured 3D view (not on Dashboard or performance mode);
// the first call imports rack_3d.js, later calls return the same promise. rack_3d.js must then
// start from an exported init() (or check document.readyState), not wait for DOMContentLoaded,
// and index.html drops its <script type="module" src="rack_3d.js">.
window.kvmLoadRack3d = (() => {
  let loading = null;
  return () => (loading ||= import("./rack_3d.js?v=grid2"));
})();

document.addEventListener("DOMContentLoaded", async () => {
  let sessionUser = null;
  // ==========================================
  // 0. AUTH GATE (Feature 4) — redirect before KVM init
  // ==========================================
  try {
    // poll.js shares this read with the status and fan modules, which ask for it at the same time.
    if (window.kvmPoll) {
      try {
        sessionUser = await window.kvmPoll.getJson("/api/auth/me");
      } catch (error) {
        if (error.status === 401) {
          location.replace("/login.html?next=" + encodeURIComponent(location.pathname || "/"));
          return;
        }
        if (!error.status) throw error;
      }
    } else {
      const meRes = await fetch("/api/auth/me", { credentials: "same-origin" });
      if (meRes.status === 401) {
        location.replace("/login.html?next=" + encodeURIComponent(location.pathname || "/"));
        return;
      }
      if (meRes.ok) sessionUser = await meRes.json();
    }
  } catch (e) {
    console.warn("Auth check failed, continuing (server may be down):", e);
  }

  // ==========================================
  // 0b. ELEMENTS & INITIALIZATION
  // ==========================================

  // --- Video & Capture ---
  const videoEl = document.getElementById("video");
  const captureArea = document.getElementById("capture-area");
  const captureStatus = document.getElementById("capture-status");
  const scrollSensitivitySlider = document.getElementById("scroll-sensitivity-slider");
  const scrollSensitivityValue = document.getElementById("scroll-sensitivity-value");
  const invertScrollCheckbox = document.getElementById("invert-scroll");
  const absolutePointerCheckbox = document.getElementById("absolute-pointer");
  const absolutePointerNote = document.getElementById("absolute-pointer-note");
  const keyboardLeds = document.getElementById("keyboard-leds");
   
  // --- Panel Controls ---
  const togglePanelBtn = document.getElementById("toggle-panel");
  const closePanelBtn = document.getElementById("close-panel");
  const controlPanel = document.getElementById("control-panel");
  const panelOverlay = document.getElementById("panel-overlay");
  const sessionUserLabel = document.getElementById("session-user");
  const logoutBtn = document.getElementById("logout-btn");
  // Viewers may watch but not change anything; the server refuses them either way.
  const canControl = !sessionUser || sessionUser.role === "admin" || sessionUser.role === "operator";
  if (sessionUserLabel && sessionUser && typeof sessionUser.user === "string") {
    const role = typeof sessionUser.role === "string" ? ` (${sessionUser.role})` : "";
    sessionUserLabel.textContent = `${sessionUser.user}${role}`;
  }
  if (logoutBtn) logoutBtn.addEventListener("click", async () => {
    logoutBtn.disabled = true;
    try {
      const response = await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      location.replace("/login.html");
    } catch (error) {
      logoutBtn.disabled = false;
      if (sessionUserLabel) sessionUserLabel.textContent = `Sign out failed: ${error.message}`;
    }
  });
   
  // --- USB Manager Elements ---
  const fileInput = document.getElementById("fileInput");
  const uploadBtn = document.getElementById("upload-btn");
  const uploadStatus = document.getElementById("uploadStatus");
  const fileList = document.getElementById("fileList");
  const ejectBtn = document.getElementById("eject-btn");

  // --- Network Boot Elements (separate from USB virtual media) ---
  const bootImageList = document.getElementById("boot-image-list");
  const bootSourceStatus = document.getElementById("boot-source-status");
  const bootRefreshBtn = document.getElementById("refresh-boot-images");
  const netbootToggleBtn = document.getElementById("netboot-toggle");
  const bootCurrentImage = document.getElementById("boot-current-image");
  const bootClearSelectionBtn = document.getElementById("boot-clear-selection");
  const netbootServiceStatus = document.getElementById("netboot-service-status");
  const netbootServiceDetails = document.getElementById("netboot-service-details");
  const usbProfileStatus = document.getElementById("usb-profile-status");
  const usbProfileDetails = document.getElementById("usb-profile-details");
  const bootUploadForm = document.getElementById("boot-upload-form");
  const bootUrlForm = document.getElementById("boot-url-form");
  const bootIscsiForm = document.getElementById("boot-iscsi-form");
  const bootIpxeForm = document.getElementById("boot-ipxe-form");
  const bootLocalForm = document.getElementById("boot-local-form");
  const bootLocalFileSelect = document.getElementById("boot-local-filename");
   
  // --- System Elements ---
  const ipDisplay = document.getElementById("ip-display");
  const connectionStatus = document.getElementById("connection-status");
  const statusIndicator = document.querySelector(".status-indicator");
   
  // --- Network Drive Elements ---
  const refreshBtn = document.getElementById("refresh-drives");
  const mountBtn = document.getElementById("mount-drive");
  const unmountBtn = document.getElementById("unmount-drive");
  const driveSelect = document.getElementById("drive-select");
  const driveStatus = document.getElementById("drive-status");
  const driveAvailability = document.getElementById("drive-availability");
   
  // --- Client Command Elements ---
  const clientCmdWin = document.getElementById("client-cmd-win");
  const clientCmdLinux = document.getElementById("client-cmd-linux");
  const copyBtnWin = document.getElementById("copy-cmd-win");
  const copyBtnLinux = document.getElementById("copy-cmd-linux");

  if (!videoEl || !captureArea) {
    console.error("Required DOM elements not found.");
    return;
  }

  // --- State ---
  let invertScroll = false;
  let captureEnabled = false;
  // Why the hub's keyboard and mouse may not be used now (they would reach another machine), or "".
  let captureBlocked = "";
  // Redraws the capture hint; set once the keyboard and mouse code below has started.
  let refreshCaptureStatus = () => {};
  let pointerInCaptureArea = false;
  let mouseButtons = 0;
  // Absolute pointer: the target's cursor goes where the browser's is over the
  // video, without pointer lock. Only the input emulator has such a device.
  let absolutePointer = false;
  let absolutePosition = null;
  let scrollSensitivity = 0.01;
  let serverIp = location.hostname;

  const EXIT_COMBO = { code: "KeyP", ctrl: true, alt: true, shift: true };

  // ==========================================
  // 1. PANEL CONTROLS
  // ==========================================
   
  function openPanel() {
    controlPanel.classList.add("open");
    panelOverlay.classList.add("active");
  }

  function closePanel() {
    controlPanel.classList.remove("open");
    panelOverlay.classList.remove("active");
  }

  if (togglePanelBtn) {
    togglePanelBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      openPanel();
    });
  }
   
  if (closePanelBtn) {
    closePanelBtn.addEventListener("click", closePanel);
  }

  if (panelOverlay) {
    panelOverlay.addEventListener("click", closePanel);
  }

  // ==========================================
  // 2. SYSTEM Logic (power controls live in power_controls.js)
  // ==========================================

  async function fetchServerIp() {
    try {
      const res = await fetch("/api/ip");
      if (res.ok) {
        const data = await res.json();
        if (ipDisplay) ipDisplay.innerText = data.ip;
        serverIp = data.ip;
        console.log("Discovered Server IP:", serverIp);
        return true;
      }
    } catch (e) {
      console.error("Could not fetch IP:", e);
    }
    return false;
  }

  function updateClientCommands() {
    const url = `wss://${location.host}/ws/client`;
    const options = `--server ${url} --token-file hub-token.txt --ca-file hub-ca.crt`;
    if (clientCmdWin) {
      clientCmdWin.textContent = `usb_client.exe ${options}`;
      
    }
    if (clientCmdLinux) {
      clientCmdLinux.textContent = `sudo usb_client ${options}`;
    }
  }

  // Copy command functions. A second click while the checkmark shows must not
  // take the checkmark for the button's own icon, so the icon is kept once.
  const copyFeedback = new WeakMap();
  async function copyToClipboard(text, button) {
    try {
      await navigator.clipboard.writeText(text);
      let feedback = copyFeedback.get(button);
      if (feedback) clearTimeout(feedback.timer);
      else copyFeedback.set(button, feedback = { html: button.innerHTML });
      button.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>';
      button.style.color = 'var(--success)';
      feedback.timer = setTimeout(() => {
        copyFeedback.delete(button);
        button.innerHTML = feedback.html;
        button.style.color = '';
      }, 2000);
    } catch (err) {
      console.error("Copy failed:", err);
      alert("Failed to copy command");
    }
  }

  if (copyBtnWin && clientCmdWin) {
    copyBtnWin.addEventListener("click", () => {
      copyToClipboard(clientCmdWin.textContent, copyBtnWin);
    });
  }

  if (copyBtnLinux && clientCmdLinux) {
    copyBtnLinux.addEventListener("click", () => {
      copyToClipboard(clientCmdLinux.textContent, copyBtnLinux);
    });
  }

  // ==========================================
  // 3. VIDEO / WHEP Logic
  // ==========================================
  let whepRetryTimer = null;
  let currentPeerConnection = null;
  let whepFailures = 0;
  let whepWaitingForVisible = false;
  let serverIpKnown = false;
  let whepGeneration = 0;
  const bmcFrame = document.getElementById("bmc-video");
  const bmcVideoNote = document.getElementById("bmc-video-note");
  const videoSource = document.getElementById("video-source");
  const bmcServerSelect = document.getElementById("bmc-server");
  const bmcServerLabel = document.getElementById("bmc-server-label");
  const stagePanel = document.getElementById("stage-empty");
  let videoSourcePreference = videoSource?.value || "auto";
  let whepConnected = false;
  let whepStartedAt = 0;
  let stageTimer = null;
  const STAGE_GRACE_MS = 5000;
  const consoleVisible = () => {
    const view = document.getElementById("console-view");
    return !view || !view.hidden;
  };

  function stopWhep() {
    whepGeneration += 1;
    if (whepRetryTimer) clearTimeout(whepRetryTimer);
    whepRetryTimer = null;
    whepWaitingForVisible = false;
    if (currentPeerConnection) currentPeerConnection.close();
    currentPeerConnection = null;
    whepConnected = false;
    videoEl.srcObject = null;
  }

  // --- Which server the console shows ---
  // rack.js names it in the URL fragment (#console=x10); a plain #console is the IP-KVM console's
  // own machine. kvm-bmc-video serves every ATEN BMC and lists them at /bmc-video-servers; a bridge
  // that cannot list them is asked for its default only, as before. Capture video and the hub's
  // keyboard and mouse reach the machine the IP-KVM is cabled to, so they are used for a named
  // server only when the rack layout marks it as that machine.
  const SERVER_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;  // bmc-targets.ini names
  let bmcList;                 // {servers: [{name, viewOnly}], default} once listed; null when not listed
  let bmcListing = null;       // the listing request in flight
  const bmcChecks = new Map(); // BMC server ("" for the bridge's default) -> {state, detail, at, tries}
  const bmcCheckRunning = new Map();  // BMC server -> its readiness request in flight
  let bmcRecheckTimer = null;
  let bmcFrameServer = null;   // the server the loaded console page shows ("" for the default)
  let bmcProgress = "";        // how far the loaded console page got before the first full frame
  let bmcWatchdog = null;
  let rackMachine = window.rackConsoleMachine;  // {machine, loaded} from rack.js, until then undefined
  let captureDevice = null;    // the hub's capture_device from console:status (null: not known)
  let captureVideo = null;     // video_health from the same event: mode and freshness, not the local probe
  let captureHardware = null;  // hardware block from the same event
  // VID02: one eligibility answer drives every capture decision below. The local device probe
  // alone never decides — in remote mode there is no local device by design.
  function captureInfo() {
    if (typeof captureEligibility !== "function") {
      return { state: "unknown", available: captureDevice !== false, mode: null, detail: "" };
    }
    return captureEligibility(captureVideo, captureHardware);
  }
  let shownTarget;             // the target the console last set itself up for
  let selection = 0;           // bumps on every change of target, so a late answer for an earlier one is dropped

  function consoleTarget() {
    const match = /^#console=(.*)$/.exec(location.hash || "");
    if (!match) return null;
    let name = null;
    try { name = decodeURIComponent(match[1]); } catch { name = null; }
    return name && SERVER_NAME.test(name) ? name : null;
  }

  // What the console does for the selected target. bmc is the BMC server whose video it shows
  // ("" for the bridge's default), or null with bmcWhy; capture says whether capture video and the
  // hub's keyboard and mouse belong to this target, or captureWhy.
  function consolePlan() {
    const target = consoleTarget();
    const plan = { target, bmc: null, viewOnly: false, bmcWhy: "", capture: true, captureWhy: "" };
    if (bmcList === undefined) plan.bmcWhy = "listing BMC servers…";
    else if (bmcList === null) {
      if (target) plan.bmcWhy = "the BMC video service did not list its servers";
      else plan.bmc = "";
    } else {
      const server = bmcList.servers.find((entry) => entry.name === (target || bmcList.default));
      if (server) { plan.bmc = server.name; plan.viewOnly = server.viewOnly; }
      else if (target) plan.bmcWhy = `${target} has no BMC video on this hub`;
      else if (bmcList.servers.length) plan.bmcWhy = "several BMC servers and no default: pick one";
      else plan.bmcWhy = "no BMC server offers video";
    }
    if (target && target !== rackMachine?.machine) {
      plan.capture = false;
      const machine = rackMachine?.machine;
      plan.captureWhy = rackMachine === undefined ? "Checking which server the hub's HDMI capture is cabled to…"
        : !rackMachine.loaded ? `The rack layout did not load, so it is not known whether the hub's HDMI capture is cabled to ${target}`
        : `The hub's HDMI capture and keyboard are cabled to ${machine && machine !== "@console" ? machine : "another machine"}, not ${target}`;
    }
    return plan;
  }

  async function listBmcServers() {
    if (bmcList !== undefined) return;
    if (!bmcListing) bmcListing = (async () => {
      try {
        const response = await fetch("/bmc-video-servers", { credentials: "same-origin" });
        const data = response.ok ? await response.json() : null;
        bmcList = data && Array.isArray(data.servers) ? {
          servers: data.servers.filter((entry) => typeof entry?.name === "string" && SERVER_NAME.test(entry.name))
            .map((entry) => ({ name: String(entry.name), viewOnly: entry.view_only === true })),
          default: typeof data.default === "string" && SERVER_NAME.test(data.default) &&
            data.servers.some(entry => entry?.name === data.default) ? data.default : null,
        } : null;
      } catch {
        bmcList = null;
      }
      bmcListing = null;
      renderServerPicker();
    })();
    await bmcListing;
  }

  async function checkBmc(name) {
    const url = name ? `/bmc-video-ready?server=${encodeURIComponent(name)}` : "/bmc-video-ready";
    let check;
    try {
      const response = await fetch(url, { credentials: "same-origin" });
      if (response.ok) check = { state: "available" };
      else {
        const text = response.status === 503 ? await response.text().catch(() => "") : "";
        check = /^Still checking/.test(text) ? { state: "checking" }
          : { state: "unavailable", detail: `the BMC did not answer the hub's check (HTTP ${response.status})` };
      }
    } catch {
      check = { state: "unavailable", detail: "the hub did not answer" };
    }
    check.at = new Date();
    return check;
  }

  // The bridge answers "still checking" while a slow BMC login runs: ask again a few times.
  function scheduleBmcRecheck(name) {
    const check = bmcChecks.get(name);
    if (bmcRecheckTimer || !check || check.tries >= 5) return;
    const mine = selection;
    bmcRecheckTimer = setTimeout(() => {
      bmcRecheckTimer = null;
      if (mine === selection && consoleVisible()) startVideo();
    }, 3000);
  }

  // Capture video starts first. The BMC console loads hidden beside it and replaces it only once
  // it reports a drawn frame or a sleeping display; when it reports busy or failed, capture video
  // comes back. Each load of the console page gets a number in its URL fragment, and only the
  // current load's reports count, so a late report from a page already unloaded changes nothing.
  let bmcLoad = 0;

  function bmcNote(message) {
    if (!bmcVideoNote) return;
    bmcVideoNote.textContent = message || "";
    bmcVideoNote.hidden = !message;
  }

  // The console page reports each step ("connecting", "connected") and gives up by itself on a BMC
  // that does not answer (45 s) or draw (20 s). A page silent for this long has stopped (its
  // script did not load, say): the console then says so instead of "connecting…" for good.
  const BMC_SILENT_MS = 60000;
  function watchBmcFrame() {
    clearTimeout(bmcWatchdog);
    const load = bmcLoad;
    bmcWatchdog = setTimeout(() => {
      bmcWatchdog = null;
      if (load === bmcLoad && bmcFrameServer !== null && !window.__bmcVideoSource) {
        backToCapture("failed", "the BMC console page stopped answering");
      }
    }, BMC_SILENT_MS);
  }

  function loadBmcFrame(plan) {
    bmcLoad += 1;
    const query = new URLSearchParams();
    if (plan.bmc) query.set("server", plan.bmc);
    if (plan.viewOnly) query.set("view_only", "1");
    const text = query.toString();
    bmcFrame.src = `/bmc-console.html${text ? `?${text}` : ""}#${bmcLoad}`;
    // console_frames.js names this server when it shares the frame.
    bmcFrame.setAttribute("data-server", plan.bmc);
    bmcFrameServer = plan.bmc;
    bmcProgress = "";
    watchBmcFrame();
  }

  async function startVideo() {
    if (!consoleVisible()) return;
    const mine = selection;
    if (!window.__bmcVideoSource && !currentPeerConnection) startWhep();
    if (videoSourcePreference === "capture") { renderStage(); return; }
    await listBmcServers();
    if (mine !== selection) return;
    const plan = consolePlan();
    if (plan.bmc === null) {
      bmcNote(`BMC video: ${plan.bmcWhy}${plan.capture ? "; capture selected." : "."}`);
      renderStage();
      return;
    }
    let check = bmcChecks.get(plan.bmc);
    if (!check || check.state === "checking") {
      // Calls that overlap (a hash change and the rack view's event) share one request.
      let running = bmcCheckRunning.get(plan.bmc);
      if (!running) {
        const name = plan.bmc;
        const tries = (check?.tries || 0) + 1;
        running = checkBmc(name).then((answer) => {
          answer.tries = tries;
          bmcChecks.set(name, answer);
          bmcCheckRunning.delete(name);
          return answer;
        });
        bmcCheckRunning.set(name, running);
      }
      renderStage();
      check = await running;
      if (mine !== selection) return;
    }
    if (check.state !== "available") {
      bmcNote(check.state === "checking" ? "Still checking the BMC iKVM…" :
        `BMC video unavailable${plan.capture ? "; capture selected." : "."}`);
      if (check.state === "checking") scheduleBmcRecheck(plan.bmc);
      renderStage();
      return;
    }
    if (!consoleVisible() || videoSourcePreference === "capture" || !bmcFrame) return;
    if (bmcFrameServer !== plan.bmc || !bmcFrame.src || bmcFrame.src === "about:blank") loadBmcFrame(plan);
    renderStage();
  }

  function showBmcVideo() {
    bmcNote("");
    const plan = consolePlan();
    window.__bmcVideoSource = true;
    window.__bmcVideoViewOnly = plan.viewOnly;
    document.dispatchEvent(new CustomEvent("bmc:source"));
    stopWhep();
    stopCapture();
    document.body.classList.add("bmc-video-active");
    bmcFrame.hidden = false;
    if (connectionStatus) connectionStatus.innerText = bmcFrameServer ? `BMC console · ${bmcFrameServer}` : "BMC console";
    const ipDisplay = document.getElementById("ip-display");
    if (ipDisplay) ipDisplay.textContent = location.host;
    document.getElementById("video-health-status")?.setAttribute("hidden", "");
    if (captureStatus) captureStatus.textContent = plan.viewOnly
      ? `View only: keyboard and mouse do not reach ${bmcFrameServer || "this server"}`
      : "Keyboard and mouse are handled by the BMC console";
    renderStage();
  }

  function unloadBmcVideo() {
    // console_frames.js keeps the last picture for the dashboard before the page goes.
    if (window.__bmcVideoSource && bmcFrameServer !== null) document.dispatchEvent(new CustomEvent("bmc:closing"));
    clearTimeout(bmcWatchdog);
    bmcWatchdog = null;
    bmcProgress = "";
    if (bmcFrame) {
      bmcFrame.src = "about:blank";
      bmcFrame.hidden = true;
      bmcFrame.setAttribute("data-server", "");
    }
    bmcFrameServer = null;
    document.body.classList.remove("bmc-video-active");
    if (window.__bmcVideoSource) {
      window.__bmcVideoSource = false;
      window.__bmcVideoViewOnly = false;
      document.dispatchEvent(new CustomEvent("bmc:source"));
      refreshCaptureStatus();
    }
  }

  // The BMC cannot show video here (another viewer holds it, or its console never drew):
  // capture video takes the screen back, when it shows this target, until the page is reloaded.
  // detail is the console page's reason, when it has one.
  function backToCapture(reason, detail) {
    const plan = consolePlan();
    const why = detail || (reason === "busy" ? "someone else has this BMC's console open" :
      reason === "no-frame" ? "it connected but sent no picture" : "the connection dropped");
    if (bmcFrameServer !== null) bmcChecks.set(bmcFrameServer, { state: "unavailable", reason, detail: why, at: new Date() });
    unloadBmcVideo();
    bmcNote(`BMC video unavailable: ${why}${plan.capture ? "; capture selected." : "."}`);
    document.getElementById("video-health-status")?.removeAttribute("hidden");
    if (consoleVisible() && !currentPeerConnection) startWhep();
    renderStage();
  }

  window.addEventListener("message", (event) => {
    if (!bmcFrame || event.source !== bmcFrame.contentWindow || event.origin !== location.origin) return;
    const data = event.data;
    if (data?.type !== "bmc-video" || data.load !== String(bmcLoad)) return;
    if (bmcFrame.src === "about:blank" || !consoleVisible()) return;
    // "asleep": the BMC answers but the host display has no signal. Show the console anyway,
    // since its Wake button (or any key) is how the operator brings the picture back.
    const detail = typeof data.detail === "string" ? data.detail.slice(0, 120) : "";
    if (["active", "asleep"].includes(data.state) && videoSourcePreference !== "capture") {
      clearTimeout(bmcWatchdog);
      bmcWatchdog = null;
      showBmcVideo();
    } else if (["busy", "failed", "no-frame"].includes(data.state)) backToCapture(data.state, detail);
    else if (["connecting", "connected", "partial"].includes(data.state)) {
      bmcProgress = data.state;
      watchBmcFrame();
      renderStage();
    }
  });

  function captureAllowed() {
    return !captureBlocked && !window.__bmcVideoSource && consoleVisible();
  }

  function stopCapture() {
    // Stop at once: leaving pointer lock is reported later, and input would flow until then.
    if (captureEnabled) disableCapture();
    if (document.pointerLockElement === captureArea) document.exitPointerLock();
  }

  // Capture video and the hub's keyboard and mouse stay off while they would reach a machine
  // other than the selected one.
  function applyCaptureAccess(plan = consolePlan()) {
    captureBlocked = plan.capture ? "" : plan.captureWhy;
    captureArea.classList.toggle("input-blocked", !!captureBlocked);
    if (captureBlocked) {
      stopWhep();
      stopCapture();
    }
    refreshCaptureStatus();
  }

  // A new target: drop the BMC viewer of the last one, and start over.
  function selectionChanged() {
    selection += 1;
    shownTarget = consoleTarget();
    if (bmcRecheckTimer) { clearTimeout(bmcRecheckTimer); bmcRecheckTimer = null; }
    const plan = consolePlan();
    if (bmcFrameServer !== null && bmcFrameServer !== plan.bmc) unloadBmcVideo();
    bmcNote("");
    applyCaptureAccess(plan);
    renderServerPicker();
    if (consoleVisible()) startVideo();
    else renderStage();
  }
  function followTarget() {
    if (consoleTarget() !== shownTarget) selectionChanged();
    else if (consoleVisible()) startVideo();
  }

  function renderServerPicker() {
    if (!bmcServerSelect) return;
    const servers = bmcList?.servers || [];
    const target = consoleTarget();
    const choices = servers.map(server => [server.name, server.viewOnly ? server.name + " (view only)" : server.name]);
    // The empty route is a source, never another BMC. Keep bare links usable without
    // silently changing the machine receiving keyboard or mouse input.
    const noCapture = !captureInfo().available && servers.length > 0;
    if (!noCapture || !target) {
      const label = noCapture ? (bmcList.default ? "Default BMC · " + bmcList.default : "Choose a server")
        : bmcList?.default ? "Hub capture / default BMC" : "Hub capture";
      choices.unshift(["", label]);
    }
    if (target && !servers.some((server) => server.name === target)) choices.push([target, `${target} (no BMC video)`]);
    bmcServerSelect.replaceChildren(...choices.map(([value, text]) => {
      const option = document.createElement("option");
      option.value = value;
      option.disabled = !value && noCapture;
      option.textContent = text;
      return option;
    }));
    bmcServerSelect.value = target || "";
    if (bmcServerLabel) bmcServerLabel.hidden = !target && (servers.length === 0 || (servers.length === 1 && !!bmcList.default));
  }

  // The empty stage says what the console is trying to show, and why nothing is shown yet.
  function renderStage() {
    if (!stagePanel) return;
    const plan = consolePlan();
    // Capture gets a few seconds to connect before the stage calls itself empty, so a normal
    // page load does not flash the panel.
    const connecting = plan.capture && !whepConnected && whepFailures === 0 && captureInfo().available &&
      Date.now() - whepStartedAt < STAGE_GRACE_MS;
    if (connecting && !stageTimer) stageTimer = setTimeout(() => { stageTimer = null; renderStage(); }, STAGE_GRACE_MS);
    const showing = window.__bmcVideoSource || (plan.capture && whepConnected) || connecting;
    stagePanel.hidden = showing || !consoleVisible();
    if (stagePanel.hidden) return;
    const set = (id, text) => { const node = document.getElementById(id); if (node) node.textContent = text; };
    const machine = rackMachine?.machine;
    const mapped = machine && machine !== "@console" ? machine : null;
    set("stage-target", plan.target || (!captureInfo().available ? plan.bmc || "No server selected" : mapped || "Hub capture"));
    const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);
    const lead = (text) => text.replace(/^the /, "The ");  // server names keep their case
    const whose = plan.bmc ? `${plan.bmc}'s` : "the default server's";
    const sources = [];
    if (videoSourcePreference !== "capture" && plan.bmc !== null) {
      sources.push(`${whose} BMC video${plan.viewOnly ? " (view only)" : ""}`);
    }
    if (plan.capture) sources.push("the hub's HDMI capture");
    set("stage-source", lead(sources.join(", ")) || "None");
    // In plain words: how far the BMC video got, or why it cannot be shown.
    const check = plan.bmc === null ? null : bmcChecks.get(plan.bmc);
    set("stage-check", videoSourcePreference === "capture" ? "Not used: you chose Capture as the source"
      : plan.bmc === null ? capital(plan.bmcWhy)
      : !check ? `Checking that ${whose} BMC video is reachable…`
      : check.state === "checking" ? `Still waiting for ${whose} BMC to answer…`
      : check.reason === "no-frame" ? `Connected, but ${check.detail}. Try again.`
      : check.state !== "available" ? `Couldn't connect at ${check.at ? check.at.toLocaleTimeString() : "?"}: ${check.detail || "no answer"}`
      : bmcFrameServer !== plan.bmc ? `${lead(whose)} BMC video is reachable`
      : bmcProgress === "partial" ? "Receiving partial updates. Waiting for a complete frame…"
      : bmcProgress === "connected" ? "Connected. Waiting up to 20 seconds for the first video frame…"
      : `Connecting to ${whose} BMC video…`);
    set("stage-capture", !plan.capture ? plan.captureWhy
      : !captureInfo().available ? captureInfo().detail
      : whepConnected ? "Connected"
      : `Not connected (${connectionStatus?.innerText || "waiting"})`);
  }

  document.getElementById("stage-retry")?.addEventListener("click", () => {
    // Ask the bridge again for its servers and this one's readiness, and reconnect capture.
    bmcList = undefined;
    bmcChecks.clear();
    unloadBmcVideo();
    whepFailures = 0;
    stopWhep();
    selectionChanged();
  });

  videoSource?.addEventListener("change", () => {
    videoSourcePreference = videoSource.value;
    bmcNote("");
    if (videoSourcePreference === "capture") {
      unloadBmcVideo();
      if (consoleVisible() && !currentPeerConnection) startWhep();
      renderStage();
    } else {
      // Retry readiness and a fresh viewer when the operator asks for BMC again.
      const plan = consolePlan();
      if (plan.bmc !== null) bmcChecks.delete(plan.bmc);
      startVideo();
    }
  });

  bmcServerSelect?.addEventListener("change", () => {
    const name = bmcServerSelect.value;
    location.hash = name && SERVER_NAME.test(name) ? `#console=${encodeURIComponent(name)}` : "#console";
    followTarget();
  });

  window.addEventListener("hashchange", followTarget);

  document.addEventListener("rack:console-machine", (event) => {
    const next = event.detail || { machine: null, loaded: false };
    // rack.js tells this after every layout redraw; only a change matters here.
    if (rackMachine && next.machine === rackMachine.machine && next.loaded === rackMachine.loaded) return;
    rackMachine = next;
    const plan = consolePlan();
    applyCaptureAccess(plan);
    if (consoleVisible() && plan.capture && !window.__bmcVideoSource && !currentPeerConnection) startWhep();
    renderStage();
  });

  document.addEventListener("console:status", (event) => {
    const observation = event.detail?.observation;
    const device = observation?.hardware?.capture_device;
    // The probe is only one input to eligibility now: capture can flip available or gone with
    // the device node unchanged (a remote pipeline configuring, frames starting or stopping),
    // so the picker follows the eligibility answer itself.
    const previouslyAvailable = captureInfo().available;
    captureDevice = typeof device === "boolean" ? device : null;
    captureVideo = observation?.video_health || null;
    captureHardware = observation?.hardware || null;
    if (previouslyAvailable !== captureInfo().available) renderServerPicker();
    renderStage();
  });

  document.addEventListener("rack:view", () => {
    if (consoleVisible()) followTarget();
    else {
      stopWhep();
      unloadBmcVideo();
      stopCapture();
      renderStage();
    }
  });

  // Retry a lost stream at 1 s, 2 s, 4 s … up to 30 s, and not at all while the
  // browser tab is hidden, so a target that is off costs almost nothing.
  function scheduleWhepRetry() {
    if (!consoleVisible()) return;
    if (whepRetryTimer) return;  // "disconnected" then "failed" is one loss, not two
    const delay = Math.min(1000 * 2 ** whepFailures, 30000);
    whepFailures += 1;
    whepRetryTimer = setTimeout(() => {
      whepRetryTimer = null;
      if (document.hidden || !consoleVisible()) whepWaitingForVisible = true;
      else startWhep();
    }, delay);
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden || !whepWaitingForVisible) return;
    whepWaitingForVisible = false;
    startWhep();
  });

  async function startWhep() {
    if (!consoleVisible() || captureBlocked) return;
    if (document.hidden) { whepWaitingForVisible = true; return; }
    const generation = ++whepGeneration;
    whepStartedAt = Date.now();
    // Clear any existing retry timer
    if (whepRetryTimer) {
      clearTimeout(whepRetryTimer);
      whepRetryTimer = null;
    }

    // Close existing peer connection if any
    if (currentPeerConnection) {
      currentPeerConnection.close();
      currentPeerConnection = null;
    }

    try {
      if (connectionStatus) connectionStatus.innerText = "Connecting...";

      // The hub's address does not change between retries; look it up once.
      if (!serverIpKnown) serverIpKnown = await fetchServerIp();
      if (generation !== whepGeneration) return;

      const pc = new RTCPeerConnection();
      currentPeerConnection = pc;

      pc.ontrack = (ev) => {
        if (generation !== whepGeneration) return;
        if (videoEl.srcObject !== ev.streams[0]) {
          videoEl.srcObject = ev.streams[0];
        }
      };
       
      pc.onconnectionstatechange = () => {
        if (generation !== whepGeneration) return;
        console.log("WebRTC state:", pc.connectionState);
        if (pc.connectionState === "connected") {
          if (connectionStatus) connectionStatus.innerText = "Connected";
          if (statusIndicator) statusIndicator.classList.add("connected");
          whepFailures = 0;
          whepConnected = true;
          renderStage();
          // Clear retry timer on successful connection
          if (whepRetryTimer) {
            clearTimeout(whepRetryTimer);
            whepRetryTimer = null;
          }
        } else if (pc.connectionState === "disconnected" || pc.connectionState === "failed") {
          if (connectionStatus) connectionStatus.innerText = "Disconnected";
          if (statusIndicator) statusIndicator.classList.remove("connected");
          whepConnected = false;
          renderStage();
          scheduleWhepRetry();
        }
      };
       
      pc.addTransceiver("video", { direction: "recvonly" });

      const offer = await pc.createOffer();
      if (generation !== whepGeneration) return;
      await pc.setLocalDescription(offer);

      const whepUrl = "/whep/hdmi/whep";
      console.log("Connecting WHEP to:", whepUrl);

      const res = await fetch(whepUrl, {
        method: "POST",
        body: offer.sdp,
        headers: { "Content-Type": "application/sdp" },
      });
      if (generation !== whepGeneration) return;

      if (!res.ok) throw new Error(`WHEP error ${res.status}`);

      const answerSdp = await res.text();
      await pc.setRemoteDescription({ type: "answer", sdp: answerSdp });
      console.log("WHEP connected");
    } catch (err) {
      if (generation !== whepGeneration) return;
      console.error("WHEP failed:", err);
      if (connectionStatus) connectionStatus.innerText = "Connection failed";
      if (statusIndicator) statusIndicator.classList.remove("connected");
      whepConnected = false;
      renderStage();
      scheduleWhepRetry();
    }
  }

  selectionChanged();

  // ==========================================
  // 4. USB MANAGER Logic (LOCAL FILES)
  // ==========================================

  async function loadFiles() {
    try {
      const res = await fetch("/api/files");
      // A failed request (401, 500) has an error object, not a list: say so
      // rather than show an empty list.
      const files = await res.json().catch(() => null);
      if (!res.ok || !Array.isArray(files)) {
        throw new Error((files && (files.message || files.error)) || `HTTP ${res.status}`);
      }

      fileList.innerHTML = "";
      if (!files.length) {
        fileList.innerHTML = '<li class="media-item loading">No images uploaded yet</li>';
        return;
      }

      files.forEach((file) => {
        const li = document.createElement("li");
        li.className = "media-item";

        const nameSpan = document.createElement("span");
        nameSpan.className = "media-item-name";
        nameSpan.textContent = file;

        const actions = document.createElement("div");
        actions.className = "media-item-actions";

        const mountBtn = document.createElement("button");
        mountBtn.className = "btn btn-primary btn-sm";
        mountBtn.textContent = "Mount";
        mountBtn.onclick = (e) => {
          e.stopPropagation();
          mountLocalImage(file);
        };

        const delBtn = document.createElement("button");
        delBtn.className = "btn btn-sm";
        delBtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>';
        delBtn.title = "Delete File";
        delBtn.onclick = (e) => {
          e.stopPropagation();
          deleteFile(file);
        };

        actions.appendChild(mountBtn);
        actions.appendChild(delBtn);

        li.appendChild(nameSpan);
        li.appendChild(actions);
        fileList.appendChild(li);
      });
    } catch (e) {
      console.error("Error loading files:", e);
      fileList.innerHTML = "";
      const li = document.createElement("li");
      li.className = "media-item loading";
      li.textContent = `Error loading files: ${e.message || e}`;
      fileList.appendChild(li);
    }
  }

  async function mountLocalImage(filename) {
    try {
      const res = await fetch("/api/mount_file", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename }),
      });

      const data = await res.json().catch(() => ({}));
      const done = filename === "" ? "Drive ejected" : "Mounted: " + (data.mounted || filename);

      if (res.ok) {
        showStatus(done, "success");
      } else if (data.error === "input_offline") {
        // The media did change; only the keyboard and mouse are missing.
        showStatus(`${done}, but the keyboard and mouse did not come back`, "error");
      } else {
        const failed = filename === "" ? "Eject failed" : "Mount failed";
        showStatus(`${failed}: ${data.message || data.error || `HTTP ${res.status}`}`, "error");
      }
    } catch (e) {
      showStatus("Error: " + e, "error");
    }
  }

  async function deleteFile(filename) {
    if (!confirm(`Are you sure you want to delete "${filename}"?`)) return;

    try {
      const res = await fetch("/api/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename }),
      });

      if (res.ok) {
        showStatus("File deleted", "success");
        loadFiles();
      } else {
        const err = await res.json().catch(() => ({}));
        showStatus(`Error deleting file: ${err.message || err.error || `HTTP ${res.status}`}`, "error");
      }
    } catch (e) {
      showStatus("Connection error: " + e, "error");
    }
  }

  let statusTimer = null;

  function showStatus(message, type, duration = 3000) {
    if (uploadStatus) {
      clearTimeout(statusTimer);
      uploadStatus.textContent = message;
      uploadStatus.className = `status-message ${type}`;
      if (duration > 0) {
        statusTimer = setTimeout(() => {
          uploadStatus.textContent = "";
          uploadStatus.className = "status-message";
        }, duration);
      }
    }
  }

  const MAX_UPLOAD_BYTES = 10 * 1024 * 1024 * 1024;

  if (!canControl) {
    for (const button of [uploadBtn, ejectBtn]) {
      if (button) {
        button.disabled = true;
        button.title = "Viewers cannot change media";
      }
    }
  }

  if (uploadBtn && fileInput) {
    uploadBtn.onclick = async (e) => {
      e.stopPropagation();
      if (uploadBtn.disabled) return;

      const file = fileInput.files[0];
      if (!file) {
        showStatus("Please select an ISO or IMG file first", "error");
        return;
      }
      if (!/\.(iso|img)$/i.test(file.name)) {
        showStatus("Please select an ISO or IMG file", "error");
        return;
      }
      if (file.name.length > 255 ||
          !/^[A-Za-z0-9][A-Za-z0-9 ._-]*$/.test(file.name) ||
          file.name.includes("..")) {
        showStatus("Use a filename starting with a letter or number, containing only ASCII letters, numbers, spaces, dots, underscores or hyphens (255 characters maximum; no '..')", "error");
        return;
      }
      if (file.size === 0) {
        showStatus("The selected file is empty", "error");
        return;
      }
      if (file.size > MAX_UPLOAD_BYTES) {
        showStatus("The maximum upload size is 10 GiB", "error");
        return;
      }

      showStatus("Uploading... please wait", "", 0);
      uploadBtn.disabled = true;
      fileInput.disabled = true;

      try {
        const form = new FormData();
        form.append("file", file, file.name);
        const res = await fetch("/api/upload", {
          method: "POST",
          // Let the browser set the multipart boundary and Content-Length.
          body: form,
        });
        const data = await res.json().catch(() => null);

        if (!res.ok) {
          throw new Error((data && data.message) || `Server returned HTTP ${res.status}`);
        }
        if (!data || data.status !== "ok") {
          throw new Error("Server returned an invalid upload response");
        }

        showStatus("Upload complete!", "success");
        fileInput.value = "";
        loadFiles();
      } catch (e) {
        showStatus("Upload failed: " + e.message, "error");
      } finally {
        uploadBtn.disabled = false;
        fileInput.disabled = false;
      }
    };
  }

  if (ejectBtn) {
    ejectBtn.onclick = (e) => {
      e.stopPropagation();
      mountLocalImage("");
    };
  }

  // ==========================================
  // 4A. NETWORK BOOT Catalog and Selection
  // ==========================================

  let bootImages = [];
  let bootCatalogError = "";
  // kvm-web found its boot catalog damaged and did not load it, so the next PXE boot is unknown.
  let bootCatalogUnloaded = false;
  let selectedBootImageId = null;
  let bootMessageTimer = null;
  let configuredImageRoot = "";
  let netbootEnabled = false;
  let netbootApplying = false;

  async function requestBootJson(url, options = {}) {
    const response = await fetch(url, options);
    let data = null;
    try {
      data = await response.json();
    } catch (e) {
      // Some error responses do not contain JSON.
    }
    if (!response.ok) {
      const apiMessage = data && typeof data === "object"
        ? (data.message || data.detail || data.error)
        : null;
      const message = typeof apiMessage === "string" ? apiMessage : `Request failed (${response.status})`;
      throw new Error(message);
    }
    return data;
  }

  function setBootSourceStatus(message, type = "") {
    if (!bootSourceStatus) return;
    if (bootMessageTimer) {
      clearTimeout(bootMessageTimer);
      bootMessageTimer = null;
    }
    bootSourceStatus.textContent = message;
    bootSourceStatus.className = `status-message${type ? ` ${type}` : ""}`;
    if (type === "success") {
      bootMessageTimer = setTimeout(() => {
        bootSourceStatus.textContent = "";
        bootSourceStatus.className = "status-message";
        bootMessageTimer = null;
      }, 5000);
    }
  }

  function sourceLabel(source) {
    const labels = { upload: "Uploaded", url: "HTTP(S)", local: "Pi storage", iscsi: "iSCSI", ipxe: "iPXE script" };
    return Object.prototype.hasOwnProperty.call(labels, source)
      ? labels[source]
      : (source ? String(source) : "Unknown source");
  }

  function formatImageSize(size) {
    if (typeof size === "string" && size.trim()) return size;
    const bytes = Number(size);
    if (!Number.isFinite(bytes) || bytes < 0) return "";
    if (bytes < 1024) return `${bytes} B`;
    const units = ["KB", "MB", "GB", "TB"];
    let value = bytes / 1024;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) {
      value /= 1024;
      unit += 1;
    }
    return `${value.toFixed(value >= 10 ? 0 : 1)} ${units[unit]}`;
  }

  function imageIsAvailable(image) {
    const availability = typeof image?.availability === "string" ? image.availability.toLowerCase() : "";
    return image?.available !== false && availability !== "missing" && availability !== "unavailable";
  }

  function renderLocalFiles(files) {
    if (!bootLocalFileSelect) return;
    const validFiles = files.filter((file) => file && typeof file.filename === "string" && file.filename);
    bootLocalFileSelect.replaceChildren();
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = validFiles.length ? "Select a file on the Pi…" : "No unregistered files found";
    placeholder.disabled = validFiles.length > 0;
    placeholder.selected = true;
    bootLocalFileSelect.appendChild(placeholder);
    for (const file of validFiles) {
      const option = document.createElement("option");
      option.value = file.filename;
      const size = formatImageSize(file.size);
      option.textContent = size ? `${file.filename} · ${size}` : file.filename;
      bootLocalFileSelect.appendChild(option);
    }
    if (bootLocalFileSelect.options.length === 1) {
      placeholder.disabled = true;
    }
  }

  function renderBootImages() {
    if (!bootImageList) return;
    bootImageList.replaceChildren();
    if (bootCatalogError) {
      const errorItem = document.createElement("li");
      errorItem.className = "media-item loading boot-image-error";
      errorItem.textContent = bootCatalogError;
      bootImageList.appendChild(errorItem);
      return;
    }
    if (!bootImages.length) {
      const empty = document.createElement("li");
      empty.className = "media-item loading";
      empty.textContent = "No network boot images in the catalog yet";
      bootImageList.appendChild(empty);
      return;
    }

    for (const image of bootImages) {
      const item = document.createElement("li");
      item.className = "media-item boot-image-item";
      const selected = image.id !== undefined && image.id !== null && String(image.id) === String(selectedBootImageId);
      if (selected) item.classList.add("boot-image-selected");

      const info = document.createElement("div");
      info.className = "boot-image-info";
      const name = document.createElement("span");
      name.className = "media-item-name";
      name.textContent = image.name || image.filename || "Unnamed image";
      info.appendChild(name);

      const metadata = document.createElement("span");
      metadata.className = "boot-image-metadata";
      const details = [sourceLabel(image.source)];
      const sizeText = image.source === "ipxe" ? "" : formatImageSize(image.size);
      if (sizeText) details.push(sizeText);
      if (image.filename && image.filename !== image.name) details.push(image.filename);
      if (image.availability === "unverified") details.push("Reachability unverified");
      metadata.textContent = details.join(" · ");
      info.appendChild(metadata);

      if (!imageIsAvailable(image)) {
        const availability = document.createElement("span");
        availability.className = "boot-image-unavailable";
        availability.textContent = typeof image.availability === "string" ? image.availability : "Unavailable";
        info.appendChild(availability);
      }

      const actions = document.createElement("div");
      actions.className = "media-item-actions boot-image-actions";
      const selectButton = document.createElement("button");
      selectButton.className = selected ? "btn btn-secondary btn-sm" : "btn btn-primary btn-sm";
      selectButton.type = "button";
      selectButton.textContent = selected ? "Selected" : "Use for PXE";
      selectButton.disabled = selected || image.id === undefined || image.id === null || !imageIsAvailable(image);
      selectButton.setAttribute("aria-label", `Use ${image.name || image.filename || "image"} for PXE boot`);
      selectButton.addEventListener("click", () => selectBootImage(image.id, selectButton));
      actions.appendChild(selectButton);

      item.append(info, actions);
      bootImageList.appendChild(item);
    }
  }

  async function loadBootCatalog() {
    if (!bootImageList) return;
    try {
      const data = await requestBootJson("/api/boot-images");
      bootCatalogError = data?.catalogStatus === "degraded" ? "Boot catalog not loaded, so its images are not listed" : "";
      bootImages = Array.isArray(data?.images) ? data.images : [];
      renderLocalFiles(Array.isArray(data?.localFiles) ? data.localFiles : []);
      renderBootImages();
    } catch (error) {
      bootImages = [];
      renderLocalFiles([]);
      bootCatalogError = `Could not load network boot catalog: ${error.message}`;
      renderBootImages();
      console.error("Could not load network boot catalog:", error);
    }
  }

  function renderCurrentBootImage(image) {
    if (!bootCurrentImage) return;
    if (!image) {
      selectedBootImageId = null;
      bootCurrentImage.textContent = bootCatalogUnloaded ? "Unknown (boot catalog not loaded)" : "No image selected";
    } else {
      selectedBootImageId = image.id ?? null;
      const label = image.name || image.filename || "Image selected";
      bootCurrentImage.textContent = image.source ? `${label} · ${sourceLabel(image.source)}` : label;
    }
    if (bootClearSelectionBtn) bootClearSelectionBtn.hidden = !selectedBootImageId;
    renderBootImages();
  }

  async function clearBootImageSelection(button) {
    if (button) button.disabled = true;
    setBootSourceStatus("Restoring local-disk boot…");
    try {
      await requestBootJson("/api/boot/clear", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      renderCurrentBootImage(null);
      setBootSourceStatus("Next PXE boot uses the local disk.", "success");
      await Promise.allSettled([loadBootCatalog(), loadNetbootStatus()]);
    } catch (error) {
      setBootSourceStatus(`Could not restore local-disk boot: ${error.message}`, "error");
      console.error("Could not clear the network boot selection:", error);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function loadCurrentBootImage() {
    try {
      const data = await requestBootJson("/api/boot/current");
      renderCurrentBootImage(data?.image || null);
    } catch (error) {
      if (bootCurrentImage) bootCurrentImage.textContent = `Could not load selection: ${error.message}`;
      console.error("Could not load current network boot image:", error);
    }
  }

  async function loadNetbootStatus() {
    if (!netbootServiceStatus || !netbootServiceDetails) return;
    netbootServiceStatus.textContent = "Checking…";
    netbootServiceStatus.classList.remove("connected");
    try {
      const data = await requestBootJson("/api/netboot");
      const enabled = data?.enabled === true;
      netbootEnabled = enabled;
      const applying = data?.controlStatus === "applying";
      netbootApplying = applying;
      netbootServiceStatus.textContent = applying ? "Applying…" : enabled ? "Configured" : "Disabled";
      netbootServiceStatus.classList.toggle("connected", enabled);
      if (netbootToggleBtn) {
        netbootToggleBtn.disabled = applying;
        netbootToggleBtn.textContent = enabled ? "Disable netboot" : "Enable netboot";
      }
      configuredImageRoot = typeof data?.imageRoot === "string" ? data.imageRoot : "";
      const details = [];
      if (data?.host) details.push(`Host: ${data.host}`);
      if (data?.imageCount !== undefined && data?.imageCount !== null) details.push(`Images: ${data.imageCount}`);
      if (data?.menuUrl) details.push(`iPXE menu: ${data.menuUrl}`);
      if (configuredImageRoot) details.push(`Pi image directory: ${configuredImageRoot}`);
      if (enabled) details.unshift("Check kvm-netboot service for live DHCP/TFTP status");
      if (data?.controlStatus === "failed") details.unshift(data.controlError || "Netboot service change failed");
      const catalogUnloaded = data?.catalogStatus === "degraded";
      if (catalogUnloaded) {
        details.unshift(`Boot catalog not loaded (${data.catalogError || "see the kvm-web log"}): it is kept unchanged, ` +
                        "PXE clients get the previous menu, and catalog changes are refused until it is repaired and kvm-web restarts");
      }
      if (catalogUnloaded !== bootCatalogUnloaded) {
        bootCatalogUnloaded = catalogUnloaded;
        if (selectedBootImageId === null) renderCurrentBootImage(null);
      }
      netbootServiceDetails.textContent = details.join(" · ") || "Network boot is disabled.";
      return data;
    } catch (error) {
      netbootServiceStatus.textContent = "Unavailable";
      netbootServiceDetails.textContent = `Could not load service status: ${error.message}`;
      if (netbootToggleBtn) netbootToggleBtn.disabled = true;
      console.error("Could not load netboot service status:", error);
      throw error;
    }
  }

  async function toggleNetboot() {
    if (!netbootToggleBtn) return;
    const desired = !netbootEnabled;
    const verb = desired ? "enable PXE/DHCP on the configured isolated boot interface" : "disable PXE/DHCP";
    if (!confirm(`Do you want to ${verb}?`)) return;
    netbootToggleBtn.disabled = true;
    setBootSourceStatus(desired ? "Enabling network boot…" : "Disabling network boot…");
    try {
      await requestBootJson("/api/netboot", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: desired }),
      });
      for (let attempt = 0; attempt < 30; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, 1000));
        const state = await loadNetbootStatus();
        if (state?.controlStatus === "succeeded") {
          setBootSourceStatus(`Network boot ${desired ? "enabled" : "disabled"}.`, "success");
          return;
        }
        if (state?.controlStatus === "failed") throw new Error(state.controlError || "Service change failed");
      }
      throw new Error("Service change is still running; refresh status shortly");
    } catch (error) {
      setBootSourceStatus(`Could not change network boot: ${error.message}`, "error");
      await loadNetbootStatus().catch(() => {});
    } finally {
      netbootToggleBtn.disabled = netbootApplying;
    }
  }

  async function refreshBootData() {
    await Promise.allSettled([loadBootCatalog(), loadCurrentBootImage(), loadNetbootStatus(), loadUsbProfile()]);
  }

  async function loadUsbProfile() {
    if (!usbProfileStatus || !usbProfileDetails) return;
    try {
      const data = await requestBootJson("/api/usb/profile");
      const names = { kvm: "KVM + media", netboot: "KVM + NCM", full: "KVM + media + NCM", custom: "Custom composition" };
      usbProfileStatus.textContent = names[data.profile] || "Unavailable";
      if (data.profile === "custom") {
        const unmanaged = Array.isArray(data.unmanaged_functions) && data.unmanaged_functions.length
          ? data.unmanaged_functions.join(", ") : "unknown functions";
        usbProfileDetails.textContent = `Unmanaged USB functions are active (${unmanaged}). Profile switching refuses to mutate this custom composition; use explicit gadget reinitialization after operator review.`;
      } else {
        usbProfileDetails.textContent = data.actions_enabled
          ? "Profile switching is enabled. The target's USB enumeration and network boot still need verification."
          : "Profile switching is disabled. The target's USB enumeration and network boot still need verification.";
      }
    } catch (error) {
      usbProfileStatus.textContent = "Unavailable";
      usbProfileDetails.textContent = `Could not read USB profile: ${error.message}`;
    }
  }

  async function selectBootImage(id, button) {
    if (id === undefined || id === null || id === "") return;
    if (button) button.disabled = true;
    setBootSourceStatus("Setting the image for the next PXE boot…");
    try {
      const data = await requestBootJson("/api/boot/select", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      renderCurrentBootImage(data?.current || null);
      setBootSourceStatus("Network boot image selected.", "success");
      await Promise.allSettled([loadBootCatalog(), loadNetbootStatus()]);
    } catch (error) {
      setBootSourceStatus(`Could not select image: ${error.message}`, "error");
      console.error("Could not select network boot image:", error);
    } finally {
      if (button) button.disabled = false;
      renderBootImages();
    }
  }

  function formValue(form, name) {
    const field = form?.elements.namedItem(name);
    return field && typeof field.value === "string" ? field.value.trim() : "";
  }

  function formButton(form) {
    return form?.querySelector('button[type="submit"]') || null;
  }

  async function uploadBootImageInChunks(file, name) {
    if (file.size <= 0) throw new Error("The selected file is empty.");

    const start = await requestBootJson("/api/boot-images/upload/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename: file.name, name: name || file.name, size: file.size }),
    });
    const uploadId = typeof start?.uploadId === "string" ? start.uploadId : "";
    const requestedChunkSize = Number(start?.chunkSize);
    if (!uploadId || !Number.isSafeInteger(requestedChunkSize) || requestedChunkSize < 1) {
      throw new Error("The server returned an invalid upload session.");
    }
    const chunkSize = Math.min(requestedChunkSize, 1024 * 1024);
    let offset = 0;

    while (offset < file.size) {
      const end = Math.min(offset + chunkSize, file.size);
      const chunk = file.slice(offset, end);
      const query = new URLSearchParams({ uploadId, offset: String(offset) });
      const received = await requestBootJson(`/api/boot-images/upload/chunk?${query.toString()}`, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: chunk,
      });
      const nextOffset = Number(received?.received);
      if (!Number.isSafeInteger(nextOffset) || nextOffset !== end) {
        throw new Error("The server did not confirm the complete image chunk.");
      }
      offset = nextOffset;
      const percent = Math.floor((offset / file.size) * 100);
      setBootSourceStatus(`Uploading disk image… ${percent}% (${formatImageSize(offset)} of ${formatImageSize(file.size)})`);
    }

    if (offset !== file.size) throw new Error("The uploaded image size did not match the selected file.");
    return requestBootJson("/api/boot-images/upload/complete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ uploadId }),
    });
  }

  async function importBootImage(form, payload) {
    const button = formButton(form);
    if (button) button.disabled = true;
    setBootSourceStatus("Adding image to the network boot catalog…");
    try {
      const data = await requestBootJson("/api/boot-images/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const imageName = data?.image?.name || payload.name || "Image";
      setBootSourceStatus(`${imageName} added to the catalog.`, "success");
      form.reset();
      await Promise.allSettled([loadBootCatalog(), loadNetbootStatus()]);
    } catch (error) {
      setBootSourceStatus(`Could not add image: ${error.message}`, "error");
      console.error("Could not import network boot image:", error);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function waitForUrlImport(job) {
    if (!job || job.id === undefined || job.id === null || job.id === "") {
      throw new Error("The server did not return an import job ID.");
    }
    const jobId = encodeURIComponent(String(job.id));
    let currentJob = job;
    while (true) {
      const state = typeof currentJob.status === "string" ? currentJob.status.toLowerCase() : "";
      if (state === "completed") {
        if (!currentJob.image) throw new Error("The download completed without an image record.");
        return currentJob.image;
      }
      if (state === "failed") {
        throw new Error(typeof currentJob.error === "string" ? currentJob.error : "The server could not download this image.");
      }
      if (state !== "downloading") {
        throw new Error(`The server returned an unexpected import status${state ? `: ${state}` : ""}.`);
      }

      const received = Number(currentJob.received);
      const progress = Number.isFinite(received) && received >= 0
        ? `${formatImageSize(received)} received`
        : "download in progress";
      setBootSourceStatus(`Downloading online image… ${progress}`);

      await new Promise((resolve) => setTimeout(resolve, 1000));
      const result = await requestBootJson(`/api/boot-images/import/${jobId}`);
      if (!result?.job) throw new Error("The server returned no import job status.");
      currentJob = result.job;
    }
  }

  async function importBootUrlImage(form, payload) {
    const button = formButton(form);
    if (button) button.disabled = true;
    setBootSourceStatus("Starting online image download…");
    try {
      const result = await requestBootJson("/api/boot-images/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      let image = result?.image || null;
      if (!image && result?.job) image = await waitForUrlImport(result.job);
      if (!image) throw new Error("The server did not return an imported image.");

      setBootSourceStatus(`${image.name || payload.name || "Online image"} added to the catalog.`, "success");
      form.reset();
      await Promise.allSettled([loadBootCatalog(), loadNetbootStatus()]);
    } catch (error) {
      setBootSourceStatus(`Could not import URL: ${error.message}`, "error");
      console.error("Could not import online network boot image:", error);
    } finally {
      if (button) button.disabled = false;
    }
  }

  if (bootUploadForm) {
    bootUploadForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const fileInput = document.getElementById("boot-upload-file");
      const name = formValue(bootUploadForm, "name");
      const file = fileInput?.files?.[0];
      if (!file) {
        setBootSourceStatus("Choose a disk image file to upload.", "error");
        return;
      }
      const button = formButton(bootUploadForm);
      if (button) button.disabled = true;
      setBootSourceStatus("Preparing image upload…");
      try {
        const data = await uploadBootImageInChunks(file, name);
        setBootSourceStatus(`${data?.image?.name || name || file.name} uploaded to the catalog.`, "success");
        bootUploadForm.reset();
        await Promise.allSettled([loadBootCatalog(), loadNetbootStatus()]);
      } catch (error) {
        setBootSourceStatus(`Could not upload image: ${error.message}`, "error");
        console.error("Could not upload network boot image:", error);
      } finally {
        if (button) button.disabled = false;
      }
    });
  }

  if (bootUrlForm) {
    bootUrlForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const rawUrl = formValue(bootUrlForm, "url");
      let parsedUrl;
      try {
        parsedUrl = new URL(rawUrl);
      } catch (error) {
        setBootSourceStatus("Enter a valid HTTP or HTTPS image URL.", "error");
        return;
      }
      if (parsedUrl.protocol !== "http:" && parsedUrl.protocol !== "https:") {
        setBootSourceStatus("Image URL must use HTTP or HTTPS.", "error");
        return;
      }
      let suggestedName = parsedUrl.pathname.split("/").filter(Boolean).pop() || parsedUrl.hostname;
      try { suggestedName = decodeURIComponent(suggestedName); } catch (error) { /* Keep encoded name. */ }
      importBootUrlImage(bootUrlForm, {
        source: "url",
        name: formValue(bootUrlForm, "name") || suggestedName,
        url: parsedUrl.href,
      });
    });
  }

  if (bootIscsiForm) {
    bootIscsiForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const target = formValue(bootIscsiForm, "target");
      if (!/^iscsi:/i.test(target)) {
        setBootSourceStatus("Enter an iPXE iSCSI target URI beginning with iscsi:.", "error");
        return;
      }
      importBootImage(bootIscsiForm, {
        source: "iscsi",
        name: formValue(bootIscsiForm, "name") || target,
        target,
      });
    });
  }

  if (bootIpxeForm) {
    bootIpxeForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const url = formValue(bootIpxeForm, "url");
      const name = formValue(bootIpxeForm, "name");
      if (!/^https?:\/\/[A-Za-z0-9.:-]+\/[A-Za-z0-9/_-]*[A-Za-z0-9_-]\.ipxe$/.test(url)) {
        setBootSourceStatus("Enter a plain HTTP(S) .ipxe URL without credentials, queries, or command characters.", "error");
        return;
      }
      if (!name) {
        setBootSourceStatus("Name the boot script.", "error");
        return;
      }
      importBootImage(bootIpxeForm, { source: "ipxe", name, url });
    });
  }

  if (bootLocalForm) {
    bootLocalForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const filename = formValue(bootLocalForm, "filename");
      if (!filename || filename === "." || filename === ".." || /[\\/]/.test(filename)) {
        setBootSourceStatus("Select a file from the Pi storage list.", "error");
        return;
      }
      const name = formValue(bootLocalForm, "name") || filename;
      importBootImage(bootLocalForm, { source: "local", name, filename });
    });
  }

  if (bootRefreshBtn) bootRefreshBtn.addEventListener("click", refreshBootData);
  if (netbootToggleBtn) netbootToggleBtn.addEventListener("click", toggleNetboot);
  if (bootClearSelectionBtn) bootClearSelectionBtn.addEventListener("click", () => clearBootImageSelection(bootClearSelectionBtn));

  // ==========================================
  // 5. HID / WEBSOCKET Logic (RESTORED OLD LOGIC)
  // ==========================================
  const wsProto = location.protocol === "https:" ? "wss://" : "ws://";
  const wsUrl = wsProto + location.host + "/control";
  // The keyboard and mouse socket is reopened after any loss (kvm-web restart,
  // network blip) at 1 s, 2 s, 4 s … up to 30 s, and not while the tab is
  // hidden; otherwise video recovers on its own and input is silently dropped.
  let hid_ws = null;
  let hidInputDown = false;
  let hidFailures = 0;
  let hidRetryTimer = null;
  let hidWaitingForVisible = false;

  function connectHid() {
    hidRetryTimer = null;
    const ws = new WebSocket(wsUrl);
    hid_ws = ws;
    ws.onopen = () => {
      if (hid_ws !== ws) return;
      console.log("WS connected");
      hidFailures = 0;
      // The target may still hold whatever was down when the socket dropped.
      hidModifiers = 0;
      pressedKeys.clear();
      ws.send(JSON.stringify({ type: "keyboard", modifiers: 0, keys: [0, 0, 0, 0, 0, 0] }));
      if (hidInputDown) {
        hidInputDown = false;
        if (!window.__bmcVideoSource) renderCaptureStatus();
      }
    };
    ws.onclose = (ev) => {
      if (hid_ws !== ws) return;
      console.log("WS closed", ev.code, ev.reason);
      hidInputDown = true;
      if (!window.__bmcVideoSource) renderCaptureStatus();
      // Auth rejection on upgrade typically closes without a clean open
      if (ev.code === 1006 || ev.code === 1008) {
        fetch("/api/auth/me", { credentials: "same-origin" }).then((r) => {
          if (r.status === 401) {
            clearTimeout(hidRetryTimer);
            hidRetryTimer = null;
            location.replace("/login.html?next=/");
          }
        }).catch(() => {});
      }
      scheduleHidReconnect();
    };
  }

  function scheduleHidReconnect() {
    if (hidRetryTimer) return;
    const delay = Math.min(1000 * 2 ** hidFailures, 30000);
    hidFailures += 1;
    hidRetryTimer = setTimeout(() => {
      hidRetryTimer = null;
      if (document.hidden) hidWaitingForVisible = true;
      else connectHid();
    }, delay);
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden || !hidWaitingForVisible) return;
    hidWaitingForVisible = false;
    connectHid();
  });

  // A viewer's keyboard and mouse socket is refused, so do not keep retrying it.
  if (canControl) connectHid();
  else hidInputDown = true;
  refreshCaptureStatus = () => { if (!window.__bmcVideoSource) renderCaptureStatus(); };
  if (captureBlocked) refreshCaptureStatus();

  function sendHidEvent(payload) {
    if (hid_ws && hid_ws.readyState === WebSocket.OPEN) {
      hid_ws.send(JSON.stringify(payload));
    }
  }

  function renderCaptureStatus() {
    if (!captureStatus) return;
    captureStatus.classList.toggle("active", captureEnabled);
    if (window.__bmcVideoSource) {
      captureStatus.textContent = window.__bmcVideoViewOnly
        ? `View only: keyboard and mouse do not reach ${bmcFrameServer || "this server"}`
        : "Keyboard and mouse are handled by the BMC console";
      return;
    }
    if (captureBlocked) {
      // The reason names only a bmc-targets.ini name, which cannot hold markup.
      captureStatus.textContent = `Keyboard and mouse off: ${captureBlocked}`;
      return;
    }
    const hint = captureEnabled
      ? '<span style="color: var(--success)">● Capturing</span> · <kbd>Ctrl+Alt+Shift+P</kbd> to exit'
      : '<kbd>Click</kbd> to capture · <kbd>Ctrl+Alt+Shift+P</kbd> to exit';
    captureStatus.innerHTML = hidInputDown
      ? '<span style="color: var(--danger)">● Input disconnected · reconnecting…</span> · ' + hint
      : hint;
  }

  function enableCapture() {
    // A pointer lock asked for before the selection, video source, or view changed may still arrive: give it back.
    if (!captureAllowed()) {
      if (document.pointerLockElement === captureArea) document.exitPointerLock();
      return;
    }
    captureEnabled = true;
    pointerInCaptureArea = true;
    captureArea.classList.add("capturing");
    renderCaptureStatus();
  }

  function disableCapture() {
    captureEnabled = false;
    pointerInCaptureArea = false;
    captureArea.classList.remove("capturing");
    renderCaptureStatus();
    releaseHeldInput();
  }

  // Esc or Alt+Tab ends capture without the target seeing the keyups (they
  // arrive once capture is off), so let go of everything that is down.
  function releaseHeldInput() {
    discardMouseMotion();
    if (mouseButtons !== 0) {
      mouseButtons = 0;
      // The absolute pointer's buttons are its own; a relative release would not lift them.
      sendHidEvent(absolutePointer && absolutePosition
        ? { type: "mouse_abs", buttons: 0, ...absolutePosition }
        : { type: "mouse", buttons: 0, eventType: "mouseup" });
    }
    if (hidModifiers !== 0 || pressedKeys.size) {
      hidModifiers = 0;
      pressedKeys.clear();
      sendHidEvent({ type: "keyboard", modifiers: 0, keys: [0, 0, 0, 0, 0, 0] });
    }
  }

  window.addEventListener("blur", releaseHeldInput);

  // Mouse motion is summed and sent at most every 8 ms (the 125 Hz a USB mouse
  // reports at) instead of one message per browser event, and split into steps
  // the hub's HID report can carry (±127), so fast moves are not cut short.
  const MOUSE_FLUSH_MS = 8;
  const HID_MAX_STEP = 127;
  let pendingMoveX = 0;
  let pendingMoveY = 0;
  let mouseFlushTimer = null;

  function flushMouseMotion() {
    if (mouseFlushTimer) {
      clearTimeout(mouseFlushTimer);
      mouseFlushTimer = null;
    }
    // Whole counts go now; a fractional remainder (high-DPI screens) waits for more motion.
    let dx = Math.trunc(pendingMoveX);
    let dy = Math.trunc(pendingMoveY);
    pendingMoveX -= dx;
    pendingMoveY -= dy;
    while (dx !== 0 || dy !== 0) {
      const stepX = Math.max(-HID_MAX_STEP, Math.min(HID_MAX_STEP, dx));
      const stepY = Math.max(-HID_MAX_STEP, Math.min(HID_MAX_STEP, dy));
      dx -= stepX;
      dy -= stepY;
      sendHidEvent({ type: "mouse", buttons: mouseButtons, eventType: "mousemove", movementX: stepX, movementY: stepY });
    }
  }

  function discardMouseMotion() {
    if (mouseFlushTimer) clearTimeout(mouseFlushTimer);
    mouseFlushTimer = null;
    pendingMoveX = 0;
    pendingMoveY = 0;
  }

  // Where a mouse event falls on the target's screen, 0..32767 on each axis.
  // The video is letterboxed (object-fit: contain); on the bars it is null.
  const ABSOLUTE_MAX = 32767;
  function absolutePointerPosition(e) {
    const rect = videoEl.getBoundingClientRect();
    const width = videoEl.videoWidth || rect.width;
    const height = videoEl.videoHeight || rect.height;
    if (!rect.width || !rect.height || !width || !height) return null;
    const scale = Math.min(rect.width / width, rect.height / height);
    const shownWidth = width * scale;
    const shownHeight = height * scale;
    const fx = (e.clientX - rect.left - (rect.width - shownWidth) / 2) / shownWidth;
    const fy = (e.clientY - rect.top - (rect.height - shownHeight) / 2) / shownHeight;
    if (!(fx >= 0 && fx <= 1 && fy >= 0 && fy <= 1)) return null;
    return { x: Math.round(fx * ABSOLUTE_MAX), y: Math.round(fy * ABSOLUTE_MAX) };
  }

  function flushAbsoluteMotion() {
    if (mouseFlushTimer) clearTimeout(mouseFlushTimer);
    mouseFlushTimer = null;
    if (absolutePosition) sendHidEvent({ type: "mouse_abs", buttons: mouseButtons, ...absolutePosition });
  }

  function setAbsolutePointer(on) {
    if (on === absolutePointer) return;
    // Leave capture first, so nothing stays held on the pointer being switched away from.
    if (document.pointerLockElement === captureArea) document.exitPointerLock();
    if (captureEnabled) disableCapture();
    absolutePointer = on;
    absolutePosition = null;
    if (absolutePointerCheckbox) absolutePointerCheckbox.checked = on;
    captureArea.classList.toggle("absolute", on);
  }

  function isExitCombo(e) {
    return (
      e.code === EXIT_COMBO.code &&
      e.ctrlKey === EXIT_COMBO.ctrl &&
      e.altKey === EXIT_COMBO.alt &&
      e.shiftKey === EXIT_COMBO.shift
    );
  }

  // --- Keyboard Configuration ---
  const HID_MOD = {
    LEFT_CTRL: 0x01,
    LEFT_SHIFT: 0x02,
    LEFT_ALT: 0x04,
    LEFT_GUI: 0x08,
    RIGHT_CTRL: 0x10,
    RIGHT_SHIFT: 0x20,
    RIGHT_ALT: 0x40,
    RIGHT_GUI: 0x80,
  };
   
  const CODE_TO_MODIFIER = {
    ControlLeft: HID_MOD.LEFT_CTRL,
    ShiftLeft: HID_MOD.LEFT_SHIFT,
    AltLeft: HID_MOD.LEFT_ALT,
    MetaLeft: HID_MOD.LEFT_GUI,
    ControlRight: HID_MOD.RIGHT_CTRL,
    ShiftRight: HID_MOD.RIGHT_SHIFT,
    AltRight: HID_MOD.RIGHT_ALT,
    MetaRight: HID_MOD.RIGHT_GUI,
  };

  const CODE_TO_HID_USAGE = {};

  async function loadKeyMappings() {
    try {
      console.log("Loading key mappings...");
      const response = await fetch("hid_mappings.csv");
      if (!response.ok) throw new Error("CSV not found");

      const text = await response.text();
      const lines = text.split(/\r?\n/);

      let count = 0;
      lines.forEach((line) => {
        if (!line || line.startsWith("#") || line.trim() === "") return;
        const parts = line.split(",");
        if (parts.length >= 2) {
          const key = parts[0].trim();
          const usage = parseInt(parts[1].trim());
          if (!isNaN(usage)) {
            CODE_TO_HID_USAGE[key] = usage;
            count++;
          }
        }
      });
      console.log(`Loaded ${count} key mappings from CSV.`);
    } catch (e) {
      console.error("Failed to load key mappings:", e);
      alert("Error loading keymap CSV. Keyboard may not work.");
    }
  }

  loadKeyMappings();

  let hidModifiers = 0;
  const pressedKeys = new Set();

  function updateHidStateFromEvent(e) {
    const isDown = e.type === "keydown";
    const modBit = CODE_TO_MODIFIER[e.code];

    if (modBit) {
      if (isDown) hidModifiers |= modBit;
      else hidModifiers &= ~modBit;
    } else {
      const usage = CODE_TO_HID_USAGE[e.code];
      if (!usage) return null;
      if (isDown) pressedKeys.add(usage);
      else pressedKeys.delete(usage);
    }

    const keysArray = Array.from(pressedKeys).slice(0, 6);
    while (keysArray.length < 6) keysArray.push(0x00);

    return { type: "keyboard", modifiers: hidModifiers, keys: keysArray };
  }

  function handleKey(e) {
    if (isExitCombo(e)) {
      e.preventDefault();
      if (document.pointerLockElement === captureArea) document.exitPointerLock();
      disableCapture();
      return;
    }
    
    // OLD Logic: strictly check captureEnabled here
    if (!captureEnabled || !pointerInCaptureArea) return;

    e.preventDefault();
    const report = updateHidStateFromEvent(e);
    if (report) sendHidEvent(report);
  }

  document.addEventListener("keydown", handleKey);
  document.addEventListener("keyup", handleKey);

  function handleMouse(e) {
    // OLD Logic: strictly check captureEnabled here
    if (!captureEnabled) return;
    if (absolutePointer) {
      handleAbsoluteMouse(e);
      return;
    }

    e.preventDefault();

    if (e.type === "mousemove") {
      pendingMoveX += Number(e.movementX) || 0;
      pendingMoveY += Number(e.movementY) || 0;
      if (!mouseFlushTimer) mouseFlushTimer = setTimeout(flushMouseMotion, MOUSE_FLUSH_MS);
      return;
    }
    // Buttons and wheel go at once, after any motion that came before them.
    flushMouseMotion();
    updateMouseButtons(e);

    const payload = { type: "mouse", buttons: mouseButtons, eventType: e.type };

    if (e.type === "wheel") {
      const wheel = scaledWheel(e);
      payload.deltaX = wheel.deltaX;
      payload.deltaY = wheel.deltaY;
      payload.deltaZ = wheel.deltaZ;
    }

    sendHidEvent(payload);
  }

  // Without pointer lock the browser's own cursor is the pointer: only events
  // over the video count, and motion is sent at most every 8 ms as a position.
  function handleAbsoluteMouse(e) {
    if (!pointerInCaptureArea) return;
    e.preventDefault();
    absolutePosition = absolutePointerPosition(e) || absolutePosition;
    if (!absolutePosition) return;
    if (e.type === "mousemove") {
      if (!mouseFlushTimer) mouseFlushTimer = setTimeout(flushAbsoluteMotion, MOUSE_FLUSH_MS);
      return;
    }
    if (mouseFlushTimer) clearTimeout(mouseFlushTimer);
    mouseFlushTimer = null;
    updateMouseButtons(e);
    const payload = { type: "mouse_abs", buttons: mouseButtons, ...absolutePosition };
    if (e.type === "wheel") payload.deltaY = scaledWheel(e).deltaY;
    sendHidEvent(payload);
  }

  function scaledWheel(e) {
    const sign = invertScroll ? -1 : 1;
    return { deltaX: sign * e.deltaX * scrollSensitivity, deltaY: sign * e.deltaY * scrollSensitivity,
             deltaZ: sign * e.deltaZ * scrollSensitivity };
  }

  function updateMouseButtons(e) {
    if (e.type === "mousedown") {
      if (e.button === 0) mouseButtons |= 0x01;
      else if (e.button === 1) mouseButtons |= 0x04;
      else if (e.button === 2) mouseButtons |= 0x02;
    } else if (e.type === "mouseup") {
      if (e.button === 0) mouseButtons &= ~0x01;
      else if (e.button === 1) mouseButtons &= ~0x04;
      else if (e.button === 2) mouseButtons &= ~0x02;
    }
  }

  document.addEventListener("mousedown", handleMouse);
  document.addEventListener("mouseup", handleMouse);
  document.addEventListener("mousemove", handleMouse);
  document.addEventListener("wheel", handleMouse, { passive: false });

  // === RESTORED OLD LOCKING MECHANISM (Mousedown instead of Click) ===
  captureArea.addEventListener("mousedown", (e) => {
    // Not while input belongs to another machine, the BMC console, or a hidden view.
    if (!captureAllowed()) { e.preventDefault(); return; }
    if (absolutePointer) {
      // No pointer lock: this click starts capture and is not passed to the target.
      if (!captureEnabled) {
        e.preventDefault();
        e.stopPropagation();
        enableCapture();
      }
      return;
    }
    if (document.pointerLockElement !== captureArea) {
      e.preventDefault();
      captureArea.requestPointerLock({ unadjustedMovement: true }).catch(console.error);
    }
  });

  document.addEventListener("pointerlockchange", () => {
    if (document.pointerLockElement === captureArea) {
      enableCapture();
    } else {
      disableCapture();
    }
  });

  captureArea.addEventListener("mouseenter", () => (pointerInCaptureArea = true));
  captureArea.addEventListener("mouseleave", () => {
    pointerInCaptureArea = false;
    // An absolute drag that leaves the video would otherwise keep its button down.
    if (absolutePointer && mouseButtons !== 0) {
      mouseButtons = 0;
      flushAbsoluteMotion();
    }
  });

  if (absolutePointerCheckbox) {
    absolutePointerCheckbox.addEventListener("change", (e) => setAbsolutePointer(e.target.checked));
  }

  // The emulator's status rides on the observation console_status.js polls:
  // whether it has an absolute pointer, and the target's lock-key LEDs.
  const LOCK_KEYS = [["num_lock", "Num"], ["caps_lock", "Caps"], ["scroll_lock", "Scroll"]];
  document.addEventListener("console:status", (event) => {
    const input = event.detail?.observation?.input;
    const emulator = input?.transport === "uart" ? input.emulator : null;
    const available = input?.state === "ready" && emulator?.absolute_pointer === true;
    if (absolutePointerCheckbox) absolutePointerCheckbox.disabled = !available;
    if (absolutePointerNote) {
      absolutePointerNote.textContent = available
        ? "Cursor follows yours over the video, without locking it"
        : "Needs the input emulator with an absolute pointer";
    }
    if (!available && absolutePointer) setAbsolutePointer(false);
    if (keyboardLeds) {
      const leds = input?.state === "ready" ? emulator?.leds : null;
      keyboardLeds.hidden = !leds;
      if (leds) {
        const on = LOCK_KEYS.filter(([key]) => leds[key] === true).map(([, name]) => name);
        const text = `Lock keys: ${on.length ? on.join(" · ") : "off"}`;
        if (keyboardLeds.textContent !== text) keyboardLeds.textContent = text;
      }
    }
  });

  if (invertScrollCheckbox) {
    invertScrollCheckbox.addEventListener("change", (e) => {
      invertScroll = e.target.checked;
    });
  }

  if (scrollSensitivitySlider && scrollSensitivityValue) {
    scrollSensitivitySlider.addEventListener("input", (e) => {
      const value = parseInt(e.target.value);
      scrollSensitivity = value / 10000;
      scrollSensitivityValue.textContent = value + "%";
    });
  }

  // ==========================================
  // 6. KVM NETWORK DRIVE UI
  // ==========================================

  // A client that has just connected has not listed its drives yet: ask
  // again a few times rather than take its empty list as the answer.
  const DRIVE_LIST_RETRY_MS = 1500;
  const DRIVE_LIST_RETRIES = 5;
  let driveListRetries = 0;
  let driveListRetry = null;
  // The disk client whose list the picker shows. A mount names it, and the
  // server refuses the mount if another client has taken over since.
  let driveClient = null;

  async function refreshDrives() {
    if (!driveStatus || !driveSelect) return;
    driveStatus.textContent = "Refreshing...";
    driveStatus.classList.remove("connected");
    try {
      const res = await fetch("/api/drives");
      if (!res.ok) throw new Error("drives fetch failed: " + res.status);
      const data = await res.json();
      const pending = data.pending === true;
      driveClient = typeof data.client === "number" ? data.client : null;
      clearTimeout(driveListRetry);
      driveListRetry = null;
      if (!pending) {
        driveListRetries = 0;
      } else if (driveListRetries < DRIVE_LIST_RETRIES) {
        driveListRetries += 1;
        driveListRetry = setTimeout(refreshDrives, DRIVE_LIST_RETRY_MS);
      }

      const available = data.available !== false;
      if (driveAvailability) {
        const note = !available
          ? "This hub has no /dev/nbd0 block device. Enable kernel NBD support and the kvm-nbd service before mounting a PC drive."
          : data.unflushed === true
            ? "The last network drive did not disconnect cleanly: its latest writes may be lost. Check that disk."
            : "";
        driveAvailability.hidden = !note;
        driveAvailability.textContent = note;
      }
      if (!available) {
        driveStatus.textContent = "Unavailable";
        driveStatus.classList.remove("connected");
      } else if (data.mounted) {
        driveStatus.textContent = "Mounted";
        driveStatus.classList.add("connected");
      } else if (pending) {
        driveStatus.textContent = "Waiting for drive list";
        driveStatus.classList.add("connected");
      } else if (data.connected) {
        driveStatus.textContent = "Connected";
        driveStatus.classList.add("connected");
      } else {
        driveStatus.textContent = "Disconnected";
        driveStatus.classList.remove("connected");
      }
      driveSelect.innerHTML = "";
      const drives = data.drives || [];
      if (mountBtn) mountBtn.disabled = !available || !data.connected || data.mounted || pending || !drives.length;
      if (unmountBtn) unmountBtn.disabled = !data.mounted;

      if (!drives.length) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = pending ? "(waiting for the client's drive list)" :
          data.connected ? "(no drives reported)" : "(connect client first)";
        driveSelect.appendChild(opt);
        return;
      }
      for (const d of drives) {
        const opt = document.createElement("option");
        opt.value = d.path;
        opt.textContent = (d.label ? d.label : "Drive") + " — " + d.path;
        driveSelect.appendChild(opt);
      }
    } catch (e) {
      driveStatus.textContent = "Error";
      driveStatus.classList.remove("connected");
      if (mountBtn) mountBtn.disabled = true;
      if (unmountBtn) unmountBtn.disabled = true;
    }
  }

  async function mountSelectedDrive() {
    if (!driveSelect || !driveStatus) return;
    const path = driveSelect.value;
    if (!path) return;
    const prevText = driveStatus.textContent;
    driveStatus.textContent = "Mounting...";
    try {
      const res = await fetch("/api/mount", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(driveClient === null ? { path } : { path, client: driveClient }),
      });
      if (res.status === 409) {
        const data = await res.json().catch(() => ({}));
        if (data.error === "busy") {
          // Another network drive is mounted or mounting; the list is still current.
          alert(data.message || "A network drive is already mounted; unmount it first.");
          driveStatus.textContent = prevText;
          return;
        }
        // "unlisted": the same client no longer offers that drive (unplugged, or now in use there).
        alert(data.error === "unlisted"
          ? "That drive is no longer in the disk client's list. Check the new list, then mount again."
          : "The disk client has changed since this drive list was loaded. Check the new list, then mount again.");
        driveListRetries = 0;
        await refreshDrives();
        return;
      }
      if (!res.ok) throw new Error("mount failed");
      driveStatus.textContent = "Mount requested";
      setTimeout(refreshDrives, 2000);
    } catch (e) {
      driveStatus.textContent = "Mount error";
      setTimeout(() => {
        driveStatus.textContent = prevText;
      }, 2000);
    }
  }

  async function unmountDrive() {
    if (!driveStatus) return;
    const prevText = driveStatus.textContent;
    driveStatus.textContent = "Unmounting...";
    try {
      const res = await fetch("/api/unmount", { method: "POST" });
      if (!res.ok) throw new Error("unmount failed");
      driveStatus.textContent = "Unmount requested";
      setTimeout(refreshDrives, 2000);
    } catch (e) {
      driveStatus.textContent = "Unmount error";
      setTimeout(() => {
        driveStatus.textContent = prevText;
      }, 2000);
    }
  }

  if (refreshBtn) {
    refreshBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      driveListRetries = 0;
      refreshDrives();
    });
  }
   
  if (mountBtn) {
    mountBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      mountSelectedDrive();
    });
  }
   
  if (unmountBtn) {
    unmountBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      unmountDrive();
    });
  }

  // Initial loads
  updateClientCommands();
  loadFiles();
  refreshDrives();
  refreshBootData();
});
