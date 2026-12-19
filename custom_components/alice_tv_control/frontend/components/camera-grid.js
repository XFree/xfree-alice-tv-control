import { BaseLightElement, defineElement } from "../core/wc.js";
import { SnapshotFrameRenderer } from "../core/media.js";
import { buildCameraBadges, el } from "../ui/primitives.js";
import { GpuMosaicLayer } from "./grid-mosaic-layer.js";
import { computeGridColumns, GridTileLayer, resolveGridNavAction, sliceCamerasForPage } from "./grid-tile-layer.js";

export class AliceCameraGrid extends BaseLightElement {
  constructor() {
    super();
    this._cameras = [];
    this._orderedCameras = [];
    this._cardEls = [];
    this._canvasMap = new Map();
    this._gridMode = "mosaic";
    this._gridLayout = "auto";
    this._deviceProfile = "tv";
    this._page = 1;
    this._totalPages = 1;
    this._frigateError = "";
    this._paused = false;
    this._gridFocused = true;
    this._focusedIndex = 0;
    this._gridCols = 3;
    this._renderedSig = "";
    this._callbacks = {};
    this._renderer = new SnapshotFrameRenderer();
    this._tileLayer = null;
    this._mosaicLayer = null;
    this._stageEl = null;
    this._shimmerMap = new Map();
  }

  configure(callbacks) {
    this._callbacks = callbacks || {};
  }

  _ensureTileLayer() {
    if (this._tileLayer) return this._tileLayer;
    this._tileLayer = new GridTileLayer({
      urlBuilder: this._callbacks.urlBuilder, sendWebRtcOffer: this._callbacks.sendWebRtcOffer, preferMp4: Boolean(this._callbacks.cameraPreferMp4), isExternal: Boolean(this._callbacks.isExternal),
      onTileStateChange: (cid, tag) => {
        const idx = this._orderedCameras.findIndex((c) => c.camera_id === cid);
        const badges = idx >= 0 && this._cardEls[idx] && this._cardEls[idx].querySelector(".cam-badges");
        if (badges) this._paintBadges(badges, this._orderedCameras[idx], tag);
        this._syncWantedSnapshots();
        this._callbacks.onTileWebRtcChange?.(this._tileLayer.getLiveCount());
      },
    });
    return this._tileLayer;
  }

  _ensureMosaicLayer() {
    if (this._mosaicLayer) return this._mosaicLayer;
    this._mosaicLayer = new GpuMosaicLayer({
      urlBuilder: this._callbacks.urlBuilder, sendWebRtcOffer: this._callbacks.sendWebRtcOffer, preferMp4: Boolean(this._callbacks.preferMp4), isExternal: Boolean(this._callbacks.isExternal),
      fetchMosaicLayout: this._callbacks.fetchMosaicLayout,
      onLayout: (data) => {
        if (data && data.pagination) {
          this._totalPages = Math.max(1, Number(data.pagination.total_pages) || 1);
          this._callbacks.onPaginationChange?.({
            page: Number(data.pagination.page) || 1,
            totalPages: this._totalPages,
          });
        }
        if (!this._paused && this._gridMode === "mosaic") this.render();
      },
      onStateChange: (st) => {
        if (this._callbacks.onMosaicStatus) this._callbacks.onMosaicStatus(st);
        if (this._gridMode === "mosaic") {
          this._updateMosaicPlayingVisuals();
          this._syncWantedSnapshots();
        }
      },
    });
    return this._mosaicLayer;
  }

  disconnectedCallback() {
    this.teardown();
    this._renderer.clearAll();
    super.disconnectedCallback();
  }

  handleSnapshotFrame(cameraId, jpegBytes) {
    if (this._paused || document.hidden) return;
    this._renderer.applyFrame(cameraId, jpegBytes);
  }

  _syncWantedSnapshots() {
    if (!this._callbacks.onSnapshotCamerasChange) return;
    if (this._paused || document.hidden || this._cameras.length === 0) {
      this._callbacks.onSnapshotCamerasChange([]);
      return;
    }
    const pageList = this._orderedCameras.length ? this._orderedCameras : this._cameras;
    if (this._gridMode === "mosaic") {
      const playing = Boolean(this._mosaicLayer && this._mosaicLayer.isPlaying);
      this._callbacks.onSnapshotCamerasChange(playing ? [] : pageList.map((c) => c.camera_id).sort());
      return;
    }
    const tileLayer = this._ensureTileLayer();
    this._callbacks.onSnapshotCamerasChange(tileLayer.getWantedSnapshotIds(pageList));
  }

  setGridFocused(focused) {
    this._gridFocused = Boolean(focused);
    this._updateFocusClass();
  }

  setState({ cameras, gridMode, gridLayout, page, frigateError, deviceProfile, paused }) {
    this._cameras = Array.isArray(cameras) ? cameras : [];
    this._gridMode = gridMode || "mosaic";
    this._gridLayout = gridLayout || "auto";
    this._page = Math.max(1, Number(page) || 1);
    this._frigateError = frigateError ? String(frigateError) : "";
    if (deviceProfile) this._deviceProfile = deviceProfile;
    this._paused = Boolean(paused);

    if (this._tileLayer) this._tileLayer.setPaused(this._paused);
    if (this._paused) {
      this.classList.add("hidden");
      this.teardown();
      return;
    }
    this.classList.remove("hidden");
    this.render();
  }

  focusCameraById(cameraId) {
    const list = this._orderedCameras.length ? this._orderedCameras : this._cameras;
    const idx = list.findIndex((c) => c.camera_id === cameraId);
    if (idx >= 0) {
      this._focusedIndex = idx;
      this._updateFocusClass();
    }
  }

  teardown() {
    if (this._mosaicLayer) this._mosaicLayer.teardown();
    if (this._tileLayer) this._tileLayer.teardown();
    if (this._callbacks.onSnapshotCamerasChange) this._callbacks.onSnapshotCamerasChange([]);
  }

  _mosaicWarmupTag(layer = this._mosaicLayer) {
    if (layer && layer.isPlaying) return "LIVE";
    if (layer && layer.offline) return "SNAPSHOT";
    return "CONNECTING";
  }

  _paintBadges(badgesEl, cam, streamTag = "SNAPSHOT") {
    buildCameraBadges(badgesEl, cam, { streamTag, gridMode: this._gridMode });
  }

  _syncCardClasses(card, cam, idx) {
    if (!card) return;
    card.classList.toggle("disabled-cam", !cam.enabled);
    card.classList.toggle("motion-active", Boolean(cam.motion_detected));
    card.classList.toggle("person-active", Boolean(cam.person_detected || cam.object_detected));
    card.classList.toggle("focused", this._gridFocused && idx === this._focusedIndex);
  }

  _updateFocusClass() {
    this._cardEls.forEach((card, idx) => {
      card.classList.toggle("focused", this._gridFocused && idx === this._focusedIndex);
    });
  }

  _buildCardElement(cam, idx, { mosaic = false, cell = null, streamTag = "SNAPSHOT" } = {}) {
    let canvasCls = "cam-canvas";
    if (mosaic) {
      if (streamTag === "LIVE") canvasCls = "cam-canvas mosaic-warmup-canvas mosaic-canvas-ready";
      else if (streamTag === "SNAPSHOT") canvasCls = "cam-canvas mosaic-warmup-canvas mosaic-canvas-fallback";
      else canvasCls = "cam-canvas mosaic-warmup-canvas";
    }
    const canvas = el("canvas", {
      class: canvasCls,
      "aria-label": cam.name,
    });
    this._canvasMap.set(cam.camera_id, canvas);
    this._renderer.ensureTile(cam.camera_id, canvas);

    const children = [canvas];
    if (mosaic) {
      const shimmer = el("div", {
        class: streamTag === "CONNECTING" ? "mosaic-shimmer" : "mosaic-shimmer hidden",
      });
      this._shimmerMap.set(cam.camera_id, shimmer);
      children.unshift(el("div", { class: "mosaic-corner-mask" }));
      children.push(shimmer);
    }

    const badgesEl = el("div", { class: "cam-badges" });
    this._paintBadges(badgesEl, cam, streamTag);
    children.push(
      el("div", { class: "cam-overlay" }, [el("div", { class: "cam-title" }, cam.name), badgesEl])
    );

    const attrs = {
      class: mosaic ? "cam-card mosaic-card" : "cam-card",
      dataset: { cameraId: cam.camera_id, index: idx },
      onClick: () => {
        this._gridFocused = true;
        this._focusedIndex = idx;
        this._updateFocusClass();
        this._callbacks.onSelectCamera?.(cam.camera_id);
      },
    };
    if (mosaic && cell) {
      attrs.style = {
        left: `${cell.nx * 100}%`,
        top: `${cell.ny * 100}%`,
        width: `${cell.nw * 100}%`,
        height: `${cell.nh * 100}%`,
      };
    }
    const card = el("div", attrs, children);
    this._syncCardClasses(card, cam, idx);
    return { card, canvasEl: canvas };
  }

  _updateMosaicPlayingVisuals() {
    const layer = this._mosaicLayer;
    const playing = Boolean(layer && layer.isPlaying);
    const offline = Boolean(layer && layer.offline);
    const tag = this._mosaicWarmupTag(layer);
    this._orderedCameras.forEach((cam, idx) => {
      const canvas = this._canvasMap.get(cam.camera_id);
      if (canvas) {
        canvas.classList.toggle("mosaic-canvas-ready", playing);
        canvas.classList.toggle("mosaic-canvas-fallback", !playing && offline);
      }
      const shimmer = this._shimmerMap.get(cam.camera_id);
      if (shimmer) shimmer.classList.toggle("hidden", playing || offline);
      const card = this._cardEls[idx];
      const badges = card && card.querySelector(".cam-badges");
      if (badges) this._paintBadges(badges, cam, tag);
    });
  }

  _resetGridDom(sig) {
    this._renderer.clearAll();
    this._canvasMap.clear();
    this._shimmerMap.clear();
    this._cardEls = [];
    this._renderedSig = sig;
    this.innerHTML = "";
  }

  _renderMosaic() {
    if (this._tileLayer) this._tileLayer.teardown();
    const layer = this._ensureMosaicLayer();
    layer.setView({ layoutPreset: this._gridLayout, page: this._page });
    const resolved = layer.resolveEntries(this._cameras, computeGridColumns, this._gridLayout, this._page);
    const { entries, cols, canvasW, canvasH, page, totalPages } = resolved;
    this._orderedCameras = entries.map((e) => e.cam);
    this._gridCols = cols;
    this._totalPages = totalPages;
    this._callbacks.onPaginationChange?.({ page, totalPages });
    const count = this._orderedCameras.length;
    if (this._focusedIndex >= count) this._focusedIndex = Math.max(0, count - 1);

    this.classList.add("grid-view", "mosaic-mode");
    this.style.gridTemplateColumns = "";
    this.style.gridTemplateRows = "";

    const sig = `mosaic:${this._gridLayout}:p${page}:${canvasW}x${canvasH}:${entries
      .map((e) => `${e.cam.camera_id}@${e.cell.nx},${e.cell.ny},${e.cell.nw},${e.cell.nh}`)
      .join("|")}`;

    if (sig === this._renderedSig && this._cardEls.length === count && this._stageEl) {
      this._orderedCameras.forEach((cam, idx) => this._syncCardClasses(this._cardEls[idx], cam, idx));
      layer.start();
      this._updateMosaicPlayingVisuals();
      this._syncWantedSnapshots();
      return;
    }

    this._resetGridDom(sig);

    const stage = el("div", {
      class: "mosaic-stage",
      style: { aspectRatio: `${canvasW} / ${canvasH}`, maxWidth: `calc((100vh - var(--topbar-h, 76px)) * ${canvasW} / ${canvasH})` },
    });
    stage.appendChild(layer.videoEl);

    const streamTag = this._mosaicWarmupTag(layer);
    entries.forEach(({ cam, cell }, idx) => {
      const { card } = this._buildCardElement(cam, idx, { mosaic: true, cell, streamTag });
      this._cardEls.push(card);
      stage.appendChild(card);
    });

    this._stageEl = stage;
    this.appendChild(stage);
    layer.start();
    this._updateMosaicPlayingVisuals();
    this._syncWantedSnapshots();
  }

  render() {
    const count = this._cameras.length;
    if (count === 0) {
      this.teardown();
      this._orderedCameras = [];
      this._stageEl = null;
      this._resetGridDom("empty");
      this.classList.remove("mosaic-mode");
      this.classList.add("grid-view");
      this.style.gridTemplateColumns = "1fr";
      this.style.gridTemplateRows = "1fr";
      this.innerHTML = "";
      this.appendChild(
        el("div", { class: "error-banner" }, [
          el("strong", {}, this._frigateError ? "Frigate NVR недоступен" : "Камеры не найдены"),
          el("span", {}, this._frigateError || "Проверьте подключение к Frigate или нажмите «Обновить»"),
        ])
      );
      return;
    }

    if (this._gridMode === "mosaic") {
      this._renderMosaic();
      return;
    }

    if (this._mosaicLayer) this._mosaicLayer.teardown();
    this._stageEl = null;
    this.classList.remove("mosaic-mode");

    const tileLayer = this._ensureTileLayer();
    const sliced = sliceCamerasForPage(this._cameras, this._gridLayout, this._page);
    this._orderedCameras = sliced.pageCameras;
    this._gridCols = sliced.cols;
    this._totalPages = sliced.totalPages;
    this._callbacks.onPaginationChange?.({ page: sliced.page, totalPages: sliced.totalPages });
    this.classList.add("grid-view");
    this.style.gridTemplateColumns = `repeat(${sliced.cols}, minmax(0, 1fr))`;
    this.style.gridTemplateRows = `repeat(${sliced.rows}, minmax(0, 1fr))`;

    const pCount = this._orderedCameras.length;
    if (this._focusedIndex >= pCount) this._focusedIndex = Math.max(0, pCount - 1);

    const sig = `${this._gridMode}:${this._gridLayout}:p${sliced.page}:${this._orderedCameras.map((c) => c.camera_id).join(",")}`;

    if (sig === this._renderedSig && this._cardEls.length === pCount) {
      this._syncWantedSnapshots();
      this._orderedCameras.forEach((cam, idx) => {
        const card = this._cardEls[idx];
        this._syncCardClasses(card, cam, idx);
        const badges = card && card.querySelector(".cam-badges");
        if (badges) this._paintBadges(badges, cam, tileLayer.getTileStreamTag(cam.camera_id));
      });
      return;
    }

    tileLayer.teardown();
    this._resetGridDom(sig);

    const initTag = this._gridMode === "webrtc" ? "CONNECTING" : "SNAPSHOT";
    const tileEntries = [];
    this._orderedCameras.forEach((cam, idx) => {
      const { card, canvasEl } = this._buildCardElement(cam, idx, { mosaic: false, streamTag: initTag });
      tileEntries.push({ cam, card, canvasEl });
      this._cardEls.push(card);
      this.appendChild(card);
    });

    tileLayer.reset(tileEntries, { mode: this._gridMode });
    this._callbacks.onTileWebRtcChange?.(tileLayer.getLiveCount());
    this._syncWantedSnapshots();
  }

  handleKey(k) {
    if (k === "Menu" && this._callbacks.onOpenSettings) return this._callbacks.onOpenSettings(), true;
    const list = this._orderedCameras.length ? this._orderedCameras : this._cameras;
    const act = resolveGridNavAction(k, this._focusedIndex, list.length, this._gridCols, this._totalPages);
    if (!act) return false;
    if (act.type === "header") return Boolean(this._callbacks.onFocusHeader?.()), true;
    if (act.type === "page") {
      this._focusedIndex = 0;
      return this._callbacks.onPageStep?.(act.delta), true;
    }
    if (act.type === "focus") {
      this._focusedIndex = act.index;
      return this._updateFocusClass(), true;
    }
    if (act.type === "select") {
      const cam = list[this._focusedIndex];
      if (cam) this._callbacks.onSelectCamera?.(cam.camera_id);
      return true;
    }
    if (act.type === "exit" && this._callbacks.onExitApp) return this._callbacks.onExitApp(), true;
    return false;
  }
}

defineElement("alice-camera-grid", AliceCameraGrid);
