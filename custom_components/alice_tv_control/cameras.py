"""Pure Frigate camera discovery, PTZ preset mapping, voice intents, and LAN auth."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hmac
import io
import ipaddress
import re
import socket
from typing import Any
from urllib.parse import urlencode, urlsplit

from .const import (
    CAM_ACT_CLOSE,
    CAM_ACT_HELP,
    CAM_ACT_NEXT,
    CAM_ACT_PREV,
    CAM_ACT_PTZ_HOME,
    CAM_ACT_PTZ_LIST_PRESETS,
    CAM_ACT_PTZ_MOVE,
    CAM_ACT_PTZ_PRESET,
    CAM_ACT_PTZ_TRACK_OFF,
    CAM_ACT_PTZ_TRACK_ON,
    CAM_ACT_PTZ_ZOOM,
    CAM_ACT_PTZ_FOCUS,
    CAM_ACT_SELECT_CAMERA,
    CAM_ACT_SHOW_GRID,
    CONF_CAMERAS_ALIASES,
    CONF_CAMERAS_DEFAULT_AREA,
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
    CONF_CAMERAS_PTZ_CONFIG,
    CONF_CAMERAS_PTZ_STEP_SECONDS,
    CONF_CAMERAS_PTZ_ZOOM_SCALING,
    CONF_CAMERAS_SIDEBAR_PANEL,
    CONF_CAMERAS_VOICE_RESPONSES,
    CONF_FRIGATE_URL,
    CONF_GO2RTC_URL,
    DANGEROUS_ASECAM_PRESETS,
    DEFAULT_CAMERA_ALIASES,
    DEFAULT_CAMERA_PTZ_CONFIG,
    GRID_MODE_ADAPTIVE,
    GRID_MODE_MOSAIC,
    GRID_MODE_SNAPSHOTS,
    GRID_MODE_WEBRTC,
    GRID_POLICY_ALWAYS_LIVE,
    GRID_POLICY_ALWAYS_SNAPSHOT,
    GRID_POLICY_AUTO,
    VALID_GRID_LAYOUTS,
    VALID_GRID_POLICIES,
)
from .pairing import has_proxy_headers, is_private_lan_ip
from .router import normalize_phrase
from .templates import MAX_YANDEX_PHRASES_PER_SCENARIO

CAMERA_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
STREAM_ID_RE = re.compile(r"^[a-zA-Z0-9_.-]{1,80}$")
SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9:_-]{1,64}$")


def normalize_session_id(raw: str | None, *, area_id: str) -> str:
    """Normalize per-device viewer session ID, defaulting to the room TV session."""
    val = (raw or "").strip()
    if val and SESSION_ID_RE.match(val):
        return val
    return f"tv:{area_id}"


def derive_frigate_companion_urls(frigate_url: str) -> tuple[str, str]:
    """Derive default `(go2rtc_url, mosaic_url)` on `:1984` and `:8095` from a Frigate URL."""
    raw = (frigate_url or "").strip().rstrip("/")
    if not raw:
        return ("", "")
    parsed = urlsplit(raw)
    if not parsed.scheme or not parsed.hostname:
        return ("", "")
    host = parsed.hostname
    host_fmt = f"[{host}]" if ":" in host else host
    return (
        f"{parsed.scheme}://{host_fmt}:1984",
        f"{parsed.scheme}://{host_fmt}:8095",
    )


def detect_local_lan_ip() -> str:
    """Detect primary non-loopback LAN IPv4 address without sending network traffic."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("1.1.1.1", 80))
            ip = str(sock.getsockname()[0] or "").strip()
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        return ""
    return ""


def sort_sensor_prefixes(prefixes: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Order sensor prefixes by descending length so longer camera IDs match first."""
    return sorted(prefixes, key=lambda item: len(item[0]), reverse=True)


def encode_snapshot_frame(camera_id: str, jpeg_bytes: bytes) -> bytes:
    """Pack `[1B cid_len | utf8 camera_id | jpeg bytes]` binary WebSocket frame."""
    cid_b = camera_id.encode("utf-8")
    if not cid_b or len(cid_b) > 255:
        raise ValueError("Invalid camera_id for snapshot frame")
    return bytes([len(cid_b)]) + cid_b + jpeg_bytes


def decode_snapshot_frame(packet: bytes) -> tuple[str, bytes]:
    """Unpack binary WebSocket snapshot frame into `(camera_id, jpeg_bytes)`."""
    if not packet or len(packet) < 2:
        raise ValueError("Truncated snapshot frame")
    cid_len = packet[0]
    if cid_len == 0 or len(packet) < 1 + cid_len:
        raise ValueError("Invalid snapshot frame header")
    return packet[1 : 1 + cid_len].decode("utf-8"), packet[1 + cid_len :]

_RU_NUMBERS = {
    1: ("один", "первый"),
    2: ("два", "второй"),
    3: ("три", "третий"),
    4: ("четыре", "четвертый"),
}


@dataclass(frozen=True, slots=True)
class PtzPresetSpec:
    """Single safe PTZ preset exposed to UI and voice."""

    id: str
    label: str
    role: str = ""
    script: str | None = None
    voice: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "role": self.role,
            "script": self.script,
            "voice": list(self.voice),
        }


@dataclass(frozen=True, slots=True)
class CameraPtzInfo:
    """Normalized PTZ capabilities & preset policy for one camera."""

    has_pt: bool = False
    has_zoom: bool = False
    has_focus: bool = False
    home_preset: str | None = None
    pre_return_preset: str | None = None
    auto_return_seconds: int = 0
    track_on_preset: str | None = None
    track_off_preset: str | None = None
    autofocus_preset: str | None = None
    presets: tuple[PtzPresetSpec, ...] = ()
    raw_presets: tuple[str, ...] = ()

    @property
    def is_ptz(self) -> bool:
        return self.has_pt or self.has_zoom or bool(self.presets)

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_ptz": self.is_ptz,
            "has_pt": self.has_pt,
            "has_zoom": self.has_zoom,
            "has_focus": self.has_focus,
            "home_preset": self.home_preset,
            "pre_return_preset": self.pre_return_preset,
            "auto_return_seconds": self.auto_return_seconds,
            "track_on_preset": self.track_on_preset,
            "track_off_preset": self.track_off_preset,
            "autofocus_preset": self.autofocus_preset,
            "presets": [p.to_dict() for p in self.presets],
        }


@dataclass(frozen=True, slots=True)
class CameraRecord:
    """Resolved Frigate camera metadata merged with PTZ and Russian aliases."""

    camera_id: str
    entity_id: str
    name: str
    enabled: bool
    main_stream: str
    sub_stream: str
    ptz: CameraPtzInfo
    voice_phrases: tuple[str, ...] = ()
    default_quality: str = "main"
    streams: dict[str, str] = None  # type: ignore[assignment]
    grid_policy: str = GRID_POLICY_AUTO
    detect_enabled: bool = True
    motion_enabled: bool = True
    hidden: bool = False
    order: int | None = None

    def __post_init__(self) -> None:
        if self.streams is None:
            object.__setattr__(self, "streams", {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "camera_id": self.camera_id,
            "entity_id": self.entity_id,
            "name": self.name,
            "enabled": self.enabled,
            "hidden": self.hidden,
            "order": self.order,
            "main_stream": self.main_stream,
            "sub_stream": self.sub_stream,
            "default_quality": self.default_quality,
            "grid_policy": self.grid_policy,
            "detect_enabled": self.detect_enabled,
            "motion_enabled": self.motion_enabled,
            "streams": dict(self.streams),
            "ptz": self.ptz.to_dict(),
            "voice_phrases": list(self.voice_phrases),
        }


@dataclass(slots=True)
class CameraActivitySignal:
    """Tracked Frigate occupancy/motion state for adaptive grid scheduling."""

    object_active: bool = False
    object_last_changed: float = 0.0
    motion_active: bool = False
    motion_last_changed: float = 0.0


@dataclass(slots=True)
class RoomViewerState:
    """Live camera viewer state for a single client session (TV or browser/panel)."""

    area_id: str
    mode: str = "grid"  # "grid" | "fullscreen"
    active_camera: str | None = None
    quality: str = "main"  # "main" | "sub"
    ptz_mode: bool = False
    hold_return: bool = False
    return_deadline: float | None = None
    connected_clients: int = 0
    session_id: str = ""
    last_seen_mono: float = 0.0

    def __post_init__(self) -> None:
        if not self.session_id:
            self.session_id = f"tv:{self.area_id}"

    def to_dict(
        self,
        *,
        now_mono: float | None = None,
        hold_return: bool | None = None,
        return_deadline: float | None = None,
    ) -> dict[str, Any]:
        eff_hold = self.hold_return if hold_return is None else hold_return
        eff_deadline = self.return_deadline if return_deadline is None else return_deadline
        rem: int | None = None
        if eff_deadline is not None and now_mono is not None:
            rem = max(0, int(round(eff_deadline - now_mono)))
        return {
            "session_id": self.session_id,
            "area_id": self.area_id,
            "mode": self.mode,
            "active_camera": self.active_camera,
            "quality": self.quality,
            "ptz_mode": self.ptz_mode,
            "hold_return": eff_hold,
            "auto_return_remaining": rem,
            "connected_clients": self.connected_clients,
        }


@dataclass(frozen=True, slots=True)
class CameraVoiceCommand:
    """Matched voice intent command for TV cameras or PTZ."""

    action: str
    camera_id: str | None = None
    argument: str | None = None


@dataclass(frozen=True, slots=True)
class CameraIntentScenario:
    """Single Yandex Smart Home scenario (1 primary + up to 3 extra_phrases)."""

    primary: str
    extra: tuple[str, ...]
    command: CameraVoiceCommand


def _pick_streams(camera_id: str, cam_cfg: Mapping[str, Any]) -> tuple[str, str]:
    live_cfg = cam_cfg.get("live")
    streams_map = live_cfg.get("streams") if isinstance(live_cfg, Mapping) else None
    if not isinstance(streams_map, Mapping) or not streams_map:
        return camera_id, camera_id

    entries = [
        (str(label).strip(), str(stream).strip())
        for label, stream in streams_map.items()
        if str(stream).strip()
    ]
    if not entries:
        return camera_id, camera_id

    main_stream: str | None = None
    sub_stream: str | None = None
    for label, stream in entries:
        low_label = label.casefold()
        low_stream = stream.casefold()
        if any(tok in low_label for tok in ("высок", "main", "high", "hd")) and not main_stream:
            main_stream = stream
        elif any(tok in low_label for tok in ("низк", "sub", "low", "sd")) and not sub_stream:
            sub_stream = stream
        elif low_stream.endswith("_sub") and not sub_stream:
            sub_stream = stream

    if not main_stream:
        for _, stream in entries:
            if not stream.casefold().endswith("_sub"):
                main_stream = stream
                break
    if not main_stream:
        main_stream = entries[0][1]
    if not sub_stream:
        for _, stream in entries:
            if stream != main_stream:
                sub_stream = stream
                break
    if not sub_stream:
        sub_stream = main_stream
    return main_stream, sub_stream


def _humanize_camera_id(camera_id: str) -> str:
    clean = camera_id[7:] if camera_id.startswith("camera_") else camera_id
    return clean.replace("_", " ").strip().capitalize() or camera_id


def _format_default_preset_label(preset_id: str) -> str:
    m = re.match(r"^preset0*(\d+)$", preset_id, re.IGNORECASE)
    if m:
        return f"Пресет {int(m.group(1))}"
    return preset_id


def _build_ptz_info(
    camera_id: str,
    raw_ptz: Mapping[str, Any] | None,
    ptz_cfg_map: Mapping[str, Any] | None,
) -> CameraPtzInfo:
    raw = raw_ptz if isinstance(raw_ptz, Mapping) else {}
    features = {str(f).strip().casefold() for f in (raw.get("features") or [])}
    has_pt = bool({"pt", "pt-r", "pt-a"} & features)
    has_zoom = bool({"zoom", "zoom-r", "zoom-a"} & features)
    has_focus = "focus" in features

    raw_presets = [str(p).strip() for p in (raw.get("presets") or []) if str(p).strip()]
    safe_raw_presets = [p for p in raw_presets if p.casefold() not in DANGEROUS_ASECAM_PRESETS]

    cam_override = (
        ptz_cfg_map.get(camera_id)
        if isinstance(ptz_cfg_map, Mapping) and isinstance(ptz_cfg_map.get(camera_id), Mapping)
        else {}
    )
    if not cam_override and camera_id in DEFAULT_CAMERA_PTZ_CONFIG:
        cam_override = DEFAULT_CAMERA_PTZ_CONFIG[camera_id]

    mapped_specs: list[PtzPresetSpec] = []
    seen_ids: set[str] = set()
    raw_mapped = cam_override.get("presets") if isinstance(cam_override, Mapping) else None
    if isinstance(raw_mapped, Sequence) and not isinstance(raw_mapped, (str, bytes)):
        for item in raw_mapped:
            if not isinstance(item, Mapping):
                continue
            pid = str(item.get("id") or "").strip()
            if not pid or pid.casefold() in DANGEROUS_ASECAM_PRESETS or pid in seen_ids:
                continue
            # If Frigate reports presets and this camera uses whitelist, keep if in raw_presets OR script-backed
            if safe_raw_presets and pid not in safe_raw_presets and not item.get("script"):
                continue
            seen_ids.add(pid)
            voice_raw = item.get("voice") or ()
            voice_tuple = tuple(str(v).strip() for v in voice_raw if str(v).strip())
            mapped_specs.append(
                PtzPresetSpec(
                    id=pid,
                    label=str(item.get("label") or _format_default_preset_label(pid)).strip(),
                    role=str(item.get("role") or "").strip(),
                    script=(str(item["script"]).strip() if item.get("script") else None),
                    voice=voice_tuple,
                )
            )

    whitelist_only = bool(cam_override.get("whitelist_only")) if cam_override else False
    # Automatically treat huge OEM lists (e.g. ASECAM preset001..256) as whitelist-only
    if not whitelist_only and len(safe_raw_presets) > 20:
        whitelist_only = True

    if not whitelist_only:
        for pid in safe_raw_presets:
            if pid in seen_ids:
                continue
            seen_ids.add(pid)
            mapped_specs.append(
                PtzPresetSpec(id=pid, label=_format_default_preset_label(pid))
            )

    home_preset = (
        str(cam_override.get("home_preset")).strip()
        if cam_override and cam_override.get("home_preset")
        else None
    )
    if not home_preset:
        for spec in mapped_specs:
            if spec.role == "home":
                home_preset = spec.id
                break
    if home_preset and home_preset.casefold() in DANGEROUS_ASECAM_PRESETS:
        home_preset = None

    pre_return_preset = (
        str(cam_override.get("pre_return_preset")).strip()
        if cam_override and cam_override.get("pre_return_preset")
        else None
    )
    if pre_return_preset and pre_return_preset.casefold() in DANGEROUS_ASECAM_PRESETS:
        pre_return_preset = None

    track_on = (
        str(cam_override.get("track_on_preset")).strip()
        if cam_override and cam_override.get("track_on_preset")
        else None
    )
    track_off = (
        str(cam_override.get("track_off_preset")).strip()
        if cam_override and cam_override.get("track_off_preset")
        else None
    )
    if not track_on:
        track_on = next((s.id for s in mapped_specs if s.role == "track_on"), None)
    if not track_off:
        track_off = next((s.id for s in mapped_specs if s.role == "track_off"), None)

    autofocus_preset = (
        str(cam_override.get("autofocus_preset")).strip()
        if cam_override and cam_override.get("autofocus_preset")
        else None
    )
    if not autofocus_preset:
        autofocus_preset = next(
            (s.id for s in mapped_specs if s.role == "autofocus"), None
        )
    if autofocus_preset and autofocus_preset.casefold() in DANGEROUS_ASECAM_PRESETS:
        autofocus_preset = None

    try:
        auto_return = max(0, int(cam_override.get("auto_return_seconds") or 0))
    except (TypeError, ValueError):
        auto_return = 0

    return CameraPtzInfo(
        has_pt=has_pt,
        has_zoom=has_zoom,
        has_focus=has_focus,
        home_preset=home_preset,
        pre_return_preset=pre_return_preset,
        auto_return_seconds=auto_return,
        track_on_preset=track_on,
        track_off_preset=track_off,
        autofocus_preset=autofocus_preset,
        presets=tuple(mapped_specs),
        raw_presets=tuple(safe_raw_presets[:64]),
    )


def parse_frigate_cameras(
    frigate_config: Mapping[str, Any] | None,
    ptz_info_by_camera: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    hide_disabled: bool = True,
    aliases_cfg: Mapping[str, Any] | None = None,
    ptz_cfg: Mapping[str, Any] | None = None,
    default_fullscreen_quality: str = "main",
) -> list[CameraRecord]:
    """Parse Frigate `/api/config` + `/api/<cam>/ptz/info` into ordered CameraRecords."""
    if not isinstance(frigate_config, Mapping):
        return []
    raw_cams = frigate_config.get("cameras")
    if not isinstance(raw_cams, Mapping):
        return []

    global_default_q = "sub" if str(default_fullscreen_quality).strip().lower() == "sub" else "main"
    ptz_map = ptz_info_by_camera or {}
    merged_aliases: dict[str, Any] = dict(DEFAULT_CAMERA_ALIASES)
    if isinstance(aliases_cfg, Mapping):
        for k, v in aliases_cfg.items():
            merged_aliases[str(k)] = v

    merged_ptz: dict[str, Any] = dict(DEFAULT_CAMERA_PTZ_CONFIG)
    if isinstance(ptz_cfg, Mapping):
        for k, v in ptz_cfg.items():
            merged_ptz[str(k)] = v

    records: list[CameraRecord] = []
    for cam_id in sorted(raw_cams.keys()):
        cam_id_str = str(cam_id).strip()
        if not CAMERA_ID_RE.match(cam_id_str):
            continue
        cam_cfg = raw_cams.get(cam_id)
        if not isinstance(cam_cfg, Mapping):
            continue
        enabled = bool(cam_cfg.get("enabled", True))
        if hide_disabled and not enabled:
            continue

        main_stream, sub_stream = _pick_streams(cam_id_str, cam_cfg)
        live_cfg = cam_cfg.get("live")
        raw_streams_map = live_cfg.get("streams") if isinstance(live_cfg, Mapping) else None
        streams_dict = (
            {
                str(k).strip(): str(v).strip()
                for k, v in raw_streams_map.items()
                if str(k).strip() and str(v).strip()
            }
            if isinstance(raw_streams_map, Mapping)
            else {}
        )
        cam_default_q = global_default_q
        detect_cfg = cam_cfg.get("detect")
        detect_enabled = (
            bool(detect_cfg.get("enabled", True))
            if isinstance(detect_cfg, Mapping)
            else True
        )
        motion_cfg = cam_cfg.get("motion")
        motion_enabled = (
            bool(motion_cfg.get("enabled", True))
            if isinstance(motion_cfg, Mapping)
            else True
        )
        grid_policy = GRID_POLICY_AUTO
        cam_hidden = False
        cam_order: int | None = None

        alias_entry = merged_aliases.get(cam_id_str)
        if isinstance(alias_entry, Mapping):
            display_name = str(alias_entry.get("name") or _humanize_camera_id(cam_id_str)).strip()
            raw_phrases = alias_entry.get("phrases") or []
            voice_phrases = tuple(
                str(p).strip() for p in raw_phrases if str(p).strip()
            )
            if str(alias_entry.get("default_quality") or "").strip().lower() in ("main", "sub"):
                cam_default_q = str(alias_entry["default_quality"]).strip().lower()
            if str(alias_entry.get("main_stream") or "").strip():
                main_stream = str(alias_entry["main_stream"]).strip()
            if str(alias_entry.get("sub_stream") or "").strip():
                sub_stream = str(alias_entry["sub_stream"]).strip()
            if "grid_policy" in alias_entry:
                grid_policy = normalize_grid_policy(alias_entry.get("grid_policy"))
            cam_hidden = bool(alias_entry.get("hidden", False))
            if alias_entry.get("order") is not None:
                try:
                    cam_order = max(0, int(alias_entry["order"]))
                except (TypeError, ValueError):
                    cam_order = None
        elif isinstance(alias_entry, str) and alias_entry.strip():
            display_name = alias_entry.strip()
            voice_phrases = (display_name.casefold(),)
        else:
            display_name = _humanize_camera_id(cam_id_str)
            voice_phrases = (display_name.casefold(),)

        ptz_info = _build_ptz_info(cam_id_str, ptz_map.get(cam_id_str), merged_ptz)

        records.append(
            CameraRecord(
                camera_id=cam_id_str,
                entity_id=f"camera.{cam_id_str}",
                name=display_name,
                enabled=enabled,
                main_stream=main_stream,
                sub_stream=sub_stream,
                ptz=ptz_info,
                voice_phrases=voice_phrases,
                default_quality=cam_default_q,
                streams=streams_dict,
                grid_policy=grid_policy,
                detect_enabled=detect_enabled,
                motion_enabled=motion_enabled,
                hidden=cam_hidden,
                order=cam_order,
            )
        )

    # Сначала включённые камеры; ручной order имеет приоритет, далее PTZ и алфавит
    records.sort(
        key=lambda c: (
            0 if c.enabled else 1,
            0 if c.order is not None else 1,
            c.order if c.order is not None else 0,
            0 if c.ptz.is_ptz else 1,
            c.name.casefold(),
        )
    )
    return records


def _chunk_phrases(
    phrases: Sequence[str],
    command: CameraVoiceCommand,
    max_phrases: int = MAX_YANDEX_PHRASES_PER_SCENARIO,
) -> list[CameraIntentScenario]:
    clean: list[str] = []
    seen: set[str] = set()
    for p in phrases:
        text = str(p).strip()
        norm = normalize_phrase(text)
        if text and norm and norm not in seen:
            seen.add(norm)
            clean.append(text)
    if not clean:
        return []
    step = max(1, int(max_phrases))
    out: list[CameraIntentScenario] = []
    for i in range(0, len(clean), step):
        chunk = clean[i : i + step]
        out.append(
            CameraIntentScenario(
                primary=chunk[0],
                extra=tuple(chunk[1:]),
                command=command,
            )
        )
    return out


def build_camera_intent_scenarios(
    cameras: Sequence[CameraRecord],
    *,
    max_phrases: int = MAX_YANDEX_PHRASES_PER_SCENARIO,
    include_disabled: bool = False,
) -> list[CameraIntentScenario]:
    """Build Yandex Smart Home camera & contextual PTZ intent scenarios (<=4 phrases each)."""
    scenarios: list[CameraIntentScenario] = []

    static_specs: list[tuple[CameraVoiceCommand, tuple[str, ...]]] = [
        (
            CameraVoiceCommand(action=CAM_ACT_SHOW_GRID),
            ("Покажи камеры", "Открой камеры", "Сетка камер", "Камеры на телевизоре"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_CLOSE),
            ("Закрой камеры", "Убери камеры", "Выключи камеры"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_NEXT),
            ("Следующая камера", "Дальше камера", "Переключи камеру"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PREV),
            ("Предыдущая камера", "Назад камера"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PTZ_MOVE, argument="left"),
            ("Камеру влево", "Поверни камеру влево", "Поверни влево"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PTZ_MOVE, argument="right"),
            ("Камеру вправо", "Поверни камеру вправо", "Поверни вправо"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PTZ_MOVE, argument="up"),
            ("Камеру вверх", "Поверни камеру вверх", "Подними камеру"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PTZ_MOVE, argument="down"),
            ("Камеру вниз", "Поверни камеру вниз", "Опусти камеру"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PTZ_ZOOM, argument="in"),
            ("Приблизь камеру", "Приблизь", "Увеличь камеру"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PTZ_ZOOM, argument="out"),
            ("Отдали камеру", "Отдали", "Уменьши камеру"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PTZ_HOME),
            ("Камеру домой", "Верни камеру домой", "Камера домой"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PTZ_TRACK_ON),
            ("Включи слежение", "Слежение включи", "Автослежение включи"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PTZ_TRACK_OFF),
            ("Выключи слежение", "Слежение выключи", "Автослежение выключи"),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_PTZ_LIST_PRESETS),
            (
                "Предустановки на камере",
                "Пресеты на камере",
                "Какие пресеты на камере",
                "Список пресетов камеры",
            ),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_HELP, argument="camera"),
            (
                "Расскажи про камеру",
                "Справка по камере",
                "Что умеет эта камера",
            ),
        ),
        (
            CameraVoiceCommand(action=CAM_ACT_HELP, argument="cameras"),
            (
                "Расскажи про камеры",
                "Справка по камерам",
                "Какие камеры есть",
            ),
        ),
    ]

    for idx, (word, ord_word) in _RU_NUMBERS.items():
        static_specs.append(
            (
                CameraVoiceCommand(action=CAM_ACT_PTZ_PRESET, argument=str(idx)),
                (f"Пресет {idx}", f"Пресет {word}", f"{ord_word.capitalize()} пресет"),
            )
        )

    used_phrases: set[str] = set()
    for cmd, phrases in static_specs:
        filtered = [p for p in phrases if normalize_phrase(p) not in used_phrases]
        for p in filtered:
            used_phrases.add(normalize_phrase(p))
        scenarios.extend(_chunk_phrases(filtered, cmd, max_phrases=max_phrases))

    # Per-camera direct voice triggers (max 4 phrases -> 1 Yandex scenario per camera)
    for cam in cameras:
        if not cam.enabled and not include_disabled:
            continue
        stems = list(cam.voice_phrases) or [cam.name.casefold()]
        cam_phrases: list[str] = []
        for stem in stems:
            for candidate in (f"Покажи {stem}", f"Камера {stem}"):
                norm = normalize_phrase(candidate)
                if norm not in used_phrases:
                    used_phrases.add(norm)
                    cam_phrases.append(candidate)
                if len(cam_phrases) >= max_phrases:
                    break
            if len(cam_phrases) >= max_phrases:
                break
        if cam_phrases:
            scenarios.extend(
                _chunk_phrases(
                    cam_phrases,
                    CameraVoiceCommand(action=CAM_ACT_SELECT_CAMERA, camera_id=cam.camera_id),
                    max_phrases=max_phrases,
                )
            )

    # Extra custom named preset phrases (beyond home/track_on/track_off already covered above)
    for cam in cameras:
        if not cam.enabled and not include_disabled:
            continue
        for preset in cam.ptz.presets:
            if preset.role in ("home", "track_on", "track_off") or not preset.voice:
                continue
            p_phrases: list[str] = []
            for v in preset.voice:
                for candidate in (f"Камеру на {v}", f"Включи {v}"):
                    norm = normalize_phrase(candidate)
                    if norm not in used_phrases:
                        used_phrases.add(norm)
                        p_phrases.append(candidate)
                    if len(p_phrases) >= max_phrases:
                        break
                if len(p_phrases) >= max_phrases:
                    break
            if p_phrases:
                scenarios.extend(
                    _chunk_phrases(
                        p_phrases,
                        CameraVoiceCommand(
                            action=CAM_ACT_PTZ_PRESET,
                            camera_id=cam.camera_id,
                            argument=preset.id,
                        ),
                        max_phrases=max_phrases,
                    )
                )

    return scenarios


def match_camera_voice_command(
    text: str, scenarios: Sequence[CameraIntentScenario]
) -> CameraVoiceCommand | None:
    """Match an incoming yandex_intent phrase against generated camera scenarios."""
    needle = normalize_phrase(text)
    if not needle:
        return None
    for sc in scenarios:
        if normalize_phrase(sc.primary) == needle:
            return sc.command
        for phrase in sc.extra:
            if normalize_phrase(phrase) == needle:
                return sc.command
    return None


def format_camera_voice_reply(
    action: str,
    *,
    camera_name: str | None = None,
    preset_name: str | None = None,
    argument: str | None = None,
    error: str | None = None,
) -> str:
    """Build a short natural Russian confirmation or error message for Alice."""
    if error:
        return error

    if action == CAM_ACT_SHOW_GRID:
        return "Открываю камеры"
    if action == CAM_ACT_CLOSE:
        return "Закрываю камеры"
    if action in (CAM_ACT_SELECT_CAMERA, CAM_ACT_NEXT, CAM_ACT_PREV):
        return f"Показываю {camera_name}" if camera_name else "Переключаю камеру"
    if action == CAM_ACT_PTZ_MOVE:
        dir_map = {
            "left": "влево",
            "right": "вправо",
            "up": "вверх",
            "down": "вниз",
        }
        return f"Поворачиваю {dir_map.get(argument or '', 'камеру')}"
    if action == CAM_ACT_PTZ_ZOOM:
        return "Приближаю" if argument == "in" else "Отдаляю"
    if action == CAM_ACT_PTZ_FOCUS:
        if (argument or "").strip().lower() in ("auto", "af", "autofocus"):
            return "Включаю автофокус"
        return "Фокус ближе" if argument == "in" else "Фокус дальше"
    if action == CAM_ACT_PTZ_HOME:
        return "Возвращаю камеру домой"
    if action == CAM_ACT_PTZ_TRACK_ON:
        return "Включаю слежение"
    if action == CAM_ACT_PTZ_TRACK_OFF:
        return "Выключаю слежение"
    if action == CAM_ACT_PTZ_PRESET:
        return f"Включаю {preset_name}" if preset_name else "Переключаю пресет"
    return "Готово"


def format_camera_presets_reply(cam: CameraRecord) -> str:
    """Build a Russian TTS summary of available presets for the active camera."""
    if not cam.ptz.is_ptz or not cam.ptz.presets:
        return f"На камере {cam.name} предустановок нет"

    numbered: list[str] = []
    for idx, preset in enumerate(cam.ptz.presets[:4], start=1):
        if preset.role == "home":
            numbered.append(f"{idx} — {preset.label} (команда «Камеру домой»)")
        elif preset.role == "track_on":
            numbered.append(f"{idx} — {preset.label} (команда «Включи слежение»)")
        elif preset.role == "track_off":
            numbered.append(f"{idx} — {preset.label} (команда «Выключи слежение»)")
        else:
            numbered.append(f"{idx} — {preset.label}")

    extra_voice = [
        f"«Камеру на {preset.voice[0]}»"
        for preset in cam.ptz.presets
        if preset.role not in ("home", "track_on", "track_off") and preset.voice
    ]

    text = f"Предустановки камеры {cam.name}: " + ", ".join(numbered)
    if extra_voice:
        text += f". Голосом также доступно: {', '.join(extra_voice[:4])}"
    if len(cam.ptz.presets) > 4:
        text += f". Всего на экране {len(cam.ptz.presets)} пресетов"
    return text + "."


def format_camera_help_reply(
    *,
    cameras: Sequence[CameraRecord],
    active_camera: CameraRecord | None = None,
    mode: str = "grid",
    quality: str = "main",
    scope: str = "auto",
) -> str:
    """Build concise Russian TTS help for single-camera mode or multi-camera overview."""
    eff_scope = (scope or "auto").strip().lower()
    if eff_scope not in ("cameras", "overview") and mode == "fullscreen" and active_camera is not None:
        cam = active_camera
        if cam.ptz.has_pt and cam.ptz.has_zoom:
            kind = "поворотная с зумом"
        elif cam.ptz.is_ptz:
            kind = "поворотная"
        else:
            kind = "фиксированная"

        q_label = "низкое" if str(quality).lower() == "sub" else "высокое"
        details: list[str] = [f"Камера {cam.name}: {kind}", f"качество {q_label}"]
        if cam.ptz.presets:
            sample = ", ".join(p.label for p in cam.ptz.presets[:3])
            suffix = " и другие" if len(cam.ptz.presets) > 3 else ""
            details.append(f"пресетов {len(cam.ptz.presets)} ({sample}{suffix})")
        if cam.ptz.auto_return_seconds > 0:
            sec = cam.ptz.auto_return_seconds
            ret_str = f"{sec // 60} мин" if sec % 60 == 0 else f"{sec} сек"
            details.append(f"автовозврат домой через {ret_str}")

        if cam.ptz.is_ptz:
            cmds = ["Камеру влево", "вправо", "вверх", "вниз"]
            if cam.ptz.has_zoom:
                cmds.append("Приблизь")
            if cam.ptz.home_preset:
                cmds.append("Камеру домой")
            if cam.ptz.track_on_preset:
                cmds.append("Включи слежение")
            if cam.ptz.presets:
                cmds.append(f"Пресет 1–{len(cam.ptz.presets)} или Предустановки на камере")
            hint = f"Голосом: {', '.join(cmds)}."
        else:
            hint = "Голосом: Следующая камера, Предыдущая камера, Покажи камеры или Закрой камеры."
        return f"{', '.join(details)}. {hint}"

    enabled = [c for c in cameras if c.enabled]
    if not enabled:
        return "Активных камер сейчас нет."

    names = [c.name for c in enabled]
    ptz_cnt = sum(1 for c in enabled if c.ptz.is_ptz)
    head = (
        f"Сейчас открыта камера {active_camera.name}. "
        if mode == "fullscreen" and active_camera is not None
        else ""
    )
    list_str = ", ".join(names[:5]) + (f" и ещё {len(names) - 5}" if len(names) > 5 else "")
    ptz_part = f". Поворотных: {ptz_cnt}." if ptz_cnt else "."
    return (
        f"{head}Всего камер: {len(enabled)} — {list_str}{ptz_part} "
        "Скажите «Покажи» и название камеры, «Покажи камеры», «Следующая камера» или «Закрой камеры». "
        "Внутри камеры скажите «Расскажи про камеру»."
    )


def is_authorized_request(
    remote_ip: str | None,
    provided_token: str | None,
    expected_token: str | None,
    *,
    allow_lan_no_auth: bool = True,
    headers: Mapping[str, str] | None = None,
) -> bool:
    """Authorize TV/browser requests via explicit token or direct private/loopback LAN IP."""
    exp = (expected_token or "").strip()
    prov = (provided_token or "").strip()
    if exp and prov and hmac.compare_digest(prov, exp):
        return True

    if not allow_lan_no_auth or not remote_ip or has_proxy_headers(headers):
        return False

    clean_ip = remote_ip.strip().split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(clean_ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_private or addr.is_loopback or addr.is_link_local)


def build_deep_link(
    app_uri: str,
    *,
    ha_url: str | None = None,
    area_id: str | None = None,
    camera_id: str | None = None,
    mode: str | None = None,
    token: str | None = None,
) -> str:
    """Build `alicecam://open?...` deep-link for launching the Android TV kiosk APK."""
    base = (app_uri or "alicecam://open").strip()
    params: dict[str, str] = {}
    if ha_url:
        params["ha_url"] = ha_url.rstrip("/")
    if area_id:
        params["area"] = area_id
    if camera_id:
        params["camera"] = camera_id
    if mode:
        params["mode"] = mode
    if token:
        params["token"] = token
    if not params:
        return base
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}{urlencode(params)}"


def normalize_grid_mode(raw: str | None) -> str:
    """Normalize grid mode values (including legacy names) to `mosaic` or `snapshots`."""
    val = str(raw or "").strip().lower()
    if val in (GRID_MODE_SNAPSHOTS, "eco_snapshots", "fast_snapshots"):
        return GRID_MODE_SNAPSHOTS
    return GRID_MODE_MOSAIC


def normalize_grid_layout(raw: str | None) -> str:
    """Normalize grid layout preset to `auto`, `2x2`, `3x2`, `3x3`, or `4x3`."""
    val = str(raw or "").strip().lower()
    if val in VALID_GRID_LAYOUTS:
        return val
    return "auto"


def normalize_grid_policy(raw: str | None) -> str:
    """Normalize per-camera adaptive grid policy."""
    val = str(raw or "").strip().lower()
    if val in VALID_GRID_POLICIES:
        return val
    return GRID_POLICY_AUTO


def _pick_rotated(
    candidates: Sequence[CameraRecord],
    slots: int,
    now: float,
    rotation_seconds: float,
) -> list[CameraRecord]:
    """Select up to `slots` cameras with fair time-sliced round-robin on overflow."""
    if slots <= 0 or not candidates:
        return []
    if len(candidates) <= slots:
        return list(candidates)
    rot = max(1.0, float(rotation_seconds)) if rotation_seconds > 0 else 15.0
    offset = int(max(0.0, now) // rot) % len(candidates)
    return [candidates[(offset + i) % len(candidates)] for i in range(slots)]


def select_live_grid_cameras(
    cameras: Sequence[CameraRecord],
    signals: Mapping[str, CameraActivitySignal],
    *,
    now: float,
    max_live: int = 3,
    hold_seconds: float = 15.0,
    rotation_seconds: float = 15.0,
    fill_idle_slots: bool = True,
    focused_camera_id: str | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Choose up to `max_live` cameras to stream via WebRTC in adaptive grid mode."""
    cap = max(0, min(4, int(max_live)))
    if cap == 0:
        return [], {}

    eligible = [
        cam
        for cam in cameras
        if cam.enabled and cam.grid_policy != GRID_POLICY_ALWAYS_SNAPSHOT
    ]
    if not eligible:
        return [], {}

    selected_ids: list[str] = []
    reasons: dict[str, str] = {}
    chosen_set: set[str] = set()

    def _add(cam: CameraRecord, reason: str) -> None:
        if len(selected_ids) >= cap or cam.camera_id in chosen_set:
            return
        chosen_set.add(cam.camera_id)
        selected_ids.append(cam.camera_id)
        reasons[cam.camera_id] = reason

    # Tier 1: Pinned always_live cameras
    for cam in eligible:
        if cam.grid_policy == GRID_POLICY_ALWAYS_LIVE:
            _add(cam, "always_live")

    if len(selected_ids) >= cap:
        return selected_ids, reasons

    hold_win = max(0.0, float(hold_seconds))
    remaining_cams = [c for c in eligible if c.camera_id not in chosen_set]

    active_objects: list[CameraRecord] = []
    hold_objects: list[tuple[float, int, CameraRecord]] = []
    active_motion: list[CameraRecord] = []
    hold_motion: list[tuple[float, int, CameraRecord]] = []

    for idx, cam in enumerate(remaining_cams):
        sig = signals.get(cam.camera_id)
        if sig is None:
            continue
        if sig.object_active:
            active_objects.append(cam)
        elif sig.object_last_changed > 0 and (now - sig.object_last_changed) <= hold_win:
            hold_objects.append((-sig.object_last_changed, idx, cam))
        elif cam.motion_enabled and sig.motion_active:
            active_motion.append(cam)
        elif (
            cam.motion_enabled
            and sig.motion_last_changed > 0
            and (now - sig.motion_last_changed) <= hold_win
        ):
            hold_motion.append((-sig.motion_last_changed, idx, cam))

    # Tier 2a: Active object occupancy (rotates fairly if more active than slots)
    for cam in _pick_rotated(active_objects, cap - len(selected_ids), now, rotation_seconds):
        _add(cam, "object")

    # Tier 2b: Object cooldown hold (most recent first)
    if len(selected_ids) < cap and hold_objects:
        hold_objects.sort()
        for _, _, cam in hold_objects:
            _add(cam, "object")
            if len(selected_ids) >= cap:
                break

    # Tier 3a: Active raw motion (only when motion_enabled; rotates fairly on overflow)
    if len(selected_ids) < cap and active_motion:
        for cam in _pick_rotated(active_motion, cap - len(selected_ids), now, rotation_seconds):
            _add(cam, "motion")

    # Tier 3b: Motion cooldown hold
    if len(selected_ids) < cap and hold_motion:
        hold_motion.sort()
        for _, _, cam in hold_motion:
            _add(cam, "motion")
            if len(selected_ids) >= cap:
                break

    # Tier 4: Fill remaining idle slots (focused camera first, then default camera order)
    if fill_idle_slots and len(selected_ids) < cap:
        idle_pool = [c for c in eligible if c.camera_id not in chosen_set]
        if focused_camera_id:
            idle_pool.sort(key=lambda c: 0 if c.camera_id == focused_camera_id else 1)
        for cam in idle_pool:
            _add(cam, "idle")
            if len(selected_ids) >= cap:
                break

    return selected_ids, reasons


def merge_settings_into_options(
    current_options: Mapping[str, Any],
    payload: Mapping[str, Any],
    *,
    known_cameras: Sequence[CameraRecord] = (),
) -> dict[str, Any]:
    """Merge structured TV Settings page payload into a ConfigEntry options dict."""
    opts: dict[str, Any] = dict(current_options)
    general = payload.get("general")
    if isinstance(general, Mapping):
        if "grid_mode" in general:
            opts[CONF_CAMERAS_GRID_MODE] = normalize_grid_mode(general.get("grid_mode"))
        if "grid_layout" in general:
            opts[CONF_CAMERAS_GRID_LAYOUT] = normalize_grid_layout(general.get("grid_layout"))
        if "grid_fps" in general:
            try:
                opts[CONF_CAMERAS_GRID_FPS] = max(
                    0.5, min(5.0, round(float(general["grid_fps"]), 1))
                )
            except (TypeError, ValueError):
                pass
        if "max_live_streams" in general:
            try:
                opts[CONF_CAMERAS_MAX_LIVE_STREAMS] = max(
                    1, min(4, int(general["max_live_streams"]))
                )
            except (TypeError, ValueError):
                pass
        if "live_hold_seconds" in general:
            try:
                opts[CONF_CAMERAS_LIVE_HOLD_SECONDS] = max(
                    5, min(120, int(general["live_hold_seconds"]))
                )
            except (TypeError, ValueError):
                pass
        if "live_rotation_seconds" in general:
            try:
                opts[CONF_CAMERAS_LIVE_ROTATION_SECONDS] = max(
                    5, min(120, int(general["live_rotation_seconds"]))
                )
            except (TypeError, ValueError):
                pass
        if "fill_idle_slots" in general:
            opts[CONF_CAMERAS_FILL_IDLE_SLOTS] = bool(general["fill_idle_slots"])
        if "sidebar_panel" in general:
            opts[CONF_CAMERAS_SIDEBAR_PANEL] = bool(general["sidebar_panel"])
        if "fullscreen_quality" in general:
            q = str(general.get("fullscreen_quality") or "").strip().lower()
            opts[CONF_CAMERAS_FULLSCREEN_QUALITY] = "sub" if q == "sub" else "main"
        if "hide_disabled" in general:
            opts[CONF_CAMERAS_HIDE_DISABLED] = bool(general["hide_disabled"])
        if "voice_responses" in general:
            opts[CONF_CAMERAS_VOICE_RESPONSES] = bool(general["voice_responses"])
        if "ptz_step_seconds" in general:
            try:
                opts[CONF_CAMERAS_PTZ_STEP_SECONDS] = max(
                    0.1, min(2.0, round(float(general["ptz_step_seconds"]), 2))
                )
            except (TypeError, ValueError):
                pass
        if "ptz_zoom_scaling" in general:
            opts[CONF_CAMERAS_PTZ_ZOOM_SCALING] = bool(general["ptz_zoom_scaling"])
        if "default_area" in general:
            opts[CONF_CAMERAS_DEFAULT_AREA] = str(general.get("default_area") or "").strip()
        for key, conf_key in (
            ("frigate_url", CONF_FRIGATE_URL),
            ("go2rtc_url", CONF_GO2RTC_URL),
            ("mosaic_url", CONF_CAMERAS_MOSAIC_URL),
        ):
            if key in general:
                raw_u = str(general.get(key) or "").strip().rstrip("/")
                if not raw_u or raw_u.startswith(("http://", "https://")):
                    opts[conf_key] = raw_u

    cam_updates = payload.get("cameras")
    if isinstance(cam_updates, Sequence) and not isinstance(cam_updates, (str, bytes)):
        aliases_cfg: dict[str, Any] = {
            k: dict(v) if isinstance(v, Mapping) else {"name": str(v)}
            for k, v in (
                opts.get(CONF_CAMERAS_ALIASES) or DEFAULT_CAMERA_ALIASES
            ).items()
        }
        ptz_cfg: dict[str, Any] = {
            k: dict(v) if isinstance(v, Mapping) else v
            for k, v in (
                opts.get(CONF_CAMERAS_PTZ_CONFIG) or DEFAULT_CAMERA_PTZ_CONFIG
            ).items()
        }
        known_map = {c.camera_id: c for c in known_cameras}

        for item in cam_updates:
            if not isinstance(item, Mapping):
                continue
            cid = str(item.get("camera_id") or "").strip()
            if not cid or not CAMERA_ID_RE.match(cid):
                continue

            entry_alias = dict(aliases_cfg.get(cid) or {})
            if not entry_alias.get("name") and cid in known_map:
                entry_alias["name"] = known_map[cid].name
            if "name" in item and str(item["name"]).strip():
                entry_alias["name"] = str(item["name"]).strip()

            dq = str(item.get("default_quality") or "").strip().lower()
            if dq in ("main", "sub"):
                entry_alias["default_quality"] = dq
            elif dq == "inherit":
                entry_alias.pop("default_quality", None)

            if "main_stream" in item:
                ms = str(item.get("main_stream") or "").strip()
                if ms and STREAM_ID_RE.match(ms):
                    entry_alias["main_stream"] = ms
                elif not ms:
                    entry_alias.pop("main_stream", None)

            if "sub_stream" in item:
                ss = str(item.get("sub_stream") or "").strip()
                if ss and STREAM_ID_RE.match(ss):
                    entry_alias["sub_stream"] = ss
                elif not ss:
                    entry_alias.pop("sub_stream", None)

            if "grid_policy" in item:
                gp = str(item.get("grid_policy") or "").strip().lower()
                if gp in (GRID_POLICY_ALWAYS_LIVE, GRID_POLICY_ALWAYS_SNAPSHOT):
                    entry_alias["grid_policy"] = gp
                elif gp == GRID_POLICY_AUTO:
                    entry_alias["grid_policy"] = GRID_POLICY_AUTO

            if "phrases" in item:
                raw_ph = item.get("phrases")
                if isinstance(raw_ph, str):
                    ph_items = [p.strip() for p in raw_ph.split(",") if p.strip()]
                elif isinstance(raw_ph, Sequence):
                    ph_items = [str(p).strip() for p in raw_ph if str(p).strip()]
                else:
                    ph_items = []
                # Сохраняем порядок и убираем дубликаты без учёта регистра
                seen_ph: set[str] = set()
                uniq_ph: list[str] = []
                for p in ph_items:
                    low = p.casefold()
                    if low not in seen_ph:
                        seen_ph.add(low)
                        uniq_ph.append(p)
                entry_alias["phrases"] = uniq_ph

            if "hidden" in item:
                if bool(item.get("hidden")):
                    entry_alias["hidden"] = True
                else:
                    entry_alias.pop("hidden", None)

            if "order" in item:
                raw_ord = item.get("order")
                if raw_ord is None or raw_ord == "":
                    entry_alias.pop("order", None)
                else:
                    try:
                        entry_alias["order"] = max(0, int(raw_ord))
                    except (TypeError, ValueError):
                        pass

            aliases_cfg[cid] = entry_alias

            if any(
                k in item
                for k in ("auto_return_seconds", "home_preset", "autofocus_preset", "presets")
            ):
                entry_ptz = dict(ptz_cfg.get(cid) or {})
                if "auto_return_seconds" in item:
                    try:
                        entry_ptz["auto_return_seconds"] = max(
                            0, min(3600, int(item["auto_return_seconds"]))
                        )
                    except (TypeError, ValueError):
                        pass
                if "home_preset" in item:
                    hp = str(item.get("home_preset") or "").strip()
                    if hp and hp.casefold() not in DANGEROUS_ASECAM_PRESETS:
                        entry_ptz["home_preset"] = hp
                    elif not hp:
                        entry_ptz.pop("home_preset", None)
                if "autofocus_preset" in item:
                    afp = str(item.get("autofocus_preset") or "").strip()
                    if afp and afp.casefold() not in DANGEROUS_ASECAM_PRESETS:
                        entry_ptz["autofocus_preset"] = afp
                    elif not afp:
                        entry_ptz.pop("autofocus_preset", None)
                if "presets" in item and isinstance(item.get("presets"), Sequence) and not isinstance(item.get("presets"), (str, bytes)):
                    # Сохраняем script из прежней конфигурации пресетов, если он был задан
                    prev_scripts: dict[str, str] = {}
                    for prev_p in entry_ptz.get("presets") or []:
                        if isinstance(prev_p, Mapping) and prev_p.get("id") and prev_p.get("script"):
                            prev_scripts[str(prev_p["id"]).strip()] = str(prev_p["script"]).strip()
                    clean_presets: list[dict[str, Any]] = []
                    seen_pids: set[str] = set()
                    for p in item["presets"]:
                        if not isinstance(p, Mapping):
                            continue
                        pid = str(p.get("id") or "").strip()
                        if not pid or pid in seen_pids or pid.casefold() in DANGEROUS_ASECAM_PRESETS:
                            continue
                        seen_pids.add(pid)
                        p_obj: dict[str, Any] = {
                            "id": pid,
                            "label": str(p.get("label") or pid).strip(),
                        }
                        role_val = str(p.get("role") or "").strip()
                        if role_val:
                            p_obj["role"] = role_val
                        raw_v = p.get("voice")
                        if isinstance(raw_v, str):
                            v_list = [v.strip() for v in raw_v.split(",") if v.strip()]
                        elif isinstance(raw_v, Sequence):
                            v_list = [str(v).strip() for v in raw_v if str(v).strip()]
                        else:
                            v_list = []
                        if v_list:
                            p_obj["voice"] = v_list
                        if pid in prev_scripts:
                            p_obj["script"] = prev_scripts[pid]
                        clean_presets.append(p_obj)
                    entry_ptz["presets"] = clean_presets
                if entry_ptz:
                    ptz_cfg[cid] = entry_ptz

        opts[CONF_CAMERAS_ALIASES] = aliases_cfg
        opts[CONF_CAMERAS_PTZ_CONFIG] = ptz_cfg

    return opts


def has_external_webrtc_candidates(candidates: Any) -> bool:
    """Return True when go2rtc WebRTC candidates include STUN/TURN or a public/external host."""
    if not isinstance(candidates, (list, tuple)):
        return False
    for item in candidates:
        raw = str(item or "").strip()
        if not raw:
            continue
        low = raw.lower()
        if low.startswith(("stun:", "turn:", "turns:")):
            return True
        if raw.startswith("[") and "]" in raw:
            host = raw[1 : raw.index("]")].strip()
        elif raw.count(":") == 1:
            host = raw.split(":", 1)[0].strip()
        else:
            host = raw.strip()
        if host and not is_private_lan_ip(host):
            return True
    return False


def build_transport_plan(
    *,
    is_external: bool,
    frigate_external_webrtc: bool,
    mosaic_external_webrtc: bool,
) -> dict[str, list[str]]:
    """Return ordered transport preferences for single-camera and mosaic streams."""
    if not is_external:
        return {"camera": ["webrtc", "mp4"], "mosaic": ["webrtc", "mp4"]}
    return {
        "camera": ["webrtc", "mp4"] if frigate_external_webrtc else ["mp4", "webrtc"],
        "mosaic": ["webrtc", "mp4"] if mosaic_external_webrtc else ["mp4", "webrtc"],
    }


def render_qr_svg(text: str) -> bytes | None:
    """Render a QR code as SVG bytes using segno (bundled in HA) or pyqrcode."""
    payload = str(text or "").strip()
    if not payload:
        return None
    try:
        import segno  # type: ignore[import-not-found]
    except ImportError:
        segno = None
    if segno is not None:
        buf = io.BytesIO()
        qr = segno.make(payload, error="m")
        qr.save(
            buf,
            kind="svg",
            scale=4,
            border=2,
            light="#ffffff",
            dark="#111827",
            xmldecl=False,
        )
        return buf.getvalue()
    try:
        import pyqrcode  # type: ignore[import-not-found]
    except ImportError:
        return None
    buf = io.BytesIO()
    qr = pyqrcode.create(payload, error="M")
    qr.svg(
        buf,
        scale=4,
        quiet_zone=2,
        background="#ffffff",
        module_color="#111827",
        xmldecl=False,
    )
    return buf.getvalue()

