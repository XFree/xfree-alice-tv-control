"""Каналы вывода (VoiceOutput и TvOutput) для голосового зрения и событий Frigate."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, Literal

from .interfaces import ReviewEvent, VisionAnswer

# Имя события шины HA для ТВ-оверлея / Android TV APK (Фаза 2)
EVENT_VISION_DISPLAY = "alice_tv_control_vision_display"


def _format_hhmm(ts: float) -> str:
    """Форматирует Unix timestamp в локальное время ЧЧ:ММ."""
    if ts <= 0:
        return ""
    return datetime.fromtimestamp(ts).astimezone().strftime("%H:%M")


def format_events_for_voice(
    events: list[tuple[int, ReviewEvent]],
    *,
    period_label: str = "за ночь",
    max_spoken: int = 3,
) -> str:
    """Формирует естественный голосовой отчёт со списком событий и подсказкой номера."""
    if not events:
        return f"Событий {period_label} не зафиксировано. Всё спокойно."

    total = len(events)
    if total == 1:
        header = f"За {period_label.removeprefix('за ').strip()} зафиксировано 1 событие."
    else:
        header = f"Событий {period_label}: {total}."

    parts = [header]
    shown = events[:max_spoken]
    for idx, ev in shown:
        t_str = _format_hhmm(ev.start_ts)
        when = f" в {t_str}" if t_str else ""
        threat = " (повышенное внимание)" if ev.threat_level >= 1 else ""
        parts.append(f"Номер {idx}{when}, {ev.camera_label}: {ev.short_summary}{threat}")

    if total > max_spoken:
        parts.append(f"Всего событий {total}, остальные выведены в списке.")

    if total == 1:
        parts.append("Чтобы посмотреть запись, скажи: Алиса, включи запись 1.")
    else:
        parts.append(f"Чтобы посмотреть запись, скажи: Алиса, включи запись от 1 до {total}.")

    return " ".join(parts)


def format_event_media_for_voice(
    index: int,
    event: ReviewEvent,
    *,
    mode: Literal["snapshot", "clip"],
) -> str:
    """Формирует голосовое сопровождение при показе скриншота или клипа события."""
    t_str = _format_hhmm(event.start_ts)
    when = f" в {t_str}" if t_str else ""
    if mode == "clip":
        return f"Включаю запись события номер {index}{when}, {event.camera_label}."
    return (
        f"Показываю событие номер {index}{when}, {event.camera_label}: "
        f"{event.short_summary} Чтобы запустить видео, скажи: Алиса, включи запись {index}."
    )


class VoiceOutput:
    """Канал голосовой озвучки (абстрагирован от конкретного TTS / колонки)."""

    def __init__(
        self,
        announce_fn: Callable[[str | None, str], Awaitable[None]],
    ) -> None:
        self._announce_fn = announce_fn

    async def present_answer(
        self,
        answer: VisionAnswer,
        *,
        area_id: str | None = None,
        speaker_entity_id: str | None = None,
    ) -> None:
        if answer.text:
            await self._announce_fn(speaker_entity_id, answer.text)

    async def present_event_list(
        self,
        events: list[tuple[int, ReviewEvent]],
        *,
        period_label: str,
        area_id: str | None = None,
        speaker_entity_id: str | None = None,
    ) -> None:
        text = format_events_for_voice(events, period_label=period_label)
        await self._announce_fn(speaker_entity_id, text)

    async def present_event_media(
        self,
        index: int,
        event: ReviewEvent,
        *,
        mode: Literal["snapshot", "clip"],
        area_id: str | None = None,
        speaker_entity_id: str | None = None,
    ) -> None:
        text = format_event_media_for_voice(index, event, mode=mode)
        await self._announce_fn(speaker_entity_id, text)


class TvOutput:
    """Канал вывода на экран ТВ (публикует структурированные команды дисплея)."""

    def __init__(
        self,
        fire_event_fn: Callable[[str, dict[str, Any]], None],
        open_live_camera_fn: Callable[[str | None, str], Awaitable[None]] | None = None,
        push_display_fn: Callable[[str | None, dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self._fire_event_fn = fire_event_fn
        self._open_live_camera_fn = open_live_camera_fn
        self._push_display_fn = push_display_fn

    async def _emit_display(self, area_id: str | None, payload: dict[str, Any]) -> None:
        self._fire_event_fn(EVENT_VISION_DISPLAY, payload)
        if self._push_display_fn is not None:
            await self._push_display_fn(area_id, payload)

    async def present_answer(
        self,
        answer: VisionAnswer,
        *,
        area_id: str | None = None,
        speaker_entity_id: str | None = None,
    ) -> None:
        if self._open_live_camera_fn is not None and answer.camera:
            await self._open_live_camera_fn(area_id, answer.camera)
        await self._emit_display(
            area_id,
            {
                "view": "live_answer",
                "area_id": area_id,
                "answer": answer.to_dict(),
            },
        )

    async def present_event_list(
        self,
        events: list[tuple[int, ReviewEvent]],
        *,
        period_label: str,
        area_id: str | None = None,
        speaker_entity_id: str | None = None,
    ) -> None:
        await self._emit_display(
            area_id,
            {
                "view": "events_overlay",
                "area_id": area_id,
                "period_label": period_label,
                "hint": "Скажи: Алиса, включи запись 1",
                "events": [ev.to_dict(index=idx) for idx, ev in events],
            },
        )

    async def present_event_media(
        self,
        index: int,
        event: ReviewEvent,
        *,
        mode: Literal["snapshot", "clip"],
        area_id: str | None = None,
        speaker_entity_id: str | None = None,
    ) -> None:
        await self._emit_display(
            area_id,
            {
                "view": "event_media",
                "mode": mode,
                "area_id": area_id,
                "index": index,
                "hint": f"Скажи: Алиса, включи запись {index}" if mode == "snapshot" else "",
                "event": event.to_dict(index=index),
            },
        )
