"""Генерация и распознавание голосовых интентов Алисы для vision и событий Frigate."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import re
from typing import Any

from ..templates import decline_room_name
from .session_store import _RU_NUMERALS

_WS_RE = re.compile(r"\s+")
_PREPOSITION_PREFIX_RE = re.compile(r"^(?:в|на|у|из|с|со|от)\s+")


def _norm(text: str) -> str:
    return _WS_RE.sub(" ", (text or "").strip().casefold()).replace("ё", "е")


def _strip_prep(phrase: str) -> str:
    """Убирает ведущий русский предлог для получения чистой падежной формы."""
    return _PREPOSITION_PREFIX_RE.sub("", _norm(phrase)).strip()


@dataclass(frozen=True, slots=True)
class VisionVoiceMatch:
    """Результат распознавания голосовой команды зрения/событий."""

    service: str  # describe_camera | review_summary | show_event
    params: dict[str, Any]


def build_vision_intent_scenarios(
    camera_aliases: Sequence[tuple[str, str]] = (),
    *,
    max_numbered: int = 5,
) -> list[dict[str, Any]]:
    """Генерирует YAML-совместимые сценарии для yandex_station_intents (vision + события)."""
    scenarios: list[dict[str, Any]] = [
        {
            "id": "vision_night_summary",
            "phrases": [
                "что было ночью",
                "что происходило ночью",
                "покажи ночные события",
                "ночная сводка по камерам",
            ],
            "say": "Проверяю ночные события.",
        },
        {
            "id": "vision_last_hour",
            "phrases": [
                "что было за последний час",
                "события за последний час",
            ],
            "say": "Проверяю события за последний час.",
        },
        {
            "id": "vision_today_summary",
            "phrases": [
                "покажи события",
                "события за сегодня",
                "что было сегодня",
                "покажи события за сегодня",
            ],
            "say": "Проверяю события за сегодня.",
        },
        {
            "id": "vision_people_today",
            "phrases": [
                "найди людей на камерах",
                "кто был сегодня",
                "кто приходил сегодня",
                "покажи людей на камерах",
            ],
            "say": "Ищу людей на камерах.",
        },
        {
            "id": "vision_guests_today",
            "phrases": [
                "кто заходил в гости",
                "кто заходил сегодня",
                "кто приходил в гости",
            ],
            "say": "Проверяю кто заходил.",
        },
        {
            "id": "vision_show_current",
            "phrases": [
                "покажи это событие",
                "покажи последнее событие",
            ],
            "say": "Открываю событие.",
        },
        {
            "id": "vision_play_current",
            "phrases": [
                "включи запись",
                "включи эту запись",
                "покажи запись этого события",
            ],
            "say": "Включаю запись.",
        },
        {
            "id": "vision_next_event",
            "phrases": ["следующее событие"],
            "say": "Переключаю.",
        },
        {
            "id": "vision_prev_event",
            "phrases": ["предыдущее событие"],
            "say": "Переключаю.",
        },
    ]

    for idx in range(1, max(1, min(max_numbered, 10)) + 1):
        scenarios.append(
            {
                "id": f"vision_play_{idx}",
                "phrases": [
                    f"включи запись {idx}",
                    f"покажи запись {idx}",
                    f"покажи событие {idx}",
                ],
                "say": f"Включаю событие {idx}.",
            }
        )

    for cam_id, alias in camera_aliases:
        clean_alias = _norm(alias)
        if not clean_alias:
            continue
        decl = decline_room_name(clean_alias)
        in_phrase = _norm(decl.in_phrase)
        acc_noun = _strip_prep(decl.to_phrase) or clean_alias
        scenarios.append(
            {
                "id": f"vision_describe_{cam_id}",
                "phrases": [
                    f"что происходит {in_phrase}",
                    f"что сейчас {in_phrase}",
                    f"расскажи про {acc_noun}",
                    f"опиши камеру {acc_noun}",
                ],
                "say": "Смотрю камеру.",
            }
        )
        scenarios.append(
            {
                "id": f"vision_people_{cam_id}",
                "phrases": [
                    f"найди людей {in_phrase}",
                    f"кто был {in_phrase}",
                    f"люди {in_phrase}",
                    f"покажи людей {in_phrase}",
                ],
                "say": "Ищу людей на камере.",
            }
        )

    return scenarios


def match_vision_voice_command(
    text: str,
    camera_aliases: Sequence[tuple[str, str]] = (),
) -> VisionVoiceMatch | None:
    """Распознаёт голосовую фразу и возвращает целевой сервис и параметры."""
    q = _norm(text)
    if not q:
        return None

    # 1. Ночные и часовые сводки
    if any(
        p in q
        for p in (
            "что было ночью",
            "что происходило ночью",
            "ночные события",
            "ночная сводка",
        )
    ):
        return VisionVoiceMatch("review_summary", {"period": "night", "show_on_tv": True})

    if "последний час" in q and any(w in q for w in ("что было", "событ", "происход")):
        return VisionVoiceMatch("review_summary", {"period": "last_hour", "show_on_tv": True})

    if (
        ("за сегодня" in q and any(w in q for w in ("что было", "событ", "сводк")))
        or any(p in q for p in ("покажи события", "что было сегодня", "события сегодня"))
    ):
        return VisionVoiceMatch("review_summary", {"period": "today", "show_on_tv": True})

    # 1.5. Поиск людей по всем камерам или по конкретной камере
    if any(
        w in q
        for w in (
            "найди людей",
            "покажи людей",
            "люди на камер",
            "людей на камер",
            "кто приходил",
            "кто заходил",
            "кто был",
            "люди в ",
            "люди на ",
        )
    ):
        period = "today"
        if "ночью" in q or "ночн" in q:
            period = "night"
        elif "последний час" in q:
            period = "last_hour"

        matched_cam = _match_camera_alias(q, camera_aliases)
        params: dict[str, Any] = {
            "period": period,
            "severity": "all",
            "labels": ["person"],
            "show_on_tv": True,
        }
        if matched_cam is not None:
            params["camera"] = matched_cam
        return VisionVoiceMatch("review_summary", params)

    # 2. Навигация по событиям
    if q in ("следующее событие", "следующая запись"):
        return VisionVoiceMatch("show_event", {"ref": "next", "mode": "snapshot"})
    if q in ("предыдущее событие", "предыдущая запись"):
        return VisionVoiceMatch("show_event", {"ref": "prev", "mode": "snapshot"})

    # 3. Включение записи или показ скрина события (с номером или текущего)
    if any(w in q for w in ("включи запись", "покажи запись", "запусти запись")):
        ref = _extract_event_ref(q) or "last"
        return VisionVoiceMatch("show_event", {"ref": ref, "mode": "clip"})

    if any(w in q for w in ("покажи событие", "покажи это событие", "покажи последнее событие")):
        ref = _extract_event_ref(q) or "last"
        return VisionVoiceMatch("show_event", {"ref": ref, "mode": "snapshot"})

    # 4. Живое описание конкретной камеры
    if any(
        w in q
        for w in (
            "что происходит",
            "что сейчас",
            "опиши камер",
            "расскажи про",
            "расскажи что",
        )
    ):
        matched_cam = _match_camera_alias(q, camera_aliases)
        if matched_cam is not None:
            return VisionVoiceMatch("describe_camera", {"camera": matched_cam})
        return None

    return None


def _match_camera_alias(
    norm_text: str,
    camera_aliases: Sequence[tuple[str, str]],
) -> str | None:
    """Находит ID камеры по её русскому алиасу и падежным формам."""
    for cam_id, alias in camera_aliases:
        a = _norm(alias)
        if not a:
            continue
        decl = decline_room_name(a)
        variants = {
            a,
            _norm(decl.in_phrase),
            _strip_prep(decl.in_phrase),
            _strip_prep(decl.to_phrase),
        }
        if any(v and v in norm_text for v in variants):
            return cam_id
    return None


def _extract_event_ref(norm_text: str) -> int | None:
    """Извлекает номер события (1..10) из цифры или русского числительного."""
    m = re.search(r"\b(\d{1,2})\b", norm_text)
    if m:
        val = int(m.group(1))
        if 1 <= val <= 10:
            return val
    for word in norm_text.split():
        if word in _RU_NUMERALS:
            return _RU_NUMERALS[word]
    return None
