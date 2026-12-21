"""Интерфейсы (Protocols) и DTO для модуля голосового зрения и событий Frigate."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
import re
from typing import Any, Literal, Protocol, runtime_checkable

# Регулярные выражения для очистки ответа VLM под голосовую озвучку (TTS)
_MD_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_MD_INLINE_RE = re.compile(r"[`*#>]")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_WS_RE = re.compile(r"\s+")


def clean_for_tts(text: str, *, max_chars: int = 500) -> str:
    """Очищает markdown/служебные символы из ответа модели для естественной озвучки."""
    cleaned = _MD_CODE_RE.sub("", text or "")
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _MD_INLINE_RE.sub("", cleaned)
    # Убираем маркеры списков в начале строк
    lines = [re.sub(r"^\s*[-•]\s+", "", ln).strip() for ln in cleaned.splitlines()]
    cleaned = " ".join(ln for ln in lines if ln)
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    if max_chars > 0 and len(cleaned) > max_chars:
        cut = cleaned[:max_chars]
        # Стараемся обрезать по границе предложения или слова
        dot = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
        if dot >= max_chars // 2:
            return cut[: dot + 1].strip()
        return cut.rsplit(" ", 1)[0].rstrip(" ,;:-") + "."
    return cleaned


@dataclass(frozen=True, slots=True)
class VisionChunk:
    """Фрагмент потокового SSE-ответа от VisionProvider."""

    kind: Literal["status", "token", "done", "error"]
    text: str = ""
    tool_name: str | None = None


@dataclass(frozen=True, slots=True)
class VisionAnswer:
    """Итоговый ответ VisionProvider на живой или исторический запрос."""

    text: str
    raw_text: str
    camera: str | None = None
    elapsed_sec: float = 0.0
    tool_calls: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Сериализует ответ для HA SupportsResponse."""
        return {
            "text": self.text,
            "camera": self.camera,
            "elapsed_sec": round(self.elapsed_sec, 2),
            "tool_calls": list(self.tool_calls),
        }


@dataclass(frozen=True, slots=True)
class EventMedia:
    """Ссылки на медиа-артефакты события Frigate (скриншот, MP4, HLS VOD)."""

    snapshot_url: str
    clip_url: str
    vod_url: str

    def to_dict(self) -> dict[str, str]:
        return {
            "snapshot_url": self.snapshot_url,
            "clip_url": self.clip_url,
            "vod_url": self.vod_url,
        }


@dataclass(frozen=True, slots=True)
class ReviewEvent:
    """Нормализованная карточка события (Review) из NVR."""

    event_id: str
    camera: str
    camera_label: str
    start_ts: float
    end_ts: float
    severity: str
    title: str
    short_summary: str
    scene: str
    threat_level: int = 0
    objects: tuple[str, ...] = ()
    media: EventMedia = field(default_factory=lambda: EventMedia("", "", ""))

    def to_dict(self, *, index: int | None = None) -> dict[str, Any]:
        """Сериализует событие для HA response и ТВ-оверлея."""
        data: dict[str, Any] = {
            "event_id": self.event_id,
            "camera": self.camera,
            "camera_label": self.camera_label,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "severity": self.severity,
            "title": self.title,
            "short_summary": self.short_summary,
            "scene": self.scene,
            "threat_level": self.threat_level,
            "objects": list(self.objects),
            "media": self.media.to_dict(),
        }
        if index is not None:
            data["index"] = index
        return data


@runtime_checkable
class VisionProvider(Protocol):
    """Абстрактный провайдер визуального анализа и истории событий камер."""

    async def describe_live(
        self,
        camera: str,
        *,
        prompt: str | None = None,
        timeout: float = 30.0,
    ) -> VisionAnswer:
        """Описывает, что прямо сейчас происходит на указанной камере."""
        ...

    def stream_live(
        self,
        camera: str,
        *,
        prompt: str | None = None,
        timeout: float = 30.0,
    ) -> AsyncIterator[VisionChunk]:
        """Потоковый SSE-вариант описания камеры (для ТВ-оверлея и локального TTS)."""
        ...

    async def ask_history(
        self,
        question: str,
        *,
        camera: str | None = None,
        timeout: float = 30.0,
    ) -> VisionAnswer:
        """Отвечает на произвольный вопрос по истории камер/событий."""
        ...

    async def list_events(
        self,
        *,
        after_ts: float,
        before_ts: float,
        camera: str | None = None,
        severity: str = "alert",
        labels: tuple[str, ...] | list[str] | None = None,
        limit: int = 10,
        timeout: float = 10.0,
    ) -> list[ReviewEvent]:
        """Возвращает список событий/сводок за указанный интервал времени."""
        ...


@runtime_checkable
class OutputChannel(Protocol):
    """Канал вывода результатов (голос колонки, экран ТВ, будущий Assist/навык)."""

    async def present_answer(
        self,
        answer: VisionAnswer,
        *,
        area_id: str | None = None,
        speaker_entity_id: str | None = None,
    ) -> None:
        """Выводит текстовый/голосовой ответ на живой запрос."""
        ...

    async def present_event_list(
        self,
        events: list[tuple[int, ReviewEvent]],
        *,
        period_label: str,
        area_id: str | None = None,
        speaker_entity_id: str | None = None,
    ) -> None:
        """Выводит пронумерованный список событий (#1..#N)."""
        ...

    async def present_event_media(
        self,
        index: int,
        event: ReviewEvent,
        *,
        mode: Literal["snapshot", "clip"],
        area_id: str | None = None,
        speaker_entity_id: str | None = None,
    ) -> None:
        """Показывает/озвучивает конкретное событие (скриншот или видеозапись)."""
        ...
