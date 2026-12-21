import { button, el } from "./primitives.js";

/**
 * Top bar component with D-pad header focus management and mode pill formatting.
 */
export function formatGridModeBadge({
  mode,
  mosaicStatus = null,
  webrtcLiveCount = 0,
  cameraCount = 0,
}) {
  if (mode === "webrtc") {
    if (webrtcLiveCount > 0) {
      return `WebRTC · ${webrtcLiveCount}/${cameraCount || webrtcLiveCount} LIVE`;
    }
    return "WebRTC · Подключение…";
  }
  if (mode === "mosaic") {
    if (mosaicStatus && mosaicStatus.isPlaying) {
      const backend = mosaicStatus.hwAccel && mosaicStatus.hwAccel.backend;
      const prefix = backend === "cpu" ? "CPU Мозаика" : "GPU Мозаика";
      const tag = mosaicStatus.transport === "fMP4" ? " · fMP4" : Number.isFinite(mosaicStatus.fps) ? ` · ${Math.round(mosaicStatus.fps)} fps` : "";
      return `${prefix}${tag}`;
    }
    if (mosaicStatus && mosaicStatus.offline) {
      return "Мозаика оффлайн · Снапшоты";
    }
    return "Мозаика · Подключение…";
  }
  return "Снапшоты";
}

export function createHeaderBar({
  isTvSession,
  onOpenEvents,
  onOpenCommands,
  onCastGrid,
  onOpenInstall,
  onOpenSettings,
  onRefresh,
  onPrevPage,
  onNextPage,
}) {
  const sseDot = el("span", { class: "dot", id: "sse-dot" });
  const areaLabel = el("span", { class: "area-pill", id: "area-label" }, "—");
  const modeLabel = el("span", { class: "mode-pill", id: "grid-mode-label" }, "Мозаика");
  const clockEl = el("span", { class: "clock", id: "clock" }, "--:--");

  const btnPrevPage = button({
    text: "◀",
    variant: "pill",
    id: "btn-page-prev",
    attrs: { class: "page-btn hidden", "aria-label": "Предыдущая страница" },
    onClick: onPrevPage,
  });
  const pagePill = el("span", { class: "page-indicator hidden", id: "page-indicator" }, "1 / 1");
  const btnNextPage = button({
    text: "▶",
    variant: "pill",
    id: "btn-page-next",
    attrs: { class: "page-btn hidden", "aria-label": "Следующая страница" },
    onClick: onNextPage,
  });

  const btnEvents = button({
    text: "События",
    variant: "pill",
    id: "btn-events",
    onClick: onOpenEvents,
  });
  const btnCommands = button({
    text: "Команды",
    variant: "pill",
    id: "btn-commands",
    onClick: onOpenCommands,
  });
  const btnCastGrid = button({
    text: "На ТВ",
    variant: "pill",
    id: "btn-cast-tv",
    attrs: { class: isTvSession ? "hidden" : "" },
    onClick: onCastGrid,
  });
  const btnHeaderInstall = button({
    text: "Установить APK",
    variant: "pill",
    id: "btn-header-install",
    attrs: { class: "hidden" },
    onClick: onOpenInstall,
  });
  const btnSettings = button({
    text: "⚙ Настройки",
    variant: "pill",
    id: "btn-settings",
    onClick: onOpenSettings,
  });
  const btnRefresh = button({
    text: "Обновить",
    variant: "pill",
    id: "btn-refresh",
    onClick: onRefresh,
  });

  const root = el("header", { class: "top-bar" }, [
    el("div", { class: "brand" }, [
      sseDot,
      el("span", { class: "brand-title" }, "Alice TV Камеры"),
      areaLabel,
      modeLabel,
    ]),
    el("div", { class: "top-actions" }, [
      btnPrevPage,
      pagePill,
      btnNextPage,
      btnEvents,
      btnCommands,
      btnCastGrid,
      btnHeaderInstall,
      btnSettings,
      btnRefresh,
      clockEl,
    ]),
  ]);

  const allBtns = [btnPrevPage, btnNextPage, btnEvents, btnCommands, btnCastGrid, btnHeaderInstall, btnSettings, btnRefresh];
  let focused = false;
  let focusIdx = 0;

  const visibleButtons = () => allBtns.filter((b) => b && !b.classList.contains("hidden"));

  const syncFocus = () => {
    const vis = visibleButtons();
    allBtns.forEach((b) => b && b.classList.remove("focused"));
    if (focused && vis.length > 0) {
      if (focusIdx >= vis.length) focusIdx = vis.length - 1;
      if (focusIdx < 0) focusIdx = 0;
      vis[focusIdx].classList.add("focused");
    }
  };

  return {
    root,
    sseDot,
    areaLabel,
    modeLabel,
    clockEl,
    btnCastGrid,
    btnHeaderInstall,
    btnSettings,
    btnRefresh,
    setPagination({ page = 1, totalPages = 1 } = {}) {
      const show = Number(totalPages) > 1;
      btnPrevPage.classList.toggle("hidden", !show);
      pagePill.classList.toggle("hidden", !show);
      btnNextPage.classList.toggle("hidden", !show);
      pagePill.textContent = `${page} / ${totalPages}`;
      syncFocus();
    },
    setFocused(flag) {
      focused = Boolean(flag);
      if (focused) {
        const vis = visibleButtons();
        const sIdx = vis.indexOf(btnSettings);
        if (sIdx >= 0) focusIdx = sIdx;
      }
      syncFocus();
    },
    syncFocus,
    handleKey(k, onExitHeader) {
      const vis = visibleButtons();
      if (k === "ArrowLeft" || k === "ArrowRight") {
        if (vis.length > 0) {
          const step = k === "ArrowRight" ? 1 : -1;
          focusIdx = (focusIdx + step + vis.length) % vis.length;
          syncFocus();
        }
        return true;
      }
      if (k === "ArrowDown" || k === "Back" || k === "Escape") {
        if (typeof onExitHeader === "function") onExitHeader();
        return true;
      }
      if (k === "Enter") {
        const target = vis[focusIdx];
        if (target) target.click();
        return true;
      }
      if (k === "Menu") {
        if (typeof onOpenSettings === "function") onOpenSettings();
        return true;
      }
      return true;
    },
  };
}
