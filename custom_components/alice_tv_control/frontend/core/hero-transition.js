/**
 * Мгновенный захват кадра ячейки из сетки/мозайки и FLIP zoom-анимация
 * при переходе в полноэкранный режим, пока подключается живой WebRTC-поток.
 */

const MAX_CAPTURE_DIM = 960;

/**
 * Вырезает текущий кадр указанной камеры из активной сетки (GPU-мозайка,
 * WebRTC-плитка или JPEG-canvas) без сетевых запросов (~1-3 мс).
 */
export function captureGridCameraFrame(gridEl, cameraId) {
  if (!gridEl || !cameraId || gridEl.classList.contains("hidden")) return null;
  const card = gridEl.querySelector(`.cam-card[data-camera-id="${CSS.escape(cameraId)}"]`);
  if (!card) return null;
  const rect = card.getBoundingClientRect();
  if (rect.width < 12 || rect.height < 12) return null;

  let srcEl = null;
  let sx = 0;
  let sy = 0;
  let sw = 0;
  let sh = 0;

  // 1. Режим GPU-мозайки: вырезаем прямоугольник ячейки из общего <video>
  const stage = gridEl.querySelector(".mosaic-stage");
  const mosaicVideo = stage ? stage.querySelector("video.mosaic-bg-video") : null;
  if (stage && mosaicVideo && mosaicVideo.videoWidth > 0 && mosaicVideo.videoHeight > 0 && mosaicVideo.readyState >= 2) {
    const sr = stage.getBoundingClientRect();
    if (sr.width > 0 && sr.height > 0) {
      const nx = Math.max(0, (rect.left - sr.left) / sr.width);
      const ny = Math.max(0, (rect.top - sr.top) / sr.height);
      const nw = Math.min(1 - nx, rect.width / sr.width);
      const nh = Math.min(1 - ny, rect.height / sr.height);
      if (nw > 0.01 && nh > 0.01) {
        srcEl = mosaicVideo;
        sx = Math.round(nx * mosaicVideo.videoWidth);
        sy = Math.round(ny * mosaicVideo.videoHeight);
        sw = Math.max(2, Math.round(nw * mosaicVideo.videoWidth));
        sh = Math.max(2, Math.round(nh * mosaicVideo.videoHeight));
      }
    }
  }

  // 2. Режим WebRTC/fMP4-плитки
  if (!srcEl) {
    const tileVideo = card.querySelector("video.tile-webrtc-video.ready");
    if (tileVideo && tileVideo.videoWidth > 0 && tileVideo.videoHeight > 0 && tileVideo.readyState >= 2) {
      srcEl = tileVideo;
      sw = tileVideo.videoWidth;
      sh = tileVideo.videoHeight;
    }
  }

  // 3. Режим JPEG-снапшотов или прогревочный canvas
  if (!srcEl) {
    const tileCanvas = card.querySelector("canvas.cam-canvas");
    if (tileCanvas && tileCanvas.width > 0 && tileCanvas.height > 0) {
      srcEl = tileCanvas;
      sw = tileCanvas.width;
      sh = tileCanvas.height;
    }
  }

  if (!srcEl || sw < 2 || sh < 2) return null;

  const scale = Math.min(1, MAX_CAPTURE_DIM / Math.max(sw, sh));
  const cw = Math.max(2, Math.round(sw * scale));
  const ch = Math.max(2, Math.round(sh * scale));
  const canvas = document.createElement("canvas");
  canvas.width = cw;
  canvas.height = ch;
  canvas.className = "hero-preview-canvas";
  try {
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) return null;
    ctx.drawImage(srcEl, sx, sy, sw, sh, 0, 0, cw, ch);
  } catch (_) {
    return null;
  }

  return {
    cameraId,
    canvas,
    rect: { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
    aspect: cw / ch,
  };
}

/**
 * Контроллер hero zoom-превью внутри `.video-stage` полноэкранного режима.
 */
export class HeroPreviewController {
  constructor(stageEl, loadingEl) {
    this._stageEl = stageEl;
    this._loadingEl = loadingEl;
    this._canvas = null;
    this._cameraId = "";
    this._fadeTimer = null;
  }

  get active() {
    return Boolean(this._canvas && this._canvas.isConnected);
  }

  matchesCamera(cameraId) {
    return this.active && this._cameraId === cameraId;
  }

  mount(hero) {
    this.clear();
    if (!hero || !hero.canvas || !this._stageEl) return false;
    const canvas = hero.canvas;
    this._canvas = canvas;
    this._cameraId = hero.cameraId || "";
    this._stageEl.appendChild(canvas);

    // Вычисляем конечный прямоугольник (object-fit: contain) внутри .video-stage
    const vw = window.innerWidth || 1280;
    const vh = window.innerHeight || 720;
    const sr = this._stageEl.getBoundingClientRect();
    const stageW = sr.width > 0 ? sr.width : vw;
    const stageH = sr.height > 0 ? sr.height : vh;
    const stageLeft = sr.width > 0 ? sr.left : 0;
    const stageTop = sr.height > 0 ? sr.top : 0;

    const aspect = hero.aspect > 0 ? hero.aspect : 16 / 9;
    let targetW = stageW;
    let targetH = stageW / aspect;
    if (targetH > stageH) {
      targetH = stageH;
      targetW = stageH * aspect;
    }
    const targetLeft = stageLeft + (stageW - targetW) / 2;
    const targetTop = stageTop + (stageH - targetH) / 2;

    Object.assign(canvas.style, {
      left: `${targetLeft - stageLeft}px`,
      top: `${targetTop - stageTop}px`,
      width: `${targetW}px`,
      height: `${targetH}px`,
      opacity: "1",
    });

    // FLIP: начинаем из точных координат ячейки в сетке и плавно увеличиваем
    const r = hero.rect;
    if (r && r.width > 0 && r.height > 0 && targetW > 0 && targetH > 0) {
      const dx = r.left + r.width / 2 - (targetLeft + targetW / 2);
      const dy = r.top + r.height / 2 - (targetTop + targetH / 2);
      const sx = r.width / targetW;
      const sy = r.height / targetH;
      canvas.style.transition = "none";
      canvas.style.borderRadius = "14px";
      canvas.style.transform = `translate3d(${dx}px, ${dy}px, 0) scale(${sx}, ${sy})`;
      // Форсируем layout, чтобы браузер применил стартовую позицию до анимации
      canvas.getBoundingClientRect();
      requestAnimationFrame(() => {
        if (this._canvas !== canvas) return;
        canvas.style.transition =
          "transform 260ms cubic-bezier(0.22, 1, 0.36, 1), border-radius 260ms ease, opacity 180ms ease";
        canvas.style.transform = "translate3d(0, 0, 0) scale(1, 1)";
        canvas.style.borderRadius = "0px";
      });
    }

    if (this._loadingEl) this._loadingEl.classList.add("over-preview");
    return true;
  }

  /**
   * Плавно убирает превью после появления первого кадра живого видео.
   */
  dismissSmooth() {
    if (this._loadingEl) this._loadingEl.classList.remove("over-preview");
    const canvas = this._canvas;
    if (!canvas) return;
    clearTimeout(this._fadeTimer);
    canvas.style.opacity = "0";
    this._fadeTimer = setTimeout(() => {
      if (this._canvas === canvas) this.clear();
      else canvas.remove();
    }, 200);
  }

  clear() {
    clearTimeout(this._fadeTimer);
    this._fadeTimer = null;
    if (this._loadingEl) this._loadingEl.classList.remove("over-preview");
    if (this._canvas) {
      this._canvas.remove();
      this._canvas = null;
    }
    this._cameraId = "";
  }
}

let activeExitOverlay = null;

/**
 * Мгновенно отменяет текущую анимацию возврата в сетку (если пользователь сразу открыл другую камеру).
 */
export function cancelHeroExitTransition() {
  if (!activeExitOverlay) return;
  clearTimeout(activeExitOverlay.fadeTimer);
  clearTimeout(activeExitOverlay.cleanTimer);
  if (activeExitOverlay.canvas) activeExitOverlay.canvas.remove();
  activeExitOverlay = null;
}

/**
 * Снимает текущий кадр полноэкранной камеры (живое видео, hero-превью или fallback-img)
 * до остановки потока, чтобы плавно сжать его обратно в ячейку сетки.
 */
export function captureFullscreenCameraFrame(fsEl, cameraId) {
  if (!fsEl || !cameraId || fsEl.classList.contains("hidden")) return null;
  const stage = fsEl.querySelector(".video-stage");
  if (!stage) return null;
  const sr = stage.getBoundingClientRect();
  if (sr.width < 12 || sr.height < 12) return null;

  let srcEl = null;
  let sw = 0;
  let sh = 0;

  const liveVideo = stage.querySelector("video.stream-active:not(.hidden)");
  if (liveVideo && liveVideo.videoWidth > 0 && liveVideo.videoHeight > 0 && liveVideo.readyState >= 2) {
    srcEl = liveVideo;
    sw = liveVideo.videoWidth;
    sh = liveVideo.videoHeight;
  }
  if (!srcEl) {
    const heroCanvas = stage.querySelector("canvas.hero-preview-canvas");
    if (heroCanvas && heroCanvas.width > 0 && heroCanvas.height > 0) {
      srcEl = heroCanvas;
      sw = heroCanvas.width;
      sh = heroCanvas.height;
    }
  }
  if (!srcEl) {
    const fallbackImg = stage.querySelector("img#live-fallback-img:not(.hidden)");
    if (fallbackImg && fallbackImg.naturalWidth > 0 && fallbackImg.naturalHeight > 0) {
      srcEl = fallbackImg;
      sw = fallbackImg.naturalWidth;
      sh = fallbackImg.naturalHeight;
    }
  }
  if (!srcEl || sw < 2 || sh < 2) return null;

  const scale = Math.min(1, MAX_CAPTURE_DIM / Math.max(sw, sh));
  const cw = Math.max(2, Math.round(sw * scale));
  const ch = Math.max(2, Math.round(sh * scale));
  const canvas = document.createElement("canvas");
  canvas.width = cw;
  canvas.height = ch;
  canvas.className = "hero-exit-canvas";
  try {
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) return null;
    ctx.drawImage(srcEl, 0, 0, sw, sh, 0, 0, cw, ch);
  } catch (_) {
    return null;
  }

  // Прямоугольник кадра (object-fit: contain) внутри полноэкранной сцены
  const aspect = sw / sh;
  let fromW = sr.width;
  let fromH = sr.width / aspect;
  if (fromH > sr.height) {
    fromH = sr.height;
    fromW = sr.height * aspect;
  }
  const fromRect = {
    left: sr.left + (sr.width - fromW) / 2,
    top: sr.top + (sr.height - fromH) / 2,
    width: fromW,
    height: fromH,
  };
  return { cameraId, canvas, fromRect };
}

/**
 * Запускает обратный FLIP-зум: сжимает захваченный кадр из fullscreen точно в ячейку сетки/мозаики.
 */
export function playHeroExitTransition(exitFrame, gridEl) {
  cancelHeroExitTransition();
  if (!exitFrame || !exitFrame.canvas || !exitFrame.fromRect) return;
  const { cameraId, canvas, fromRect } = exitFrame;
  if (fromRect.width < 12 || fromRect.height < 12) return;

  Object.assign(canvas.style, {
    left: `${fromRect.left}px`,
    top: `${fromRect.top}px`,
    width: `${fromRect.width}px`,
    height: `${fromRect.height}px`,
    opacity: "1",
    borderRadius: "0px",
    transition: "none",
    transform: "translate3d(0, 0, 0) scale(1, 1)",
  });
  document.body.appendChild(canvas);
  canvas.getBoundingClientRect();

  const card = gridEl && !gridEl.classList.contains("hidden")
    ? gridEl.querySelector(`.cam-card[data-camera-id="${CSS.escape(cameraId)}"]`)
    : null;
  const toRect = card ? card.getBoundingClientRect() : null;
  const hasTarget = Boolean(toRect && toRect.width >= 12 && toRect.height >= 12);

  const state = { canvas, fadeTimer: null, cleanTimer: null };
  activeExitOverlay = state;

  requestAnimationFrame(() => {
    if (activeExitOverlay !== state) return;
    if (hasTarget) {
      const dx = toRect.left + toRect.width / 2 - (fromRect.left + fromRect.width / 2);
      const dy = toRect.top + toRect.height / 2 - (fromRect.top + fromRect.height / 2);
      const sx = toRect.width / fromRect.width;
      const sy = toRect.height / fromRect.height;
      canvas.style.transition =
        "transform 240ms cubic-bezier(0.22, 1, 0.36, 1), border-radius 240ms ease, opacity 90ms ease";
      canvas.style.transform = `translate3d(${dx}px, ${dy}px, 0) scale(${sx}, ${sy})`;
      canvas.style.borderRadius = "14px";
      state.fadeTimer = setTimeout(() => {
        if (activeExitOverlay === state) canvas.style.opacity = "0";
      }, 165);
      state.cleanTimer = setTimeout(() => {
        if (activeExitOverlay === state) cancelHeroExitTransition();
      }, 270);
    } else {
      canvas.style.transition = "transform 210ms ease, border-radius 210ms ease, opacity 210ms ease";
      canvas.style.transform = "translate3d(0, 0, 0) scale(0.92)";
      canvas.style.borderRadius = "14px";
      canvas.style.opacity = "0";
      state.cleanTimer = setTimeout(() => {
        if (activeExitOverlay === state) cancelHeroExitTransition();
      }, 230);
    }
  });
}
