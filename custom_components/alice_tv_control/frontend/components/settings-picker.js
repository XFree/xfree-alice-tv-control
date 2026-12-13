import { el } from "../ui/primitives.js";

/**
 * Render focus-locked option picker modal inside TV Settings.
 */
export function renderSettingsPicker({ backdropEl, row, activeIndex, onSelect }) {
  if (!row || !Array.isArray(row.options)) {
    backdropEl.classList.add("hidden");
    backdropEl.innerHTML = "";
    return;
  }
  const curVal = row.getValue ? row.getValue() : undefined;
  let focusedOptEl = null;
  const listEl = el("div", { class: "picker-list" });
  row.options.forEach((opt, idx) => {
    const selected = opt.value === curVal;
    const focused = idx === activeIndex;
    const item = el(
      "button",
      {
        type: "button",
        class: ["picker-option", selected ? "selected" : "", focused ? "focused" : ""]
          .filter(Boolean)
          .join(" "),
        onClick: () => onSelect(opt.value),
      },
      [
        el("span", {}, opt.label),
        el("span", { class: "picker-check" }, selected ? "✓" : ""),
      ]
    );
    if (focused) focusedOptEl = item;
    listEl.appendChild(item);
  });

  backdropEl.innerHTML = "";
  backdropEl.appendChild(
    el("div", { class: "picker-modal" }, [
      el("div", { class: "picker-header" }, [
        el("strong", {}, row.label),
        row.desc ? el("span", {}, row.desc) : null,
      ]),
      listEl,
      el("div", { class: "picker-hint" }, "▲/▼: выбор · OK: применить · Back: отмена"),
    ])
  );
  backdropEl.classList.remove("hidden");
  if (focusedOptEl && typeof focusedOptEl.scrollIntoView === "function") {
    focusedOptEl.scrollIntoView({ block: "nearest" });
  }
}
