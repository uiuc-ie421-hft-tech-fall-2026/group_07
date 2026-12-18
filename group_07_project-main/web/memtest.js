document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("memtest-review");
  const status = document.getElementById("memtest-result");
  const finding = document.getElementById("memory-finding-form");
  if (!form || !finding) return;
  let revision = 0;
  form.addEventListener("input", () => { revision++; status.textContent = ""; });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const current = ++revision;
    const body = { machine_id: form.elements.machine_id.value.trim(), transcript: form.elements.transcript.value };
    status.textContent = "Checking the report…";
    try {
      const response = await fetch("/hub/api/memtest", { method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const result = await response.json();
      if (current !== revision) return;
      if (!response.ok) throw new Error(result.error || "Report unavailable");
      status.textContent = result.next_step;
      if (!result.draft) return;
      if (!window.confirm("Fill the finding form for " + body.machine_id + ", slot " + result.draft.slot_label +
          "? This replaces any unsaved draft.")) {
        status.textContent = "Existing form left unchanged.";
        return;
      }
      for (const field of ["machine_id", "slot_label", "locator", "evidence", "confidence"]) {
        finding.elements[field].value = result.draft[field];
      }
      document.getElementById("component-map-machine").value = body.machine_id;
      finding.elements.slot_label.focus();
    } catch (error) {
      if (current === revision) status.textContent = error.message;
    }
  });
});
