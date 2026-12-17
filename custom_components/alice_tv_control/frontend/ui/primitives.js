/**
 * Layer 2: Atomic DOM primitives aligned with XFree UI Kit.
 * Zero framework runtime dependencies.
 */

export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class" || k === "className") {
      node.className = String(v);
    } else if (k === "dataset" && typeof v === "object") {
      for (const [dk, dv] of Object.entries(v)) {
        if (dv !== undefined && dv !== null) node.dataset[dk] = String(dv);
      }
    } else if (k === "style" && typeof v === "object") {
      Object.assign(node.style, v);
    } else if (k.startsWith("on") && typeof v === "function") {
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else if (v === true) {
      node.setAttribute(k, "");
    } else {
      node.setAttribute(k, String(v));
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === undefined || child === null || child === false) continue;
    if (typeof child === "string" || typeof child === "number") {
      node.appendChild(document.createTextNode(String(child)));
    } else {
      node.appendChild(child);
    }
  }
  return node;
}

export function badge({ text = "", extraClass = "", id = "" } = {}) {
  return el("span", {
    id: id || undefined,
    class: ["badge", extraClass].filter(Boolean).join(" "),
  }, String(text));
}

export function button({
  text = "",
  variant = "pill", // "pill" | "primary" | "secondary" | "tab" | "preset"
  href = "",
  download = "",
  focused = false,
  active = false,
  id = "",
  attrs = {},
  onClick = null,
} = {}) {
  const map = {
    pill: "pill-btn",
    primary: "primary-btn",
    secondary: "secondary-btn",
    tab: "tab-btn",
    preset: "preset-btn",
  };
  const cls = [
    map[variant] || "pill-btn",
    active ? "active" : "",
    focused ? "focused" : "",
    attrs.class || "",
  ]
    .filter(Boolean)
    .join(" ");

  const merged = { ...attrs, class: cls };
  if (id) merged.id = id;
  if (href) {
    merged.href = href;
    if (download) merged.download = download;
    return el("a", merged, text);
  }
  merged.type = merged.type || "button";
  if (typeof onClick === "function") merged.onClick = onClick;
  return el("button", merged, text);
}

export function settingRow({
  label = "",
  desc = "",
  value = "",
  focused = false,
  selectable = false,
  onClick = null,
} = {}) {
  return el(
    "div",
    {
      class: focused ? "setting-row focused" : "setting-row",
      onClick: typeof onClick === "function" ? onClick : undefined,
    },
    [
      el("div", { class: "setting-label" }, [
        el("strong", {}, label),
        desc ? el("span", {}, desc) : null,
      ]),
      el("div", { class: "setting-value" }, [
        String(value),
        selectable ? el("span", { class: "setting-chevron" }, "▾") : null,
      ]),
    ]
  );
}

export function formatLiveLabel(cam, { gridMode } = {}) {
  if (gridMode === "mosaic") return "LIVE";
  return "LIVE";
}

export function buildCameraBadges(targetEl, cam, { streamTag = "", gridMode = "mosaic" } = {}) {
  targetEl.innerHTML = "";
  if (cam.last_plate) {
    targetEl.appendChild(badge({ text: cam.last_plate, extraClass: "badge-plate" }));
  }
  if (cam.person_detected) {
    targetEl.appendChild(badge({ text: "Человек", extraClass: "badge-person" }));
  }
  if (cam.ptz && cam.ptz.is_ptz) {
    targetEl.appendChild(badge({ text: "PTZ", extraClass: "badge-ptz" }));
  }
  if (!cam.enabled) {
    targetEl.appendChild(badge({ text: "Выкл", extraClass: "badge-off" }));
  } else if (streamTag === "LIVE") {
    const liveText = formatLiveLabel(cam, { gridMode });
    targetEl.appendChild(
      el("span", { class: "badge badge-live", "aria-label": liveText }, [
        el("span", { class: "badge-live-text" }, liveText),
      ])
    );
  } else if (streamTag === "CONNECTING") {
    targetEl.appendChild(badge({ text: "Подкл.", extraClass: "badge-connecting" }));
  } else if (streamTag === "SNAPSHOT" || streamTag === "JPG") {
    targetEl.appendChild(badge({ text: "Фото", extraClass: "badge-jpg" }));
  }
}
