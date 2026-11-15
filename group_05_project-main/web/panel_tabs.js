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
  }

  buttons.forEach((button, index) => {
    button.addEventListener("click", () => selectTab(button.dataset.tabButton));
    button.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      const direction = event.key === "ArrowRight" ? 1 : -1;
      const next = (index + direction + buttons.length) % buttons.length;
      selectTab(buttons[next].dataset.tabButton, true);
    });
  });
  selectTab("control");
});
