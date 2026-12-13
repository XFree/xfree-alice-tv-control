/**
 * Grid layout geometry helpers and snapshot-only layer when Mosaic proxy is offline or disabled.
 */
export const GRID_LAYOUT_SPECS = {
  "2x2": { cols: 2, rows: 2, canvasW: 1280, canvasH: 720 },
  "3x2": { cols: 3, rows: 2, canvasW: 1920, canvasH: 720 },
  "3x3": { cols: 3, rows: 3, canvasW: 1920, canvasH: 1080 },
  "4x3": { cols: 4, rows: 3, canvasW: 1920, canvasH: 1080 },
};

export function computeGridColumns(count) {
  if (count <= 1) return 1;
  if (count <= 4) return 2;
  if (count <= 9) return 3;
  return 4;
}

export function sliceCamerasForPage(cameras, layoutPreset = "auto", page = 1) {
  const list = Array.isArray(cameras) ? cameras : [];
  const spec = GRID_LAYOUT_SPECS[layoutPreset];
  if (!spec) {
    const cols = computeGridColumns(list.length);
    const rows = Math.max(1, Math.ceil(list.length / cols));
    return {
      cols,
      rows,
      perPage: cols * rows,
      page: 1,
      totalPages: 1,
      canvasW: cols === 3 && rows === 2 ? 1920 : cols >= 3 ? 1920 : 1280,
      canvasH: rows >= 3 ? 1080 : 720,
      pageCameras: [...list],
    };
  }
  const perPage = spec.cols * spec.rows;
  const totalPages = Math.max(1, Math.ceil(list.length / perPage));
  const clamped = Math.max(1, Math.min(totalPages, Number(page) || 1));
  const start = (clamped - 1) * perPage;
  return {
    cols: spec.cols,
    rows: spec.rows,
    perPage,
    page: clamped,
    totalPages,
    canvasW: spec.canvasW,
    canvasH: spec.canvasH,
    pageCameras: list.slice(start, start + perPage),
  };
}

export function resolveGridNavAction(key, focusedIndex, count, cols, totalPages) {
  if (key === "ChannelUp" || key === "ChannelDown") {
    return totalPages > 1 ? { type: "page", delta: key === "ChannelUp" ? 1 : -1 } : null;
  }
  if (key === "ArrowUp" && (count === 0 || focusedIndex < cols)) return { type: "header" };
  if (count === 0) return null;
  if (key === "ArrowLeft" || key === "ArrowRight") {
    const step = key === "ArrowRight" ? 1 : -1;
    if (totalPages > 1 && ((step > 0 && focusedIndex === count - 1) || (step < 0 && focusedIndex === 0))) {
      return { type: "page", delta: step };
    }
    return { type: "focus", index: (focusedIndex + step + count) % count };
  }
  if (key === "ArrowUp" || key === "ArrowDown") {
    const next = focusedIndex + (key === "ArrowDown" ? cols : -cols);
    return { type: "focus", index: Math.max(0, Math.min(count - 1, next)) };
  }
  if (key === "Enter") return { type: "select" };
  if (key === "Back" || key === "Escape") return { type: "exit" };
  return null;
}

export class GridTileLayer {
  constructor() {
    this._tiles = new Map();
    this._paused = false;
  }

  setPaused(paused) {
    this._paused = Boolean(paused);
  }

  reset(entries) {
    this._tiles.clear();
    entries.forEach(({ cam, canvasEl }) => {
      this._tiles.set(cam.camera_id, { canvasEl: canvasEl || null });
    });
  }

  getWantedSnapshotIds(cameras) {
    if (this._paused) return [];
    return cameras.map((c) => c.camera_id).sort();
  }

  teardown() {
    this._tiles.clear();
  }
}
