import { connectWebRtcStream, createPlaybackWatchdog, readInboundVideoFps, releaseVideoElement } from "../core/media.js";
import { el } from "../ui/primitives.js";
import { sliceCamerasForPage } from "./grid-tile-layer.js";

/**
 * Grid image layer powered by the NVR 1-stream hardware/GPU mosaic service.
 */
export class GpuMosaicLayer {
  constructor({ urlBuilder, sendWebRtcOffer, fetchMosaicLayout, onLayout, onStateChange, preferMp4 = false, isExternal = false }) {
    this._urlBuilder = urlBuilder;
    this._sendOffer = sendWebRtcOffer;
    this._fetchMosaicLayout = fetchMosaicLayout;
    this._onLayout = onLayout;
    this._onStateChange = onStateChange;
    this._preferMp4 = Boolean(preferMp4);
    this._isExternal = Boolean(isExternal);

    this.videoEl = el("video", {
      class: "mosaic-bg-video",
      autoplay: true,
      playsinline: true,
      muted: true,
    });
    this.videoEl.muted = true;

    this.layoutPreset = "auto";
    this.page = 1;
    this.totalPages = 1;
    this.streamName = "mosaic_grid";
    this.layout = null;
    this.hwAccel = null;
    this.isPlaying = false;
    this.offline = false;
    this.transport = "Подключение…";
    this.fps = null;

    this._started = false;
    this._gen = 0;
    this._conn = null;
    this._retryTimer = null;
    this._mp4Timer = null;
    this._mp4Watchdog = null;
    this._keepaliveTimer = null;
    this._statsTimer = null;
  }

  _expectedStreamName(preset, page) {
    const p = Math.max(1, Number(page) || 1);
    return preset === "auto" && p === 1 ? "mosaic_grid" : `mosaic_${preset}_p${p}`;
  }

  _emitState() {
    if (typeof this._onStateChange === "function") {
      this._onStateChange({
        isPlaying: this.isPlaying,
        offline: this.offline,
        transport: this.transport,
        fps: this.fps,
        hwAccel: this.hwAccel,
        page: this.page,
        totalPages: this.totalPages,
        layoutPreset: this.layoutPreset,
        layout: this.layout,
      });
    }
  }

  setView({ layoutPreset = "auto", page = 1 } = {}) {
    const nextPreset = layoutPreset || "auto";
    const nextPage = Math.max(1, Number(page) || 1);
    if (nextPreset === this.layoutPreset && nextPage === this.page) return;
    this.layoutPreset = nextPreset;
    this.page = nextPage;
    this.streamName = this._expectedStreamName(nextPreset, nextPage);
    this.layout = null;
    if (!this._started) return;

    this._gen += 1;
    clearTimeout(this._retryTimer);
    this._retryTimer = null;
    if (this._mp4Watchdog) {
      this._mp4Watchdog.stop();
      this._mp4Watchdog = null;
    }
    if (this._conn) {
      this._conn.close();
      this._conn = null;
    }
    releaseVideoElement(this.videoEl);
    this.isPlaying = false;
    this.fps = null;
    this.transport = "Подключение…";
    this._emitState();
    this._reloadAndConnect();
  }

  async _reloadAndConnect() {
    const layout = await this.refreshLayout();
    if (!this._started) return;
    if (!layout) {
      this._markOffline();
      return;
    }
    this._connectStream(0);
  }

  async start() {
    if (this._started) return;
    this._started = true;
    this.offline = false;
    this.transport = "Подключение…";
    this._emitState();

    this._keepaliveTimer = setInterval(() => {
      if (this._started && !document.hidden) {
        this.refreshLayout();
      }
    }, 20000);

    this._statsTimer = setInterval(async () => {
      if (!this._started || !this.isPlaying || !this._conn) return;
      const fps = await readInboundVideoFps(this._conn);
      if (fps !== null && this._started && this.isPlaying) {
        this.fps = fps;
        this._emitState();
      }
    }, 2000);

    await this._reloadAndConnect();
  }

  async refreshLayout() {
    if (!this._fetchMosaicLayout) return null;
    const reqPreset = this.layoutPreset;
    const reqPage = this.page;
    const data = await this._fetchMosaicLayout(reqPreset, reqPage);
    if (reqPreset !== this.layoutPreset || reqPage !== this.page) return null;
    if (data && Array.isArray(data.cells)) {
      this.layout = data;
      if (data.stream) this.streamName = data.stream;
      if (data.pagination) {
        this.page = Number(data.pagination.page) || 1;
        this.totalPages = Math.max(1, Number(data.pagination.total_pages) || 1);
      }
      if (data.hw_accel) this.hwAccel = data.hw_accel;
      if (typeof this._onLayout === "function") {
        this._onLayout(data);
      }
      if (this.offline && this._started && !this.isPlaying && !this._conn) {
        this.offline = false;
        this._connectStream(0);
      }
      return data;
    }
    if (!this.isPlaying && this._started) {
      this._markOffline();
    }
    return null;
  }

  _markOffline() {
    if (!this._started) return;
    this.isPlaying = false;
    this.fps = null;
    this.offline = true;
    this.transport = "Оффлайн";
    this._emitState();
    clearTimeout(this._retryTimer);
    const gen = this._gen;
    this._retryTimer = setTimeout(async () => {
      if (!this._started || gen !== this._gen) return;
      const data = await this.refreshLayout();
      if (this._started && gen === this._gen && data) {
        this.offline = false;
        this._connectStream(0);
      }
    }, 10000);
  }

  _connectStream(retryLeft = 0) {
    if (!this._started) return;
    clearTimeout(this._retryTimer);
    clearTimeout(this._mp4Timer);
    this._retryTimer = null;
    this._mp4Timer = null;
    if (this._mp4Watchdog) {
      this._mp4Watchdog.stop();
      this._mp4Watchdog = null;
    }
    if (this._conn) {
      this._conn.close();
      this._conn = null;
    }
    this.isPlaying = false;
    this.offline = false;
    this.fps = null;
    const gen = ++this._gen;
    const streamName = this.streamName || "mosaic_grid";
    if (this._preferMp4) {
      this._startMp4(gen, streamName);
      return;
    }
    this.transport = "Подключение…";
    this._emitState();

    this._conn = connectWebRtcStream({
      streamName,
      videoEl: this.videoEl,
      urlBuilder: this._urlBuilder,
      sendOffer: this._sendOffer,
      timeoutMs: 5500,
      isExternal: this._isExternal,
      isStale: () => !this._started || gen !== this._gen,
      onReady: () => {
        if (!this._started || gen !== this._gen) return;
        this.isPlaying = true;
        this.offline = false;
        this.transport = "WebRTC";
        this._emitState();
      },
      onFallback: () => {
        if (!this._started || gen !== this._gen) return;
        this._conn = null;
        if (retryLeft > 0) {
          this._retryTimer = setTimeout(() => {
            if (this._started && gen === this._gen) this._connectStream(retryLeft - 1);
          }, 1500);
          return;
        }
        this._startMp4(gen, streamName);
      },
    });
  }

  _startMp4(gen, streamName) {
    if (!this._started || gen !== this._gen) return;
    this._conn = null;
    clearTimeout(this._mp4Timer);
    this._mp4Timer = null;
    this.isPlaying = false;
    this.fps = null;
    this.transport = "Подключение fMP4…";
    this._emitState();
    releaseVideoElement(this.videoEl);
    this.videoEl.src = this._urlBuilder(
      `/api/alice_tv_control/cameras/stream/${encodeURIComponent(streamName)}.mp4?t=${Date.now()}`
    );
    this.videoEl.onloadeddata = () => {
      clearTimeout(this._mp4Timer);
      this._mp4Timer = null;
      if (!this._started || gen !== this._gen) return;
      this.isPlaying = true;
      this.offline = false;
      this.transport = "fMP4";
      this._emitState();
      if (this._mp4Watchdog) this._mp4Watchdog.stop();
      // Мягкий контроль зависания fMP4-мозаики на внешнем канале
      this._mp4Watchdog = createPlaybackWatchdog({
        videoEl: this.videoEl,
        stallMs: 10000,
        liveDriftSec: 4.0,
        getMode: () => "MP4",
        onStall: () => {
          if (this._started && gen === this._gen) this._markOffline();
        },
      });
    };
    this.videoEl.onerror = () => {
      clearTimeout(this._mp4Timer);
      this._mp4Timer = null;
      if (!this._started || gen !== this._gen) return;
      this._markOffline();
    };
    this._mp4Timer = setTimeout(() => {
      this._mp4Timer = null;
      if (this._started && gen === this._gen && !this.isPlaying && this.videoEl.videoWidth === 0) {
        this._markOffline();
      }
    }, 9000);
    this.videoEl.play().catch(() => {});
  }

  resolveEntries(cameras, _fallbackColsFn, layoutPreset = this.layoutPreset, page = this.page) {
    const byId = new Map(cameras.map((c) => [c.camera_id, c]));
    const ml = this.layout;
    if (ml && Array.isArray(ml.cells) && ml.cells.some((cell) => cell.camera_id && byId.has(cell.camera_id))) {
      const entries = [];
      const seen = new Set();
      ml.cells.forEach((cell) => {
        if (!cell.camera_id) return;
        const cam = byId.get(cell.camera_id);
        if (!cam || seen.has(cam.camera_id)) return;
        seen.add(cam.camera_id);
        entries.push({ cam, cell });
      });
      return {
        entries,
        cols: (ml.grid && ml.grid.cols) || 3,
        canvasW: (ml.canvas && ml.canvas.width) || 1920,
        canvasH: (ml.canvas && ml.canvas.height) || 720,
        page: (ml.pagination && ml.pagination.page) || 1,
        totalPages: (ml.pagination && ml.pagination.total_pages) || 1,
      };
    }

    const sliced = sliceCamerasForPage(cameras, layoutPreset, page);
    const entries = sliced.pageCameras.map((cam, idx) => ({
      cam,
      cell: {
        nx: (idx % sliced.cols) / sliced.cols,
        ny: Math.floor(idx / sliced.cols) / sliced.rows,
        nw: 1 / sliced.cols,
        nh: 1 / sliced.rows,
      },
    }));
    return {
      entries,
      cols: sliced.cols,
      canvasW: sliced.canvasW,
      canvasH: sliced.canvasH,
      page: sliced.page,
      totalPages: sliced.totalPages,
    };
  }

  teardown() {
    this._started = false;
    this._gen += 1;
    clearTimeout(this._retryTimer);
    clearTimeout(this._mp4Timer);
    clearInterval(this._keepaliveTimer);
    clearInterval(this._statsTimer);
    this._retryTimer = null;
    this._mp4Timer = null;
    this._keepaliveTimer = null;
    this._statsTimer = null;
    if (this._mp4Watchdog) {
      this._mp4Watchdog.stop();
      this._mp4Watchdog = null;
    }
    if (this._conn) {
      this._conn.close();
      this._conn = null;
    }
    releaseVideoElement(this.videoEl);
    this.isPlaying = false;
    this.offline = false;
    this.fps = null;
  }
}
