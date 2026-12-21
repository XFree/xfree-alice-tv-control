import { BaseLightElement, defineElement } from "../core/wc.js";
import { button, el, settingRow } from "../ui/primitives.js";
import { renderHaConfigTab } from "./camera-settings-ha.js";
import { buildSettingsRows } from "./camera-settings-rows.js";
import { renderSettingsPicker } from "./settings-picker.js";

const BASE_TABS = [["general", "Общие"], ["cameras", "Камеры и потоки"], ["app", "ТВ и Алиса"], ["help", "Справка"]];
const HA_TABS = [["general", "Общие"], ["cameras", "Камеры и потоки"], ["ha_config", "Конфигуратор HA"], ["app", "ТВ и Алиса"], ["help", "Справка"]];

export class AliceCameraSettings extends BaseLightElement {
  constructor() {
    super();
    this.isOpen = false;
    this._data = null;
    this._tab = "general";
    this._zone = "rows"; // "tabs" | "rows" | "picker" | "footer"
    this._tabIndex = 0;
    this._rowIndex = 0;
    this._footerIndex = 0;
    this._pickerRow = null;
    this._pickerIndex = 0;
    this._rowsModel = [];
    this._haUiState = { filter: "", expandedId: null, probe: null, probing: false };
    this._callbacks = {};
    this._built = false;
  }

  _tabs() {
    return this._callbacks.isAdvancedAllowed && this._callbacks.isAdvancedAllowed() ? HA_TABS : BASE_TABS;
  }

  _rebuildTabs() {
    if (!this._tabsEl) return;
    const tabs = this._tabs();
    if (!tabs.some(([id]) => id === this._tab)) {
      this._tab = "general";
      this._tabIndex = 0;
    }
    this._tabsEl.innerHTML = "";
    tabs.forEach(([id, label], idx) => {
      this._tabsEl.appendChild(
        button({
          text: label,
          variant: "tab",
          active: id === this._tab,
          attrs: { dataset: { tab: id } },
          onClick: () => {
            this._tab = id;
            this._tabIndex = idx;
            this._rowIndex = 0;
            this._pickerRow = null;
            this._zone = "rows";
            this.render();
          },
        })
      );
    });
  }

  configure(callbacks) {
    this._callbacks = callbacks || {};
    this._ensureDom();
  }

  _ensureDom() {
    if (this._built) return;
    this._built = true;
    this.className = "settings-overlay hidden";
    this.setAttribute("role", "dialog");
    this.setAttribute("aria-modal", "true");

    this._statusPill = el("span", { class: "area-pill", id: "settings-status-pill" }, "Home Assistant");
    this._tabsEl = el("aside", { class: "settings-sidebar", id: "settings-tabs" });
    this._rebuildTabs();
    this._contentEl = el("div", { class: "settings-content", id: "settings-content" });
    this._saveBtn = button({ text: "Сохранить и применить", variant: "primary", id: "btn-settings-save", onClick: () => this._save() });
    this._closeBtn = button({ text: "Закрыть", variant: "secondary", id: "btn-settings-close", onClick: () => this.close() });
    this._pickerBackdrop = el("div", { class: "picker-backdrop hidden", id: "settings-picker-backdrop", onClick: (ev) => { if (ev.target === this._pickerBackdrop) this._closePicker(); } });

    this._subtitleEl = el("div", { class: "settings-subtitle" }, "Пульт: ▲/▼ выбор · OK открыть список · ◀ вкладки · Back назад");
    this._shellEl = el("div", { class: "settings-shell" }, [
      el("div", { class: "settings-header" }, [
        el("div", {}, [el("h2", {}, "Настройки Alice TV Камеры"), this._subtitleEl]),
        this._statusPill,
      ]),
      el("div", { class: "settings-body" }, [this._tabsEl, this._contentEl]),
      el("div", { class: "settings-footer", id: "settings-footer" }, [this._saveBtn, this._closeBtn]),
      this._pickerBackdrop,
    ]);
    this.appendChild(this._shellEl);
  }

  async open() {
    this._ensureDom();
    this.isOpen = true;
    this._zone = "rows";
    this._tab = "general";
    this._tabIndex = 0;
    this._rowIndex = 0;
    this._pickerRow = null;
    this._pickerIndex = 0;
    this._haUiState = { filter: "", expandedId: null, probe: null, probing: false, dirty: false, focusSelector: null };
    this._statusPill.textContent = "Home Assistant";
    this._statusPill.classList.remove("dirty");
    this._rebuildTabs();
    this._pickerBackdrop.classList.add("hidden");
    this.classList.remove("hidden");
    this._contentEl.innerHTML = '<div class="setting-group-title">Загрузка настроек…</div>';
    await this.reload();
  }

  async reload() {
    if (!this._callbacks.fetchSettings) return;
    const data = await this._callbacks.fetchSettings();
    if (data) {
      this._data = data;
      if (this.isOpen) this.render();
    }
  }

  close() {
    this._pickerRow = null;
    if (this._pickerBackdrop) this._pickerBackdrop.classList.add("hidden");
    this.isOpen = false;
    this.classList.add("hidden");
    if (this._callbacks.onClosed) this._callbacks.onClosed();
  }

  _openPicker(row) {
    if (!row || !Array.isArray(row.options) || row.options.length === 0) return;
    this._pickerRow = row;
    const curVal = row.getValue ? row.getValue() : undefined;
    const curIdx = row.options.findIndex((o) => o.value === curVal);
    this._pickerIndex = curIdx >= 0 ? curIdx : 0;
    this._zone = "picker";
    this.render();
  }

  _closePicker() { this._pickerRow = null; this._zone = "rows"; this.render(); }

  _renderPicker() {
    if (this._zone !== "picker" || !this._pickerRow) {
      this._pickerBackdrop.classList.add("hidden");
      this._pickerBackdrop.innerHTML = "";
      return;
    }
    renderSettingsPicker({
      backdropEl: this._pickerBackdrop,
      row: this._pickerRow,
      activeIndex: this._pickerIndex,
      onSelect: (val) => { this._pickerRow?.setValue?.(val); this._closePicker(); },
    });
  }

  _markDirty() {
    this._haUiState.dirty = true;
    this._statusPill.textContent = "Есть несохранённые изменения";
    this._statusPill.classList.add("dirty");
  }

  async _save({ keepOpen = false } = {}) {
    if (!this._data || !this._callbacks.saveSettings) return false;
    const g = this._data.general || {};
    const targetArea = g.area_id || this._callbacks.getArea();
    this._statusPill.textContent = "Сохранение…";
    try {
      const res = await this._callbacks.saveSettings(
        { general: { ...g, default_area: targetArea }, cameras: this._data.cameras },
        targetArea
      );
      if (!res) {
        this._statusPill.textContent = "Ошибка сохранения";
        this._callbacks.onToast("Не удалось сохранить настройки");
        return false;
      }
      this._haUiState.dirty = false;
      this._statusPill.classList.remove("dirty");
      this._statusPill.textContent = "Сохранено";
      if (keepOpen) {
        if (res.settings) this._data = res.settings;
        if (this._callbacks.onApplied) this._callbacks.onApplied(res);
        this.render();
        return true;
      }
      this.isOpen = false;
      this.classList.add("hidden");
      if (this._callbacks.onApplied) this._callbacks.onApplied(res);
      else if (this._callbacks.onClosed) this._callbacks.onClosed();
      this._callbacks.onToast("Настройки сохранены в Home Assistant");
      return true;
    } catch (_) {
      this._statusPill.textContent = "Ошибка сети";
      this._callbacks.onToast("Ошибка при сохранении");
      return false;
    }
  }

  render() {
    this._ensureDom();
    Array.from(this._tabsEl.querySelectorAll(".tab-btn")).forEach((btn, idx) => {
      btn.classList.toggle("active", btn.dataset.tab === this._tab);
      btn.classList.toggle("focused", this._zone === "tabs" && idx === this._tabIndex);
    });

    const isNative = Boolean(this._callbacks.isNative && this._callbacks.isNative());
    const isHaTab = this._tab === "ha_config";
    if (this._shellEl) this._shellEl.classList.toggle("ha-wide", isHaTab);
    if (this._subtitleEl) {
      this._subtitleEl.textContent = isHaTab
        ? "Конфигуратор HA: имена, голосовые алиасы, потоки go2rtc, порядок и PTZ · нажмите «Сохранить и применить»"
        : "Пульт: ▲/▼ выбор · OK открыть список · ◀ вкладки · Back назад";
    }
    const onSyncIntents = async () => {
      if (this._haUiState.dirty) {
        const saved = await this._save({ keepOpen: true });
        if (!saved) return;
      }
      this._callbacks.onToast("Синхронизация фраз Алисы…");
      const ok = await this._callbacks.syncIntents();
      this._callbacks.onToast(ok ? "Фразы Алисы синхронизированы" : "Ошибка синхронизации");
    };
    const onRefreshCameras = async () => {
      await this._callbacks.refreshCameras();
      await this.reload();
      this._callbacks.onToast("Список камер обновлён");
    };

    if (isHaTab) {
      this._rowsModel = [];
      renderHaConfigTab({
        container: this._contentEl,
        data: this._data,
        state: this._haUiState,
        onProbeServers: (urls) => this._callbacks.probeServers && this._callbacks.probeServers(urls),
        onRefreshCameras,
        onSyncIntents,
        onDirty: () => this._markDirty(),
        onToast: (msg) => this._callbacks.onToast && this._callbacks.onToast(msg),
        onRerender: () => this.render(),
      });
      this._saveBtn.classList.toggle("focused", this._zone === "footer" && this._footerIndex === 0);
      this._closeBtn.classList.toggle("focused", this._zone === "footer" && this._footerIndex === 1);
      this._renderPicker();
      return;
    }

    this._rowsModel = buildSettingsRows(this._tab, this._data, {
      isNative,
      onViewProfileChange: (v) => this._callbacks.onViewProfileChange?.(v),
      onSyncIntents,
      onRefreshCameras,
      onApkAction: () => {
        this.close();
        if (isNative && window.AliceTvCamerasApp && window.AliceTvCamerasApp.openSettings) {
          window.AliceTvCamerasApp.openSettings();
        } else if (this._callbacks.onOpenInstall) {
          this._callbacks.onOpenInstall();
        }
      },
    });

    const interactiveIndices = [];
    this._rowsModel.forEach((r, idx) => {
      if (r.type !== "group") interactiveIndices.push(idx);
    });
    if (this._rowIndex >= interactiveIndices.length) {
      this._rowIndex = Math.max(0, interactiveIndices.length - 1);
    }

    this._contentEl.innerHTML = "";
    let focusedEl = null;
    this._rowsModel.forEach((row, idx) => {
      if (row.type === "group") {
        this._contentEl.appendChild(el("div", { class: "setting-group-title" }, row.label));
        return;
      }
      const myIdx = interactiveIndices.indexOf(idx);
      const isFocused = (this._zone === "rows" || this._zone === "picker") && myIdx === this._rowIndex;
      const selectable = Boolean(row.options && row.options.length > 0);
      const node = settingRow({
        label: row.label,
        desc: row.desc,
        value: row.value(),
        focused: isFocused,
        selectable,
        onClick: () => {
          this._zone = "rows";
          this._rowIndex = myIdx;
          if (row.run) row.run();
          else if (selectable) this._openPicker(row);
          else this.render();
        },
      });
      if (isFocused) focusedEl = node;
      this._contentEl.appendChild(node);
    });

    this._saveBtn.classList.toggle("focused", this._zone === "footer" && this._footerIndex === 0);
    this._closeBtn.classList.toggle("focused", this._zone === "footer" && this._footerIndex === 1);
    if (focusedEl && typeof focusedEl.scrollIntoView === "function") {
      focusedEl.scrollIntoView({ block: "nearest" });
    }
    this._renderPicker();
  }

  handleKey(k) {
    if (!this.isOpen) return false;
    if (this._zone === "picker" && this._pickerRow) {
      const opts = this._pickerRow.options || [];
      if (k === "Back" || k === "Escape" || k === "ArrowLeft") {
        this._closePicker();
        return true;
      }
      if (!opts.length) {
        this._closePicker();
        return true;
      }
      if (k === "ArrowUp") {
        this._pickerIndex = (this._pickerIndex - 1 + opts.length) % opts.length;
        this._renderPicker();
        return true;
      }
      if (k === "ArrowDown") {
        this._pickerIndex = (this._pickerIndex + 1) % opts.length;
        this._renderPicker();
        return true;
      }
      if (k === "Enter") {
        const chosen = opts[this._pickerIndex];
        if (chosen && this._pickerRow.setValue) {
          this._pickerRow.setValue(chosen.value);
        }
        this._closePicker();
        return true;
      }
      return true;
    }

    const interactiveRows = this._rowsModel.filter((r) => r.type !== "group");
    if (k === "Back" || k === "Escape") return this.close(), true;

    if (this._zone === "tabs") {
      const tabs = this._tabs();
      if (k === "ArrowUp") this._tabIndex = (this._tabIndex + tabs.length - 1) % tabs.length;
      else if (k === "ArrowDown") this._tabIndex = (this._tabIndex + 1) % tabs.length;
      else if ((k === "ArrowRight" || k === "Enter") && interactiveRows.length > 0) {
        this._zone = "rows";
        this._rowIndex = 0;
        return this.render(), true;
      }
      this._tab = tabs[this._tabIndex][0];
      this._rowIndex = 0;
      return this.render(), true;
    }

    if (this._zone === "rows") {
      const row = interactiveRows[this._rowIndex];
      if (k === "ArrowUp") {
        this._rowIndex = Math.max(0, this._rowIndex - 1);
      } else if (k === "ArrowDown") {
        if (this._rowIndex < interactiveRows.length - 1) this._rowIndex += 1;
        else {
          this._zone = "footer";
          this._footerIndex = 0;
        }
      } else if (k === "ArrowLeft") {
        this._zone = "tabs";
      } else if (k === "Enter") {
        if (row && row.run) return row.run(), true;
        if (row && Array.isArray(row.options) && row.options.length > 0) {
          this._openPicker(row);
          return true;
        }
      }
      return this.render(), true;
    }

    if (this._zone === "footer") {
      if (k === "ArrowLeft" || k === "ArrowRight") this._footerIndex = this._footerIndex === 0 ? 1 : 0;
      else if (k === "ArrowUp") {
        this._zone = interactiveRows.length > 0 ? "rows" : "tabs";
        this._rowIndex = Math.max(0, interactiveRows.length - 1);
      } else if (k === "Enter") {
        if (this._footerIndex === 0) this._save();
        else this.close();
        return true;
      }
      this.render();
    }
    return true;
  }
}

defineElement("alice-camera-settings", AliceCameraSettings);
