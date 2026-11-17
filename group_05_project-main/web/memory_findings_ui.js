document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("memory-finding-form");
  const status = document.getElementById("memory-finding-status");
  const latest = document.getElementById("memory-finding-latest");
  const history = document.getElementById("memory-finding-history");
  if (!form || !status || !latest) return;

  function firstEvidence(finding) {
    return Array.isArray(finding.evidence) && finding.evidence.length ? finding.evidence[0] : "source unavailable";
  }

  function renderHistory(findings) {
    if (!history) return;
    history.replaceChildren();
    // Newest first; the API returns file order.
    for (const finding of [...findings].reverse()) {
      const confidence = typeof finding.confidence === "number" ? finding.confidence : null;
      const item = document.createElement("li");
      item.dataset.tone = confidence !== null && confidence >= 0.7 ? "fault" : "warn";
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
      history.appendChild(item);
    }
  }

  async function loadFindings() {
    try {
      const response = await fetch("/api/diagnostics/memory/history", { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      const findings = Array.isArray(data?.findings)
        ? data.findings.filter((item) => item && typeof item === "object") : [];
      renderHistory(findings);
      const finding = findings[findings.length - 1];
      latest.textContent = finding
        ? `Latest: ${finding.machine_id || "unknown target"} · ${finding.slot_label || "unknown slot"} · ${firstEvidence(finding)}`
        : "Latest finding: none recorded.";
    } catch (error) {
      latest.textContent = `Latest finding unavailable: ${error.message}`;
      if (history) history.replaceChildren();
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const machine = form.elements.machine_id.value.trim();
    const slot = form.elements.slot_label.value.trim();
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
        body: JSON.stringify({ machine_id: machine, slot_label: slot,
                               evidence: [evidence], actionable: [], confidence }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      status.textContent = "Finding recorded as supplied evidence. Review it in the report.";
      status.dataset.tone = "ok";
      form.reset();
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
