document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("memory-finding-form");
  const status = document.getElementById("memory-finding-status");
  const latest = document.getElementById("memory-finding-latest");
  const history = document.getElementById("memory-finding-history");
  const slots = document.getElementById("memory-slot-list");
  if (!form || !status || !latest) return;

  function firstEvidence(finding) {
    return Array.isArray(finding.evidence) && finding.evidence.length ? finding.evidence[0] : "source unavailable";
  }

  function renderSlots(findings) {
    if (!slots) return;
    slots.replaceChildren();
    const bySlot = new Map();
    for (const finding of findings) {
      if (typeof finding.machine_id !== "string" || typeof finding.slot_label !== "string") continue;
      bySlot.set(JSON.stringify([finding.machine_id, finding.slot_label]), finding);
    }
    for (const finding of bySlot.values()) {
      const item = document.createElement("li");
      item.dataset.tone = finding.resolved ? "ok" : "fault";
      const label = document.createElement("strong");
      label.textContent = `${finding.machine_id} · ${finding.slot_label}`;
      const state = document.createElement("span");
      state.textContent = finding.resolved ? "Resolved finding" : "Open finding";
      item.append(label, state);
      slots.appendChild(item);
    }
  }

  function renderHistory(findings) {
    if (!history) return;
    history.replaceChildren();
    // Newest first; the API returns file order.
    for (const finding of [...findings].reverse()) {
      const confidence = typeof finding.confidence === "number" ? finding.confidence : null;
      const item = document.createElement("li");
      const resolved = finding.resolved && typeof finding.resolved === "object" ? finding.resolved : null;
      item.dataset.tone = resolved ? "ok" : confidence !== null && confidence >= 0.7 ? "fault" : "warn";
      const heading = document.createElement("span");
      heading.className = "record-title";
      heading.textContent = `${finding.machine_id || "unknown target"} · ${finding.slot_label || "unknown slot"}` +
        (confidence === null ? "" : ` · confidence ${confidence.toFixed(2)}`);
      const meta = document.createElement("span");
      meta.className = "record-meta";
      meta.textContent = `${finding.recorded_at || "time unavailable"} · ${finding.recorded_by || "unknown"}`;
      const evidence = document.createElement("span");
      evidence.textContent = Array.isArray(finding.evidence) && finding.evidence.length
        ? finding.evidence.join("; ") : "No evidence text recorded";
      item.append(heading, meta, evidence);
      if (typeof finding.locator === "string" && finding.locator) {
        const locator = document.createElement("span");
        locator.className = "record-meta";
        locator.textContent = `Source locator: ${finding.locator}`;
        item.appendChild(locator);
      }
      if (resolved) {
        const closed = document.createElement("span");
        closed.className = "record-meta";
        closed.textContent = `Resolved ${resolved.resolved_at || "at an unknown time"} by ${resolved.resolved_by || "unknown"}: ${resolved.note || "no note"}`;
        item.appendChild(closed);
      } else {
        item.appendChild(resolveForm(finding));
      }
      history.appendChild(item);
    }
  }

  // One line per open finding: say what was done, then close it.
  function resolveForm(finding) {
    const row = document.createElement("form");
    row.className = "inline-form";
    const note = document.createElement("input");
    note.className = "text-input";
    note.maxLength = 512;
    note.required = true;
    note.placeholder = "What was done (reseated, replaced, retested…)";
    note.setAttribute("aria-label", `Resolution note for ${finding.slot_label || "this finding"}`);
    const button = document.createElement("button");
    button.className = "btn btn-sm";
    button.type = "submit";
    button.textContent = "Resolve";
    row.append(note, button);
    row.addEventListener("submit", async (event) => {
      event.preventDefault();
      const text = note.value.trim();
      if (!text) return;
      button.disabled = true;
      try {
        const response = await fetch("/api/diagnostics/memory/resolve", {
          method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ machine_id: finding.machine_id, slot_label: finding.slot_label, note: text }),
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        status.textContent = `Finding for ${finding.slot_label || "slot"} resolved.`;
        status.dataset.tone = "ok";
        await loadFindings();
        document.dispatchEvent(new CustomEvent("console:refresh"));
      } catch (error) {
        status.textContent = `Could not resolve finding: ${error.message}`;
        status.dataset.tone = "fault";
        button.disabled = false;
      }
    });
    return row;
  }

  async function loadFindings() {
    try {
      const response = await fetch("/api/diagnostics/memory/history", { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      const findings = Array.isArray(data?.findings)
        ? data.findings.filter((item) => item && typeof item === "object") : [];
      renderHistory(findings);
      renderSlots(findings);
      const finding = findings[findings.length - 1];
      const open = findings.filter((item) => !item.resolved).length;
      latest.textContent = finding
        ? `${open} open of ${findings.length} recorded. Latest: ${finding.machine_id || "unknown target"} · ${finding.slot_label || "unknown slot"} · ${firstEvidence(finding)}${finding.resolved ? " (resolved)" : ""}`
        : "Latest finding: none recorded.";
    } catch (error) {
      latest.textContent = `Latest finding unavailable: ${error.message}`;
      if (history) history.replaceChildren();
      if (slots) slots.replaceChildren();
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const machine = form.elements.machine_id.value.trim();
    const slot = form.elements.slot_label.value.trim();
    const locator = form.elements.locator?.value.trim() || "";
    const evidence = form.elements.evidence.value.trim();
    const confidenceText = form.elements.confidence.value.trim();
    const confidence = Number(confidenceText);
    if (!machine || !slot || !evidence || !confidenceText || !Number.isFinite(confidence) || confidence < 0 || confidence > 1) {
      status.textContent = "Enter a target, slot, evidence source, and confidence from 0 to 1.";
      status.dataset.tone = "fault";
      return;
    }
    const button = form.querySelector("button[type=submit]");
    if (button) button.disabled = true;
    status.textContent = "Recording finding…";
    status.dataset.tone = "unknown";
    try {
      const response = await fetch("/api/diagnostics/memory", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ machine_id: machine, slot_label: slot, ...(locator ? { locator } : {}),
                               evidence: [evidence], actionable: [], confidence }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      status.textContent = "Finding recorded as supplied evidence. Review it in the report.";
      status.dataset.tone = "ok";
      form.reset();
      const mapTarget = document.getElementById("component-map-machine");
      if (mapTarget && mapTarget.value === machine) document.getElementById("component-map-load")?.click();
      await loadFindings();
      document.dispatchEvent(new CustomEvent("console:refresh"));
    } catch (error) {
      status.textContent = `Could not record finding: ${error.message}`;
      status.dataset.tone = "fault";
    } finally {
      if (button) button.disabled = false;
    }
  });

  loadFindings();
});
