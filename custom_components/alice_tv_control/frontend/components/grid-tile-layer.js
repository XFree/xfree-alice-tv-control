/**
 * Non-mosaic grid layer: either WS snapshot tiles or direct per-camera WebRTC streams.
 */
import { connectWebRtcStream, releaseVideoElement } from "../core/media.js";
import { el } from "../ui/primitives.js";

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
  constructor({ urlBuilder, sendWebRtcOffer, onTileStateChange } = {}) {
    this._urlBuilder = urlBuilder;
    this._sendWebRtcOffer = sendWebRtcOffer;
    this._onTileStateChange = onTileStateChange;
    this._tiles = new Map();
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
    entries.forEach(({ cam, card, canvasEl }) => {
      const tile = {
        cam,
        card: card || null,
        canvasEl: canvasEl || null,
        videoEl: null,
        rtc: null,
        retryTimer: null,
        state: this._mode === "webrtc" ? "connecting" : "snapshot",
      };
      this._tiles.set(cam.camera_id, tile);
      if (this._mode === "webrtc" && !this._paused && tile.card) {
        this._attachWebRtc(tile, gen);
      }
    });
  }

  _attachWebRtc(tile, gen) {
    if (gen !== this._generation || this._paused || this._mode !== "webrtc" || !tile.card) return;
    if (tile.rtc) {
      tile.rtc.close();
      tile.rtc = null;
    }
    if (!tile.videoEl) {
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
    }
    tile.videoEl.classList.remove("ready");
    tile.state = "connecting";
    const streamName = tile.cam.sub_stream || tile.cam.main_stream || tile.cam.camera_id;
    tile.rtc = connectWebRtcStream({
      streamName,
      videoEl: tile.videoEl,
      urlBuilder: this._urlBuilder,
      sendOffer: this._sendWebRtcOffer,
      timeoutMs: 6500,
      isStale: () => gen !== this._generation || this._paused || this._mode !== "webrtc",
      onReady: () => {
        if (gen !== this._generation || !tile.videoEl) return;
        tile.videoEl.classList.add("ready");
        tile.state = "live";
        this._onTileStateChange?.(tile.cam.camera_id, "LIVE");
      },
      onFallback: () => {
        if (gen !== this._generation) return;
        if (tile.videoEl) tile.videoEl.classList.remove("ready");
        tile.state = "fallback";
        this._onTileStateChange?.(tile.cam.camera_id, "SNAPSHOT");
        clearTimeout(tile.retryTimer);
        tile.retryTimer = setTimeout(() => {
          if (gen === this._generation && !this._paused && this._mode === "webrtc") {
            this._attachWebRtc(tile, gen);
          }
        }, 8000);
      },
    });
  }

  getTileStreamTag(cameraId) {
    if (this._mode !== "webrtc") return "SNAPSHOT";
    const tile = this._tiles.get(cameraId);
    if (!tile) return "CONNECTING";
    if (tile.state === "live") return "LIVE";
    if (tile.state === "fallback") return "SNAPSHOT";
    return "CONNECTING";
  }

  getLiveCount() {
    let n = 0;
    this._tiles.forEach((tile) => {
      if (tile.state === "live") n += 1;
    });
    return n;
  }

  getWantedSnapshotIds(cameras) {
    if (this._paused) return [];
    if (this._mode === "webrtc") {
      return cameras
        .filter((c) => {
          const tile = this._tiles.get(c.camera_id);
          return !tile || tile.state !== "live";
        })
        .map((c) => c.camera_id)
        .sort();
    }
    return cameras.map((c) => c.camera_id).sort();
  }

  teardown() {
    this._generation += 1;
    this._tiles.forEach((tile) => {
      clearTimeout(tile.retryTimer);
      tile.retryTimer = null;
      if (tile.rtc) {
        tile.rtc.close();
        tile.rtc = null;
      }
      if (tile.videoEl) {
        releaseVideoElement(tile.videoEl);
        tile.videoEl.remove();
        tile.videoEl = null;
      }
    });
    this._tiles.clear();
  }
}
