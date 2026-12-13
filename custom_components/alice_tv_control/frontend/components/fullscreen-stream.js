import {
  connectWebRtcStream,
  createPlaybackWatchdog,
  readInboundVideoFps,
  releaseVideoElement,
} from "../core/media.js";

/**
 * Fullscreen camera playback engine: WebRTC ICE-TCP -> fMP4 -> JPG fallback with watchdog & FPS telemetry.
 */
export class FullscreenStreamController {
  constructor({ videoEl, fallbackImgEl, loadingEl, urlBuilder, sendWebRtcOffer, onStatus }) {
    this._video = videoEl;
    this._fallbackImg = fallbackImgEl;
    this._loadingEl = loadingEl;
    this._urlBuilder = urlBuilder;
    this._sendOffer = sendWebRtcOffer;
    this._onStatus = onStatus;

    this._active = false;
    this._activeKey = "";
    this._transport = "WebRTC";
    this._fps = null;
    this._rtcHandle = null;
    this._watchdog = null;
    this._startTimer = null;
    this._mp4Timer = null;
    this._jpgTimer = null;
    this._statsTimer = null;
  }

  _emit() {
    const w = this._video.videoWidth;
    const h = this._video.videoHeight;
    const res = w > 0 && h > 0 && this._transport !== "JPG" ? ` · ${w}×${h}` : "";
    const fps =
      this._transport === "WebRTC" && Number.isFinite(this._fps)
        ? ` · ${Math.round(this._fps)} fps`
        : "";
    if (this._onStatus) {
      this._onStatus(`${this._transport}${res}${fps}`, this._transport);
    }
  }

  updateResolution() {
    this._emit();
  }

  _stopWatchdog() {
    if (!this._watchdog) return;
    this._watchdog.stop();
    this._watchdog = null;
  }

  _onFrameReady(mode, stallMs, onStall) {
    this._video.classList.remove("hidden");
    this._loadingEl.classList.add("hidden");
    this._emit();
    this._stopWatchdog();
    this._watchdog = createPlaybackWatchdog({
      videoEl: this._video,
      stallMs,
      liveDriftSec: 2.5,
      getMode: () => mode,
      onStall,
    });
    clearInterval(this._statsTimer);
    this._statsTimer = null;
    if (mode === "WebRTC" && this._rtcHandle) {
      this._statsTimer = setInterval(async () => {
        if (!this._active || !this._rtcHandle) return;
        const fps = await readInboundVideoFps(this._rtcHandle);
        if (fps !== null && this._active) {
          this._fps = fps;
          this._emit();
        }
      }, 2000);
    }
  }

  _startSnapshotFallback(cam) {
    if (!this._active) return;
    clearInterval(this._statsTimer);
    this._statsTimer = null;
    this._fps = null;
    this._transport = "JPG";
    this._emit();
    this._loadingEl.classList.add("hidden");
    this._video.classList.add("hidden");
    this._fallbackImg.classList.remove("hidden");
    const tick = () => {
      if (!this._active) return;
      this._fallbackImg.src = this._urlBuilder(
        `/api/alice_tv_control/cameras/snapshot/${encodeURIComponent(cam.camera_id)}?h=720&t=${Date.now()}`
      );
    };
    tick();
    clearInterval(this._jpgTimer);
    this._jpgTimer = setInterval(tick, 700);
  }

  _startMp4Fallback(cam, streamName) {
    if (!this._active) return;
    this._stopWatchdog();
    clearInterval(this._statsTimer);
    this._statsTimer = null;
    this._fps = null;
    if (this._rtcHandle) {
      this._rtcHandle.close();
      this._rtcHandle = null;
    }
    this._transport = "MP4";
    this._emit();
    this._video.classList.add("hidden");
    this._video.srcObject = null;
    this._video.src = this._urlBuilder(
      `/api/alice_tv_control/cameras/stream/${encodeURIComponent(streamName)}.mp4`
    );
    this._video.onloadeddata = () => {
      clearTimeout(this._mp4Timer);
      this._onFrameReady("MP4", 6500, () => this._startSnapshotFallback(cam));
    };
    this._video.onerror = () => {
      clearTimeout(this._mp4Timer);
      this._startSnapshotFallback(cam);
    };
    this._video.play().catch(() => {});
    clearTimeout(this._mp4Timer);
    this._mp4Timer = setTimeout(() => {
      if (this._video.videoWidth === 0) this._startSnapshotFallback(cam);
    }, 5500);
  }

  start(cam, quality) {
    const streamName = quality === "main" ? cam.main_stream : cam.sub_stream;
    const key = `${cam.camera_id}:${streamName}`;
    if (this._active && this._activeKey === key) return;

    this.stop();
    this._active = true;
    this._activeKey = key;
    this._transport = "WebRTC";
    this._fps = null;
    this._emit();
    this._loadingEl.classList.remove("hidden");

    this._startTimer = setTimeout(() => {
      if (!this._active || this._activeKey !== key) return;
      this._rtcHandle = connectWebRtcStream({
        streamName,
        videoEl: this._video,
        urlBuilder: this._urlBuilder,
        sendOffer: this._sendOffer,
        timeoutMs: 5000,
        isStale: () => !this._active || this._activeKey !== key,
        onReady: () =>
          this._onFrameReady("WebRTC", 3200, () => this._startMp4Fallback(cam, streamName)),
        onFallback: () => {
          this._rtcHandle = null;
          this._startMp4Fallback(cam, streamName);
        },
      });
    }, 220);
  }

  stop() {
    this._active = false;
    this._activeKey = "";
    this._fps = null;
    clearTimeout(this._startTimer);
    clearTimeout(this._mp4Timer);
    clearInterval(this._jpgTimer);
    clearInterval(this._statsTimer);
    this._startTimer = null;
    this._mp4Timer = null;
    this._jpgTimer = null;
    this._statsTimer = null;
    this._stopWatchdog();
    if (this._rtcHandle) {
      this._rtcHandle.close();
      this._rtcHandle = null;
    }
    releaseVideoElement(this._video);
    this._video.classList.add("hidden");
    this._fallbackImg.classList.add("hidden");
    this._loadingEl.classList.add("hidden");
  }
}
