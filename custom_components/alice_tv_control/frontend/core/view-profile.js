/**
 * Per-device adaptive UI profile (`auto` -> `tv` | `tablet` | `mobile`), stored locally.
 */

export const VIEW_PROFILE_KEY = "alice_cam_view_profile";
export const VALID_PROFILES = ["auto", "tv", "tablet", "mobile"];
export const GRID_STREAM_KEY = "alice_cam_grid_stream";
export const VALID_GRID_STREAMS = ["auto", "webrtc", "mosaic", "snapshots"];

export function getViewProfilePref() {
  try {
    const raw = String(window.localStorage.getItem(VIEW_PROFILE_KEY) || "").trim().toLowerCase();
    return VALID_PROFILES.includes(raw) ? raw : "auto";
  } catch (_) {
    return "auto";
  }
}

export function setViewProfilePref(pref) {
  const clean = VALID_PROFILES.includes(String(pref || "").trim().toLowerCase())
    ? String(pref).trim().toLowerCase()
    : "auto";
  try {
    window.localStorage.setItem(VIEW_PROFILE_KEY, clean);
  } catch (_) {}
  return clean;
}

export function getGridStreamPref() {
  try {
    const raw = String(window.localStorage.getItem(GRID_STREAM_KEY) || "").trim().toLowerCase();
    return VALID_GRID_STREAMS.includes(raw) ? raw : "auto";
  } catch (_) {
    return "auto";
  }
}

export function setGridStreamPref(pref) {
  const clean = VALID_GRID_STREAMS.includes(String(pref || "").trim().toLowerCase())
    ? String(pref).trim().toLowerCase()
    : "auto";
  try {
    window.localStorage.setItem(GRID_STREAM_KEY, clean);
  } catch (_) {}
  return clean;
}

export function resolveEffectiveGridMode(
  serverMode,
  deviceProfile,
  streamPref = getGridStreamPref(),
  { cameraPreferMp4 = false } = {}
) {
  if (streamPref === "webrtc" || streamPref === "mosaic" || streamPref === "snapshots") {
    return streamPref;
  }
  if (deviceProfile === "mobile") return cameraPreferMp4 ? "snapshots" : "webrtc";
  return serverMode === "snapshots" ? "snapshots" : "mosaic";
}

export function isAndroidTvDevice() {
  try {
    if (window.AliceTvCamerasApp && typeof window.AliceTvCamerasApp.isTelevision === "function") {
      return Boolean(window.AliceTvCamerasApp.isTelevision());
    }
  } catch (_) {}
  return false;
}

export function resolveEffectiveProfile(pref = getViewProfilePref()) {
  if (pref === "tv" || pref === "tablet" || pref === "mobile") return pref;
  if (isAndroidTvDevice()) return "tv";
  const w = Number(window.innerWidth) || 0;
  const h = Number(window.innerHeight) || 0;
  if (w > 0 && w <= 600 && h >= w) return "mobile";
  const coarse = Boolean(window.matchMedia && window.matchMedia("(pointer: coarse)").matches);
  if (w >= 1200 && h >= 680 && !coarse) return "tv";
  return "tablet";
}

export function applyDeviceProfile(pref = getViewProfilePref()) {
  const effective = resolveEffectiveProfile(pref);
  document.documentElement.dataset.device = effective;
  return effective;
}
