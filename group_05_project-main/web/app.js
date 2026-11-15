document.addEventListener("DOMContentLoaded", async () => {
  let sessionUser = null;
  // ==========================================
  // 0. AUTH GATE (Feature 4) — redirect before KVM init
  // ==========================================
  try {
    const meRes = await fetch("/api/auth/me", { credentials: "same-origin" });
    if (meRes.status === 401) {
      location.replace("/login.html?next=" + encodeURIComponent(location.pathname || "/"));
      return;
    }
    if (meRes.ok) sessionUser = await meRes.json();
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
   
  // --- Panel Controls ---
  const togglePanelBtn = document.getElementById("toggle-panel");
  const closePanelBtn = document.getElementById("close-panel");
  const controlPanel = document.getElementById("control-panel");
  const panelOverlay = document.getElementById("panel-overlay");
  const sessionUserLabel = document.getElementById("session-user");
  const logoutBtn = document.getElementById("logout-btn");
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
   
  // --- System Elements ---
  const powerBtn = document.getElementById("power-btn");
  const ipDisplay = document.getElementById("ip-display");
  const connectionStatus = document.getElementById("connection-status");
  const statusIndicator = document.querySelector(".status-indicator");
   
  // --- Network Drive Elements ---
  const refreshBtn = document.getElementById("refresh-drives");
  const mountBtn = document.getElementById("mount-drive");
  const unmountBtn = document.getElementById("unmount-drive");
  const driveSelect = document.getElementById("drive-select");
  const driveStatus = document.getElementById("drive-status");
   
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
  let pointerInCaptureArea = false;
  let mouseButtons = 0;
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
  // 2. SYSTEM / POWER Logic
  // ==========================================

  async function fetchServerIp() {
    try {
      const res = await fetch("/api/ip");
      if (res.ok) {
        const data = await res.json();
        if (ipDisplay) ipDisplay.innerText = data.ip;
        serverIp = data.ip;
        console.log("Discovered Server IP:", serverIp);
        updateClientCommands(serverIp);
      }
    } catch (e) {
      console.error("Could not fetch IP:", e);
    }
  }

  function updateClientCommands(ip) {
    if (clientCmdWin) {
      clientCmdWin.textContent = `usb_client.exe --server ws://${ip}:8000/ws/client`;
      
    }
    if (clientCmdLinux) {
      clientCmdLinux.textContent = `sudo usb_client --server ws://${ip}:8000/ws/client`;
    }
  }

  // Copy command functions
  async function copyToClipboard(text, button) {
    try {
      await navigator.clipboard.writeText(text);
      const originalHTML = button.innerHTML;
      button.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>';
      button.style.color = 'var(--success)';
      setTimeout(() => {
        button.innerHTML = originalHTML;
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

  if (powerBtn) {
    powerBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!confirm("Are you sure you want to press the Power Button?")) return;
      try {
        powerBtn.disabled = true;
        powerBtn.style.opacity = '0.5';
        const res = await fetch("/api/power", { credentials: "same-origin" });
        if (res.status === 401) {
          location.replace("/login.html?next=/");
          return;
        }
        if (res.ok) {
          alert("Power Button Triggered!");
        } else {
          alert("Failed to trigger power.");
        }
      } catch (e) {
        alert("Error: " + e);
      } finally {
        powerBtn.disabled = false;
        powerBtn.style.opacity = '';
      }
    });
  }

  // ==========================================
  // 3. VIDEO / WHEP Logic
  // ==========================================
  let whepRetryTimer = null;
  let currentPeerConnection = null;

  async function startWhep() {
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
       
      await fetchServerIp();

      const pc = new RTCPeerConnection();
      currentPeerConnection = pc;

      pc.ontrack = (ev) => {
        if (videoEl.srcObject !== ev.streams[0]) {
          videoEl.srcObject = ev.streams[0];
        }
      };
       
      pc.onconnectionstatechange = () => {
        console.log("WebRTC state:", pc.connectionState);
        if (pc.connectionState === "connected") {
          if (connectionStatus) connectionStatus.innerText = "Connected";
          if (statusIndicator) statusIndicator.classList.add("connected");
          // Clear retry timer on successful connection
          if (whepRetryTimer) {
            clearTimeout(whepRetryTimer);
            whepRetryTimer = null;
          }
        } else if (pc.connectionState === "disconnected" || pc.connectionState === "failed") {
          if (connectionStatus) connectionStatus.innerText = "Disconnected";
          if (statusIndicator) statusIndicator.classList.remove("connected");
          // Schedule retry
          console.log("Connection lost, retrying in 1 second...");
          whepRetryTimer = setTimeout(() => startWhep(), 1000);
        }
      };
       
      pc.addTransceiver("video", { direction: "recvonly" });

      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);

      const whepUrl = "/whep/hdmi/whep";
      console.log("Connecting WHEP to:", whepUrl);

      const res = await fetch(whepUrl, {
        method: "POST",
        body: offer.sdp,
        headers: { "Content-Type": "application/sdp" },
      });

      if (!res.ok) throw new Error(`WHEP error ${res.status}`);

      const answerSdp = await res.text();
      await pc.setRemoteDescription({ type: "answer", sdp: answerSdp });
      console.log("WHEP connected");
    } catch (err) {
      console.error("WHEP failed:", err);
      if (connectionStatus) connectionStatus.innerText = "Connection failed";
      if (statusIndicator) statusIndicator.classList.remove("connected");
      // Schedule retry on error
      console.log("Connection failed, retrying in 1 second...");
      whepRetryTimer = setTimeout(() => startWhep(), 1000);
    }
  }

  startWhep();

  // ==========================================
  // 4. USB MANAGER Logic (LOCAL FILES)
  // ==========================================

  async function loadFiles() {
    try {
      const res = await fetch("/api/files");
      const files = await res.json();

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
      fileList.innerHTML = '<li class="media-item loading">Error loading files</li>';
    }
  }

  async function mountLocalImage(filename) {
    try {
      const res = await fetch("/api/mount_file", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename }),
      });

      const data = await res.json();

      if (filename === "") {
        showStatus("Drive ejected", "success");
      } else {
        showStatus("Mounted: " + (data.mounted || filename), "success");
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
        const err = await res.json();
        showStatus("Error deleting file: " + (err.message || "Unknown error"), "error");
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
  // 5. HID / WEBSOCKET Logic (RESTORED OLD LOGIC)
  // ==========================================
  const wsProto = location.protocol === "https:" ? "wss://" : "ws://";
  const wsUrl = wsProto + location.host + "/control";
  const hid_ws = new WebSocket(wsUrl);

  hid_ws.onopen = () => console.log("WS connected");
  hid_ws.onclose = (ev) => {
    console.log("WS closed", ev.code, ev.reason);
    // Auth rejection on upgrade typically closes without a clean open
    if (ev.code === 1006 || ev.code === 1008) {
      fetch("/api/auth/me", { credentials: "same-origin" }).then((r) => {
        if (r.status === 401) {
          location.replace("/login.html?next=/");
        }
      }).catch(() => {});
    }
  };

  function sendHidEvent(payload) {
    if (hid_ws.readyState === WebSocket.OPEN) {
      hid_ws.send(JSON.stringify(payload));
    }
  }

  function enableCapture() {
    captureEnabled = true;
    pointerInCaptureArea = true;
    captureArea.classList.add("capturing");
    
    // UI Updates (New Style)
    if (captureStatus) {
        captureStatus.classList.add("active");
        captureStatus.innerHTML = '<span style="color: var(--success)">● Capturing</span> · <kbd>Ctrl+Alt+Shift+P</kbd> to exit';
    }
  }

  function disableCapture() {
    captureEnabled = false;
    pointerInCaptureArea = false;
    captureArea.classList.remove("capturing");
    
    // UI Updates (New Style)
    if (captureStatus) {
        captureStatus.classList.remove("active");
        captureStatus.innerHTML = '<kbd>Click</kbd> to capture · <kbd>Ctrl+Alt+Shift+P</kbd> to exit';
    }

    if (mouseButtons !== 0) {
      mouseButtons = 0;
      sendHidEvent({ type: "mouse", buttons: 0, eventType: "mouseup" });
    }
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
      hidModifiers = 0;
      pressedKeys.clear();
      sendHidEvent({ type: "keyboard", modifiers: 0, keys: [0, 0, 0, 0, 0, 0] });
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

    e.preventDefault();

    if (e.type === "mousedown") {
      if (e.button === 0) mouseButtons |= 0x01;
      else if (e.button === 1) mouseButtons |= 0x04;
      else if (e.button === 2) mouseButtons |= 0x02;
    } else if (e.type === "mouseup") {
      if (e.button === 0) mouseButtons &= ~0x01;
      else if (e.button === 1) mouseButtons &= ~0x04;
      else if (e.button === 2) mouseButtons &= ~0x02;
    }

    const payload = { type: "mouse", buttons: mouseButtons, eventType: e.type };

    if (e.type === "mousemove") {
      payload.movementX = e.movementX;
      payload.movementY = e.movementY;
    } else if (e.type === "wheel") {
      let dx = e.deltaX * scrollSensitivity;
      let dy = e.deltaY * scrollSensitivity;
      let dz = e.deltaZ * scrollSensitivity;
      if (invertScroll) {
        dx = -dx;
        dy = -dy;
        dz = -dz;
      }
      payload.deltaX = dx;
      payload.deltaY = dy;
      payload.deltaZ = dz;
    }

    sendHidEvent(payload);
  }

  document.addEventListener("mousedown", handleMouse);
  document.addEventListener("mouseup", handleMouse);
  document.addEventListener("mousemove", handleMouse);
  document.addEventListener("wheel", handleMouse, { passive: false });

  // === RESTORED OLD LOCKING MECHANISM (Mousedown instead of Click) ===
  captureArea.addEventListener("mousedown", (e) => {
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
  captureArea.addEventListener("mouseleave", () => (pointerInCaptureArea = false));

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

  async function refreshDrives() {
    if (!driveStatus || !driveSelect) return;
    driveStatus.textContent = "Refreshing...";
    driveStatus.classList.remove("connected");
    try {
      const res = await fetch("/api/drives");
      if (!res.ok) throw new Error("drives fetch failed: " + res.status);
      const data = await res.json();

      if (data.connected) {
        driveStatus.textContent = "Connected";
        driveStatus.classList.add("connected");
      } else {
        driveStatus.textContent = "Disconnected";
        driveStatus.classList.remove("connected");
      }

      driveSelect.innerHTML = "";
      const drives = data.drives || [];

      if (!drives.length) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = data.connected ? "(no drives reported)" : "(connect client first)";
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
        body: JSON.stringify({ path }),
      });
      if (!res.ok) throw new Error("mount failed");
      driveStatus.textContent = "Mounted";
      setTimeout(() => {
        driveStatus.textContent = prevText;
      }, 2000);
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
      driveStatus.textContent = "Unmounted";
      setTimeout(() => {
        driveStatus.textContent = prevText;
      }, 2000);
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
  loadFiles();
  refreshDrives();
});
