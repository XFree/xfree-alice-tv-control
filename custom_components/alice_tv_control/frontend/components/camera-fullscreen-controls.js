import { badge, button, el } from "../ui/primitives.js";

function bindPtzHoldButton(node, onStart, onEnd) {
  let pressed = false;
  const start = (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    if (pressed) return;
    pressed = true;
    node.classList.add("active");
    onStart();
  };
  const end = (ev) => {
    if (!pressed) return;
    pressed = false;
    node.classList.remove("active");
    if (ev) ev.preventDefault();
    onEnd();
  };
  node.addEventListener("pointerdown", start);
  node.addEventListener("pointerup", end);
  node.addEventListener("pointercancel", end);
  node.addEventListener("pointerleave", end);
  node.addEventListener("click", (ev) => ev.stopPropagation());
  return node;
}

function bindTapOrHoldButton(node, { onTap, onHold, holdMs = 550 }) {
  let pressed = false;
  let held = false;
  let timer = null;
  const clear = () => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };
  node.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    if (pressed) return;
    pressed = true;
    held = false;
    node.classList.add("active");
    clear();
    timer = setTimeout(() => {
      timer = null;
      held = true;
      pressed = false;
      node.classList.remove("active");
      if (onHold) onHold();
    }, holdMs);
  });
  node.addEventListener("pointerup", (ev) => {
    clear();
    if (!pressed) return;
    const wasHeld = held;
    pressed = false;
    held = false;
    node.classList.remove("active");
    if (ev) ev.preventDefault();
    if (!wasHeld && onTap) onTap();
  });
  const cancel = () => {
    clear();
    if (!pressed) return;
    pressed = false;
    held = false;
    node.classList.remove("active");
  };
  node.addEventListener("pointercancel", cancel);
  node.addEventListener("pointerleave", cancel);
  node.addEventListener("click", (ev) => {
    ev.stopPropagation();
    ev.preventDefault();
  });
  return node;
}

export function bindFullscreenInteractions(host, stageEl, hudEl) {
  let lastMouseWakeAt = 0;
  host.listen(stageEl, "click", () => {
    if (!host._active) return;
    if (hudEl.classList.contains("dimmed")) {
      host.wakeHud();
      return;
    }
    if (host._presetBarOpen) {
      host._presetBarOpen = false;
      host._renderPresetBar(host._cam);
      host.wakeHud();
      return;
    }
    if (!host._ptzMode) {
      host.dimHud();
    } else {
      host.wakeHud();
    }
  });
  host.listen(hudEl, "pointerdown", () => {
    if (host._active && !hudEl.classList.contains("dimmed")) host.wakeHud();
  });
  host.listen(host, "pointermove", (ev) => {
    if (!host._active || ev.pointerType !== "mouse") return;
    const now = Date.now();
    if (hudEl.classList.contains("dimmed") || now - lastMouseWakeAt > 400) {
      lastMouseWakeAt = now;
      host.wakeHud();
    }
  });
}

export function createFullscreenControls({
  onPrev,
  onNext,
  onQuality,
  onTogglePresets,
  onTogglePtz,
  onPtzHome,
  onPtzZoomStep,
  onHoldReturn,
  onCastToTv,
  onShowGrid,
  onPtzMoveStart,
  onPtzZoomStart,
  onPtzStop,
  onToggleFocusMode,
  onAutofocus,
}) {
  const camNameEl = el("span", { class: "fs-cam-name", id: "fs-cam-name" }, "—");
  const transportEl = badge({ text: "WebRTC", extraClass: "badge-transport", id: "fs-transport" });
  const qualityBtn = el(
    "button",
    {
      type: "button",
      id: "fs-quality",
      class: "badge badge-quality badge-btn",
      title: "Переключить качество (Высокое / Низкое)",
      onClick: onQuality,
    },
    "Высокое"
  );
  const plateBadgeEl = badge({ text: "", extraClass: "badge-plate hidden", id: "fs-plate-badge" });

  const prevBtn = button({ text: "◀", variant: "pill", id: "btn-fs-prev", attrs: { class: "fs-nav-btn" }, onClick: onPrev });
  const nextBtn = button({ text: "▶", variant: "pill", id: "btn-fs-next", attrs: { class: "fs-nav-btn" }, onClick: onNext });
  const presetsBtn = button({
    text: "Пресеты",
    variant: "pill",
    id: "btn-fs-presets",
    attrs: { class: "hidden" },
    onClick: onTogglePresets,
  });
  const ptzToggleBtn = button({
    text: "PTZ",
    variant: "pill",
    id: "btn-fs-ptz",
    attrs: { class: "hidden badge-ptz" },
    onClick: onTogglePtz,
  });
  const zoomInHudBtn = button({
    text: "Зум +",
    variant: "pill",
    id: "btn-fs-zoom-in",
    attrs: { class: "hidden" },
    onClick: () => onPtzZoomStep && onPtzZoomStep("in"),
  });
  const zoomOutHudBtn = button({
    text: "Зум −",
    variant: "pill",
    id: "btn-fs-zoom-out",
    attrs: { class: "hidden" },
    onClick: () => onPtzZoomStep && onPtzZoomStep("out"),
  });
  const homeBtn = button({
    text: "Дом",
    variant: "pill",
    id: "btn-fs-home",
    attrs: { class: "hidden" },
    onClick: onPtzHome,
  });
  const returnTimerEl = el("span", { id: "fs-return-timer" }, "--");
  const holdReturnBtn = button({
    text: ["Возврат: ", returnTimerEl],
    variant: "pill",
    id: "btn-hold-return",
    attrs: { class: "hidden" },
    onClick: onHoldReturn,
  });
  const castTvBtn = button({
    text: "На ТВ",
    variant: "pill",
    id: "btn-fs-cast",
    attrs: { class: "hidden" },
    onClick: onCastToTv,
  });
  const backGridBtn = button({
    text: "← Сетка",
    variant: "pill",
    id: "btn-back-grid",
    attrs: { class: "fs-btn-back" },
    onClick: onShowGrid,
  });

  const zoomInBtn = bindPtzHoldButton(
    el("button", { type: "button", class: "ptz-zoom-btn", dataset: { ptzZoom: "in" } }, "＋"),
    () => onPtzZoomStart("in"),
    onPtzStop
  );
  const zoomOutBtn = bindPtzHoldButton(
    el("button", { type: "button", class: "ptz-zoom-btn", dataset: { ptzZoom: "out" } }, "－"),
    () => onPtzZoomStart("out"),
    onPtzStop
  );
  const focusKeyDot = el("span", { class: "ptz-key-dot", "aria-hidden": "true" });
  const focusToggleTextEl = el("span", { class: "ptz-focus-label" }, "Фокус");
  const focusToggleBtn = bindTapOrHoldButton(
    button({
      text: [focusKeyDot, focusToggleTextEl],
      variant: "pill",
      id: "btn-ptz-focus-toggle",
      attrs: { class: "ptz-focus-toggle hidden", title: "Нажатие: Зум / Фокус · Удержание: Автофокус (AF)" },
    }),
    {
      onTap: () => onToggleFocusMode && onToggleFocusMode(),
      onHold: () => onAutofocus && onAutofocus(),
      holdMs: 550,
    }
  );
  const zoomGroup = el("div", { class: "ptz-zoom-group hidden", id: "ptz-zoom-group" }, [
    zoomInBtn,
    zoomOutBtn,
    focusToggleBtn,
  ]);
  const zoomButtons = { in: zoomInBtn, out: zoomOutBtn };

  const ptzArrows = {};
  const ptzArrowNodes = [["up", "▲"], ["down", "▼"], ["left", "◀"], ["right", "▶"]].map(([dir, glyph]) => {
    const node = bindPtzHoldButton(
      el("div", { class: `ptz-arrow ptz-${dir}`, dataset: { ptzDir: dir } }, glyph),
      () => onPtzMoveStart(dir),
      onPtzStop
    );
    ptzArrows[dir] = node;
    return node;
  });

  const ptzBadgeEl = el("div", { class: "ptz-badge", id: "ptz-badge" }, "РЕЖИМ PTZ");
  const ptzCrosshair = el("div", { id: "ptz-crosshair", class: "ptz-crosshair hidden" }, [
    ...ptzArrowNodes,
    zoomGroup,
    ptzBadgeEl,
  ]);

  const hudTop = el("div", { class: "fs-hud-top" }, [
    el("div", { class: "fs-title-group" }, [
      camNameEl,
      transportEl,
      qualityBtn,
      plateBadgeEl,
    ]),
    el("div", { class: "fs-status-group" }, [
      el("div", { class: "fs-cam-actions" }, [
        presetsBtn,
        ptzToggleBtn,
        zoomInHudBtn,
        zoomOutHudBtn,
        homeBtn,
        holdReturnBtn,
      ]),
      el("div", { class: "fs-nav-actions" }, [
        prevBtn,
        nextBtn,
        castTvBtn,
        backGridBtn,
      ]),
    ]),
  ]);

  return {
    hudTop,
    ptzCrosshair,
    ptzBadgeEl,
    zoomGroup,
    focusToggleBtn,
    ptzArrows,
    zoomButtons,
    hudButtons: [
      qualityBtn,
      presetsBtn,
      ptzToggleBtn,
      zoomInHudBtn,
      zoomOutHudBtn,
      homeBtn,
      holdReturnBtn,
      prevBtn,
      nextBtn,
      castTvBtn,
      backGridBtn,
    ],
    camNameEl,
    transportEl,
    qualityBtn,
    ptzToggleBtn,
    presetsBtn,
    zoomInHudBtn,
    zoomOutHudBtn,
    homeBtn,
    castTvBtn,
    holdReturnBtn,
    returnTimerEl,
    plateBadgeEl,
  };
}

export function syncFullscreenPtzUi(host, cam) {
  const isPtz = Boolean(cam.ptz && cam.ptz.is_ptz);
  const hasPresets = Boolean(cam.ptz && cam.ptz.presets && cam.ptz.presets.length > 0);
  const hasZoom = Boolean(isPtz && cam.ptz.has_zoom);
  const hasFocus = Boolean(isPtz && cam.ptz.has_focus);
  if (!isPtz || !hasFocus) host._ptzFocusMode = false;
  if (!isPtz) host._ptzMode = false;

  const focusActive = Boolean(isPtz && host._ptzMode && hasFocus && host._ptzFocusMode);
  host._ptzBtnEl.classList.toggle("hidden", !isPtz);
  host._ptzBtnEl.classList.toggle("active", isPtz && host._ptzMode);
  host._presetsBtnEl.classList.toggle("hidden", !hasPresets);
  host._presetsBtnEl.classList.toggle("active", hasPresets && host._presetBarOpen);
  host._zoomInHudBtn.classList.toggle("hidden", !hasZoom || host._ptzMode);
  host._zoomOutHudBtn.classList.toggle("hidden", !hasZoom || host._ptzMode);
  host._homeBtnEl.classList.toggle("hidden", !isPtz);
  host._ptzCrosshair.classList.toggle("hidden", !(isPtz && host._ptzMode));
  host._zoomGroupEl.classList.toggle("hidden", !(isPtz && host._ptzMode && (hasZoom || hasFocus)));
  host._zoomGroupEl.classList.toggle("focus-active", focusActive);

  if (host._ptzBadgeEl) {
    host._ptzBadgeEl.textContent = focusActive
      ? "РЕЖИМ PTZ · ФОКУС"
      : hasZoom || hasFocus
      ? "РЕЖИМ PTZ · ЗУМ"
      : "РЕЖИМ PTZ";
    host._ptzBadgeEl.classList.toggle("focus-active", focusActive);
  }
  if (host._focusToggleBtn) {
    host._focusToggleBtn.classList.toggle("hidden", !(isPtz && host._ptzMode && hasFocus));
    const lbl = host._focusToggleBtn.querySelector(".ptz-focus-label");
    if (lbl) lbl.textContent = focusActive ? "Зум" : "Фокус";
  }

  let hintsText = "◀/▶: Камеры · ▲: Панель и качество · Back: Сетка";
  if (host._ptzMode) {
    const parts = ["Стрелки: Поворот"];
    if (hasZoom || hasFocus) parts.push(focusActive ? "CH+/CH-: Фокус" : "CH+/CH-: Зум");
    if (hasFocus) parts.push("Жёлтая / ⏯: Зум↔Фокус (удерж.: AF)");
    if (cam.ptz && cam.ptz.auto_return_seconds > 0) parts.push("Menu (≡): Удержать");
    parts.push("1-9: Пресет", "0: Дом", "OK/Back: Выйти");
    hintsText = parts.join(" · ");
  } else if (host._presetBarOpen) {
    hintsText = "Стрелки: Выбор пресета · OK: Перейти · Back: Закрыть";
  } else if (host._hudFocusMode) {
    hintsText = "◀/▶: Панель (Качество/Пресеты/PTZ/Зум/Дом) · OK: Нажать · ▼/Back: Скрыть";
  } else if (isPtz) {
    hintsText = "◀/▶: Камеры · ▲: Панель и качество · ▼: Пресеты · OK: Режим PTZ · Back: Сетка";
  }
  host._hintsEl.textContent = hintsText;
  return { isPtz, hasPresets, hasZoom, hasFocus };
}
