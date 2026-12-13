import { badge, button, el } from "../ui/primitives.js";

function bindPtzHoldButton(node, onStart, onEnd) {
  let pressed = false;
  const start = (ev) => {
    ev.preventDefault();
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
  return node;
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

  const prevBtn = button({ text: "◀", variant: "pill", id: "btn-fs-prev", onClick: onPrev });
  const nextBtn = button({ text: "▶", variant: "pill", id: "btn-fs-next", onClick: onNext });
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
    text: "Сетка",
    variant: "pill",
    id: "btn-back-grid",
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
  const zoomGroup = el("div", { class: "ptz-zoom-group hidden", id: "ptz-zoom-group" }, [
    zoomInBtn,
    zoomOutBtn,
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

  const ptzCrosshair = el("div", { id: "ptz-crosshair", class: "ptz-crosshair hidden" }, [
    ...ptzArrowNodes,
    zoomGroup,
    el("div", { class: "ptz-badge" }, "РЕЖИМ PTZ"),
  ]);

  const hudTop = el("div", { class: "fs-hud-top" }, [
    el("div", { class: "fs-title-group" }, [
      camNameEl,
      transportEl,
      qualityBtn,
      plateBadgeEl,
    ]),
    el("div", { class: "fs-status-group" }, [
      prevBtn,
      nextBtn,
      presetsBtn,
      ptzToggleBtn,
      zoomInHudBtn,
      zoomOutHudBtn,
      homeBtn,
      holdReturnBtn,
      castTvBtn,
      backGridBtn,
    ]),
  ]);

  return {
    hudTop,
    ptzCrosshair,
    zoomGroup,
    ptzArrows,
    zoomButtons,
    hudButtons: [
      qualityBtn,
      prevBtn,
      nextBtn,
      presetsBtn,
      ptzToggleBtn,
      zoomInHudBtn,
      zoomOutHudBtn,
      homeBtn,
      holdReturnBtn,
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
