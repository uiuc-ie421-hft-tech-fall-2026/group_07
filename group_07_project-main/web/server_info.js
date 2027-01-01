// Server information panel (PAR11): the focused server's system, management, boot, network,
// users and fan data, read through the hub's named PAR10 routes. Every domain loads
// independently with its own timestamp and error state; a reply arriving after the operator
// switched servers is dropped by generation, never rendered. No credentials are ever
// displayed: the users domain shows account metadata only (the tools themselves carry no
// secrets), and unknown reply keys never render.
(function (root) {
  "use strict";

  // ---- pure helpers (exported for tests) --------------------------------------------------

  // Domains in display order. minimum is the role the hub enforces for the route; the panel
  // uses it only to explain a 403, never to decide whether to ask — a revoked or downgraded
  // session must learn its denial from the hub, not from a stale client-side role copy.
  const DOMAINS = [
    { key: "system", title: "System", route: (s) => "inventory/bmc/" + s, minimum: "viewer" },
    { key: "boot", title: "Boot override", route: (s) => "bmc/" + s + "/boot-device", minimum: "viewer" },
    { key: "network", title: "Management network", route: (s) => "bmc/" + s + "/network", minimum: "operator" },
    { key: "users", title: "BMC accounts", route: (s) => "bmc/" + s + "/users", minimum: "admin" },
    { key: "fans", title: "Fans", route: (s) => "bmc/" + s + "/fan-status", minimum: "viewer" },
  ];

  const RANK = { viewer: 0, operator: 1, admin: 2 };

  function emptyDomains() {
    const out = {};
    for (const domain of DOMAINS) out[domain.key] = { state: "loading", at: null, rows: [], error: null };
    return out;
  }

  // A reply becomes rows for its domain, or a bounded error state. System/boot/network/users
  // keys are picked by name: anything the driver adds beyond the reviewed schema does not
  // render, which is the client half of the gateway's field filtering.
  function rowsFor(key, body) {
    if (!body || typeof body !== "object") return [];
    if (key === "system") {
      // get_inventory returns the FRU block under `fru` and BMC firmware under `bmc`;
      // nothing useful sits at the top level besides `server`.
      const rows = [];
      const fru = body.fru && typeof body.fru === "object" ? body.fru : {};
      const product = [fru["Product Manufacturer"], fru["Product Name"]].filter(Boolean).join(" ");
      // Factory-default board values ("To be filled by O.E.M." and friends) are placeholders,
      // not models: a valid product name must never be diluted with one, and even alone the
      // placeholder is not a machine identifier.
      const rawBoard = fru["Board Product"];
      const placeholder = !rawBoard || /to be filled|default string|not specified|^none$/i.test(String(rawBoard).trim());
      const board = placeholder ? null : String(rawBoard).trim();
      // A manufacturer without a product name must not hide the board model — report both.
      const machine = product && board && !product.includes(board) ? product + " / " + board : product || board;
      if (machine) rows.push(["Machine", String(machine)]);
      const serial = fru["Product Serial"] || fru["Board Serial"] || fru["Chassis Serial"];
      if (serial) rows.push(["Serial", String(serial)]);
      if (fru["Product Asset Tag"]) rows.push(["Asset tag", String(fru["Product Asset Tag"])]);
      const bmc = body.bmc && typeof body.bmc === "object" ? body.bmc : {};
      const firmware = bmc["Firmware Revision"] || bmc.firmware;
      if (firmware) rows.push(["BMC firmware", String(firmware)]);
      if (body.error) rows.push(["Note", "inventory read incomplete: " + String(body.error)]);
      return rows;
    }
    if (key === "boot") {
      const rows = [];
      rows.push(["Device", body.device || (body.device_label ? "unknown (" + body.device_label + ")" : "not reported")]);
      if (body.persistent !== undefined) rows.push(["Persistent", body.persistent ? "yes" : "no, one-time"]);
      if (body.efi !== undefined) rows.push(["EFI", body.efi ? "yes" : "no, legacy"]);
      if (body.valid === false) rows.push(["Valid", "override already consumed or expired"]);
      return rows;
    }
    if (key === "network") {
      const rows = [];
      const lan = body.lan || {};
      const ipv4 = lan.ipv4 || {};
      if (ipv4.address) rows.push(["IPv4", ipv4.address + (ipv4.address_source ? " (" + String(ipv4.address_source).toLowerCase() + ")" : "")]);
      const mac = lan["MAC Address"];
      if (mac) rows.push(["MAC", String(mac)]);
      if (lan.gateways && lan.gateways.default_ip) rows.push(["Gateway", String(lan.gateways.default_ip)]);
      // Supermicro reports the mode as {mode, code}; a bare string is fine too, but an
      // object must never render as [object Object].
      const mode = body.interface_mode;
      if (typeof mode === "string" && mode) rows.push(["Interface mode", mode]);
      else if (mode && typeof mode === "object" && mode.mode) rows.push(["Interface mode", String(mode.mode)]);
      return rows;
    }
    if (key === "users") {
      // Account metadata only. There are no passwords in the reply; even if a future driver
      // added one, rows here are built field by field, so it could never render.
      // The IPMI user list carries channel access flags (callin/link auth), not account
      // enablement — neither is rendered as "disabled" because the BMC does not say that.
      return (Array.isArray(body.users) ? body.users : []).map((user) => [
        user.name || ("user " + user.id),
        user.privilege || "unknown privilege",
      ]);
    }
    if (key === "fans") {
      // PAR14: readback is labelled apart from last-requested — an X9 cannot report its duty,
      // so its number is what this hub last asked for, never a measurement. Ownership rows
      // come from the gateway's sidecar probe, and unknown ownership says so in words.
      const rows = [];
      if (body.mode != null) rows.push(["Mode", String(body.mode) + " (readback)"]);
      for (const zone of Array.isArray(body.zones) ? body.zones : []) {
        if (!zone || typeof zone !== "object") continue;
        const label = "Zone " + zone.zone + " duty";
        if (zone.error) rows.push([label, "unreadable"]);
        else if (zone.percent == null) rows.push([label, "unknown" + (zone.note ? " — the BMC cannot report it" : "")]);
        else rows.push([label, zone.percent + "%" + (zone.note ? " (last requested, not readback)" : " (readback)")]);
      }
      const ownership = body.ownership && typeof body.ownership === "object" ? body.ownership : {};
      if (ownership.probe === "unreachable") rows.push(["Automatic controller", "ownership unknown — its sidecar did not answer"]);
      else if (ownership.controlled === true) rows.push(["Automatic controller", "owns this target — manual writes would compete"]);
      else if (ownership.probe === "reached") rows.push(["Automatic controller", "not writing to this target"]);
      if (ownership.ownership_blocked) rows.push(["Controller evidence", "damaged — writes blocked"]);
      const fans = Array.isArray(body.fans) ? body.fans : [];
      for (const sensor of fans) {
        if (!sensor || typeof sensor !== "object") continue;
        rows.push([
          sensor.name || "fan",
          (sensor.value == null ? "unavailable" : sensor.value + (sensor.units ? " " + sensor.units : "")) +
          (sensor.status && sensor.status !== "ok" ? " — " + sensor.status : ""),
        ]);
      }
      if (body.fans && !Array.isArray(body.fans) && body.fans.error) rows.push(["Fan sensors", "unreadable — no thermal evidence"]);
      return rows;
    }
    return [];
  }

  // How one domain's reply settles: ok rows, a denial explained by the route's role policy,
  // or a bounded error. Status 404 means the server vanished from the target list.
  function settle(domain, status, body) {
    if (status === 200) {
      const rows = rowsFor(domain.key, body);
      return { state: rows.length ? "ok" : "empty", at: Date.now() / 1000, rows, error: null };
    }
    if (status === 401) return { state: "denied", at: Date.now() / 1000, rows: [], error: "sign in again" };
    if (status === 403) return { state: "denied", at: Date.now() / 1000, rows: [],
      error: domain.minimum === "viewer" ? "not permitted for this account" : "requires the " + domain.minimum + " role" };
    if (status === 404) return { state: "error", at: Date.now() / 1000, rows: [], error: "server is no longer configured" };
    if (status === 409) return { state: "unsupported", at: Date.now() / 1000, rows: [],
      error: (body && body.error) || "this server's driver cannot answer this read" };
    return { state: "error", at: Date.now() / 1000, rows: [], error: "read failed" + (status ? " (" + status + ")" : "") };
  }

  // Generation-tracked orchestration. select() bumps the generation and starts every domain
  // fetch; a reply whose generation or server does not match the current selection is dropped
  // before it can touch the view. This is what keeps a slow reply for A out of B's panel.
  function createController(options) {
    const fetchJson = options.fetchJson;
    const controller = { state: { server: null, generation: 0, domains: emptyDomains(), bodies: {} },
                         onChange: options.onChange || (() => {}), DOMAINS, fetchJson };
    const state = controller.state;
    async function load(domain, server, generation) {
      let status = 0;
      let body = null;
      try {
        const reply = await fetchJson(domain.route(server));
        status = reply.status;
        body = reply.body;
      } catch (error) {
        status = 0;
      }
      if (generation !== state.generation || server !== state.server) return;  // stale: never render
      state.domains[domain.key] = settle(domain, status, body);
      state.bodies[domain.key] = status === 200 ? body : null;
      controller.onChange(state);
    }
    controller.select = function select(server) {
      state.server = server;
      state.generation += 1;
      state.domains = emptyDomains();
      state.bodies = {};
      controller.onChange(state);
      if (!server) return;
      const generation = state.generation;
      for (const domain of DOMAINS) load(domain, server, generation);
    };
    return controller;
  }

  // Restricted domain data must disappear the moment the session no longer carries the role —
  // the hub answers 401/403 and settle() replaces rows with the denial state; nothing is kept
  // from the earlier, more privileged read.
  function clearRestricted(state) {
    for (const domain of DOMAINS) {
      if (state.domains[domain.key].state === "denied") state.domains[domain.key].rows = [];
    }
    return state;
  }


  // ---- controlled boot editing (PAR12) -----------------------------------------------------

  const BOOT_DEVICES = ["none", "pxe", "disk", "safe", "diag", "cdrom", "bios", "floppy"];

  // The edit form is offered only when the fleet said the session can control. The hub
  // re-enforces everything; this copy is only about not offering a control that cannot work.
  function canEditBoot(root) {
    return !!(root && root.kvmCanControl);
  }

  // The reviewed echo is exactly what the operator currently sees: the displayed boot rows
  // come from the same body, so the review requirement is the display itself.
  function reviewedFrom(boot) {
    const reviewed = {};
    for (const key of ["device", "device_label", "persistent", "efi", "valid"]) {
      if (boot && key in boot) reviewed[key] = boot[key];
    }
    return reviewed;
  }

  // Compare requested with read-back values; any mismatch is shown, never hidden.
  function readbackNote(requested, readback) {
    const parts = [];
    const missing = [];
    for (const key of ["device", "persistent", "efi"]) {
      if (!readback || !(key in readback)) missing.push(key);
      else if (readback[key] !== requested[key]) {
        parts.push(key + " read back as " + JSON.stringify(readback[key]) + ", not the requested " + JSON.stringify(requested[key]));
      }
    }
    if (parts.length) return "MISMATCH: " + parts.join("; ");
    if (readback && readback.error) {
      return "Sent, but unconfirmed: the readback failed (" + readback.error + "). The override may be in effect.";
    }
    if (missing.length) return "Sent, but unconfirmed: no readback of " + missing.join(", ") + ".";
    return "Readback matches the requested override.";
  }

  // The edit form under the boot rows. One pending submission at a time; the confirm dialog
  // names the server and BMC address, and the POST carries the reviewed echo of what was
  // displayed. A 409 means the state moved or the confirmation is stale: the boot domain is
  // refreshed so the operator reviews the new state before trying again.
  function bootEditForm(document, context) {
    const { server, host, endpoint, boot, submit, busy, choice, onChoice } = context;
    const form = document.createElement("form");
    form.className = "server-info-boot-edit";
    const deviceLabel = document.createElement("label");
    deviceLabel.textContent = "Next boot override ";
    const select = document.createElement("select");
    select.setAttribute("aria-label", "Boot device");
    for (const device of BOOT_DEVICES) {
      const option = document.createElement("option");
      option.value = device;
      option.textContent = device === "none" ? "none (clear the override)" : device;
      select.appendChild(option);
    }
    deviceLabel.appendChild(select);
    form.appendChild(deviceLabel);
    const persistentLabel = document.createElement("label");
    const persistent = document.createElement("input");
    persistent.type = "checkbox";
    persistentLabel.appendChild(persistent);
    persistentLabel.appendChild(document.createTextNode ? document.createTextNode(" persistent (every boot, not just the next)") : { textContent: " persistent", children: [] });
    form.appendChild(persistentLabel);
    const efiLabel = document.createElement("label");
    const efi = document.createElement("input");
    efi.type = "checkbox";
    efi.checked = true;
    efiLabel.appendChild(efi);
    efiLabel.appendChild(document.createTextNode ? document.createTextNode(" EFI (unchecked: legacy)") : { textContent: " EFI", children: [] });
    form.appendChild(efiLabel);
    if (choice) {
      select.value = choice.device;
      persistent.checked = choice.persistent;
      efi.checked = choice.efi;
    }
    for (const input of [select, persistent, efi]) {
      input.addEventListener("change", () => {
        if (onChoice) onChoice({ device: select.value, persistent: !!persistent.checked, efi: !!efi.checked });
      });
    }
    const button = document.createElement("button");
    button.className = "btn";
    button.type = "button";
    button.textContent = "Review and apply";
    button.disabled = !!busy;
    if (busy) button.title = "A boot override request is already in progress.";
    button.addEventListener("click", () => {
      if (button.disabled) return;
      const device = select.value;
      if (!BOOT_DEVICES.includes(device)) return;
      submit({ device, persistent: !!persistent.checked, efi: !!efi.checked });
    });
    form.appendChild(button);
    const note = document.createElement("p");
    note.className = "muted server-info-boot-note";
    note.textContent = "Applying never restarts the server: the override arms the next boot.";
    form.appendChild(note);
    return { form, select, persistent, efi, button };
  }

  // ---- guarded fan controls (PAR14) --------------------------------------------------------

  // The reviewed echo for fan writes: the mode the operator is looking at plus the zone
  // duties as displayed. The hub re-reads both under its fan lock and refuses a stale echo.
  function fanReviewedFrom(status) {
    const reviewed = { mode: status && status.mode != null ? status.mode : null };
    if (status && Array.isArray(status.zones)) {
      reviewed.zones = status.zones.filter((zone) => zone && typeof zone === "object")
        .map((zone) => ({ zone: zone.zone, percent: zone.percent == null ? null : zone.percent }));
    }
    return reviewed;
  }

  // One merged reason list per write kind; controls are disabled exactly when the gateway's
  // own verdict says ineligible, so the panel can never offer what the hub would refuse —
  // and when the session is downgraded the hub still re-checks everything.
  function fanControlState(status) {
    const writes = status && status.writes && typeof status.writes === "object" ? status.writes : {};
    const mode = writes.mode && typeof writes.mode === "object" ? writes.mode : { eligible: false, reasons: ["write eligibility unknown"] };
    const duty = writes.duty && typeof writes.duty === "object" ? writes.duty : { eligible: false, reasons: ["write eligibility unknown"] };
    return {
      modeEligible: mode.eligible === true, modeReasons: Array.isArray(mode.reasons) ? mode.reasons : [],
      dutyEligible: duty.eligible === true, dutyReasons: Array.isArray(duty.reasons) ? duty.reasons : [],
    };
  }

  function fanControlForm(document, context) {
    const { status, busy, submitMode, submitDuty, control, choice = {} } = context;
    const form = document.createElement("form");
    form.className = "server-info-fan-edit";
    const text = (t) => document.createTextNode ? document.createTextNode(t) : { textContent: t, children: [] };

    const modeLabel = document.createElement("label");
    modeLabel.textContent = "Fan mode ";
    const modeSelect = document.createElement("select");
    modeSelect.setAttribute("aria-label", "Fan mode");
    for (const mode of Array.isArray(status.modes) ? status.modes : []) {
      const option = document.createElement("option");
      option.value = mode;
      option.textContent = mode + (mode === status.mode ? " (current)" : "");
      modeSelect.appendChild(option);
    }
    if (status.mode) modeSelect.value = status.mode;
    modeLabel.appendChild(modeSelect);
    form.appendChild(modeLabel);
    const modeButton = document.createElement("button");
    modeButton.className = "btn";
    modeButton.type = "button";
    modeButton.textContent = "Review and set mode";
    modeButton.disabled = !!busy || !control.modeEligible;
    modeButton.title = control.modeEligible ? "" : "Unavailable: " + control.modeReasons.join("; ");
    modeButton.addEventListener("click", () => {
      if (modeButton.disabled) return;
      if (!modeSelect.value || modeSelect.value === status.mode) return;
      submitMode(modeSelect.value);
    });
    form.appendChild(modeButton);

    const dutyLabel = document.createElement("label");
    dutyLabel.textContent = "  Zone ";
    const zoneSelect = document.createElement("select");
    zoneSelect.setAttribute("aria-label", "Fan zone");
    for (const zone of Array.isArray(status.zones) ? status.zones : []) {
      if (!zone || typeof zone !== "object") continue;
      const option = document.createElement("option");
      option.value = String(zone.zone);
      option.textContent = "zone " + zone.zone;
      zoneSelect.appendChild(option);
    }
    dutyLabel.appendChild(zoneSelect);
    const percent = document.createElement("input");
    percent.type = "number";
    percent.min = "0";
    percent.max = "100";
    percent.setAttribute("aria-label", "Duty percent");
    percent.value = "";
    dutyLabel.appendChild(percent);
    dutyLabel.appendChild(text("% "));
    form.appendChild(dutyLabel);
    const dutyButton = document.createElement("button");
    dutyButton.className = "btn";
    dutyButton.type = "button";
    dutyButton.textContent = "Review and set duty";
    dutyButton.disabled = !!busy || !control.dutyEligible || !(zoneSelect.children && zoneSelect.children.length);
    dutyButton.title = control.dutyEligible ? "" : "Unavailable: " + control.dutyReasons.join("; ");
    dutyButton.addEventListener("click", () => {
      if (dutyButton.disabled) return;
      const zone = Number(zoneSelect.value);
      const value = Number(percent.value);
      if (!Number.isInteger(zone) || !Number.isInteger(value) || value < 0 || value > 100) return;
      submitDuty(zone, value);
    });
    form.appendChild(dutyButton);

    // What the operator chose or typed survives a redraw: `choice` is the caller's to keep.
    if (choice.mode && (status.modes || []).includes(choice.mode)) modeSelect.value = choice.mode;
    if (choice.zone !== undefined) zoneSelect.value = choice.zone;
    if (choice.percent !== undefined) percent.value = choice.percent;
    modeSelect.addEventListener("change", () => { choice.mode = modeSelect.value; });
    zoneSelect.addEventListener("change", () => { choice.zone = zoneSelect.value; });
    percent.addEventListener("input", () => { choice.percent = percent.value; });

    const note = document.createElement("p");
    note.className = "muted server-info-fan-note";
    note.textContent = "A duty write is an acknowledged command, not a measurement: compare the readback row after applying.";
    form.appendChild(note);
    return { form, modeSelect, modeButton, zoneSelect, percent, dutyButton };
  }

  // ---- rendering ---------------------------------------------------------------------------

  function renderSection(document, domain, data) {
    const section = document.createElement("section");
    section.className = "server-info-domain";
    const head = document.createElement("h3");
    head.textContent = domain.title;
    section.appendChild(head);
    if (data.state === "loading") {
      const note = document.createElement("p");
      note.className = "muted";
      note.textContent = "Loading…";
      section.appendChild(note);
      return section;
    }
    if (data.state !== "ok" && data.state !== "empty") {
      const note = document.createElement("p");
      note.className = data.state === "denied" ? "muted" : "server-info-error";
      note.textContent = data.error || "unavailable";
      note.setAttribute("role", "status");
      section.appendChild(note);
      return section;
    }
    if (!data.rows.length) {
      const note = document.createElement("p");
      note.className = "muted";
      note.textContent = "Nothing reported.";
      section.appendChild(note);
      return section;
    }
    const list = document.createElement("dl");
    for (const [label, value] of data.rows) {
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = value;
      list.appendChild(dt);
      list.appendChild(dd);
    }
    section.appendChild(list);
    return section;
  }

  function ageText(at, now) {
    if (!at) return "";
    const seconds = Math.max(0, Math.round((now || Date.now() / 1000) - at));
    if (seconds < 5) return "just read";
    if (seconds < 90) return seconds + " s ago";
    return Math.round(seconds / 60) + " min ago";
  }

  function mount(document, mountPoint, controller, options) {
    const opts = options || {};
    // Unsent choices in the two edit forms, kept across redraws of the same server only.
    let shownServer = null;
    let bootChoice = null;
    let fanChoice = {};
    function draw(state) {
      if (!mountPoint) return;
      if (state.server !== shownServer) {
        shownServer = state.server;
        bootChoice = null;
        fanChoice = {};
      }
      if (!state.server) {
        mountPoint.hidden = true;
        return;
      }
      mountPoint.hidden = false;
      const children = [];
      const head = document.createElement("div");
      head.className = "server-info-head";
      const title = document.createElement("h2");
      title.textContent = "Server information";
      head.appendChild(title);
      const refresh = document.createElement("button");
      refresh.className = "btn";
      refresh.type = "button";
      refresh.textContent = "Refresh";
      refresh.setAttribute("aria-label", "Refresh server information");
      refresh.addEventListener("click", () => controller.select(state.server));
      head.appendChild(refresh);
      children.push(head);
      for (const domain of controller.DOMAINS) {
        const section = renderSection(document, domain, state.domains[domain.key]);
        const stamp = ageText(state.domains[domain.key].at);
        if (stamp) {
          const time = document.createElement("p");
          time.className = "server-info-age muted";
          time.textContent = stamp + " from the BMC via the hub";
          section.appendChild(time);
        }
        if (domain.key === "boot") maybeBootEditor(section, state);
        if (domain.key === "fans") maybeFanEditor(section, state);
        children.push(section);
      }
      if (typeof mountPoint.replaceChildren === "function") mountPoint.replaceChildren(...children);
      else {
        mountPoint.children = [];
        for (const child of children) mountPoint.appendChild(child);
      }
    }
    // The boot editor appears only under a successful boot read, only when the fleet called
    // the session able to control, and it stays disabled while one submission is in flight.
    // Pending writes and their results belong to the server written to, never to whichever
    // server is focused when the reply lands.
    const bootBusy = new Set();
    const bootMessages = new Map();
    async function submitBoot(state, requested) {
      const server = state.server;
      const fleetServer = (opts.root.kvmFleetServers || {})[server] || {};
      const endpoint = fleetServer.endpoint;
      const host = fleetServer.host;
      const boot = state.bodies.boot;
      if (!endpoint || !host || !boot || bootBusy.has(server)) return;
      const mode = requested.persistent ? "every boot" : "the next boot only";
      const firmware = requested.efi ? "EFI" : "legacy";
      const action = requested.device === "none" ? "Clear the boot override" :
        "Boot " + server + " from " + requested.device;
      const question = action + " (" + mode + ", " + firmware + ") on " + server +
        " (BMC " + host + ")?\n\nThis never restarts the server: the override arms the next boot.";
      if (typeof opts.root.confirm !== "function" || !opts.root.confirm(question)) return;
      bootBusy.add(server);
      bootMessages.delete(server);
      draw(controller.state);
      const body = { device: requested.device, persistent: requested.persistent, efi: requested.efi,
        confirm: { server, host, endpoint, device: requested.device, persistent: requested.persistent, efi: requested.efi },
        reviewed: reviewedFrom(boot) };
      const reply = await controller.fetchJson("bmc/" + encodeURIComponent(server) + "/boot-device",
        { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(body) });
      bootBusy.delete(server);
      let bootMessage;
      if (reply.status === 200) {
        if (controller.state.server === server) bootChoice = null;
        bootMessage = { error: false, text: readbackNote(requested, reply.body && reply.body.readback) +
          " No power action was sent." };
      } else if (reply.status === 409) {
        bootMessage = { error: true, text: (reply.body && reply.body.error) || "The override changed since review; review it again." };
      } else if (reply.status === 403 || reply.status === 401) {
        bootMessage = { error: true, text: "This session cannot change the boot override (any more)." };
      } else {
        bootMessage = { error: true, text: "The boot override change failed" + (reply.status ? " (" + reply.status + ")" : "") + "." };
      }
      bootMessages.set(server, bootMessage);
      // Re-read every domain so a stale review refreshes what the operator sees, but never pull
      // the panel back to a server the operator has left.
      if (controller.state.server === server) controller.select(server);
    }
    function maybeBootEditor(section, state) {
      if (!canEditBoot(opts.root) || !state.bodies.boot || state.domains.boot.state !== "ok") return;
      const fleetServer = (opts.root.kvmFleetServers || {})[state.server] || {};
      const { form } = bootEditForm(document, {
        server: state.server, host: fleetServer.host, endpoint: fleetServer.endpoint,
        boot: state.bodies.boot, busy: bootBusy.has(state.server),
        choice: bootChoice, onChoice: (choice) => { bootChoice = choice; },
        submit: (requested) => submitBoot(state, requested),
      });
      section.appendChild(form);
      const bootMessage = bootMessages.get(state.server);
      if (bootMessage) {
        const note = document.createElement("p");
        note.className = bootMessage.error ? "server-info-error" : "muted";
        note.textContent = bootMessage.text;
        note.setAttribute("role", bootMessage.error ? "alert" : "status");
        section.appendChild(note);
      }
    }
    // The fan controls appear only under a successful fan-status read, only for sessions the
    // fleet called able to control, and each write kind stays disabled exactly when the
    // gateway's own eligibility verdict deads it — the reasons render as the control's title.
    const fanBusy = new Set();
    const fanMessages = new Map();
    async function submitFan(state, kind, payload) {
      const server = state.server;
      const fleetServer = (opts.root.kvmFleetServers || {})[server] || {};
      const endpoint = fleetServer.endpoint;
      const host = fleetServer.host;
      const status = state.bodies.fans;
      if (!endpoint || !host || !status || fanBusy.has(server)) return;
      const action = kind === "mode" ? "Set the fan mode of " + server + " to " + payload.mode
        : "Set zone " + payload.zone + " duty on " + server + " to " + payload.percent + "%";
      const question = action + " (BMC " + host + ")?\n\nFan duty affects cooling. This never powers the server off.";
      if (typeof opts.root.confirm !== "function" || !opts.root.confirm(question)) return;
      fanBusy.add(server);
      fanMessages.delete(server);
      draw(controller.state);
      const body = { ...payload,
        confirm: { server, host, endpoint, ...payload },
        reviewed: fanReviewedFrom(status) };
      const reply = await controller.fetchJson("bmc/" + encodeURIComponent(server) + "/fan-" + kind,
        { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(body) });
      fanBusy.delete(server);
      let fanMessage;
      if (reply.status === 200) {
        if (controller.state.server === server) {
          if (kind === "mode") delete fanChoice.mode;
          else { delete fanChoice.zone; delete fanChoice.percent; }
        }
        const back = reply.body && reply.body.readback;
        const seen = back && back.mode != null ? "mode reads back as " + back.mode : "no mode readback";
        fanMessage = { error: false, text: back && back.error
          ? "Sent, but unconfirmed: the readback failed (" + back.error + "). The change may be in effect."
          : "Applied; " + seen + ". A duty write is an acknowledged command, not a measurement." };
      } else if (reply.status === 409) {
        fanMessage = { error: true, text: (reply.body && reply.body.error) || "The fan state changed since review; review it again." };
      } else if (reply.status === 403 || reply.status === 401) {
        fanMessage = { error: true, text: "This session cannot change fan settings (any more)." };
      } else {
        fanMessage = { error: true, text: "The fan change failed" + (reply.status ? " (" + reply.status + ")" : "") + "." };
      }
      fanMessages.set(server, fanMessage);
      if (controller.state.server === server) controller.select(server);
    }
    function maybeFanEditor(section, state) {
      if (!canEditBoot(opts.root) || !state.bodies.fans || state.domains.fans.state !== "ok") return;
      const status = state.bodies.fans;
      const control = fanControlState(status);
      const { form } = fanControlForm(document, {
        status, busy: fanBusy.has(state.server), control, choice: fanChoice,
        submitMode: (mode) => submitFan(state, "mode", { mode }),
        submitDuty: (zone, percent) => submitFan(state, "duty", { zone, percent }),
      });
      section.appendChild(form);
      const fanMessage = fanMessages.get(state.server);
      if (fanMessage) {
        const note = document.createElement("p");
        note.className = fanMessage.error ? "server-info-error" : "muted";
        note.textContent = fanMessage.text;
        note.setAttribute("role", fanMessage.error ? "alert" : "status");
        section.appendChild(note);
      }
    }
    controller.onChange = draw;
    draw(controller.state);
    return { draw };
  }

  const exported = { DOMAINS, emptyDomains, rowsFor, settle, createController, clearRestricted, renderSection, mount, ageText,
                     BOOT_DEVICES, canEditBoot, reviewedFrom, readbackNote, bootEditForm,
                     fanReviewedFrom, fanControlState, fanControlForm };
  if (typeof module === "object" && module.exports) module.exports = exported;
  root.kvmServerInfo = exported;

  // Live wiring on the servers page: the panel follows the shared focus event, and an initial
  // hash focus is picked up on load. fetch errors and non-JSON replies are a failed read,
  // never a crash of the page.
  if (typeof document === "object" && document && typeof document.addEventListener === "function") {
    document.addEventListener("DOMContentLoaded", () => {
      const mountPoint = document.getElementById("server-info-panel");
      if (!mountPoint) return;
      async function fetchJson(path, options) {
        try {
          const response = await root.fetch("/hub/api/" + path,
            Object.assign({ headers: { Accept: "application/json" } }, options || {}));
          let body = null;
          try { body = await response.json(); } catch (error) { body = null; }
          return { status: response.status, body };
        } catch (error) {
          return { status: 0, body: null };
        }
      }
      const controller = createController({ fetchJson });
      mount(document, mountPoint, controller, { root });
      document.addEventListener("servers:focus", (event) => {
        controller.select((event.detail && event.detail.server) || null);
      });
      if (root.kvmServerFocus) controller.select(root.kvmServerFocus);
    });
  }
})(typeof window === "object" ? window : globalThis);
