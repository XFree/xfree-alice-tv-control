import { HeroPreviewController } from "../core/hero-transition.js";
import { createPlaybackWatchdog, readInboundVideoMetrics, releaseVideoElement, snapVideoToLiveEdge } from "../core/media.js";
import { computeRecoveryTarget, createTransportHandle, resolveStreamTarget, shouldResyncLiveEdge, startWebRtcSlot } from "./fullscreen-transports.js";

const MAIN_WEBRTC_STALL_MS = 5200;
const SUB_WEBRTC_STALL_MS = 4200;
const ADAPTIVE_UPGRADE_DELAY_MS = 20000;
const TRANSPORT_RECOVERY_DELAY_MS = 25000;
const LIVE_EDGE_RESYNC_COOLDOWN_MS = 2500;

/**
 * Fullscreen camera playback engine: controlled Adaptive Stream Profile
 * (main <-> sub via seamless dual-video hot-swap), live-edge PTZ resync,
 * and last-resort transport continuity (WebRTC -> MP4 -> JPG with recovery).
 */
export class FullscreenStreamController {
  constructor({ videoEl, stagingVideoEl = null, stageEl = null, fallbackImgEl, loadingEl, urlBuilder, sendWebRtcOffer, onStatus, onProfileChange, preferMp4 = false, isExternal = false }) {
    Object.assign(this, {
      _activeVideo: videoEl, _stagingVideo: stagingVideoEl, _fallbackImg: fallbackImgEl, _loadingEl: loadingEl,
      _heroCtrl: new HeroPreviewController(stageEl, loadingEl),
      _urlBuilder: urlBuilder, _sendOffer: sendWebRtcOffer, _onStatus: onStatus, _onProfileChange: onProfileChange,
      _preferMp4: Boolean(preferMp4), _isExternal: Boolean(isExternal), _active: false, _cam: null, _activeKey: "", _activeStreamName: "", _desiredQuality: "main",
      _activeProfile: "main", _profileReason: "normal", _transport: "WebRTC", _fps: null, _hasVisibleFrame: false,
      _activeRtcHandle: null, _stagingRtcHandle: null, _transportHandle: null, _watchdog: null,
      _startTimer: null, _statsTimer: null, _recoveryTimer: null, _lastMetrics: null,
      _lastResyncAt: 0, _swapGeneration: 0, _pendingTargetKey: "", _lastEmittedProfileKey: "",
    });
  }

  setHeroPreview(hero) {
    if (hero) this._heroCtrl.mount(hero);
  }

  _hasDistinctSub(cam) {
    return Boolean(cam && cam.sub_stream && cam.main_stream && cam.sub_stream !== cam.main_stream);
  }

  _emit() {
    const v = this._activeVideo;
    const w = v ? v.videoWidth : 0;
    const h = v ? v.videoHeight : 0;
    const res = w > 0 && h > 0 && this._transport !== "JPG" ? ` · ${w}×${h}` : "";
    const fps = this._transport === "WebRTC" && Number.isFinite(this._fps) ? ` · ${Math.round(this._fps)} fps` : "";
    if (this._onStatus) this._onStatus(`${this._transport}${res}${fps}`, this._transport);
  }

  _notifyProfileChange(extra = {}) {
    const key = `${this._cam ? this._cam.camera_id : ""}:${this._activeProfile}:${this._profileReason}:${this._desiredQuality}:${this._transport}`;
    if (key === this._lastEmittedProfileKey && !extra.force) return;
    this._lastEmittedProfileKey = key;
    if (this._onProfileChange) {
      this._onProfileChange({
        cameraId: this._cam ? this._cam.camera_id : null,
        profile: this._activeProfile,
        reason: this._profileReason,
        desiredQuality: this._desiredQuality,
        transport: this._transport,
        ...extra,
      });
    }
  }

  updateResolution() {
    this._emit();
  }

  _clearAuxTimers() {
    clearTimeout(this._recoveryTimer);
    clearInterval(this._statsTimer);
    this._recoveryTimer = null;
    this._statsTimer = null;
    if (this._watchdog) {
      this._watchdog.stop();
      this._watchdog = null;
    }
    if (this._transportHandle) {
      this._transportHandle.stop();
      this._transportHandle = null;
    }
  }

  _closeActiveRtc() {
    if (this._activeRtcHandle) {
      this._activeRtcHandle.close();
      this._activeRtcHandle = null;
    }
  }

  _abortStaging() {
    this._pendingTargetKey = "";
    if (this._stagingRtcHandle) {
      this._stagingRtcHandle.close();
      this._stagingRtcHandle = null;
    }
    if (this._stagingVideo) {
      this._stagingVideo.classList.remove("stream-active");
      this._stagingVideo.classList.add("stream-staging");
      releaseVideoElement(this._stagingVideo);
    }
  }

  _startStatsPolling() {
    clearInterval(this._statsTimer);
    this._statsTimer = null;
    if (this._transport !== "WebRTC" || !this._activeRtcHandle) return;
    this._statsTimer = setInterval(async () => {
      if (!this._active || !this._activeRtcHandle) return;
      const metrics = await readInboundVideoMetrics(this._activeRtcHandle);
      if (metrics && this._active) {
        this._lastMetrics = metrics;
        if (metrics.fps !== null) {
          this._fps = metrics.fps;
          this._emit();
        }
      }
    }, 2000);
  }

  _onFrameReady(mode, stallMs, onStall) {
    this._hasVisibleFrame = true;
    this._fallbackImg.classList.add("hidden");
    if (this._activeVideo) {
      this._activeVideo.classList.remove("hidden", "stream-staging");
      this._activeVideo.classList.add("stream-active");
    }
    if (this._stagingVideo) {
      this._stagingVideo.classList.remove("stream-active");
      this._stagingVideo.classList.add("stream-staging");
    }
    this._loadingEl.classList.add("hidden");
    this._heroCtrl.dismissSmooth();
    this._emit();
    if (this._watchdog) this._watchdog.stop();
    this._watchdog = createPlaybackWatchdog({ videoEl: this._activeVideo, stallMs, liveDriftSec: 0.5, getMode: () => mode, onStall });
    this._startStatsPolling();
  }

  _scheduleAdaptiveUpgrade() {
    clearTimeout(this._recoveryTimer);
    this._recoveryTimer = null;
    const cam = this._cam;
    if (!this._active || !cam || this._desiredQuality !== "main" || this._profileReason !== "adaptive" || !this._hasDistinctSub(cam)) return;
    const gen = this._swapGeneration;
    this._recoveryTimer = setTimeout(() => {
      this._recoveryTimer = null;
      if (this._active && gen === this._swapGeneration && this._desiredQuality === "main" && this._profileReason === "adaptive") {
        this._startHotSwap(cam, { profile: "main", streamName: cam.main_stream, reason: "normal", isUpgradeProbe: true });
      }
    }, ADAPTIVE_UPGRADE_DELAY_MS);
  }

  _scheduleTransportRecovery() {
    clearTimeout(this._recoveryTimer);
    this._recoveryTimer = null;
    const cam = this._cam;
    if (!this._active || !cam || this._preferMp4) return;
    const gen = this._swapGeneration;
    this._recoveryTimer = setTimeout(() => {
      this._recoveryTimer = null;
      if (!this._active || gen !== this._swapGeneration || this._transport === "WebRTC") return;
      const t = computeRecoveryTarget(cam, this._desiredQuality, this._profileReason, this._hasDistinctSub(cam));
      if (this._stagingVideo) this._startHotSwap(cam, { ...t, isUpgradeProbe: true });
      else this._connectDirectWebRtc(cam, t.profile, t.streamName, t.reason);
    }, TRANSPORT_RECOVERY_DELAY_MS);
  }

  _handleWebRtcFailure(cam, failedProfile, failedStreamName, reason) {
    if (!this._active || !this._cam || this._cam.camera_id !== cam.camera_id) return;
    if (failedProfile === "main" && this._hasDistinctSub(cam)) {
      const nextReason = reason === "ptz" ? "ptz" : "adaptive";
      this._profileReason = nextReason;
      this._activeProfile = "sub";
      this._activeStreamName = cam.sub_stream;
      this._activeKey = `${cam.camera_id}:${cam.sub_stream}`;
      this._notifyProfileChange({ adaptiveEngaged: nextReason === "adaptive" });
      if (this._hasVisibleFrame && this._stagingVideo) this._startHotSwap(cam, { profile: "sub", streamName: cam.sub_stream, reason: nextReason });
      else this._connectDirectWebRtc(cam, "sub", cam.sub_stream, nextReason);
      if (nextReason === "adaptive") this._scheduleAdaptiveUpgrade();
      return;
    }

    const fallbackStream = this._hasDistinctSub(cam) ? cam.sub_stream : failedStreamName || cam.main_stream;
    this._activeProfile = this._hasDistinctSub(cam) && fallbackStream === cam.sub_stream ? "sub" : failedProfile;
    this._activeStreamName = fallbackStream;
    this._activeKey = `${cam.camera_id}:${fallbackStream}`;
    if (this._activeProfile === "sub" && this._desiredQuality === "main" && reason !== "ptz") this._profileReason = "adaptive";
    this._activateTransport("MP4", cam, fallbackStream);
  }

  _activateTransport(kind, cam, streamName = null) {
    if (!this._active) return;
    this._clearAuxTimers();
    this._abortStaging();
    this._fps = null;
    this._lastMetrics = null;
    this._closeActiveRtc();
    this._transport = kind;
    if (kind === "JPG") { this._hasVisibleFrame = false; this._heroCtrl.clear(); }
    this._emit();
    this._notifyProfileChange();
    const gen = this._swapGeneration;
    this._transportHandle = createTransportHandle(kind, {
      videoEl: this._activeVideo,
      fallbackImgEl: this._fallbackImg,
      loadingEl: this._loadingEl,
      urlBuilder: this._urlBuilder,
      cam,
      streamName,
      isStale: () => !this._active || gen !== this._swapGeneration,
      onMp4Ready: () => { this._hasVisibleFrame = true; this._heroCtrl.dismissSmooth(); this._emit(); },
      onMp4Failure: () => this._activateTransport("JPG", cam),
    });
    this._scheduleTransportRecovery();
  }

  _connectDirectWebRtc(cam, profile, streamName, reason) {
    if (!this._active) return;
    const gen = ++this._swapGeneration;
    const key = `${cam.camera_id}:${streamName}`;
    Object.assign(this, { _activeKey: key, _activeStreamName: streamName, _activeProfile: profile, _profileReason: reason, _transport: "WebRTC", _fps: null, _lastMetrics: null, _hasVisibleFrame: false });
    this._clearAuxTimers();
    this._abortStaging();
    this._closeActiveRtc();
    this._fallbackImg.classList.add("hidden");
    if (this._activeVideo) {
      this._activeVideo.classList.remove("stream-staging");
      this._activeVideo.classList.add("stream-active", "hidden");
    }
    this._loadingEl.classList.remove("hidden");
    this._emit();
    this._notifyProfileChange();

    const stallMs = profile === "main" ? MAIN_WEBRTC_STALL_MS : SUB_WEBRTC_STALL_MS;
    const isStale = () => !this._active || gen !== this._swapGeneration || this._activeKey !== key;
    this._activeRtcHandle = startWebRtcSlot({
      streamName, videoEl: this._activeVideo, urlBuilder: this._urlBuilder, sendOffer: this._sendOffer, profile, isExternal: this._isExternal, isStale,
      onReady: () => {
        if (isStale()) return;
        this._onFrameReady("WebRTC", stallMs, () => this._handleWebRtcFailure(cam, profile, streamName, this._profileReason));
        if (this._profileReason === "adaptive") this._scheduleAdaptiveUpgrade();
      },
      onFallback: () => {
        if (isStale()) return;
        this._activeRtcHandle = null;
        this._handleWebRtcFailure(cam, profile, streamName, reason);
      },
    });
  }

  _startHotSwap(cam, { profile, streamName, reason, onSwapped = null, isUpgradeProbe = false }) {
    if (!this._active || !this._stagingVideo) return;
    const targetKey = `${cam.camera_id}:${streamName}`;
    if (this._pendingTargetKey === targetKey && this._stagingRtcHandle) return;
    this._abortStaging();
    const gen = ++this._swapGeneration;
    this._pendingTargetKey = targetKey;
    const stagingEl = this._stagingVideo;
    stagingEl.classList.remove("hidden", "stream-active");
    stagingEl.classList.add("stream-staging");

    const stallMs = profile === "main" ? MAIN_WEBRTC_STALL_MS : SUB_WEBRTC_STALL_MS;
    const isStale = () => !this._active || gen !== this._swapGeneration || this._pendingTargetKey !== targetKey;
    this._stagingRtcHandle = startWebRtcSlot({
      streamName, videoEl: stagingEl, urlBuilder: this._urlBuilder, sendOffer: this._sendOffer, profile, isExternal: this._isExternal, isStale,
      onReady: () => {
        if (isStale()) return;
        const oldVideo = this._activeVideo;
        const oldRtc = this._activeRtcHandle;
        const nextRtc = this._stagingRtcHandle;
        const wasAdaptiveSub = this._profileReason === "adaptive" && this._activeProfile === "sub";
        this._stagingRtcHandle = null;
        this._pendingTargetKey = "";
        this._activeVideo = stagingEl;
        this._stagingVideo = oldVideo;
        stagingEl.classList.remove("hidden", "stream-staging");
        stagingEl.classList.add("stream-active");
        if (oldVideo) {
          oldVideo.classList.remove("stream-active");
          oldVideo.classList.add("stream-staging");
        }
        if (oldRtc) oldRtc.close();
        if (oldVideo) releaseVideoElement(oldVideo);
        if (this._transportHandle) { this._transportHandle.stop(); this._transportHandle = null; }

        Object.assign(this, { _activeRtcHandle: nextRtc, _activeKey: targetKey, _activeStreamName: streamName, _activeProfile: profile, _profileReason: reason, _transport: "WebRTC", _fps: null, _lastMetrics: null });
        this._onFrameReady("WebRTC", stallMs, () => this._handleWebRtcFailure(cam, profile, streamName, this._profileReason));
        if (this._profileReason === "adaptive") this._scheduleAdaptiveUpgrade();
        else { clearTimeout(this._recoveryTimer); this._recoveryTimer = null; }
        this._notifyProfileChange({ recoveredFromAdaptive: wasAdaptiveSub && profile === "main" && reason === "normal" });
        if (typeof onSwapped === "function") onSwapped();
      },
      onFallback: () => {
        if (isStale()) return;
        this._stagingRtcHandle = null;
        this._pendingTargetKey = "";
        releaseVideoElement(stagingEl);
        if (isUpgradeProbe) {
          if (this._transport === "WebRTC" && this._profileReason === "adaptive") this._scheduleAdaptiveUpgrade();
          else this._scheduleTransportRecovery();
          return;
        }
        this._handleWebRtcFailure(cam, profile, streamName, reason);
      },
    });
  }

  syncTarget(cam, { desiredQuality = "main", requestedProfile = null, reason = "normal", onSwapped = null } = {}) {
    if (!cam) return;
    const isSameCam = this._active && this._cam && this._cam.camera_id === cam.camera_id;
    const resolved = resolveStreamTarget(cam, desiredQuality, requestedProfile, reason);
    const key = `${cam.camera_id}:${resolved.streamName}`;

    if (isSameCam && this._activeKey === key && (this._transport === "WebRTC" || (this._preferMp4 && this._transport === "MP4")) && (!this._pendingTargetKey || this._pendingTargetKey === key)) {
      const prevReason = this._profileReason;
      this._desiredQuality = resolved.desiredQuality;
      this._profileReason = resolved.reason;
      if (this._profileReason !== "adaptive") { clearTimeout(this._recoveryTimer); this._recoveryTimer = null; }
      else if (prevReason !== "adaptive" && !this._preferMp4) this._scheduleAdaptiveUpgrade();
      this._emit();
      return this._notifyProfileChange();
    }
    if (isSameCam && this._activeKey === key && this._transport !== "WebRTC" && resolved.profile === "sub") {
      this._desiredQuality = resolved.desiredQuality;
      this._profileReason = resolved.reason;
      this._emit();
      return this._notifyProfileChange();
    }
    if (this._preferMp4) {
      if (!isSameCam) this.stop({ preserveHeroFor: cam.camera_id });
      Object.assign(this, { _active: true, _cam: cam, _activeKey: key, _activeStreamName: resolved.streamName, _desiredQuality: resolved.desiredQuality, _activeProfile: resolved.profile, _profileReason: resolved.reason });
      this._activateTransport("MP4", cam, resolved.streamName);
      if (typeof onSwapped === "function") onSwapped();
      return;
    }
    if (isSameCam && this._hasVisibleFrame && this._stagingVideo) {
      this._cam = cam;
      this._desiredQuality = resolved.desiredQuality;
      return this._startHotSwap(cam, { profile: resolved.profile, streamName: resolved.streamName, reason: resolved.reason, onSwapped });
    }

    this.stop({ preserveHeroFor: cam.camera_id });
    Object.assign(this, { _active: true, _cam: cam, _activeKey: key, _activeStreamName: resolved.streamName, _desiredQuality: resolved.desiredQuality, _activeProfile: resolved.profile, _profileReason: resolved.reason, _transport: "WebRTC", _fps: null });
    this._emit();
    this._notifyProfileChange();
    this._loadingEl.classList.remove("hidden");

    const gen = ++this._swapGeneration;
    this._startTimer = setTimeout(() => {
      if (!this._active || gen !== this._swapGeneration || this._activeKey !== key) return;
      this._connectDirectWebRtc(cam, resolved.profile, resolved.streamName, resolved.reason);
    }, 20);
  }

  start(cam, quality = "main") {
    this.syncTarget(cam, { desiredQuality: quality, reason: "normal" });
  }

  async jumpToLiveEdge({ rapidMove = false } = {}) {
    if (!this._active) return false;
    if (!this._isExternal && this._activeRtcHandle && typeof this._activeRtcHandle.setLowLatency === "function") this._activeRtcHandle.setLowLatency(0);
    const snapped = snapVideoToLiveEdge(this._activeVideo, 0.2);
    if (this._transport !== "WebRTC" || !this._activeRtcHandle || !this._cam) return snapped;

    const gen = this._swapGeneration;
    const metrics = await readInboundVideoMetrics(this._activeRtcHandle);
    if (!this._active || gen !== this._swapGeneration || !metrics) return snapped;
    const prev = this._lastMetrics;
    this._lastMetrics = metrics;
    if (shouldResyncLiveEdge(metrics, prev, rapidMove, this._lastResyncAt, LIVE_EDGE_RESYNC_COOLDOWN_MS) && this._stagingVideo && this._hasVisibleFrame) {
      this._lastResyncAt = Date.now();
      this._startHotSwap(this._cam, { profile: this._activeProfile, streamName: this._activeStreamName, reason: this._profileReason });
      return true;
    }
    return snapped;
  }

  stop({ preserveHeroFor = null } = {}) {
    this._active = false;
    this._swapGeneration += 1;
    if (!preserveHeroFor || !this._heroCtrl.matchesCamera(preserveHeroFor)) this._heroCtrl.clear();
    Object.assign(this, { _cam: null, _activeKey: "", _activeStreamName: "", _activeProfile: "main", _profileReason: "normal", _fps: null, _hasVisibleFrame: false, _lastMetrics: null, _lastEmittedProfileKey: "" });
    clearTimeout(this._startTimer);
    this._startTimer = null;
    this._clearAuxTimers();
    this._abortStaging();
    this._closeActiveRtc();
    if (this._activeVideo) {
      releaseVideoElement(this._activeVideo);
      this._activeVideo.classList.add("hidden");
      this._activeVideo.classList.remove("stream-active");
    }
    if (this._stagingVideo) this._stagingVideo.classList.add("stream-staging");
    this._fallbackImg.classList.add("hidden");
    this._loadingEl.classList.add("hidden");
  }
}
