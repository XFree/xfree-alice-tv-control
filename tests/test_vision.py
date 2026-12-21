"""Unit-тесты для пакета alice_tv_control.vision (Фаза 1)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sys
import types

if "aiohttp" not in sys.modules:
    try:
        import aiohttp  # noqa: F401
    except ImportError:
        _aiohttp_stub = types.ModuleType("aiohttp")

        class _ClientError(Exception):
            pass

        class _ClientTimeout:
            def __init__(self, total=None, **kwargs):
                self.total = total

        class _ClientSession:
            pass

        _aiohttp_stub.ClientError = _ClientError  # type: ignore[attr-defined]
        _aiohttp_stub.ClientTimeout = _ClientTimeout  # type: ignore[attr-defined]
        _aiohttp_stub.ClientSession = _ClientSession  # type: ignore[attr-defined]
        sys.modules["aiohttp"] = _aiohttp_stub

_PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "alice_tv_control"


def _load_vision():
    pkg_name = "alice_tv_control_vision_pkg"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(_PKG_DIR)]  # type: ignore[attr-defined]
        sys.modules[pkg_name] = pkg
    full = f"{pkg_name}.vision"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(
        full,
        _PKG_DIR / "vision" / "__init__.py",
        submodule_search_locations=[str(_PKG_DIR / "vision")],
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


_vision = _load_vision()
EVENT_VISION_DISPLAY = _vision.EVENT_VISION_DISPLAY
EventSessionStore = _vision.EventSessionStore
FrigateVisionAdapter = _vision.FrigateVisionAdapter
FrigateVisionError = _vision.FrigateVisionError
OutputChannel = _vision.OutputChannel
ReviewEvent = _vision.ReviewEvent
TvOutput = _vision.TvOutput
VisionAnswer = _vision.VisionAnswer
VisionProvider = _vision.VisionProvider
VoiceOutput = _vision.VoiceOutput
build_vision_intent_scenarios = _vision.build_vision_intent_scenarios
clean_for_tts = _vision.clean_for_tts
format_event_media_for_voice = _vision.format_event_media_for_voice
format_events_for_voice = _vision.format_events_for_voice
match_vision_voice_command = _vision.match_vision_voice_command
resolve_time_window = _vision.resolve_time_window


class _FakeResponse:
    def __init__(self, status: int = 200, json_data=None, lines: list[bytes] | None = None) -> None:
        self.status = status
        self._json_data = json_data
        self._lines = lines or []
        self.content = self._iter_lines()

    async def _iter_lines(self):
        for ln in self._lines:
            yield ln

    async def json(self):
        return self._json_data

    async def text(self) -> str:
        return str(self._json_data)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeSession:
    def __init__(self, resp: _FakeResponse) -> None:
        self.resp = resp
        self.calls: list[tuple[str, str, dict]] = []

    def post(self, url: str, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.resp

    def get(self, url: str, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.resp


def test_clean_for_tts_strips_markdown_and_truncates() -> None:
    raw = "**На камере** `camera_street_pole`:\n- Пустая дорога\n- [Ссылка](http://x) без движения."
    assert clean_for_tts(raw) == "На камере camera_street_pole: Пустая дорога Ссылка без движения."
    long_txt = "Первое предложение. " + ("слово " * 100)
    cut = clean_for_tts(long_txt, max_chars=40)
    assert len(cut) <= 41
    assert cut.endswith(".")


def test_frigate_adapter_implements_protocol() -> None:
    adapter = FrigateVisionAdapter("http://192.168.31.140:5000", lambda: _FakeSession(_FakeResponse()))
    assert isinstance(adapter, VisionProvider)


def test_frigate_describe_live_and_tools() -> None:
    fake_resp = _FakeResponse(
        status=200,
        json_data={
            "message": {"role": "assistant", "content": "**У входа** никого нет."},
            "tool_calls": [{"name": "get_live_context", "arguments": {"camera": "camera_street_pole"}}],
        },
    )
    session = _FakeSession(fake_resp)
    adapter = FrigateVisionAdapter("http://192.168.31.140:5000/", lambda: session)
    ans = asyncio.run(adapter.describe_live("camera_street_pole"))

    assert ans.text == "У входа никого нет."
    assert ans.camera == "camera_street_pole"
    assert ans.tool_calls == ("get_live_context",)
    assert session.calls[0][1] == "http://192.168.31.140:5000/api/chat/completion"
    assert session.calls[0][2]["json"]["stream"] is False


def test_frigate_stream_live_parses_sse() -> None:
    sse_lines = [
        'data: {"type": "tool_start", "name": "get_live_context"}\n'.encode("utf-8"),
        'data: {"choices": [{"delta": {"content": "На улице "}}]}\n'.encode("utf-8"),
        'data: {"delta": "спокойно."}\n'.encode("utf-8"),
        b"data: [DONE]\n",
    ]
    session = _FakeSession(_FakeResponse(status=200, lines=sse_lines))
    adapter = FrigateVisionAdapter("http://192.168.31.140:5000", lambda: session)

    async def _collect():
        return [c async for c in adapter.stream_live("camera_street_pole")]

    chunks = asyncio.run(_collect())
    assert chunks[0].kind == "status" and chunks[0].tool_name == "get_live_context"
    tokens = "".join(c.text for c in chunks if c.kind == "token")
    assert tokens == "На улице спокойно."
    assert chunks[-1].kind == "done"


def test_frigate_list_events_parses_metadata_and_fallback() -> None:
    raw = [
        {
            "id": "rev-1",
            "camera": "camera_street_pole",
            "start_time": 1766300000.0,
            "end_time": 1766300025.0,
            "severity": "alert",
            "thumb_path": "/media/frigate/clips/review/thumb-rev-1.webp",
            "data": {
                "objects": ["car"],
                "metadata": {
                    "title": "Машина у ворот",
                    "shortSummary": "Белый фургон остановился у ворот.",
                    "scene": "Белый фургон подъехал и остановился у ворот.",
                    "potential_threat_level": 1,
                },
            },
        },
        {
            "id": "rev-2",
            "camera": "camera_hallway",
            "start_time": 1766301000.0,
            "end_time": 1766301010.0,
            "severity": "alert",
            "data": {"objects": ["person"]},
        },
    ]
    session = _FakeSession(_FakeResponse(status=200, json_data=raw))
    adapter = FrigateVisionAdapter(
        "http://192.168.31.140:5000",
        lambda: session,
        camera_labels={"camera_street_pole": "Улица", "camera_hallway": "Прихожая"},
    )
    events = asyncio.run(adapter.list_events(after_ts=1766290000, before_ts=1766310000))

    assert len(events) == 2
    assert events[0].camera_label == "Улица"
    assert events[0].short_summary == "Белый фургон остановился у ворот."
    assert events[0].threat_level == 1
    assert "/clips/review/thumb-rev-1.webp" in events[0].media.snapshot_url
    assert "/clip.mp4" in events[0].media.clip_url
    assert "/vod/camera_street_pole/" in events[0].media.vod_url
    # Fallback для события без GenAI metadata
    assert "человек" in events[1].short_summary


def test_frigate_adapter_stream_live_ndjson() -> None:
    ndjson_lines = [
        '{"type":"content","delta":"На улице "}\n'.encode("utf-8"),
        '{"type":"content","delta":"спокойно."}\n'.encode("utf-8"),
        b'{"type":"done"}\n',
    ]
    session = _FakeSession(_FakeResponse(status=200, lines=ndjson_lines))
    adapter = FrigateVisionAdapter("http://192.168.31.140:5000", lambda: session)

    async def _collect():
        return [c async for c in adapter.stream_live("camera_street_pole")]

    chunks = asyncio.run(_collect())
    tokens = "".join(c.text for c in chunks if c.kind == "token")
    assert tokens == "На улице спокойно."
    assert chunks[-1].kind == "done"


def test_frigate_error_without_url() -> None:
    adapter = FrigateVisionAdapter("", lambda: _FakeSession(_FakeResponse()))
    try:
        asyncio.run(adapter.describe_live("camera_street_pole"))
    except FrigateVisionError:
        return
    raise AssertionError("Expected FrigateVisionError when URL is empty")


def test_event_session_store_numbering_numerals_and_ttl() -> None:
    now = [1000.0]
    store = EventSessionStore(ttl_sec=60.0, max_items=5, clock=lambda: now[0])
    evs = [
        ReviewEvent(
            event_id=f"id-{i}",
            camera="camera_street_pole",
            camera_label="Улица",
            start_ts=1766300000 + i * 60,
            end_ts=1766300010 + i * 60,
            severity="alert",
            title=f"Событие {i}",
            short_summary=f"Описание {i}.",
            scene=f"Сцена {i}.",
        )
        for i in range(1, 4)
    ]
    numbered = store.save("living_room", evs, period_label="за ночь")
    assert [idx for idx, _ in numbered] == [1, 2, 3]

    # Резолвинг по умолчанию, русскому числительному, навигации и event_id
    assert store.resolve("living_room", "last")[0] == 1
    assert store.resolve("living_room", "второе")[0] == 2
    assert store.resolve("living_room", "next")[0] == 3
    assert store.resolve("living_room", "prev")[0] == 2
    assert store.resolve("living_room", "id-1")[0] == 1

    # Истечение TTL
    now[0] += 65.0
    assert store.resolve("living_room", 1) is None


def test_resolve_time_window_night_preset() -> None:
    morning = datetime(2026, 12, 21, 7, 30, tzinfo=timezone.utc)
    a, b, label = resolve_time_window("night", now=morning)
    assert label == "за ночь"
    assert b == morning.timestamp()
    assert abs((b - a) - 9.5 * 3600) < 1e-6


def test_outputs_and_voice_formatting() -> None:
    spoken: list[tuple[str | None, str]] = []
    fired: list[tuple[str, dict]] = []

    async def _announce(spk, txt):
        spoken.append((spk, txt))

    voice_out = VoiceOutput(_announce)
    tv_out = TvOutput(lambda evt, data: fired.append((evt, data)))
    assert isinstance(voice_out, OutputChannel)
    assert isinstance(tv_out, OutputChannel)

    ev = ReviewEvent(
        event_id="ev-1",
        camera="camera_street_pole",
        camera_label="Улица",
        start_ts=1766300000,
        end_ts=1766300020,
        severity="alert",
        title="Машина",
        short_summary="Подъехала машина.",
        scene="Подъехала белая машина.",
        threat_level=1,
    )
    txt = format_events_for_voice([(1, ev)], period_label="за ночь")
    assert "включи запись 1" in txt
    assert "повышенное внимание" in txt

    snap_txt = format_event_media_for_voice(1, ev, mode="snapshot")
    assert "включи запись 1" in snap_txt

    asyncio.run(voice_out.present_answer(VisionAnswer("Тихо.", "Тихо."), speaker_entity_id="media_player.alisa"))
    assert spoken == [("media_player.alisa", "Тихо.")]

    asyncio.run(tv_out.present_event_list([(1, ev)], period_label="за ночь", area_id="hall"))
    assert fired[0][0] == EVENT_VISION_DISPLAY
    assert fired[0][1]["view"] == "events_overlay"
    assert fired[0][1]["events"][0]["index"] == 1


def test_vision_voice_intents_generation_and_matching() -> None:
    aliases = [("camera_street_pole", "улица"), ("camera_hallway", "прихожая")]
    scenarios = build_vision_intent_scenarios(aliases, max_numbered=3)
    ids = {s["id"] for s in scenarios}
    assert {"vision_night_summary", "vision_play_1", "vision_play_3", "vision_describe_camera_street_pole"} <= ids

    m1 = match_vision_voice_command("Что было ночью?", aliases)
    assert m1 is not None and m1.service == "review_summary" and m1.params["period"] == "night"

    m2 = match_vision_voice_command("Включи запись два", aliases)
    assert m2 is not None and m2.service == "show_event" and m2.params == {"ref": 2, "mode": "clip"}

    m3 = match_vision_voice_command("Покажи это событие", aliases)
    assert m3 is not None and m3.service == "show_event" and m3.params == {"ref": "last", "mode": "snapshot"}

    m4 = match_vision_voice_command("Что происходит на камере улица", aliases)
    assert m4 is not None and m4.service == "describe_camera" and m4.params == {"camera": "camera_street_pole"}

    m5 = match_vision_voice_command("Расскажи про гостиную", [("camera_hall", "гостиная")])
    assert m5 is not None and m5.service == "describe_camera" and m5.params == {"camera": "camera_hall"}

    m6 = match_vision_voice_command("Что происходит в гостиной", [("camera_hall", "гостиную")])
    assert m6 is not None and m6.service == "describe_camera" and m6.params == {"camera": "camera_hall"}

    hall_sc = next(
        s for s in build_vision_intent_scenarios([("camera_hall", "гостиная")])
        if s["id"] == "vision_describe_camera_hall"
    )
    assert "расскажи про гостиную" in hall_sc["phrases"]
    assert "что происходит в гостиной" in hall_sc["phrases"]

    # Поиск людей по всем камерам и по конкретной камере
    m7 = match_vision_voice_command("Найди людей на камерах", aliases)
    assert m7 is not None and m7.service == "review_summary"
    assert m7.params == {"period": "today", "severity": "all", "labels": ["person"], "show_on_tv": True}

    m8 = match_vision_voice_command("Кто приходил сегодня", aliases)
    assert m8 is not None and m8.service == "review_summary"
    assert m8.params["labels"] == ["person"] and "camera" not in m8.params

    m8b = match_vision_voice_command("Кто был сегодня", aliases)
    assert m8b is not None and m8b.service == "review_summary"
    assert m8b.params["labels"] == ["person"] and "camera" not in m8b.params

    m9 = match_vision_voice_command("Найди людей в прихожей", [("camera_hallway", "прихожая")])
    assert m9 is not None and m9.service == "review_summary"
    assert m9.params == {
        "period": "today",
        "camera": "camera_hallway",
        "severity": "all",
        "labels": ["person"],
        "show_on_tv": True,
    }

    m10 = match_vision_voice_command("Кто был на столбе", [("camera_street_pole", "столб")])
    assert m10 is not None and m10.service == "review_summary"
    assert m10.params["camera"] == "camera_street_pole" and m10.params["labels"] == ["person"]

    people_all_sc = next(
        s for s in build_vision_intent_scenarios([("camera_hallway", "прихожая")])
        if s["id"] == "vision_people_today"
    )
    assert "найди людей на камерах" in people_all_sc["phrases"]
    people_cam_sc = next(
        s for s in build_vision_intent_scenarios([("camera_hallway", "прихожая")])
        if s["id"] == "vision_people_camera_hallway"
    )
    assert "найди людей в прихожей" in people_cam_sc["phrases"]


def test_frigate_list_events_filters_by_labels() -> None:
    fake_resp = _FakeResponse(
        status=200,
        json_data=[
            {
                "id": "1-p",
                "camera": "camera_street_pole",
                "start_time": 1766300000,
                "end_time": 1766300020,
                "severity": "detection",
                "data": {"objects": ["person"], "metadata": {"title": "Человек"}},
            },
            {
                "id": "2-c",
                "camera": "camera_street_pole",
                "start_time": 1766300100,
                "end_time": 1766300120,
                "severity": "alert",
                "data": {"objects": ["car"], "metadata": {"title": "Машина"}},
            },
        ],
    )
    session = _FakeSession(fake_resp)
    adapter = FrigateVisionAdapter("http://192.168.31.140:5000", lambda: session)
    events = asyncio.run(
        adapter.list_events(
            after_ts=1766290000,
            before_ts=1766310000,
            severity="all",
            labels=("person",),
        )
    )
    assert [ev.event_id for ev in events] == ["1-p"]
    assert session.calls[0][2]["params"]["labels"] == "person"
    assert "severity" not in session.calls[0][2]["params"]


def test_tv_output_pushes_display_and_opens_live_camera() -> None:
    fired: list[tuple[str, dict]] = []
    pushed: list[tuple[str | None, dict]] = []
    opened: list[tuple[str | None, str]] = []

    async def _push(area_id: str | None, payload: dict) -> None:
        pushed.append((area_id, payload))

    async def _open_cam(area_id: str | None, cam_id: str) -> None:
        opened.append((area_id, cam_id))

    tv_out = TvOutput(
        fire_event_fn=lambda evt, data: fired.append((evt, data)),
        open_live_camera_fn=_open_cam,
        push_display_fn=_push,
    )
    ev = ReviewEvent(
        event_id="1766300000.123-abc",
        camera="camera_street_pole",
        camera_label="Улица",
        start_ts=1766300000,
        end_ts=1766300025,
        severity="alert",
        title="Гость",
        short_summary="Подошёл человек к калитке.",
        scene="Человек у калитки.",
    )
    asyncio.run(tv_out.present_answer(VisionAnswer("Спокойно.", "Спокойно.", camera="camera_street_pole"), area_id="gostinaia"))
    asyncio.run(tv_out.present_event_media(1, ev, mode="clip", area_id="gostinaia"))

    assert opened == [("gostinaia", "camera_street_pole")]
    assert len(fired) == 2
    assert len(pushed) == 2
    assert pushed[0][1]["view"] == "live_answer"
    assert pushed[1][1]["view"] == "event_media"
    assert pushed[1][1]["mode"] == "clip"
    assert pushed[1][1]["event"]["event_id"] == "1766300000.123-abc"


def test_vision_scenarios_fit_yandex_phrases_limit() -> None:
    import re

    yandex_allowed = re.compile(r"^[а-яА-ЯёЁa-zA-Z0-9 ]+$")
    scenarios = build_vision_intent_scenarios(
        [
            ("camera_street_pole", "улица"),
            ("camera_feeder", "кормушка"),
            ("camera_hallway", "прихожая"),
        ],
        max_numbered=5,
    )
    for sc in scenarios:
        phrases = sc["phrases"]
        assert 1 <= len(phrases) <= 4, f"Сценарий {sc['id']} превышает лимит 4 фраз Яндекса"
        for p in phrases:
            assert yandex_allowed.match(p), f"Недопустимые символы в фразе Яндекса: {p!r}"

    # Проверяем новые разговорные фразы
    m_guest = match_vision_voice_command("кто заходил в гости", [("camera_street_pole", "улица")])
    assert m_guest and m_guest.service == "review_summary" and m_guest.params["labels"] == ["person"]
    m_today = match_vision_voice_command("покажи события", [])
    assert m_today and m_today.service == "review_summary" and m_today.params["period"] == "today"


def test_router_rejects_invalid_yandex_phrase_fail_fast() -> None:
    spec = importlib.util.spec_from_file_location(
        "alice_tv_control_vision_pkg.router", _PKG_DIR / "router.py"
    )
    assert spec and spec.loader
    router_mod = importlib.util.module_from_spec(spec)
    sys.modules["alice_tv_control_vision_pkg.router"] = router_mod
    spec.loader.exec_module(router_mod)
    try:
        router_mod.render_yandex_intents_block(
            enabled_commands=[],
            extra_scenarios=[("что происходит на камере столб (улица)", ())],
        )
    except ValueError as err:
        assert "Недопустимая фраза" in str(err)
        return
    raise AssertionError("Expected ValueError for invalid Yandex phrase")

