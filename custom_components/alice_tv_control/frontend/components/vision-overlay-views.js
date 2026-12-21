/**
 * Чистые рендер-функции представлений ТВ-оверлея Frigate GenAI (список событий, медиа, баннер).
 */

import { el } from "../ui/primitives.js";

export function formatEventTime(ts) {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return "";
  try {
    return new Date(n * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  } catch (_) {
    return "";
  }
}

export function renderLiveAnswerView(payload, { onClose }) {
  const ans = payload.answer || {};
  const banner = el("div", { class: "vision-live-banner" });
  const header = el("div", { class: "vision-live-head" });
  header.append(
    el("span", { class: "vision-pill" }, "AI Обзор"),
    el("span", { class: "vision-live-cam" }, ans.camera || ""),
    el("button", { class: "vision-btn-close", type: "button", onClick: onClose }, "✕")
  );
  banner.append(header, el("div", { class: "vision-live-text" }, ans.text || ""));
  return banner;
}

const VISION_PRESETS = [
  { id: "people", label: "Люди сегодня", period: "today", severity: "all", labels: ["person"] },
  { id: "today", label: "Все за сегодня", period: "today", severity: "alert", labels: null },
  { id: "night", label: "Ночь", period: "night", severity: "alert", labels: null },
  { id: "hour", label: "Час", period: "last_hour", severity: "all", labels: null },
];

export function renderEventsListView(payload, { selectedIdx, urlBuilder, onSelectCard, onSelectPreset, onClose }) {
  const events = Array.isArray(payload.events) ? payload.events : [];
  const sheet = el("div", { class: "vision-sheet" });

  const head = el("div", { class: "vision-header" });
  const titleWrap = el("div", { class: "vision-title-wrap" });
  titleWrap.append(
    el("span", { class: "vision-pill" }, "События"),
    el("h2", { class: "vision-title" }, `Сводка ${payload.period_label || "за ночь"}`),
    el("span", { class: "vision-count" }, `${events.length}`)
  );
  const actions = el("div", { class: "vision-header-actions" });
  if (onSelectPreset) {
    const labelStr = String(payload.period_label || "").toLowerCase();
    VISION_PRESETS.forEach((p) => {
      const active = (p.id === "people" && labelStr.includes("люди")) || (p.id === "night" && labelStr.includes("ноч")) || (p.id === "hour" && labelStr.includes("час")) || (p.id === "today" && !labelStr.includes("люди") && labelStr.includes("сегодня"));
      actions.append(el("button", { class: `vision-btn${active ? " vision-btn-primary" : ""}`, type: "button", onClick: () => onSelectPreset(p) }, p.label));
    });
  }
  actions.append(el("button", { class: "vision-btn", type: "button", onClick: onClose }, "Закрыть"));
  head.append(titleWrap, actions);
  sheet.append(head);

  if (events.length === 0) {
    sheet.append(el("div", { class: "vision-empty" }, "За выбранный период значимых событий не зафиксировано. Всё спокойно."));
  } else {
    const grid = el("div", { class: "vision-events-grid" });
    events.forEach((ev, i) => {
      const idx = ev.index || i + 1;
      const cls = `vision-card${i === selectedIdx ? " focused" : ""}${Number(ev.threat_level) >= 1 ? " threat" : ""}`;
      const card = el("div", { class: cls, dataset: { idx: String(i) }, onClick: () => onSelectCard(i, idx) });

      const mediaBox = el("div", { class: "vision-card-media" });
      if (ev.snapshot_url) {
        mediaBox.append(el("img", { src: urlBuilder(ev.snapshot_url), alt: ev.camera_label || ev.camera || "", loading: "eager" }));
      }
      mediaBox.append(el("span", { class: "vision-badge-num" }, `#${idx}`));
      const tStr = formatEventTime(ev.start_ts);
      if (tStr) mediaBox.append(el("span", { class: "vision-badge-time" }, tStr));

      const info = el("div", { class: "vision-card-body" });
      const meta = el("div", { class: "vision-card-meta" });
      meta.append(el("span", { class: "vision-card-cam" }, ev.camera_label || ev.camera || ""));
      if (Number(ev.threat_level) >= 1) meta.append(el("span", { class: "vision-badge-threat" }, "Внимание"));
      info.append(meta, el("div", { class: "vision-card-summary" }, ev.short_summary || ev.title || "Событие"));
      card.append(mediaBox, info);
      grid.append(card);
    });
    sheet.append(grid);
  }

  const footer = el("div", { class: "vision-footer" });
  footer.append(
    el("span", { class: "vision-hint" }, payload.hint || "Скажи: «Алиса, включи запись 1» или выбери карточку пультом"),
    el("span", { class: "vision-keys-hint" }, "OK — видео · Menu — описать ИИ · Back — закрыть")
  );
  sheet.append(footer);
  return sheet;
}

export function renderEventMediaView(payload, { hasList, describing = false, urlBuilder, onSwitchMode, onDescribe, onBack, onClose }) {
  const ev = payload.event || {};
  const idx = payload.index || ev.index || 1;
  const mode = payload.mode === "snapshot" ? "snapshot" : "clip";
  const sheet = el("div", { class: "vision-sheet vision-media-sheet" });

  const head = el("div", { class: "vision-header" });
  const titleWrap = el("div", { class: "vision-title-wrap" });
  const tStr = formatEventTime(ev.start_ts);
  titleWrap.append(
    el("span", { class: "vision-pill" }, `#${idx}`),
    el("h2", { class: "vision-title" }, `${ev.camera_label || ev.camera || "Камера"}${tStr ? ` · ${tStr}` : ""}`)
  );

  const controls = el("div", { class: "vision-header-actions" });
  if (onDescribe) {
    controls.append(
      el(
        "button",
        { class: "vision-btn", type: "button", disabled: describing ? "" : null, onClick: () => !describing && onDescribe(idx) },
        describing ? "⏳ Анализирую…" : "✨ Описать ИИ"
      )
    );
  }
  if (mode === "snapshot" && ev.clip_url) {
    controls.append(el("button", { class: "vision-btn vision-btn-primary", type: "button", onClick: () => onSwitchMode(idx, "clip") }, "▶ Включить запись"));
  } else if (mode === "clip" && ev.snapshot_url) {
    controls.append(el("button", { class: "vision-btn", type: "button", onClick: () => onSwitchMode(idx, "snapshot") }, "Скриншот"));
  }
  if (hasList) {
    controls.append(el("button", { class: "vision-btn", type: "button", onClick: onBack }, "← К списку"));
  }
  controls.append(el("button", { class: "vision-btn", type: "button", onClick: onClose }, "Закрыть"));
  head.append(titleWrap, controls);
  sheet.append(head);

  const stage = el("div", { class: "vision-media-stage" });
  const renderSnapshotFallback = (notice = "") => {
    stage.innerHTML = "";
    if (ev.snapshot_url) {
      stage.append(el("img", { class: "vision-media-img", src: urlBuilder(ev.snapshot_url), alt: ev.short_summary || "" }));
    }
    if (notice) stage.append(el("div", { class: "vision-media-notice" }, notice));
  };

  if (mode === "clip" && ev.clip_url) {
    const video = el("video", { class: "vision-media-video", src: urlBuilder(ev.clip_url), controls: "", autoplay: "", playsinline: "" });
    video.addEventListener("error", () => renderSnapshotFallback("Видеоклип недоступен — показан снимок события"));
    stage.append(video);
  } else {
    renderSnapshotFallback();
  }
  sheet.append(stage);

  const footer = el("div", { class: "vision-footer" });
  footer.append(
    el("span", { class: "vision-media-caption" }, ev.short_summary || ev.title || ""),
    el("span", { class: "vision-hint" }, payload.hint || "Back — вернуться к списку")
  );
  sheet.append(footer);
  return sheet;
}

export function buildCommandsMenuItems(cameras = []) {
  const items = [
    { kind: "summary", badge: "События", title: "Кто был сегодня", phrase: "«Алиса, кто заходил в гости» / «кто был сегодня»", preset: { period: "today", severity: "all", labels: ["person"] } },
    { kind: "summary", badge: "События", title: "Все события за сегодня", phrase: "«Алиса, покажи события»", preset: { period: "today", severity: "alert", labels: null } },
    { kind: "summary", badge: "События", title: "Что было ночью", phrase: "«Алиса, что было ночью»", preset: { period: "night", severity: "alert", labels: null } },
    { kind: "summary", badge: "События", title: "За последний час", phrase: "«Алиса, что было за последний час»", preset: { period: "last_hour", severity: "all", labels: null } },
  ];
  (Array.isArray(cameras) ? cameras : []).slice(0, 6).forEach((cam) => {
    const id = cam && cam.camera_id;
    const name = (cam && (cam.name || cam.camera_id)) || "";
    if (!id || !name) return;
    items.push({
      kind: "describe",
      badge: "AI Обзор",
      title: `Что сейчас: ${name}`,
      phrase: `«Алиса, расскажи про ${name}»`,
      camera: id,
    });
  });
  return items;
}

export function renderCommandsMenuView(payload, { selectedIdx, onExecute, onClose }) {
  const items = Array.isArray(payload.items) ? payload.items : [];
  const sheet = el("div", { class: "vision-sheet" });

  const head = el("div", { class: "vision-header" });
  const titleWrap = el("div", { class: "vision-title-wrap" });
  titleWrap.append(
    el("span", { class: "vision-pill" }, "Алиса и ИИ"),
    el("h2", { class: "vision-title" }, "Быстрые команды и фразы")
  );
  head.append(titleWrap, el("button", { class: "vision-btn", type: "button", onClick: onClose }, "Закрыть"));
  sheet.append(head);

  const grid = el("div", { class: "vision-cmd-grid" });
  items.forEach((item, i) => {
    const card = el(
      "button",
      {
        type: "button",
        class: `vision-cmd-card${i === selectedIdx ? " focused" : ""}`,
        dataset: { idx: String(i) },
        onClick: () => onExecute(i, item),
      },
      [
        el("span", { class: "vision-cmd-badge" }, item.badge || "Команда"),
        el("span", { class: "vision-cmd-title" }, item.title || ""),
        el("span", { class: "vision-cmd-phrase" }, item.phrase || ""),
      ]
    );
    grid.append(card);
  });
  sheet.append(grid);

  const footer = el("div", { class: "vision-footer" });
  footer.append(
    el("span", { class: "vision-hint" }, "Навигация в событиях голосом: «покажи событие 1» · «включи запись 1» · «следующее событие»"),
    el("span", { class: "vision-keys-hint" }, "OK — выполнить · Back — закрыть")
  );
  sheet.append(footer);
  return sheet;
}
