// Control tab: power and reset through the BMC when it offers power control,
// otherwise through the hub's own pins; and the confirmed CMOS-clear flow.
// Every action is confirmed in a dialog first, and the server remains the
// authority: it re-checks role, confirm token and power LED state.

const POWER_ACTIONS = {
  on: { title: "Power on the target?", label: "Power on", request: { path: "/api/power", body: { action: "on" } },
        body: "Sends one short press of the power button over GPIO.", done: "Power-on press sent." },
  off: { title: "Shut down the target?", label: "Shut down", request: { path: "/api/power", body: { action: "off" } },
         body: "Sends one short press of the power button. The running OS decides whether to shut down; unsaved work may be lost.",
         done: "Shutdown press sent. Watch the power state to confirm.", danger: true },
  cycle: { title: "Power cycle the target?", label: "Power cycle", request: { path: "/api/power", body: { action: "cycle" } },
           body: "Presses the power button, waits two seconds, and presses it again. Unsaved work on the target may be lost.",
           done: "Power cycle sent.", danger: true },
  reset: { title: "Reset the target?", label: "Reset", request: { path: "/api/reset", body: {} },
           body: "Pulses the reset line. The target restarts immediately without a clean shutdown.",
           done: "Reset pulse sent.", danger: true },
  force_off: { title: "Force the target off?", label: "Force off", request: null,
               body: "Cuts power immediately through the BMC, like holding the power button down. Unsaved work on the target is lost.",
               done: "Force-off sent.", danger: true },
  pulse: { title: "Press the power button?", label: "Press button", request: { path: "/api/power", body: { action: "pulse" } },
           body: "Sends one short press regardless of the current power state. Use this when the power LED sense line is not available.",
           done: "Power button press sent." },
};

// Which buttons make sense for an observed power state. Through the BMC every
// action targets a known state; through the pins, reset and the raw button
// press are always possible and "force off" does not exist.
function powerActionAvailability(powerState, viaBmc = false) {
  const known = powerState === "on" || powerState === "off";
  return {
    on: powerState === "off",
    off: powerState === "on",
    force_off: viaBmc && powerState === "on",
    cycle: viaBmc ? powerState === "on" : known,
    reset: viaBmc ? powerState === "on" : true,
    pulse: true,
    cmos: powerState === "off",
  };
}

// Whether the BMC should carry power actions right now.
function powerViaBmc(state) {
  const bmc = state?.bmc;
  return state?.capabilities?.bmc === true && Boolean(bmc) && bmc.reachable === true &&
         bmc.stale === false && bmc.powerControl === true;
}

// The request for an action. The raw button press always uses the pins.
function powerRequest(name, viaBmc) {
  if (viaBmc && name !== "pulse") return { path: "/api/power", body: { action: name, via: "bmc" } };
  return POWER_ACTIONS[name]?.request || null;
}

function describeApiError(status, payload) {
  const known = {
    not_configured: "This control line is not configured on the Pi.",
    state_unknown: "The power LED state is unknown, so this action is refused. Use “Press power button” instead.",
    already_on: "The target is already on.",
    already_off: "The target is already off.",
    power_led_on: "Refused: the power LED shows the target is on. Shut it down first.",
    power_state_unknown: "Refused: the power state is unknown, so CMOS clear cannot be made safe.",
    confirm_required: "The confirmation expired or was not accepted. Try again.",
    forbidden: "Your account does not have permission for this action.",
    gpio_error: "The GPIO pulse failed. Check the Pi journal and wiring before retrying.",
    bmc_unavailable: "The BMC path is not enabled.",
    bmc_power_disabled: "Power actions are switched off in the BMC configuration on the hub.",
    bmc_power_failed: "The BMC did not accept the power action. Check the BMC section and try again.",
  };
  const code = payload && typeof payload.error === "string" ? payload.error : "";
  if (code === "busy") {
    const running = typeof payload.running === "string" && payload.running ? payload.running : "another action";
    return `Not sent: ${running} is still in progress. Try again when it finishes.`;
  }
  if (known[code]) return known[code];
  if (payload && typeof payload.message === "string" && payload.message) return payload.message;
  return `Request failed (HTTP ${status}).`;
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", () => {
    const dialog = document.getElementById("confirm-dialog");
    const status = document.getElementById("power-status");
    const badge = document.getElementById("power-state");
    const note = document.getElementById("power-state-note");
    const cmosButton = document.getElementById("cmos-clear-btn");
    const buttons = [...document.querySelectorAll("[data-power-action]")];
    if (!status || !buttons.length) return;

    let busy = false;
    let viaBmc = false;
    let gpioReady = true;
    let powerState = "unknown";
    let role = null;
    let identityGeneration = 0;
    let identityKey;
    let highestPublishedGeneration = 0;
    let latestIdentityRefresh = 0;
    let identityExpiredAtRefresh = 0;
    let lastState = null;

    // The server named in #console=<name>, read as app.js reads it; null on the plain console.
    function consoleTarget() {
      const match = typeof location === "undefined" ? null : /^#console=(.*)$/.exec(location.hash || "");
      if (!match) return null;
      let name = null;
      try { name = decodeURIComponent(match[1]); } catch { name = null; }
      return name && /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(name) ? name : null;
    }
    // {machine, loaded} from rack.js; undefined until the layout has been asked for.
    const rackMachine = () => typeof window === "undefined" ? undefined : window.rackConsoleMachine;

    // Why nothing here may act on the server on screen, or "". The same rule as app.js: the hub's
    // pins reach a named server only when the rack layout marks it as the console's machine.
    function serverBlock(target = consoleTarget()) {
      const rack = rackMachine();
      if (!target || target === rack?.machine) return "";
      const elsewhere = `Use the Servers page for ${target}.`;
      if (rack === undefined) return `Power controls are off while the console checks which server the hub is cabled to.`;
      if (!rack.loaded) return `Power controls are off: the rack layout did not load, so it is not known whether the hub is cabled to ${target}. ${elsewhere}`;
      if (!rack.machine) return `Power controls are off: the rack layout does not mark ${target} as the machine the hub is cabled to. ${elsewhere}`;
      return `Power controls are off: the hub is cabled to ${rack.machine === "@console" ? "another machine" : rack.machine}, not ${target}. ${elsewhere}`;
    }

    // The server a request would act on, when the page knows it. Only the pins' server can be
    // known: nothing tells the page which server the hub's BMC sidecar watches.
    function actionServer(request) {
      if (request?.body?.via === "bmc") return null;
      const machine = rackMachine()?.machine;
      return consoleTarget() || (machine && machine !== "@console" ? machine : null);
    }
    const namedTitle = (title, name) => !name ? title :
      title.includes("the target") ? title.replace("the target", name) : title.replace("?", ` on ${name}?`);

    // Resolves true only when the operator accepts (and types the phrase, if required).
    function confirmAction({ title, body, confirmLabel, danger = false, requireText = "" }) {
      if (!dialog || typeof dialog.showModal !== "function") {
        if (requireText) return Promise.resolve(prompt(`${title}\n\n${body}\n\nType ${requireText} to continue.`) === requireText);
        return Promise.resolve(confirm(`${title}\n\n${body}`));
      }
      const accept = document.getElementById("confirm-accept");
      const cancel = document.getElementById("confirm-cancel");
      const field = document.getElementById("confirm-text-field");
      const input = document.getElementById("confirm-text");
      document.getElementById("confirm-title").textContent = title;
      document.getElementById("confirm-body").textContent = body;
      document.getElementById("confirm-text-label").textContent = requireText ? `Type ${requireText} to continue` : "";
      accept.textContent = confirmLabel;
      dialog.dataset.danger = danger ? "true" : "false";
      field.hidden = !requireText;
      input.value = "";
      accept.disabled = Boolean(requireText);
      return new Promise((resolve) => {
        const onInput = () => { accept.disabled = input.value.trim() !== requireText; };
        const onCancel = () => dialog.close("cancel");
        const onClose = () => {
          input.removeEventListener("input", onInput);
          cancel.removeEventListener("click", onCancel);
          dialog.removeEventListener("close", onClose);
          resolve(dialog.returnValue === "accept" && (!requireText || input.value.trim() === requireText));
        };
        input.addEventListener("input", onInput);
        cancel.addEventListener("click", onCancel);
        dialog.addEventListener("close", onClose);
        dialog.returnValue = "";
        dialog.showModal();
        (requireText ? input : cancel).focus();
      });
    }

    function closePendingDialog() {
      if (dialog && dialog.open && typeof dialog.close === "function") dialog.close("cancel");
    }

    // console_status increments its published generation for each accepted user/role transition
    // and identityRefresh for every fresh answer. Actions use a local monotonic generation:
    // it changes when identity changes and when a 401/403 makes the current answer unusable.
    // A lower published generation is a late poll response and may update power state, but never identity.
    function noteIdentity(me, publishedGeneration, refresh = 0) {
      if (typeof publishedGeneration === "number") {
        if (publishedGeneration < highestPublishedGeneration) return;
        highestPublishedGeneration = publishedGeneration;
      }
      if (refresh < latestIdentityRefresh) return;
      latestIdentityRefresh = refresh;
      const user = typeof me?.user === "string" ? me.user : "";
      const nextRole = typeof me?.role === "string" ? me.role : null;
      const key = `${user}\0${nextRole || ""}`;
      const keyChanged = identityKey !== key;
      identityKey = key;
      if (keyChanged) {
        identityGeneration += 1;
        closePendingDialog();
      }
      if (identityExpiredAtRefresh && refresh > identityExpiredAtRefresh) identityExpiredAtRefresh = 0;
      role = identityExpiredAtRefresh ? null : nextRole;
    }

    function staleIdentityError() {
      const error = new Error("The session or role changed before the action finished.");
      error.identityStale = true;
      return error;
    }

    function expireIdentity() {
      identityGeneration += 1;
      identityExpiredAtRefresh = latestIdentityRefresh;
      role = null;
      closePendingDialog();
      report("Your session or role changed. Permissions are being refreshed.", "fault");
      render();
      document.dispatchEvent(new CustomEvent("console:refresh"));
    }

    function render() {
      const available = powerActionAvailability(powerState, viaBmc);
      const blocked = Boolean(serverBlock());
      for (const button of buttons) {
        button.disabled = busy || !available[button.dataset.powerAction] ||
          (!viaBmc && !gpioReady) || (button.dataset.powerAction === "pulse" && !gpioReady);
        if (button.dataset.powerAction === "force_off") button.hidden = !viaBmc;
      }
      // Only an operator or admin may press anything; the server refuses others either way.
      if (blocked || (role !== "operator" && role !== "admin")) for (const button of buttons) button.disabled = true;
      if (cmosButton) cmosButton.disabled = busy || blocked || role !== "admin" || !gpioReady;
      if (badge) {
        badge.textContent = powerState === "on" ? "On" : powerState === "off" ? "Off" : "Unknown";
        badge.dataset.tone = powerState === "on" ? "ok" : "unknown";
      }
    }

    function report(message, tone) {
      status.textContent = message;
      status.dataset.tone = tone;
    }

    async function post(path, body) {
      const response = await fetch(path, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (response.status === 401) {
        expireIdentity();
        location.replace("/login.html?next=/");
        throw new Error("Signed out.");
      }
      let payload = null;
      try { payload = await response.json(); } catch (error) { payload = null; }
      if (response.status === 403) expireIdentity();
      if (!response.ok) throw new Error(describeApiError(response.status, payload));
      return payload;
    }

    function refreshSoon() {
      document.dispatchEvent(new CustomEvent("console:refresh"));
      setTimeout(() => document.dispatchEvent(new CustomEvent("console:refresh")), 2500);
    }

    async function run(label, work, done, generation = identityGeneration) {
      const target = consoleTarget();
      // A result that arrives after a server switch says which server it was for.
      const outcome = (message) => consoleTarget() === target ? message : `${target || "Previous console"}: ${message}`;
      if (generation !== identityGeneration) return;
      busy = true;
      render();
      report(`${label}…`, "unknown");
      try {
        await work();
        if (generation !== identityGeneration) return;  // late success belongs to the prior identity
        report(outcome(done), "ok");
      } catch (error) {
        if (!error.identityStale && generation === identityGeneration) report(outcome(error.message), "fault");
      } finally {
        busy = false;
        render();
        if (generation === identityGeneration) refreshSoon();
      }
    }

    for (const button of buttons) {
      button.addEventListener("click", async () => {
        const action = POWER_ACTIONS[button.dataset.powerAction];
        const request = powerRequest(button.dataset.powerAction, viaBmc);
        if (!action || !request || busy || serverBlock()) return;
        const generation = identityGeneration;
        const target = consoleTarget();
        const server = actionServer(request);
        const accepted = await confirmAction({ title: namedTitle(action.title, server), body: action.body,
                                               confirmLabel: action.label, danger: action.danger });
        if (!accepted || generation !== identityGeneration) return;
        if (consoleTarget() !== target || actionServer(request) !== server || serverBlock()) return;
        await run(action.label, () => post(request.path, request.body), action.done, generation);
      });
    }

    if (cmosButton) {
      cmosButton.addEventListener("click", async () => {
        if (busy || serverBlock()) return;
        const generation = identityGeneration;
        const target = consoleTarget();
        const server = actionServer();
        const sameServer = () => consoleTarget() === target && actionServer() === server && !serverBlock();
        const accepted = await confirmAction({
          title: namedTitle("Clear CMOS on the target?", server),
          body: "Firmware settings return to defaults, including boot order and any tuning. The server refuses unless the power LED shows the target is off.",
          confirmLabel: "Clear CMOS", danger: true, requireText: "CLEAR CMOS",
        });
        if (!accepted || generation !== identityGeneration || !sameServer()) return;
        await run("Clearing CMOS", async () => {
          const grant = await post("/api/auth/confirm", { action: "cmos_clear" });
          if (generation !== identityGeneration) throw staleIdentityError();
          if (!sameServer()) throw new Error("CMOS clear not sent: the server on screen changed.");
          if (!grant || typeof grant.confirm_token !== "string") throw new Error("The server did not issue a confirmation.");
          await post("/api/cmos-clear", { confirm_token: grant.confirm_token });
        }, "CMOS clear pulse sent. Firmware settings are at defaults.", generation);
      });
    }

    // What the controls show for the server on screen, from the last status.
    function applyState(state) {
      const target = consoleTarget();
      const blocked = serverBlock(target);
      // The BMC sidecar watches a server of its own that the page cannot name, so a named server's
      // console never routes through it or shows its power state.
      viaBmc = !target && powerViaBmc(state);
      // Until the hub has said what it can do, offer no power actions: routing them to the pins
      // would only fail on a BMC-only hub, and the console keeps asking until it gets an answer.
      const known = Boolean(state.capabilities);
      gpioReady = state.capabilities?.gpio === true;
      const fleet = Array.isArray(state.fleet?.servers) && state.fleet.servers.length === 1
        ? state.fleet.servers[0] : null;
      const observed = state.observation?.power;
      const power = blocked ? null : viaBmc ? state.bmc.power
        : target || observed?.state === "on" || observed?.state === "off" ? observed
        : fleet?.state !== "unreachable" && (fleet?.power === "on" || fleet?.power === "off")
          ? { state: fleet.power, source: "ipmi" } : observed;
      powerState = power?.state === "on" || power?.state === "off" ? power.state : "unknown";
      if (note) {
        note.textContent = blocked ? blocked
          : viaBmc
          ? `Power actions go through the BMC, which reports the target is ${powerState}. The power button press and CMOS clear still use the hub's pins.`
          : !known ? "Checking which power controls this hub has…"
          : !gpioReady && target ? `No GPIO pin is configured, and this page cannot tell which server the hub's BMC sidecar controls. Use the Servers page for ${target}.`
          : !gpioReady ? "The BMC reports power state, but remote power controls are not enabled and no GPIO pin is configured."
          : !power ? "Power state is unavailable."
          : powerState === "unknown"
            ? "The power LED sense line is not configured or unreadable, so state-dependent actions are disabled."
            : `Read from the power LED sense line (${power.source}).`;
      }
    }

    // A change of the server on screen, or of the one the hub is cabled to, cancels an open dialog.
    const serverKey = () => `${consoleTarget()}|${rackMachine()?.machine}|${rackMachine()?.loaded}`;
    let shownServer = serverKey();
    function serverChanged() {
      const next = serverKey();
      if (next === shownServer) return;
      shownServer = next;
      closePendingDialog();
      if (!busy) report("", "unknown");
      if (lastState) applyState(lastState);
      render();
    }
    if (typeof window !== "undefined") window.addEventListener?.("hashchange", serverChanged);
    document.addEventListener("rack:console-machine", serverChanged);

    document.addEventListener("console:status", (event) => {
      lastState = event.detail;
      serverChanged();
      noteIdentity(lastState.me, lastState.identityGeneration, lastState.identityRefresh);
      applyState(lastState);
      render();
    });

    render();
  });
}
