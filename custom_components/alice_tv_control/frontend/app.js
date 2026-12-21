import { CameraApiClient, CameraWsTransport, normalizeGridLayout, normalizeGridMode, resolveDeviceSessionId, stripTokenFromUrl } from "./core/api.js";
import { cancelHeroExitTransition, captureFullscreenCameraFrame, captureGridCameraFrame, playHeroExitTransition } from "./core/hero-transition.js";
import { computeOptimisticState } from "./core/optimistic.js";
import { applyDeviceProfile, resolveEffectiveGridMode } from "./core/view-profile.js";
import { BaseLightElement, defineElement } from "./core/wc.js";
import { el } from "./ui/primitives.js";
import { createHeaderBar, formatGridModeBadge } from "./ui/header-bar.js";
import "./components/camera-grid.js";
import "./components/camera-fullscreen.js";
import "./components/camera-settings.js";
import "./components/install-prompt.js";
import "./components/vision-overlay.js";

const KEY_DOWN_MAP = {
  ArrowLeft: "ArrowLeft", ArrowRight: "ArrowRight", ArrowUp: "ArrowUp", ArrowDown: "ArrowDown",
  Enter: "Enter", " ": "Enter", Escape: "Back", Backspace: "Back", BrowserBack: "Back",
  PageUp: "ChannelUp", PageDown: "ChannelDown", ContextMenu: "Menu", F2: "Menu",
  MediaPlayPause: "FocusToggle", ColorF2Yellow: "FocusToggle", f: "FocusToggle", F: "FocusToggle",
};

export class AliceCameraApp extends BaseLightElement {
  constructor() {
    super();
    this._boot = window.__ALICE_CAM_BOOTSTRAP__ || {};
    let inIframe = false;
    try { inIframe = window.self !== window.top; } catch (_) { inIframe = true; }
    this._isPanel = Boolean(this._boot.isPanel) || inIframe;
    this._isExternal = Boolean(this._boot.isExternal);
    const tr = this._boot.transports || {};
    this._mosaicPreferMp4 = Array.isArray(tr.mosaic) ? tr.mosaic[0] === "mp4" : this._isExternal;
    this._cameraPreferMp4 = Array.isArray(tr.camera) ? tr.camera[0] === "mp4" : false;
    this._isNative = Boolean(window.AliceTvCamerasApp) || /AliceTvCamerasApp/i.test(navigator.userAgent);

    const s0 = this._boot.state || {};
    this._area = this._boot.area || s0.area_id || "gostinaia";
    this._sessionId = resolveDeviceSessionId({ isNative: this._isNative, area: this._area, explicitSession: this._boot.sessionId || "" });
    this._isTvSession = this._sessionId.startsWith("tv:");
    this._ws = null;
    this._api = new CameraApiClient(this._boot.token || "", this._sessionId, null);
    this._frigateError = s0.frigate_error ? String(s0.frigate_error) : "";
    this._state = s0.state || { mode: "grid", active_camera: null, quality: "main", ptz_mode: false, hold_return: false, auto_return_remaining: null };
    this._cameras = s0.cameras || [];
    this._gridMode = normalizeGridMode(s0.grid_mode || "mosaic");
    this._gridLayout = normalizeGridLayout(s0.grid_layout || "auto");
    this._page = 1; this._totalPages = 1;
    this._gridModeOverride = this._boot.gridModeOverride ? normalizeGridMode(this._boot.gridModeOverride) : null;
    this._mosaicStatus = null; this._webrtcLiveCount = 0;
    this._ptzStepSeconds = Number(s0.ptz_step_seconds) || 0.3;
    this._focusZone = "grid";
    this._deepLinkUrl = s0.deep_link || "alicecam://open";
    this._apkUrl = this._api.url(s0.app_download_url || "/api/alice_tv_control/app.apk");
    this._toastTimer = null; this._built = false; this._optimisticSeq = 0; this._pendingNavActions = 0;
  }

  connectedCallback() {
    super.connectedCallback();
    stripTokenFromUrl();
    document.documentElement.dataset.surface = this._isPanel ? "panel" : "tv";
    this._deviceProfile = applyDeviceProfile();
    this._ensureDom();
    this._bindGlobalEvents();
    this.applyServerPayload(this._boot.state);

    if (this._boot.initialCamera) {
      this._postAction("select_camera", { camera_id: this._boot.initialCamera });
    } else if (this._boot.initialMode === "grid") {
      this._postAction("show_grid");
    }
    if (!this._isNative && !this._isPanel) {
      this._installPrompt.open();
    }
    this._ws.connect(this._area, this._sessionId);
  }

  disconnectedCallback() {
    if (this._ws) this._ws.close();
    super.disconnectedCallback();
  }

  _ensureDom() {
    if (this._built) return;
    this._built = true;
    this.className = "app-root";

    this._header = createHeaderBar({
      isTvSession: this._isTvSession, onOpenEvents: () => this._openEvents(), onOpenCommands: () => this._visionEl.openCommandsMenu(this._cameras),
      onCastGrid: () => this._postAction("cast_to_tv", { argument: "grid" }), onOpenInstall: () => this._installPrompt.open(),
      onOpenSettings: () => this._openSettings(), onRefresh: () => this._postAction("refresh"),
      onPrevPage: () => this._stepPage(-1), onNextPage: () => this._stepPage(1),
    });

    this._gridEl = el("alice-camera-grid", { id: "grid-view" });
    this._fsEl = el("alice-camera-fullscreen", { id: "fullscreen-view" });
    this._settingsEl = el("alice-camera-settings", { id: "settings-view" });
    this._installPrompt = el("alice-install-prompt", { id: "install-prompt" });
    this._visionEl = el("alice-vision-overlay", { id: "vision-overlay" });
    this._toastEl = el("div", { id: "toast", class: "toast hidden" });

    this._gridEl.configure({
      urlBuilder: (p) => this._api.url(p),
      sendWebRtcOffer: (stream, sdp) => this._api.sendWebRtcOffer(stream, sdp),
      fetchMosaicLayout: (layout, page) => this._api.fetchMosaicLayout(layout, page),
      onSnapshotCamerasChange: (cams) => this._ws && this._ws.setSnapshotCameras(cams),
      onSelectCamera: (cameraId) => this._postAction("select_camera", { camera_id: cameraId }),
      onOpenSettings: () => this._openSettings(),
      onFocusHeader: () => this._setFocusZone("header"),
      onPageStep: (delta) => this._stepPage(delta),
      onPaginationChange: ({ page, totalPages }) => {
        this._page = Math.max(1, Number(page) || 1);
        this._totalPages = Math.max(1, Number(totalPages) || 1);
        this._header.setPagination({ page: this._page, totalPages: this._totalPages });
      },
      onMosaicStatus: (st) => { this._mosaicStatus = st; this._updateModeLabel(); },
      onTileWebRtcChange: (liveCount) => { this._webrtcLiveCount = liveCount; this._updateModeLabel(); },
      preferMp4: this._mosaicPreferMp4, cameraPreferMp4: this._cameraPreferMp4, isExternal: this._isExternal,
      onExitApp: () => this._exitApp(),
    });

    this._fsEl.configure({
      urlBuilder: (p) => this._api.url(p),
      sendWebRtcOffer: (stream, sdp) => this._api.sendWebRtcOffer(stream, sdp),
      onAction: (action, extra) => this._postAction(action, extra),
      onToast: (msg, ms) => this.showToast(msg, ms),
      preferMp4: this._cameraPreferMp4,
      isExternal: this._isExternal,
    });

    this._settingsEl.configure({
      fetchSettings: () => this._api.fetchSettings(this._area),
      saveSettings: async (payload, targetArea) => {
        const res = await this._api.saveSettings(payload);
        if (!res) return null;
        if (targetArea && targetArea !== this._area) {
          this._switchArea(targetArea);
        }
        return res;
      },
      onApplied: (res) => (res && res.state ? this.applyServerPayload(res.state) : this._syncViews()),
      syncIntents: () => this._api.syncIntents(),
      probeServers: (urls) => this._api.probeServers(urls),
      refreshCameras: () => this._postAction("refresh"),
      getArea: () => this._area,
      isNative: () => this._isNative,
      isAdvancedAllowed: () => !this._isNative && !this._isTvSession,
      onOpenInstall: () => this._installPrompt.open(),
      onViewProfileChange: () => { this._deviceProfile = applyDeviceProfile(); this._syncViews(); },
      onClosed: () => this._syncViews(),
      onToast: (msg) => this.showToast(msg),
    });

    this._installPrompt.configure({
      apkUrl: this._apkUrl,
      deepLinkUrl: this._deepLinkUrl,
      onClosed: () => {
        if (!this._isPanel) this._header.btnHeaderInstall.classList.remove("hidden");
      },
    });

    this._visionEl.configure({ urlBuilder: (p) => this._api.url(p), onDismiss: () => this._api.dismissVision(), onSelectEvent: (ref, mode) => this._api.showVisionEvent(ref, mode), onLoadPreset: (p) => this._openEvents(p), onDescribeCamera: (c) => this._describeCamera(c), onDescribeEvent: (ref) => this._api.describeVisionEvent(ref) });

    this._ws = new CameraWsTransport({
      token: this._boot.token || "",
      onOpen: () => this._header.sseDot.classList.add("online"),
      onError: () => this._header.sseDot.classList.remove("online"),
      onState: (payload) => this.applyServerPayload(payload),
      onVisionDisplay: (payload) => this._visionEl.applyPayload(payload),
      onFrame: (cameraId, jpegBytes) => this._gridEl.handleSnapshotFrame(cameraId, jpegBytes),
      onClose: () => this._exitApp(true),
    });
    this._api.ws = this._ws;

    this.append(this._header.root, this._gridEl, this._fsEl, this._settingsEl, this._installPrompt, this._visionEl, this._toastEl);
    this._tickClock();
    this.addTimer(setInterval(() => this._tickClock(), 1000));
  }

  _switchArea(nextArea) {
    this._area = nextArea;
    if (this._isNative) {
      this._sessionId = `tv:${this._area}`;
      this._isTvSession = true;
      this._api.setSessionId(this._sessionId);
    }
    this._ws.connect(this._area, this._sessionId);
  }

  _exitApp(fromWsClose = false) {
    if (this._isNative && window.AliceTvCamerasApp && window.AliceTvCamerasApp.closeApp) {
      this._gridEl.teardown();
      this._fsEl.teardown();
      window.AliceTvCamerasApp.closeApp();
      return;
    }
    if (fromWsClose) this._postAction("show_grid");
    else this.showToast("Для выхода закройте вкладку");
  }

  _bindGlobalEvents() {
    window.__onTvKey = (key, action, isRepeat = false) => this._handleTvKey(key, action, Boolean(isRepeat));
    window.__onDeepLink = (params) => {
      if (!params) return;
      if (params.area && params.area !== this._area) this._switchArea(params.area);
      if (params.camera) this._postAction("select_camera", { camera_id: params.camera });
      else if (params.mode === "grid") this._postAction("show_grid");
    };

    this.listen(window, "keydown", (ev) => {
      if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
      const tag = ev.target && ev.target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      const mapped = KEY_DOWN_MAP[ev.key] || ev.key;
      if (mapped.startsWith("Arrow") || mapped === "Enter" || mapped === "Back" || mapped === "ChannelUp" || mapped === "ChannelDown" || mapped === "FocusToggle") {
        ev.preventDefault();
      }
      this._handleTvKey(mapped, "down", ev.repeat);
    });

    this.listen(window, "keyup", (ev) => {
      const mapped = KEY_DOWN_MAP[ev.key] || ev.key;
      this._handleTvKey(mapped, "up", false);
    });

    this.listen(document, "visibilitychange", () => {
      if (document.hidden) {
        this._gridEl.teardown();
        this._fsEl.teardown();
      } else {
        this._syncViews();
      }
    });
    const onVp = () => { const p = applyDeviceProfile(); if (p !== this._deviceProfile) { this._deviceProfile = p; this._syncViews(); } };
    this.listen(window, "resize", onVp);
    this.listen(window, "orientationchange", onVp);
  }

  _tickClock() {
    this._header.clockEl.textContent = new Date().toLocaleTimeString("ru-RU", {
      hour: "2-digit",
      minute: "2-digit",
    });
    if (this._fsEl) this._fsEl.tickCountdown();
  }

  showToast(msg, ms = 2600) {
    if (!msg) return;
    const place = () => {
      const fsOpen = this._fsEl && !this._fsEl.classList.contains("hidden");
      const anchor = fsOpen ? this._fsEl.querySelector(".fs-hud:not(.dimmed) .fs-hud-top") : this._header && this._header.root;
      this._toastEl.style.top = `${anchor ? Math.max(12, Math.round(anchor.getBoundingClientRect().bottom + 8)) : 16}px`;
    };
    place();
    requestAnimationFrame(place);
    this._toastEl.textContent = msg;
    this._toastEl.classList.remove("hidden");
    clearTimeout(this._toastTimer);
    this._toastTimer = this.addTimer(setTimeout(() => this._toastEl.classList.add("hidden"), ms));
  }

  async _postAction(action, extra = {}) {
    const nextState = computeOptimisticState(this._state, this._cameras, action, extra);
    const optimistic = Boolean(nextState);
    let mySeq = 0;
    if (optimistic) {
      this._pendingNavActions += 1;
      mySeq = ++this._optimisticSeq;
      this._state = nextState;
      this._syncViews();
    }
    try {
      const data = await this._api.postAction(this._area, action, extra);
      if (data && data.toast) this.showToast(data.toast);
      if (data && data.state && (!optimistic || mySeq === this._optimisticSeq)) {
        this.applyServerPayload(data.state, { fromAction: true });
      }
      return data;
    } finally {
      if (optimistic) this._pendingNavActions = Math.max(0, this._pendingNavActions - 1);
    }
  }

  _effectiveGridMode() {
    return resolveEffectiveGridMode(this._gridModeOverride || this._gridMode, this._deviceProfile, undefined, { cameraPreferMp4: this._cameraPreferMp4 });
  }

  _stepPage(delta) {
    if (this._totalPages <= 1) return;
    const total = this._totalPages;
    this._page = ((this._page - 1 + delta + total) % total) + 1;
    this._header.setPagination({ page: this._page, totalPages: total });
    this._syncViews();
  }

  _setFocusZone(zone) {
    this._focusZone = zone === "header" ? "header" : "grid";
    this._header.setFocused(this._focusZone === "header");
    this._gridEl.setGridFocused(this._focusZone === "grid");
  }

  _updateModeLabel() {
    this._header.modeLabel.textContent = formatGridModeBadge({ mode: this._effectiveGridMode(), mosaicStatus: this._mosaicStatus, webrtcLiveCount: this._webrtcLiveCount, cameraCount: this._cameras.length });
  }

  async _openEvents(preset) {
    const res = await this._api.requestVisionSummary(preset || { period: "today", severity: "all", labels: ["person"] });
    if (!res || !res.ok) this.showToast("Не удалось загрузить события Frigate");
  }
  async _describeCamera(camera) {
    this.showToast("Анализирую камеру…");
    const res = await this._api.describeVisionCamera(camera);
    if (!res || !res.ok) this.showToast("Не удалось получить AI-обзор камеры");
  }

  _openSettings() {
    this._setFocusZone("grid");
    this._gridEl.teardown();
    this._fsEl.teardown();
    this._settingsEl.open();
  }

  applyServerPayload(payload, { fromAction = false } = {}) {
    if (!payload) return;
    if (payload.area_id) this._area = payload.area_id;
    if (payload.area_name) this._header.areaLabel.textContent = payload.area_name;
    if (payload.grid_mode) this._gridMode = normalizeGridMode(payload.grid_mode);
    if (Number.isFinite(Number(payload.ptz_step_seconds)) && Number(payload.ptz_step_seconds) > 0) {
      this._ptzStepSeconds = Number(payload.ptz_step_seconds);
    }
    if (payload.grid_layout) {
      const nextLayout = normalizeGridLayout(payload.grid_layout);
      if (nextLayout !== this._gridLayout) this._page = 1;
      this._gridLayout = nextLayout;
    }
    this._frigateError = payload.frigate_error ? String(payload.frigate_error) : "";
    if (typeof payload.is_tv_session === "boolean") {
      this._isTvSession = payload.is_tv_session;
      this._header.btnCastGrid.classList.toggle("hidden", this._isTvSession);
    }
    if (payload.deep_link) this._deepLinkUrl = payload.deep_link;
    if (payload.app_download_url) this._apkUrl = this._api.url(payload.app_download_url);
    this._installPrompt.updateLinks({
      apkUrl: this._apkUrl,
      apkDirectUrl: payload.apk_direct_url || "",
      apkQrUrl: this._api.url("/api/alice_tv_control/apk_qr.svg"),
      deepLinkUrl: this._deepLinkUrl,
    });

    if (Array.isArray(payload.cameras)) this._cameras = payload.cameras;
    if (payload.state && (fromAction || this._pendingNavActions === 0)) {
      this._state = payload.state;
    }
    if (payload.toast) this.showToast(payload.toast);

    this._syncViews();
  }

  _syncViews() {
    const effectiveGridMode = this._effectiveGridMode();
    this._updateModeLabel();

    const fsMode = this._state.mode === "fullscreen";
    const activeCam = fsMode
      ? this._cameras.find((c) => c.camera_id === this._state.active_camera) || this._cameras[0]
      : null;
    const effectiveFs = fsMode && Boolean(activeCam);
    const fsActive = !this._settingsEl.isOpen && effectiveFs;
    const paused = this._settingsEl.isOpen || effectiveFs;
    const wasFs = Boolean(this._fsEl._active);
    const prevCamId = this._fsEl._cam && this._fsEl._cam.camera_id;
    const heroPreview = fsActive && !wasFs ? captureGridCameraFrame(this._gridEl, activeCam.camera_id) : null;
    const heroExit = !fsActive && wasFs && !this._settingsEl.isOpen && prevCamId ? captureFullscreenCameraFrame(this._fsEl, prevCamId) : null;
    if (heroPreview || this._settingsEl.isOpen) cancelHeroExitTransition();
    if (effectiveFs && activeCam) this._gridEl.focusCameraById(activeCam.camera_id);

    this._gridEl.setState({ cameras: this._cameras, gridMode: effectiveGridMode, gridLayout: this._gridLayout, page: this._page, frigateError: this._frigateError, deviceProfile: this._deviceProfile, paused });
    this._fsEl.setState({ active: fsActive, camera: activeCam, roomState: this._state, isTvSession: this._isTvSession, ptzStepSeconds: this._ptzStepSeconds, heroPreview });
    if (heroExit) playHeroExitTransition(heroExit, this._gridEl);
    this._header.syncFocus();
  }

  _handleTvKey(key, action = "down", isRepeat = false) {
    const k = String(key || "");
    if (action === "down" && this._visionEl && this._visionEl.isOpen && this._visionEl.handleKey(k)) return true;
    if (action === "down" && this._installPrompt.isOpen) return this._installPrompt.handleKey(k);
    if (action === "down" && this._settingsEl.isOpen) return this._settingsEl.handleKey(k);
    if (this._state.mode === "fullscreen") return this._fsEl.handleKey(k, action, isRepeat);
    if (action === "down" && this._focusZone === "header") {
      return this._header.handleKey(k, () => this._setFocusZone("grid"));
    }
    if (action === "down") return this._gridEl.handleKey(k);
    return false;
  }
}

defineElement("alice-camera-app", AliceCameraApp);
