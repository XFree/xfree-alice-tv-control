"""Нативная сущность обновления Home Assistant для XFree Frigate Mosaic Proxy."""

from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path
import time
from typing import Any

import aiohttp
import yaml
from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_CAMERAS_MOSAIC_URL,
    DATA_CAMERA_MANAGER,
    DEFAULT_CAMERAS_MOSAIC_URL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

MOSAIC_GITHUB_REPO = "XFree/xfree-frigate-mosaic-proxy"
MOSAIC_GITHUB_LATEST_URL = (
    f"https://api.github.com/repos/{MOSAIC_GITHUB_REPO}/releases/latest"
)
MOSAIC_RELEASES_FALLBACK_URL = f"https://github.com/{MOSAIC_GITHUB_REPO}/releases"

# Опрашиваем локальный /api/health каждые 15 минут, а GitHub API — не чаще раза в 30 минут.
SCAN_INTERVAL = timedelta(minutes=15)
_GITHUB_CACHE_TTL_SEC = 1800.0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Регистрирует сущность отслеживания обновлений XFree Frigate Mosaic Proxy."""
    async_add_entities([MosaicProxyUpdateEntity(hass, entry)], update_before_add=True)


class MosaicProxyUpdateEntity(UpdateEntity):
    """Отображает установленную и последнюю версию XFree Frigate Mosaic Proxy на экране Обновления HA."""

    _attr_has_entity_name = False
    _attr_name = "XFree Frigate Mosaic Proxy"
    _attr_title = "XFree Frigate Mosaic Proxy"
    _attr_icon = "mdi:view-grid-plus"
    _attr_supported_features = UpdateEntityFeature.RELEASE_NOTES

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_xfree_mosaic_proxy_update"
        self._attr_installed_version: str | None = None
        self._attr_latest_version: str | None = None
        self._attr_release_url: str | None = MOSAIC_RELEASES_FALLBACK_URL
        self._attr_release_summary: str | None = None
        self._attr_available: bool = True
        self._release_notes: str | None = None
        self._github_checked_at: float = 0.0
        self._github_etag: str | None = None
        self._extra_attrs: dict[str, Any] = {}

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._extra_attrs

    def _resolve_mosaic_url(self) -> str:
        """Возвращает актуальный URL прокси мозаики из менеджера камер или настроек."""
        mgr = self.hass.data.get(DOMAIN, {}).get(DATA_CAMERA_MANAGER)
        url = getattr(mgr, "mosaic_url", None) if mgr is not None else None
        if not url:
            url = self._entry.options.get(
                CONF_CAMERAS_MOSAIC_URL, DEFAULT_CAMERAS_MOSAIC_URL
            )
        return str(url or "").strip().rstrip("/")

    async def async_release_notes(self) -> str | None:
        """Возвращает полный Markdown-текст релиза для диалога обновления HA."""
        return self._release_notes

    async def async_update(self) -> None:
        """Опрашивает локальный /api/health прокси и (с кэшем) последний релиз GitHub."""
        mosaic_url = self._resolve_mosaic_url()
        if not mosaic_url:
            self._attr_available = False
            self._attr_installed_version = None
            return

        session = async_get_clientsession(self.hass)
        health_ok = await self._fetch_local_health(session, mosaic_url)
        self._attr_available = health_ok
        if not health_ok:
            return

        now = time.monotonic()
        if (
            self._attr_latest_version is None
            or (now - self._github_checked_at) >= _GITHUB_CACHE_TTL_SEC
        ):
            await self._fetch_github_latest(session)

    async def _fetch_local_health(
        self, session: aiohttp.ClientSession, mosaic_url: str
    ) -> bool:
        """Читает текущую версию и состояние из GET {mosaic_url}/api/health."""
        try:
            async with session.get(
                f"{mosaic_url}/api/health",
                timeout=aiohttp.ClientTimeout(total=6),
            ) as resp:
                if resp.status not in (200, 503):
                    return False
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.debug("Mosaic proxy health check failed (%s): %s", mosaic_url, err)
            return False

        raw_ver = str(data.get("version") or "").strip().lstrip("v")
        # Старые сборки (<0.1.6) не отдавали поле version — помечаем как 0.1.5-legacy,
        # чтобы HA корректно показал доступное обновление.
        self._attr_installed_version = raw_ver if raw_ver and raw_ver != "unknown" else "0.1.5"

        hw = data.get("hw_accel") if isinstance(data.get("hw_accel"), dict) else {}
        self._extra_attrs = {
            "mosaic_url": mosaic_url,
            "composer_state": data.get("composer_state"),
            "online_cameras": data.get("online_cameras"),
            "offline_cameras": data.get("offline_cameras") or [],
            "hw_backend": hw.get("backend"),
            "uptime_sec": data.get("uptime_sec"),
        }
        return True

    async def _async_read_github_token(self) -> str:
        """Читает опциональный GitHub-токен из options или HA secrets.yaml (server-side only)."""
        opt_tok = str(self._entry.options.get("mosaic_github_token") or "").strip()
        if opt_tok:
            return opt_tok
        secrets_path = Path(self.hass.config.path("secrets.yaml"))

        def _read_sync() -> str:
            if not secrets_path.is_file():
                return ""
            try:
                data = yaml.safe_load(secrets_path.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                return ""
            if not isinstance(data, dict):
                return ""
            for key in ("mosaic_github_token", "github_token"):
                val = str(data.get(key) or "").strip()
                if val:
                    return val
            return ""

        return await self.hass.async_add_executor_job(_read_sync)

    async def _fetch_github_latest(self, session: aiohttp.ClientSession) -> None:
        """Получает последний релиз XFree/xfree-frigate-mosaic-proxy с GitHub API."""
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "alice-tv-control-ha",
        }
        token = await self._async_read_github_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if self._github_etag:
            headers["If-None-Match"] = self._github_etag
        try:
            async with session.get(
                MOSAIC_GITHUB_LATEST_URL,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                self._github_checked_at = time.monotonic()
                if resp.status == 304:
                    return
                if resp.status != 200:
                    _LOGGER.debug(
                        "GitHub latest release check HTTP %s for %s",
                        resp.status,
                        MOSAIC_GITHUB_REPO,
                    )
                    return
                if etag := resp.headers.get("ETag"):
                    self._github_etag = etag
                payload = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.debug("GitHub latest release check failed: %s", err)
            return

        tag = str(payload.get("tag_name") or "").strip().lstrip("v")
        if tag:
            self._attr_latest_version = tag
        html_url = str(payload.get("html_url") or "").strip()
        if html_url:
            self._attr_release_url = html_url
        body = str(payload.get("body") or "").strip()
        if body:
            self._release_notes = body
            self._attr_release_summary = (
                body[:237].rstrip() + "..." if len(body) > 240 else body
            )
