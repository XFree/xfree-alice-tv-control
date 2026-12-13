import { BaseLightElement, defineElement } from "../core/wc.js";
import { button, el } from "../ui/primitives.js";
import { createFullscreenControls } from "./camera-fullscreen-controls.js";
import { FullscreenStreamController } from "./fullscreen-stream.js";

export class AliceCameraFullscreen extends BaseLightElement {
  constructor() {
    super();
    this._active = false;
    this._isTvSession = true;
    this._cam = null;
    this._state = {};
    this._ptzMode = false;
    this._presetBarOpen = false;
    this._hudFocusMode = false;
    this._hudFocusIdx = 0;
    this._focusedPresetIdx = 0;
    this._hudFadeTimer = null;
    this._ptzSafetyTimer = null;
    this._returnAnchor = null;
    this._callbacks = {};
    this._streamCtrl = null;
    this._built = false;
  }

  configure({ urlBuilder, sendWebRtcOffer, onAction }) {
    this._callbacks = { urlBuilder, sendWebRtcOffer, onAction };
    this._ensureDom();
  }

  disconnectedCallback() {
    this.teardown();
    super.disconnectedCallback();
  }

  _ensureDom() {
    if (this._built) return;
    this._built = true;
    this.className = "fullscreen-view hidden";

    this._video = el("video", { id: "live-video", class: "hidden", autoplay: true, playsinline: true, muted: true });
    this._video.muted = true;
    this._fallbackImg = el("img", { id: "live-fallback-img", class: "hidden", alt: "Live camera frame" });
    this._loadingEl = el("div", { id: "stream-loading", class: "stream-loading hidden" }, "Подключение потока…");

    const ctrls = createFullscreenControls({
      onPrev: () => this._post("prev"),
      onNext: () => this._post("next"),
      onQuality: () => this._post("quality"),
      onTogglePresets: () => {
        if (!this._cam || !this._cam.ptz || !this._cam.ptz.presets.length) return;
        this._presetBarOpen = !this._presetBarOpen;
        this._renderPresetBar(this._cam);
        this.wakeHud();
      },
      onTogglePtz: () => {
        if (!this._cam || !this._cam.ptz || !this._cam.ptz.is_ptz) return;
        this._ptzMode = !this._ptzMode;
        if (this._ptzMode) this._hudFocusMode = false;
        this.render();
      },
      onPtzHome: () => this._cam && this._post("ptz_home", { camera_id: this._cam.camera_id }),
      onPtzZoomStep: (dir) =>
        this._cam && this._post("ptz_zoom", { camera_id: this._cam.camera_id, argument: dir, timed: true }),
      onHoldReturn: () => this._post("ptz_hold_toggle"),
      onCastToTv: () => this._post("cast_to_tv", { camera_id: this._cam && this._cam.camera_id }),
      onShowGrid: () => this._post("show_grid"),
      onPtzMoveStart: (dir) => this._sendPtzStart("ptz_move", dir),
      onPtzZoomStart: (dir) => this._sendPtzStart("ptz_zoom", dir),
      onPtzStop: () => {
        clearTimeout(this._ptzSafetyTimer);
        this._clearPtzHighlights();
        this._post("ptz_stop");
      },
    });

    this._ptzCrosshair = ctrls.ptzCrosshair;
    this._zoomGroupEl = ctrls.zoomGroup;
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

    this._streamCtrl = new FullscreenStreamController({
      videoEl: this._video,
      fallbackImgEl: this._fallbackImg,
      loadingEl: this._loadingEl,
      urlBuilder: (p) => this._callbacks.urlBuilder(p),
      sendWebRtcOffer: (s, sdp) => this._callbacks.sendWebRtcOffer(s, sdp),
      onStatus: (text) => {
        if (this._transportEl) this._transportEl.textContent = text;
      },
    });

    this._presetBarEl = el("div", { id: "preset-bar", class: "preset-bar hidden" });
    this._hintsEl = el("div", { class: "fs-hud-bottom", id: "fs-hints" });
    this._hudEl = el("div", { id: "fs-hud", class: "fs-hud" }, [
      ctrls.hudTop,
      this._presetBarEl,
      this._hintsEl,
    ]);

    this.listen(this._video, "resize", () => this._streamCtrl && this._streamCtrl.updateResolution());
    this.appendChild(
      el("div", { class: "video-stage" }, [this._video, this._fallbackImg, this._loadingEl])
    );
    this.appendChild(this._ptzCrosshair);
    this.appendChild(this._hudEl);
  }

  _post(action, extra = {}) {
    if (this._callbacks.onAction) return this._callbacks.onAction(action, extra);
    return Promise.resolve(null);
  }

  setState({ active, camera, roomState, isTvSession = true }) {
    this._ensureDom();
    this._isTvSession = Boolean(isTvSession);
    if (!active || !camera) {
      this._active = false;
      this._ptzMode = false;
      this._presetBarOpen = false;
      this._hudFocusMode = false;
      this._clearPtzHighlights();
      this.classList.add("hidden");
      this.teardown();
      return;
    }

    this._active = true;
    this._cam = camera;
    this._state = roomState || {};
    if (roomState && roomState.open_presets && camera.ptz && camera.ptz.presets && camera.ptz.presets.length) this._presetBarOpen = true;
    this.classList.remove("hidden");
    this.render();
  }

  render() {
    const cam = this._cam;
    if (!cam || !this._active) return;

    const quality = this._state.quality || cam.default_quality || "main";
    this._camNameEl.textContent = cam.name;
    this._qualityEl.textContent = quality === "main" ? "Высокое" : "Низкое";
    this._castTvBtnEl.classList.toggle("hidden", this._isTvSession);

    const isPtz = Boolean(cam.ptz && cam.ptz.is_ptz);
    const hasPresets = Boolean(cam.ptz && cam.ptz.presets && cam.ptz.presets.length > 0);
    const hasZoom = Boolean(isPtz && cam.ptz.has_zoom);
    if (!isPtz) this._ptzMode = false;
    this._ptzBtnEl.classList.toggle("hidden", !isPtz);
    this._ptzBtnEl.classList.toggle("active", isPtz && this._ptzMode);
    this._presetsBtnEl.classList.toggle("hidden", !hasPresets);
    this._presetsBtnEl.classList.toggle("active", hasPresets && this._presetBarOpen);
    this._zoomInHudBtn.classList.toggle("hidden", !hasZoom);
    this._zoomOutHudBtn.classList.toggle("hidden", !hasZoom);
    this._homeBtnEl.classList.toggle("hidden", !isPtz);
    this._ptzCrosshair.classList.toggle("hidden", !(isPtz && this._ptzMode));
    this._zoomGroupEl.classList.toggle("hidden", !(isPtz && this._ptzMode && hasZoom));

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

    this._hintsEl.textContent = this._ptzMode
      ? "Стрелки: Поворот · Ch+/Ch-: Зум · 1-9: Пресет · 0: Дом · OK/Back: Выйти из PTZ"
      : this._hudFocusMode
      ? "◀/▶: Панель (Качество/Пресеты/PTZ/Зум/Дом) · OK: Нажать · ▼/Back: Скрыть"
      : isPtz
      ? "◀/▶: Камеры · ▲: Панель и качество · ▼: Пресеты · OK: Режим PTZ · Back: Сетка"
      : "◀/▶: Камеры · ▲: Панель и качество · Back: Сетка";

    this._syncHudFocus();
    this._renderPresetBar(cam);
    this.wakeHud();
    this._streamCtrl.start(cam, quality);
  }

  _visibleHudButtons() {
    return (this._hudButtons || []).filter((btn) => btn && !btn.classList.contains("hidden"));
  }

  _syncHudFocus() {
    (this._hudButtons || []).forEach((btn) => btn && btn.classList.remove("focused"));
    if (!this._hudFocusMode) return;
    const vis = this._visibleHudButtons();
    if (!vis.length) {
      this._hudFocusMode = false;
      return;
    }
    if (this._hudFocusIdx >= vis.length) this._hudFocusIdx = vis.length - 1;
    if (this._hudFocusIdx < 0) this._hudFocusIdx = 0;
    vis[this._hudFocusIdx].classList.add("focused");
  }

  _clearPtzHighlights() {
    Object.values(this._ptzArrows || {}).forEach((node) => node && node.classList.remove("active"));
    Object.values(this._zoomButtons || {}).forEach((node) => node && node.classList.remove("active"));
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
    if (!this._ptzMode && !this._presetBarOpen && !this._hudFocusMode && this._active) {
      this._hudFadeTimer = this.addTimer(
        setTimeout(() => this._hudEl.classList.add("dimmed"), 4500)
      );
    }
  }

  teardown() {
    this.clearTimers();
    this._clearPtzHighlights();
    if (this._streamCtrl) this._streamCtrl.stop();
  }

  _sendPtzStart(action, dir) {
    clearTimeout(this._ptzSafetyTimer);
    this._clearPtzHighlights();
    if (action === "ptz_move" && this._ptzArrows[dir]) {
      this._ptzArrows[dir].classList.add("active");
    } else if (action === "ptz_zoom" && this._zoomButtons[dir]) {
      this._zoomButtons[dir].classList.add("active");
    }
    this._post(action, { argument: dir, timed: false });
    this._ptzSafetyTimer = this.addTimer(
      setTimeout(() => {
        this._clearPtzHighlights();
        this._post("ptz_stop");
      }, 1800)
    );
  }

  handleKey(k, action = "down", isRepeat = false) {
    if (!this._active) return false;
    if (action === "up") {
      if (
        this._ptzMode &&
        ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "ChannelUp", "ChannelDown", "+", "=", "-"].includes(k)
      ) {
        clearTimeout(this._ptzSafetyTimer);
        this._clearPtzHighlights();
        this._post("ptz_stop");
      }
      return true;
    }

    this.wakeHud();
    const cam = this._cam;
    if (this._presetBarOpen && cam && cam.ptz && cam.ptz.presets.length > 0) {
      const len = cam.ptz.presets.length;
      if (k === "ArrowLeft") this._focusedPresetIdx = (this._focusedPresetIdx - 1 + len) % len;
      else if (k === "ArrowRight") this._focusedPresetIdx = (this._focusedPresetIdx + 1) % len;
      else if (k === "Enter") {
        const p = cam.ptz.presets[this._focusedPresetIdx];
        if (p) this._post("ptz_preset", { camera_id: cam.camera_id, argument: p.id });
        return true;
      } else if (k === "Back" || k === "Escape" || k === "ArrowUp") {
        this._presetBarOpen = false;
      }
      this._renderPresetBar(cam);
      return true;
    }

    if (this._ptzMode && cam && cam.ptz && cam.ptz.is_ptz) {
      const moveMap = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" };
      if (moveMap[k] && !isRepeat) return this._sendPtzStart("ptz_move", moveMap[k]), true;
      if ((k === "ChannelUp" || k === "+" || k === "=") && !isRepeat) return this._sendPtzStart("ptz_zoom", "in"), true;
      if ((k === "ChannelDown" || k === "-") && !isRepeat) return this._sendPtzStart("ptz_zoom", "out"), true;
      if (k >= "1" && k <= "9") return this._post("ptz_preset", { camera_id: cam.camera_id, argument: k }), true;
      if (k === "0") return this._post("ptz_home", { camera_id: cam.camera_id }), true;
      if (k === "Menu" || k.toLowerCase() === "h") return this._post("ptz_hold_toggle", { camera_id: cam.camera_id }), true;
      if (k === "Enter" || k === "Back" || k === "Escape") {
        this._clearPtzHighlights();
        this._ptzMode = false;
        this.render();
      }
      return true;
    }

    if (this._hudFocusMode) {
      const vis = this._visibleHudButtons();
      if (!vis.length) {
        this._hudFocusMode = false;
        this._syncHudFocus();
        return true;
      }
      if (k === "ArrowLeft" || k === "ArrowRight") {
        const step = k === "ArrowRight" ? 1 : -1;
        this._hudFocusIdx = (this._hudFocusIdx + step + vis.length) % vis.length;
        this._syncHudFocus();
        return true;
      }
      if (k === "Enter") {
        const target = vis[this._hudFocusIdx];
        if (target) target.click();
        return true;
      }
      if (k === "ArrowDown" || k === "Back" || k === "Escape") {
        this._hudFocusMode = false;
        this._syncHudFocus();
        this.wakeHud();
        return true;
      }
      return true;
    }

    if (k === "ArrowLeft") this._post("prev");
    else if (k === "ArrowRight") this._post("next");
    else if (k === "ArrowUp") {
      this._hudFocusMode = true;
      const vis = this._visibleHudButtons();
      const qIdx = vis.indexOf(this._qualityEl);
      this._hudFocusIdx = qIdx >= 0 ? qIdx : 0;
      this.render();
    } else if (k === "ArrowDown") {
      if (cam && cam.ptz && cam.ptz.presets && cam.ptz.presets.length > 0) {
        this._presetBarOpen = !this._presetBarOpen;
        this._renderPresetBar(cam);
      } else {
        this._hudFocusMode = true;
        this._hudFocusIdx = 0;
        this.render();
      }
    } else if (k === "Enter" && cam && cam.ptz && cam.ptz.is_ptz) {
      this._ptzMode = true;
      this.render();
    } else if (k === "Back" || k === "Escape") {
      this._post("show_grid");
    }
    return true;
  }
}

defineElement("alice-camera-fullscreen", AliceCameraFullscreen);
