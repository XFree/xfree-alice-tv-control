import { connectWebRtcStream, createPlaybackWatchdog, releaseVideoElement } from "../core/media.js";

export function startWebRtcSlot({ streamName, videoEl, urlBuilder, sendOffer, profile, isExternal = false, isStale, onReady, onFallback }) {
  return connectWebRtcStream({
    streamName,
    videoEl,
    urlBuilder,
    sendOffer,
    timeoutMs: profile === "main" ? 8000 : 7000,
    isExternal,
    isStale,
    onReady,
    onFallback,
  });
}

export function resolveStreamTarget(cam, desiredQuality, requestedProfile, reason) {
  const dq = desiredQuality === "sub" ? "sub" : "main";
  const distinctSub = Boolean(cam && cam.sub_stream && cam.main_stream && cam.sub_stream !== cam.main_stream);
  let profile = dq;
  let effectiveReason = reason || "normal";
  if (distinctSub && requestedProfile === "sub") {
    profile = "sub";
  } else if (dq === "sub") {
    profile = "sub";
    effectiveReason = "normal";
  } else {
    profile = "main";
    if (effectiveReason === "ptz") effectiveReason = "normal";
  }
  const streamName = profile === "sub" ? cam.sub_stream || cam.main_stream : cam.main_stream;
  return { desiredQuality: dq, profile, reason: effectiveReason, streamName, distinctSub };
}

export function computeRecoveryTarget(cam, desiredQuality, profileReason, distinctSub) {
  const profile =
    profileReason === "ptz" || desiredQuality === "sub"
      ? "sub"
      : distinctSub && profileReason === "adaptive"
      ? "sub"
      : desiredQuality;
  const streamName = profile === "sub" ? cam.sub_stream || cam.main_stream : cam.main_stream;
  const reason =
    profile === "sub" && desiredQuality === "main"
      ? profileReason === "ptz"
        ? "ptz"
        : "adaptive"
      : "normal";
  return { profile, streamName, reason };
}

export function shouldResyncLiveEdge(metrics, prev, rapidMove, lastResyncAt, cooldownMs = 2500) {
  if (!metrics) return false;
  let avgJitterDelaySec = 0;
  let deltaDropped = 0;
  if (prev) {
    const dDelay =
      metrics.jitterBufferDelay !== null && prev.jitterBufferDelay !== null
        ? metrics.jitterBufferDelay - prev.jitterBufferDelay
        : 0;
    const dEmitted =
      metrics.jitterBufferEmittedCount !== null && prev.jitterBufferEmittedCount !== null
        ? metrics.jitterBufferEmittedCount - prev.jitterBufferEmittedCount
        : 0;
    if (dEmitted > 0 && dDelay > 0) avgJitterDelaySec = dDelay / dEmitted;
    deltaDropped = Math.max(0, (metrics.framesDropped || 0) - (prev.framesDropped || 0));
  }
  return (avgJitterDelaySec > 0.45 || (rapidMove && deltaDropped >= 3)) && Date.now() - lastResyncAt >= cooldownMs;
}

/**
 * Last-resort HTTP fMP4 stream transport (when WebRTC is unavailable or stalled).
 */
export function startMp4StreamTransport({ videoEl, fallbackImgEl, loadingEl, urlBuilder, streamName, isStale, onReady, onFailure }) {
  if (!videoEl || !streamName) {
    if (onFailure) onFailure();
    return { stop() {} };
  }
  let stopped = false;
  let connectTimer = null;
  let watchdog = null;
  const stop = () => {
    if (stopped) return;
    stopped = true;
    clearTimeout(connectTimer);
    connectTimer = null;
    if (watchdog) watchdog.stop();
    watchdog = null;
    videoEl.onloadeddata = null;
    videoEl.onerror = null;
  };
  const fail = () => {
    if (stopped || (typeof isStale === "function" && isStale())) return;
    stop();
    if (onFailure) onFailure();
  };
  if (fallbackImgEl) fallbackImgEl.classList.add("hidden");
  videoEl.classList.add("hidden");
  videoEl.srcObject = null;
  videoEl.src = urlBuilder(`/api/alice_tv_control/cameras/stream/${encodeURIComponent(streamName)}.mp4`);
  videoEl.onloadeddata = () => {
    if (stopped || (typeof isStale === "function" && isStale())) return;
    clearTimeout(connectTimer);
    connectTimer = null;
    videoEl.classList.remove("hidden", "stream-staging");
    videoEl.classList.add("stream-active");
    if (loadingEl) loadingEl.classList.add("hidden");
    watchdog = createPlaybackWatchdog({ videoEl, stallMs: 8500, liveDriftSec: 3.5, getMode: () => "MP4", onStall: fail });
    if (onReady) onReady();
  };
  videoEl.onerror = fail;
  videoEl.play().catch(() => {});
  connectTimer = setTimeout(() => {
    if (!stopped && videoEl.videoWidth === 0) fail();
  }, 9000);
  return { stop };
}

/**
 * Last-resort JPEG snapshot polling transport (when both WebRTC and MP4 fail).
 */
export function startSnapshotStreamTransport({ videoEl, fallbackImgEl, loadingEl, urlBuilder, cameraId, isStale, intervalMs = 700 }) {
  if (videoEl) {
    releaseVideoElement(videoEl);
    videoEl.classList.add("hidden");
    videoEl.classList.remove("stream-active");
  }
  if (loadingEl) loadingEl.classList.add("hidden");
  if (fallbackImgEl) fallbackImgEl.classList.remove("hidden");
  const tick = () => {
    if ((typeof isStale === "function" && isStale()) || !fallbackImgEl) return;
    fallbackImgEl.src = urlBuilder(`/api/alice_tv_control/cameras/snapshot/${encodeURIComponent(cameraId)}?h=720&t=${Date.now()}`);
  };
  tick();
  const timer = setInterval(tick, intervalMs);
  return {
    stop() {
      clearInterval(timer);
      if (fallbackImgEl) fallbackImgEl.classList.add("hidden");
    },
  };
}

export function createTransportHandle(kind, { videoEl, fallbackImgEl, loadingEl, urlBuilder, cam, streamName, isStale, onMp4Ready, onMp4Failure }) {
  if (kind === "MP4") {
    return startMp4StreamTransport({ videoEl, fallbackImgEl, loadingEl, urlBuilder, streamName, isStale, onReady: onMp4Ready, onFailure: onMp4Failure });
  }
  return startSnapshotStreamTransport({ videoEl, fallbackImgEl, loadingEl, urlBuilder, cameraId: cam.camera_id, isStale });
}
