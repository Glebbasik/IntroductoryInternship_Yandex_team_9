(() => {
  "use strict";
  const storageKey = "case4-report-theme";
  const system = matchMedia("(prefers-color-scheme: dark)");
  const options = [["system", "Как в системе"], ["light", "Светлая"], ["dark", "Тёмная"]];
  let selected = "system";
  try {
    const saved = localStorage.getItem(storageKey);
    if (options.some(([value]) => value === saved)) selected = saved;
  } catch {
    // Some browsers restrict storage when opening standalone files.
  }
  function apply() {
    document.documentElement.dataset.theme = selected === "system"
      ? (system.matches ? "dark" : "light")
      : selected;
  }
  apply();
  system.addEventListener("change", apply);

  document.addEventListener("DOMContentLoaded", () => {
    const control = document.createElement("label");
    control.className = "report-theme";
    const caption = document.createElement("span");
    caption.textContent = "Тема";
    const select = document.createElement("select");
    for (const [value, title] of options) select.add(new Option(title, value));
    select.value = selected;
    select.addEventListener("change", () => {
      selected = select.value;
      apply();
      try {
        localStorage.setItem(storageKey, selected);
      } catch {
        // Theme changes still apply for this open page.
      }
    });
    control.append(caption, select);

    const anchor = document.getElementById("download");
    if (anchor) {
      anchor.before(control);
    } else {
      const toolbar = document.createElement("div");
      toolbar.className = "report-theme-bar";
      toolbar.append(control);
      document.querySelector("main").before(toolbar);
    }
  });
})();
