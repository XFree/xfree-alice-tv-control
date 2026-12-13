"""Unit tests for alice_tv_control core logic (no live Home Assistant required)."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import yaml

# Load submodules directly without importing Home Assistant in __init__.py
PKG_DIR = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "alice_tv_control"
)


def _load_submodule(name: str):
    pkg_name = "alice_tv_control_pkg"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(PKG_DIR)]  # type: ignore[attr-defined]
        sys.modules[pkg_name] = pkg
    full = f"{pkg_name}.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PKG_DIR / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


const = _load_submodule("const")
adapters = _load_submodule("adapters")
templates = _load_submodule("templates")
router = _load_submodule("router")
waiters = _load_submodule("waiters")


def test_phrase_matching_and_normalization() -> None:
    assert router.match_command("  Включи   мою волну на телевизоре ") == const.CMD_MY_WAVE
    assert router.match_command("ПАУЗА НА ПРИСТАВКЕ") == const.CMD_PAUSE
    assert router.match_command("Следующий трек на телевизоре") == const.CMD_NEXT_TRACK
    assert router.match_command("Громче на приставке") == const.CMD_VOLUME_UP
    # Power commands are disabled by default
    assert router.match_command("Включи телевизор в комнате") is None
    assert (
        router.match_command(
            "Включи телевизор в комнате",
            enabled_commands=[const.CMD_POWER_ON],
        )
        == const.CMD_POWER_ON
    )


def test_per_room_routing_precedence() -> None:
    tv_living = adapters.TargetTV(
        entity_id="media_player.televizor",
        remote_entity_id="remote.televizor",
        platform=const.PLATFORM_ANDROID_TV,
        area_id="gostinaia",
    )
    tv_bedroom = adapters.TargetTV(
        entity_id="media_player.televizor_2",
        remote_entity_id="remote.televizor_2",
        platform=const.PLATFORM_ANDROID_TV,
        area_id="nasha_komnata",
    )
    tv_vlad = adapters.TargetTV(
        entity_id="media_player.lg_webos_tv_uj630v_2",
        platform=const.PLATFORM_WEBOSTV,
        area_id="komnata_vlada",
    )
    discovered = {
        "gostinaia": tv_living,
        "nasha_komnata": tv_bedroom,
        "komnata_vlada": tv_vlad,
    }

    # Same-room auto binding
    assert (
        router.resolve_target_tv(
            speaker_entity_id="media_player.yandex_station_r107fx6005vvzg",
            speaker_area_id="gostinaia",
            discovered_by_area=discovered,
        )
        == tv_living
    )
    assert (
        router.resolve_target_tv(
            speaker_entity_id="media_player.yandex_station_m00s52900fffbb",
            speaker_area_id="nasha_komnata",
            discovered_by_area=discovered,
        )
        == tv_bedroom
    )
    assert (
        router.resolve_target_tv(
            speaker_entity_id="media_player.yandex_station_lr00000000000003104300004ea0a9f2",
            speaker_area_id="komnata_vlada",
            discovered_by_area=discovered,
        )
        == tv_vlad
    )

    # Kitchen has no TV -> strict None by default
    assert (
        router.resolve_target_tv(
            speaker_entity_id="media_player.yandex_station_kitchen",
            speaker_area_id="kukhnia",
            discovered_by_area=discovered,
        )
        is None
    )

    # Explicit manual binding overrides room auto-binding
    assert (
        router.resolve_target_tv(
            speaker_entity_id="media_player.yandex_station_kitchen",
            speaker_area_id="kukhnia",
            discovered_by_area=discovered,
            manual_bindings={"media_player.yandex_station_kitchen": tv_living},
        )
        == tv_living
    )


def test_android_tv_adapter() -> None:
    tv = adapters.TargetTV(
        entity_id="media_player.televizor",
        remote_entity_id="remote.televizor",
        platform=const.PLATFORM_ANDROID_TV,
        area_id="gostinaia",
    )
    calls = adapters.build_service_calls(tv, const.CMD_MY_WAVE)
    assert len(calls) == 1
    assert calls[0].domain == "remote"
    assert calls[0].service == "turn_on"
    assert calls[0].target == {"entity_id": "remote.televizor"}
    assert calls[0].data == {"activity": "kpatv://music"}

    stop_calls = adapters.build_service_calls(tv, const.CMD_STOP)
    assert stop_calls[0].data == {"command": ["MEDIA_PAUSE", "MEDIA_STOP"]}

    vol_calls = adapters.build_service_calls(
        tv, const.CMD_VOLUME_UP, adapters.AdapterOptions(volume_steps=3)
    )
    assert vol_calls[0].data["command"] == "VOLUME_UP"
    assert vol_calls[0].data["num_repeats"] == 3


def test_webos_adapter() -> None:
    tv = adapters.TargetTV(
        entity_id="media_player.lg_webos_tv_uj630v_2",
        platform=const.PLATFORM_WEBOSTV,
        area_id="komnata_vlada",
    )
    pause_calls = adapters.build_service_calls(tv, const.CMD_PAUSE)
    assert len(pause_calls) == 1
    assert pause_calls[0].domain == "webostv"
    assert pause_calls[0].service == "button"
    # webostv.button expects entity_id in data, not target
    assert pause_calls[0].target == {}
    assert pause_calls[0].data == {
        "entity_id": "media_player.lg_webos_tv_uj630v_2",
        "button": "PAUSE",
    }

    wave_calls = adapters.build_service_calls(tv, const.CMD_MY_WAVE)
    assert wave_calls[0].domain == "media_player"
    assert wave_calls[0].service == "select_source"
    assert wave_calls[0].data == {"source": "Кинопоиск"}


def test_music_assistant_wave_override() -> None:
    tv = adapters.TargetTV(
        entity_id="media_player.televizor",
        remote_entity_id="remote.televizor",
        ma_player_entity_id="media_player.w2ultra_104_audio_airplay",
        platform=const.PLATFORM_ANDROID_TV,
        area_id="gostinaia",
    )
    opts = adapters.AdapterOptions(my_wave_mode=const.WAVE_MODE_MUSIC_ASSISTANT)
    calls = adapters.build_service_calls(tv, const.CMD_MY_WAVE, opts)
    assert len(calls) == 1
    assert calls[0].domain == "music_assistant"
    assert calls[0].service == "play_media"
    assert calls[0].target == {"entity_id": "media_player.w2ultra_104_audio_airplay"}


def test_yandex_intents_merge_is_idempotent_and_valid_yaml() -> None:
    existing = (
        "yandex_station_intents:\n"
        "  mode: websocket\n"
        "  intents:\n"
        "    Мы ушли:\n"
        "    Мы дома:\n"
        "      extra_phrases:\n"
        "        - Мы пришли\n"
    )
    block = router.render_yandex_intents_block([const.CMD_MY_WAVE, const.CMD_PAUSE])
    merged1 = router.merge_yandex_intents_yaml(existing, block)
    merged2 = router.merge_yandex_intents_yaml(merged1, block)
    assert merged1 == merged2

    parsed = yaml.safe_load(merged1)
    intents = parsed["yandex_station_intents"]["intents"]
    assert "Мы ушли" in intents
    assert "Мы дома" in intents
    assert "Моя волна на телевизоре" in intents
    assert "Пауза на телевизоре" in intents


def test_combinatorial_phrase_templates_and_limits() -> None:
    expanded = templates.build_intent_templates(
        device_aliases=["телевизор", "приставка", "телек", "проектор"]
    )
    assert (
        router.match_command(
            "Поставь паузу на телеке",
            device_aliases=["телевизор", "приставка", "телек"],
        )
        == const.CMD_PAUSE
    )
    assert (
        router.match_command(
            "Сделай громче на проекторе",
            device_aliases=["проектор"],
        )
        == const.CMD_VOLUME_UP
    )
    # Enforce Yandex Smart Home limit (<= 4 phrases per scenario via auto-chunking)
    for cmd_id, spec in expanded.items():
        total = 1 + len(spec["extra"])
        assert total <= 16, cmd_id

    rendered = router.render_yandex_intents_block(
        const.DEFAULT_ENABLED_COMMANDS, device_aliases=["телевизор", "приставка"]
    )
    parsed = yaml.safe_load("yandex_station_intents:\n  intents:\n" + rendered)
    for scenario_name, body in parsed["yandex_station_intents"]["intents"].items():
        extra_list = (body or {}).get("extra_phrases") or []
        assert len(extra_list) <= templates.MAX_YANDEX_PHRASES_PER_SCENARIO - 1, scenario_name
        # Every chunk's scenario name must still resolve back to a command!
        assert router.match_command(scenario_name, const.DEFAULT_ENABLED_COMMANDS) is not None, scenario_name

    # Never generate bare "Включи телевизор"
    power_phrases = [expanded[const.CMD_POWER_ON]["primary"], *expanded[const.CMD_POWER_ON]["extra"]]
    assert "Включи телевизор" not in power_phrases


def test_transfer_music_phrases_and_ma_handoff() -> None:
    assert router.match_command("Перекинь музыку на телевизор") == const.CMD_TRANSFER_MUSIC
    assert router.match_command("Переключи музыку на телевизор") == const.CMD_TRANSFER_MUSIC
    assert router.match_command("Перекинь музыку на приставку") == const.CMD_TRANSFER_MUSIC
    assert router.match_command("Переключи музыку на приставку") == const.CMD_TRANSFER_MUSIC

    # Exact content_id match takes precedence over other tracks
    tracks = [
        {"uri": "spotify://track/999"},
        {"uri": "yandex_music--cP54vpzd://track/111111"},
        {"uri": "yandex_music--cP54vpzd://track/38633712"},
    ]
    assert (
        adapters.select_best_ma_track_uri(tracks, content_id="38633712")
        == "yandex_music--cP54vpzd://track/38633712"
    )
    assert (
        adapters.select_best_ma_track_uri(tracks, content_id=None)
        == "yandex_music--cP54vpzd://track/111111"
    )

    track = adapters.SpeakerTrackInfo(
        speaker_entity_id="media_player.yandex_station_r107fx6005vvzg",
        title="Группа крови",
        artist="КИНО",
        content_id="38633712",
    )
    calls = adapters.build_transfer_music_calls(
        "media_player.w2ultra_104_airplay",
        track,
        resolved_uri="yandex_music--cP54vpzd://track/38633712",
        radio_mode=True,
    )
    assert len(calls) == 2
    assert calls[0].domain == "media_player"
    assert calls[0].service == "media_pause"
    assert calls[0].target == {"entity_id": "media_player.yandex_station_r107fx6005vvzg"}
    assert calls[1].domain == "music_assistant"
    assert calls[1].service == "play_media"
    assert calls[1].target == {"entity_id": "media_player.w2ultra_104_airplay"}
    assert calls[1].data == {
        "media_id": "yandex_music--cP54vpzd://track/38633712",
        "media_type": "track",
        "enqueue": "replace",
        "radio_mode": False,
    }

    shuffle_off = adapters.build_shuffle_off_call("media_player.w2ultra_104_airplay")
    assert shuffle_off.domain == "media_player"
    assert shuffle_off.service == "shuffle_set"
    assert shuffle_off.target == {"entity_id": "media_player.w2ultra_104_airplay"}
    assert shuffle_off.data == {"shuffle": False}

    # Radio follow-up appends similar tracks behind track #0 without disturbing it
    followup = adapters.build_radio_followup_call(
        "media_player.w2ultra_104_airplay",
        track,
        resolved_uri="yandex_music--cP54vpzd://track/38633712",
    )
    assert followup.domain == "music_assistant"
    assert followup.service == "play_media"
    assert followup.data == {
        "media_id": "yandex_music--cP54vpzd://track/38633712",
        "media_type": "track",
        "enqueue": "add",
        "radio_mode": True,
    }

    # Fallback when search returns no URI (pass title + artist directly to MA)
    fallback_calls = adapters.build_transfer_music_calls(
        "media_player.w2ultra_104_airplay",
        track,
        resolved_uri=None,
        radio_mode=False,
    )
    assert fallback_calls[1].data == {
        "media_id": "Группа крови",
        "artist": "КИНО",
        "media_type": "track",
        "enqueue": "replace",
        "radio_mode": False,
    }

    # Active Music Assistant AirPlay playback receives transport commands seamlessly
    tv = adapters.TargetTV(
        entity_id="media_player.televizor",
        remote_entity_id="remote.televizor",
        ma_player_entity_id="media_player.w2ultra_104_airplay",
        platform=const.PLATFORM_ANDROID_TV,
        area_id="gostinaia",
    )
    ma_pause = adapters.build_service_calls(tv, const.CMD_PAUSE, prefer_ma_transport=True)
    assert len(ma_pause) == 1
    assert ma_pause[0].domain == "media_player"
    assert ma_pause[0].service == "media_pause"
    assert ma_pause[0].target == {"entity_id": "media_player.w2ultra_104_airplay"}


def test_transfer_music_seek_position_calculation() -> None:
    from datetime import datetime, timezone

    t0 = datetime(2026, 12, 9, 10, 15, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 12, 9, 10, 15, 12, tzinfo=timezone.utc)

    # Playing: adds elapsed seconds since media_position_updated_at
    pos_playing = adapters.compute_transfer_seek_position(
        30.5, duration=235.0, updated_at=t0, now=t1, is_playing=True
    )
    assert pos_playing == 42.5

    # Paused: uses stored position as-is without adding elapsed wall time
    pos_paused = adapters.compute_transfer_seek_position(
        30.5, duration=235.0, updated_at=t0, now=t1, is_playing=False
    )
    assert pos_paused == 30.5

    # Too close to start (< 3s): skip seek
    assert (
        adapters.compute_transfer_seek_position(
            1.8, duration=235.0, updated_at=t1, now=t1, is_playing=False
        )
        is None
    )

    # Clamp near end of track so we never seek past duration
    assert (
        adapters.compute_transfer_seek_position(
            234.0, duration=235.0, updated_at=t1, now=t1, is_playing=False
        )
        == 232.0
    )

    seek_call = adapters.build_seek_call("media_player.w2ultra_104_airplay", 42.5)
    assert seek_call.domain == "media_player"
    assert seek_call.service == "media_seek"
    assert seek_call.target == {"entity_id": "media_player.w2ultra_104_airplay"}
    assert seek_call.data == {"seek_position": 42.5}


def test_return_music_local_and_cloud_speaker_seek() -> None:
    assert router.match_command("Верни музыку на колонку") == const.CMD_RETURN_MUSIC
    assert router.match_command("Перекинь музыку на колонку") == const.CMD_RETURN_MUSIC
    assert router.match_command("Переключи музыку на колонку") == const.CMD_RETURN_MUSIC
    assert router.match_command("Верни на колонку") == const.CMD_RETURN_MUSIC

    # Extract Yandex Music track ID, ignoring local MA library IDs
    assert (
        adapters.extract_yandex_track_id("yandex_music--cP54vpzd://track/38633712")
        == "38633712"
    )
    assert adapters.extract_yandex_track_id("38633712") == "38633712"
    assert adapters.extract_yandex_track_id("library://track/112") is None

    # Russian voice rewind declensions for cloud-only speakers
    assert adapters.format_russian_seek_command(45) == "Перемотай трек на 45 секунд вперед"
    assert adapters.format_russian_seek_command(60) == "Перемотай трек на 1 минуту вперед"
    assert (
        adapters.format_russian_seek_command(81)
        == "Перемотай трек на 1 минуту 21 секунду вперед"
    )
    assert (
        adapters.format_russian_seek_command(122)
        == "Перемотай трек на 2 минуты 2 секунды вперед"
    )

    ma_track = adapters.SpeakerTrackInfo(
        speaker_entity_id="media_player.w2ultra_104_airplay",
        title="Группа крови",
        artist="КИНО",
        content_id="yandex_music--cP54vpzd://track/38633712",
        position=85.0,
        duration=235.0,
    )

    # Local Glagol speaker: silent playMusic by track_id + media_seek
    local_calls = adapters.build_return_music_calls(
        "media_player.w2ultra_104_airplay",
        "media_player.yandex_station_r107fx6005vvzg",
        ma_track,
        yandex_track_id="38633712",
        is_cloud_speaker=False,
    )
    assert local_calls[0].service == "media_pause"
    assert local_calls[1].service == "play_media"
    assert local_calls[1].data == {
        "media_content_id": "38633712",
        "media_content_type": "track",
    }
    local_seek = adapters.build_speaker_seek_call(
        "media_player.yandex_station_r107fx6005vvzg", 85.0, is_cloud_speaker=False
    )
    assert local_seek.service == "media_seek"
    assert local_seek.data == {"seek_position": 85.0}

    # Cloud-only speaker (assumed_state: true): voice command + voice rewind hack
    cloud_calls = adapters.build_return_music_calls(
        "media_player.w2ultra_104_airplay",
        "media_player.yandex_station_9410503441102c1b068b",
        ma_track,
        yandex_track_id="38633712",
        is_cloud_speaker=True,
    )
    assert cloud_calls[1].data == {
        "media_content_id": "Включи КИНО Группа крови",
        "media_content_type": "command",
    }
    cloud_seek = adapters.build_speaker_seek_call(
        "media_player.yandex_station_9410503441102c1b068b", 85.0, is_cloud_speaker=True
    )
    assert cloud_seek.service == "play_media"
    assert cloud_seek.data == {
        "media_content_id": "Перемотай трек на 1 минуту 25 секунд вперед",
        "media_content_type": "command",
    }


def test_cross_room_handoff_declensions_disambiguation_and_mute() -> None:
    assert router.match_command("Перекинь музыку сюда") == const.CMD_PULL_MUSIC_HERE
    assert router.match_command("Включи это здесь") == const.CMD_PULL_MUSIC_HERE

    rooms = [
        ("gostinaia", "Гостиная", True),
        ("kukhnia", "Кухня", False),
        ("kabinet", "Кабинет", False),
        ("nasha_komnata", "Наша комната", False),
    ]
    scenarios = templates.build_room_handoff_scenarios(rooms)
    # 4 rooms * 2 (push+pull) + 1 TV push for Гостиная = 9 scenarios
    assert len(scenarios) == 9
    for sc in scenarios:
        assert 1 + len(sc.extra) <= templates.MAX_YANDEX_PHRASES_PER_SCENARIO

    m_push_kitchen = router.match_room_handoff("Перекинь музыку на кухню", rooms)
    assert m_push_kitchen == router.RoomHandoffMatch("push", "kukhnia", "speaker")

    m_pull_living = router.match_room_handoff("Переключи музыку из гостиной", rooms)
    assert m_pull_living == router.RoomHandoffMatch("pull", "gostinaia", "speaker")

    m_push_tv = router.match_room_handoff("Перекинь музыку на телевизор в гостиной", rooms)
    assert m_push_tv == router.RoomHandoffMatch("push", "gostinaia", "tv")

    m_push_bedroom = router.match_room_handoff("Перекинь музыку в спальню", rooms)
    assert m_push_bedroom == router.RoomHandoffMatch("push", "nasha_komnata", "speaker")

    # Rendered YAML including cross-room scenarios must stay <= 4 phrases per scenario
    rendered = router.render_yandex_intents_block(
        const.DEFAULT_ENABLED_COMMANDS,
        device_aliases=["телевизор", "приставка"],
        handoff_rooms=rooms,
    )
    parsed = yaml.safe_load("yandex_station_intents:\n  intents:\n" + rendered)
    intents = parsed["yandex_station_intents"]["intents"]
    assert "Перекинь музыку на кухню" in intents
    assert "Перекинь музыку из гостиной" in intents
    assert "Перекинь музыку на телевизор в гостиной" in intents
    for name, body in intents.items():
        extras = (body or {}).get("extra_phrases") or []
        assert len(extras) <= 3, name

    # Disambiguation TTS lists every playing room & track
    msg = adapters.format_disambiguation_announcement(
        [
            (
                "в гостиной",
                adapters.SpeakerTrackInfo("s1", title="Группа крови", artist="КИНО"),
            ),
            (
                "на кухне",
                adapters.SpeakerTrackInfo("s2", title="Выхода нет", artist="Сплин"),
            ),
        ]
    )
    assert "в гостиной — КИНО, Группа крови" in msg
    assert "на кухне — Сплин, Выхода нет" in msg
    assert "откуда перекинуть" in msg

    # Mute call helper
    mute_on = adapters.build_mute_call("media_player.w2ultra_104_airplay", True)
    assert mute_on.service == "volume_mute"
    assert mute_on.data == {"is_volume_muted": True}


def test_playback_waiter_strategies_and_selection() -> None:
    import asyncio
    from dataclasses import dataclass

    @dataclass
    class FakeState:
        state: str
        attributes: dict
        last_updated: str

    class FakeStates:
        def __init__(self, initial: dict[str, FakeState]) -> None:
            self._map = initial

        def get(self, eid: str):
            return self._map.get(eid)

    class FakeHass:
        def __init__(self, initial: dict[str, FakeState]) -> None:
            self.states = FakeStates(initial)

    hass = FakeHass(
        {
            "media_player.irbis": FakeState("idle", {"assumed_state": True}, "t0"),
            "media_player.midi": FakeState(
                "playing",
                {"alice_state": "SPEAKING", "media_title": "Гори ясно"},
                "t1",
            ),
            "media_player.airplay": FakeState(
                "playing",
                {"media_title": "Гори ясно"},
                "t1",
            ),
        }
    )

    # Factory selects the right strategy per device capability
    assert isinstance(
        waiters.select_playback_waiter(hass, "media_player.irbis"),
        waiters.CloudYandexSpeakerWaiter,
    )
    assert isinstance(
        waiters.select_playback_waiter(hass, "media_player.midi"),
        waiters.GlagolSpeakerWaiter,
    )
    assert isinstance(
        waiters.select_playback_waiter(hass, "media_player.airplay"),
        waiters.MediaPlayerStateWaiter,
    )

    # Adaptive cloud TTS estimate scales gently for long track names
    short_delay = waiters.estimate_cloud_ready_delay(7.5, artist="КИНО", title="Кукушка")
    long_delay = waiters.estimate_cloud_ready_delay(
        7.5, artist="Король и Шут", title="Проклятый старый дом (Акустическая версия)"
    )
    assert short_delay == 7.5
    assert long_delay > short_delay
    assert long_delay <= 11.0

    # GlagolSpeakerWaiter waits until alice_state transitions SPEAKING -> IDLE
    async def run_glagol_test() -> None:
        glagol_waiter = waiters.GlagolSpeakerWaiter(poll_interval=0.02, settle_secs=0.0)

        async def finish_speaking() -> None:
            await asyncio.sleep(0.06)
            hass.states._map["media_player.midi"] = FakeState(
                "playing",
                {"alice_state": "IDLE", "media_title": "Гори ясно"},
                "t2",
            )

        task = asyncio.create_task(finish_speaking())
        res = await glagol_waiter.wait_for(
            hass,
            waiters.WaitContext(
                entity_id="media_player.midi",
                expected_title="Гори ясно",
                prev_updated="t0",
                timeout_secs=1.0,
            ),
        )
        await task
        assert res.ready is True
        assert res.strategy == "glagol_speaker"
        assert res.reason == "playing+alice_idle"
        assert res.waited_secs >= 0.04

        # MediaPlayerStateWaiter resolves immediately on playing + updated title
        ma_waiter = waiters.MediaPlayerStateWaiter(poll_interval=0.02)
        res_ma = await ma_waiter.wait_for(
            hass,
            waiters.WaitContext(
                entity_id="media_player.airplay",
                expected_title="Гори ясно",
                prev_updated="t0",
                timeout_secs=1.0,
                settle_secs=0.0,
            ),
        )
        assert res_ma.ready is True
        assert res_ma.strategy == "media_player_state"

        # Unified mute_before_play / unmute_after_seek across local & cloud strategies
        recorded: list[tuple[str, str, dict, dict]] = []

        class FakeServices:
            async def async_call(self, domain, service, service_data=None, target=None, blocking=False):
                recorded.append((domain, service, dict(service_data or {}), dict(target or {})))

        hass.services = FakeServices()
        hass.states._map["media_player.airplay"] = FakeState(
            "idle", {"supported_features": 8, "is_volume_muted": False}, "t0"
        )
        ctx_ma = waiters.WaitContext(entity_id="media_player.airplay", post_seek_unmute_delay=0.0)
        assert await ma_waiter.mute_before_play(hass, ctx_ma) is True
        await ma_waiter.unmute_after_seek(hass, ctx_ma)
        assert recorded[0] == (
            "media_player",
            "volume_mute",
            {"is_volume_muted": True},
            {"entity_id": "media_player.airplay"},
        )
        assert recorded[1] == (
            "media_player",
            "volume_mute",
            {"is_volume_muted": False},
            {"entity_id": "media_player.airplay"},
        )

        # Cloud speaker uses native Alice voice mute/unmute preserving real volume
        recorded.clear()
        cloud_waiter = waiters.CloudYandexSpeakerWaiter(
            post_mute_gap=0.0, post_seek_unmute_delay=0.0
        )
        ctx_cloud = waiters.WaitContext(entity_id="media_player.irbis")
        assert await cloud_waiter.mute_before_play(hass, ctx_cloud) is True
        await cloud_waiter.unmute_after_seek(hass, ctx_cloud)
        assert recorded[0] == (
            "media_player",
            "play_media",
            {"media_content_id": "Выключи звук", "media_content_type": "command"},
            {"entity_id": "media_player.irbis"},
        )
        assert recorded[1] == (
            "media_player",
            "play_media",
            {"media_content_id": "Включи звук", "media_content_type": "command"},
            {"entity_id": "media_player.irbis"},
        )

    asyncio.run(run_glagol_test())


def test_cloud_shadow_track_state_elapsed_and_expiry() -> None:
    from datetime import datetime, timedelta, timezone

    t0 = datetime(2026, 12, 9, 11, 30, 0, tzinfo=timezone.utc)
    shadow = adapters.ShadowTrackState(
        entity_id="media_player.yandex_station_ff98f010ddbc4aaa17329727",
        title="Радио Чача",
        artist="Наив",
        content_id="123456",
        base_position=40.0,
        duration=200.0,
        started_at=t0,
    )

    # 35 seconds later: track is still playing at ~75.0s
    info = shadow.to_speaker_track_info(now=t0 + timedelta(seconds=35))
    assert info is not None
    assert info.speaker_entity_id == "media_player.yandex_station_ff98f010ddbc4aaa17329727"
    assert info.title == "Радио Чача"
    assert info.artist == "Наив"
    assert info.content_id == "123456"
    assert info.position == 75.0

    # Past track duration (+10s grace): automatically expires
    assert shadow.to_speaker_track_info(now=t0 + timedelta(seconds=175)) is None


def test_wol_mac_collection_and_bare_power_intents() -> None:
    tv = adapters.TargetTV(
        entity_id="media_player.televizor_2",
        remote_entity_id="remote.televizor_2",
        platform=const.PLATFORM_ANDROID_TV,
        area_id="nasha_komnata",
        wol_macs=("3C:3B:AD:C5:AB:E5",),
    )
    macs = adapters.collect_target_wol_macs(
        tv,
        {"nasha_komnata": ["1A:21:A8:BD:02:67", "3c:3b:ad:c5:ab:e5"]},
    )
    assert macs == ("1a:21:a8:bd:02:67", "3c:3b:ad:c5:ab:e5")

    assert const.CMD_POWER_ON in adapters.WAKE_CAPABLE_COMMANDS
    assert const.CMD_MY_WAVE in adapters.WAKE_CAPABLE_COMMANDS
    assert const.CMD_PAUSE not in adapters.WAKE_CAPABLE_COMMANDS

    # Bare power phrases remain opt-in for Yandex Smart Home coexistence
    assert (
        router.match_command(
            "Включи телевизор",
            enabled_commands=[const.CMD_POWER_ON, const.CMD_POWER_OFF],
        )
        is None
    )
    assert (
        router.match_command(
            "Включи телевизор",
            enabled_commands=[const.CMD_POWER_ON, const.CMD_POWER_OFF],
            allow_bare_power_intents=True,
        )
        == const.CMD_POWER_ON
    )
    assert (
        router.match_command(
            "Выключи телевизор",
            enabled_commands=[const.CMD_POWER_ON, const.CMD_POWER_OFF],
            allow_bare_power_intents=True,
        )
        == const.CMD_POWER_OFF
    )

    rendered = router.render_yandex_intents_block(
        [const.CMD_POWER_ON, const.CMD_POWER_OFF],
        allow_bare_power_intents=True,
    )
    parsed = yaml.safe_load("yandex_station_intents:\n  intents:\n" + rendered)
    intents = parsed["yandex_station_intents"]["intents"]
    all_power_phrases: set[str] = set()
    for name, body in intents.items():
        all_power_phrases.add(name)
        all_power_phrases.update((body or {}).get("extra_phrases") or [])
    assert "Включи телевизор" in all_power_phrases
    assert "Выключи телевизор" in all_power_phrases
    assert "Включи телевизор в комнате" in all_power_phrases
    assert "Выключи телевизор в комнате" in all_power_phrases


def test_transfer_wake_calls_for_android_webos_and_ma() -> None:
    android_tv = adapters.TargetTV(
        entity_id="media_player.televizor",
        remote_entity_id="remote.televizor",
        platform=const.PLATFORM_ANDROID_TV,
        ma_player_entity_id="media_player.w2ultra_104_airplay",
    )
    off_calls = adapters.build_transfer_wake_calls(android_tv, is_currently_on=False)
    assert len(off_calls) == 1
    assert off_calls[0].domain == "remote"
    assert off_calls[0].service == "turn_on"
    assert off_calls[0].target == {"entity_id": "remote.televizor"}

    on_calls = adapters.build_transfer_wake_calls(android_tv, is_currently_on=True)
    assert len(on_calls) == 1
    assert on_calls[0].domain == "remote"
    assert on_calls[0].service == "send_command"
    assert on_calls[0].target == {"entity_id": "remote.televizor"}
    assert on_calls[0].data == {"command": "WAKEUP"}

    webos_tv = adapters.TargetTV(
        entity_id="media_player.lg_webos_tv_uj630v_2",
        platform=const.PLATFORM_WEBOSTV,
        ma_player_entity_id="media_player.lg_webos_tv_uj630v",
    )
    webos_off = adapters.build_transfer_wake_calls(webos_tv, is_currently_on=False)
    assert len(webos_off) == 1
    assert webos_off[0].domain == "media_player"
    assert webos_off[0].service == "turn_on"
    assert webos_off[0].target == {"entity_id": "media_player.lg_webos_tv_uj630v_2"}
    assert adapters.build_transfer_wake_calls(webos_tv, is_currently_on=True) == []

    ma_only = adapters.TargetTV(
        entity_id="media_player.w2ultra_104_airplay",
        platform=const.PLATFORM_MUSIC_ASSISTANT,
    )
    assert adapters.build_transfer_wake_calls(ma_only, is_currently_on=False) == []
    assert adapters.build_transfer_wake_calls(ma_only, is_currently_on=True) == []

    home_android = adapters.build_transfer_home_calls(android_tv)
    assert len(home_android) == 1
    assert home_android[0].domain == "remote"
    assert home_android[0].service == "send_command"
    assert home_android[0].target == {"entity_id": "remote.televizor"}
    assert home_android[0].data == {"command": "HOME"}
    assert adapters.build_transfer_home_calls(webos_tv) == []
    assert adapters.build_transfer_home_calls(ma_only) == []


def test_voice_help_matching_and_dynamic_catalog() -> None:
    cameras_mod = _load_submodule("cameras")
    voice_help = _load_submodule("voice_help")

    assert router.match_command("Какие команды есть", const.DEFAULT_ENABLED_COMMANDS) == const.CMD_HELP_ALL
    assert (
        router.match_command("Какие команды управления музыкой есть", const.DEFAULT_ENABLED_COMMANDS)
        == const.CMD_HELP_MUSIC
    )
    assert (
        router.match_command("Какие команды управления камерами есть", const.DEFAULT_ENABLED_COMMANDS)
        == const.CMD_HELP_CAMERAS
    )
    assert (
        router.match_command("Какие команды управления телевизором есть", const.DEFAULT_ENABLED_COMMANDS)
        == const.CMD_HELP_TV
    )

    sample_yaml = (
        "yandex_station_intents:\n"
        "  mode: websocket\n"
        "  intents:\n"
        "    Мы ушли:\n"
        "    Мы дома:\n"
        "      extra_phrases:\n"
        "        - Мы пришли\n"
        "    # BEGIN alice_tv_control\n"
        "    Моя волна на телевизоре:\n"
        "    # END alice_tv_control\n"
    )
    ext = voice_help.extract_external_yandex_intents(sample_yaml)
    assert ext == [("Мы ушли", ()), ("Мы дома", ("Мы пришли",))]

    cams = [
        cameras_mod.CameraRecord(
            camera_id="camera_street_pole",
            entity_id="camera.camera_street_pole",
            name="Столб",
            enabled=True,
            main_stream="camera_street_pole",
            sub_stream="camera_street_pole_sub",
            ptz=cameras_mod.CameraPtzInfo(has_pt=True, has_zoom=True),
        )
    ]
    catalog = voice_help.build_voice_help_catalog(
        enabled_commands=[const.CMD_MY_WAVE, const.CMD_APP_YOUTUBE, const.CMD_HELP_ALL],
        handoff_rooms=[("kukhnia", "Кухня", False)],
        cameras_enabled=True,
        cameras=cams,
        external_intents=ext,
    )

    assert "Перекинь музыку на кухню" in catalog.spoken_for("music")
    assert "ютуб" in catalog.spoken_for("tv").casefold()
    assert "Включить ТВ" not in catalog.to_markdown("tv")
    assert "Столб" in catalog.spoken_for("cameras")
    assert "Камеру влево" in catalog.spoken_for("cameras")
    assert "Мы ушли" in catalog.to_markdown("home")
    assert "Справка по командам" not in catalog.to_markdown("home")

    for cat_id in ("all", "music", "tv", "cameras", "home"):
        assert len(catalog.spoken_for(cat_id, short=True)) <= 78

    legacy = ["my_wave", "pause"]
    with_help = router.resolve_enabled_commands(legacy, voice_help_enabled=True)
    assert all(h in with_help for h in const.HELP_COMMANDS)
    without_help = router.resolve_enabled_commands(with_help, voice_help_enabled=False)
    assert without_help == legacy


