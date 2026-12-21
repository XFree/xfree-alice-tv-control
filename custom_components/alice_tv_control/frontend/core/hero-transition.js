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
