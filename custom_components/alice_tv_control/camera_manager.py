"""Runtime Frigate camera manager, PTZ auto-return, SSE hub, and voice dispatcher."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import time
from typing import Any
from urllib.parse import quote
import yaml

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .adapters import TargetTV
from .camera_ptz_zoom import (
    ZOOM_ACTIVE_THRESHOLD,
    PtzZoomTracker,
    compute_hi3510_speed,
    compute_scaled_step_seconds,
    compute_scaled_velocity,
)
from .cameras import (
    CAMERA_ID_RE,
    CameraActivitySignal,
    CameraIntentScenario,
    CameraRecord,
    CameraVoiceCommand,
    PtzPresetSpec,
    RoomViewerState,
    build_camera_intent_scenarios,
    build_deep_link,
    build_transport_plan,
    derive_frigate_companion_urls,
    detect_local_lan_ip,
    encode_snapshot_frame,
    format_camera_help_reply,
    format_camera_presets_reply,
    format_camera_voice_reply,
    has_external_webrtc_candidates,
    merge_settings_into_options,
    normalize_grid_layout,
    normalize_grid_mode,
    normalize_session_id,
    parse_frigate_cameras,
    sort_sensor_prefixes,
)
from .const import (
    CAM_ACT_CAST_TO_TV,
    CAM_ACT_CLOSE,
    CAM_ACT_FOCUS_CAMERA,
    CAM_ACT_HELP,
    CAM_ACT_NEXT,
    CAM_ACT_PREV,
    CAM_ACT_PTZ_HOLD_TOGGLE,
    CAM_ACT_PTZ_HOME,
    CAM_ACT_PTZ_LIST_PRESETS,
    CAM_ACT_PTZ_MOVE,
    CAM_ACT_PTZ_PRESET,
    CAM_ACT_PTZ_STOP,
    CAM_ACT_PTZ_TRACK_OFF,
    CAM_ACT_PTZ_TRACK_ON,
    CAM_ACT_PTZ_ZOOM,
    CAM_ACT_PTZ_FOCUS,
    CAM_ACT_QUALITY,
    CAM_ACT_REFRESH,
    CAM_ACT_SELECT_CAMERA,
    CAM_ACT_SHOW_GRID,
    CMD_POWER_ON,
    CONF_CAMERAS_ACCESS_TOKEN,
    CONF_CAMERAS_ALIASES,
    CONF_CAMERAS_ALLOW_LAN_NO_AUTH,
    CONF_CAMERAS_APK_URL,
    CONF_CAMERAS_APP_URI,
    CONF_CAMERAS_DEFAULT_AREA,
    CONF_CAMERAS_ENABLED,
    CONF_CAMERAS_FILL_IDLE_SLOTS,
    CONF_CAMERAS_FULLSCREEN_QUALITY,
    CONF_CAMERAS_GRID_FPS,
    CONF_CAMERAS_GRID_LAYOUT,
    CONF_CAMERAS_GRID_MODE,
    CONF_CAMERAS_HIDE_DISABLED,
    CONF_CAMERAS_LIVE_HOLD_SECONDS,
    CONF_CAMERAS_LIVE_ROTATION_SECONDS,
    CONF_CAMERAS_MAX_LIVE_STREAMS,
    CONF_CAMERAS_MOSAIC_URL,
    CONF_CAMERAS_PAIRED_DEVICES,
    CONF_CAMERAS_PTZ_CONFIG,
    CONF_CAMERAS_PTZ_STEP_SECONDS,
    CONF_CAMERAS_PTZ_ZOOM_SCALING,
    CONF_CAMERAS_SIDEBAR_PANEL,
    CONF_CAMERAS_VOICE_RESPONSES,
    CONF_FALLBACK_AREA_ID,
    CONF_FRIGATE_URL,
    CONF_GO2RTC_URL,
    CONF_MANUAL_BINDINGS,
    CONF_AUTO_BIND_BY_AREA,
    DANGEROUS_ASECAM_PRESETS,
    DEFAULT_CAMERAS_ALLOW_LAN_NO_AUTH,
    DEFAULT_CAMERAS_APK_URL,
    DEFAULT_CAMERAS_APP_URI,
    DEFAULT_CAMERAS_ENABLED,
    DEFAULT_CAMERAS_FILL_IDLE_SLOTS,
    DEFAULT_CAMERAS_FULLSCREEN_QUALITY,
    DEFAULT_CAMERAS_GRID_FPS,
    DEFAULT_CAMERAS_GRID_LAYOUT,
    DEFAULT_CAMERAS_GRID_MODE,
    DEFAULT_CAMERAS_HIDE_DISABLED,
    DEFAULT_CAMERAS_LIVE_HOLD_SECONDS,
    DEFAULT_CAMERAS_LIVE_ROTATION_SECONDS,
    DEFAULT_CAMERAS_MAX_LIVE_STREAMS,
    DEFAULT_CAMERAS_MOSAIC_URL,
    DEFAULT_CAMERAS_PTZ_STEP_SECONDS,
    DEFAULT_CAMERAS_PTZ_ZOOM_SCALING,
    DEFAULT_CAMERAS_SIDEBAR_PANEL,
    DEFAULT_CAMERAS_VOICE_RESPONSES,
    DEFAULT_FRIGATE_URL,
    DEFAULT_GO2RTC_URL,
    DATA_SKIP_NEXT_RELOAD,
    DOMAIN,
    GRID_MODE_MOSAIC,
    GRID_MODE_SNAPSHOTS,
    PLATFORM_ANDROID_TV,
    PTZ_MANUAL_WATCHDOG_SECONDS,
)
from .discovery import discover_room_media
from .pairing import (
    AuthResult,
    PairingStore,
    PendingTvPairing,
    authorize_request,
    build_pair_deep_link,
)
from .router import resolve_target_tv

_LOGGER = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 30.0
_SESSION_IDLE_TTL_SECONDS = 3600.0


def discover_frigate_entry_url(hass: Any) -> str:
    """Return the first configured Frigate URL from HA's frigate config entries, or ''."""
    entries_mgr = getattr(hass, "config_entries", None)
    if entries_mgr is None or not hasattr(entries_mgr, "async_entries"):
        return ""
    try:
        for entry in entries_mgr.async_entries("frigate"):
            data = getattr(entry, "data", None) or {}
            raw = str(data.get("url") or "").strip().rstrip("/")
            if raw.startswith(("http://", "https://")):
                return raw
    except Exception:  # noqa: BLE001
        return ""
    return ""


async def async_probe_mosaic_proxy(
    hass: Any,
    candidates: Sequence[str],
    timeout: float = 1.5,
) -> str:
    """Probe candidate mosaic proxy base URLs via `/api/health` and return the first healthy one."""
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in candidates:
        cand = str(raw or "").strip().rstrip("/")
        if cand and cand.startswith(("http://", "https://")) and cand not in seen:
            seen.add(cand)
            normalized.append(cand)
    if not normalized:
        return ""
    session = async_get_clientsession(hass)
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    for cand in normalized:
        try:
            async with session.get(
                f"{cand}/api/health", timeout=client_timeout
            ) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    if isinstance(data, dict):
                        return cand
        except Exception:  # noqa: BLE001
            continue
    return ""


def _strip_udp_candidates(sdp_text: str) -> str:
    """Remove UDP ICE candidates so WebRTC peers negotiate ICE-TCP without Wi-Fi UDP drops."""
    sep = "\r\n" if "\r\n" in sdp_text else "\n"
    filtered = [
        line
        for line in sdp_text.splitlines()
        if not (line.startswith("a=candidate:") and " udp " in line.lower())
    ]
    trailing = sep if sdp_text.endswith(("\r", "\n")) else ""
    return sep.join(filtered) + trailing


def _prefer_tcp_candidates(sdp_text: str) -> str:
    """Drop UDP ICE candidates when passive ICE-TCP candidates are present."""
    has_tcp = any(
        line.startswith("a=candidate:") and " tcp " in line.lower()
        for line in sdp_text.splitlines()
    )
    return _strip_udp_candidates(sdp_text) if has_tcp else sdp_text


def _merge_ice_candidates(sdp_text: str, candidates: list[str]) -> str:
    """Вклеивает собранные через WS ICE-кандидаты в SDP answer без дубликатов."""
    if not candidates:
        return sdp_text
    sep = "\r\n" if "\r\n" in sdp_text else "\n"
    lines = sdp_text.splitlines()
    existing = set(lines)
    added: list[str] = []
    for raw in candidates:
        cand = str(raw or "").strip()
        if not cand:
            continue
        line = cand if cand.startswith("a=") else f"a={cand}"
        if line not in existing:
            existing.add(line)
            added.append(line)
    if not added:
        return sdp_text
    insert_at = len(lines)
    for idx, line in enumerate(lines):
        if line.strip() == "a=end-of-candidates":
            insert_at = idx
            break
    merged = lines[:insert_at] + added + lines[insert_at:]
    trailing = sep if sdp_text.endswith(("\r", "\n")) else ""
    return sep.join(merged) + trailing


async def _exchange_webrtc_via_ws(
    session: aiohttp.ClientSession,
    base_url: str,
    stream: str,
    offer_sdp: str,
    *,
    answer_timeout: float = 4.0,
    gather_timeout: float = 0.35,
    idle_after_cand: float = 0.09,
) -> tuple[int, str] | None:
    """Быстрый WebRTC-сигналинг через /api/ws go2rtc (убирает 5 с таймаут HTTP POST)."""
    ws_url = f"{base_url.rstrip('/')}/api/ws?src={quote(stream, safe='')}"
    try:
        async with session.ws_connect(ws_url, timeout=5.0) as ws:
            await ws.send_json({"type": "webrtc/offer", "value": offer_sdp})
            answer: str | None = None
            candidates: list[str] = []
            start_ts = time.monotonic()
            answer_ts: float | None = None
            last_cand_ts: float | None = None

            while True:
                now = time.monotonic()
                if answer is None:
                    rem = (start_ts + answer_timeout) - now
                else:
                    hard_rem = (answer_ts + gather_timeout) - now
                    if last_cand_ts is not None:
                        rem = min(hard_rem, (last_cand_ts + idle_after_cand) - now)
                    else:
                        rem = hard_rem
                if rem <= 0:
                    break
                try:
                    msg = await ws.receive(timeout=rem)
                except asyncio.TimeoutError:
                    break
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                try:
                    data = json.loads(msg.data)
                except Exception:  # noqa: BLE001
                    continue
                if not isinstance(data, dict):
                    continue
                mtype = data.get("type")
                val = str(data.get("value") or "")
                if mtype == "webrtc/answer" and val:
                    answer = val
                    answer_ts = time.monotonic()
                elif mtype == "webrtc/candidate":
                    if val:
                        candidates.append(val)
                        last_cand_ts = time.monotonic()
                    elif answer is not None:
                        break
                elif mtype == "error":
                    return (404 if "not found" in val.lower() else 502), val
            if answer:
                return 201, _merge_ice_candidates(answer, candidates)
            return None
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("go2rtc WS WebRTC exchange fallback for %s: %s", stream, err)
        return None


@dataclass(slots=True, eq=False)
class _WsClient:
    """Single connected WebSocket client (browser tab / HA panel / Android TV APK)."""

    session_id: str
    area_id: str
    ctrl_q: asyncio.Queue[dict[str, Any]] = field(
        default_factory=lambda: asyncio.Queue(maxsize=32)
    )
    frame_q: asyncio.Queue[bytes] = field(
        default_factory=lambda: asyncio.Queue(maxsize=12)
    )
    wanted_cameras: set[str] = field(default_factory=set)


class AliceCameraManager:
    """Coordinates Frigate discovery, per-room SSE state, PTZ, and TV launching."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        *,
        wake_fn: Callable[[HomeAssistant, ConfigEntry, TargetTV, str], Awaitable[None]],
        announce_fn: Callable[[HomeAssistant, str | None, str], Awaitable[None]],
        manual_bindings_fn: Callable[[HomeAssistant, ConfigEntry], dict[str, TargetTV]],
        panel_sync_fn: Callable[[bool], Awaitable[None]] | None = None,
        help_catalog_fn: Callable[[], Awaitable[dict[str, Any]]] | None = None,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self._wake_fn = wake_fn
        self._announce_fn = announce_fn
        self._manual_bindings_fn = manual_bindings_fn
        self._panel_sync_fn = panel_sync_fn
        self._help_catalog_fn = help_catalog_fn

        self._cameras: list[CameraRecord] = []
        self._all_cameras: list[CameraRecord] = []
        self._go2rtc_streams: list[str] = []
        self._frigate_external_webrtc: bool = False
        self._frigate_webrtc_candidates: list[str] = []
        self._mosaic_external_webrtc: bool = False
        self._mosaic_webrtc_mode: str = "lan_only"
        self._scenarios: list[CameraIntentScenario] = []
        self._last_refresh_mono: float = 0.0
        self._last_error: str | None = None
        self._refresh_lock = asyncio.Lock()

        self._sessions: dict[str, RoomViewerState] = {}
        self._room_states = self._sessions
        self._subscribers: dict[str, set[asyncio.Queue[tuple[str, dict[str, Any]]]]] = {}
        self._ws_clients_by_session: dict[str, set[_WsClient]] = {}
        self._all_ws_clients: set[_WsClient] = set()
        self._snapshot_hub_task: asyncio.Task[None] | None = None
        self._ptz_dispatch_tasks: dict[str, asyncio.Task[None]] = {}
        self._ptz_stop_tasks: dict[str, asyncio.Task[None]] = {}
        self._ptz_active_motion: dict[str, tuple[str, str]] = {}
        self._ptz_extend_requested: set[str] = set()
        self._auto_return_tasks: dict[str, asyncio.Task[None]] = {}
        self._return_deadlines: dict[str, float] = {}
        self._hold_return_by_camera: dict[str, bool] = {}
        self._ptz_last_broadcast_mono: dict[str, float] = {}
        self._zoom_tracker = PtzZoomTracker()
        self._ptz_active_onvif: set[str] = set()
        self._ptz_active_hi3510: set[str] = set()
        self._ptz_active_focus: set[str] = set()
        self._zoom_poll_tasks: dict[str, asyncio.Task[None]] = {}

        self._activity_signals: dict[str, CameraActivitySignal] = {}
        self._sensor_map: dict[str, tuple[str, str]] = {}
        self._cam_sensors: dict[str, dict[str, set[str]]] = {}
        self._unsub_state_listener: Callable[[], None] | None = None
        self._last_live_by_session: dict[str, tuple[list[str], dict[str, str]]] = {}
        self._focused_camera_by_session: dict[str, str] = {}
        self._vision_overlay_by_session: dict[str, tuple[float, dict[str, Any]]] = {}
        self.pairing = PairingStore()

    @property
    def cameras(self) -> tuple[CameraRecord, ...]:
        """Публичный неизменяемый список обнаруженных камер Frigate."""
        return tuple(self._cameras)

    @property
    def enabled(self) -> bool:
        return bool(self.entry.options.get(CONF_CAMERAS_ENABLED, DEFAULT_CAMERAS_ENABLED))

    @property
    def frigate_url(self) -> str:
        configured = (
            str(self.entry.options.get(CONF_FRIGATE_URL, DEFAULT_FRIGATE_URL))
            .strip()
            .rstrip("/")
        )
        if configured:
            return configured
        return discover_frigate_entry_url(self.hass)

    @property
    def go2rtc_url(self) -> str:
        configured = (
            str(self.entry.options.get(CONF_GO2RTC_URL, DEFAULT_GO2RTC_URL))
            .strip()
            .rstrip("/")
        )
        if configured:
            return configured
        frigate = self.frigate_url
        return derive_frigate_companion_urls(frigate)[0] if frigate else ""

    @property
    def mosaic_url(self) -> str:
        if CONF_CAMERAS_MOSAIC_URL in self.entry.options:
            return (
                str(self.entry.options.get(CONF_CAMERAS_MOSAIC_URL) or "")
                .strip()
                .rstrip("/")
            )
        # Preserve legacy pre-v0.7.0 entries where grid_mode='mosaic' without explicit mosaic_url
        if (
            normalize_grid_mode(
                self.entry.options.get(CONF_CAMERAS_GRID_MODE, DEFAULT_CAMERAS_GRID_MODE)
            )
            == GRID_MODE_MOSAIC
            and self.frigate_url
        ):
            return derive_frigate_companion_urls(self.frigate_url)[1]
        return ""

    @property
    def hide_disabled(self) -> bool:
        return bool(
            self.entry.options.get(CONF_CAMERAS_HIDE_DISABLED, DEFAULT_CAMERAS_HIDE_DISABLED)
        )

    @property
    def voice_responses(self) -> bool:
        return bool(
            self.entry.options.get(
                CONF_CAMERAS_VOICE_RESPONSES, DEFAULT_CAMERAS_VOICE_RESPONSES
            )
        )

    @property
    def app_uri(self) -> str:
        return str(self.entry.options.get(CONF_CAMERAS_APP_URI, DEFAULT_CAMERAS_APP_URI)).strip()

    @property
    def apk_url(self) -> str:
        return str(self.entry.options.get(CONF_CAMERAS_APK_URL, DEFAULT_CAMERAS_APK_URL)).strip()

    @property
    def allow_lan_no_auth(self) -> bool:
        return bool(
            self.entry.options.get(
                CONF_CAMERAS_ALLOW_LAN_NO_AUTH, DEFAULT_CAMERAS_ALLOW_LAN_NO_AUTH
            )
        )

    @property
    def access_token(self) -> str:
        return str(self.entry.options.get(CONF_CAMERAS_ACCESS_TOKEN) or "").strip()

    @property
    def paired_devices(self) -> dict[str, dict[str, Any]]:
        raw = self.entry.options.get(CONF_CAMERAS_PAIRED_DEVICES)
        if not isinstance(raw, Mapping):
            return {}
        out: dict[str, dict[str, Any]] = {}
        for dev_id, rec in raw.items():
            if isinstance(rec, Mapping):
                out[str(dev_id)] = dict(rec)
        return out

    def authorize_http_request(
        self,
        remote_ip: str | None,
        token: str | None,
        headers: Mapping[str, str] | None = None,
    ) -> AuthResult:
        return authorize_request(
            remote_ip,
            token,
            self.access_token,
            self.paired_devices,
            allow_lan_no_auth=self.allow_lan_no_auth,
            headers=headers,
            panel_session_tokens=self.pairing.active_panel_tokens(),
        )

    async def async_add_paired_device(
        self, device_id: str, record: dict[str, Any]
    ) -> None:
        new_opts = dict(self.entry.options)
        devices = dict(self.paired_devices)
        devices[str(device_id)] = dict(record)
        new_opts[CONF_CAMERAS_PAIRED_DEVICES] = devices
        self.hass.data.setdefault(DOMAIN, {})[DATA_SKIP_NEXT_RELOAD] = True
        self.hass.config_entries.async_update_entry(self.entry, options=new_opts)

    async def async_revoke_paired_device(self, device_id: str) -> bool:
        devices = dict(self.paired_devices)
        if str(device_id) not in devices:
            return False
        devices.pop(str(device_id), None)
        new_opts = dict(self.entry.options)
        new_opts[CONF_CAMERAS_PAIRED_DEVICES] = devices
        self.hass.data.setdefault(DOMAIN, {})[DATA_SKIP_NEXT_RELOAD] = True
        self.hass.config_entries.async_update_entry(self.entry, options=new_opts)
        return True

    async def async_notify_pending_pairing(self, pending: PendingTvPairing) -> None:
        try:
            await self.hass.services.async_call(
                "persistent_notification",
                "create",
                service_data={
                    "notification_id": f"alice_tv_pair_{pending.code_digits}",
                    "title": f"Alice TV: запрос привязки экрана ({pending.code_display})",
                    "message": (
                        f"Устройство **{pending.device_name}** (`{pending.remote_ip or 'LAN'}`) "
                        f"запрашивает доступ к камерам.\n\n"
                        f"Код на экране ТВ: **`{pending.code_display}`**\n\n"
                        "Чтобы подтвердить и назначить комнату: *Настройки → Устройства и службы → "
                        "Alice TV Control → Настроить → Подключённые экраны и привязка → Подтвердить код с ТВ*."
                    ),
                },
                blocking=False,
            )
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Failed to create pairing notification", exc_info=True)

    async def async_dismiss_pairing_notification(self, code_digits: str) -> None:
        clean = "".join(ch for ch in str(code_digits or "") if ch.isdigit())
        if not clean:
            return
        try:
            await self.hass.services.async_call(
                "persistent_notification",
                "dismiss",
                service_data={"notification_id": f"alice_tv_pair_{clean}"},
                blocking=False,
            )
        except Exception:  # noqa: BLE001
            pass

    @property
    def ptz_step_seconds(self) -> float:
        try:
            return max(
                0.1,
                min(
                    2.0,
                    round(
                        float(
                            self.entry.options.get(
                                CONF_CAMERAS_PTZ_STEP_SECONDS,
                                DEFAULT_CAMERAS_PTZ_STEP_SECONDS,
                            )
                        ),
                        2,
                    ),
                ),
            )
        except (TypeError, ValueError):
            return DEFAULT_CAMERAS_PTZ_STEP_SECONDS

    @property
    def ptz_zoom_scaling(self) -> bool:
        return bool(
            self.entry.options.get(
                CONF_CAMERAS_PTZ_ZOOM_SCALING, DEFAULT_CAMERAS_PTZ_ZOOM_SCALING
            )
        )

    @property
    def default_fullscreen_quality(self) -> str:
        val = str(
            self.entry.options.get(
                CONF_CAMERAS_FULLSCREEN_QUALITY, DEFAULT_CAMERAS_FULLSCREEN_QUALITY
            )
        ).strip().lower()
        return "sub" if val == "sub" else "main"

    @property
    def grid_mode(self) -> str:
        mode = normalize_grid_mode(
            self.entry.options.get(CONF_CAMERAS_GRID_MODE, DEFAULT_CAMERAS_GRID_MODE)
        )
        if mode == GRID_MODE_MOSAIC and not self.mosaic_url:
            return GRID_MODE_SNAPSHOTS
        return mode

    @property
    def grid_layout(self) -> str:
        return normalize_grid_layout(
            self.entry.options.get(CONF_CAMERAS_GRID_LAYOUT, DEFAULT_CAMERAS_GRID_LAYOUT)
        )

    @property
    def grid_fps(self) -> float:
        try:
            return max(
                0.5,
                min(
                    5.0,
                    float(self.entry.options.get(CONF_CAMERAS_GRID_FPS, DEFAULT_CAMERAS_GRID_FPS)),
                ),
            )
        except (TypeError, ValueError):
            return DEFAULT_CAMERAS_GRID_FPS

    @property
    def max_live_streams(self) -> int:
        try:
            return max(
                1,
                min(
                    4,
                    int(
                        self.entry.options.get(
                            CONF_CAMERAS_MAX_LIVE_STREAMS, DEFAULT_CAMERAS_MAX_LIVE_STREAMS
                        )
                    ),
                ),
            )
        except (TypeError, ValueError):
            return DEFAULT_CAMERAS_MAX_LIVE_STREAMS

    @property
    def live_hold_seconds(self) -> int:
        try:
            return max(
                5,
                min(
                    120,
                    int(
                        self.entry.options.get(
                            CONF_CAMERAS_LIVE_HOLD_SECONDS, DEFAULT_CAMERAS_LIVE_HOLD_SECONDS
                        )
                    ),
                ),
            )
        except (TypeError, ValueError):
            return DEFAULT_CAMERAS_LIVE_HOLD_SECONDS

    @property
    def live_rotation_seconds(self) -> int:
        try:
            return max(
                5,
                min(
                    120,
                    int(
                        self.entry.options.get(
                            CONF_CAMERAS_LIVE_ROTATION_SECONDS,
                            DEFAULT_CAMERAS_LIVE_ROTATION_SECONDS,
                        )
                    ),
                ),
            )
        except (TypeError, ValueError):
            return DEFAULT_CAMERAS_LIVE_ROTATION_SECONDS

    @property
    def fill_idle_slots(self) -> bool:
        return bool(
            self.entry.options.get(
                CONF_CAMERAS_FILL_IDLE_SLOTS, DEFAULT_CAMERAS_FILL_IDLE_SLOTS
            )
        )

    @property
    def sidebar_panel_enabled(self) -> bool:
        return bool(
            self.entry.options.get(
                CONF_CAMERAS_SIDEBAR_PANEL, DEFAULT_CAMERAS_SIDEBAR_PANEL
            )
        )

    def default_area_id(self) -> str:
        configured = str(self.entry.options.get(CONF_CAMERAS_DEFAULT_AREA) or "").strip()
        if configured:
            return configured
        fallback = str(self.entry.options.get(CONF_FALLBACK_AREA_ID) or "").strip()
        if fallback:
            return fallback
        areas = discover_room_media(self.hass)
        for aid, bucket in areas.items():
            if bucket.primary_tv and bucket.primary_tv.platform == PLATFORM_ANDROID_TV:
                return aid
        return next(iter(areas), "default")

    def get_ha_lan_url(self) -> str:
        try:
            return get_url(self.hass, allow_external=False, allow_cloud=False).rstrip("/")
        except NoURLAvailableError:
            ip = detect_local_lan_ip()
            if ip:
                port = getattr(getattr(self.hass.config, "api", None), "port", None) or 8123
                return f"http://{ip}:{port}"
            return "http://homeassistant.local:8123"

    def find_local_apk_path(self) -> Path | None:
        www_path = Path(self.hass.config.path("www/alice-tv-cameras.apk"))
        if www_path.is_file():
            return www_path
        bundled = Path(__file__).parent / "frontend" / "downloads" / "alice-tv-cameras.apk"
        if bundled.is_file():
            return bundled
        return None

    async def async_start(self) -> None:
        """Initialize camera metadata and occupancy/motion listeners."""
        if not self.enabled:
            return
        await self.async_refresh_cameras(force=True)
        self._refresh_sensor_subscriptions()

    async def async_stop(self) -> None:
        if self._snapshot_hub_task:
            self._snapshot_hub_task.cancel()
            self._snapshot_hub_task = None
        if self._unsub_state_listener:
            self._unsub_state_listener()
            self._unsub_state_listener = None
        for task in list(self._ptz_dispatch_tasks.values()):
            task.cancel()
        self._ptz_dispatch_tasks.clear()
        for task in list(self._ptz_stop_tasks.values()):
            task.cancel()
        self._ptz_stop_tasks.clear()
        self._ptz_active_motion.clear()
        self._ptz_extend_requested.clear()
        for task in list(self._auto_return_tasks.values()):
            task.cancel()
        self._auto_return_tasks.clear()
        for task in list(self._zoom_poll_tasks.values()):
            task.cancel()
        self._zoom_poll_tasks.clear()
        self._ptz_active_onvif.clear()
        self._ptz_active_hi3510.clear()
        self._ptz_active_focus.clear()
        self._zoom_tracker.clear()

    def _refresh_sensor_subscriptions(self) -> None:
        """Discover Frigate occupancy/motion binary sensors and subscribe to state changes."""
        if self._unsub_state_listener:
            self._unsub_state_listener()
            self._unsub_state_listener = None

        cams = self._all_cameras or self._cameras
        if not cams or not self.enabled:
            self._sensor_map.clear()
            self._cam_sensors.clear()
            return

        prefixes: list[tuple[str, str]] = []
        for cam in cams:
            cid = cam.camera_id
            short = cid[7:] if cid.startswith("camera_") else cid
            prefixes.append((f"binary_sensor.{cid}_", cid))
            if short != cid:
                prefixes.append((f"binary_sensor.{short}_", cid))
        prefixes = sort_sensor_prefixes(prefixes)

        sensor_map: dict[str, tuple[str, str]] = {}
        cam_sensors: dict[str, dict[str, set[str]]] = {
            cam.camera_id: {"object": set(), "motion": set()} for cam in cams
        }
        for st in self.hass.states.async_all("binary_sensor"):
            eid = st.entity_id
            for pref, cid in prefixes:
                if not eid.startswith(pref):
                    continue
                if eid.endswith("_occupancy"):
                    sensor_map[eid] = (cid, "object")
                    cam_sensors[cid]["object"].add(eid)
                elif eid.endswith("_motion"):
                    sensor_map[eid] = (cid, "motion")
                    cam_sensors[cid]["motion"].add(eid)
                break

        self._sensor_map = sensor_map
        self._cam_sensors = cam_sensors
        now_mono = time.monotonic()
        for cid in cam_sensors:
            self._recompute_camera_signal(cid, now_mono=now_mono, seed=True)

        if sensor_map:
            self._unsub_state_listener = async_track_state_change_event(
                self.hass,
                list(sensor_map.keys()),
                self._on_sensor_state_change,
            )

    def _recompute_camera_signal(
        self, camera_id: str, *, now_mono: float, seed: bool = False
    ) -> bool:
        """Recompute aggregated object/motion activity for one camera. Returns True if changed."""
        groups = self._cam_sensors.get(camera_id)
        if not groups:
            return False

        obj_on = any(
            (st := self.hass.states.get(eid)) is not None and st.state == "on"
            for eid in groups["object"]
        )
        mot_on = any(
            (st := self.hass.states.get(eid)) is not None and st.state == "on"
            for eid in groups["motion"]
        )
        sig = self._activity_signals.get(camera_id)
        if sig is None:
            sig = CameraActivitySignal(
                object_active=obj_on,
                object_last_changed=now_mono if obj_on else 0.0,
                motion_active=mot_on,
                motion_last_changed=now_mono if mot_on else 0.0,
            )
            self._activity_signals[camera_id] = sig
            return obj_on or mot_on

        changed = False
        if sig.object_active != obj_on:
            sig.object_active = obj_on
            sig.object_last_changed = now_mono
            changed = True
        elif seed and obj_on and sig.object_last_changed == 0.0:
            sig.object_last_changed = now_mono

        if sig.motion_active != mot_on:
            sig.motion_active = mot_on
            sig.motion_last_changed = now_mono
            changed = True
        elif seed and mot_on and sig.motion_last_changed == 0.0:
            sig.motion_last_changed = now_mono
        return changed

    @callback
    def _on_sensor_state_change(self, event: Event) -> None:
        entity_id = str(event.data.get("entity_id") or "")
        mapping = self._sensor_map.get(entity_id)
        if not mapping:
            return
        camera_id, _kind = mapping
        if not self._recompute_camera_signal(camera_id, now_mono=time.monotonic()):
            return
        if self._subscribers or self._ws_clients_by_session:
            self._broadcast_all_sessions()

    def _active_session_ids(self) -> list[str]:
        return list(self._subscribers.keys() | self._ws_clients_by_session.keys())

    def _create_bg_task(self, coro: Any, name: str) -> asyncio.Task[Any]:
        bg = getattr(self.hass, "async_create_background_task", None)
        if callable(bg):
            return bg(coro, name=name)
        return self.hass.async_create_task(coro)

    def _prune_idle_sessions(self) -> None:
        now = time.monotonic()
        stale = [
            sid
            for sid, st in self._sessions.items()
            if not sid.startswith("tv:")
            and st.connected_clients == 0
            and st.last_seen_mono > 0.0
            and (now - st.last_seen_mono) > _SESSION_IDLE_TTL_SECONDS
        ]
        for sid in stale:
            self._sessions.pop(sid, None)
            self._last_live_by_session.pop(sid, None)
            self._focused_camera_by_session.pop(sid, None)

    def get_live_selection(
        self,
        area_id: str,
        *,
        session_id: str | None = None,
        now_mono: float | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """Kept for state payload backward compatibility (1-stream mosaic needs no per-tile slots)."""
        return [], {}

    def _read_camera_onvif_secrets(self, camera_ids: Sequence[str]) -> dict[str, str]:
        """Read optional per-camera ONVIF/CGI passwords from HA secrets.yaml (server-side only)."""
        secrets_path = Path(self.hass.config.path("secrets.yaml"))
        if not secrets_path.is_file():
            return {}
        try:
            parsed = yaml.safe_load(secrets_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
        if not isinstance(parsed, Mapping):
            return {}
        found: dict[str, str] = {}
        for cid in camera_ids:
            for key in (f"{cid}_onvif_password", f"onvif_password_{cid}", f"{cid}_password"):
                val = parsed.get(key)
                if isinstance(val, str) and val.strip():
                    found[cid] = val.strip()
                    break
        return found

    async def async_refresh_cameras(self, *, force: bool = False) -> list[CameraRecord]:
        now = time.monotonic()
        if not force and self._cameras and (now - self._last_refresh_mono) < _CACHE_TTL_SECONDS:
            return self._cameras

        async with self._refresh_lock:
            now = time.monotonic()
            if not force and self._cameras and (now - self._last_refresh_mono) < _CACHE_TTL_SECONDS:
                return self._cameras

            session = async_get_clientsession(self.hass)
            base = self.frigate_url
            try:
                async with session.get(
                    f"{base}/api/config",
                    timeout=aiohttp.ClientTimeout(total=8),
                ) as resp:
                    if resp.status != 200:
                        raise RuntimeError(f"Frigate /api/config HTTP {resp.status}")
                    frigate_cfg = await resp.json()
            except Exception as err:  # noqa: BLE001
                self._last_error = str(err)
                _LOGGER.warning("alice_tv_control cameras: Frigate fetch failed (%s): %s", base, err)
                return self._cameras

            raw_cams = frigate_cfg.get("cameras") if isinstance(frigate_cfg, dict) else {}
            go2rtc_cfg = frigate_cfg.get("go2rtc") if isinstance(frigate_cfg, dict) else None
            webrtc_cfg = go2rtc_cfg.get("webrtc") if isinstance(go2rtc_cfg, dict) else None
            candidates = webrtc_cfg.get("candidates") if isinstance(webrtc_cfg, dict) else None
            self._frigate_webrtc_candidates = (
                [str(c).strip() for c in candidates if str(c or "").strip()]
                if isinstance(candidates, (list, tuple))
                else []
            )
            self._frigate_external_webrtc = has_external_webrtc_candidates(candidates)
            onvif_cams: list[str] = []
            if isinstance(raw_cams, dict):
                for cid, cdata in raw_cams.items():
                    if not isinstance(cdata, dict) or not CAMERA_ID_RE.match(str(cid)):
                        continue
                    onvif = cdata.get("onvif")
                    if isinstance(onvif, dict) and onvif.get("host"):
                        onvif_cams.append(str(cid))

            async def _fetch_ptz(cam_id: str) -> tuple[str, dict[str, Any]]:
                try:
                    async with session.get(
                        f"{base}/api/{cam_id}/ptz/info",
                        timeout=aiohttp.ClientTimeout(total=5),
                    ) as pr:
                        if pr.status == 200:
                            data = await pr.json()
                            return cam_id, data if isinstance(data, dict) else {}
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug("ptz/info %s failed: %s", cam_id, err)
                return cam_id, {}

            ptz_map: dict[str, dict[str, Any]] = {}
            if onvif_cams:
                results = await asyncio.gather(*(_fetch_ptz(cid) for cid in onvif_cams))
                ptz_map = dict(results)
            secret_passwords: dict[str, str] = {}
            if onvif_cams:
                secret_passwords = await self.hass.async_add_executor_job(
                    self._read_camera_onvif_secrets, onvif_cams
                )
            self._zoom_tracker.update_onvif_configs(
                frigate_cfg, ptz_map, secret_passwords=secret_passwords
            )

            aliases_cfg = self.entry.options.get(CONF_CAMERAS_ALIASES)
            ptz_cfg = self.entry.options.get(CONF_CAMERAS_PTZ_CONFIG)
            all_records = parse_frigate_cameras(
                frigate_cfg,
                ptz_map,
                hide_disabled=False,
                aliases_cfg=aliases_cfg if isinstance(aliases_cfg, dict) else None,
                ptz_cfg=ptz_cfg if isinstance(ptz_cfg, dict) else None,
                default_fullscreen_quality=self.default_fullscreen_quality,
            )
            records = [
                r
                for r in all_records
                if not r.hidden and (r.enabled or not self.hide_disabled)
            ]
            self._all_cameras = all_records
            self._cameras = records
            self._scenarios = build_camera_intent_scenarios(
                records, include_disabled=not self.hide_disabled
            )
            self._last_refresh_mono = time.monotonic()
            self._last_error = None
            self._refresh_sensor_subscriptions()
            return self._cameras

    async def async_get_go2rtc_streams(self) -> list[str]:
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(
                f"{self.go2rtc_url}/api/streams",
                timeout=aiohttp.ClientTimeout(total=4),
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if isinstance(data, dict):
                        self._go2rtc_streams = sorted(str(k) for k in data.keys())
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("go2rtc /api/streams fetch failed: %s", err)
        return self._go2rtc_streams

    async def async_get_settings_payload(
        self, area_id: str, *, is_external: bool = False
    ) -> dict[str, Any]:
        await self.async_refresh_cameras(force=not self._all_cameras)
        go2rtc_streams = await self.async_get_go2rtc_streams()
        aid = area_id or self.default_area_id()
        areas = discover_room_media(self.hass)
        area_list = [
            {
                "area_id": b.area_id,
                "name": b.area_name,
                "has_tv": bool(b.primary_tv),
            }
            for b in sorted(areas.values(), key=lambda x: x.area_name.casefold())
            if b.primary_tv
        ]
        aliases_cfg = self.entry.options.get(CONF_CAMERAS_ALIASES)
        cam_items: list[dict[str, Any]] = []
        for cam in self._all_cameras:
            alias_entry = (
                aliases_cfg.get(cam.camera_id)
                if isinstance(aliases_cfg, dict)
                else None
            )
            override_q = "inherit"
            if isinstance(alias_entry, dict):
                raw_q = str(alias_entry.get("default_quality") or "").strip().lower()
                if raw_q in ("main", "sub"):
                    override_q = raw_q
            stream_choices: list[str] = []
            for s in (
                cam.main_stream,
                cam.sub_stream,
                *cam.streams.values(),
                f"{cam.camera_id}",
                f"{cam.camera_id}_sub",
            ):
                if s and s not in stream_choices:
                    stream_choices.append(s)
            for s in go2rtc_streams:
                if s.startswith(cam.camera_id) and s not in stream_choices:
                    stream_choices.append(s)
            cam_items.append(
                {
                    "camera_id": cam.camera_id,
                    "name": cam.name,
                    "phrases": list(cam.voice_phrases),
                    "enabled": cam.enabled,
                    "hidden": cam.hidden,
                    "order": cam.order,
                    "default_quality": override_q,
                    "effective_quality": cam.default_quality,
                    "main_stream": cam.main_stream,
                    "sub_stream": cam.sub_stream,
                    "grid_policy": cam.grid_policy,
                    "detect_enabled": cam.detect_enabled,
                    "motion_enabled": cam.motion_enabled,
                    "stream_choices": stream_choices,
                    "is_ptz": cam.ptz.is_ptz,
                    "has_ptz_zoom": cam.ptz.has_zoom,
                    "has_ptz_focus": cam.ptz.has_focus,
                    "auto_return_seconds": cam.ptz.auto_return_seconds,
                    "home_preset": cam.ptz.home_preset or "",
                    "autofocus_preset": cam.ptz.autofocus_preset or "",
                    "raw_presets": list(cam.ptz.raw_presets),
                    "presets": [p.to_dict() for p in cam.ptz.presets],
                }
            )
        voice_help_cats: list[dict[str, Any]] = []
        if self._help_catalog_fn is not None:
            try:
                help_payload = await self._help_catalog_fn()
                raw_cats = help_payload.get("categories") if isinstance(help_payload, dict) else None
                if isinstance(raw_cats, list):
                    voice_help_cats = raw_cats
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("voice_help payload build failed: %s", err)

        return {
            "general": {
                "area_id": aid,
                "default_area": str(
                    self.entry.options.get(CONF_CAMERAS_DEFAULT_AREA) or aid
                ),
                "grid_mode": self.grid_mode,
                "grid_layout": self.grid_layout,
                "grid_fps": self.grid_fps,
                "max_live_streams": self.max_live_streams,
                "live_hold_seconds": self.live_hold_seconds,
                "live_rotation_seconds": self.live_rotation_seconds,
                "fill_idle_slots": self.fill_idle_slots,
                "sidebar_panel": self.sidebar_panel_enabled,
                "fullscreen_quality": self.default_fullscreen_quality,
                "hide_disabled": self.hide_disabled,
                "voice_responses": self.voice_responses,
                "ptz_step_seconds": self.ptz_step_seconds,
                "ptz_zoom_scaling": self.ptz_zoom_scaling,
                "frigate_url": self.frigate_url,
                "go2rtc_url": self.go2rtc_url,
                "mosaic_url": self.mosaic_url,
                "frigate_error": self._last_error or "",
            },
            "areas": area_list,
            "go2rtc_streams": go2rtc_streams,
            "cameras": cam_items,
            "voice_help": voice_help_cats,
            "transport_info": {
                "is_external": is_external,
                "frigate_external_webrtc": self._frigate_external_webrtc,
                "frigate_webrtc_candidates": list(self._frigate_webrtc_candidates),
                "mosaic_external_webrtc": self._mosaic_external_webrtc,
                "mosaic_webrtc_mode": self._mosaic_webrtc_mode,
                "transports": self.get_transport_plan(is_external=is_external),
            },
        }

    async def async_update_settings(
        self,
        payload: dict[str, Any],
        area_id: str,
        *,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        old_sidebar = self.sidebar_panel_enabled
        new_opts = merge_settings_into_options(
            self.entry.options,
            payload,
            known_cameras=self._all_cameras or self._cameras,
        )
        self.hass.data.setdefault(DOMAIN, {})[DATA_SKIP_NEXT_RELOAD] = True
        self.hass.config_entries.async_update_entry(self.entry, options=new_opts)
        if self._panel_sync_fn is not None and old_sidebar != self.sidebar_panel_enabled:
            await self._panel_sync_fn(self.sidebar_panel_enabled)
        await self.async_refresh_cameras(force=True)

        sid, aid = self.resolve_session_id(session_id, area_id)
        for st in self._sessions.values():
            if st.mode == "fullscreen" and st.active_camera:
                cam = self.get_camera(st.active_camera)
                if cam:
                    st.quality = cam.default_quality
            else:
                st.quality = self.default_fullscreen_quality

        self._broadcast_all_sessions(toast="Настройки сохранены", toast_session_id=sid)
        return {
            "ok": True,
            "state": self.build_state_payload(aid, session_id=sid),
            "settings": await self.async_get_settings_payload(aid),
        }

    async def async_probe_servers(
        self,
        *,
        frigate_url: str | None = None,
        go2rtc_url: str | None = None,
        mosaic_url: str | None = None,
    ) -> dict[str, Any]:
        """Проверить доступность Frigate, go2rtc и Mosaic Proxy по заданным URL."""
        f_url = (frigate_url if frigate_url is not None else self.frigate_url).strip().rstrip("/")
        g_url = (go2rtc_url if go2rtc_url is not None else self.go2rtc_url).strip().rstrip("/")
        m_url = (mosaic_url if mosaic_url is not None else self.mosaic_url).strip().rstrip("/")
        session = async_get_clientsession(self.hass)
        timeout = aiohttp.ClientTimeout(total=4)

        async def _probe_frigate() -> dict[str, Any]:
            if not f_url:
                return {"ok": False, "detail": "URL не задан"}
            try:
                async with session.get(f"{f_url}/api/config", timeout=timeout) as resp:
                    if resp.status != 200:
                        return {"ok": False, "detail": f"HTTP {resp.status}"}
                    data = await resp.json()
                    cams = data.get("cameras") if isinstance(data, dict) else {}
                    cnt = len(cams) if isinstance(cams, dict) else 0
                    return {"ok": True, "detail": f"OK · {cnt} камер"}
            except Exception as err:  # noqa: BLE001
                return {"ok": False, "detail": str(err)[:80]}

        async def _probe_go2rtc() -> dict[str, Any]:
            if not g_url:
                return {"ok": False, "detail": "URL не задан"}
            try:
                async with session.get(f"{g_url}/api/streams", timeout=timeout) as resp:
                    if resp.status != 200:
                        return {"ok": False, "detail": f"HTTP {resp.status}"}
                    data = await resp.json()
                    cnt = len(data) if isinstance(data, dict) else 0
                    return {"ok": True, "detail": f"OK · {cnt} потоков"}
            except Exception as err:  # noqa: BLE001
                return {"ok": False, "detail": str(err)[:80]}

        async def _probe_mosaic() -> dict[str, Any]:
            if not m_url:
                return {"ok": False, "detail": "не используется"}
            try:
                async with session.get(f"{m_url}/api/health", timeout=timeout) as resp:
                    if resp.status != 200:
                        return {"ok": False, "detail": f"HTTP {resp.status}"}
                    data = await resp.json()
                    if not isinstance(data, dict):
                        return {"ok": False, "detail": "неверный ответ"}
                    ver = str(data.get("version") or "").strip()
                    gpu = str(data.get("gpu_backend") or data.get("backend") or "").strip()
                    parts = ["OK"]
                    if ver:
                        parts.append(f"v{ver}")
                    if gpu:
                        parts.append(gpu)
                    return {"ok": True, "detail": " · ".join(parts)}
            except Exception as err:  # noqa: BLE001
                return {"ok": False, "detail": str(err)[:80]}

        f_res, g_res, m_res = await asyncio.gather(
            _probe_frigate(), _probe_go2rtc(), _probe_mosaic()
        )
        return {"frigate": f_res, "go2rtc": g_res, "mosaic": m_res}

    async def async_get_scenarios(self) -> list[CameraIntentScenario]:
        if not self.enabled:
            return []
        if not self._scenarios:
            await self.async_refresh_cameras()
            if not self._scenarios:
                # Fallback from alias defaults so intents still match even if Frigate is booting
                return build_camera_intent_scenarios([])
        return self._scenarios

    def get_camera(self, camera_id: str | None) -> CameraRecord | None:
        if not camera_id:
            return None
        for cam in self._cameras:
            if cam.camera_id == camera_id:
                return cam
        return None

    def resolve_session_id(
        self, session_id: str | None, area_id: str | None = None
    ) -> tuple[str, str]:
        aid = (area_id or "").strip() or self.default_area_id()
        sid = normalize_session_id(session_id, area_id=aid)
        return sid, aid

    def get_session_state(
        self, session_id: str | None, area_id: str | None = None
    ) -> RoomViewerState:
        raw_sid = (session_id or "").strip()
        if raw_sid in self._sessions:
            st = self._sessions[raw_sid]
            if area_id and area_id.strip():
                st.area_id = area_id.strip()
            st.last_seen_mono = time.monotonic()
            return st
        sid, aid = self.resolve_session_id(session_id, area_id)
        if sid not in self._sessions:
            self._sessions[sid] = RoomViewerState(
                area_id=aid,
                quality=self.default_fullscreen_quality,
                session_id=sid,
                last_seen_mono=time.monotonic(),
            )
        else:
            self._sessions[sid].area_id = aid
            self._sessions[sid].last_seen_mono = time.monotonic()
        return self._sessions[sid]

    def get_room_state(self, area_id: str) -> RoomViewerState:
        aid = area_id or self.default_area_id()
        return self.get_session_state(f"tv:{aid}", aid)

    def get_enriched_cameras(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for cam in self._cameras:
            d = cam.to_dict()
            st = self.hass.states.get(cam.entity_id)
            d["ha_state"] = st.state if st else "unknown"

            short = cam.camera_id[7:] if cam.camera_id.startswith("camera_") else cam.camera_id
            person_st = (
                self.hass.states.get(f"binary_sensor.{cam.camera_id}_person_occupancy")
                or self.hass.states.get(f"binary_sensor.{short}_person_occupancy")
            )
            motion_st = (
                self.hass.states.get(f"binary_sensor.{cam.camera_id}_motion")
                or self.hass.states.get(f"binary_sensor.{short}_motion")
            )
            sig = self._activity_signals.get(cam.camera_id)
            d["person_detected"] = bool(person_st and person_st.state == "on")
            d["object_detected"] = bool(sig and sig.object_active)
            d["motion_detected"] = bool(
                (sig and sig.motion_active) or (motion_st and motion_st.state == "on")
            )

            plate: str | None = None
            if cam.camera_id == "camera_street_pole":
                plate_st = self.hass.states.get("sensor.street_pole_anpr_plate")
                if plate_st and plate_st.state not in ("unknown", "unavailable", "", "—", "none"):
                    plate = plate_st.state
            d["last_plate"] = plate
            out.append(d)
        return out

    def build_state_payload(
        self, area_id: str, *, session_id: str | None = None
    ) -> dict[str, Any]:
        sid, aid = self.resolve_session_id(session_id, area_id)
        state = self.get_session_state(sid, aid)
        aid = state.area_id
        areas = discover_room_media(self.hass)
        area_list = [
            {
                "area_id": b.area_id,
                "name": b.area_name,
                "has_tv": bool(b.primary_tv),
                "platform": b.primary_tv.platform if b.primary_tv else None,
            }
            for b in sorted(areas.values(), key=lambda x: x.area_name.casefold())
            if b.primary_tv
        ]
        apk_local = self.find_local_apk_path() is not None
        live_grid_cameras, live_reasons = self.get_live_selection(aid, session_id=sid)
        self._last_live_by_session[sid] = (list(live_grid_cameras), dict(live_reasons))
        hold_ret = (
            self._hold_return_by_camera.get(state.active_camera, False)
            if state.active_camera
            else False
        )
        ret_dl = (
            self._return_deadlines.get(state.active_camera)
            if state.active_camera
            else None
        )
        return {
            "session_id": sid,
            "is_tv_session": sid.startswith("tv:"),
            "area_id": aid,
            "area_name": areas[aid].area_name if aid in areas else aid,
            "areas": area_list,
            "state": state.to_dict(
                now_mono=time.monotonic(),
                hold_return=hold_ret,
                return_deadline=ret_dl,
            ),
            "cameras": self.get_enriched_cameras(),
            "grid_mode": self.grid_mode,
            "grid_layout": self.grid_layout,
            "grid_fps": self.grid_fps,
            "max_live_streams": self.max_live_streams,
            "live_hold_seconds": self.live_hold_seconds,
            "live_rotation_seconds": self.live_rotation_seconds,
            "fill_idle_slots": self.fill_idle_slots,
            "live_grid_cameras": live_grid_cameras,
            "live_reasons": live_reasons,
            "default_fullscreen_quality": self.default_fullscreen_quality,
            "ptz_step_seconds": self.ptz_step_seconds,
            "ptz_zoom_scaling": self.ptz_zoom_scaling,
            "mosaic_url": self.mosaic_url,
            "frigate_error": self._last_error,
            "app_apk_available": apk_local,
            "app_download_url": "/api/alice_tv_control/app.apk",
            "deep_link": build_deep_link(
                self.app_uri,
                ha_url=self.get_ha_lan_url(),
                area_id=aid,
                camera_id=state.active_camera,
                mode=state.mode,
                token=self.access_token or None,
            ),
        }

    def _session_client_count(self, sid: str) -> int:
        return len(self._subscribers.get(sid, ())) + len(
            self._ws_clients_by_session.get(sid, ())
        )

    def subscribe(
        self, area_id: str, *, session_id: str | None = None
    ) -> asyncio.Queue[tuple[str, dict[str, Any]]]:
        sid, aid = self.resolve_session_id(session_id, area_id)
        q: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(maxsize=32)
        subs = self._subscribers.setdefault(sid, set())
        subs.add(q)
        state = self.get_session_state(sid, aid)
        state.connected_clients = self._session_client_count(sid)
        return q

    def unsubscribe(
        self,
        area_id: str,
        q: asyncio.Queue[tuple[str, dict[str, Any]]],
        *,
        session_id: str | None = None,
    ) -> None:
        sid, aid = self.resolve_session_id(session_id, area_id)
        subs = self._subscribers.get(sid)
        if subs:
            subs.discard(q)
            if not subs:
                self._subscribers.pop(sid, None)
        cnt = self._session_client_count(sid)
        self.get_session_state(sid, aid).connected_clients = cnt
        if cnt == 0:
            self._last_live_by_session.pop(sid, None)
        self._prune_idle_sessions()

    def subscribe_ws(
        self, area_id: str, *, session_id: str | None = None
    ) -> _WsClient:
        sid, aid = self.resolve_session_id(session_id, area_id)
        client = _WsClient(session_id=sid, area_id=aid)
        self._ws_clients_by_session.setdefault(sid, set()).add(client)
        self._all_ws_clients.add(client)
        self.get_session_state(sid, aid).connected_clients = self._session_client_count(sid)
        return client

    def unsubscribe_ws(self, client: _WsClient) -> None:
        self._all_ws_clients.discard(client)
        subs = self._ws_clients_by_session.get(client.session_id)
        if subs:
            subs.discard(client)
            if not subs:
                self._ws_clients_by_session.pop(client.session_id, None)
        cnt = self._session_client_count(client.session_id)
        self.get_session_state(client.session_id, client.area_id).connected_clients = cnt
        if cnt == 0:
            self._last_live_by_session.pop(client.session_id, None)
        self._prune_idle_sessions()
        self._ensure_or_stop_snapshot_hub()

    def set_ws_snapshot_cameras(
        self, client: _WsClient, camera_ids: Sequence[str]
    ) -> None:
        valid = {c.camera_id for c in self._all_cameras or self._cameras}
        client.wanted_cameras = {
            cid for cid in (str(x).strip() for x in camera_ids) if cid in valid
        }
        self._ensure_or_stop_snapshot_hub()

    def _ensure_or_stop_snapshot_hub(self) -> None:
        any_wanted = any(cl.wanted_cameras for cl in self._all_ws_clients)
        if any_wanted:
            if self._snapshot_hub_task is None or self._snapshot_hub_task.done():
                self._snapshot_hub_task = self._create_bg_task(
                    self._snapshot_hub_loop(), "alice_tv_control_snapshot_hub"
                )
        elif self._snapshot_hub_task:
            self._snapshot_hub_task.cancel()
            self._snapshot_hub_task = None

    @staticmethod
    def _enqueue_drop_oldest(q: asyncio.Queue[Any], item: Any) -> None:
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
                q.put_nowait(item)
            except Exception:  # noqa: BLE001
                pass

    async def _snapshot_hub_loop(self) -> None:
        """Shared Frigate snapshot fetcher feeding binary frames to all WS subscribers."""
        session = async_get_clientsession(self.hass)
        async def _fetch_one(cid: str) -> tuple[str, bytes] | None:
            url = f"{self.frigate_url}/api/{cid}/latest.jpg?h=280&quality=55"
            try:
                async with session.get(
                    url, timeout=aiohttp.ClientTimeout(total=4)
                ) as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.read()
                    if len(data) < 4 or data[:2] != b"\xff\xd8":
                        return None
                    return cid, data
            except Exception:  # noqa: BLE001
                return None

        try:
            while self._all_ws_clients:
                t0 = time.monotonic()
                valid = {c.camera_id for c in self._cameras}
                needed = sorted(
                    {
                        cid
                        for cl in list(self._all_ws_clients)
                        for cid in cl.wanted_cameras
                        if cid in valid
                    }
                )
                if not needed:
                    break
                for cid in needed:
                    if not self._all_ws_clients:
                        break
                    item = await _fetch_one(cid)
                    if item:
                        _cid, jpg = item
                        packet = encode_snapshot_frame(cid, jpg)
                        for cl in list(self._all_ws_clients):
                            if cid in cl.wanted_cameras:
                                self._enqueue_drop_oldest(cl.frame_q, packet)
                    await asyncio.sleep(0.03)
                interval = 1.0 / max(0.5, min(5.0, self.grid_fps))
                elapsed = time.monotonic() - t0
                await asyncio.sleep(max(0.05, interval - elapsed))
        except asyncio.CancelledError:
            return
        finally:
            if self._snapshot_hub_task is asyncio.current_task():
                self._snapshot_hub_task = None

    async def async_fetch_mosaic_layout(
        self,
        *,
        layout: str | None = None,
        page: int = 1,
        keepalive: bool = True,
    ) -> dict[str, Any] | None:
        """Fetch live cell geometry, pagination, and composer state from mosaic proxy."""
        eff_layout = normalize_grid_layout(layout or self.grid_layout)
        eff_page = max(1, int(page))
        qs = f"?layout={eff_layout}&page={eff_page}&keepalive={'1' if keepalive else '0'}"
        url = f"{self.mosaic_url}/api/layout{qs}"
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=4)) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
                if isinstance(data, dict):
                    if "webrtc_external" in data:
                        self._mosaic_external_webrtc = bool(data.get("webrtc_external"))
                    if "webrtc_mode" in data:
                        self._mosaic_webrtc_mode = str(data.get("webrtc_mode") or "lan_only")
                return data if isinstance(data, dict) else None
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("mosaic /api/layout fetch failed: %s", err)
            return None

    def get_transport_plan(self, *, is_external: bool) -> dict[str, list[str]]:
        """Return ordered transport list per stream type for the caller network."""
        return build_transport_plan(
            is_external=is_external,
            frigate_external_webrtc=self._frigate_external_webrtc,
            mosaic_external_webrtc=self._mosaic_external_webrtc,
        )

    async def async_proxy_webrtc_offer(
        self,
        stream: str,
        raw_body: bytes,
        content_type: str = "application/sdp",
        *,
        is_external: bool = False,
    ) -> tuple[int, str, bytes]:
        """Proxy WebRTC SDP exchange to go2rtc (or GPU mosaic) enforcing ICE-TCP on LAN/mosaic."""
        is_mosaic = stream == "mosaic_grid" or stream.startswith("mosaic_")
        force_tcp = (not is_external) or (is_mosaic and not self._mosaic_external_webrtc)
        is_sdp = "sdp" in content_type.lower()
        offer_text = raw_body.decode("utf-8", errors="replace") if is_sdp else ""
        if force_tcp and is_sdp:
            offer_text = _strip_udp_candidates(offer_text)
        forward_body = offer_text.encode("utf-8") if is_sdp else raw_body
        session = async_get_clientsession(self.hass)

        # Для одиночных камер используем быстрый WS-сигналинг go2rtc (~0.12 с вместо 5 с HTTP POST)
        if not is_mosaic and is_sdp and offer_text:
            ws_res = await _exchange_webrtc_via_ws(session, self.go2rtc_url, stream, offer_text)
            if ws_res is not None:
                ws_status, ws_body = ws_res
                if ws_status in (200, 201):
                    if force_tcp:
                        ws_body = _prefer_tcp_candidates(ws_body)
                    return ws_status, "application/sdp", ws_body.encode("utf-8")
                if ws_status == 404:
                    return 404, "text/plain", ws_body.encode("utf-8")

        upstream = (
            f"{self.mosaic_url}/api/webrtc/{stream}"
            if is_mosaic
            else f"{self.go2rtc_url}/api/webrtc?src={stream}"
        )
        timeout = aiohttp.ClientTimeout(total=12 if is_mosaic else 8)
        async with session.post(
            upstream,
            data=forward_body,
            headers={"Content-Type": content_type},
            timeout=timeout,
        ) as resp:
            resp_body = await resp.read()
            resp_ctype = (
                resp.headers.get("Content-Type", "application/sdp")
                .split(";")[0]
                .strip()
            )
            if force_tcp and resp.status in (200, 201) and "sdp" in resp_ctype.lower():
                resp_body = _prefer_tcp_candidates(
                    resp_body.decode("utf-8", errors="replace")
                ).encode("utf-8")
            return resp.status, resp_ctype, resp_body

    def broadcast(
        self, session_id: str, event_type: str, payload: dict[str, Any]
    ) -> None:
        for q in list(self._subscribers.get(session_id) or ()):
            self._enqueue_drop_oldest(q, (event_type, payload))
        ws_msg = {"type": event_type, "payload": payload}
        for cl in list(self._ws_clients_by_session.get(session_id) or ()):
            self._enqueue_drop_oldest(cl.ctrl_q, ws_msg)

    @staticmethod
    def _rewrite_vision_event_urls(ev: dict[str, Any]) -> dict[str, Any]:
        """Подменяет прямые URL Frigate на защищённые локальные HA-прокси URL для ТВ/WebView."""
        out = dict(ev)
        ev_id = str(out.get("event_id") or "").strip()
        cam_id = str(out.get("camera") or "").strip()
        start_ts = float(out.get("start_ts") or 0.0)
        end_ts = float(out.get("end_ts") or (start_ts + 15.0))
        snap_proxy = ""
        clip_proxy = ""
        if cam_id and ev_id:
            q_cam = quote(cam_id, safe="")
            q_id = quote(ev_id, safe="")
            snap_proxy = f"/api/alice_tv_control/vision/review/{q_cam}/{q_id}/thumb.webp"
            if start_ts > 0:
                s_int = max(0, int(start_ts) - 2)
                e_int = max(s_int + 5, int(end_ts) + 3)
                clip_proxy = f"/api/alice_tv_control/vision/clip/{q_cam}/{s_int}/{e_int}.mp4"
        elif cam_id:
            q_cam = quote(cam_id, safe="")
            snap_proxy = f"/api/alice_tv_control/cameras/snapshot/{q_cam}?h=480&q=75"

        if snap_proxy:
            out["snapshot_url"] = snap_proxy
        if clip_proxy:
            out["clip_url"] = clip_proxy
        if isinstance(out.get("media"), dict):
            media = dict(out["media"])
            if snap_proxy:
                media["snapshot_url"] = snap_proxy
            if clip_proxy:
                media["clip_url"] = clip_proxy
            out["media"] = media
        return out

    def _prepare_vision_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Готовит копию payload vision_display с проксированными URL для браузера/ТВ."""
        prepared = dict(payload)
        if isinstance(prepared.get("events"), list):
            prepared["events"] = [
                self._rewrite_vision_event_urls(item) if isinstance(item, dict) else item
                for item in prepared["events"]
            ]
        if isinstance(prepared.get("event"), dict):
            prepared["event"] = self._rewrite_vision_event_urls(prepared["event"])
        return prepared

    def get_vision_overlay(
        self, session_id: str, *, ttl_seconds: float = 1800.0
    ) -> dict[str, Any] | None:
        """Возвращает активный vision-оверлей сессии, если он не устарел."""
        rec = self._vision_overlay_by_session.get(session_id)
        if rec is None:
            return None
        ts, payload = rec
        if (time.monotonic() - ts) > ttl_seconds:
            self._vision_overlay_by_session.pop(session_id, None)
            return None
        return payload

    def dismiss_vision_overlay(self, session_id: str) -> None:
        """Закрывает активный vision-оверлей в указанной сессии и уведомляет клиентов."""
        self._vision_overlay_by_session.pop(session_id, None)
        self.broadcast(session_id, "vision_display", {"view": "dismiss"})

    async def async_push_vision_display(
        self, area_id: str | None, payload: dict[str, Any]
    ) -> None:
        """Публикует vision_display на ТВ и в активные веб-сессии комнаты (с пробуждением ТВ)."""
        aid = (area_id or "").strip() or self.default_area_id()
        tv_sid = f"tv:{aid}"
        prepared = self._prepare_vision_payload(payload)
        prepared["area_id"] = aid
        now_mono = time.monotonic()

        if prepared.get("view") == "dismiss":
            self._vision_overlay_by_session.pop(tv_sid, None)
        else:
            self._vision_overlay_by_session[tv_sid] = (now_mono, prepared)

        # Рассылаем на ТВ комнаты и во все открытые сессии этой комнаты (например, панель HA)
        target_sids: set[str] = {tv_sid}
        for sid, st in list(self._sessions.items()):
            if st.area_id == aid:
                target_sids.add(sid)
        for sid in target_sids:
            if prepared.get("view") != "dismiss":
                self._vision_overlay_by_session[sid] = (now_mono, prepared)
            self.broadcast(sid, "vision_display", prepared)

        # Если ТВ в комнате ещё не открыл приложение камер — будим и запускаем APK
        if prepared.get("view") != "dismiss" and self._session_client_count(tv_sid) <= 0:
            await self._async_launch_tv_app(aid, mode="grid")

    def _broadcast_state(
        self, session_id: str, toast: str | None = None, *, open_presets: bool = False
    ) -> None:
        st = self.get_session_state(session_id)
        payload = self.build_state_payload(st.area_id, session_id=st.session_id)
        if open_presets and isinstance(payload.get("state"), dict):
            payload["state"]["open_presets"] = True
        if toast:
            payload["toast"] = toast
        self.broadcast(st.session_id, "state", payload)

    def _broadcast_all_sessions(
        self, *, toast: str | None = None, toast_session_id: str | None = None
    ) -> None:
        for sid in self._active_session_ids():
            self._broadcast_state(
                sid,
                toast=toast if (toast and (toast_session_id is None or sid == toast_session_id)) else None,
            )

    def _broadcast_camera_ptz(
        self, camera_id: str, *, toast: str | None = None
    ) -> None:
        self._ptz_last_broadcast_mono[camera_id] = time.monotonic()
        for sid in self._active_session_ids():
            st = self._sessions.get(sid)
            if st and (st.active_camera == camera_id or st.mode == "grid"):
                self._broadcast_state(
                    sid,
                    toast=toast if st.active_camera == camera_id else None,
                )

    def _broadcast_camera_ptz_throttled(
        self, camera_id: str, min_interval: float = 1.0
    ) -> None:
        now = time.monotonic()
        last = self._ptz_last_broadcast_mono.get(camera_id, 0.0)
        if now - last >= min_interval:
            self._broadcast_camera_ptz(camera_id)

    async def _async_call_ptz(
        self, cam: CameraRecord, action: str, argument: str | None = None
    ) -> None:
        if action == "preset" and argument and argument.casefold() in DANGEROUS_ASECAM_PRESETS:
            raise ValueError(f"Blocked dangerous PTZ preset: {argument}")
        data: dict[str, Any] = {"action": action}
        if argument:
            data["argument"] = argument
        await self.hass.services.async_call(
            "frigate",
            "ptz",
            target={"entity_id": cam.entity_id},
            service_data=data,
            blocking=True,
        )

    def _cancel_zoom_poll(self, camera_id: str) -> None:
        task = self._zoom_poll_tasks.pop(camera_id, None)
        if task and not task.done():
            task.cancel()

    def _schedule_zoom_poll(self, camera_id: str, delay: float = 0.3) -> None:
        if not self._zoom_tracker.has_onvif(camera_id):
            return
        self._cancel_zoom_poll(camera_id)

        async def _runner() -> None:
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                await self._zoom_tracker.async_refresh_status(
                    async_get_clientsession(self.hass), camera_id
                )
            except asyncio.CancelledError:
                return
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("PTZ zoom poll %s failed: %s", camera_id, err)
            finally:
                if self._zoom_poll_tasks.get(camera_id) is asyncio.current_task():
                    self._zoom_poll_tasks.pop(camera_id, None)

        self._zoom_poll_tasks[camera_id] = self._create_bg_task(
            _runner(), f"alice_tv_control_zoom_poll_{camera_id}"
        )

    async def _async_stop_ptz_hardware(self, cam: CameraRecord) -> None:
        """Stop PTZ or focus via active direct channel (Hi3510 / ONVIF), otherwise via Frigate."""
        if cam.camera_id in self._ptz_active_focus:
            self._ptz_active_focus.discard(cam.camera_id)
            ok = await self._zoom_tracker.async_onvif_focus_stop(
                async_get_clientsession(self.hass), cam.camera_id
            )
            if ok:
                return
        if cam.camera_id in self._ptz_active_hi3510:
            self._ptz_active_hi3510.discard(cam.camera_id)
            ok = await self._zoom_tracker.async_hi3510_stop(
                async_get_clientsession(self.hass), cam.camera_id
            )
            if ok:
                return
        if cam.camera_id in self._ptz_active_onvif:
            self._ptz_active_onvif.discard(cam.camera_id)
            ok = await self._zoom_tracker.async_onvif_stop(
                async_get_clientsession(self.hass), cam.camera_id
            )
            if ok:
                return
        await self._async_call_ptz(cam, "stop")

    def _cancel_ptz_dispatch(self, camera_id: str) -> None:
        task = self._ptz_dispatch_tasks.pop(camera_id, None)
        if task and not task.done():
            task.cancel()

    def _dispatch_ptz(
        self,
        cam: CameraRecord,
        action: str,
        argument: str | None = None,
        *,
        stop_after: float | None = None,
        onvif_velocity: float | None = None,
        hi3510_speed: int | None = None,
        fallback_stop_after: float | None = None,
    ) -> None:
        self._cancel_ptz_stop(cam.camera_id)
        self._cancel_ptz_dispatch(cam.camera_id)
        if action == "stop":
            self._ptz_active_motion.pop(cam.camera_id, None)
            self._ptz_extend_requested.discard(cam.camera_id)
        elif action == "zoom":
            self._zoom_tracker.on_zoom_start(cam.camera_id, argument or "in")

        async def _runner() -> None:
            try:
                effective_stop_after = stop_after
                if action == "stop":
                    await self._async_stop_ptz_hardware(cam)
                elif action == "focus":
                    self._ptz_active_onvif.discard(cam.camera_id)
                    self._ptz_active_hi3510.discard(cam.camera_id)
                    ok = await self._zoom_tracker.async_onvif_focus_move(
                        async_get_clientsession(self.hass),
                        cam.camera_id,
                        argument or "in",
                    )
                    if ok:
                        self._ptz_active_focus.add(cam.camera_id)
                    else:
                        self._ptz_active_focus.discard(cam.camera_id)
                elif action == "move" and (
                    hi3510_speed is not None or onvif_velocity is not None
                ):
                    self._ptz_active_focus.discard(cam.camera_id)
                    session = async_get_clientsession(self.hass)
                    direction = argument or "left"
                    ok_hi = False
                    if hi3510_speed is not None:
                        ok_hi = await self._zoom_tracker.async_hi3510_move(
                            session, cam.camera_id, direction, hi3510_speed
                        )
                    if ok_hi:
                        self._ptz_active_hi3510.add(cam.camera_id)
                        self._ptz_active_onvif.discard(cam.camera_id)
                    else:
                        self._ptz_active_hi3510.discard(cam.camera_id)
                        ok_onvif = False
                        if onvif_velocity is not None:
                            ok_onvif = await self._zoom_tracker.async_onvif_move(
                                session, cam.camera_id, direction, onvif_velocity
                            )
                        if ok_onvif:
                            self._ptz_active_onvif.add(cam.camera_id)
                        else:
                            self._ptz_active_onvif.discard(cam.camera_id)
                            await self._async_call_ptz(cam, action, argument)
                            if fallback_stop_after is not None:
                                effective_stop_after = fallback_stop_after
                else:
                    self._ptz_active_onvif.discard(cam.camera_id)
                    self._ptz_active_hi3510.discard(cam.camera_id)
                    self._ptz_active_focus.discard(cam.camera_id)
                    await self._async_call_ptz(cam, action, argument)

                if action in ("move", "zoom", "focus"):
                    self._ptz_active_motion[cam.camera_id] = (action, argument or "")
                    extend = cam.camera_id in self._ptz_extend_requested
                    self._ptz_extend_requested.discard(cam.camera_id)
                    delay = (
                        PTZ_MANUAL_WATCHDOG_SECONDS
                        if extend
                        else (
                            effective_stop_after
                            if effective_stop_after is not None
                            else PTZ_MANUAL_WATCHDOG_SECONDS
                        )
                    )
                    self._schedule_ptz_stop(cam, delay)
                elif action == "stop":
                    self._ptz_active_motion.pop(cam.camera_id, None)
            except asyncio.CancelledError:
                return
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning(
                    "PTZ command %s/%s failed: %s", cam.camera_id, action, err
                )
            finally:
                if self._ptz_dispatch_tasks.get(cam.camera_id) is asyncio.current_task():
                    self._ptz_dispatch_tasks.pop(cam.camera_id, None)

        self._ptz_dispatch_tasks[cam.camera_id] = self._create_bg_task(
            _runner(), f"alice_tv_control_ptz_{cam.camera_id}"
        )

    def _cancel_ptz_stop(self, camera_id: str) -> None:
        task = self._ptz_stop_tasks.pop(camera_id, None)
        if task:
            task.cancel()

    def _schedule_ptz_stop(self, cam: CameraRecord, delay: float) -> None:
        self._cancel_ptz_stop(cam.camera_id)

        async def _runner() -> None:
            try:
                await asyncio.sleep(delay)
                prev_motion = self._ptz_active_motion.pop(cam.camera_id, None)
                self._ptz_extend_requested.discard(cam.camera_id)
                if prev_motion and prev_motion[0] == "zoom":
                    self._zoom_tracker.on_zoom_stop(cam.camera_id)
                    self._schedule_zoom_poll(cam.camera_id, delay=0.3)
                await self._async_stop_ptz_hardware(cam)
            except asyncio.CancelledError:
                return
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("PTZ auto-stop %s failed: %s", cam.camera_id, err)
            finally:
                if self._ptz_stop_tasks.get(cam.camera_id) is asyncio.current_task():
                    self._ptz_stop_tasks.pop(cam.camera_id, None)

        self._ptz_stop_tasks[cam.camera_id] = self._create_bg_task(
            _runner(), f"alice_tv_control_ptz_stop_{cam.camera_id}"
        )

    def _handle_ptz_motion(
        self,
        cam: CameraRecord,
        op: str,
        target_dir: str,
        *,
        timed_ptz: bool,
        from_voice: bool,
        keep_moving: bool,
    ) -> None:
        """Start or seamlessly extend a pan/tilt/zoom motion without double-triggering Frigate."""
        onvif_velocity: float | None = None
        hi3510_speed: int | None = None
        fallback_step: float | None = None
        if op == "move" and self.ptz_zoom_scaling and cam.ptz.has_zoom:
            zoom_norm = self._zoom_tracker.get_zoom_norm(cam.camera_id)
            onvif_velocity = compute_scaled_velocity(zoom_norm)
            hi3510_speed = compute_hi3510_speed(zoom_norm)
            if zoom_norm > ZOOM_ACTIVE_THRESHOLD:
                fallback_step = compute_scaled_step_seconds(
                    self.ptz_step_seconds, zoom_norm
                )

        if keep_moving:
            cur_task = self._ptz_dispatch_tasks.get(cam.camera_id)
            if self._ptz_active_motion.get(cam.camera_id) == (op, target_dir) and (
                cur_task is None or cur_task.done()
            ):
                self._schedule_ptz_stop(cam, PTZ_MANUAL_WATCHDOG_SECONDS)
            elif cur_task and not cur_task.done():
                self._ptz_extend_requested.add(cam.camera_id)
            else:
                self._dispatch_ptz(
                    cam,
                    op,
                    target_dir,
                    stop_after=PTZ_MANUAL_WATCHDOG_SECONDS,
                    onvif_velocity=onvif_velocity,
                    hi3510_speed=hi3510_speed,
                )
        else:
            self._ptz_extend_requested.discard(cam.camera_id)
            is_step = timed_ptz or from_voice
            stop_delay = (
                max(0.22, self.ptz_step_seconds)
                if is_step
                else PTZ_MANUAL_WATCHDOG_SECONDS
            )
            self._dispatch_ptz(
                cam,
                op,
                target_dir,
                stop_after=stop_delay,
                onvif_velocity=onvif_velocity,
                hi3510_speed=hi3510_speed,
                fallback_stop_after=fallback_step if is_step else None,
            )
        self._schedule_auto_return(cam)
        self._broadcast_camera_ptz_throttled(cam.camera_id)

    def _cancel_auto_return(self, camera_id: str) -> None:
        task = self._auto_return_tasks.pop(camera_id, None)
        if task:
            task.cancel()
        self._return_deadlines.pop(camera_id, None)

    def _schedule_auto_return(self, cam: CameraRecord) -> None:
        self._cancel_auto_return(cam.camera_id)
        timeout = cam.ptz.auto_return_seconds
        if timeout <= 0 or not cam.ptz.home_preset or self._hold_return_by_camera.get(cam.camera_id):
            return

        self._return_deadlines[cam.camera_id] = time.monotonic() + timeout

        async def _runner() -> None:
            try:
                await asyncio.sleep(timeout)
                if self._hold_return_by_camera.get(cam.camera_id):
                    return
                if cam.ptz.pre_return_preset:
                    await self._async_call_ptz(cam, "preset", cam.ptz.pre_return_preset)
                    await asyncio.sleep(1.0)
                if cam.ptz.home_preset:
                    await self._async_call_ptz(cam, "preset", cam.ptz.home_preset)
                if cam.ptz.has_zoom:
                    self._zoom_tracker.on_home(cam.camera_id)
                    self._schedule_zoom_poll(cam.camera_id, delay=2.5)
                self._return_deadlines.pop(cam.camera_id, None)
                self._auto_return_tasks.pop(cam.camera_id, None)
                self._broadcast_camera_ptz(cam.camera_id, toast=f"{cam.name}: автовозврат домой")
            except asyncio.CancelledError:
                return
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("PTZ auto-return %s failed: %s", cam.camera_id, err)
                self._return_deadlines.pop(cam.camera_id, None)
            finally:
                if self._auto_return_tasks.get(cam.camera_id) is asyncio.current_task():
                    self._auto_return_tasks.pop(cam.camera_id, None)

        self._auto_return_tasks[cam.camera_id] = self._create_bg_task(
            _runner(), f"alice_tv_control_auto_return_{cam.camera_id}"
        )

    def _resolve_preset(self, cam: CameraRecord, argument: str | None) -> PtzPresetSpec | None:
        if not argument:
            return None
        arg = argument.strip()
        for spec in cam.ptz.presets:
            if spec.id == arg or spec.role == arg:
                return spec
        if arg.isdigit():
            idx = int(arg) - 1
            if 0 <= idx < len(cam.ptz.presets):
                return cam.ptz.presets[idx]
        return None

    async def async_dismiss_tv_viewer(self, area_id: str | None) -> bool:
        """Dismiss the TV cameras kiosk in `area_id` if a TV client is connected."""
        if not self.enabled:
            return False
        aid = (area_id or "").strip() or self.default_area_id()
        tv_sid = f"tv:{aid}"
        if self._session_client_count(tv_sid) <= 0:
            return False
        state = self.get_session_state(tv_sid, aid)
        state.mode = "grid"
        state.ptz_mode = False
        self.broadcast(tv_sid, "close", {"area_id": aid, "session_id": tv_sid})
        return True

    async def _async_launch_tv_app(
        self, area_id: str, *, camera_id: str | None = None, mode: str | None = None
    ) -> None:
        areas = discover_room_media(self.hass)
        target = resolve_target_tv(
            speaker_entity_id=None,
            speaker_area_id=area_id,
            discovered_by_area={aid: b.primary_tv for aid, b in areas.items() if b.primary_tv},
            manual_bindings=self._manual_bindings_fn(self.hass, self.entry),
            auto_bind_by_area=bool(self.entry.options.get(CONF_AUTO_BIND_BY_AREA, True)),
            fallback_area_id=self.entry.options.get(CONF_FALLBACK_AREA_ID),
        )
        if not target:
            _LOGGER.debug("No TargetTV found in area %s for camera viewer launch", area_id)
            return

        await self._wake_fn(self.hass, self.entry, target, CMD_POWER_ON)
        ha_url = self.get_ha_lan_url()
        has_area_device = any(
            str(rec.get("area_id") or "").strip() == area_id
            for rec in self.paired_devices.values()
        )
        if not self.allow_lan_no_auth and not has_area_device:
            grant = self.pairing.create_qr_pairing(
                name=f"TV ({area_id})",
                area_id=area_id,
                role="ptz",
                ttl=60.0,
            )
            deep_link = build_pair_deep_link(ha_url, grant.exchange_code, area_id)
        else:
            deep_link = build_deep_link(
                self.app_uri,
                ha_url=ha_url,
                area_id=area_id,
                camera_id=camera_id,
                mode=mode,
            )
        if target.platform == PLATFORM_ANDROID_TV and target.remote_entity_id:
            await self.hass.services.async_call(
                "remote",
                "turn_on",
                target={"entity_id": target.remote_entity_id},
                service_data={"activity": deep_link},
                blocking=False,
            )

    async def async_execute_action(
        self,
        *,
        action: str,
        area_id: str | None = None,
        session_id: str | None = None,
        camera_id: str | None = None,
        argument: str | None = None,
        speaker_entity_id: str | None = None,
        from_voice: bool = False,
        timed_ptz: bool = False,
        keep_moving: bool = False,
    ) -> dict[str, Any]:
        """Execute a camera viewer or PTZ command for a device session (or room TV if voiced)."""
        if not self._cameras:
            await self.async_refresh_cameras()

        aid = (area_id or "").strip() or self.default_area_id()
        if from_voice:
            sid = f"tv:{aid}"
        else:
            sid, aid = self.resolve_session_id(session_id, aid)
        state = self.get_session_state(sid, aid)
        toast: str | None = None
        reply_msg: str | None = None

        if action == CAM_ACT_FOCUS_CAMERA:
            if camera_id and self.get_camera(camera_id):
                self._focused_camera_by_session[sid] = camera_id
                if self.grid_mode == GRID_MODE_ADAPTIVE:
                    self._broadcast_if_selection_changed()
            return {"ok": True, "state": self.build_state_payload(aid, session_id=sid)}

        if action == CAM_ACT_REFRESH:
            await self.async_refresh_cameras(force=True)
            self._broadcast_all_sessions()
            return {"ok": True, "state": self.build_state_payload(aid, session_id=sid)}

        if action == CAM_ACT_CAST_TO_TV:
            tv_sid = f"tv:{aid}"
            tv_state = self.get_session_state(tv_sid, aid)
            areas = discover_room_media(self.hass)
            area_label = areas[aid].area_name if aid in areas else aid
            target_cam = (
                None
                if argument == "grid"
                else self.get_camera(camera_id or state.active_camera)
            )
            if target_cam is None:
                tv_state.mode = "grid"
                tv_state.ptz_mode = False
                self._broadcast_state(tv_sid, toast=f"Сетка камер ({area_label})")
                await self._async_launch_tv_app(aid, mode="grid")
                toast = f"Сетка отправлена на ТВ ({area_label})"
            else:
                tv_state.mode = "fullscreen"
                tv_state.active_camera = target_cam.camera_id
                tv_state.quality = target_cam.default_quality
                tv_state.ptz_mode = False
                self._focused_camera_by_session[tv_sid] = target_cam.camera_id
                self._broadcast_state(tv_sid, toast=target_cam.name)
                await self._async_launch_tv_app(
                    aid, camera_id=target_cam.camera_id, mode="fullscreen"
                )
                toast = f"{target_cam.name} → ТВ ({area_label})"
            return {
                "ok": True,
                "toast": toast,
                "state": self.build_state_payload(aid, session_id=sid),
            }

        if action == CAM_ACT_SHOW_GRID:
            state.mode = "grid"
            state.ptz_mode = False
            self._broadcast_state(sid)
            if from_voice:
                await self._async_launch_tv_app(aid, mode="grid")
                reply_msg = format_camera_voice_reply(CAM_ACT_SHOW_GRID)

        elif action == CAM_ACT_CLOSE:
            state.mode = "grid"
            state.ptz_mode = False
            self.broadcast(sid, "close", {"area_id": aid, "session_id": sid})
            reply_msg = format_camera_voice_reply(CAM_ACT_CLOSE)

        elif action in (CAM_ACT_SELECT_CAMERA, CAM_ACT_NEXT, CAM_ACT_PREV):
            if not self._cameras:
                reply_msg = format_camera_voice_reply(
                    action, error="Список камер Frigate пуст"
                )
            else:
                target_cam: CameraRecord | None = None
                if action == CAM_ACT_SELECT_CAMERA:
                    target_cam = self.get_camera(camera_id)
                else:
                    step = 1 if action == CAM_ACT_NEXT else -1
                    cur_idx = next(
                        (
                            i
                            for i, c in enumerate(self._cameras)
                            if c.camera_id == state.active_camera
                        ),
                        -1 if step > 0 else 0,
                    )
                    target_cam = self._cameras[(cur_idx + step) % len(self._cameras)]

                if target_cam is None:
                    reply_msg = format_camera_voice_reply(action, error="Камера не найдена")
                else:
                    state.mode = "fullscreen"
                    state.active_camera = target_cam.camera_id
                    self._focused_camera_by_session[sid] = target_cam.camera_id
                    state.quality = target_cam.default_quality
                    state.ptz_mode = False
                    toast = target_cam.name
                    self._broadcast_state(sid, toast=toast)
                    if target_cam.ptz.has_zoom:
                        self._schedule_zoom_poll(target_cam.camera_id, delay=0.0)
                    if from_voice:
                        await self._async_launch_tv_app(
                            aid, camera_id=target_cam.camera_id, mode="fullscreen"
                        )
                    reply_msg = format_camera_voice_reply(
                        action, camera_name=target_cam.name
                    )

        elif action == CAM_ACT_QUALITY:
            state.quality = "main" if (argument == "main" or (argument != "sub" and state.quality == "sub")) else "sub"
            self._broadcast_state(
                sid,
                toast=f"Качество: {'Высокое' if state.quality == 'main' else 'Низкое'}",
            )

        elif action == CAM_ACT_PTZ_LIST_PRESETS:
            cam = self.get_camera(camera_id or state.active_camera)
            if cam is None:
                reply_msg = format_camera_voice_reply(
                    action, error="Сначала откройте нужную камеру"
                )
            else:
                reply_msg = format_camera_presets_reply(cam)
                if cam.ptz.presets:
                    toast = f"{cam.name}: {len(cam.ptz.presets)} пресетов"
                    self._broadcast_state(sid, toast=toast, open_presets=True)
                else:
                    toast = f"{cam.name}: пресетов нет"
                    self._broadcast_state(sid, toast=toast)

        elif action == CAM_ACT_HELP:
            scope = (argument or "auto").strip().lower()
            active_cam = (
                self.get_camera(camera_id or state.active_camera)
                if (camera_id or state.mode == "fullscreen")
                else None
            )
            eff_mode = "fullscreen" if (camera_id and active_cam) else state.mode
            reply_msg = format_camera_help_reply(
                cameras=self._cameras,
                active_camera=active_cam,
                mode=eff_mode,
                quality=state.quality,
                scope=scope,
            )
            is_single = (
                scope not in ("cameras", "overview")
                and eff_mode == "fullscreen"
                and active_cam is not None
            )
            toast = f"Справка: {active_cam.name}" if is_single else "Справка по камерам"
            self._broadcast_state(sid, toast=toast)

        elif action == CAM_ACT_PTZ_HOLD_TOGGLE:
            cam = self.get_camera(camera_id or state.active_camera)
            if cam is None:
                reply_msg = format_camera_voice_reply(
                    action, error="Сначала выберите камеру"
                )
            else:
                new_hold = not self._hold_return_by_camera.get(cam.camera_id, False)
                self._hold_return_by_camera[cam.camera_id] = new_hold
                if new_hold:
                    self._cancel_auto_return(cam.camera_id)
                    toast = "Автовозврат приостановлен"
                else:
                    if cam.ptz.auto_return_seconds > 0:
                        self._schedule_auto_return(cam)
                    toast = "Автовозврат включён"
                self._broadcast_camera_ptz(cam.camera_id, toast=toast)

        elif action in (
            CAM_ACT_PTZ_MOVE,
            CAM_ACT_PTZ_STOP,
            CAM_ACT_PTZ_ZOOM,
            CAM_ACT_PTZ_FOCUS,
            CAM_ACT_PTZ_PRESET,
            CAM_ACT_PTZ_HOME,
            CAM_ACT_PTZ_TRACK_ON,
            CAM_ACT_PTZ_TRACK_OFF,
        ):
            cam = self.get_camera(camera_id or state.active_camera)
            if cam is None:
                reply_msg = format_camera_voice_reply(
                    action, error="Сначала выберите камеру"
                )
            elif not cam.ptz.is_ptz:
                reply_msg = format_camera_voice_reply(
                    action, error="Эта камера не поворотная"
                )
            elif action == CAM_ACT_PTZ_STOP:
                prev_motion = self._ptz_active_motion.pop(cam.camera_id, None)
                if prev_motion and prev_motion[0] == "zoom":
                    self._zoom_tracker.on_zoom_stop(cam.camera_id)
                    self._schedule_zoom_poll(cam.camera_id, delay=0.3)
                self._ptz_extend_requested.discard(cam.camera_id)
                self._cancel_ptz_stop(cam.camera_id)
                self._dispatch_ptz(cam, "stop")
            elif action == CAM_ACT_PTZ_MOVE:
                if not cam.ptz.has_pt:
                    reply_msg = format_camera_voice_reply(
                        action, error="Эта камера не поддерживает поворот"
                    )
                else:
                    direction = (argument or "left").strip().lower()
                    if direction not in ("left", "right", "up", "down"):
                        return {"ok": False, "error": "invalid direction"}
                    self._handle_ptz_motion(
                        cam,
                        "move",
                        direction,
                        timed_ptz=timed_ptz,
                        from_voice=from_voice,
                        keep_moving=keep_moving,
                    )
                    reply_msg = format_camera_voice_reply(action, argument=direction)
            elif action == CAM_ACT_PTZ_ZOOM:
                if not cam.ptz.has_zoom:
                    reply_msg = format_camera_voice_reply(
                        action, error="Эта камера не поддерживает зум"
                    )
                else:
                    zdir = "in" if argument == "in" else "out"
                    self._handle_ptz_motion(
                        cam,
                        "zoom",
                        zdir,
                        timed_ptz=timed_ptz,
                        from_voice=from_voice,
                        keep_moving=keep_moving,
                    )
                    reply_msg = format_camera_voice_reply(action, argument=zdir)
            elif action == CAM_ACT_PTZ_FOCUS:
                if not cam.ptz.has_focus:
                    reply_msg = format_camera_voice_reply(
                        action, error="Эта камера не поддерживает управление фокусом"
                    )
                else:
                    arg_norm = (argument or "").strip().lower()
                    if arg_norm in ("auto", "af", "autofocus"):
                        # Сбрасываем активное движение перед запуском однократного автофокуса
                        self._cancel_ptz_stop(cam.camera_id)
                        self._cancel_ptz_dispatch(cam.camera_id)
                        self._ptz_active_motion.pop(cam.camera_id, None)
                        self._ptz_extend_requested.discard(cam.camera_id)
                        if cam.ptz.autofocus_preset:
                            await self._async_call_ptz(
                                cam, "preset", cam.ptz.autofocus_preset
                            )
                        elif await self._zoom_tracker.async_ensure_hi3510_cgi(
                            async_get_clientsession(self.hass), cam.camera_id
                        ):
                            await self._async_call_ptz(cam, "preset", "preset062")
                        else:
                            await self._zoom_tracker.async_onvif_autofocus(
                                async_get_clientsession(self.hass), cam.camera_id
                            )
                        self._broadcast_camera_ptz(
                            cam.camera_id, toast="Автофокус (AF)"
                        )
                        reply_msg = format_camera_voice_reply(
                            action, argument="auto"
                        )
                    else:
                        fdir = (
                            "in"
                            if arg_norm in ("in", "near", "+", "plus")
                            else "out"
                        )
                        self._handle_ptz_motion(
                            cam,
                            "focus",
                            fdir,
                            timed_ptz=timed_ptz,
                            from_voice=from_voice,
                            keep_moving=keep_moving,
                        )
                        reply_msg = format_camera_voice_reply(
                            action, argument=fdir
                        )
            elif action == CAM_ACT_PTZ_HOME:
                if not cam.ptz.home_preset:
                    reply_msg = format_camera_voice_reply(
                        action, error="Домашний пресет не настроен"
                    )
                else:
                    self._cancel_auto_return(cam.camera_id)
                    if cam.ptz.pre_return_preset:
                        await self._async_call_ptz(cam, "preset", cam.ptz.pre_return_preset)
                        await asyncio.sleep(0.8)
                    await self._async_call_ptz(cam, "preset", cam.ptz.home_preset)
                    if cam.ptz.has_zoom:
                        self._zoom_tracker.on_home(cam.camera_id)
                        self._schedule_zoom_poll(cam.camera_id, delay=2.5)
                    self._broadcast_camera_ptz(cam.camera_id, toast=f"{cam.name}: дом")
                    reply_msg = format_camera_voice_reply(action)
            elif action in (CAM_ACT_PTZ_TRACK_ON, CAM_ACT_PTZ_TRACK_OFF):
                pid = (
                    cam.ptz.track_on_preset
                    if action == CAM_ACT_PTZ_TRACK_ON
                    else cam.ptz.track_off_preset
                )
                if not pid:
                    reply_msg = format_camera_voice_reply(
                        action, error="Слежение не поддерживается для этой камеры"
                    )
                else:
                    await self._async_call_ptz(cam, "preset", pid)
                    if action == CAM_ACT_PTZ_TRACK_ON:
                        self._schedule_auto_return(cam)
                    self._broadcast_camera_ptz(
                        cam.camera_id,
                        toast="Слежение включено"
                        if action == CAM_ACT_PTZ_TRACK_ON
                        else "Слежение выключено",
                    )
                    reply_msg = format_camera_voice_reply(action)
            elif action == CAM_ACT_PTZ_PRESET:
                spec = self._resolve_preset(cam, argument)
                if not spec:
                    reply_msg = format_camera_voice_reply(
                        action, error="Такой пресет не найден"
                    )
                else:
                    if spec.script and self.hass.services.has_service(
                        "script", spec.script.replace("script.", "", 1)
                    ):
                        await self.hass.services.async_call(
                            "script",
                            spec.script.replace("script.", "", 1),
                            blocking=True,
                        )
                    else:
                        await self._async_call_ptz(cam, "preset", spec.id)

                    if spec.role == "home":
                        self._cancel_auto_return(cam.camera_id)
                        if cam.ptz.has_zoom:
                            self._zoom_tracker.on_home(cam.camera_id)
                    else:
                        self._schedule_auto_return(cam)
                    if cam.ptz.has_zoom:
                        self._schedule_zoom_poll(cam.camera_id, delay=2.5)
                    self._broadcast_camera_ptz(cam.camera_id, toast=f"{cam.name}: {spec.label}")
                    reply_msg = format_camera_voice_reply(
                        action, preset_name=spec.label
                    )

        if from_voice and self.voice_responses and speaker_entity_id and reply_msg:
            self.hass.async_create_task(
                self._announce_fn(self.hass, speaker_entity_id, reply_msg)
            )

        return {"ok": True, "reply": reply_msg, "state": self.build_state_payload(aid, session_id=sid)}
