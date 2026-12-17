import { PTZ_TRANSIENT_PRESET_MS } from "./ptz-quality-controller.js";

const PTZ_RELEASE_KEYS = new Set([
  "ArrowLeft",
  "ArrowRight",
  "ArrowUp",
  "ArrowDown",
  "ChannelUp",
  "ChannelDown",
  "+",
  "=",
  "-",
]);

const PTZ_MOVE_MAP = {
  ArrowLeft: "left",
  ArrowRight: "right",
  ArrowUp: "up",
  ArrowDown: "down",
};

const FOCUS_TOGGLE_KEYS = new Set(["FocusToggle", "MediaPlayPause", "ColorF2Yellow"]);
const FOCUS_HOLD_MS = 550;

export function clearPtzInputTimers(host) {
  clearTimeout(host._ptzHoldTimer);
  clearTimeout(host._ptzSafetyTimer);
  clearTimeout(host._ptzHighlightTimer);
  clearTimeout(host._focusToggleHoldTimer);
  host._ptzHoldTimer = host._ptzSafetyTimer = host._ptzHighlightTimer = host._focusToggleHoldTimer = null;
  host._focusToggleHeldKey = null;
  host._focusToggleLongFired = false;
  if (host._focusToggleBtn) host._focusToggleBtn.classList.remove("active");
}

export function startPtzInput(host, key, action, dir) {
  clearPtzInputTimers(host);
  host._heldPtzKey = key;
  host._ptzHoldExtended = false;
  host._ptzPressStartedAt = Date.now();
  host._ptzQuality.onMotionStart();
  host._clearPtzHighlights();
  if (action === "ptz_move" && host._ptzArrows[dir]) host._ptzArrows[dir].classList.add("active");
  else if ((action === "ptz_zoom" || action === "ptz_focus") && host._zoomButtons[dir]) {
    host._zoomButtons[dir].classList.add("active");
  }
  host._post(action, { argument: dir, timed: true });
  const holdDelay = Math.max(320, Math.round(host._ptzStepSeconds * 1000) + 60);
  host._ptzHoldTimer = host.addTimer(
    setTimeout(() => {
      host._ptzHoldTimer = null;
      host._ptzHoldExtended = true;
      host._post(action, { argument: dir, timed: false, keep_moving: true });
    }, holdDelay)
  );
  host._ptzSafetyTimer = host.addTimer(setTimeout(() => endPtzInput(host, null, true), 1800));
}

export function endPtzInput(host, key = null, forceStop = false) {
  if (key !== null && host._heldPtzKey !== key) return;
  clearTimeout(host._ptzHoldTimer);
  clearTimeout(host._ptzSafetyTimer);
  host._ptzHoldTimer = host._ptzSafetyTimer = null;
  host._heldPtzKey = null;
  if (host._ptzHoldExtended || forceStop) {
    host._ptzHoldExtended = false;
    host._onPtzMotionEnd();
    return;
  }
  const elapsed = Date.now() - host._ptzPressStartedAt;
  const waitMs = Math.max(120, Math.round(host._ptzStepSeconds * 1000) - elapsed + 100);
  clearTimeout(host._ptzHighlightTimer);
  host._ptzHighlightTimer = host.addTimer(
    setTimeout(() => {
      host._ptzHighlightTimer = null;
      host._clearPtzHighlights();
      host._ptzQuality.onMotionEnd();
    }, waitMs)
  );
}

export function togglePtzFocusMode(host) {
  const cam = host._cam;
  if (!host._ptzMode || !cam || !cam.ptz || !cam.ptz.has_focus) return;
  if (host._heldPtzKey) endPtzInput(host, null, true);
  host._ptzFocusMode = !host._ptzFocusMode;
  host.render();
  if (host._callbacks.onToast) {
    host._callbacks.onToast(host._ptzFocusMode ? "Ручной фокус: CH+ / CH-" : "Зум: CH+ / CH-", 1800);
  }
}

export function triggerPtzAutofocus(host) {
  const cam = host._cam;
  if (!host._ptzMode || !cam || !cam.ptz || !cam.ptz.has_focus) return;
  if (host._heldPtzKey) endPtzInput(host, null, true);
  host._ptzFocusMode = false;
  host.render();
  host._post("ptz_focus", { camera_id: cam.camera_id, argument: "auto" });
  if (host._callbacks.onToast) host._callbacks.onToast("Автофокус (AF)", 1800);
}

/**
 * Keyboard / D-pad input handler for AliceCameraFullscreen.
 */
export function handleFullscreenKey(host, k, action = "down", isRepeat = false) {
  if (!host._active) return false;
  if (action === "up") {
    if (host._ptzMode && PTZ_RELEASE_KEYS.has(k)) endPtzInput(host, k);
    if (host._ptzMode && FOCUS_TOGGLE_KEYS.has(k)) {
      if (host._focusToggleHeldKey === k) {
        clearTimeout(host._focusToggleHoldTimer);
        host._focusToggleHoldTimer = null;
        host._focusToggleHeldKey = null;
        if (host._focusToggleBtn) host._focusToggleBtn.classList.remove("active");
        if (!host._focusToggleLongFired && host._cam && host._cam.ptz && host._cam.ptz.has_focus) {
          togglePtzFocusMode(host);
        }
        host._focusToggleLongFired = false;
      }
    }
    return true;
  }

  host.wakeHud();
  const cam = host._cam;
  if (host._presetBarOpen && cam && cam.ptz && cam.ptz.presets.length > 0) {
    const len = cam.ptz.presets.length;
    if (k === "ArrowLeft") host._focusedPresetIdx = (host._focusedPresetIdx - 1 + len) % len;
    else if (k === "ArrowRight") host._focusedPresetIdx = (host._focusedPresetIdx + 1) % len;
    else if (k === "Enter") {
      const p = cam.ptz.presets[host._focusedPresetIdx];
      if (p) {
        host._engageTransientPtz(PTZ_TRANSIENT_PRESET_MS);
        host._post("ptz_preset", { camera_id: cam.camera_id, argument: p.id });
      }
      return true;
    } else if (k === "Back" || k === "Escape" || k === "ArrowUp") {
      host._presetBarOpen = false;
    }
    host._renderPresetBar(cam);
    return true;
  }

  if (host._ptzMode && cam && cam.ptz && cam.ptz.is_ptz) {
    if (PTZ_MOVE_MAP[k]) {
      if (!isRepeat && host._heldPtzKey !== k) startPtzInput(host, k, "ptz_move", PTZ_MOVE_MAP[k]);
      return true;
    }
    if (FOCUS_TOGGLE_KEYS.has(k)) {
      if (!isRepeat && cam.ptz.has_focus && host._focusToggleHeldKey !== k) {
        clearTimeout(host._focusToggleHoldTimer);
        host._focusToggleHeldKey = k;
        host._focusToggleLongFired = false;
        if (host._focusToggleBtn) host._focusToggleBtn.classList.add("active");
        host._focusToggleHoldTimer = host.addTimer(
          setTimeout(() => {
            host._focusToggleHoldTimer = null;
            host._focusToggleLongFired = true;
            if (host._focusToggleBtn) host._focusToggleBtn.classList.remove("active");
            triggerPtzAutofocus(host);
          }, FOCUS_HOLD_MS)
        );
      }
      return true;
    }
    if (k === "ChannelUp" || k === "+" || k === "=") {
      const act = host._ptzFocusMode && cam.ptz.has_focus ? "ptz_focus" : "ptz_zoom";
      if (!isRepeat && host._heldPtzKey !== k) startPtzInput(host, k, act, "in");
      return true;
    }
    if (k === "ChannelDown" || k === "-") {
      const act = host._ptzFocusMode && cam.ptz.has_focus ? "ptz_focus" : "ptz_zoom";
      if (!isRepeat && host._heldPtzKey !== k) startPtzInput(host, k, act, "out");
      return true;
    }
    if (k >= "1" && k <= "9") {
      host._ptzQuality.onPresetCommand();
      return host._post("ptz_preset", { camera_id: cam.camera_id, argument: k }), true;
    }
    if (k === "0") {
      host._ptzQuality.onPresetCommand();
      return host._post("ptz_home", { camera_id: cam.camera_id }), true;
    }
    if (k === "Menu" || k.toLowerCase() === "h") return host._post("ptz_hold_toggle", { camera_id: cam.camera_id }), true;
    if (k === "Enter" || k === "Back" || k === "Escape") host._setPtzMode(false, { focusHud: true });
    return true;
  }

  if (host._hudFocusMode) {
    const vis = host._visibleHudButtons();
    if (!vis.length) return (host._hudFocusMode = false), host._syncHudFocus(), true;
    if (k === "ArrowLeft" || k === "ArrowRight") {
      const step = k === "ArrowRight" ? 1 : -1;
      host._hudFocusIdx = (host._hudFocusIdx + step + vis.length) % vis.length;
      return host._syncHudFocus(), true;
    }
    if (k === "Enter") {
      const target = vis[host._hudFocusIdx];
      if (target) target.click();
      return true;
    }
    if (k === "ArrowDown" || k === "Back" || k === "Escape") {
      host._hudFocusMode = false;
      host._syncHudFocus();
      host.wakeHud();
      return true;
    }
    return true;
  }

  if (k === "ArrowLeft") host._post("prev");
  else if (k === "ArrowRight") host._post("next");
  else if (k === "ArrowUp") {
    host._hudFocusMode = true;
    const vis = host._visibleHudButtons();
    const qIdx = vis.indexOf(host._qualityEl);
    host._hudFocusIdx = qIdx >= 0 ? qIdx : 0;
    host.render();
  } else if (k === "ArrowDown") {
    if (cam && cam.ptz && cam.ptz.presets && cam.ptz.presets.length > 0) {
      host._presetBarOpen = !host._presetBarOpen;
      host._renderPresetBar(cam);
    } else {
      host._hudFocusMode = true;
      host._hudFocusIdx = 0;
      host.render();
    }
  } else if (k === "Enter" && cam && cam.ptz && cam.ptz.is_ptz) {
    host._setPtzMode(true);
  } else if (k === "Back" || k === "Escape") {
    host._post("show_grid");
  }
  return true;
}
