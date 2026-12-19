/**
 * Optimistic UI state transition for instant navigation on slow/external links.
 */

export function computeOptimisticState(state, cameras, action, extra = {}) {
  const cur = state || {};
  const list = Array.isArray(cameras) ? cameras : [];
  if (action === "show_grid") {
    return { ...cur, mode: "grid", ptz_mode: false };
  }
  if (action === "select_camera") {
    const cam = list.find((c) => c.camera_id === extra.camera_id);
    if (!cam) return null;
    return {
      ...cur,
      mode: "fullscreen",
      active_camera: cam.camera_id,
      quality: cam.default_quality || cur.quality || "main",
      ptz_mode: false,
    };
  }
  if ((action === "next" || action === "prev") && list.length > 0) {
    const curIdx = list.findIndex((c) => c.camera_id === cur.active_camera);
    const step = action === "next" ? 1 : -1;
    const nextIdx = curIdx < 0 ? 0 : (curIdx + step + list.length) % list.length;
    const cam = list[nextIdx];
    return {
      ...cur,
      mode: "fullscreen",
      active_camera: cam.camera_id,
      quality: cam.default_quality || cur.quality || "main",
      ptz_mode: false,
    };
  }
  if (action === "quality") {
    return { ...cur, quality: cur.quality === "sub" ? "main" : "sub" };
  }
  if (action === "ptz_hold_toggle") {
    return { ...cur, hold_return: !cur.hold_return };
  }
  return null;
}
