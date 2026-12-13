"""Platform-specific command adapters (pure logic, easily unit-tested)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from typing import Any

from .const import (
    CMD_APP_KINOPOISK,
    CMD_APP_YOUTUBE,
    CMD_MUTE,
    CMD_MY_WAVE,
    CMD_NEXT_TRACK,
    CMD_PAUSE,
    CMD_PLAY,
    CMD_POWER_OFF,
    CMD_POWER_ON,
    CMD_PREVIOUS_TRACK,
    CMD_STOP,
    CMD_TRANSFER_MUSIC,
    CMD_VOLUME_DOWN,
    CMD_VOLUME_UP,
    DEFAULT_KINOPOISK_ACTIVITY,
    DEFAULT_MA_WAVE_URI,
    DEFAULT_MY_WAVE_URI,
    DEFAULT_VOLUME_STEPS,
    DEFAULT_WEBOSTV_KINOPOISK_SOURCE,
    DEFAULT_WEBOSTV_YOUTUBE_SOURCE,
    DEFAULT_YOUTUBE_ACTIVITY,
    PLATFORM_ANDROID_TV,
    PLATFORM_GENERIC,
    PLATFORM_MUSIC_ASSISTANT,
    PLATFORM_WEBOSTV,
    WAVE_MODE_MUSIC_ASSISTANT,
    WAVE_MODE_TV_APP,
)


@dataclass(frozen=True, slots=True)
class TargetTV:
    """Resolved target television or media player in a room."""

    entity_id: str
    platform: str
    area_id: str | None = None
    remote_entity_id: str | None = None
    ma_player_entity_id: str | None = None
    friendly_name: str = ""
    wol_macs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AdapterOptions:
    """User-configurable adapter behavior."""

    youtube_activity: str = DEFAULT_YOUTUBE_ACTIVITY
    kinopoisk_activity: str = DEFAULT_KINOPOISK_ACTIVITY
    my_wave_uri: str = DEFAULT_MY_WAVE_URI
    my_wave_mode: str = WAVE_MODE_TV_APP
    ma_wave_uri: str = DEFAULT_MA_WAVE_URI
    webos_kinopoisk_source: str = DEFAULT_WEBOSTV_KINOPOISK_SOURCE
    webos_youtube_source: str = DEFAULT_WEBOSTV_YOUTUBE_SOURCE
    volume_steps: int = DEFAULT_VOLUME_STEPS


@dataclass(frozen=True, slots=True)
class ServiceCallSpec:
    """Declarative representation of a Home Assistant service call."""

    domain: str
    service: str
    target: dict[str, Any] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SpeakerTrackInfo:
    """Track metadata currently playing on a Yandex Station speaker."""

    speaker_entity_id: str
    title: str
    artist: str | None = None
    content_id: str | None = None
    album: str | None = None
    position: float | None = None
    duration: float | None = None


@dataclass(frozen=True, slots=True)
class ShadowTrackState:
    """In-memory playback state tracked for cloud-only speakers (`assumed_state: true`).

    Cloud-only Yandex speakers (e.g. IRBIS A) always report `state: idle` without
    track metadata in Home Assistant. Recording the track handed off to them allows
    pulling/pushing music back *from* that room with elapsed time preserved.
    """

    entity_id: str
    title: str
    artist: str | None = None
    content_id: str | None = None
    album: str | None = None
    base_position: float = 0.0
    duration: float | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_speaker_track_info(
        self,
        *,
        now: datetime | None = None,
        max_stale_seconds: float = 1800.0,
    ) -> SpeakerTrackInfo | None:
        """Compute current track & elapsed position, or None once ended/expired."""
        ref_now = now or datetime.now(timezone.utc)
        started = (
            self.started_at
            if self.started_at.tzinfo is not None
            else self.started_at.replace(tzinfo=timezone.utc)
        )
        if ref_now.tzinfo is None:
            ref_now = ref_now.replace(tzinfo=timezone.utc)

        elapsed = (ref_now - started).total_seconds()
        if elapsed < -5.0 or elapsed > max_stale_seconds:
            return None

        current_pos = max(0.0, float(self.base_position) + max(0.0, elapsed))
        if self.duration is not None and self.duration > 0:
            if current_pos > self.duration + 10.0:
                return None
            pos_out = compute_transfer_seek_position(
                current_pos, duration=self.duration, is_playing=False
            )
        else:
            pos_out = compute_transfer_seek_position(current_pos, is_playing=False)

        return SpeakerTrackInfo(
            speaker_entity_id=self.entity_id,
            title=self.title,
            artist=self.artist,
            content_id=self.content_id,
            album=self.album,
            position=pos_out,
            duration=self.duration,
        )


def compute_transfer_seek_position(
    position: float | None,
    *,
    duration: float | None = None,
    updated_at: datetime | str | None = None,
    now: datetime | None = None,
    is_playing: bool = False,
    min_seek_seconds: float = 3.0,
) -> float | None:
    """Compute the exact playback position (seconds) to seek to on handoff.

    Returns None when position is unknown or near the very beginning (< min_seek_seconds).
    """
    if position is None:
        return None
    try:
        pos = float(position)
    except (TypeError, ValueError):
        return None

    if is_playing and updated_at is not None:
        ts: datetime | None = None
        if isinstance(updated_at, datetime):
            ts = updated_at
        elif isinstance(updated_at, str):
            try:
                ts = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
            except ValueError:
                ts = None
        if ts is not None:
            ref_now = now or datetime.now(timezone.utc)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ref_now.tzinfo is None:
                ref_now = ref_now.replace(tzinfo=timezone.utc)
            delta = (ref_now - ts).total_seconds()
            if 0 < delta < 3600:
                pos += delta

    if duration is not None:
        try:
            dur = float(duration)
            if dur > 0:
                pos = min(pos, max(0.0, dur - 3.0))
        except (TypeError, ValueError):
            pass

    if pos < min_seek_seconds:
        return None
    return round(pos, 1)


def build_seek_call(target_ma_player: str, seek_position: float) -> ServiceCallSpec:
    """Build a media_player.media_seek service call for resuming at elapsed time."""
    return ServiceCallSpec(
        domain="media_player",
        service="media_seek",
        target={"entity_id": target_ma_player},
        data={"seek_position": round(float(seek_position), 1)},
    )


_YANDEX_URI_TRACK_RE = re.compile(r"yandex_music[^:/]*://track/(\d+)(?:\b|$)")
_NUMERIC_ID_RE = re.compile(r"^\d+$")


def extract_yandex_track_id(media_content_id: str | None) -> str | None:
    """Extract numeric Yandex Music track ID from a URI or raw numeric ID.

    Ignores Music Assistant local library IDs (`library://track/...`).
    """
    if not media_content_id:
        return None
    raw = str(media_content_id).strip()
    if m := _YANDEX_URI_TRACK_RE.search(raw):
        return m.group(1)
    if _NUMERIC_ID_RE.match(raw):
        return raw
    return None


def _ru_plural(n: int, form1: str, form2: str, form5: str) -> str:
    n_abs = abs(n) % 100
    if 11 <= n_abs <= 19:
        return form5
    last = n_abs % 10
    if last == 1:
        return form1
    if 2 <= last <= 4:
        return form2
    return form5


def format_russian_seek_command(seconds: float) -> str:
    """Format a natural Russian relative rewind command for cloud-only Alice speakers."""
    total = max(1, int(round(seconds)))
    mins, secs = divmod(total, 60)
    parts: list[str] = []
    if mins:
        parts.append(f"{mins} {_ru_plural(mins, 'минуту', 'минуты', 'минут')}")
    if secs:
        parts.append(f"{secs} {_ru_plural(secs, 'секунду', 'секунды', 'секунд')}")
    return "Перемотай трек на " + " ".join(parts) + " вперед"


def build_return_music_calls(
    source_ma_player: str,
    target_speaker: str,
    track: SpeakerTrackInfo,
    *,
    yandex_track_id: str | None = None,
    is_cloud_speaker: bool = False,
) -> list[ServiceCallSpec]:
    """Build service calls to move music back from Music Assistant (TV) to a Yandex Station."""
    calls: list[ServiceCallSpec] = [
        ServiceCallSpec(
            domain="media_player",
            service="media_pause",
            target={"entity_id": source_ma_player},
        )
    ]

    if not is_cloud_speaker and yandex_track_id:
        calls.append(
            ServiceCallSpec(
                domain="media_player",
                service="play_media",
                target={"entity_id": target_speaker},
                data={
                    "media_content_id": yandex_track_id,
                    "media_content_type": "track",
                },
            )
        )
    else:
        query = f"{track.artist} {track.title}".strip() if track.artist else track.title
        calls.append(
            ServiceCallSpec(
                domain="media_player",
                service="play_media",
                target={"entity_id": target_speaker},
                data={
                    "media_content_id": f"Включи {query}",
                    "media_content_type": "command",
                },
            )
        )
    return calls


def build_speaker_seek_call(
    target_speaker: str,
    seek_position: float,
    *,
    is_cloud_speaker: bool = False,
) -> ServiceCallSpec:
    """Seek a Yandex Station: local Glagol `media_seek` or cloud-speaker voice command fallback."""
    if is_cloud_speaker:
        return ServiceCallSpec(
            domain="media_player",
            service="play_media",
            target={"entity_id": target_speaker},
            data={
                "media_content_id": format_russian_seek_command(seek_position),
                "media_content_type": "command",
            },
        )
    return build_seek_call(target_speaker, seek_position)


def build_mute_call(entity_id: str, muted: bool) -> ServiceCallSpec:
    """Build a media_player.volume_mute call to mask initial 0:00 audio while seeking."""
    return ServiceCallSpec(
        domain="media_player",
        service="volume_mute",
        target={"entity_id": entity_id},
        data={"is_volume_muted": bool(muted)},
    )


def format_disambiguation_announcement(
    candidates: Sequence[tuple[str, SpeakerTrackInfo]],
) -> str:
    """Format a natural Russian TTS summary when 2+ allowed rooms are playing music.

    Each entry in `candidates` is `(in_room_phrase, SpeakerTrackInfo)`, e.g.:
    `("в гостиной", SpeakerTrackInfo(..., artist="Кино", title="Группа крови"))`.
    """
    parts: list[str] = []
    for in_room, track in candidates[:4]:
        if track.artist and track.title:
            desc = f"{track.artist}, {track.title}"
        else:
            desc = track.title or track.artist or "музыка"
        parts.append(f"{in_room} — {desc}")
    listing = "; ".join(parts)
    return f"Музыка играет в нескольких комнатах: {listing}. Скажите, откуда перекинуть"


TRANSPORT_COMMANDS: frozenset[str] = frozenset(
    {CMD_PAUSE, CMD_PLAY, CMD_STOP, CMD_NEXT_TRACK, CMD_PREVIOUS_TRACK}
)
WAKE_CAPABLE_COMMANDS: frozenset[str] = frozenset(
    {CMD_POWER_ON, CMD_MY_WAVE, CMD_TRANSFER_MUSIC, CMD_APP_KINOPOISK, CMD_APP_YOUTUBE}
)


def _iter_mac_values(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(raw, (list, tuple, set)):
        return [str(item).strip() for item in raw if str(item).strip()]
    return []


def collect_target_wol_macs(
    target: TargetTV,
    configured_wol_macs: Mapping[str, Any] | None = None,
) -> tuple[str, ...]:
    """Collect deduplicated Wake-on-LAN MAC addresses for a target TV."""
    seen: set[str] = set()
    ordered: list[str] = []

    def _add_many(values: Any) -> None:
        for mac in _iter_mac_values(values):
            norm = mac.lower()
            if norm not in seen:
                seen.add(norm)
                ordered.append(norm)

    if configured_wol_macs:
        for lookup_key in (target.entity_id, target.remote_entity_id, target.area_id):
            if lookup_key and lookup_key in configured_wol_macs:
                _add_many(configured_wol_macs[lookup_key])
    _add_many(target.wol_macs)
    return tuple(ordered)


def select_best_ma_track_uri(
    tracks: Sequence[Mapping[str, Any]],
    content_id: str | None = None,
) -> str | None:
    """Pick the best Music Assistant track URI from search results.

    Prefers an exact Yandex Music track ID match (`.../track/<content_id>`),
    then any `yandex_music` provider track, then the first available URI.
    """
    if not tracks:
        return None

    clean_cid = str(content_id).strip() if content_id else ""
    if clean_cid:
        for item in tracks:
            uri = str(item.get("uri") or "")
            if uri.endswith(f"/{clean_cid}") or uri.endswith(f":{clean_cid}"):
                return uri

    for item in tracks:
        uri = str(item.get("uri") or "")
        if "yandex_music" in uri:
            return uri

    for item in tracks:
        uri = str(item.get("uri") or "")
        if uri:
            return uri
    return None


def build_transfer_music_calls(
    target_ma_player: str,
    track: SpeakerTrackInfo,
    *,
    resolved_uri: str | None = None,
    radio_mode: bool = True,  # kept for signature compatibility; radio is enqueued separately
    pause_speaker: bool = True,
) -> list[ServiceCallSpec]:
    """Build service calls to hand off the exact playing track to Music Assistant.

    Starts the exact track with `enqueue="replace", radio_mode=False` (a single-track
    replacement queue always starts at track #0 regardless of prior shuffle state).
    Shuffle-off and similar tracks (`radio_mode=True`) are applied best-effort once
    playback starts so an idle queue cannot reject `shuffle_set` beforehand.
    """
    _ = radio_mode
    calls: list[ServiceCallSpec] = []
    if pause_speaker and track.speaker_entity_id:
        calls.append(
            ServiceCallSpec(
                domain="media_player",
                service="media_pause",
                target={"entity_id": track.speaker_entity_id},
            )
        )

    play_data: dict[str, Any] = {
        "media_type": "track",
        "enqueue": "replace",
        "radio_mode": False,
    }
    if resolved_uri:
        play_data["media_id"] = resolved_uri
    else:
        play_data["media_id"] = track.title
        if track.artist:
            play_data["artist"] = track.artist

    calls.append(
        ServiceCallSpec(
            domain="music_assistant",
            service="play_media",
            target={"entity_id": target_ma_player},
            data=play_data,
        )
    )
    return calls


def build_shuffle_off_call(target_ma_player: str) -> ServiceCallSpec:
    """Build a best-effort `shuffle_set(False)` call for an active Music Assistant queue."""
    return ServiceCallSpec(
        domain="media_player",
        service="shuffle_set",
        target={"entity_id": target_ma_player},
        data={"shuffle": False},
    )


def build_radio_followup_call(
    target_ma_player: str,
    track: SpeakerTrackInfo,
    *,
    resolved_uri: str | None = None,
) -> ServiceCallSpec:
    """Append a Music Assistant Endless Mix (`radio_mode=True`) behind track #0."""
    play_data: dict[str, Any] = {
        "media_type": "track",
        "enqueue": "add",
        "radio_mode": True,
    }
    if resolved_uri:
        play_data["media_id"] = resolved_uri
    else:
        play_data["media_id"] = track.title
        if track.artist:
            play_data["artist"] = track.artist
    return ServiceCallSpec(
        domain="music_assistant",
        service="play_media",
        target={"entity_id": target_ma_player},
        data=play_data,
    )


def build_service_calls(
    target: TargetTV,
    command: str,
    options: AdapterOptions | None = None,
    *,
    prefer_ma_transport: bool = False,
) -> list[ServiceCallSpec]:
    """Translate a normalized command into Home Assistant service calls for target TV."""
    opts = options or AdapterOptions()

    # If Music Assistant AirPlay/DLNA player is actively playing in this room,
    # route transport controls (pause/play/stop/next/prev) directly to that player.
    if (
        prefer_ma_transport
        and command in TRANSPORT_COMMANDS
        and target.ma_player_entity_id
    ):
        ma_target = TargetTV(
            entity_id=target.ma_player_entity_id,
            platform=PLATFORM_MUSIC_ASSISTANT,
            area_id=target.area_id,
            friendly_name=target.friendly_name,
        )
        return _build_music_assistant_calls(ma_target, command, opts)

    # Optional Music Assistant override for "My Wave" when a room has an MA audio player
    if (
        command == CMD_MY_WAVE
        and opts.my_wave_mode == WAVE_MODE_MUSIC_ASSISTANT
        and target.ma_player_entity_id
    ):
        return [
            ServiceCallSpec(
                domain="music_assistant",
                service="play_media",
                target={"entity_id": target.ma_player_entity_id},
                data={"media_id": opts.ma_wave_uri, "media_type": "playlist"},
            )
        ]

    if target.platform == PLATFORM_ANDROID_TV:
        return _build_android_tv_calls(target, command, opts)
    if target.platform == PLATFORM_WEBOSTV:
        return _build_webos_calls(target, command, opts)
    if target.platform == PLATFORM_MUSIC_ASSISTANT:
        return _build_music_assistant_calls(target, command, opts)
    return _build_generic_calls(target, command, opts)


def build_transfer_wake_calls(
    target: TargetTV,
    *,
    is_currently_on: bool = False,
) -> list[ServiceCallSpec]:
    """Build TV wake / HDMI-CEC power-on calls before Music Assistant audio handoff."""
    if target.platform == PLATFORM_MUSIC_ASSISTANT:
        return []
    if not is_currently_on:
        return build_service_calls(target, CMD_POWER_ON)
    if target.platform == PLATFORM_ANDROID_TV:
        remote_id = target.remote_entity_id or target.entity_id
        return [
            ServiceCallSpec(
                domain="remote",
                service="send_command",
                target={"entity_id": remote_id},
                data={"command": "WAKEUP"},
            )
        ]
    return []


def build_transfer_home_calls(target: TargetTV) -> list[ServiceCallSpec]:
    """Build calls to minimize any foreground Android TV app before music handoff."""
    if target.platform == PLATFORM_ANDROID_TV:
        remote_id = target.remote_entity_id or target.entity_id
        return [
            ServiceCallSpec(
                domain="remote",
                service="send_command",
                target={"entity_id": remote_id},
                data={"command": "HOME"},
            )
        ]
    return []


def _build_android_tv_calls(
    target: TargetTV, command: str, opts: AdapterOptions
) -> list[ServiceCallSpec]:
    remote_id = target.remote_entity_id or target.entity_id
    remote_target = {"entity_id": remote_id}

    if command == CMD_MY_WAVE:
        return [
            ServiceCallSpec(
                domain="remote",
                service="turn_on",
                target=remote_target,
                data={"activity": opts.my_wave_uri},
            )
        ]
    if command == CMD_APP_KINOPOISK:
        return [
            ServiceCallSpec(
                domain="remote",
                service="turn_on",
                target=remote_target,
                data={"activity": opts.kinopoisk_activity},
            )
        ]
    if command == CMD_APP_YOUTUBE:
        return [
            ServiceCallSpec(
                domain="remote",
                service="turn_on",
                target=remote_target,
                data={"activity": opts.youtube_activity},
            )
        ]
    if command == CMD_POWER_ON:
        return [ServiceCallSpec(domain="remote", service="turn_on", target=remote_target)]
    if command == CMD_POWER_OFF:
        return [ServiceCallSpec(domain="remote", service="turn_off", target=remote_target)]
    if command == CMD_STOP:
        return [
            ServiceCallSpec(
                domain="remote",
                service="send_command",
                target=remote_target,
                data={"command": ["MEDIA_PAUSE", "MEDIA_STOP"]},
            )
        ]
    if command in (CMD_VOLUME_UP, CMD_VOLUME_DOWN):
        key = "VOLUME_UP" if command == CMD_VOLUME_UP else "VOLUME_DOWN"
        steps = max(1, min(10, int(opts.volume_steps)))
        return [
            ServiceCallSpec(
                domain="remote",
                service="send_command",
                target=remote_target,
                data={"command": key, "num_repeats": steps, "delay_secs": 0.15},
            )
        ]

    key_map = {
        CMD_PAUSE: "MEDIA_PAUSE",
        CMD_PLAY: "MEDIA_PLAY",
        CMD_NEXT_TRACK: "MEDIA_NEXT",
        CMD_PREVIOUS_TRACK: "MEDIA_PREVIOUS",
        CMD_MUTE: "MUTE",
    }
    if command in key_map:
        return [
            ServiceCallSpec(
                domain="remote",
                service="send_command",
                target=remote_target,
                data={"command": key_map[command]},
            )
        ]
    return []


def _build_webos_calls(
    target: TargetTV, command: str, opts: AdapterOptions
) -> list[ServiceCallSpec]:
    mp_id = target.entity_id
    mp_target = {"entity_id": mp_id}

    if command in (CMD_MY_WAVE, CMD_APP_KINOPOISK):
        return [
            ServiceCallSpec(
                domain="media_player",
                service="select_source",
                target=mp_target,
                data={"source": opts.webos_kinopoisk_source},
            )
        ]
    if command == CMD_APP_YOUTUBE:
        return [
            ServiceCallSpec(
                domain="media_player",
                service="select_source",
                target=mp_target,
                data={"source": opts.webos_youtube_source},
            )
        ]
    if command == CMD_PAUSE:
        return [
            ServiceCallSpec(
                domain="webostv",
                service="button",
                data={"entity_id": mp_id, "button": "PAUSE"},
            )
        ]
    if command == CMD_PLAY:
        return [
            ServiceCallSpec(
                domain="webostv",
                service="button",
                data={"entity_id": mp_id, "button": "PLAY"},
            )
        ]
    if command == CMD_STOP:
        return [
            ServiceCallSpec(
                domain="webostv",
                service="button",
                data={"entity_id": mp_id, "button": "PAUSE"},
            ),
            ServiceCallSpec(domain="media_player", service="media_stop", target=mp_target),
        ]
    if command == CMD_NEXT_TRACK:
        return [ServiceCallSpec(domain="media_player", service="media_next_track", target=mp_target)]
    if command == CMD_PREVIOUS_TRACK:
        return [
            ServiceCallSpec(domain="media_player", service="media_previous_track", target=mp_target)
        ]
    if command in (CMD_VOLUME_UP, CMD_VOLUME_DOWN):
        btn = "VOLUMEUP" if command == CMD_VOLUME_UP else "VOLUMEDOWN"
        steps = max(1, min(10, int(opts.volume_steps)))
        return [
            ServiceCallSpec(
                domain="webostv",
                service="button",
                data={"entity_id": mp_id, "button": btn},
            )
            for _ in range(steps)
        ]
    if command == CMD_MUTE:
        return [
            ServiceCallSpec(
                domain="webostv",
                service="button",
                data={"entity_id": mp_id, "button": "MUTE"},
            )
        ]
    if command == CMD_POWER_ON:
        return [ServiceCallSpec(domain="media_player", service="turn_on", target=mp_target)]
    if command == CMD_POWER_OFF:
        return [ServiceCallSpec(domain="media_player", service="turn_off", target=mp_target)]
    return []


def _build_music_assistant_calls(
    target: TargetTV, command: str, opts: AdapterOptions
) -> list[ServiceCallSpec]:
    if command == CMD_MY_WAVE:
        return [
            ServiceCallSpec(
                domain="music_assistant",
                service="play_media",
                target={"entity_id": target.entity_id},
                data={"media_id": opts.ma_wave_uri, "media_type": "playlist"},
            )
        ]
    return _build_generic_calls(target, command, opts)


def _build_generic_calls(
    target: TargetTV, command: str, opts: AdapterOptions
) -> list[ServiceCallSpec]:
    mp_target = {"entity_id": target.entity_id}
    simple_map = {
        CMD_PAUSE: "media_pause",
        CMD_PLAY: "media_play",
        CMD_STOP: "media_stop",
        CMD_NEXT_TRACK: "media_next_track",
        CMD_PREVIOUS_TRACK: "media_previous_track",
        CMD_POWER_ON: "turn_on",
        CMD_POWER_OFF: "turn_off",
    }
    if command in simple_map:
        return [
            ServiceCallSpec(
                domain="media_player",
                service=simple_map[command],
                target=mp_target,
            )
        ]
    if command == CMD_MUTE:
        return [
            ServiceCallSpec(
                domain="media_player",
                service="volume_mute",
                target=mp_target,
                data={"is_volume_muted": True},
            )
        ]
    if command in (CMD_VOLUME_UP, CMD_VOLUME_DOWN):
        service = "volume_up" if command == CMD_VOLUME_UP else "volume_down"
        steps = max(1, min(10, int(opts.volume_steps)))
        return [
            ServiceCallSpec(domain="media_player", service=service, target=mp_target)
            for _ in range(steps)
        ]
    if command in (CMD_MY_WAVE, CMD_APP_KINOPOISK):
        return [
            ServiceCallSpec(
                domain="media_player",
                service="select_source",
                target=mp_target,
                data={"source": opts.webos_kinopoisk_source},
            )
        ]
    if command == CMD_APP_YOUTUBE:
        return [
            ServiceCallSpec(
                domain="media_player",
                service="select_source",
                target=mp_target,
                data={"source": opts.webos_youtube_source},
            )
        ]
    return []
