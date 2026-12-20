// Turn a reviewed rescue-edac snapshot into draft memory findings.
// Nothing here is recorded automatically: the worst DIMM is copied into the
// memory finding form so an operator can check it before submitting.

function draftFindingsFromEdac(snapshot) {
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  if (!isObject(snapshot) || snapshot.source !== "linux_edac") {
    throw new Error("Expected rescue-edac JSON (source linux_edac)");
  }
  if (typeof snapshot.machine_id !== "string" || !/^[a-z0-9][a-z0-9_-]{0,62}$/.test(snapshot.machine_id)) {
    throw new Error("Snapshot has no valid target ID");
  }
  if (!Array.isArray(snapshot.controllers)) throw new Error("Snapshot has no controllers array");

  const count = (value) => Number.isInteger(value) && value >= 0 ? value : null;
  const observedAt = typeof snapshot.observed_at === "string" ? snapshot.observed_at : "time unknown";
  const drafts = [];
  let unattributed = 0;

  for (const controller of snapshot.controllers) {
    if (!isObject(controller) || typeof controller.id !== "string") continue;
    const dimms = Array.isArray(controller.dimms) ? controller.dimms : [];
    let attributed = 0;
    for (const dimm of dimms) {
      if (!isObject(dimm) || typeof dimm.id !== "string") continue;
      const corrected = count(dimm.corrected);
      const uncorrected = count(dimm.uncorrected);
      if (!corrected && !uncorrected) continue;
      attributed += (corrected || 0) + (uncorrected || 0);
      const label = typeof dimm.label === "string" && dimm.label ? dimm.label : null;
      // Counters are since boot and can come from a transient event, so even an
      // uncorrected error stays below certainty; an unlabelled slot lowers it further.
      let confidence = uncorrected ? 0.8 : 0.5;
      if (!label) confidence -= 0.2;
      const locator = `${controller.id}/${dimm.id}`;
      drafts.push({
        machine_id: snapshot.machine_id,
        slot_label: label || "unknown",
        locator,
        corrected: corrected || 0,
        uncorrected: uncorrected || 0,
        confidence: Math.round(confidence * 100) / 100,
        evidence: `rescue-edac ${observedAt}: ${locator} corrected=${corrected === null ? "unreadable" : corrected} ` +
                  `uncorrected=${uncorrected === null ? "unreadable" : uncorrected}; ` +
                  (label ? `label ${label}` : "no DIMM label reported"),
      });
    }
    const total = (count(controller.corrected) || 0) + (count(controller.uncorrected) || 0);
    if (total > attributed) unattributed += total - attributed;
  }

  drafts.sort((a, b) => b.uncorrected - a.uncorrected || b.corrected - a.corrected ||
                        a.locator.localeCompare(b.locator));

  let summary;
  if (snapshot.status !== "observed" || snapshot.controllers.length === 0) {
    summary = "EDAC was unavailable on the target, so this snapshot says nothing about memory health.";
  } else if (drafts.length === 0) {
    summary = unattributed
      ? `${unattributed} error(s) counted at controller level with no DIMM attribution. Nothing to draft.`
      : "No corrected or uncorrected errors were counted since the rescue image booted.";
  } else {
    const others = drafts.length - 1;
    summary = `Drafted ${drafts[0].locator} (${drafts[0].slot_label}).` +
              (others ? ` ${others} other DIMM(s) also reported errors: ` +
                        drafts.slice(1).map((draft) => draft.locator).join(", ") + "." : "") +
              (unattributed ? ` ${unattributed} further error(s) had no DIMM attribution.` : "") +
              " Review the fields before recording.";
  }
  return { machine_id: snapshot.machine_id, drafts, unattributed, summary };
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("edac-draft-form");
    const status = document.getElementById("edac-draft-status");
    const target = document.getElementById("memory-finding-form");
    const loadLatest = document.getElementById("edac-load-latest");
    const browse = document.getElementById("edac-browse-imported");
    const importedList = document.getElementById("edac-imported-list");
    if (!form || !status || !target) return;

    function transportLabel(observation) {
      if (observation.transport === "rescue_iscsi") return " · iSCSI transfer";
      if (observation.transport === "rescue_nfs" || observation.recorded_by === "rescue_nfs") return " · NFS";
      return "";
    }

    function stageObservation(observation) {
      draftFindingsFromEdac(observation);
      form.elements.snapshot.value = JSON.stringify(observation);
      status.dataset.tone = "warn";
      status.textContent = `Loaded ${observation.machine_id} observed ${observation.observed_at || "at an unknown time"}${transportLabel(observation)}. Review the JSON, then draft a finding.`;
    }

    if (loadLatest) loadLatest.addEventListener("click", async () => {
      loadLatest.disabled = true;
      try {
        const response = await fetch("/api/diagnostics/edac/latest", { credentials: "same-origin" });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const observation = await response.json();
        if (observation === null) {
          form.elements.snapshot.value = "";
          status.dataset.tone = "warn";
          status.textContent = "No imported EDAC observation is available. The rescue export and opt-in importer must be set up first.";
          return;
        }
        stageObservation(observation);
      } catch (error) {
        status.dataset.tone = "fault";
        status.textContent = `Could not load EDAC observation: ${error.message}`;
      } finally {
        loadLatest.disabled = false;
      }
    });

    if (browse && importedList) browse.addEventListener("click", async () => {
      browse.disabled = true;
      importedList.replaceChildren();
      try {
        const response = await fetch("/api/diagnostics/edac/history", { credentials: "same-origin" });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        const observations = Array.isArray(data?.observations) ? data.observations : [];
        for (const observation of [...observations].reverse()) {
          try { draftFindingsFromEdac(observation); } catch (_) { continue; }
          const item = document.createElement("li");
          const select = document.createElement("button");
          select.type = "button";
          select.className = "btn btn-sm";
          select.textContent = `${observation.machine_id} · ${observation.observed_at || "time unknown"}${transportLabel(observation)}`;
          select.addEventListener("click", () => stageObservation(observation));
          item.appendChild(select);
          importedList.appendChild(item);
        }
        status.dataset.tone = importedList.children.length ? "ok" : "warn";
        status.textContent = importedList.children.length
          ? "Choose the target and observation time to review."
          : "No imported EDAC observations are available.";
      } catch (error) {
        status.dataset.tone = "fault";
        status.textContent = `Could not browse EDAC observations: ${error.message}`;
      } finally {
        browse.disabled = false;
      }
    });

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      let result;
      try {
        result = draftFindingsFromEdac(JSON.parse(form.elements.snapshot.value));
      } catch (error) {
        status.dataset.tone = "fault";
        status.textContent = `Invalid snapshot: ${error.message}`;
        return;
      }
      status.dataset.tone = result.drafts.length ? "warn" : "ok";
      status.textContent = result.summary;
      const draft = result.drafts[0];
      if (!draft) return;
      target.elements.machine_id.value = draft.machine_id;
      target.elements.slot_label.value = draft.slot_label;
      if (target.elements.locator) target.elements.locator.value = draft.locator;
      target.elements.evidence.value = draft.evidence;
      target.elements.confidence.value = String(draft.confidence);
      if (typeof target.elements.evidence.focus === "function") target.elements.evidence.focus();
    });
  });
}
