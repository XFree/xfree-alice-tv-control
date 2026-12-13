/**
 * Base Light-DOM Custom Element helpers and lifecycle resource cleanup.
 * Mirrors XFree UI architecture (no external runtime dependencies).
 */

export function defineElement(tag, Klass) {
  if (typeof customElements === "undefined" || customElements.get(tag)) {
    return tag;
  }
  customElements.define(tag, Klass);
  return tag;
}

export class BaseLightElement extends HTMLElement {
  connectedCallback() {
    this._connected = true;
    if (this._dirty) {
      this.paint();
    }
  }

  disconnectedCallback() {
    this._connected = false;
    this.cleanupResources();
  }

  addTimer(id) {
    if (id == null) return id;
    if (!this._timers) this._timers = new Set();
    this._timers.add(id);
    return id;
  }

  removeTimer(id) {
    if (id == null) return;
    clearTimeout(id);
    clearInterval(id);
    if (this._timers) this._timers.delete(id);
  }

  clearTimers() {
    if (!this._timers) return;
    this._timers.forEach((id) => {
      clearTimeout(id);
      clearInterval(id);
    });
    this._timers.clear();
  }

  listen(target, type, handler, options) {
    if (!target || typeof target.addEventListener !== "function") return;
    target.addEventListener(type, handler, options);
    if (!this._listeners) this._listeners = [];
    this._listeners.push([target, type, handler, options]);
  }

  createAbortSignal() {
    if (typeof AbortController !== "function") return null;
    if (!this._abort || this._abort.signal.aborted) {
      this._abort = new AbortController();
    }
    return this._abort.signal;
  }

  cleanupResources() {
    this.clearTimers();
    if (this._listeners) {
      this._listeners.forEach(([target, type, handler, options]) => {
        if (target && typeof target.removeEventListener === "function") {
          target.removeEventListener(type, handler, options);
        }
      });
      this._listeners.length = 0;
    }
    if (this._abort) {
      this._abort.abort();
      this._abort = null;
    }
  }

  requestPaint() {
    this._dirty = true;
    if (this._connected || this.isConnected) {
      this.paint();
    }
  }

  paint() {
    this._dirty = false;
    this.render();
  }

  render() {}
}
