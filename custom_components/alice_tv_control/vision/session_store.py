"""Контекстная память списка событий на комнату (нумерация #1..#N и TTL)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import time

from .interfaces import ReviewEvent

DEFAULT_SESSION_TTL_SEC = 1800.0  # 30 минут
DEFAULT_MAX_SESSION_ITEMS = 10

# Русские числительные для удобного голосового резолвинга («включи запись два / вторую»)
_RU_NUMERALS: dict[str, int] = {
    "один": 1,
    "одна": 1,
    "первое": 1,
    "первую": 1,
    "первый": 1,
    "два": 2,
    "две": 2,
    "второе": 2,
    "вторую": 2,
    "второй": 2,
    "три": 3,
    "третье": 3,
    "третью": 3,
    "третий": 3,
    "четыре": 4,
    "четвертое": 4,
    "четвертую": 4,
    "четвертый": 4,
    "пять": 5,
    "пятое": 5,
    "пятую": 5,
    "пятый": 5,
    "шесть": 6,
    "шестое": 6,
    "шестую": 6,
    "шестой": 6,
    "семь": 7,
    "седьмое": 7,
    "седьмую": 7,
    "седьмой": 7,
    "восемь": 8,
    "восьмое": 8,
    "восьмую": 8,
    "восьмой": 8,
    "девять": 9,
    "девятое": 9,
    "девятую": 9,
    "девятый": 9,
    "десять": 10,
    "десятое": 10,
    "десятую": 10,
    "десятый": 10,
}


@dataclass
class RoomEventSession:
    """Активный список пронумерованных событий для конкретной комнаты."""

    updated_at: float
    period_label: str
    items: dict[int, ReviewEvent]
    active_index: int | None = None


class EventSessionStore:
    """In-memory хранилище последних списков событий с нумерацией #1..#N и TTL."""

    def __init__(
        self,
        *,
        ttl_sec: float = DEFAULT_SESSION_TTL_SEC,
        max_items: int = DEFAULT_MAX_SESSION_ITEMS,
        clock: callable | None = None,
    ) -> None:
        self._ttl_sec = ttl_sec
        self._max_items = max(1, max_items)
        self._clock = clock or time.monotonic
        self._sessions: dict[str, RoomEventSession] = {}

    @staticmethod
    def _key(area_id: str | None) -> str:
        return (area_id or "default").strip() or "default"

    def save(
        self,
        area_id: str | None,
        events: list[ReviewEvent],
        *,
        period_label: str = "за период",
    ) -> list[tuple[int, ReviewEvent]]:
        """Сохраняет список событий под короткими номерами #1..#N и возвращает пары."""
        trimmed = events[: self._max_items]
        numbered = {idx: ev for idx, ev in enumerate(trimmed, start=1)}
        self._sessions[self._key(area_id)] = RoomEventSession(
            updated_at=float(self._clock()),
            period_label=period_label,
            items=numbered,
            active_index=1 if numbered else None,
        )
        return list(numbered.items())

    def get_session(self, area_id: str | None) -> RoomEventSession | None:
        """Возвращает активную сессию комнаты (или None, если протухла по TTL)."""
        key = self._key(area_id)
        session = self._sessions.get(key)
        if session is None and key != "default":
            session = self._sessions.get("default")
        if session is None:
            return None
        if float(self._clock()) - session.updated_at > self._ttl_sec:
            self._sessions.pop(key, None)
            return None
        return session

    def resolve(
        self,
        area_id: str | None,
        ref: int | str | None = None,
    ) -> tuple[int, ReviewEvent] | None:
        """Резолвит ссылку ('last', 'next', 'prev', 1..10, 'второе', event_id) в событие."""
        session = self.get_session(area_id)
        if session is None or not session.items:
            return None

        # 1. Пустая ссылка или 'last' / 'current' / 'это'
        if ref is None:
            idx = session.active_index or 1
            ev = session.items.get(idx)
            return (idx, ev) if ev else None

        if isinstance(ref, int):
            ev = session.items.get(ref)
            if ev is not None:
                session.active_index = ref
                return (ref, ev)
            return None

        norm = str(ref).strip().casefold().replace("ё", "е")
        if not norm or norm in ("last", "current", "это", "этот", "эту", "текущее"):
            idx = session.active_index or 1
            ev = session.items.get(idx)
            return (idx, ev) if ev else None

        if norm in ("next", "следующее", "дальше"):
            cur = session.active_index or 0
            nxt = cur + 1 if (cur + 1) in session.items else 1
            session.active_index = nxt
            return (nxt, session.items[nxt])

        if norm in ("prev", "previous", "предыдущее", "назад"):
            cur = session.active_index or 1
            prv = cur - 1 if (cur - 1) in session.items else max(session.items)
            session.active_index = prv
            return (prv, session.items[prv])

        # 2. Цифра строкой ('2', '#2') или русское числительное ('второе')
        stripped = norm.lstrip("#№ ")
        if stripped.isdigit():
            idx = int(stripped)
            ev = session.items.get(idx)
            if ev is not None:
                session.active_index = idx
                return (idx, ev)
            return None

        if stripped in _RU_NUMERALS:
            idx = _RU_NUMERALS[stripped]
            ev = session.items.get(idx)
            if ev is not None:
                session.active_index = idx
                return (idx, ev)
            return None

        # 3. Прямое совпадение по event_id Frigate
        for idx, ev in session.items.items():
            if ev.event_id.casefold() == norm:
                session.active_index = idx
                return (idx, ev)
        return None

    def update_event(self, area_id: str | None, index: int, event: ReviewEvent) -> bool:
        """Обновляет объект события (например, после on-demand AI-описания) в активной сессии."""
        session = self.get_session(area_id)
        if session is None or index not in session.items:
            return False
        session.items[index] = event
        return True


def resolve_time_window(
    period: str,
    *,
    now: datetime | None = None,
    after_ts: float | None = None,
    before_ts: float | None = None,
) -> tuple[float, float, str]:
    """Вычисляет интервал (after_ts, before_ts, русская подпись) для пресета периода."""
    current = now or datetime.now().astimezone()
    norm = (period or "night").strip().casefold()

    if norm == "custom" and after_ts is not None:
        end = float(before_ts) if before_ts is not None else current.timestamp()
        return (float(after_ts), end, "за выбранный период")

    if norm == "last_hour":
        start = current - timedelta(hours=1)
        return (start.timestamp(), current.timestamp(), "за последний час")

    if norm == "today":
        start = current.replace(hour=0, minute=0, second=0, microsecond=0)
        return (start.timestamp(), current.timestamp(), "за сегодня")

    # Пресет 'night':
    # Если сейчас >= 22:00 — с сегодняшних 22:00 до сейчас;
    # Если сейчас < 22:00 — со вчерашних 22:00 до сейчас (или до 09:00, если уже день).
    if current.hour >= 22:
        start = current.replace(hour=22, minute=0, second=0, microsecond=0)
        end = current
    else:
        yesterday = current - timedelta(days=1)
        start = yesterday.replace(hour=22, minute=0, second=0, microsecond=0)
        morning_cutoff = current.replace(hour=9, minute=0, second=0, microsecond=0)
        end = min(current, morning_cutoff) if current.hour >= 9 else current
    return (start.timestamp(), end.timestamp(), "за ночь")
