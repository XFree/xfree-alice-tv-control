/**
 * Non-mosaic grid layer: either WS snapshot tiles or direct per-camera WebRTC streams.
 */
import { connectWebRtcStream, releaseVideoElement } from "../core/media.js";
import { el } from "../ui/primitives.js";

const PREWARM_MARGIN = "240px 0px";
const OFFSCREEN_GRACE_MS = 14000;
const WEBRTC_TIMEOUT_MS = 7500;
const MP4_TIMEOUT_MS = 9000;
const RETRY_MS = 15000;

export const GRID_LAYOUT_SPECS = {
  "2x2": { cols: 2, rows: 2, canvasW: 1280, canvasH: 720 },
  "3x2": { cols: 3, rows: 2, canvasW: 1920, canvasH: 720 },
  "3x3": { cols: 3, rows: 3, canvasW: 1920, canvasH: 1080 },
  "4x3": { cols: 4, rows: 3, canvasW: 1920, canvasH: 1080 },
};

export function computeGridColumns(count) {
  if (count <= 1) return 1;
  if (count <= 4) return 2;
  if (count <= 9) return 3;
  return 4;
}

export function sliceCamerasForPage(cameras, layoutPreset = "auto", page = 1) {
  const list = Array.isArray(cameras) ? cameras : [];
  const spec = GRID_LAYOUT_SPECS[layoutPreset];
  if (!spec) {
    const cols = computeGridColumns(list.length);
    const rows = Math.max(1, Math.ceil(list.length / cols));
    return {
      cols,
      rows,
      perPage: cols * rows,
      page: 1,
      totalPages: 1,
      canvasW: cols === 3 && rows === 2 ? 1920 : cols >= 3 ? 1920 : 1280,
      canvasH: rows >= 3 ? 1080 : 720,
      pageCameras: [...list],
    };
  }
  const perPage = spec.cols * spec.rows;
  const totalPages = Math.max(1, Math.ceil(list.length / perPage));
  const clamped = Math.max(1, Math.min(totalPages, Number(page) || 1));
  const start = (clamped - 1) * perPage;
  return {
    cols: spec.cols,
    rows: spec.rows,
    perPage,
    page: clamped,
    totalPages,
    canvasW: spec.canvasW,
    canvasH: spec.canvasH,
    pageCameras: list.slice(start, start + perPage),
  };
}

export function resolveGridNavAction(key, focusedIndex, count, cols, totalPages) {
  if (key === "ChannelUp" || key === "ChannelDown") {
    return totalPages > 1 ? { type: "page", delta: key === "ChannelUp" ? 1 : -1 } : null;
  }
  if (key === "ArrowUp" && (count === 0 || focusedIndex < cols)) return { type: "header" };
  if (count === 0) return null;
  if (key === "ArrowLeft" || key === "ArrowRight") {
    const step = key === "ArrowRight" ? 1 : -1;
    if (totalPages > 1 && ((step > 0 && focusedIndex === count - 1) || (step < 0 && focusedIndex === 0))) {
      return { type: "page", delta: step };
    }
    return { type: "focus", index: (focusedIndex + step + count) % count };
  }
  if (key === "ArrowUp" || key === "ArrowDown") {
    const next = focusedIndex + (key === "ArrowDown" ? cols : -cols);
    return { type: "focus", index: Math.max(0, Math.min(count - 1, next)) };
  }
  if (key === "Enter") return { type: "select" };
  if (key === "Back" || key === "Escape") return { type: "exit" };
  return null;
}

export class GridTileLayer {
  constructor({ urlBuilder, sendWebRtcOffer, onTileStateChange, preferMp4 = false, isExternal = false } = {}) {
    this._urlBuilder = urlBuilder;
    this._sendWebRtcOffer = sendWebRtcOffer;
    this._onTileStateChange = onTileStateChange;
    this._preferMp4 = Boolean(preferMp4);
    this._isExternal = Boolean(isExternal);
    this._tiles = new Map();
    this._observer = null;
    this._mode = "snapshots";
    this._paused = false;
    this._generation = 0;
  }

  setPaused(paused) {
    this._paused = Boolean(paused);
  }

  reset(entries, { mode = "snapshots" } = {}) {
    this.teardown();
    this._mode = mode === "webrtc" ? "webrtc" : "snapshots";
    const gen = this._generation;
    const tileByCard = new Map();
    entries.forEach(({ cam, card, canvasEl }) => {
      const tile = {
        cam,
        card: card || null,
        canvasEl: canvasEl || null,
        videoEl: null,
        rtc: null,
        mp4Timer: null,
        retryTimer: null,
        idleTimer: null,
        visible: false,
        state: this._mode === "webrtc" ? "idle" : "snapshot",
      };
      this._tiles.set(cam.camera_id, tile);
      if (tile.card) tileByCard.set(tile.card, tile);
    });
    if (this._mode !== "webrtc" || this._paused) return;
    if (typeof IntersectionObserver === "function") {
      this._observer = new IntersectionObserver(
        (items) => {
          if (gen !== this._generation || this._paused || this._mode !== "webrtc") return;
          items.forEach((entry) => {
            const tile = tileByCard.get(entry.target);
            if (!tile) return;
            if (entry.isIntersecting) {
              tile.visible = true;
              clearTimeout(tile.idleTimer);
              tile.idleTimer = null;
              if (tile.state === "idle" || tile.state === "snapshot") {
                this._startOptimalStream(tile, gen);
              }
            } else {
              tile.visible = false;
              if (!tile.idleTimer) {
                tile.idleTimer = setTimeout(() => {
                  tile.idleTimer = null;
                  this._parkTile(tile, gen);
                }, OFFSCREEN_GRACE_MS);
              }
            }
          });
        },
        { rootMargin: PREWARM_MARGIN, threshold: 0.01 }
      );
      tileByCard.forEach((_tile, card) => this._observer.observe(card));
    } else {
      this._tiles.forEach((tile) => {
        tile.visible = true;
        if (tile.card) this._startOptimalStream(tile, gen);
      });
    }
  }

  _ensureVideoEl(tile) {
    if (tile.videoEl) return tile.videoEl;
    const videoEl = el("video", {
      class: "tile-webrtc-video",
      autoplay: true,
      muted: true,
      playsinline: true,
    });
    if (tile.canvasEl && tile.canvasEl.parentNode === tile.card) {
      tile.canvasEl.insertAdjacentElement("afterend", videoEl);
    } else {
      tile.card.appendChild(videoEl);
    }
    tile.videoEl = videoEl;
    return videoEl;
  }

  _clearTileStreams(tile) {
    clearTimeout(tile.mp4Timer);
    clearTimeout(tile.retryTimer);
    tile.mp4Timer = null;
    tile.retryTimer = null;
    if (tile.rtc) {
      tile.rtc.close();
      tile.rtc = null;
    }
    if (tile.videoEl) {
      tile.videoEl.onplaying = null;
      releaseVideoElement(tile.videoEl);
      tile.videoEl.classList.remove("ready");
    }
  }

  _startOptimalStream(tile, gen) {
    if (gen !== this._generation || this._paused || this._mode !== "webrtc" || !tile.card) return;
    if (this._preferMp4) this._attachMp4(tile, gen);
    else this._attachWebRtc(tile, gen);
  }

  _attachWebRtc(tile, gen) {
    if (gen !== this._generation || this._paused || this._mode !== "webrtc" || !tile.card) return;
    this._clearTileStreams(tile);
    const videoEl = this._ensureVideoEl(tile);
    tile.state = "connecting";
    this._onTileStateChange?.(tile.cam.camera_id, "CONNECTING");
    const streamName = tile.cam.sub_stream || tile.cam.main_stream || tile.cam.camera_id;
    tile.rtc = connectWebRtcStream({
      streamName,
      videoEl,
      urlBuilder: this._urlBuilder,
      sendOffer: this._sendWebRtcOffer,
      timeoutMs: WEBRTC_TIMEOUT_MS,
      isExternal: this._isExternal,
      isStale: () => gen !== this._generation || this._paused || this._mode !== "webrtc",
      onReady: () => {
        if (gen !== this._generation || !tile.videoEl) return;
        tile.videoEl.classList.add("ready");
        tile.state = "live";
        this._onTileStateChange?.(tile.cam.camera_id, "LIVE");
      },
      onFallback: () => {
        if (gen !== this._generation || this._paused || this._mode !== "webrtc") return;
        if (tile.rtc) {
          tile.rtc.close();
          tile.rtc = null;
        }
        this._attachMp4(tile, gen);
      },
    });
  }

  _attachMp4(tile, gen) {
    if (gen !== this._generation || this._paused || this._mode !== "webrtc" || !tile.card) return;
    this._clearTileStreams(tile);
    const videoEl = this._ensureVideoEl(tile);
    tile.state = "connecting_mp4";
    const streamName = tile.cam.sub_stream || tile.cam.main_stream || tile.cam.camera_id;
    const mp4Url = this._urlBuilder
      ? this._urlBuilder(`/api/alice_tv_control/cameras/stream/${encodeURIComponent(streamName)}.mp4`)
      : `/api/alice_tv_control/cameras/stream/${encodeURIComponent(streamName)}.mp4`;

    const failMp4 = () => {
      if (gen !== this._generation) return;
      this._clearTileStreams(tile);
      tile.state = "snapshot";
      this._onTileStateChange?.(tile.cam.camera_id, "SNAPSHOT");
      tile.retryTimer = setTimeout(() => {
        if (gen === this._generation && !this._paused && this._mode === "webrtc" && tile.visible) {
          this._startOptimalStream(tile, gen);
        }
      }, RETRY_MS);
    };
    const markReady = () => {
      if (gen !== this._generation || !tile.videoEl || tile.videoEl.videoWidth <= 0) return;
      clearTimeout(tile.mp4Timer);
      tile.mp4Timer = null;
      tile.videoEl.classList.add("ready");
      tile.state = "live_mp4";
      this._onTileStateChange?.(tile.cam.camera_id, "LIVE");
    };

    tile.mp4Timer = setTimeout(failMp4, MP4_TIMEOUT_MS);
    videoEl.onloadeddata = markReady;
    videoEl.onplaying = markReady;
    videoEl.onerror = failMp4;
    videoEl.src = mp4Url;
    videoEl.play().catch(() => {});
  }

  _parkTile(tile, gen) {
    if (gen !== this._generation || tile.visible) return;
    this._clearTileStreams(tile);
    tile.state = "idle";
    this._onTileStateChange?.(tile.cam.camera_id, "SNAPSHOT");
  }

  getTileStreamTag(cameraId) {
    if (this._mode !== "webrtc") return "SNAPSHOT";
    const tile = this._tiles.get(cameraId);
    if (!tile) return "CONNECTING";
    if (tile.state === "live" || tile.state === "live_mp4") return "LIVE";
    if (tile.state === "snapshot" || tile.state === "idle") return "SNAPSHOT";
    return "CONNECTING";
  }

  getLiveCount() {
    let n = 0;
    this._tiles.forEach((tile) => {
      if (tile.state === "live" || tile.state === "live_mp4") n += 1;
    });
    return n;
  }

  getWantedSnapshotIds(cameras) {
    if (this._paused) return [];
    if (this._mode === "webrtc") {
      return cameras
        .filter((c) => {
          const tile = this._tiles.get(c.camera_id);
          return tile && tile.visible && tile.state !== "live" && tile.state !== "live_mp4";
        })
        .map((c) => c.camera_id)
        .sort();
    }
    return cameras.map((c) => c.camera_id).sort();
  }

  teardown() {
    this._generation += 1;
    if (this._observer) {
      this._observer.disconnect();
      this._observer = null;
    }
    this._tiles.forEach((tile) => {
      clearTimeout(tile.idleTimer);
      tile.idleTimer = null;
      this._clearTileStreams(tile);
      if (tile.videoEl) {
        tile.videoEl.remove();
        tile.videoEl = null;
      }
    });
    this._tiles.clear();
  }
}
