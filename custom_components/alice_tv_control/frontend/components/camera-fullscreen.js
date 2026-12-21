import { BaseLightElement, defineElement } from "../core/wc.js";
import { button, el } from "../ui/primitives.js";
import { bindFullscreenInteractions, createFullscreenControls, syncFullscreenPtzUi } from "./camera-fullscreen-controls.js";
import { clearPtzInputTimers, endPtzInput, handleFullscreenKey, sortElementsVisually, startPtzInput, togglePtzFocusMode, triggerPtzAutofocus } from "./camera-fullscreen-keys.js";
import { FullscreenStreamController } from "./fullscreen-stream.js";
import { PTZ_TRANSIENT_PRESET_MS, PTZ_TRANSIENT_ZOOM_MS, PtzQualityController } from "./ptz-quality-controller.js";

export class AliceCameraFullscreen extends BaseLightElement {
  constructor() {
    super();
    this._active = false;
    this._isTvSession = true;
    this._cam = null;
    this._state = {};
    this._ptzMode = false;
    this._ptzFocusMode = false;
    this._presetBarOpen = false;
    this._hudFocusMode = false;
    this._hudFocusIdx = 0;
    this._hudFocusBtn = null;
    this._focusedPresetIdx = 0;
    this._hudFadeTimer = null;
    this._hudFocusIdleTimer = null;
    this._ptzStepSeconds = 0.3;
    this._heldPtzKey = null;
    this._ptzHoldTimer = null;
    this._ptzHoldExtended = false;
    this._ptzHighlightTimer = null;
    this._ptzPressStartedAt = 0;
    this._ptzSafetyTimer = null;
    this._focusToggleHoldTimer = null;
    this._focusToggleHeldKey = null;
    this._focusToggleLongFired = false;
    this._returnAnchor = null;
    this._callbacks = {};
    this._streamCtrl = null;
    this._built = false;

    this._ptzQuality = new PtzQualityController({
      onNotify: (msg, ms) => this._callbacks.onToast && this._callbacks.onToast(msg, ms),
      onRequestRender: () => this.render(),
      onJumpToLiveEdge: (opts) => this._streamCtrl && this._streamCtrl.jumpToLiveEdge(opts),
    });
  }

  configure({ urlBuilder, sendWebRtcOffer, onAction, onToast, preferMp4 = false, isExternal = false }) {
    this._callbacks = { urlBuilder, sendWebRtcOffer, onAction, onToast, preferMp4, isExternal };
    this._ensureDom();
  }

  disconnectedCallback() {
    this.teardown();
    super.disconnectedCallback();
  }

  _desiredQuality(cam = this._cam) {
    return this._state.quality || (cam && cam.default_quality) || "main";
  }

  _ptzContext() {
    return {
      active: this._active,
      cam: this._cam,
      ptzMode: this._ptzMode,
      desiredQuality: this._desiredQuality(this._cam),
    };
  }

  _ensureDom() {
    if (this._built) return;
    this._built = true;
    this.className = "fullscreen-view hidden";

    this._videoA = el("video", { id: "live-video", class: "stream-active hidden", autoplay: true, playsinline: true, muted: true });
    this._videoA.muted = true;
    this._videoB = el("video", { id: "live-video-staging", class: "stream-staging", autoplay: true, playsinline: true, muted: true });
    this._videoB.muted = true;
    this._fallbackImg = el("img", { id: "live-fallback-img", class: "hidden", alt: "Live camera frame" });
    this._loadingEl = el("div", { id: "stream-loading", class: "stream-loading hidden" }, "Подключение потока…");

    const ctrls = createFullscreenControls({
      onPrev: () => this._post("prev"),
      onNext: () => this._post("next"),
      onQuality: () => this._post("quality"),
      onTogglePresets: () => {
        if (!this._cam || !this._cam.ptz || !this._cam.ptz.presets.length) return;
        this._presetBarOpen = !this._presetBarOpen;
        if (this._presetBarOpen) this._hudFocusMode = false;
        this.render();
      },
      onTogglePtz: () => {
        if (!this._cam || !this._cam.ptz || !this._cam.ptz.is_ptz) return;
        this._setPtzMode(!this._ptzMode);
      },
      onPtzHome: () => {
        if (!this._cam) return;
        this._engageTransientPtz(PTZ_TRANSIENT_PRESET_MS);
        this._post("ptz_home", { camera_id: this._cam.camera_id });
      },
      onPtzZoomStep: (dir) => {
        if (!this._cam) return;
        this._engageTransientPtz(PTZ_TRANSIENT_ZOOM_MS);
        this._post("ptz_zoom", { camera_id: this._cam.camera_id, argument: dir, timed: true });
      },
      onHoldReturn: () => this._post("ptz_hold_toggle"),
      onCastToTv: () => this._post("cast_to_tv", { camera_id: this._cam && this._cam.camera_id }),
      onShowGrid: () => this._post("show_grid"),
      onPtzMoveStart: (dir) => startPtzInput(this, `ptr:move:${dir}`, "ptz_move", dir),
      onPtzZoomStart: (dir) =>
        startPtzInput(
          this,
          `ptr:zoom:${dir}`,
          this._ptzFocusMode && this._cam && this._cam.ptz && this._cam.ptz.has_focus ? "ptz_focus" : "ptz_zoom",
          dir
        ),
      onPtzStop: () => endPtzInput(this, null),
      onToggleFocusMode: () => togglePtzFocusMode(this),
      onAutofocus: () => triggerPtzAutofocus(this),
    });

    this._ptzCrosshair = ctrls.ptzCrosshair;
    this._ptzBadgeEl = ctrls.ptzBadgeEl;
    this._zoomGroupEl = ctrls.zoomGroup;
    this._focusToggleBtn = ctrls.focusToggleBtn;
    this._ptzArrows = ctrls.ptzArrows || {};
    this._zoomButtons = ctrls.zoomButtons || {};
    this._hudButtons = ctrls.hudButtons || [];
    this._camNameEl = ctrls.camNameEl;
    this._transportEl = ctrls.transportEl;
    this._qualityEl = ctrls.qualityBtn;
    this._ptzBtnEl = ctrls.ptzToggleBtn;
    this._presetsBtnEl = ctrls.presetsBtn;
    this._zoomInHudBtn = ctrls.zoomInHudBtn;
    this._zoomOutHudBtn = ctrls.zoomOutHudBtn;
    this._homeBtnEl = ctrls.homeBtn;
    this._castTvBtnEl = ctrls.castTvBtn;
    this._plateBadgeEl = ctrls.plateBadgeEl;
    this._returnTimerEl = ctrls.returnTimerEl;
    this._holdReturnBtn = ctrls.holdReturnBtn;

    this._stageEl = el("div", { class: "video-stage" }, [this._videoB, this._videoA, this._fallbackImg, this._loadingEl]);
    this._streamCtrl = new FullscreenStreamController({
      videoEl: this._videoA,
      stagingVideoEl: this._videoB,
      stageEl: this._stageEl,
      fallbackImgEl: this._fallbackImg,
      loadingEl: this._loadingEl,
      urlBuilder: (p) => this._callbacks.urlBuilder(p),
      sendWebRtcOffer: (s, sdp) => this._callbacks.sendWebRtcOffer(s, sdp),
      preferMp4: Boolean(this._callbacks.preferMp4),
      isExternal: Boolean(this._callbacks.isExternal),
      onStatus: (text) => { if (this._transportEl) this._transportEl.textContent = text; },
      onProfileChange: (info) =>
        this._ptzQuality.handleProfileChange(info, this._active && this._cam ? this._cam.camera_id : null, this._desiredQuality(this._cam), this._qualityEl),
    });

    this._presetBarEl = el("div", { id: "preset-bar", class: "preset-bar hidden" });
    this._hintsEl = el("div", { class: "fs-hud-bottom", id: "fs-hints" });
    this._hudEl = el("div", { id: "fs-hud", class: "fs-hud" }, [ctrls.hudTop, this._presetBarEl, this._hintsEl]);

    this.listen(this._videoA, "resize", () => this._streamCtrl && this._streamCtrl.updateResolution());
    this.listen(this._videoB, "resize", () => this._streamCtrl && this._streamCtrl.updateResolution());
    this.append(this._stageEl, this._ptzCrosshair, this._hudEl);
    bindFullscreenInteractions(this, this._stageEl, this._hudEl);
  }

  _post(action, extra = {}) {
    if (this._callbacks.onAction) return this._callbacks.onAction(action, extra);
    return Promise.resolve(null);
  }

  _setPtzMode(nextEnabled, { focusHud = false } = {}) {
    const cam = this._cam;
    if (!cam || !cam.ptz || !cam.ptz.is_ptz) {
      this._ptzMode = false;
      return;
    }
    if (nextEnabled) {
      this._ptzMode = true;
      this._hudFocusMode = false;
      this._ptzQuality.enterPtzMode(cam, this._desiredQuality(cam));
      this.render();
      return;
    }
    clearPtzInputTimers(this);
    this._heldPtzKey = null;
    this._ptzHoldExtended = false;
    this._clearPtzHighlights();
    this._ptzMode = false;
    this._ptzFocusMode = false;
    if (focusHud) {
      this._hudFocusMode = true;
      const vis = this._visibleHudButtons();
      const idx = vis.indexOf(this._ptzBtnEl);
      this._hudFocusIdx = idx >= 0 ? idx : 0;
      this._hudFocusBtn = vis[this._hudFocusIdx] || null;
    }
    this._ptzQuality.exitPtzMode(() => this._ptzContext());
    this.render();
  }

  _engageTransientPtz(restoreDelayMs) {
    this._ptzQuality.engageTransientSub(this._cam, {
      ptzMode: this._ptzMode,
      desiredQuality: this._desiredQuality(this._cam),
      restoreDelayMs,
      getContext: () => this._ptzContext(),
    });
  }

  _onPtzMotionEnd() {
    clearTimeout(this._ptzSafetyTimer);
    this._clearPtzHighlights();
    this._post("ptz_stop");
    this._ptzQuality.onMotionEnd();
  }

  setState({ active, camera, roomState, isTvSession = true, ptzStepSeconds = null, heroPreview = null }) {
    this._ensureDom();
    this._isTvSession = Boolean(isTvSession);
    if (Number.isFinite(Number(ptzStepSeconds)) && Number(ptzStepSeconds) > 0) this._ptzStepSeconds = Number(ptzStepSeconds);
    if (!active || !camera) {
      clearPtzInputTimers(this);
      this._active = false;
      this._ptzMode = false;
      this._ptzFocusMode = false;
      this._presetBarOpen = false;
      this._hudFocusMode = false;
      this._heldPtzKey = null;
      this._ptzHoldExtended = false;
      this._ptzQuality.reset();
      this._clearPtzHighlights();
      this.classList.add("hidden");
      this.teardown();
      return;
    }
    if (this._ptzQuality.syncCamera(camera)) {
      this._ptzMode = false;
      this._ptzFocusMode = false;
    }
    this._active = true;
    this._cam = camera;
    this._state = roomState || {};
    if (roomState && roomState.open_presets && camera.ptz && camera.ptz.presets && camera.ptz.presets.length) this._presetBarOpen = true;
    this.classList.remove("hidden");
    if (heroPreview && this._streamCtrl) this._streamCtrl.setHeroPreview(heroPreview);
    this.render();
  }

  render() {
    const cam = this._cam;
    if (!cam || !this._active) return;

    const quality = this._desiredQuality(cam);
    this._ptzQuality.onDesiredQuality(quality);
    this._camNameEl.textContent = cam.name;
    this._ptzQuality.syncQualityBadge(this._qualityEl, cam, quality);
    this._castTvBtnEl.classList.toggle("hidden", this._isTvSession);

    const { isPtz } = syncFullscreenPtzUi(this, cam);

    if (cam.last_plate) {
      this._plateBadgeEl.textContent = cam.last_plate;
      this._plateBadgeEl.classList.remove("hidden");
    } else {
      this._plateBadgeEl.classList.add("hidden");
    }

    const rem = this._state.auto_return_remaining;
    if (rem !== null && rem !== undefined && rem >= 0) {
      this._returnAnchor = { sec: rem, at: Date.now() };
      this._holdReturnBtn.classList.remove("hidden");
      this.tickCountdown();
    } else if (this._state.hold_return && isPtz && cam.ptz.auto_return_seconds > 0) {
      this._returnAnchor = null;
      this._holdReturnBtn.classList.remove("hidden");
      this._returnTimerEl.textContent = "ПАУЗА";
    } else {
      this._returnAnchor = null;
      this._holdReturnBtn.classList.add("hidden");
    }

    this._syncHudFocus();
    this._renderPresetBar(cam);
    this.wakeHud();

    this._streamCtrl.syncTarget(cam, {
      desiredQuality: quality,
      requestedProfile: this._ptzQuality.ptzSubActive ? "sub" : null,
      reason: this._ptzQuality.ptzSubActive ? "ptz" : "normal",
      onSwapped: this._ptzQuality.consumeSwapCallback(),
    });
  }

  _visibleHudButtons() {
    return sortElementsVisually((this._hudButtons || []).filter((btn) => btn && !btn.classList.contains("hidden")));
  }

  _syncHudFocus() {
    (this._hudButtons || []).forEach((btn) => btn && btn.classList.remove("focused"));
    if (!this._hudFocusMode) return void (this._hudFocusBtn = null);
    const vis = this._visibleHudButtons();
    if (!vis.length) return void ((this._hudFocusMode = false), (this._hudFocusBtn = null));
    const pinnedIdx = this._hudFocusBtn ? vis.indexOf(this._hudFocusBtn) : -1;
    this._hudFocusIdx = pinnedIdx >= 0 ? pinnedIdx : Math.max(0, Math.min(this._hudFocusIdx, vis.length - 1));
    this._hudFocusBtn = vis[this._hudFocusIdx];
    this._hudFocusBtn.classList.add("focused");
  }

  _syncPresetFocus() {
    if (!this._presetBarEl) return;
    this._presetBarEl.querySelectorAll(".preset-btn").forEach((btn, idx) => btn.classList.toggle("focused", idx === this._focusedPresetIdx));
  }

  _clearPtzHighlights() {
    Object.values(this._ptzArrows || {}).forEach((node) => node && node.classList.remove("active"));
    Object.values(this._zoomButtons || {}).forEach((node) => node && node.classList.remove("active"));
    if (this._focusToggleBtn) this._focusToggleBtn.classList.remove("active");
  }

  _renderPresetBar(cam) {
    const presets = (cam.ptz && cam.ptz.presets) || [];
    if (!this._presetBarOpen || presets.length === 0) {
      this._presetBarEl.classList.add("hidden");
      return;
    }
    this._presetBarEl.innerHTML = "";
    if (this._focusedPresetIdx >= presets.length) this._focusedPresetIdx = 0;
    presets.forEach((preset, idx) => {
      this._presetBarEl.appendChild(
        button({
          text: idx < 9 ? `${idx + 1}. ${preset.label}` : preset.label,
          variant: "preset",
          focused: idx === this._focusedPresetIdx,
          onClick: () => {
            this._focusedPresetIdx = idx;
            this._engageTransientPtz(PTZ_TRANSIENT_PRESET_MS);
            this._post("ptz_preset", { camera_id: cam.camera_id, argument: preset.id });
          },
        })
      );
    });
    this._presetBarEl.classList.remove("hidden");
  }

  tickCountdown() {
    if (!this._built || !this._returnAnchor || this._state.hold_return) return;
    const elapsed = Math.floor((Date.now() - this._returnAnchor.at) / 1000);
    const rem = Math.max(0, this._returnAnchor.sec - elapsed);
    this._returnTimerEl.textContent = `${Math.floor(rem / 60)}:${String(rem % 60).padStart(2, "0")}`;
  }

  wakeHud() {
    if (!this._hudEl) return;
    this._hudEl.classList.remove("dimmed");
    clearTimeout(this._hudFadeTimer);
    clearTimeout(this._hudFocusIdleTimer);
    if (!this._ptzMode && !this._presetBarOpen && this._active) {
      if (!this._hudFocusMode) {
        this._hudFadeTimer = this.addTimer(setTimeout(() => this._hudEl.classList.add("dimmed"), 4500));
      } else {
        this._hudFocusIdleTimer = this.addTimer(setTimeout(() => {
          this._hudFocusMode = false;
          this._syncHudFocus();
          this._hudEl.classList.add("dimmed");
        }, 10000));
      }
    }
  }

  dimHud() {
    if (!this._hudEl) return;
    clearTimeout(this._hudFadeTimer);
    clearTimeout(this._hudFocusIdleTimer);
    this._hudFocusMode = false;
    this._syncHudFocus();
    this._hudEl.classList.add("dimmed");
  }

  teardown() {
    clearPtzInputTimers(this);
    this.clearTimers();
    this._ptzQuality.clearTimers();
    this._ptzFocusMode = false;
    this._heldPtzKey = null;
    this._ptzHoldExtended = false;
    this._clearPtzHighlights();
    if (this._streamCtrl) this._streamCtrl.stop();
  }

  handleKey(k, action = "down", isRepeat = false) {
    return handleFullscreenKey(this, k, action, isRepeat);
  }
}

defineElement("alice-camera-fullscreen", AliceCameraFullscreen);
