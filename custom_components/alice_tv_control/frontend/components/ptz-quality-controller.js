const PTZ_RESTORE_DEFAULT_MS = 500;
const PTZ_RESTORE_SETTLE_MS = 1800;
export const PTZ_TRANSIENT_ZOOM_MS = 4000;
export const PTZ_TRANSIENT_PRESET_MS = 6000;

/**
 * Manages controlled Adaptive Stream Profile transitions during PTZ activity,
 * user notifications on quality lowering/restoration, and live-edge resync triggers.
 */
export class PtzQualityController {
  constructor({ onNotify, onRequestRender, onJumpToLiveEdge }) {
    this._onNotify = onNotify;
    this._onRequestRender = onRequestRender;
    this._onJumpToLiveEdge = onJumpToLiveEdge;

    this._ptzSubActive = false;
    this._adaptiveSubActive = false;
    this._ptzRestoreTimer = null;
    this._ptzLiveJumpTimer = null;
    this._ptzMoveStartedAt = 0;
    this._lastPtzCommandAt = 0;
    this._lastCamId = null;
    this._pendingQualitySwapCb = null;
  }

  get ptzSubActive() {
    return this._ptzSubActive;
  }

  hasDistinctSub(cam) {
    return Boolean(
      cam && cam.sub_stream && cam.main_stream && cam.sub_stream !== cam.main_stream
    );
  }

  clearTimers() {
    clearTimeout(this._ptzRestoreTimer);
    clearTimeout(this._ptzLiveJumpTimer);
    this._ptzRestoreTimer = null;
    this._ptzLiveJumpTimer = null;
    this._pendingQualitySwapCb = null;
  }

  reset() {
    this.clearTimers();
    this._ptzSubActive = false;
    this._adaptiveSubActive = false;
    this._ptzMoveStartedAt = 0;
    this._lastPtzCommandAt = 0;
    this._lastCamId = null;
  }

  syncCamera(cam) {
    const cid = cam ? cam.camera_id : null;
    if (this._lastCamId !== cid) {
      this.reset();
      this._lastCamId = cid;
      return true;
    }
    return false;
  }

  onDesiredQuality(quality) {
    if (quality === "sub") {
      clearTimeout(this._ptzRestoreTimer);
      this._ptzRestoreTimer = null;
      this._pendingQualitySwapCb = null;
      this._ptzSubActive = false;
      this._adaptiveSubActive = false;
    }
  }

  consumeSwapCallback() {
    const cb = this._pendingQualitySwapCb;
    this._pendingQualitySwapCb = null;
    return cb;
  }

  handleProfileChange(info, activeCamId, desiredQuality, qualityBtnEl) {
    if (!info || !activeCamId || info.cameraId !== activeCamId) return;
    this._adaptiveSubActive = Boolean(info.reason === "adaptive" && info.profile === "sub");
    this.syncQualityBadge(qualityBtnEl, { sub_stream: info.profile === "sub" ? "sub" : null, main_stream: "main" }, desiredQuality, true);
    if (info.adaptiveEngaged) {
      this._onNotify("Поток временно переведён на sub для стабильности", 3400);
    } else if (info.recoveredFromAdaptive) {
      this._onNotify("Качество восстановлено (Высокое)", 2600);
    }
  }

  syncQualityBadge(qualityBtnEl, cam, desiredQuality, forceDistinct = false) {
    if (!qualityBtnEl) return;
    const distinctSub = forceDistinct || this.hasDistinctSub(cam);
    if (desiredQuality === "main" && this._ptzSubActive && distinctSub) {
      qualityBtnEl.textContent = "Высокое → PTZ";
      qualityBtnEl.classList.add("ptz-managed");
      qualityBtnEl.classList.remove("adaptive-managed");
    } else if (desiredQuality === "main" && this._adaptiveSubActive && distinctSub) {
      qualityBtnEl.textContent = "Высокое → Авто";
      qualityBtnEl.classList.add("adaptive-managed");
      qualityBtnEl.classList.remove("ptz-managed");
    } else {
      qualityBtnEl.textContent = desiredQuality === "main" ? "Высокое" : "Низкое";
      qualityBtnEl.classList.remove("ptz-managed", "adaptive-managed");
    }
  }

  enterPtzMode(cam, desiredQuality) {
    clearTimeout(this._ptzRestoreTimer);
    this._ptzRestoreTimer = null;
    this._pendingQualitySwapCb = null;
    if (desiredQuality === "main" && this.hasDistinctSub(cam) && !this._ptzSubActive) {
      this._ptzSubActive = true;
      this._adaptiveSubActive = false;
      this._onNotify(
        "Режим PTZ: качество временно понижено (720p), после выхода восстановится",
        4200
      );
    }
  }

  exitPtzMode(getContext) {
    if (!this._ptzSubActive) return;
    const recentlyMoved = Date.now() - this._lastPtzCommandAt < 3000;
    this.scheduleRestore(
      recentlyMoved ? PTZ_RESTORE_SETTLE_MS : PTZ_RESTORE_DEFAULT_MS,
      getContext
    );
  }

  scheduleRestore(delayMs, getContext) {
    clearTimeout(this._ptzRestoreTimer);
    const ctx = getContext();
    const targetCamId = ctx && ctx.cam ? ctx.cam.camera_id : null;
    if (!targetCamId) return;
    this._ptzRestoreTimer = setTimeout(() => {
      this._ptzRestoreTimer = null;
      const cur = getContext();
      if (
        !cur ||
        !cur.active ||
        !cur.cam ||
        cur.cam.camera_id !== targetCamId ||
        cur.ptzMode ||
        cur.desiredQuality !== "main" ||
        !this._ptzSubActive
      ) {
        return;
      }
      this._ptzSubActive = false;
      this._pendingQualitySwapCb = () => this._onNotify("Качество восстановлено (Высокое)", 2600);
      this._onRequestRender();
    }, delayMs);
  }

  scheduleLiveEdgeJump(delayMs, rapidMove) {
    clearTimeout(this._ptzLiveJumpTimer);
    this._ptzLiveJumpTimer = setTimeout(() => {
      this._ptzLiveJumpTimer = null;
      this._onJumpToLiveEdge({ rapidMove });
    }, delayMs);
  }

  engageTransientSub(cam, { ptzMode, desiredQuality, restoreDelayMs, getContext }) {
    if (!cam) return;
    this._lastPtzCommandAt = Date.now();
    if (!ptzMode && desiredQuality === "main" && this.hasDistinctSub(cam)) {
      if (!this._ptzSubActive) {
        this._ptzSubActive = true;
        this._adaptiveSubActive = false;
        this._onNotify("PTZ: временно понижено качество, после остановки восстановится", 3000);
        this._onRequestRender();
      }
      this.scheduleRestore(restoreDelayMs, getContext);
      return;
    }
    this.scheduleLiveEdgeJump(restoreDelayMs >= 5000 ? 1500 : 450, true);
  }

  onMotionStart() {
    clearTimeout(this._ptzLiveJumpTimer);
    this._ptzLiveJumpTimer = null;
    this._ptzMoveStartedAt = Date.now();
    this._lastPtzCommandAt = this._ptzMoveStartedAt;
  }

  onMotionEnd() {
    const moveDur = this._ptzMoveStartedAt ? Date.now() - this._ptzMoveStartedAt : 0;
    this._ptzMoveStartedAt = 0;
    this.scheduleLiveEdgeJump(350, moveDur >= 350);
  }

  onPresetCommand() {
    this._lastPtzCommandAt = Date.now();
    this.scheduleLiveEdgeJump(1500, true);
  }
}
