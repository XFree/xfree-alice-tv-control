/**
 * ТВ-оверлей для Frigate GenAI: список событий (#1..#N), просмотр скриншота/клипа и ответ по камере.
 */

import { BaseLightElement, defineElement } from "../core/wc.js";
import { buildCommandsMenuItems, renderCommandsMenuView, renderEventMediaView, renderEventsListView, renderLiveAnswerView } from "./vision-overlay-views.js";

export class AliceVisionOverlay extends BaseLightElement {
  constructor() {
    super();
    this._cfg = {};
    this._payload = null;
    this._lastListPayload = null;
    this._selectedIdx = 0;
    this._describing = false;
    this._autoHideTimer = null;
    this._built = false;
  }

  configure(cfg) {
    this._cfg = { ...this._cfg, ...(cfg || {}) };
  }

  get isOpen() {
    return Boolean(this._payload && !this.classList.contains("hidden"));
  }

  connectedCallback() {
    super.connectedCallback();
    if (!this._built) {
      this._built = true;
      this.className = "vision-overlay hidden";
    }
  }

  disconnectedCallback() {
    this._clearAutoHide();
    this._stopVideo();
    super.disconnectedCallback();
  }

  _clearAutoHide() {
    if (this._autoHideTimer) {
      clearTimeout(this._autoHideTimer);
      this._autoHideTimer = null;
    }
  }

  _stopVideo() {
    const vid = this.querySelector("video");
    if (vid) {
      try {
        vid.pause();
        vid.removeAttribute("src");
        vid.load();
      } catch (_) {}
    }
  }

  _url(raw) {
    if (!raw) return "";
    return this._cfg.urlBuilder ? this._cfg.urlBuilder(raw) : raw;
  }

  applyPayload(payload) {
    this._clearAutoHide();
    if (!payload || payload.view === "dismiss") {
      this.close({ notifyServer: false });
      return;
    }
    this._payload = payload;
    if (payload.view === "events_overlay") {
      this._lastListPayload = payload;
      this._selectedIdx = 0;
    }
    this.classList.remove("hidden");
    this._render();

    if (payload.view === "live_answer") {
      this._autoHideTimer = this.addTimer(setTimeout(() => this.close({ notifyServer: true }), 18000));
    }
    if (this._cfg.onStateChange) this._cfg.onStateChange(true);
  }

  close({ notifyServer = true } = {}) {
    this._clearAutoHide();
    this._stopVideo();
    const wasOpen = this.isOpen;
    this._payload = null;
    this.classList.add("hidden");
    this.innerHTML = "";
    if (notifyServer && this._cfg.onDismiss) this._cfg.onDismiss();
    if (wasOpen && this._cfg.onStateChange) this._cfg.onStateChange(false);
  }

  _backToListOrClose() {
    if (this._payload && this._payload.view === "event_media" && this._lastListPayload) {
      this._stopVideo();
      this._payload = this._lastListPayload;
      this._render();
      return;
    }
    this.close({ notifyServer: true });
  }

  _openEvent(ref, mode) {
    if (this._cfg.onSelectEvent) this._cfg.onSelectEvent(ref, mode);
  }

  async _describeEvent(ref) {
    if (this._describing || !this._cfg.onDescribeEvent) return;
    this._describing = true;
    this._render();
    try {
      const res = await this._cfg.onDescribeEvent(ref);
      const text = res && res.data && res.data.text;
      if (text) {
        if (this._payload && this._payload.event && (this._payload.index === ref || this._payload.event.index === ref)) {
          this._payload = { ...this._payload, event: { ...this._payload.event, short_summary: text } };
        }
        if (this._lastListPayload && Array.isArray(this._lastListPayload.events)) {
          this._lastListPayload = {
            ...this._lastListPayload,
            events: this._lastListPayload.events.map((e, i) => ((e.index || i + 1) === ref ? { ...e, short_summary: text } : e)),
          };
          if (this._payload && this._payload.view === "events_overlay") this._payload = this._lastListPayload;
        }
      }
    } finally {
      this._describing = false;
      if (this.isOpen) this._render();
    }
  }

  openCommandsMenu(cameras = []) {
    this._clearAutoHide();
    this._selectedIdx = 0;
    this._payload = { view: "commands_menu", items: buildCommandsMenuItems(cameras) };
    this.classList.remove("hidden");
    this._render();
    if (this._cfg.onStateChange) this._cfg.onStateChange(true);
  }

  _executeCommand(i, item) {
    this._selectedIdx = i;
    if (!item) return;
    if (item.kind === "summary" && this._cfg.onLoadPreset) {
      this._cfg.onLoadPreset(item.preset);
    } else if (item.kind === "describe" && this._cfg.onDescribeCamera) {
      this.close({ notifyServer: false });
      this._cfg.onDescribeCamera(item.camera);
    }
  }

  _render() {
    this._stopVideo();
    this.innerHTML = "";
    if (!this._payload) return;

    const view = this._payload.view;
    if (view === "live_answer") {
      this.classList.remove("vision-backdrop");
      this.classList.add("vision-banner-mode");
      this.append(renderLiveAnswerView(this._payload, { onClose: () => this.close({ notifyServer: true }) }));
    } else if (view === "events_overlay") {
      this.classList.remove("vision-banner-mode");
      this.classList.add("vision-backdrop");
      this.append(
        renderEventsListView(this._payload, {
          selectedIdx: this._selectedIdx,
          urlBuilder: (u) => this._url(u),
          onSelectCard: (i, idx) => { this._selectedIdx = i; this._openEvent(idx, "clip"); },
          onSelectPreset: (preset) => this._cfg.onLoadPreset && this._cfg.onLoadPreset(preset),
          onClose: () => this.close({ notifyServer: true }),
        })
      );
    } else if (view === "commands_menu") {
      this.classList.remove("vision-banner-mode");
      this.classList.add("vision-backdrop");
      this.append(
        renderCommandsMenuView(this._payload, {
          selectedIdx: this._selectedIdx,
          onExecute: (i, item) => this._executeCommand(i, item),
          onClose: () => this.close({ notifyServer: false }),
        })
      );
    } else if (view === "event_media") {
      this.classList.remove("vision-banner-mode");
      this.classList.add("vision-backdrop");
      this.append(
        renderEventMediaView(this._payload, {
          hasList: Boolean(this._lastListPayload),
          describing: this._describing,
          urlBuilder: (u) => this._url(u),
          onSwitchMode: (idx, mode) => this._openEvent(idx, mode),
          onDescribe: (idx) => this._describeEvent(idx),
          onBack: () => this._backToListOrClose(),
          onClose: () => this.close({ notifyServer: true }),
        })
      );
    }
  }

  _updateCardFocus() {
    const cards = this.querySelectorAll(".vision-card, .vision-cmd-card");
    cards.forEach((c, i) => {
      c.classList.toggle("focused", i === this._selectedIdx);
      if (i === this._selectedIdx && c.scrollIntoView) c.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
  }

  handleKey(key) {
    if (!this.isOpen) return false;
    if (key === "Back") { this._backToListOrClose(); return true; }
    const view = this._payload && this._payload.view;
    if (view === "live_answer") {
      if (key === "Enter") { this.close({ notifyServer: true }); return true; }
      return false;
    }
    if (view === "commands_menu") {
      const items = Array.isArray(this._payload.items) ? this._payload.items : [];
      if (items.length === 0) return true;
      if (key === "ArrowRight" || key === "ArrowDown") { this._selectedIdx = (this._selectedIdx + 1) % items.length; this._updateCardFocus(); return true; }
      if (key === "ArrowLeft" || key === "ArrowUp") { this._selectedIdx = (this._selectedIdx - 1 + items.length) % items.length; this._updateCardFocus(); return true; }
      if (key === "Enter") { this._executeCommand(this._selectedIdx, items[this._selectedIdx]); return true; }
      return true;
    }
    if (view === "events_overlay") {
      const events = Array.isArray(this._payload.events) ? this._payload.events : [];
      if (events.length === 0) return true;
      if (key === "ArrowRight" || key === "ArrowDown") {
        this._selectedIdx = (this._selectedIdx + 1) % events.length;
        this._updateCardFocus();
        return true;
      }
      if (key === "ArrowLeft" || key === "ArrowUp") {
        this._selectedIdx = (this._selectedIdx - 1 + events.length) % events.length;
        this._updateCardFocus();
        return true;
      }
      if (key === "Enter") {
        const chosen = events[this._selectedIdx];
        if (chosen) this._openEvent(chosen.index || this._selectedIdx + 1, "clip");
        return true;
      }
      if (key === "Menu") {
        const chosen = events[this._selectedIdx];
        if (chosen) this._describeEvent(chosen.index || this._selectedIdx + 1);
        return true;
      }
      return true;
    }
    if (view === "event_media") {
      if (key === "Menu") { this._describeEvent(this._payload.index || 1); return true; }
      if (key === "Enter") {
        const vid = this.querySelector("video");
        if (vid) { if (vid.paused) vid.play().catch(() => {}); else vid.pause(); }
        else if (this._payload.event && this._payload.event.clip_url) this._openEvent(this._payload.index || 1, "clip");
        return true;
      }
      if (key === "ArrowRight") { this._openEvent("next", this._payload.mode || "clip"); return true; }
      if (key === "ArrowLeft") { this._openEvent("prev", this._payload.mode || "clip"); return true; }
      return true;
    }
    return false;
  }
}

defineElement("alice-vision-overlay", AliceVisionOverlay);
