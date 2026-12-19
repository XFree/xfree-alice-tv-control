/**
 * Shared WebRTC SDP/ICE stream connector and WebSocket binary JPEG frame renderer.
 */

export function releaseVideoElement(videoEl) {
  if (!videoEl) return;
  videoEl.onloadeddata = null;
  videoEl.onerror = null;
  const curStream = videoEl.srcObject;
  if (curStream && typeof curStream.getTracks === "function") {
    curStream.getTracks().forEach((t) => {
      try {
        t.stop();
      } catch (_) {}
    });
  }
  try {
    videoEl.pause();
  } catch (_) {}
  videoEl.srcObject = null;
  videoEl.removeAttribute("src");
  try {
    videoEl.load();
  } catch (_) {}
}

export function applyLowLatencyHints(pc, hintSec = 0) {
  if (!pc || typeof pc.getReceivers !== "function") return;
  try {
    const targetMs = Math.max(0, Math.round(Number(hintSec || 0) * 1000));
    for (const r of pc.getReceivers()) {
      if (r && r.track && r.track.kind === "video") {
        try {
          if ("playoutDelayHint" in r) r.playoutDelayHint = hintSec;
        } catch (_) {}
        try {
          if ("jitterBufferTarget" in r) r.jitterBufferTarget = targetMs;
        } catch (_) {}
      }
    }
  } catch (_) {}
}

export function snapVideoToLiveEdge(videoEl, maxDriftSec = 0.25) {
  if (!videoEl || !videoEl.buffered || videoEl.buffered.length === 0) return false;
  try {
    const end = videoEl.buffered.end(videoEl.buffered.length - 1);
    if (Number.isFinite(end) && end - videoEl.currentTime > maxDriftSec) {
      videoEl.currentTime = Math.max(0, end - 0.08);
      return true;
    }
  } catch (_) {}
  return false;
}

export async function readInboundVideoMetrics(rtcHandle) {
  if (!rtcHandle || typeof rtcHandle.getStats !== "function") return null;
  try {
    const stats = await rtcHandle.getStats();
    if (!stats) return null;
    for (const report of stats.values()) {
      if (report.type === "inbound-rtp" && report.kind === "video") {
        return {
          fps: Number.isFinite(report.framesPerSecond) ? report.framesPerSecond : null,
          jitterBufferDelay: Number.isFinite(report.jitterBufferDelay)
            ? report.jitterBufferDelay
            : null,
          jitterBufferEmittedCount: Number.isFinite(report.jitterBufferEmittedCount)
            ? report.jitterBufferEmittedCount
            : null,
          framesDropped: Number.isFinite(report.framesDropped) ? report.framesDropped : 0,
          framesDecoded: Number.isFinite(report.framesDecoded) ? report.framesDecoded : 0,
        };
      }
    }
  } catch (_) {}
  return null;
}

export async function readInboundVideoFps(rtcHandle) {
  const m = await readInboundVideoMetrics(rtcHandle);
  return m ? m.fps : null;
}

const EXTERNAL_ICE_SERVERS = [{ urls: ["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302"] }];

export function connectWebRtcStream({ streamName, videoEl, urlBuilder, sendOffer, timeoutMs = 5200, isExternal = false, onReady, onFallback, isStale }) {
  if (!window.RTCPeerConnection || !videoEl || !streamName) {
    if (onFallback) onFallback();
    return { close() {}, getStats: () => Promise.resolve(null), setLowLatency() {} };
  }
  // На внешнем Wi-Fi/WAN подключаем STUN и не зажимаем jitterBuffer в 0, чтобы убрать фризы
  const pc = new RTCPeerConnection({ iceServers: isExternal ? EXTERNAL_ICE_SERVERS : [] });
  let closed = false;
  let settled = false;
  let watchdog = null;
  let disconnectTimer = null;

  const stale = () => closed || (typeof isStale === "function" && isStale());

  const clearDisconnectTimer = () => {
    if (disconnectTimer !== null) {
      clearTimeout(disconnectTimer);
      disconnectTimer = null;
    }
  };

  const close = () => {
    if (closed) return;
    closed = true;
    if (watchdog !== null) {
      clearTimeout(watchdog);
      watchdog = null;
    }
    clearDisconnectTimer();
    try {
      pc.ontrack = null;
      pc.onconnectionstatechange = null;
      pc.onicegatheringstatechange = null;
      pc.close();
    } catch (_) {}
    releaseVideoElement(videoEl);
  };

  const fail = () => {
    if (settled || closed) return;
    settled = true;
    close();
    if (onFallback && !(typeof isStale === "function" && isStale())) {
      onFallback();
    }
  };

  watchdog = setTimeout(() => {
    if (!settled && !stale() && videoEl.videoWidth === 0) {
      fail();
    }
  }, timeoutMs);

  pc.addTransceiver("video", { direction: "recvonly" });
  pc.ontrack = (ev) => {
    if (stale()) return;
    if (!isExternal) applyLowLatencyHints(pc, 0);
    const stream = ev.streams && ev.streams[0] ? ev.streams[0] : new MediaStream([ev.track]);
    videoEl.srcObject = stream;
    videoEl.onloadeddata = () => {
      if (stale()) return;
      settled = true;
      if (watchdog !== null) {
        clearTimeout(watchdog);
        watchdog = null;
      }
      if (!isExternal) applyLowLatencyHints(pc, 0);
      if (onReady) onReady();
    };
    videoEl.play().catch(() => {});
  };

  pc.onconnectionstatechange = () => {
    if (closed) return;
    const cs = pc.connectionState;
    if (cs === "connected") {
      clearDisconnectTimer();
      if (!isExternal) applyLowLatencyHints(pc, 0);
    } else if (cs === "disconnected") {
      clearDisconnectTimer();
      disconnectTimer = setTimeout(() => {
        if (!closed && pc.connectionState === "disconnected") {
          settled = false;
          fail();
        }
      }, 5000);
    } else if (cs === "failed" || cs === "closed") {
      clearDisconnectTimer();
      settled = false;
      fail();
    }
  };

  (async () => {
    try {
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      await new Promise((resolve) => {
        if (pc.iceGatheringState === "complete") return resolve();
        const t = setTimeout(resolve, isExternal ? 1100 : 750);
        pc.onicegatheringstatechange = () => {
          if (pc.iceGatheringState === "complete") {
            clearTimeout(t);
            resolve();
          }
        };
      });
      if (stale()) return;

      let sdp = "";
      if (typeof sendOffer === "function") {
        sdp = await sendOffer(streamName, pc.localDescription.sdp);
      } else {
        const resp = await fetch(
          urlBuilder(`/api/alice_tv_control/cameras/webrtc/${encodeURIComponent(streamName)}`),
          {
            method: "POST",
            headers: { "Content-Type": "application/sdp" },
            body: pc.localDescription.sdp,
          }
        );
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        sdp = await resp.text();
        try {
          const j = JSON.parse(sdp);
          if (j && j.sdp) sdp = j.sdp;
        } catch (_) {}
      }
      if (!sdp || stale()) {
        fail();
        return;
      }
      await pc.setRemoteDescription({ type: "answer", sdp });
    } catch (_) {
      fail();
    }
  })();

  return {
    close,
    getStats: () => (closed ? Promise.resolve(null) : pc.getStats()),
    setLowLatency: (hintSec = 0) => {
      if (!closed) applyLowLatencyHints(pc, hintSec);
    },
  };
}

export class SnapshotFrameRenderer {
  constructor() {
    this.items = new Map();
  }

  ensureTile(cameraId, canvasEl) {
    let st = this.items.get(cameraId);
    if (!st) {
      st = {
        canvasEl,
        ctx: canvasEl ? canvasEl.getContext("2d", { alpha: false }) : null,
        decoding: false,
        pending: null,
        disposed: false,
      };
      this.items.set(cameraId, st);
    } else {
      st.canvasEl = canvasEl;
      st.ctx = canvasEl ? canvasEl.getContext("2d", { alpha: false }) : null;
      st.disposed = false;
    }
    return st;
  }

  applyFrame(cameraId, jpegBytes) {
    const st = this.items.get(cameraId);
    if (!st || st.disposed || !st.canvasEl || !st.ctx || !jpegBytes || jpegBytes.byteLength < 4) {
      return;
    }
    if (st.decoding) {
      st.pending = jpegBytes;
      return;
    }
    this._decodeAndPaint(st, jpegBytes);
  }

  async _decodeAndPaint(st, jpegBytes) {
    st.decoding = true;
    try {
      const blob = new Blob([jpegBytes], { type: "image/jpeg" });
      if (typeof createImageBitmap === "function") {
        const bmp = await createImageBitmap(blob);
        try {
          if (!st.disposed && st.canvasEl && st.ctx) {
            if (st.canvasEl.width !== bmp.width || st.canvasEl.height !== bmp.height) {
              st.canvasEl.width = bmp.width;
              st.canvasEl.height = bmp.height;
            }
            st.ctx.drawImage(bmp, 0, 0);
          }
        } finally {
          if (typeof bmp.close === "function") bmp.close();
        }
      } else {
        const url = URL.createObjectURL(blob);
        await new Promise((resolve) => {
          const img = new Image();
          img.onload = () => {
            try {
              if (!st.disposed && st.canvasEl && st.ctx) {
                if (st.canvasEl.width !== img.naturalWidth || st.canvasEl.height !== img.naturalHeight) {
                  st.canvasEl.width = img.naturalWidth;
                  st.canvasEl.height = img.naturalHeight;
                }
                st.ctx.drawImage(img, 0, 0);
              }
            } finally {
              URL.revokeObjectURL(url);
              resolve();
            }
          };
          img.onerror = () => {
            URL.revokeObjectURL(url);
            resolve();
          };
          img.src = url;
        });
      }
    } catch (_) {
      // ignore corrupted frame
    } finally {
      st.decoding = false;
      if (!st.disposed && st.pending) {
        const nextBytes = st.pending;
        st.pending = null;
        this._decodeAndPaint(st, nextBytes);
      }
    }
  }

  clearAll() {
    this.items.forEach((st) => {
      st.disposed = true;
      st.pending = null;
    });
    this.items.clear();
  }
}

export function createPlaybackWatchdog({
  videoEl,
  stallMs = 2800,
  liveDriftSec = 2.5,
  getMode,
  onStall,
}) {
  if (!videoEl) return { stop() {} };
  let stopped = false;
  let lastFrames = null;
  let lastProgressAt = performance.now();
  let lastMp4SeekAt = 0;

  const timer = setInterval(() => {
    if (stopped || document.hidden) {
      lastProgressAt = performance.now();
      return;
    }
    const mode = typeof getMode === "function" ? getMode() : "";
    const now = performance.now();
    if (mode === "MP4" && videoEl.buffered && videoEl.buffered.length > 0 && now - lastMp4SeekAt >= 6000) {
      const end = videoEl.buffered.end(videoEl.buffered.length - 1);
      if (end - videoEl.currentTime > liveDriftSec) {
        try {
          lastMp4SeekAt = now;
          videoEl.currentTime = Math.max(0, end - 0.5);
        } catch (_) {}
      }
    }

    const q =
      typeof videoEl.getVideoPlaybackQuality === "function"
        ? videoEl.getVideoPlaybackQuality()
        : null;
    const frames = q && typeof q.totalVideoFrames === "number" ? q.totalVideoFrames : null;
    if (frames === null) return;

    if (lastFrames === null || frames > lastFrames) {
      lastFrames = frames;
      lastProgressAt = now;
    } else if (now - lastProgressAt >= stallMs) {
      stopped = true;
      clearInterval(timer);
      if (typeof onStall === "function") onStall();
    }
  }, 800);

  return {
    stop() {
      if (stopped) return;
      stopped = true;
      clearInterval(timer);
    },
  };
}
