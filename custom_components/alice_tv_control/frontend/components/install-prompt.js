import { BaseLightElement, defineElement } from "../core/wc.js";
import { button, el } from "../ui/primitives.js";

export class AliceInstallPrompt extends BaseLightElement {
  constructor() {
    super();
    this.isOpen = false;
    this._focusIdx = 0;
    this._apkUrl = "/api/alice_tv_control/app.apk";
    this._apkDirectUrl = "";
    this._apkQrUrl = "/api/alice_tv_control/apk_qr.svg";
    this._deepLinkUrl = "alicecam://open";
    this._onClosed = null;
    this._built = false;
  }

  configure({ apkUrl, deepLinkUrl, onClosed }) {
    if (apkUrl) this._apkUrl = apkUrl;
    if (deepLinkUrl) this._deepLinkUrl = deepLinkUrl;
    this._onClosed = onClosed;
    this._ensureDom();
  }

  _ensureDom() {
    if (this._built) return;
    this._built = true;
    this.className = "install-overlay hidden";
    this.setAttribute("role", "dialog");
    this.setAttribute("aria-modal", "true");

    this._btnApk = button({
      text: "Скачать и установить APK",
      variant: "primary",
      id: "btn-install-apk",
      href: this._apkUrl,
      download: "alice-tv-cameras.apk",
      focused: true,
    });
    this._btnNative = button({
      text: "Открыть в приложении",
      variant: "secondary",
      id: "btn-open-native",
      href: this._deepLinkUrl,
    });
    this._btnBrowser = button({
      text: "Продолжить в браузере",
      variant: "secondary",
      id: "btn-continue-browser",
      onClick: () => this.close(),
    });

    this._qrImg = el("img", {
      class: "install-qr-img",
      src: this._apkQrUrl,
      alt: "QR APK",
    });
    this._directLink = el(
      "a",
      {
        class: "install-direct-link",
        href: this._apkDirectUrl || this._apkUrl,
        target: "_blank",
        rel: "noopener",
      },
      this._apkDirectUrl || "GitHub Releases APK"
    );
    this._qrRow = el("div", { class: "install-qr-row" }, [
      this._qrImg,
      el("div", { class: "install-qr-meta" }, [
        el(
          "div",
          { class: "install-qr-label" },
          "Отсканируйте телефоном или откройте ссылку в Downloader на Android TV:"
        ),
        this._directLink,
      ]),
    ]);

    this.appendChild(
      el("div", { class: "install-card" }, [
        el("div", { class: "install-badge" }, "Android TV / Приставка"),
        el("h1", {}, "Установить приложение «Alice TV Камеры»?"),
        el(
          "p",
          {},
          "Похоже, вы открыли камеры в обычном браузере. В нативном приложении нет адресной строки, полностью работают кнопки пульта (включая PTZ) и поддерживается запуск голосом через Алису."
        ),
        this._qrRow,
        el("div", { class: "install-actions" }, [this._btnApk, this._btnNative, this._btnBrowser]),
        el("div", { class: "install-hint" }, "Пульт: ◀ / ▶ выбор кнопки · OK подтвердить · Back продолжить в браузере"),
      ])
    );
  }

  updateLinks({ apkUrl, apkDirectUrl, apkQrUrl, deepLinkUrl }) {
    this._ensureDom();
    if (apkUrl) {
      this._apkUrl = apkUrl;
      this._btnApk.href = apkUrl;
    }
    if (apkDirectUrl !== undefined) {
      this._apkDirectUrl = apkDirectUrl;
    }
    if (apkQrUrl) {
      this._apkQrUrl = apkQrUrl;
      this._qrImg.src = apkQrUrl;
    }
    const linkTarget = this._apkDirectUrl || this._apkUrl;
    if (linkTarget) {
      this._directLink.href = linkTarget;
      this._directLink.textContent = this._apkDirectUrl || "Скачать APK";
    }
    if (deepLinkUrl) {
      this._deepLinkUrl = deepLinkUrl;
      this._btnNative.href = deepLinkUrl;
    }
  }

  open() {
    this._ensureDom();
    this.isOpen = true;
    this._focusIdx = 0;
    this.classList.remove("hidden");
    this._updateFocus();
  }

  close() {
    this.isOpen = false;
    this.classList.add("hidden");
    if (this._onClosed) this._onClosed();
  }

  _buttons() {
    return [this._btnApk, this._btnNative, this._btnBrowser];
  }

  _updateFocus() {
    this._buttons().forEach((b, i) => b.classList.toggle("focused", i === this._focusIdx));
  }

  handleKey(k) {
    if (!this.isOpen) return false;
    if (k === "ArrowLeft" || k === "ArrowUp") {
      this._focusIdx = (this._focusIdx + 2) % 3;
      this._updateFocus();
    } else if (k === "ArrowRight" || k === "ArrowDown") {
      this._focusIdx = (this._focusIdx + 1) % 3;
      this._updateFocus();
    } else if (k === "Enter") {
      this._buttons()[this._focusIdx].click();
    } else if (k === "Back" || k === "Escape") {
      this.close();
    }
    return true;
  }
}

defineElement("alice-install-prompt", AliceInstallPrompt);
