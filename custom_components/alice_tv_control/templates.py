"""Combinatorial Russian voice phrase generator for Alice TV Control.

Expands concise declarative templates (verbs × targets) into natural Russian
phrases for yandex_station_intents while enforcing the Yandex Smart Home
limit (max 50 phrases per scenario).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import product

from .const import (
    CMD_APP_KINOPOISK,
    CMD_APP_YOUTUBE,
    CMD_HELP_ALL,
    CMD_HELP_CAMERAS,
    CMD_HELP_MUSIC,
    CMD_HELP_TV,
    CMD_MUTE,
    CMD_MY_WAVE,
    CMD_NEXT_TRACK,
    CMD_PAUSE,
    CMD_PLAY,
    CMD_POWER_OFF,
    CMD_POWER_ON,
    CMD_PREVIOUS_TRACK,
    CMD_PULL_MUSIC_HERE,
    CMD_RETURN_MUSIC,
    CMD_STOP,
    CMD_TRANSFER_MUSIC,
    CMD_VOLUME_DOWN,
    CMD_VOLUME_UP,
)

# Yandex Smart Home (Quasar) hard limit: max 4 trigger phrases per scenario
# (1 primary name + up to 3 extra_phrases; more triggers TRIGGERS_LIMIT_REACHED).
MAX_YANDEX_PHRASES_PER_SCENARIO = 4
# Cap total phrases generated per command (default 8 = at most 2 Yandex scenarios per command)
# so the house stays well below Yandex's total scenario count ceiling.
MAX_YANDEX_PHRASES_PER_INTENT = 8

# Default target noun declensions:
#   locative ("где?"): "на телевизоре", "на приставке"
#   accusative ("кого/что?"): "телевизор", "приставку"
DEFAULT_DEVICE_PAIRS: tuple[tuple[str, str], ...] = (
    ("на телевизоре", "телевизор"),
    ("на приставке", "приставку"),
)

# Extra well-known aliases users can enable by name in UI
KNOWN_DEVICE_PAIR_MAP: dict[str, tuple[str, str]] = {
    "телевизор": ("на телевизоре", "телевизор"),
    "приставка": ("на приставке", "приставку"),
    "телек": ("на телеке", "телек"),
    "тв": ("на тв", "тв"),
    "проектор": ("на проекторе", "проектор"),
}


@dataclass(frozen=True, slots=True)
class CommandTemplate:
    """Declarative phrase template for a single voice command."""

    primary: str
    patterns: tuple[str, ...]
    slots: Mapping[str, tuple[str, ...]] = None  # type: ignore[assignment]
    static_extras: tuple[str, ...] = ()


COMMAND_TEMPLATES: dict[str, CommandTemplate] = {
    CMD_MY_WAVE: CommandTemplate(
        primary="Моя волна на телевизоре",
        patterns=(
            "Моя волна {loc}",
            "{verb} мою волну {loc}",
            "Включи музыку {loc}",
        ),
        slots={
            "verb": ("Включи", "Поставь", "Запусти"),
        },
        static_extras=("Моя волна в гостиной",),
    ),
    CMD_TRANSFER_MUSIC: CommandTemplate(
        primary="Перекинь музыку на телевизор",
        patterns=(
            "{verb} музыку на {acc}",
            "Перекинь на {acc}",
        ),
        slots={
            "verb": ("Перекинь", "Переключи", "Переведи"),
        },
    ),
    CMD_RETURN_MUSIC: CommandTemplate(
        primary="Верни музыку на колонку",
        patterns=(),
        static_extras=(
            "Перекинь музыку на колонку",
            "Переключи музыку на колонку",
            "Верни на колонку",
        ),
    ),
    CMD_PULL_MUSIC_HERE: CommandTemplate(
        primary="Перекинь музыку сюда",
        patterns=(),
        static_extras=(
            "Переключи музыку сюда",
            "Перенеси музыку сюда",
            "Включи это здесь",
        ),
    ),
    CMD_PAUSE: CommandTemplate(
        primary="Пауза на телевизоре",
        patterns=(
            "Пауза {loc}",
            "Поставь паузу {loc}",
            "Поставь {acc} на паузу",
            "Поставь на паузу {acc}",
        ),
    ),
    CMD_PLAY: CommandTemplate(
        primary="Продолжи на телевизоре",
        patterns=(
            "Продолжи {loc}",
            "Продолжи музыку {loc}",
            "Сними {acc} с паузы",
            "Убери паузу {loc}",
        ),
    ),
    CMD_STOP: CommandTemplate(
        primary="Стоп на телевизоре",
        patterns=(
            "Стоп {loc}",
            "Выключи музыку {loc}",
            "Останови музыку {loc}",
            "Останови {acc}",
        ),
    ),
    CMD_NEXT_TRACK: CommandTemplate(
        primary="Следующая песня на телевизоре",
        patterns=(
            "Следующая песня {loc}",
            "Следующий трек {loc}",
            "Дальше {loc}",
            "Переключи песню {loc}",
        ),
    ),
    CMD_PREVIOUS_TRACK: CommandTemplate(
        primary="Предыдущая песня на телевизоре",
        patterns=(
            "Предыдущая песня {loc}",
            "Предыдущий трек {loc}",
            "Предыдущая {loc}",
            "Верни песню {loc}",
        ),
    ),
    CMD_VOLUME_UP: CommandTemplate(
        primary="Громче на телевизоре",
        patterns=(
            "Громче {loc}",
            "Сделай громче {loc}",
            "Сделай {acc} громче",
            "Прибавь звук {loc}",
        ),
    ),
    CMD_VOLUME_DOWN: CommandTemplate(
        primary="Тише на телевизоре",
        patterns=(
            "Тише {loc}",
            "Сделай тише {loc}",
            "Сделай {acc} тише",
            "Убавь звук {loc}",
        ),
    ),
    CMD_MUTE: CommandTemplate(
        primary="Без звука на телевизоре",
        patterns=(
            "Без звука {loc}",
            "Выключи звук {loc}",
            "Убери звук {loc}",
            "Включи звук {loc}",
        ),
    ),
    CMD_APP_KINOPOISK: CommandTemplate(
        primary="Включи кинопоиск на телевизоре",
        patterns=(
            "Включи кинопоиск {loc}",
            "Открой кинопоиск {loc}",
            "Запусти кинопоиск {loc}",
            "Кинопоиск {loc}",
        ),
    ),
    CMD_APP_YOUTUBE: CommandTemplate(
        primary="Включи ютуб на телевизоре",
        patterns=(
            "Включи ютуб {loc}",
            "Открой ютуб {loc}",
            "Запусти ютуб {loc}",
            "Ютуб {loc}",
        ),
    ),
    CMD_POWER_ON: CommandTemplate(
        primary="Включи телевизор в комнате",
        patterns=("{verb} {acc}",),
        slots={"verb": ("Включи", "Запусти")},
        static_extras=("Включи телевизор в комнате",),
    ),
    CMD_POWER_OFF: CommandTemplate(
        primary="Выключи телевизор в комнате",
        patterns=("{verb} {acc}",),
        slots={"verb": ("Выключи", "Отключи")},
        static_extras=("Выключи телевизор в комнате",),
    ),
    CMD_HELP_ALL: CommandTemplate(
        primary="Какие команды есть",
        patterns=(),
        static_extras=(
            "Какие голосовые команды есть",
            "Справка по командам",
            "Напомни команды",
        ),
    ),
    CMD_HELP_MUSIC: CommandTemplate(
        primary="Какие команды управления музыкой есть",
        patterns=(),
        static_extras=(
            "Какие команды для музыки",
            "Команды музыки",
            "Как управлять музыкой",
        ),
    ),
    CMD_HELP_CAMERAS: CommandTemplate(
        primary="Какие команды управления камерами есть",
        patterns=(),
        static_extras=(
            "Какие команды для камер",
            "Команды камер",
            "Как управлять камерами",
        ),
    ),
    CMD_HELP_TV: CommandTemplate(
        primary="Какие команды управления телевизором есть",
        patterns=(),
        static_extras=(
            "Какие команды для телевизора",
            "Команды телевизора",
            "Как управлять телевизором",
        ),
    ),
}


def resolve_device_pairs(
    device_aliases: Sequence[str] | None = None,
) -> list[tuple[str, str]]:
    """Resolve user-selected device alias keys into (locative, accusative) pairs."""
    if not device_aliases:
        return list(DEFAULT_DEVICE_PAIRS)
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw in device_aliases:
        key = raw.strip().casefold()
        if not key:
            continue
        if key in KNOWN_DEVICE_PAIR_MAP:
            pair = KNOWN_DEVICE_PAIR_MAP[key]
        elif key.startswith("на "):
            pair = (key, key.removeprefix("на ").strip())
        else:
            pair = (f"на {key}", key)
        if pair not in seen:
            seen.add(pair)
            pairs.append(pair)
    return pairs or list(DEFAULT_DEVICE_PAIRS)


def _capitalize_first(text: str) -> str:
    text = " ".join(text.split())
    return text[0].upper() + text[1:] if text else text


def _expand_pattern(
    pattern: str,
    slots: Mapping[str, tuple[str, ...]] | None,
    loc: str,
    acc: str,
) -> list[str]:
    slot_map = dict(slots or {})
    used_keys = [k for k in slot_map if f"{{{k}}}" in pattern]
    if not used_keys:
        return [_capitalize_first(pattern.format(loc=loc, acc=acc))]

    results: list[str] = []
    for combo in product(*(slot_map[k] for k in used_keys)):
        ctx = {"loc": loc, "acc": acc}
        ctx.update(dict(zip(used_keys, combo)))
        results.append(_capitalize_first(pattern.format(**ctx)))
    return results


def build_intent_templates(
    device_aliases: Sequence[str] | None = None,
    custom_phrases: Mapping[str, Sequence[str]] | None = None,
    max_per_intent: int | None = None,
    *,
    allow_bare_power_intents: bool = False,
) -> dict[str, dict[str, object]]:
    """Expand all command templates into {cmd_id: {'primary': ..., 'extra': [...]}}."""
    pairs = resolve_device_pairs(device_aliases)
    effective_cap = (
        max_per_intent
        if max_per_intent is not None
        else min(16, max(MAX_YANDEX_PHRASES_PER_SCENARIO, MAX_YANDEX_PHRASES_PER_SCENARIO * len(pairs)))
    )
    extras_override = custom_phrases or {}
    built: dict[str, dict[str, object]] = {}

    for cmd_id, tpl in COMMAND_TEMPLATES.items():
        primary = tpl.primary
        primary_norm = primary.casefold().replace("ё", "е")
        seen: set[str] = {primary_norm}
        extras: list[str] = []

        def _add(phrase: str) -> None:
            clean = _capitalize_first(phrase)
            norm = clean.casefold().replace("ё", "е")
            if not clean or norm in seen:
                return
            if 1 + len(extras) >= effective_cap:
                return
            seen.add(norm)
            extras.append(clean)

        # Avoid bare "Включи телевизор" / "Выключи телевизор" colliding with built-in Alice
        # unless explicitly opted into per-room voice power takeover (`allow_bare_power_intents`).
        for loc, acc in pairs:
            for pattern in tpl.patterns:
                if (
                    not allow_bare_power_intents
                    and cmd_id in (CMD_POWER_ON, CMD_POWER_OFF)
                    and acc == "телевизор"
                ):
                    continue
                for phrase in _expand_pattern(pattern, tpl.slots, loc, acc):
                    _add(phrase)

        for static_phrase in tpl.static_extras:
            _add(static_phrase)
        for user_phrase in extras_override.get(cmd_id, ()):
            _add(str(user_phrase))

        built[cmd_id] = {"primary": primary, "extra": extras}

    return built


@dataclass(frozen=True, slots=True)
class RoomDeclension:
    """Natural Russian prepositional forms for an HA area name."""

    to_phrase: str    # e.g. "на кухню", "в гостиную"
    from_phrase: str  # e.g. "с кухни", "из гостиной"
    in_phrase: str    # e.g. "на кухне", "в гостиной"


# Common Russian smart-home room names with natural prepositions and cases
KNOWN_ROOM_DECLENSIONS: dict[str, RoomDeclension] = {
    "гостиная": RoomDeclension("в гостиную", "из гостиной", "в гостиной"),
    "гостинная": RoomDeclension("в гостиную", "из гостиной", "в гостиной"),
    "зал": RoomDeclension("в зал", "из зала", "в зале"),
    "кухня": RoomDeclension("на кухню", "с кухни", "на кухне"),
    "кабинет": RoomDeclension("в кабинет", "из кабинета", "в кабинете"),
    "спальня": RoomDeclension("в спальню", "из спальни", "в спальне"),
    "наша комната": RoomDeclension("в спальню", "из спальни", "в спальне"),
    "детская": RoomDeclension("в детскую", "из детской", "в детской"),
    "комната влада": RoomDeclension("в детскую", "из детской", "в детской"),
    "олина": RoomDeclension("в комнату оли", "из комнаты оли", "у оли"),
    "прихожая": RoomDeclension("в прихожую", "из прихожей", "в прихожей"),
    "коридор": RoomDeclension("в коридор", "из коридора", "в коридоре"),
    "ванная": RoomDeclension("в ванную", "из ванной", "в ванной"),
    "душевая": RoomDeclension("в душевую", "из душевой", "в душевой"),
    "терраса": RoomDeclension("на террасу", "с террасы", "на террасе"),
    "балкон": RoomDeclension("на балкон", "с балкона", "на балконе"),
    "гараж": RoomDeclension("в гараж", "из гаража", "в гараже"),
    "холл": RoomDeclension("в холл", "из холла", "в холле"),
    "сауна": RoomDeclension("в сауну", "из сауны", "в сауне"),
    "баня": RoomDeclension("в баню", "из бани", "в бане"),
    "улица": RoomDeclension("на улицу", "с улицы", "на улице"),
    "улицу": RoomDeclension("на улицу", "с улицы", "на улице"),
    "столб": RoomDeclension("на столб", "со столба", "на столбе"),
    "ворота": RoomDeclension("на ворота", "от ворот", "у ворот"),
    "парковка": RoomDeclension("на парковку", "с парковки", "на парковке"),
    "парковку": RoomDeclension("на парковку", "с парковки", "на парковке"),
    "кормушка": RoomDeclension("на кормушку", "с кормушки", "на кормушке"),
    "кормушку": RoomDeclension("на кормушку", "с кормушки", "на кормушке"),
    "второй этаж": RoomDeclension("на второй этаж", "со второго этажа", "на втором этаже"),
    "техпомещение": RoomDeclension("в техпомещение", "из техпомещения", "в техпомещении"),
    "котельная": RoomDeclension("в котельную", "из котельной", "в котельной"),
    "котельную": RoomDeclension("в котельную", "из котельной", "в котельной"),
    "аквариум": RoomDeclension("в аквариум", "из аквариума", "в аквариуме"),
    "вход": RoomDeclension("на вход", "со входа", "на входе"),
    "гостиную": RoomDeclension("в гостиную", "из гостиной", "в гостиной"),
    "прихожую": RoomDeclension("в прихожую", "из прихожей", "в прихожей"),
}


def decline_room_name(area_name: str) -> RoomDeclension:
    """Resolve natural Russian to/from/in phrases for an HA area name."""
    raw = " ".join(area_name.strip().split())
    low = raw.casefold().replace("ё", "е")
    if low in KNOWN_ROOM_DECLENSIONS:
        return KNOWN_ROOM_DECLENSIONS[low]

    # Simple Russian suffix heuristics for arbitrary custom room names
    if low.endswith("ая"):
        stem = low[:-2]
        return RoomDeclension(f"в {stem}ую", f"из {stem}ой", f"в {stem}ой")
    if low.endswith("яя"):
        stem = low[:-2]
        return RoomDeclension(f"в {stem}юю", f"из {stem}ей", f"в {stem}ей")
    if low.endswith("а"):
        stem = low[:-1]
        return RoomDeclension(f"в {stem}у", f"из {stem}ы", f"в {stem}е")
    if low.endswith("я"):
        stem = low[:-1]
        return RoomDeclension(f"в {stem}ю", f"из {stem}и", f"в {stem}е")
    return RoomDeclension(f"в {low}", f"из {low}", f"в {low}")


@dataclass(frozen=True, slots=True)
class RoomHandoffScenario:
    """Generated Yandex scenario (<= 4 phrases) for cross-room music handoff."""

    direction: str  # "push" (to area) or "pull" (from area)
    area_id: str
    target_kind: str  # "speaker" or "tv"
    primary: str
    extra: tuple[str, ...]


def build_room_handoff_scenarios(
    rooms: Sequence[tuple[str, str, bool]],
) -> list[RoomHandoffScenario]:
    """Generate compact (<= 4 phrases each) push/pull scenarios for selected rooms.

    Each item in `rooms` is `(area_id, area_name, has_ma_tv)`.
    """
    scenarios: list[RoomHandoffScenario] = []
    seen_primaries: set[str] = set()

    for area_id, area_name, has_ma_tv in rooms:
        decl = decline_room_name(area_name)

        # 1. Push to room's speaker / main audio: "Перекинь музыку на кухню"
        push_primary = _capitalize_first(f"Перекинь музыку {decl.to_phrase}")
        push_norm = push_primary.casefold().replace("ё", "е")
        if push_norm not in seen_primaries:
            seen_primaries.add(push_norm)
            scenarios.append(
                RoomHandoffScenario(
                    direction="push",
                    area_id=area_id,
                    target_kind="speaker",
                    primary=push_primary,
                    extra=(
                        _capitalize_first(f"Переключи музыку {decl.to_phrase}"),
                        _capitalize_first(f"Перенеси музыку {decl.to_phrase}"),
                    ),
                )
            )

        # 2. Pull from room to current speaker: "Перекинь музыку из гостиной"
        pull_primary = _capitalize_first(f"Перекинь музыку {decl.from_phrase}")
        pull_norm = pull_primary.casefold().replace("ё", "е")
        if pull_norm not in seen_primaries:
            seen_primaries.add(pull_norm)
            scenarios.append(
                RoomHandoffScenario(
                    direction="pull",
                    area_id=area_id,
                    target_kind="speaker",
                    primary=pull_primary,
                    extra=(
                        _capitalize_first(f"Переключи музыку {decl.from_phrase}"),
                        _capitalize_first(f"Перенеси музыку {decl.from_phrase}"),
                    ),
                )
            )

        # 3. Explicit push to TV (AirPlay/MA) in rooms that have one:
        #    "Перекинь музыку на телевизор в гостиной"
        if has_ma_tv:
            tv_primary = _capitalize_first(
                f"Перекинь музыку на телевизор {decl.in_phrase}"
            )
            tv_norm = tv_primary.casefold().replace("ё", "е")
            if tv_norm not in seen_primaries:
                seen_primaries.add(tv_norm)
                scenarios.append(
                    RoomHandoffScenario(
                        direction="push",
                        area_id=area_id,
                        target_kind="tv",
                        primary=tv_primary,
                        extra=(
                            _capitalize_first(
                                f"Переключи музыку на телевизор {decl.in_phrase}"
                            ),
                        ),
                    )
                )

    return scenarios
