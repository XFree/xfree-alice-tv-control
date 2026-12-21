/**
 * Core unified WebSocket + HTTP fallback API client, session ID, and URL helpers.
 */

export function normalizeGridMode(raw) {
  const val = String(raw || "").trim().toLowerCase();
  if (val === "snapshots" || val === "eco_snapshots" || val === "fast_snapshots") {
    return "snapshots";
  }
  return "mosaic";
}

export function normalizeGridLayout(raw) {
  const val = String(raw || "").trim().toLowerCase();
  if (val === "2x2" || val === "3x2" || val === "3x3" || val === "4x3") return val;
  return "auto";
}

export function withToken(url, token) {
  if (!token) return url;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(token)}`;
}

export function stripTokenFromUrl() {
  try {
    const u = new URL(window.location.href);
    if (!u.searchParams.has("token")) return;
    u.searchParams.delete("token");
    const next = u.pathname + (u.searchParams.toString() ? `?${u.searchParams.toString()}` : "") + u.hash;
    window.history.replaceState(null, "", next);
  } catch (_) {}
}

export function cycleOption(list, curVal, dir = 1) {
  if (!list || list.length === 0) return curVal;
  const idx = list.indexOf(curVal);
  if (idx < 0) return list[0];
  return list[(idx + dir + list.length) % list.length];
}

const SESSION_STORAGE_KEY = "alice_cam_session_id";
const SESSION_ID_RE = /^[a-zA-Z0-9:_-]{1,64}$/;

export function resolveDeviceSessionId({ isNative, area, explicitSession = "" } = {}) {
  const explicit = String(explicitSession || "").trim();
  if (explicit && SESSION_ID_RE.test(explicit)) return explicit;
  const safeArea = String(area || "gostinaia").trim() || "gostinaia";
  if (isNative) return `tv:${safeArea}`;

  try {
    const saved = window.localStorage.getItem(SESSION_STORAGE_KEY);
    if (saved && SESSION_ID_RE.test(saved)) return saved;
  } catch (_) {}

  let gen = "";
  try {
    if (window.crypto && typeof window.crypto.getRandomValues === "function") {
      const buf = new Uint8Array(6);
      window.crypto.getRandomValues(buf);
      gen = "dev-" + Array.from(buf, (b) => b.toString(16).padStart(2, "0")).join("");
    }
  } catch (_) {}
  if (!gen) gen = `dev-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

  try {
    window.localStorage.setItem(SESSION_STORAGE_KEY, gen);
  } catch (_) {
    try {
      window.sessionStorage.setItem(SESSION_STORAGE_KEY, gen);
    } catch (_) {}
  }
  return gen;
}

const TEXT_DECODER = typeof TextDecoder !== "undefined" ? new TextDecoder("utf-8") : null;

export class CameraWsTransport {
  constructor({ token = "", onOpen, onError, onState, onClose, onFrame, onVisionDisplay }) {
    this.token = token || "";
    this.onOpen = onOpen;
    this.onError = onError;
    this.onState = onState;
    this.onClose = onClose;
    this.onFrame = onFrame;
    this.onVisionDisplay = onVisionDisplay;
    this.ws = null;
    this._area = "";
    this._sessionId = "";
    this._closed = false;
    this._reqSeq = 1;
    this._pending = new Map();
    this._wantedSnapshots = [];
    this._retryMs = 800;
    this._reconnectTimer = null;
  }

  isOpen() {
    return Boolean(this.ws && this.ws.readyState === WebSocket.OPEN);
  }

  connect(areaId, sessionId = "") {
    this._closed = false;
    this._area = areaId || "";
    this._sessionId = sessionId || "";
    this._retryMs = 800;
    this._openSocket();
  }

  _buildUrl() {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const qs = new URLSearchParams({ area: this._area || "" });
    if (this._sessionId) qs.set("session", this._sessionId);
    if (this.token) qs.set("token", this.token);
    return `${proto}//${window.location.host}/api/alice_tv_control/cameras/ws?${qs.toString()}`;
  }

  _openSocket() {
    this._teardownSocket();
    if (this._closed) return;
    const ws = new WebSocket(this._buildUrl());
    ws.binaryType = "arraybuffer";
    this.ws = ws;

    ws.onopen = () => {
      if (this.ws !== ws) return;
      this._retryMs = 800;
      if (this.onOpen) this.onOpen();
      if (this._wantedSnapshots.length > 0) {
        this.send({ type: "grid_snapshots", cameras: this._wantedSnapshots });
      }
    };

    ws.onmessage = (ev) => {
      if (this.ws !== ws) return;
      if (ev.data instanceof ArrayBuffer) {
        this._handleBinaryFrame(ev.data);
        return;
      }
      this._handleTextMessage(ev.data);
    };

    ws.onerror = () => {
      if (this.ws === ws && this.onError) this.onError();
    };

    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      this._rejectAllPending(new Error("WebSocket closed"));
      if (this.onError) this.onError();
      if (!this._closed) this._scheduleReconnect();
    };
  }

  _handleBinaryFrame(buf) {
    const view = new Uint8Array(buf);
    if (view.length < 4) return;
    const idLen = view[0];
    if (idLen === 0 || view.length < 1 + idLen) return;
    const camBytes = view.subarray(1, 1 + idLen);
    const cameraId = TEXT_DECODER
      ? TEXT_DECODER.decode(camBytes)
      : String.fromCharCode(...camBytes);
    const jpegBytes = view.subarray(1 + idLen);
    if (this.onFrame) this.onFrame(cameraId, jpegBytes);
  }

  _handleTextMessage(raw) {
    let msg = null;
    try {
      msg = JSON.parse(raw);
    } catch (_) {
      return;
    }
    if (!msg || typeof msg !== "object") return;
    if (msg.type === "state") {
      if (this.onState) this.onState(msg.payload);
    } else if (msg.type === "vision_display") {
      if (this.onVisionDisplay) this.onVisionDisplay(msg.payload);
    } else if (msg.type === "close") {
      if (this.onClose) this.onClose(msg.payload);
    } else if (msg.type === "response" && msg.id != null) {
      const pending = this._pending.get(msg.id);
      if (!pending) return;
      this._pending.delete(msg.id);
      clearTimeout(pending.timer);
      if (msg.ok) pending.resolve(msg.data);
      else pending.reject(new Error(msg.error || "WS request failed"));
    }
  }

  _scheduleReconnect() {
    clearTimeout(this._reconnectTimer);
    const delay = this._retryMs;
    this._retryMs = Math.min(5000, Math.round(this._retryMs * 1.6));
    this._reconnectTimer = setTimeout(() => this._openSocket(), delay);
  }

  _rejectAllPending(err) {
    this._pending.forEach((p) => {
      clearTimeout(p.timer);
      p.reject(err);
    });
    this._pending.clear();
  }

  _teardownSocket() {
    clearTimeout(this._reconnectTimer);
    this._reconnectTimer = null;
    this._rejectAllPending(new Error("WebSocket reset"));
    if (this.ws) {
      const prev = this.ws;
      this.ws = null;
      prev.onopen = null;
      prev.onmessage = null;
      prev.onerror = null;
      prev.onclose = null;
      try {
        prev.close();
      } catch (_) {}
    }
  }

  send(obj) {
    if (!this.isOpen()) return false;
    try {
      this.ws.send(JSON.stringify(obj));
      return true;
    } catch (_) {
      return false;
    }
  }

  request(type, payload = {}, timeoutMs = 10000) {
    if (!this.isOpen()) return Promise.reject(new Error("WebSocket disconnected"));
    const id = this._reqSeq++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this._pending.delete(id);
        reject(new Error(`WS timeout: ${type}`));
      }, timeoutMs);
      this._pending.set(id, { resolve, reject, timer });
      if (!this.send({ type, id, ...payload })) {
        clearTimeout(timer);
        this._pending.delete(id);
        reject(new Error("WebSocket send failed"));
      }
    });
  }

  setSnapshotCameras(cameraIds) {
    const next = Array.isArray(cameraIds) ? [...cameraIds] : [];
    const same =
      next.length === this._wantedSnapshots.length &&
      next.every((v, i) => v === this._wantedSnapshots[i]);
    if (same) return;
    this._wantedSnapshots = next;
    this.send({ type: "grid_snapshots", cameras: next });
  }

  close() {
    this._closed = true;
    this._wantedSnapshots = [];
    this._teardownSocket();
  }
}

export class CameraApiClient {
  constructor(token = "", sessionId = "", wsTransport = null) {
    this.token = token || "";
    this.sessionId = sessionId || "";
    this.ws = wsTransport;
  }

  setSessionId(sessionId) {
    this.sessionId = sessionId || "";
  }

  url(path) {
    return withToken(path, this.token);
  }

  async postAction(areaId, action, extra = {}) {
    if (this.ws && this.ws.isOpen()) {
      try {
        return await this.ws.request("action", { action, area_id: areaId, ...extra });
      } catch (_) {}
    }
    try {
      const resp = await fetch(this.url("/api/alice_tv_control/cameras/action"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          area_id: areaId,
          session_id: this.sessionId || undefined,
          ...extra,
        }),
      });
      return resp.ok ? await resp.json() : null;
    } catch (err) {
      console.warn("action failed", action, err);
      return null;
    }
  }

  async sendWebRtcOffer(streamName, sdp) {
    if (this.ws && this.ws.isOpen()) {
      try {
        const res = await this.ws.request("webrtc_offer", { stream: streamName, sdp }, 8000);
        if (res && res.sdp) return res.sdp;
      } catch (_) {}
    }
    const resp = await fetch(
      this.url(`/api/alice_tv_control/cameras/webrtc/${encodeURIComponent(streamName)}`),
      { method: "POST", headers: { "Content-Type": "application/sdp" }, body: sdp }
    );
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    let txt = await resp.text();
    try {
      const parsed = JSON.parse(txt);
      if (parsed && parsed.sdp) txt = parsed.sdp;
    } catch (_) {}
    return txt;
  }

  async fetchSettings(areaId) {
    if (this.ws && this.ws.isOpen()) {
      try {
        return await this.ws.request("get_settings", { area_id: areaId });
      } catch (_) {}
    }
    try {
      const qs = new URLSearchParams({ area: areaId || "" });
      if (this.sessionId) qs.set("session", this.sessionId);
      const resp = await fetch(this.url(`/api/alice_tv_control/cameras/settings?${qs.toString()}`));
      return resp.ok ? await resp.json() : null;
    } catch (err) {
      console.warn("fetchSettings failed", err);
      return null;
    }
  }

  async saveSettings(payload) {
    if (this.ws && this.ws.isOpen()) {
      try {
        return await this.ws.request("save_settings", { payload });
      } catch (_) {}
    }
    const body = this.sessionId ? { ...payload, session_id: this.sessionId } : payload;
    const resp = await fetch(this.url("/api/alice_tv_control/cameras/settings"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return resp.ok ? await resp.json() : null;
  }

  async syncIntents() {
    if (this.ws && this.ws.isOpen()) {
      try { const res = await this.ws.request("sync_intents", {}); return Boolean(res && res.ok); } catch (_) {}
    }
    const resp = await fetch(this.url("/api/alice_tv_control/cameras/sync_intents"), { method: "POST" });
    return resp.ok;
  }

  async probeServers({ frigate_url, go2rtc_url, mosaic_url } = {}) {
    if (!this.ws || !this.ws.isOpen()) return null;
    try { return await this.ws.request("probe_servers", { frigate_url, go2rtc_url, mosaic_url }, 8000); } catch (_) { return null; }
  }

  async fetchMosaicLayout(layout = "auto", page = 1) {
    try {
      const qs = new URLSearchParams({ layout: normalizeGridLayout(layout), page: String(Math.max(1, Number(page) || 1)) });
      const resp = await fetch(this.url(`/api/alice_tv_control/cameras/mosaic/layout?${qs.toString()}`));
      return resp.ok ? await resp.json() : null;
    } catch (err) { console.warn("fetchMosaicLayout failed", err); return null; }
  }

  dismissVision() {
    if (this.ws && this.ws.isOpen()) this.ws.send({ type: "vision_dismiss" });
  }

  async showVisionEvent(ref, mode = "clip") {
    if (!this.ws || !this.ws.isOpen()) return null;
    try { return await this.ws.request("vision_show_event", { ref, mode }, 8000); } catch (_) { return null; }
  }
  async requestVisionSummary({ period = "today", severity = "all", labels = null, camera = null, limit = 6 } = {}) {
    if (!this.ws || !this.ws.isOpen()) return null;
    try { return await this.ws.request("vision_summary", { period, severity, labels, camera, limit }, 12000); } catch (_) { return null; }
  }
  async describeVisionCamera(camera) {
    if (!this.ws || !this.ws.isOpen()) return null;
    try { return await this.ws.request("vision_describe", { camera }, 25000); } catch (_) { return null; }
  }
  async describeVisionEvent(ref) {
    if (!this.ws || !this.ws.isOpen()) return null;
    try { return await this.ws.request("vision_describe_event", { ref }, 38000); } catch (_) { return null; }
  }
}
