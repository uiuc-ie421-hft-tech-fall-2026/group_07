// Shared operator evidence for an orchestrated virtual-media boot.  The hub's
// structured phase/completed/rollback fields are rendered separately: accepting
// a command never proves that firmware booted the image.
(function (root) {
  "use strict";

  function overrideDescription(boot) {
    boot = boot || {};
    return (boot.persistent ? "a persistent CD boot override" :
      "a one-time CD boot override for the next boot only") + (boot.efi ? " with UEFI requested" : "");
  }

  function intentDescription(efi, persistent) {
    return (persistent ? "persistent CD boot override (every boot until changed)" :
      "one-time CD boot override (next boot only)") + (efi ? " with UEFI requested" : "");
  }

  function bootIntentLine(server, image, efi, persistent) {
    return "Boot intent before confirmation: server " + (server || "(none)") +
      "; image " + (image || "(none entered)") + "; " + intentDescription(efi, persistent) + ".";
  }

  function bootConfirmation(server, image, efi, persistent) {
    return "Boot " + server + " from " + image + " NOW?\n\n" +
      "Server: " + server + "\n" +
      "Image: " + image + "\n" +
      "Boot intent: " + intentDescription(efi, persistent) + "\n\n" +
      "The hub will insert exactly this image, set this CD boot override, then power the server on " +
      "if it is off or HARD RESET it if it is on. Any running operating system will be interrupted. " +
      "The hub does not write the server's disk; what the image does after it boots is the image's own behavior.";
  }

  function powerAction(power) {
    power = power || {};
    return power.action === "on" ? "power-on" : power.action || "power action";
  }

  function makeEvidence(headline, tone, lines, extra) {
    return Object.assign({ headline, tone, lines }, extra || {});
  }

  // A 200 response means the ordered BMC commands were accepted.  It is not a
  // boot-success badge: firmware may ignore the override, the image may stop
  // later, and only independent screen/console evidence can close that gap.
  function bootAcceptedEvidence(result, context) {
    result = result || {};
    context = context || {};
    const mount = result.mount || {};
    const boot = result.boot_device || {};
    const power = result.power || {};
    const server = result.server || context.server || "the selected server";
    const image = mount.image || result.image || context.image || "the image";
    const action = powerAction(power);
    const before = power.power_before || result.power_before || "unknown";
    const media = mount.inserted === true ? image + " is inserted" :
      "the response does not confirm the image is inserted";
    const command = media + "; " + overrideDescription(boot) + " is set; power was " + before +
      " before the " + action + ".";
    return makeEvidence("Command accepted; boot result unknown", "warn", [
      "Phase: command accepted — the BMC acknowledged the ordered mount, CD boot-override and power steps for " + server + ".",
      "Command accepted: " + command,
      "Boot result unknown: this acknowledgement cannot prove that firmware booted the image. Watch the server's screen or console independently before treating the boot as successful.",
      "Restoration: no rollback ran after the accepted sequence. The response cannot show whether firmware later consumes a one-time override.",
      "Retry: no automatic retry was sent. Read fresh media and power state before any further boot attempt.",
    ], { phase: "command_accepted", bootResult: "unknown", restoration: "not_run" });
  }

  function errorSummary(message, phase) {
    let text = String(message || "the API did not supply an error message");
    const prefix = "boot stopped at " + phase + ": ";
    if (text.startsWith(prefix)) text = text.slice(prefix.length);
    return text.split(";")[0];
  }

  const PHASE_LABELS = {
    power_state: "checking power state",
    media_snapshot: "checking the existing virtual CD",
    mount: "inserting the image",
    boot_device: "setting the CD boot override",
    power_dispatch: "dispatching the power action",
  };

  function pushUnique(pieces, text) {
    if (text && !pieces.includes(text)) pieces.push(text);
  }

  function mediaDecisionText(decision) {
    return {
      ejected_image_inserted_by_boot: "the image inserted by this attempt was ejected",
      left_preexisting_image: "the previously inserted image was preserved",
      left_inserted_after_uncertain_power: "the image was deliberately left inserted because the power command may have been delivered",
      eject_failed: "the image may remain inserted",
      not_ejected_unknown_original: "media was not ejected because the original attachment was unknown",
      no_media_change: "rollback made no media change",
    }[decision] || "";
  }

  function restorationLine(rollback, completed) {
    const hadCompleted = completed && Object.keys(completed).length > 0;
    if (!rollback || !Object.keys(rollback).length) {
      return hadCompleted ?
        "Restoration unknown: the response has no rollback object even though an earlier command was accepted." :
        "Restoration: no write is confirmed before the stop, so the response reports nothing to restore.";
    }
    const actions = rollback.actions || {};
    const pieces = [];
    let failed = rollback.ok === false;
    const override = actions.boot_override || null;
    if (override) {
      if (override.ok) pushUnique(pieces, "the CD boot override was cleared");
      else {
        failed = true;
        pushUnique(pieces, "clearing the CD boot override failed" +
          (override.error ? ": " + override.error : ""));
      }
    }
    if (rollback.media_was_inserted) pushUnique(pieces, "the previously inserted image was preserved");
    const media = actions.media || null;
    if (media) {
      if (media.ok) pushUnique(pieces, "the image inserted by this attempt was ejected");
      else {
        failed = true;
        pushUnique(pieces, "ejecting the image during rollback failed" +
          (media.error ? ": " + media.error : ""));
      }
    }
    const decision = mediaDecisionText(rollback.media_decision);
    if (!media || rollback.media_decision === "left_inserted_after_uncertain_power") pushUnique(pieces, decision);
    if (rollback.media_left_inserted === null) pushUnique(pieces, "the final media insertion state is unknown");
    if (!pieces.length) pushUnique(pieces, "the API reports no rollback action was needed");
    const prefix = failed ? "Restoration failed or incomplete" :
      rollback.media_decision === "left_inserted_after_uncertain_power" ? "Restoration deliberately limited" :
      "Restoration completed";
    return prefix + ": " + pieces.join("; ") + ".";
  }

  function commandLine(phase, completed) {
    completed = completed || {};
    const parts = [];
    const mount = completed.mount || null;
    if (mount) {
      if (mount.inserted === true) parts.push("image insertion was confirmed for " + (mount.image || "the image"));
      else parts.push("image insertion was not confirmed");
    }
    if (completed.boot_device) parts.push(overrideDescription(completed.boot_device) + " was confirmed");
    if (completed.power) {
      const power = completed.power;
      parts.push("the " + powerAction(power) + " command completed with power previously " +
        (power.power_before || "unknown"));
    }
    if (phase === "power_dispatch") {
      parts.push("one power action was dispatched, but whether it reached the BMC is uncertain");
    }
    if (!parts.length) {
      return "Command evidence: no write is confirmed before the stop. The failing command may still have reached the BMC; use the restoration evidence below rather than assuming a clean state.";
    }
    return "Command evidence: " + parts.join("; ") + ".";
  }

  function uncertainBootLine(payload) {
    const reached = payload.power_command_reached_bmc === "uncertain" ?
      "the power command may have been delivered" :
      "whether the power command reached the BMC is not proven";
    const noSecond = payload.second_reset_sent === false && payload.second_power_command_sent === false;
    const second = noSecond ? "No second reset or power command was sent" :
      "The response does not prove that only one power action was sent";
    return "Boot result unknown: " + reached + ". " + second +
      ", and this response cannot prove whether the image is booting.";
  }

  function reconciliationLine(payload) {
    const steps = Array.isArray(payload.reconciliation_steps) ?
      payload.reconciliation_steps.filter((step) => typeof step === "string" && step.trim()) : [];
    return steps.length ? "Reconciliation: " + steps.join(" ") : null;
  }

  function bootPhaseEvidence(payload, context) {
    payload = payload || {};
    context = context || {};
    const phase = payload.phase || payload.step || "unknown";
    const label = PHASE_LABELS[phase] || "an unreported boot phase";
    const completed = payload.completed || {};
    const rollback = payload.rollback || null;
    const restore = restorationLine(rollback, completed);
    const restorationFailed = restore.startsWith("Restoration failed") || restore.startsWith("Restoration unknown");
    const uncertain = payload.outcome === "uncertain" || payload.power_result === "uncertain" || phase === "power_dispatch";
    const summary = errorSummary(payload.error, phase);
    const headline = uncertain ? "Boot result unknown after a lost power response" :
      restorationFailed ? "Boot stopped; restoration failed or is incomplete" :
      "Boot stopped while " + label;
    const phaseLine = "Phase: " + phase + " (" + label + ") — " + summary + ".";
    const bootLine = uncertain ? uncertainBootLine(payload) :
      "Boot result unknown: the sequence stopped before a successful boot could be established; do not treat the stop as proof of either boot or non-boot.";
    const lines = [
      phaseLine,
      commandLine(phase, completed),
      bootLine,
      restore,
    ];
    const reconciliation = reconciliationLine(payload);
    if (reconciliation) lines.push(reconciliation);
    lines.push("Retry: no automatic retry was sent. Read the drive and power state afresh, inspect the console and audit, then deliberately confirm any new attempt.");
    return makeEvidence(headline, restorationFailed ? "fault" : uncertain ? "warn" : "fault",
      lines, { phase, bootResult: "unknown", restorationFailed, uncertain });
  }

  function bootRejectionEvidence(payload, context) {
    payload = payload || {};
    const message = payload.error || "the hub rejected the boot request";
    return makeEvidence("Boot request rejected before an orchestrated phase", "fault", [
      "Phase: rejection — " + message + ".",
      "Command evidence: no orchestrated boot phase is confirmed by this response.",
      "Boot result unknown: this response is not evidence about the server's current boot state.",
      "Restoration: no partial orchestration phase was reported, so there is no rollback result to display.",
      "Retry: no automatic retry was sent. Correct the rejected input or permission, read fresh state, then deliberately confirm any new attempt.",
    ], { phase: "rejection", bootResult: "unknown", restoration: "not_reported" });
  }

  function lostResponseEvidence(error, context) {
    const detail = error && error.message ? " (" + error.message + ")" : "";
    return makeEvidence("Boot response lost; command and restoration unknown", "fault", [
      "Phase: response — the browser did not receive the hub's answer" + detail + ".",
      "Command evidence: unknown — the request may or may not have reached the hub; do not treat it as safely rejected.",
      "Boot result unknown: the server may be unchanged, resetting, or booting the image.",
      "Restoration unknown: no phase/error fields were returned, so no rollback state is available.",
      "Retry: no automatic retry was sent. Read the drive and power state afresh, inspect the console and audit, then deliberately confirm any new attempt.",
    ], { phase: "response", bootResult: "unknown", restoration: "unknown" });
  }

  function bootFailureEvidence(error, context) {
    const payload = error && error.data && typeof error.data === "object" ? error.data : null;
    if (payload && (payload.phase || payload.step)) return bootPhaseEvidence(payload, context);
    // A flat hub ToolError is pre-orchestration evidence only for a client-side denial or
    // validation/contention response. A 5xx proxy/hub envelope may instead mean the real
    // answer was lost while work continued, so it must stay in the unknown-response path.
    if (payload && payload.error && error && typeof error.status === "number" && error.status < 500) {
      return bootRejectionEvidence(payload, context);
    }
    return lostResponseEvidence(error, context);
  }

  // Compatibility for older direct unit users: one sentence, still without a
  // boot-success claim.  The interactive UI renders bootAcceptedEvidence instead.
  function bootLine(result) {
    const evidence = bootAcceptedEvidence(result);
    return evidence.headline + ". " + evidence.lines.slice(1).join(" ");
  }

  const api = {
    bootIntentLine,
    bootConfirmation,
    bootAcceptedEvidence,
    bootPhaseEvidence,
    bootRejectionEvidence,
    lostResponseEvidence,
    bootFailureEvidence,
    bootLine,
    overrideDescription,
  };
  root.KvmVmediaBootEvidence = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
