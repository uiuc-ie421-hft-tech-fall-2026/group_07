document.addEventListener("DOMContentLoaded", () => {
  const buttons = [...document.querySelectorAll("[data-tab-button]")];
  const panels = [...document.querySelectorAll("[data-panel-tab]")];
  if (!buttons.length || !panels.length) return;

  function selectTab(name, focus = false) {
    for (const button of buttons) {
      const active = button.dataset.tabButton === name;
      if (active) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
      if (active && focus) button.focus();
    }
    for (const panel of panels) panel.hidden = panel.dataset.panelTab !== name;
    // Views that only poll while shown refresh as soon as they are opened.
    if (typeof document.dispatchEvent === "function" && typeof CustomEvent === "function") {
      document.dispatchEvent(new CustomEvent("console:tab", { detail: name }));
    }
  }

  buttons.forEach((button, index) => {
    button.addEventListener("click", () => selectTab(button.dataset.tabButton));
    button.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      const visible = buttons.filter((candidate) => !candidate.hidden);
      const current = visible.indexOf(button);
      const direction = event.key === "ArrowRight" ? 1 : -1;
      const next = (current + direction + visible.length) % visible.length;
      selectTab(visible[next].dataset.tabButton, true);
    });
  });
  // Open on the first section the operator can see.
  const first = buttons.find((button) => !button.hidden) || buttons[0];
  selectTab(first.dataset.tabButton);
});
