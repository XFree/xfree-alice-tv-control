"""Alice TV Control — per-room voice control & cross-room music handoff for HA."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .adapters import (
    TRANSPORT_COMMANDS,
    WAKE_CAPABLE_COMMANDS,
    AdapterOptions,
    ServiceCallSpec,
    ShadowTrackState,
    SpeakerTrackInfo,
    TargetTV,
    build_radio_followup_call,
    build_return_music_calls,
    build_seek_call,
    build_service_calls,
    build_shuffle_off_call,
    build_speaker_seek_call,
    build_transfer_home_calls,
    build_transfer_music_calls,
    build_transfer_wake_calls,
    collect_target_wol_macs,
    compute_transfer_seek_position,
    extract_yandex_track_id,
    format_disambiguation_announcement,
    select_best_ma_track_uri,
)
from .const import (
    ALL_COMMANDS,
    CMD_APP_KINOPOISK,
    CMD_APP_YOUTUBE,
    CMD_MY_WAVE,
    CMD_PLAY,
    CMD_PULL_MUSIC_HERE,
    CMD_RETURN_MUSIC,
    CMD_TRANSFER_MUSIC,
    CONF_ALLOW_BARE_POWER_INTENTS,
    CONF_AUTO_BIND_BY_AREA,
    CONF_CAMERAS_ENABLED,
    CONF_CLOUD_SEEK_DELAY,
    CONF_DEVICE_ALIASES,
    CONF_ENABLED_COMMANDS,
    CONF_FALLBACK_AREA_ID,
    CONF_GO_HOME_ON_TRANSFER,
    CONF_HANDOFF_ROOMS,
    CONF_INTENTS_FILE,
    CONF_KINOPOISK_ACTIVITY,
    CONF_MA_WAVE_URI,
    CONF_MANUAL_BINDINGS,
    CONF_MUTE_DURING_SEEK,
    CONF_MY_WAVE_MODE,
    CONF_MY_WAVE_URI,
    CONF_PULL_SOURCE_ROOMS,
    CONF_TRANSFER_RADIO_MODE,
    CONF_VOICE_HELP_ENABLED,
    CONF_VOLUME_STEPS,
    CONF_WAKE_TV_ON_TRANSFER,
    CONF_WOL_MACS,
    CONF_YOUTUBE_ACTIVITY,
    ALL_CAMERA_ACTIONS,
    CAM_ACT_SELECT_CAMERA,
    DATA_CAMERA_MANAGER,
    DATA_PANEL_REGISTERED,
    DATA_SKIP_NEXT_RELOAD,
    DATA_VIEWS_REGISTERED,
    DATA_VISION_STORE,
    DEFAULT_CAMERAS_ENABLED,
    DEFAULT_CLOUD_SEEK_DELAY,
    DEFAULT_DEVICE_ALIASES,
    DEFAULT_ENABLED_COMMANDS,
    DEFAULT_GO_HOME_ON_TRANSFER,
    DEFAULT_INTENTS_FILE,
    DEFAULT_KINOPOISK_ACTIVITY,
    DEFAULT_MA_WAVE_URI,
    DEFAULT_MUTE_DURING_SEEK,
    DEFAULT_MY_WAVE_URI,
    DEFAULT_TRANSFER_RADIO_MODE,
    DEFAULT_TV_WAKE_WAIT_SECONDS,
    DEFAULT_VOICE_HELP_ENABLED,
    DEFAULT_VOLUME_STEPS,
    DEFAULT_WAKE_TV_ON_TRANSFER,
    DEFAULT_WOL_WAIT_SECONDS,
    DEFAULT_YOUTUBE_ACTIVITY,
    DOMAIN,
    EVENT_YANDEX_INTENT,
    HELP_COMMANDS,
    PANEL_URL_PATH,
    PLATFORM_MUSIC_ASSISTANT,
    SERVICE_CAMERA_ACTION,
    SERVICE_DESCRIBE_CAMERA,
    SERVICE_EXECUTE_COMMAND,
    SERVICE_EXPORT_INTENTS,
    SERVICE_GET_VOICE_HELP,
    SERVICE_REVIEW_SUMMARY,
    SERVICE_SHOW_EVENT,
    SERVICE_SYNC_INTENTS,
    WAVE_MODE_TV_APP,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from .camera_manager import AliceCameraManager
from .camera_views import register_camera_views
from .cameras import match_camera_voice_command
from .discovery import AreaMediaDiscovery, build_target_tv_from_entity, discover_room_media
from .vision import (
    EventSessionStore,
    FrigateVisionAdapter,
    FrigateVisionError,
    TvOutput,
    VisionAnswer,
    VoiceOutput,
    build_vision_intent_scenarios,
    clean_for_tts,
    format_event_media_for_voice,
    format_events_for_voice,
    match_vision_voice_command,
    resolve_time_window,
)
from .voice_help import (
    HELP_CAT_ALL,
    HELP_COMMAND_CATEGORY,
    VALID_HELP_CATEGORIES,
    VoiceHelpCatalog,
    build_voice_help_catalog,
    extract_external_yandex_intents,
)
from .router import (
    RoomHandoffMatch,
    match_command,
    match_room_handoff,
    merge_yandex_intents_yaml,
    render_yandex_intents_block,
    resolve_enabled_commands,
    resolve_target_tv,
)
from .templates import decline_room_name
from .waiters import PlaybackWaiter, WaitContext, select_playback_waiter

_LOGGER = logging.getLogger(__name__)


def _build_adapter_options(entry: ConfigEntry) -> AdapterOptions:
    opts = entry.options
    return AdapterOptions(
        youtube_activity=opts.get(CONF_YOUTUBE_ACTIVITY, DEFAULT_YOUTUBE_ACTIVITY),
        kinopoisk_activity=opts.get(CONF_KINOPOISK_ACTIVITY, DEFAULT_KINOPOISK_ACTIVITY),
        my_wave_uri=opts.get(CONF_MY_WAVE_URI, DEFAULT_MY_WAVE_URI),
        my_wave_mode=opts.get(CONF_MY_WAVE_MODE, WAVE_MODE_TV_APP),
        ma_wave_uri=opts.get(CONF_MA_WAVE_URI, DEFAULT_MA_WAVE_URI),
        volume_steps=int(opts.get(CONF_VOLUME_STEPS, DEFAULT_VOLUME_STEPS)),
    )


def _speaker_area_id(hass: HomeAssistant, speaker_entity_id: str | None) -> str | None:
    if not speaker_entity_id:
        return None
    entity_reg = er.async_get(hass)
    entry = entity_reg.async_get(speaker_entity_id)
    if entry is None:
        return None
    if entry.area_id:
        return entry.area_id
    if entry.device_id:
        dev = dr.async_get(hass).async_get(entry.device_id)
        if dev:
            return dev.area_id
    return None


def _get_handoff_room_specs(
    areas: dict[str, AreaMediaDiscovery], entry: ConfigEntry | None
) -> list[tuple[str, str, bool]]:
    """Return `(area_id, area_name, has_ma_tv)` tuples for configured handoff rooms."""
    if not entry:
        return []
    room_ids: list[str] = list(entry.options.get(CONF_HANDOFF_ROOMS) or [])
    result: list[tuple[str, str, bool]] = []
    for aid in room_ids:
        bucket = areas.get(aid)
        if not bucket:
            continue
        if not bucket.speakers and not bucket.ma_players:
            continue
        result.append((aid, bucket.area_name, bool(bucket.ma_players)))
    return result


def _is_cloud_speaker(hass: HomeAssistant, entity_id: str) -> bool:
    st = hass.states.get(entity_id)
    return bool(st and st.attributes.get("assumed_state"))


def _pick_best_room_speaker(
    hass: HomeAssistant, bucket: AreaMediaDiscovery
) -> str | None:
    """Prefer an online local Glagol Yandex Station over cloud-only speakers in a room."""
    if not bucket.speakers:
        return None
    for sid in bucket.speakers:
        st = hass.states.get(sid)
        if st and st.state != "unavailable" and not st.attributes.get("assumed_state"):
            return sid
    for sid in bucket.speakers:
        st = hass.states.get(sid)
        if st and st.state != "unavailable":
            return sid
    return bucket.speakers[0]


async def _async_wake_tv_if_needed(
    hass: HomeAssistant,
    entry: ConfigEntry,
    target: TargetTV,
    command: str,
) -> None:
    """Send Wake-on-LAN magic packets when waking or launching apps on a sleeping TV."""
    if command not in WAKE_CAPABLE_COMMANDS:
        return
    if not hass.services.has_service("wake_on_lan", "send_magic_packet"):
        return
    macs = collect_target_wol_macs(target, entry.options.get(CONF_WOL_MACS))
    if not macs:
        return

    probe_entity = target.remote_entity_id or target.entity_id
    st = hass.states.get(probe_entity)
    if st is not None and st.state not in ("unavailable", "off", "unknown"):
        return

    was_unavailable = st is None or st.state in ("unavailable", "unknown")
    _LOGGER.info(
        "alice_tv_control: waking %s (%s) via WoL MACs=%s before %s",
        probe_entity,
        st.state if st else "missing",
        ",".join(macs),
        command,
    )
    for mac in macs:
        await hass.services.async_call(
            "wake_on_lan",
            "send_magic_packet",
            service_data={"mac": mac},
            blocking=False,
        )

    if was_unavailable:
        deadline = hass.loop.time() + DEFAULT_WOL_WAIT_SECONDS
        while hass.loop.time() < deadline:
            await asyncio.sleep(0.4)
            cur = hass.states.get(probe_entity)
            if cur is not None and cur.state not in ("unavailable", "unknown"):
                break


async def _async_dismiss_tv_cameras_if_open(
    hass: HomeAssistant, area_id: str | None, *, wait_seconds: float = 0.35
) -> bool:
    """Close active TV camera viewer in `area_id` before music/app playback."""
    mgr = _get_camera_manager(hass)
    if not mgr or not mgr.enabled or not area_id:
        return False
    closed = await mgr.async_dismiss_tv_viewer(area_id)
    if closed:
        _LOGGER.info(
            "alice_tv_control: dismissed TV cameras viewer in area '%s' before media handoff",
            area_id,
        )
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)
    return closed


async def _async_power_on_tv_for_transfer(
    hass: HomeAssistant,
    entry: ConfigEntry,
    target: TargetTV,
) -> None:
    """Wake target TV and optionally send HOME to dismiss any foreground app before handoff."""
    go_home = bool(entry.options.get(CONF_GO_HOME_ON_TRANSFER, DEFAULT_GO_HOME_ON_TRANSFER))
    home_specs = build_transfer_home_calls(target) if go_home else []

    if go_home:
        await _async_dismiss_tv_cameras_if_open(
            hass, target.area_id, wait_seconds=0.0 if home_specs else 0.35
        )
    await _async_wake_tv_if_needed(hass, entry, target, CMD_TRANSFER_MUSIC)

    probe_entity = target.remote_entity_id or target.entity_id
    if bool(entry.options.get(CONF_WAKE_TV_ON_TRANSFER, DEFAULT_WAKE_TV_ON_TRANSFER)):
        st = hass.states.get(probe_entity)
        is_on = bool(st is not None and st.state == "on")
        specs = build_transfer_wake_calls(target, is_currently_on=is_on)
        if specs:
            _LOGGER.info(
                "alice_tv_control: waking TV %s [%s, is_on=%s] before music transfer",
                probe_entity,
                target.platform,
                is_on,
            )
            for spec in specs:
                try:
                    await hass.services.async_call(
                        spec.domain,
                        spec.service,
                        service_data=spec.data or None,
                        target=spec.target or None,
                        blocking=True,
                    )
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning(
                        "alice_tv_control: failed to wake TV %s (%s.%s): %s",
                        probe_entity,
                        spec.domain,
                        spec.service,
                        err,
                    )

            if not is_on:
                deadline = hass.loop.time() + DEFAULT_TV_WAKE_WAIT_SECONDS
                while hass.loop.time() < deadline:
                    cur = hass.states.get(probe_entity)
                    if cur is not None and cur.state == "on":
                        break
                    await asyncio.sleep(0.25)
                await asyncio.sleep(0.5)

    if home_specs:
        _LOGGER.info(
            "alice_tv_control: sending HOME to %s before music transfer",
            probe_entity,
        )
        for spec in home_specs:
            try:
                await hass.services.async_call(
                    spec.domain,
                    spec.service,
                    service_data=spec.data or None,
                    target=spec.target or None,
                    blocking=True,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning(
                    "alice_tv_control: failed to send HOME to %s: %s",
                    probe_entity,
                    err,
                )
        await asyncio.sleep(0.35)


async def _execute_specs(hass: HomeAssistant, specs: list[ServiceCallSpec]) -> None:
    for spec in specs:
        await hass.services.async_call(
            spec.domain,
            spec.service,
            service_data=spec.data or None,
            target=spec.target or None,
            blocking=False,
        )


async def _async_announce_on_speaker(
    hass: HomeAssistant, speaker_entity_id: str | None, message: str
) -> None:
    """Speak a short status/disambiguation response on the hearing Yandex Station."""
    if not speaker_entity_id or not message:
        return
    await asyncio.sleep(0.9)

    try:
        if _speaker_uses_povtori(hass, speaker_entity_id):
            short_msg = message[:80].rstrip(" ,;:-")
            await hass.services.async_call(
                "media_player",
                "play_media",
                target={"entity_id": speaker_entity_id},
                service_data={
                    "media_content_id": f"Повтори за мной {short_msg}",
                    "media_content_type": "command",
                },
                blocking=False,
            )
        elif hass.services.has_service("tts", "yandex_station_say"):
            await hass.services.async_call(
                "tts",
                "yandex_station_say",
                target={"entity_id": speaker_entity_id},
                service_data={"message": message},
                blocking=False,
            )
        else:
            await hass.services.async_call(
                "media_player",
                "play_media",
                target={"entity_id": speaker_entity_id},
                service_data={
                    "media_content_id": message,
                    "media_content_type": "text",
                },
                blocking=False,
            )
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("alice_tv_control: announce on %s failed: %s", speaker_entity_id, err)


async def _async_seek_with_optional_mute(
    hass: HomeAssistant,
    target_entity: str,
    seek_position: float,
    *,
    waiter: PlaybackWaiter,
    ctx: WaitContext,
    is_cloud_speaker: bool = False,
    was_muted_by_us: bool = False,
) -> None:
    """Wait until playback starts via device-specific `wait_for`, seek, and restore mute."""
    try:
        wait_res = await waiter.wait_for(hass, ctx)

        seek_spec = (
            build_speaker_seek_call(
                target_entity, seek_position, is_cloud_speaker=is_cloud_speaker
            )
            if is_cloud_speaker
            else build_seek_call(target_entity, seek_position)
        )
        await hass.services.async_call(
            seek_spec.domain,
            seek_spec.service,
            service_data=seek_spec.data,
            target=seek_spec.target,
            blocking=True,
        )
        _LOGGER.info(
            "alice_tv_control: seeked %s to %.1fs (waiter=%s, waited=%.2fs, reason=%s, muted=%s)",
            target_entity,
            seek_position,
            wait_res.strategy,
            wait_res.waited_secs,
            wait_res.reason,
            was_muted_by_us,
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("alice_tv_control: seek on %s failed: %s", target_entity, err)
    finally:
        if was_muted_by_us:
            try:
                await waiter.unmute_after_seek(hass, ctx)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning(
                    "alice_tv_control: failed to unmute %s after seek: %s",
                    target_entity,
                    err,
                )


def _get_shadow_store(hass: HomeAssistant) -> dict[str, ShadowTrackState]:
    domain_data = hass.data.setdefault(DOMAIN, {})
    return domain_data.setdefault("shadow_tracks", {})


def _record_cloud_shadow_track(
    hass: HomeAssistant,
    entity_id: str,
    track: SpeakerTrackInfo,
    *,
    yandex_track_id: str | None = None,
    base_position: float | None = None,
) -> None:
    store = _get_shadow_store(hass)
    store[entity_id] = ShadowTrackState(
        entity_id=entity_id,
        title=track.title,
        artist=track.artist,
        content_id=yandex_track_id or track.content_id,
        album=track.album,
        base_position=float(base_position if base_position is not None else (track.position or 0.0)),
        duration=track.duration,
        started_at=datetime.now(timezone.utc),
    )


def _clear_cloud_shadow_track(hass: HomeAssistant, entity_id: str | None) -> None:
    if not entity_id:
        return
    _get_shadow_store(hass).pop(entity_id, None)


def _extract_track_from_entity(
    hass: HomeAssistant, entity_id: str, *, allow_paused: bool = True
) -> tuple[SpeakerTrackInfo | None, bool]:
    """Read track metadata from one media_player (falling back to cloud shadow state)."""
    st = hass.states.get(entity_id)
    if st and st.state in ("playing", "paused"):
        if not (st.state == "paused" and not allow_paused):
            attrs = st.attributes
            title = str(attrs.get("media_title") or "").strip()
            artist = str(attrs.get("media_artist") or "").strip() or None
            content_id = str(attrs.get("media_content_id") or "").strip() or None
            album = str(attrs.get("media_album_name") or "").strip() or None
            if title or content_id:
                raw_duration = attrs.get("media_duration")
                duration = (
                    float(raw_duration) if isinstance(raw_duration, (int, float)) else None
                )
                is_playing = st.state == "playing"
                seek_pos = compute_transfer_seek_position(
                    attrs.get("media_position"),
                    duration=duration,
                    updated_at=attrs.get("media_position_updated_at"),
                    is_playing=is_playing,
                )
                return (
                    SpeakerTrackInfo(
                        speaker_entity_id=entity_id,
                        title=title or (content_id or ""),
                        artist=artist,
                        content_id=content_id,
                        album=album,
                        position=seek_pos,
                        duration=duration,
                    ),
                    is_playing,
                )

    # Fallback for cloud-only speakers (`assumed_state: true`) that stay `idle` in HA
    shadow = _get_shadow_store(hass).get(entity_id)
    if shadow is not None:
        info = shadow.to_speaker_track_info()
        if info is not None:
            return info, True
        _clear_cloud_shadow_track(hass, entity_id)
    return None, False


def _extract_speaker_track(
    hass: HomeAssistant,
    primary_entity_id: str | None,
    fallback_entities: list[str] | None = None,
    *,
    allow_paused: bool = True,
) -> SpeakerTrackInfo | None:
    """Find actively playing (or optionally paused) track metadata from candidate entities."""
    ordered: list[str] = []
    if primary_entity_id:
        ordered.append(primary_entity_id)
    for eid in fallback_entities or []:
        if eid not in ordered:
            ordered.append(eid)

    paused_fallback: SpeakerTrackInfo | None = None
    for eid in ordered:
        info, is_playing = _extract_track_from_entity(hass, eid, allow_paused=allow_paused)
        if not info:
            continue
        if is_playing:
            return info
        if paused_fallback is None:
            paused_fallback = info
    return paused_fallback


def _find_area_active_source(
    hass: HomeAssistant,
    bucket: AreaMediaDiscovery,
    *,
    prefer_ma: bool = True,
    allow_paused: bool = False,
    exclude_entity_id: str | None = None,
) -> SpeakerTrackInfo | None:
    """Find an active audio source (MA player or Yandex speaker) inside one room."""
    candidates = (
        [*bucket.ma_players, *bucket.speakers]
        if prefer_ma
        else [*bucket.speakers, *bucket.ma_players]
    )
    filtered = [eid for eid in candidates if eid != exclude_entity_id]
    return _extract_speaker_track(hass, None, filtered, allow_paused=allow_paused)


def _should_prefer_ma_transport(
    hass: HomeAssistant, target: TargetTV, command: str
) -> bool:
    """Check whether transport commands should control the room's active Music Assistant player."""
    if command not in TRANSPORT_COMMANDS or not target.ma_player_entity_id:
        return False
    ma_state = hass.states.get(target.ma_player_entity_id)
    if not ma_state:
        return False
    if ma_state.state == "playing":
        return True
    if command == CMD_PLAY and ma_state.state == "paused":
        tv_state = hass.states.get(target.entity_id)
        if not tv_state or tv_state.state != "playing":
            return True
    return False


async def _async_resolve_ma_track_uri(
    hass: HomeAssistant, track: SpeakerTrackInfo
) -> str | None:
    """Resolve an exact Music Assistant track URI using music_assistant.search."""
    if not hass.services.has_service("music_assistant", "search"):
        return None
    ma_entries = hass.config_entries.async_entries("music_assistant")
    if not ma_entries:
        return None

    search_data: dict[str, Any] = {
        "config_entry_id": ma_entries[0].entry_id,
        "name": track.title,
        "media_type": ["track"],
        "limit": 5,
    }
    if track.artist:
        search_data["artist"] = track.artist

    try:
        resp = await hass.services.async_call(
            "music_assistant",
            "search",
            service_data=search_data,
            blocking=True,
            return_response=True,
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("alice_tv_control: music_assistant.search failed: %s", err)
        return None

    if not isinstance(resp, dict):
        return None
    tracks = resp.get("tracks")
    if not isinstance(tracks, list):
        return None
    return select_best_ma_track_uri(tracks, content_id=track.content_id)


async def _async_handoff_to_ma_player(
    hass: HomeAssistant,
    entry: ConfigEntry,
    source_track: SpeakerTrackInfo,
    dest_ma_player: str,
) -> None:
    """Hand off a playing track from any source entity to a Music Assistant player (e.g. AirPlay)."""
    _clear_cloud_shadow_track(hass, source_track.speaker_entity_id)
    resolved_uri = await _async_resolve_ma_track_uri(hass, source_track)
    opts = entry.options
    radio_mode = bool(opts.get(CONF_TRANSFER_RADIO_MODE, DEFAULT_TRANSFER_RADIO_MODE))
    mute_on_seek = bool(opts.get(CONF_MUTE_DURING_SEEK, DEFAULT_MUTE_DURING_SEEK))

    specs = build_transfer_music_calls(
        dest_ma_player,
        source_track,
        resolved_uri=resolved_uri,
        radio_mode=radio_mode,
    )
    prev_st = hass.states.get(dest_ma_player)
    prev_updated = prev_st.last_updated if prev_st else None

    waiter = select_playback_waiter(hass, dest_ma_player, is_cloud_speaker=False)
    wait_ctx = WaitContext(
        entity_id=dest_ma_player,
        expected_title=source_track.title,
        expected_artist=source_track.artist or "",
        prev_updated=prev_updated,
    )

    muted_by_us = False
    if source_track.position is not None and mute_on_seek:
        muted_by_us = await waiter.mute_before_play(hass, wait_ctx)

    _LOGGER.info(
        "alice_tv_control: handoff -> MA %s ('%s' - '%s', uri=%s, pos=%ss, waiter=%s, mute=%s)",
        dest_ma_player,
        source_track.artist or "",
        source_track.title,
        resolved_uri or "name-lookup",
        source_track.position if source_track.position is not None else 0,
        waiter.name,
        muted_by_us,
    )
    try:
        for spec in specs:
            await hass.services.async_call(
                spec.domain,
                spec.service,
                service_data=spec.data or None,
                target=spec.target or None,
                blocking=(spec.domain == "music_assistant"),
            )
    except Exception:
        if muted_by_us:
            await waiter.unmute_after_seek(hass, wait_ctx)
        raise

    async def _post_start_tasks() -> None:
        if source_track.position is not None:
            await _async_seek_with_optional_mute(
                hass,
                dest_ma_player,
                source_track.position,
                waiter=waiter,
                ctx=wait_ctx,
                is_cloud_speaker=False,
                was_muted_by_us=muted_by_us,
            )
        if radio_mode:
            if source_track.position is None:
                await asyncio.sleep(1.5)
            # Best-effort: turn shuffle off on the now-active queue (idle/radio queues can reject it)
            shuffle_off = build_shuffle_off_call(dest_ma_player)
            try:
                await hass.services.async_call(
                    shuffle_off.domain,
                    shuffle_off.service,
                    service_data=shuffle_off.data or None,
                    target=shuffle_off.target or None,
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug(
                    "alice_tv_control: shuffle_set(False) ignored on %s: %s",
                    dest_ma_player,
                    err,
                )
            followup = build_radio_followup_call(
                dest_ma_player, source_track, resolved_uri=resolved_uri
            )
            try:
                await hass.services.async_call(
                    followup.domain,
                    followup.service,
                    service_data=followup.data or None,
                    target=followup.target or None,
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug(
                    "alice_tv_control: radio_mode followup enqueue failed on %s: %s",
                    dest_ma_player,
                    err,
                )

    if source_track.position is not None or radio_mode:
        hass.async_create_task(_post_start_tasks())


async def _async_handoff_to_speaker(
    hass: HomeAssistant,
    entry: ConfigEntry,
    source_track: SpeakerTrackInfo,
    dest_speaker: str,
) -> None:
    """Hand off a playing track from any source entity to a Yandex Station speaker."""
    _clear_cloud_shadow_track(hass, source_track.speaker_entity_id)
    yandex_track_id = extract_yandex_track_id(source_track.content_id)
    if not yandex_track_id:
        resolved_uri = await _async_resolve_ma_track_uri(hass, source_track)
        yandex_track_id = extract_yandex_track_id(resolved_uri)

    is_cloud = _is_cloud_speaker(hass, dest_speaker)
    mute_on_seek = bool(entry.options.get(CONF_MUTE_DURING_SEEK, DEFAULT_MUTE_DURING_SEEK))
    cloud_seek_delay = float(
        entry.options.get(CONF_CLOUD_SEEK_DELAY, DEFAULT_CLOUD_SEEK_DELAY)
    )

    prev_st = hass.states.get(dest_speaker)
    prev_updated = prev_st.last_updated if prev_st else None

    waiter = select_playback_waiter(hass, dest_speaker, is_cloud_speaker=is_cloud)
    wait_ctx = WaitContext(
        entity_id=dest_speaker,
        expected_title=source_track.title,
        expected_artist=source_track.artist or "",
        prev_updated=prev_updated,
        cloud_seek_delay=cloud_seek_delay,
    )

    muted_by_us = False
    if source_track.position is not None and mute_on_seek:
        muted_by_us = await waiter.mute_before_play(hass, wait_ctx)

    specs = build_return_music_calls(
        source_track.speaker_entity_id,
        dest_speaker,
        source_track,
        yandex_track_id=yandex_track_id,
        is_cloud_speaker=is_cloud,
    )
    _LOGGER.info(
        "alice_tv_control: handoff -> speaker %s ('%s' - '%s', yandex_id=%s, pos=%ss, waiter=%s, mute=%s)",
        dest_speaker,
        source_track.artist or "",
        source_track.title,
        yandex_track_id or "command",
        source_track.position if source_track.position is not None else 0,
        waiter.name,
        muted_by_us,
    )
    try:
        for spec in specs:
            # For cloud-only speakers, await play_media (blocking=True) so the
            # Quasar PUT+POST finishes before we start counting cloud_seek_delay.
            wait_call = is_cloud and spec.service == "play_media"
            await hass.services.async_call(
                spec.domain,
                spec.service,
                service_data=spec.data or None,
                target=spec.target or None,
                blocking=wait_call,
            )
    except Exception:
        if muted_by_us:
            await waiter.unmute_after_seek(hass, wait_ctx)
        raise

    if is_cloud:
        _record_cloud_shadow_track(
            hass,
            dest_speaker,
            source_track,
            yandex_track_id=yandex_track_id,
            base_position=source_track.position or 0.0,
        )

    if source_track.position is not None:
        async def _seek_and_refresh_shadow() -> None:
            await _async_seek_with_optional_mute(
                hass,
                dest_speaker,
                source_track.position,
                waiter=waiter,
                ctx=wait_ctx,
                is_cloud_speaker=is_cloud,
                was_muted_by_us=muted_by_us,
            )
            if is_cloud and dest_speaker in _get_shadow_store(hass):
                _record_cloud_shadow_track(
                    hass,
                    dest_speaker,
                    source_track,
                    yandex_track_id=yandex_track_id,
                    base_position=source_track.position,
                )

        hass.async_create_task(_seek_and_refresh_shadow())


def _find_allowed_playing_sources(
    hass: HomeAssistant,
    entry: ConfigEntry,
    areas: dict[str, AreaMediaDiscovery],
    *,
    exclude_area_id: str | None = None,
    exclude_entity_id: str | None = None,
) -> list[tuple[str, str, SpeakerTrackInfo]]:
    """Scan allowed rooms for actively playing music.

    Returns list of `(area_id, in_room_phrase, SpeakerTrackInfo)` (at most 1 per room).
    """
    allowed_ids: list[str] = list(entry.options.get(CONF_PULL_SOURCE_ROOMS) or [])
    if not allowed_ids:
        allowed_ids = list(entry.options.get(CONF_HANDOFF_ROOMS) or [])
    if not allowed_ids:
        allowed_ids = list(areas.keys())

    found: list[tuple[str, str, SpeakerTrackInfo]] = []
    for aid in allowed_ids:
        if exclude_area_id and aid == exclude_area_id:
            continue
        bucket = areas.get(aid)
        if not bucket:
            continue
        src = _find_area_active_source(
            hass,
            bucket,
            prefer_ma=True,
            allow_paused=False,
            exclude_entity_id=exclude_entity_id,
        )
        if src:
            in_phrase = decline_room_name(bucket.area_name).in_phrase
            found.append((aid, in_phrase, src))
    return found


async def _async_handle_room_handoff(
    hass: HomeAssistant,
    entry: ConfigEntry,
    areas: dict[str, AreaMediaDiscovery],
    match: RoomHandoffMatch,
    *,
    speaker_entity_id: str | None,
    speaker_area_id: str | None,
) -> None:
    """Execute an explicit cross-room push or pull handoff."""
    if match.direction == "pull":
        source_bucket = areas.get(match.area_id)
        if not source_bucket:
            return
        dest_speaker = speaker_entity_id
        if not dest_speaker and speaker_area_id and speaker_area_id in areas:
            dest_speaker = _pick_best_room_speaker(hass, areas[speaker_area_id])
        if not dest_speaker:
            return

        source_track = _find_area_active_source(
            hass,
            source_bucket,
            prefer_ma=True,
            allow_paused=True,
            exclude_entity_id=dest_speaker,
        )
        if not source_track:
            in_phrase = decline_room_name(source_bucket.area_name).in_phrase
            hass.async_create_task(
                _async_announce_on_speaker(
                    hass, dest_speaker, f"Сейчас {in_phrase} музыка не играет"
                )
            )
            return
        await _async_handoff_to_speaker(hass, entry, source_track, dest_speaker)
        return

    # direction == "push": move music to `match.area_id` (speaker or MA TV)
    dest_bucket = areas.get(match.area_id)
    if not dest_bucket:
        return

    dest_entity: str | None = (
        dest_bucket.ma_players[0]
        if match.target_kind == "tv" and dest_bucket.ma_players
        else _pick_best_room_speaker(hass, dest_bucket)
    )
    if not dest_entity:
        _LOGGER.warning(
            "alice_tv_control: push handoff to %s (%s) has no target player",
            match.area_id,
            match.target_kind,
        )
        return

    # 1. Prefer an active source in the room where the user spoke
    source_track: SpeakerTrackInfo | None = None
    if speaker_area_id and speaker_area_id in areas:
        source_track = _find_area_active_source(
            hass,
            areas[speaker_area_id],
            prefer_ma=(match.target_kind == "speaker"),
            allow_paused=True,
            exclude_entity_id=dest_entity,
        )

    # 2. Otherwise check allowed rooms in the house
    if not source_track:
        candidates = _find_allowed_playing_sources(
            hass, entry, areas, exclude_entity_id=dest_entity
        )
        if len(candidates) == 1:
            source_track = candidates[0][2]
        elif len(candidates) > 1 and speaker_entity_id:
            msg = format_disambiguation_announcement([(p, t) for _, p, t in candidates])
            hass.async_create_task(_async_announce_on_speaker(hass, speaker_entity_id, msg))
            return

    if not source_track:
        if speaker_entity_id:
            hass.async_create_task(
                _async_announce_on_speaker(
                    hass, speaker_entity_id, "Сейчас нигде музыка не играет"
                )
            )
        return

    if match.target_kind == "tv":
        if dest_bucket.primary_tv:
            await _async_power_on_tv_for_transfer(hass, entry, dest_bucket.primary_tv)
        else:
            await _async_dismiss_tv_cameras_if_open(hass, match.area_id)
        await _async_handoff_to_ma_player(hass, entry, source_track, dest_entity)
    else:
        await _async_handoff_to_speaker(hass, entry, source_track, dest_entity)


def _read_external_intents_sync(file_path: Path) -> list[tuple[str, tuple[str, ...]]]:
    if not file_path.exists():
        return []
    return extract_external_yandex_intents(file_path.read_text(encoding="utf-8"))


async def _async_build_voice_help(
    hass: HomeAssistant,
    entry: ConfigEntry | None,
    cam_manager: AliceCameraManager | None,
) -> VoiceHelpCatalog:
    opts = entry.options if entry else {}
    enabled = resolve_enabled_commands(
        opts.get(CONF_ENABLED_COMMANDS),
        voice_help_enabled=bool(opts.get(CONF_VOICE_HELP_ENABLED, DEFAULT_VOICE_HELP_ENABLED)),
    )
    aliases = opts.get(CONF_DEVICE_ALIASES, DEFAULT_DEVICE_ALIASES)
    bare_power = bool(opts.get(CONF_ALLOW_BARE_POWER_INTENTS, False))
    areas = discover_room_media(hass)
    handoff_specs = _get_handoff_room_specs(areas, entry) if entry else []

    rel_path = opts.get(CONF_INTENTS_FILE) or DEFAULT_INTENTS_FILE
    intents_path = Path(hass.config.path(str(rel_path)))
    external_intents = await hass.async_add_executor_job(_read_external_intents_sync, intents_path)

    cam_enabled = bool(
        (cam_manager and cam_manager.enabled)
        or opts.get(CONF_CAMERAS_ENABLED, DEFAULT_CAMERAS_ENABLED)
    )
    cam_records = []
    cam_scenarios = []
    if cam_manager and cam_enabled:
        cam_records = list(cam_manager._cameras)
        cam_scenarios = await cam_manager.async_get_scenarios()

    return build_voice_help_catalog(
        enabled_commands=enabled,
        device_aliases=aliases,
        allow_bare_power_intents=bare_power,
        handoff_rooms=handoff_specs,
        cameras_enabled=cam_enabled,
        cameras=cam_records,
        camera_scenarios=cam_scenarios,
        external_intents=external_intents,
    )


def _speaker_uses_povtori(hass: HomeAssistant, speaker_entity_id: str | None) -> bool:
    if not speaker_entity_id:
        return False
    povtori_state = hass.states.get("input_text.yandex_tts_povtori_za_mnoy")
    povtori_players = {
        p.strip()
        for p in (povtori_state.state if povtori_state else "").replace("\n", ",").split(",")
        if p.strip()
    }
    return speaker_entity_id in povtori_players


async def _async_dispatch_command(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    command: str,
    speaker_entity_id: str | None = None,
    area_id: str | None = None,
) -> None:
    """Resolve target TV/MA player for the room and execute the requested command."""
    areas = discover_room_media(hass)
    eff_area = area_id or _speaker_area_id(hass, speaker_entity_id)

    if command in HELP_COMMANDS:
        dest_speaker = speaker_entity_id
        if not dest_speaker and eff_area and eff_area in areas:
            dest_speaker = _pick_best_room_speaker(hass, areas[eff_area])
        if not dest_speaker:
            return
        cat_id = HELP_COMMAND_CATEGORY.get(command, HELP_CAT_ALL)
        catalog = await _async_build_voice_help(hass, entry, _get_camera_manager(hass))
        msg = catalog.spoken_for(cat_id, short=_speaker_uses_povtori(hass, dest_speaker))
        hass.async_create_task(_async_announce_on_speaker(hass, dest_speaker, msg))
        return

    # Pull music here ("Перекинь музыку сюда") works even in rooms without a TV!
    if command == CMD_PULL_MUSIC_HERE:
        dest_speaker = speaker_entity_id
        if not dest_speaker and eff_area and eff_area in areas:
            dest_speaker = _pick_best_room_speaker(hass, areas[eff_area])
        if not dest_speaker:
            return

        # Check all allowed rooms (and also TV AirPlay in current room if user wants it on speaker!)
        candidates = _find_allowed_playing_sources(
            hass,
            entry,
            areas,
            exclude_entity_id=dest_speaker,
        )
        if not candidates:
            hass.async_create_task(
                _async_announce_on_speaker(
                    hass, dest_speaker, "Сейчас нигде музыка не играет"
                )
            )
            return
        if len(candidates) > 1:
            msg = format_disambiguation_announcement([(p, t) for _, p, t in candidates])
            hass.async_create_task(_async_announce_on_speaker(hass, dest_speaker, msg))
            return

        _, _, source_track = candidates[0]
        await _async_handoff_to_speaker(hass, entry, source_track, dest_speaker)
        return

    discovered_by_area = {
        aid: bucket.primary_tv
        for aid, bucket in areas.items()
        if bucket.primary_tv is not None
    }
    opts = entry.options
    raw_manual: dict[str, str] = opts.get(CONF_MANUAL_BINDINGS) or {}
    manual_targets = {
        key: build_target_tv_from_entity(hass, tv_eid)
        for key, tv_eid in raw_manual.items()
    }
    target = resolve_target_tv(
        speaker_entity_id=speaker_entity_id,
        speaker_area_id=eff_area,
        discovered_by_area=discovered_by_area,
        manual_bindings=manual_targets,
        auto_bind_by_area=bool(opts.get(CONF_AUTO_BIND_BY_AREA, True)),
        fallback_area_id=opts.get(CONF_FALLBACK_AREA_ID),
    )
    if not target:
        _LOGGER.debug(
            "alice_tv_control: command '%s' from %s ignored (no TV bound to room)",
            command,
            speaker_entity_id,
        )
        return

    if command == CMD_TRANSFER_MUSIC:
        ma_player = target.ma_player_entity_id or (
            target.entity_id if target.platform == PLATFORM_MUSIC_ASSISTANT else None
        )
        if not ma_player:
            _LOGGER.warning(
                "alice_tv_control: transfer_music ignored for room '%s' (no Music Assistant player in area)",
                eff_area or target.area_id,
            )
            return
        room_bucket = areas.get(eff_area or target.area_id or "")
        area_speakers = room_bucket.speakers if room_bucket else []
        track = _extract_speaker_track(hass, speaker_entity_id, area_speakers)
        if not track:
            _LOGGER.info(
                "alice_tv_control: transfer_music ignored (no active track metadata on speakers in room '%s')",
                eff_area or target.area_id,
            )
            return
        await _async_power_on_tv_for_transfer(hass, entry, target)
        await _async_handoff_to_ma_player(hass, entry, track, ma_player)
        return

    if command == CMD_RETURN_MUSIC:
        ma_player = target.ma_player_entity_id or (
            target.entity_id if target.platform == PLATFORM_MUSIC_ASSISTANT else None
        )
        room_bucket = areas.get(eff_area or target.area_id or "")
        target_speaker = speaker_entity_id or (
            _pick_best_room_speaker(hass, room_bucket) if room_bucket else None
        )
        if not ma_player or not target_speaker:
            _LOGGER.warning(
                "alice_tv_control: return_music ignored for room '%s' (ma_player=%s, speaker=%s)",
                eff_area or target.area_id,
                ma_player,
                target_speaker,
            )
            return

        ma_track = _extract_speaker_track(hass, ma_player)
        if not ma_track:
            _LOGGER.info(
                "alice_tv_control: return_music ignored (no active track metadata on %s)",
                ma_player,
            )
            return
        await _async_handoff_to_speaker(hass, entry, ma_track, target_speaker)
        return

    if command in (CMD_MY_WAVE, CMD_APP_KINOPOISK, CMD_APP_YOUTUBE):
        await _async_dismiss_tv_cameras_if_open(hass, target.area_id or eff_area)

    await _async_wake_tv_if_needed(hass, entry, target, command)

    prefer_ma = _should_prefer_ma_transport(hass, target, command)
    specs = build_service_calls(
        target,
        command,
        _build_adapter_options(entry),
        prefer_ma_transport=prefer_ma,
    )
    _LOGGER.info(
        "alice_tv_control: %s (%s) -> %s [%s, ma_transport=%s] (%d call(s))",
        speaker_entity_id,
        command,
        target.ma_player_entity_id if prefer_ma else target.entity_id,
        target.platform,
        prefer_ma,
        len(specs),
    )
    await _execute_specs(hass, specs)


def _build_manual_bindings(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, TargetTV]:
    raw_manual: dict[str, str] = entry.options.get(CONF_MANUAL_BINDINGS) or {}
    return {
        key: build_target_tv_from_entity(hass, tv_eid)
        for key, tv_eid in raw_manual.items()
    }


def _write_merged_intents(file_path: Path, block: str) -> str:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    existing = file_path.read_text(encoding="utf-8") if file_path.exists() else ""
    merged = merge_yandex_intents_yaml(existing, block)
    file_path.write_text(merged, encoding="utf-8")
    return merged


async def _async_sync_sidebar_panel(hass: HomeAssistant, enabled: bool) -> None:
    """Register or remove the built-in Home Assistant sidebar panel for TV Cameras."""
    try:
        from homeassistant.components import frontend
    except ImportError:
        return

    domain_data = hass.data.setdefault(DOMAIN, {})
    if enabled:
        try:
            frontend.async_register_built_in_panel(
                hass,
                component_name="iframe",
                sidebar_title="Камеры ТВ",
                sidebar_icon="mdi:cctv",
                frontend_url_path=PANEL_URL_PATH,
                config={"url": "/api/alice_tv_control/tv?panel=1"},
                require_admin=False,
                update=True,
            )
            domain_data[DATA_PANEL_REGISTERED] = True
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Failed to register sidebar panel %s: %s", PANEL_URL_PATH, err)
    elif domain_data.pop(DATA_PANEL_REGISTERED, False):
        try:
            frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
        except TypeError:
            try:
                frontend.async_remove_panel(hass, PANEL_URL_PATH)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Alice TV Control from a config entry."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    domain_data[entry.entry_id] = entry

    if not domain_data.get(DATA_VIEWS_REGISTERED):
        register_camera_views(hass)
        domain_data[DATA_VIEWS_REGISTERED] = True

    async def _help_catalog_dict() -> dict[str, Any]:
        catalog = await _async_build_voice_help(hass, entry, _get_camera_manager(hass))
        return catalog.to_dict(HELP_CAT_ALL)

    cam_manager = AliceCameraManager(
        hass,
        entry,
        wake_fn=_async_wake_tv_if_needed,
        announce_fn=_async_announce_on_speaker,
        manual_bindings_fn=_build_manual_bindings,
        panel_sync_fn=lambda enabled: _async_sync_sidebar_panel(hass, enabled),
        help_catalog_fn=_help_catalog_dict,
    )
    domain_data[DATA_CAMERA_MANAGER] = cam_manager
    if cam_manager.enabled:
        await cam_manager.async_start()
    await _async_sync_sidebar_panel(
        hass, cam_manager.enabled and cam_manager.sidebar_panel_enabled
    )

    async def _handle_yandex_intent(event: Event) -> None:
        text = str(event.data.get("text") or "")
        speaker_id = event.data.get("entity_id")
        enabled = resolve_enabled_commands(
            entry.options.get(CONF_ENABLED_COMMANDS),
            voice_help_enabled=bool(
                entry.options.get(CONF_VOICE_HELP_ENABLED, DEFAULT_VOICE_HELP_ENABLED)
            ),
        )
        aliases = entry.options.get(CONF_DEVICE_ALIASES, DEFAULT_DEVICE_ALIASES)
        bare_power = bool(entry.options.get(CONF_ALLOW_BARE_POWER_INTENTS, False))

        target_cmd = match_command(
            text,
            enabled_commands=enabled,
            device_aliases=aliases,
            allow_bare_power_intents=bare_power,
        )
        if target_cmd:
            await _async_dispatch_command(
                hass,
                entry,
                command=target_cmd,
                speaker_entity_id=speaker_id,
            )
            return

        # Check camera & PTZ voice commands when cameras module is enabled
        if cam_manager.enabled:
            cam_scenarios = await cam_manager.async_get_scenarios()
            cam_cmd = match_camera_voice_command(text, cam_scenarios)
            if cam_cmd:
                eff_area = _speaker_area_id(hass, speaker_id)
                await cam_manager.async_execute_action(
                    action=cam_cmd.action,
                    area_id=eff_area,
                    camera_id=cam_cmd.camera_id,
                    argument=cam_cmd.argument,
                    speaker_entity_id=speaker_id,
                    from_voice=True,
                )
                return

            # Check Frigate GenAI vision & historical events voice commands
            if not cam_manager.cameras:
                await cam_manager.async_refresh_cameras()
            vision_match = match_vision_voice_command(
                text, _collect_vision_camera_aliases(cam_manager)
            )
            if vision_match:
                eff_area = _speaker_area_id(hass, speaker_id)
                if vision_match.service == "describe_camera":
                    await _async_describe_camera(
                        hass,
                        camera=str(vision_match.params.get("camera") or ""),
                        area_id=eff_area,
                        speaker_id=speaker_id,
                        announce=True,
                        show_on_tv=False,
                    )
                elif vision_match.service == "review_summary":
                    await _async_review_summary(
                        hass,
                        period=str(vision_match.params.get("period") or "night"),
                        camera=vision_match.params.get("camera"),
                        severity=str(vision_match.params.get("severity") or "alert"),
                        labels=vision_match.params.get("labels"),
                        area_id=eff_area,
                        speaker_id=speaker_id,
                        announce=True,
                        show_on_tv=bool(vision_match.params.get("show_on_tv", True)),
                    )
                elif vision_match.service == "show_event":
                    await _async_show_event(
                        hass,
                        ref=vision_match.params.get("ref", "last"),
                        mode=str(vision_match.params.get("mode") or "clip"),
                        area_id=eff_area,
                        speaker_id=speaker_id,
                        announce=True,
                    )
                return

        # Check dynamic cross-room push/pull phrases
        areas = discover_room_media(hass)
        handoff_specs = _get_handoff_room_specs(areas, entry)
        room_match = match_room_handoff(text, handoff_specs)
        if room_match:
            eff_area = _speaker_area_id(hass, speaker_id)
            await _async_handle_room_handoff(
                hass,
                entry,
                areas,
                room_match,
                speaker_entity_id=speaker_id,
                speaker_area_id=eff_area,
            )

    entry.async_on_unload(hass.bus.async_listen(EVENT_YANDEX_INTENT, _handle_yandex_intent))
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))

    await hass.config_entries.async_forward_entry_setups(entry, [Platform.UPDATE])
    _register_services(hass)
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    if hass.data.get(DOMAIN, {}).pop(DATA_SKIP_NEXT_RELOAD, False):
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, [Platform.UPDATE])
    domain_data = hass.data.get(DOMAIN, {})
    domain_data.pop(entry.entry_id, None)
    mgr = domain_data.pop(DATA_CAMERA_MANAGER, None)
    if isinstance(mgr, AliceCameraManager):
        await mgr.async_stop()
    await _async_sync_sidebar_panel(hass, False)

    has_entries = any(isinstance(v, ConfigEntry) for v in domain_data.values())
    if not has_entries:
        for svc in (
            SERVICE_EXECUTE_COMMAND,
            SERVICE_EXPORT_INTENTS,
            SERVICE_SYNC_INTENTS,
            SERVICE_CAMERA_ACTION,
            SERVICE_GET_VOICE_HELP,
            SERVICE_DESCRIBE_CAMERA,
            SERVICE_REVIEW_SUMMARY,
            SERVICE_SHOW_EVENT,
        ):
            if hass.services.has_service(DOMAIN, svc):
                hass.services.async_remove(DOMAIN, svc)
    return unload_ok


def _get_active_entry(hass: HomeAssistant) -> ConfigEntry | None:
    domain_data = hass.data.get(DOMAIN, {})
    for val in domain_data.values():
        if isinstance(val, ConfigEntry):
            return val
    return None


def _get_camera_manager(hass: HomeAssistant) -> AliceCameraManager | None:
    mgr = hass.data.get(DOMAIN, {}).get(DATA_CAMERA_MANAGER)
    return mgr if isinstance(mgr, AliceCameraManager) else None


def _get_vision_store(hass: HomeAssistant) -> EventSessionStore:
    domain_data = hass.data.setdefault(DOMAIN, {})
    store = domain_data.get(DATA_VISION_STORE)
    if not isinstance(store, EventSessionStore):
        store = EventSessionStore()
        domain_data[DATA_VISION_STORE] = store
    return store


def _collect_vision_camera_aliases(mgr: AliceCameraManager | None) -> list[tuple[str, str]]:
    """Собирает пары `(camera_id, alias)` для распознавания и экспорта vision-интентов."""
    if mgr is None:
        return []
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for cam in mgr.cameras:
        candidates = [cam.name, *cam.voice_phrases]
        for raw in candidates:
            alias = str(raw or "").strip()
            if not alias:
                continue
            key = (cam.camera_id, alias.casefold().replace("ё", "е"))
            if key in seen:
                continue
            seen.add(key)
            pairs.append((cam.camera_id, alias))
    return pairs


def _resolve_vision_camera(mgr: AliceCameraManager | None, raw: str | None) -> str | None:
    """Резолвит ID камеры Frigate по точному ID или русскому алиасу из AliceCameraManager."""
    if not raw or not str(raw).strip():
        return None
    needle = str(raw).strip()
    if mgr is None:
        return needle
    direct = mgr.get_camera(needle)
    if direct is not None:
        return direct.camera_id
    low = needle.casefold().replace("ё", "е")
    for cam in mgr.cameras:
        if cam.name.casefold().replace("ё", "е") == low:
            return cam.camera_id
        for phrase in cam.voice_phrases:
            if phrase.casefold().replace("ё", "е") == low:
                return cam.camera_id
    return needle


def _build_vision_provider(hass: HomeAssistant) -> FrigateVisionAdapter:
    """Создаёт FrigateVisionAdapter на основе настроек активного AliceCameraManager."""
    mgr = _get_camera_manager(hass)
    frigate_url = mgr.frigate_url if mgr is not None else ""
    labels = {cam.camera_id: cam.name for cam in (mgr.cameras if mgr is not None else ())}
    return FrigateVisionAdapter(
        frigate_url=frigate_url,
        session_getter=lambda: async_get_clientsession(hass),
        camera_labels=labels,
    )


def _build_tv_output(hass: HomeAssistant, mgr: AliceCameraManager | None) -> TvOutput:
    """Создаёт TvOutput, связанный с шиной HA и WebSocket-рассылкой AliceCameraManager."""
    async def _open_live_cam(area_id: str | None, camera_id: str) -> None:
        if mgr and mgr.enabled:
            await mgr.async_execute_action(
                action=CAM_ACT_SELECT_CAMERA,
                area_id=area_id,
                camera_id=camera_id,
                from_voice=True,
            )

    push_fn = mgr.async_push_vision_display if (mgr and mgr.enabled) else None
    return TvOutput(
        fire_event_fn=hass.bus.async_fire,
        open_live_camera_fn=_open_live_cam if (mgr and mgr.enabled) else None,
        push_display_fn=push_fn,
    )


async def _async_describe_camera(
    hass: HomeAssistant,
    *,
    camera: str | None,
    prompt: str | None = None,
    area_id: str | None = None,
    speaker_id: str | None = None,
    announce: bool = True,
    show_on_tv: bool = False,
    use_stream: bool = False,
) -> dict[str, Any]:
    """Запрашивает живое описание камеры у Frigate GenAI и отправляет в Voice/TV каналы."""
    mgr = _get_camera_manager(hass)
    cam_id = _resolve_vision_camera(mgr, camera)
    if not cam_id:
        return {"ok": False, "error": "camera_required"}

    provider = _build_vision_provider(hass)
    try:
        if use_stream:
            chunks: list[str] = []
            tools: list[str] = []
            async for ch in provider.stream_live(cam_id, prompt=prompt):
                if ch.kind == "token":
                    chunks.append(ch.text)
                elif ch.kind == "status" and ch.tool_name:
                    tools.append(ch.tool_name)
                elif ch.kind == "error":
                    raise FrigateVisionError(ch.text)
            raw_txt = "".join(chunks).strip()
            answer = VisionAnswer(
                text=clean_for_tts(raw_txt),
                raw_text=raw_txt,
                camera=cam_id,
                tool_calls=tuple(tools),
            )
        else:
            answer = await provider.describe_live(cam_id, prompt=prompt)
    except FrigateVisionError as err:
        err_msg = f"Не удалось получить описание камеры: {err}"
        if announce and speaker_id:
            hass.async_create_task(_async_announce_on_speaker(hass, str(speaker_id), err_msg))
        return {"ok": False, "camera": cam_id, "error": str(err)}

    if announce and speaker_id:
        voice_out = VoiceOutput(lambda spk, txt: _async_announce_on_speaker(hass, spk, txt))
        hass.async_create_task(
            voice_out.present_answer(answer, area_id=area_id, speaker_entity_id=str(speaker_id))
        )
    if show_on_tv:
        tv_out = _build_tv_output(hass, mgr)
        await tv_out.present_answer(answer, area_id=area_id, speaker_entity_id=speaker_id)
    return {"ok": True, **answer.to_dict()}


async def _async_review_summary(
    hass: HomeAssistant,
    *,
    period: str = "night",
    after_ts: float | None = None,
    before_ts: float | None = None,
    camera: str | None = None,
    severity: str = "alert",
    labels: list[str] | tuple[str, ...] | str | None = None,
    limit: int = 5,
    area_id: str | None = None,
    speaker_id: str | None = None,
    announce: bool = True,
    show_on_tv: bool = True,
) -> dict[str, Any]:
    """Запрашивает список событий Frigate за период, сохраняет сессию и выводит на голос/ТВ."""
    mgr = _get_camera_manager(hass)
    win_after, win_before, period_label = resolve_time_window(
        period,
        after_ts=after_ts,
        before_ts=before_ts,
    )
    cam_id = _resolve_vision_camera(mgr, camera)
    norm_labels: tuple[str, ...] | None = None
    if isinstance(labels, str) and labels.strip():
        norm_labels = tuple(s.strip() for s in labels.split(",") if s.strip())
    elif isinstance(labels, (list, tuple)):
        cleaned = tuple(str(s).strip() for s in labels if str(s).strip())
        norm_labels = cleaned or None

    if norm_labels and "person" in {lbl.casefold() for lbl in norm_labels}:
        if cam_id:
            cam_rec = mgr.cameras.get(cam_id)
            cam_title = cam_rec.display_name if cam_rec else cam_id
            period_label = f"люди на камере {cam_title} {period_label}"
        else:
            period_label = f"люди на камерах {period_label}"

    provider = _build_vision_provider(hass)
    try:
        events = await provider.list_events(
            after_ts=win_after,
            before_ts=win_before,
            camera=cam_id,
            severity=severity,
            labels=norm_labels,
            limit=limit,
        )
    except FrigateVisionError as err:
        if announce and speaker_id:
            hass.async_create_task(
                _async_announce_on_speaker(hass, str(speaker_id), f"Не удалось получить события: {err}")
            )
        return {"ok": False, "error": str(err), "events": []}

    store = _get_vision_store(hass)
    numbered = store.save(area_id, events, period_label=period_label)
    speech_text = format_events_for_voice(numbered, period_label=period_label)

    if announce and speaker_id:
        voice_out = VoiceOutput(lambda spk, txt: _async_announce_on_speaker(hass, spk, txt))
        hass.async_create_task(
            voice_out.present_event_list(
                numbered,
                period_label=period_label,
                area_id=area_id,
                speaker_entity_id=str(speaker_id),
            )
        )
    if show_on_tv:
        tv_out = _build_tv_output(hass, mgr)
        await tv_out.present_event_list(
            numbered,
            period_label=period_label,
            area_id=area_id,
            speaker_entity_id=speaker_id,
        )
    return {
        "ok": True,
        "period_label": period_label,
        "count": len(numbered),
        "speech_text": speech_text,
        "events": [ev.to_dict(index=idx) for idx, ev in numbered],
    }


async def _async_show_event(
    hass: HomeAssistant,
    *,
    ref: int | str = "last",
    mode: str = "clip",
    area_id: str | None = None,
    speaker_id: str | None = None,
    announce: bool = True,
) -> dict[str, Any]:
    """Открывает скриншот или клип выбранного события на ТВ и озвучивает статус."""
    mgr = _get_camera_manager(hass)
    eff_mode = "snapshot" if str(mode or "clip") == "snapshot" else "clip"

    store = _get_vision_store(hass)
    resolved = store.resolve(area_id, ref)
    if resolved is None:
        msg = "Сначала запросите список событий, например: Алиса, что было ночью."
        if announce and speaker_id:
            hass.async_create_task(_async_announce_on_speaker(hass, str(speaker_id), msg))
        return {"ok": False, "error": "event_not_found", "speech_text": msg}

    idx, ev = resolved
    speech_text = format_event_media_for_voice(idx, ev, mode=eff_mode)
    if announce and speaker_id:
        voice_out = VoiceOutput(lambda spk, txt: _async_announce_on_speaker(hass, spk, txt))
        hass.async_create_task(
            voice_out.present_event_media(
                idx,
                ev,
                mode=eff_mode,
                area_id=area_id,
                speaker_entity_id=str(speaker_id),
            )
        )
    tv_out = _build_tv_output(hass, mgr)
    await tv_out.present_event_media(
        idx,
        ev,
        mode=eff_mode,
        area_id=area_id,
        speaker_entity_id=speaker_id,
    )
    return {
        "ok": True,
        "index": idx,
        "mode": eff_mode,
        "speech_text": speech_text,
        "event": ev.to_dict(index=idx),
    }


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_EXECUTE_COMMAND):
        return

    async def _svc_execute(call: ServiceCall) -> None:
        entry = _get_active_entry(hass)
        if not entry:
            return
        await _async_dispatch_command(
            hass,
            entry,
            command=call.data["command"],
            speaker_entity_id=call.data.get("speaker_entity_id"),
            area_id=call.data.get("area_id"),
        )

    async def _svc_camera_action(call: ServiceCall) -> dict[str, Any]:
        mgr = _get_camera_manager(hass)
        if not mgr or not mgr.enabled:
            return {"ok": False, "error": "cameras_disabled"}
        return await mgr.async_execute_action(
            action=call.data["action"],
            area_id=call.data.get("area_id"),
            camera_id=call.data.get("camera_id"),
            argument=call.data.get("argument"),
            speaker_entity_id=call.data.get("speaker_entity_id"),
            from_voice=bool(call.data.get("from_voice", False)),
            timed_ptz=bool(call.data.get("timed", True)),
        )

    async def _build_intents_payload(entry: ConfigEntry | None) -> tuple[str, int, int, int, int]:
        enabled = resolve_enabled_commands(
            entry.options.get(CONF_ENABLED_COMMANDS) if entry else None,
            voice_help_enabled=bool(
                entry.options.get(CONF_VOICE_HELP_ENABLED, DEFAULT_VOICE_HELP_ENABLED)
                if entry
                else DEFAULT_VOICE_HELP_ENABLED
            ),
        )
        aliases = (
            entry.options.get(CONF_DEVICE_ALIASES, DEFAULT_DEVICE_ALIASES)
            if entry
            else DEFAULT_DEVICE_ALIASES
        )
        bare_power = bool(
            entry.options.get(CONF_ALLOW_BARE_POWER_INTENTS, False) if entry else False
        )
        areas = discover_room_media(hass)
        handoff_specs = _get_handoff_room_specs(areas, entry)

        extra_cam_scenarios: list[tuple[str, tuple[str, ...]]] = []
        vision_cnt = 0
        mgr = _get_camera_manager(hass)
        if mgr and (
            mgr.enabled
            or (entry and entry.options.get(CONF_CAMERAS_ENABLED, DEFAULT_CAMERAS_ENABLED))
        ):
            await mgr.async_refresh_cameras(force=True)
            cam_scenarios = await mgr.async_get_scenarios()
            extra_cam_scenarios = [(sc.primary, sc.extra) for sc in cam_scenarios]

            # Добавляем голосовые сценарии Vision & событий (по 1 primary + extra_phrases)
            # Предпочитаем чистую голосовую фразу камеры (voice_phrases[0]), чтобы не тянуть скобки/тире из UI-имени
            cam_aliases = [
                (cam.camera_id, (cam.voice_phrases[0] if cam.voice_phrases else cam.name))
                for cam in mgr.cameras
                if (cam.voice_phrases or cam.name)
            ]
            vision_scenarios = build_vision_intent_scenarios(cam_aliases)
            for vsc in vision_scenarios:
                phrases = [str(p).strip() for p in (vsc.get("phrases") or ()) if str(p).strip()]
                if phrases:
                    extra_cam_scenarios.append((phrases[0], tuple(phrases[1:])))
                    vision_cnt += 1

        block = render_yandex_intents_block(
            enabled_commands=enabled,
            device_aliases=aliases,
            handoff_rooms=handoff_specs,
            extra_scenarios=extra_cam_scenarios,
            allow_bare_power_intents=bare_power,
        )
        return (
            block,
            len(enabled),
            len(handoff_specs),
            len(extra_cam_scenarios) - vision_cnt,
            vision_cnt,
        )

    async def _svc_export(call: ServiceCall) -> dict[str, Any]:
        entry = _get_active_entry(hass)
        block, cmd_cnt, handoff_cnt, cam_cnt, vision_cnt = await _build_intents_payload(entry)
        return {
            "yaml_block": block,
            "commands_count": cmd_cnt,
            "handoff_rooms_count": handoff_cnt,
            "camera_scenarios_count": cam_cnt,
            "vision_scenarios_count": vision_cnt,
        }

    async def _svc_sync(call: ServiceCall) -> dict[str, Any]:
        entry = _get_active_entry(hass)
        rel_path = (
            call.data.get("intents_file")
            or (entry.options.get(CONF_INTENTS_FILE) if entry else None)
            or DEFAULT_INTENTS_FILE
        )
        full_path = Path(hass.config.path(rel_path))
        block, cmd_cnt, handoff_cnt, cam_cnt, vision_cnt = await _build_intents_payload(entry)
        await hass.async_add_executor_job(_write_merged_intents, full_path, block)

        reloaded = False
        if hass.services.has_service("yandex_station_intents", "reload"):
            await hass.services.async_call("yandex_station_intents", "reload", blocking=True)
            reloaded = True
        if hass.services.has_service("yandex_station_intents", "sync"):
            await hass.services.async_call("yandex_station_intents", "sync", blocking=False)
        return {
            "file": str(full_path),
            "commands_count": cmd_cnt,
            "handoff_rooms_count": handoff_cnt,
            "camera_scenarios_count": cam_cnt,
            "vision_scenarios_count": vision_cnt,
            "reloaded": reloaded,
        }

    async def _svc_get_voice_help(call: ServiceCall) -> dict[str, Any]:
        entry = _get_active_entry(hass)
        cat = str(call.data.get("category") or HELP_CAT_ALL)
        catalog = await _async_build_voice_help(hass, entry, _get_camera_manager(hass))
        speaker_id = call.data.get("speaker_entity_id")
        if speaker_id:
            msg = catalog.spoken_for(cat, short=_speaker_uses_povtori(hass, str(speaker_id)))
            hass.async_create_task(_async_announce_on_speaker(hass, str(speaker_id), msg))
        return catalog.to_dict(cat)

    async def _svc_describe_camera(call: ServiceCall) -> dict[str, Any]:
        return await _async_describe_camera(
            hass,
            camera=call.data.get("camera"),
            prompt=call.data.get("prompt"),
            area_id=call.data.get("area_id"),
            speaker_id=call.data.get("speaker_entity_id"),
            announce=bool(call.data.get("announce", True)),
            show_on_tv=bool(call.data.get("show_on_tv", False)),
            use_stream=bool(call.data.get("stream", False)),
        )

    async def _svc_review_summary(call: ServiceCall) -> dict[str, Any]:
        return await _async_review_summary(
            hass,
            period=str(call.data.get("period") or "night"),
            after_ts=call.data.get("after_ts"),
            before_ts=call.data.get("before_ts"),
            camera=call.data.get("camera"),
            severity=str(call.data.get("severity") or "alert"),
            labels=call.data.get("labels"),
            limit=int(call.data.get("limit") or 5),
            area_id=call.data.get("area_id"),
            speaker_id=call.data.get("speaker_entity_id"),
            announce=bool(call.data.get("announce", True)),
            show_on_tv=bool(call.data.get("show_on_tv", True)),
        )

    async def _svc_show_event(call: ServiceCall) -> dict[str, Any]:
        return await _async_show_event(
            hass,
            ref=call.data.get("ref", "last"),
            mode=str(call.data.get("mode") or "clip"),
            area_id=call.data.get("area_id"),
            speaker_id=call.data.get("speaker_entity_id"),
            announce=bool(call.data.get("announce", True)),
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_EXECUTE_COMMAND,
        _svc_execute,
        schema=vol.Schema(
            {
                vol.Required("command"): vol.In(ALL_COMMANDS),
                vol.Optional("area_id"): str,
                vol.Optional("speaker_entity_id"): str,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CAMERA_ACTION,
        _svc_camera_action,
        schema=vol.Schema(
            {
                vol.Required("action"): vol.In(ALL_CAMERA_ACTIONS),
                vol.Optional("area_id"): str,
                vol.Optional("camera_id"): str,
                vol.Optional("argument"): str,
                vol.Optional("speaker_entity_id"): str,
                vol.Optional("from_voice", default=False): bool,
                vol.Optional("timed", default=True): bool,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_EXPORT_INTENTS,
        _svc_export,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SYNC_INTENTS,
        _svc_sync,
        schema=vol.Schema({vol.Optional("intents_file"): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_VOICE_HELP,
        _svc_get_voice_help,
        schema=vol.Schema(
            {
                vol.Optional("category", default=HELP_CAT_ALL): vol.In(VALID_HELP_CATEGORIES),
                vol.Optional("speaker_entity_id"): str,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DESCRIBE_CAMERA,
        _svc_describe_camera,
        schema=vol.Schema(
            {
                vol.Required("camera"): str,
                vol.Optional("prompt"): str,
                vol.Optional("area_id"): str,
                vol.Optional("speaker_entity_id"): str,
                vol.Optional("announce", default=True): bool,
                vol.Optional("show_on_tv", default=False): bool,
                vol.Optional("stream", default=False): bool,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_REVIEW_SUMMARY,
        _svc_review_summary,
        schema=vol.Schema(
            {
                vol.Optional("period", default="night"): vol.In(("night", "last_hour", "today", "custom")),
                vol.Optional("after_ts"): vol.Coerce(float),
                vol.Optional("before_ts"): vol.Coerce(float),
                vol.Optional("camera"): str,
                vol.Optional("severity", default="alert"): vol.In(("alert", "detection", "all")),
                vol.Optional("labels"): vol.Any(str, [str]),
                vol.Optional("limit", default=5): vol.All(vol.Coerce(int), vol.Range(min=1, max=10)),
                vol.Optional("area_id"): str,
                vol.Optional("speaker_entity_id"): str,
                vol.Optional("announce", default=True): bool,
                vol.Optional("show_on_tv", default=True): bool,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SHOW_EVENT,
        _svc_show_event,
        schema=vol.Schema(
            {
                vol.Optional("ref", default="last"): vol.Any(int, str),
                vol.Optional("mode", default="clip"): vol.In(("snapshot", "clip")),
                vol.Optional("area_id"): str,
                vol.Optional("speaker_entity_id"): str,
                vol.Optional("announce", default=True): bool,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
