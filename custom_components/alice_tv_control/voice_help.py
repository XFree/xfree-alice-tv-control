"""Dynamic voice command help catalog generated from active intents and cameras."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import yaml

from .cameras import CameraIntentScenario, CameraRecord, build_camera_intent_scenarios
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
    CAM_ACT_SELECT_CAMERA,
    CAM_ACT_SHOW_GRID,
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
    DEFAULT_DEVICE_ALIASES,
    DEFAULT_ENABLED_COMMANDS,
    MARKER_BEGIN,
    MARKER_END,
)
from .templates import build_intent_templates, build_room_handoff_scenarios

HELP_CAT_ALL = "all"
HELP_CAT_MUSIC = "music"
HELP_CAT_TV = "tv"
HELP_CAT_CAMERAS = "cameras"
HELP_CAT_HOME = "home"

VALID_HELP_CATEGORIES: tuple[str, ...] = (
    HELP_CAT_ALL,
    HELP_CAT_MUSIC,
    HELP_CAT_TV,
    HELP_CAT_CAMERAS,
    HELP_CAT_HOME,
)

HELP_COMMAND_CATEGORY: dict[str, str] = {
    CMD_HELP_ALL: HELP_CAT_ALL,
    CMD_HELP_MUSIC: HELP_CAT_MUSIC,
    CMD_HELP_CAMERAS: HELP_CAT_CAMERAS,
    CMD_HELP_TV: HELP_CAT_TV,
}

_MUSIC_CMD_ORDER: tuple[tuple[str, str], ...] = (
    (CMD_MY_WAVE, "Моя волна"),
    (CMD_TRANSFER_MUSIC, "Перенести на ТВ"),
    (CMD_RETURN_MUSIC, "Вернуть на колонку"),
    (CMD_PULL_MUSIC_HERE, "Перенести сюда"),
    (CMD_NEXT_TRACK, "Следующая песня"),
    (CMD_PREVIOUS_TRACK, "Предыдущая песня"),
    (CMD_PAUSE, "Пауза"),
    (CMD_PLAY, "Продолжить"),
    (CMD_STOP, "Стоп"),
)

_TV_CMD_ORDER: tuple[tuple[str, str], ...] = (
    (CMD_APP_KINOPOISK, "Кинопоиск"),
    (CMD_APP_YOUTUBE, "Ютуб"),
    (CMD_VOLUME_UP, "Громче"),
    (CMD_VOLUME_DOWN, "Тише"),
    (CMD_MUTE, "Без звука"),
    (CMD_POWER_ON, "Включить ТВ"),
    (CMD_POWER_OFF, "Выключить ТВ"),
    (CMD_PAUSE, "Пауза на ТВ"),
    (CMD_PLAY, "Продолжить на ТВ"),
    (CMD_STOP, "Стоп на ТВ"),
)


@dataclass(frozen=True, slots=True)
class VoiceHelpItem:
    """Single command group entry inside a help category."""

    label: str
    phrases: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"label": self.label, "phrases": list(self.phrases)}


@dataclass(frozen=True, slots=True)
class VoiceHelpCategory:
    """Category of active voice commands with TTS and Markdown summaries."""

    category_id: str
    title: str
    items: tuple[VoiceHelpItem, ...]
    spoken_text: str
    short_spoken_text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.category_id,
            "title": self.title,
            "spoken_text": self.spoken_text,
            "short_spoken_text": self.short_spoken_text,
            "items": [item.to_dict() for item in self.items],
        }


@dataclass(frozen=True, slots=True)
class VoiceHelpCatalog:
    """Complete generated voice command reference for speakers, HA UI, and TV UI."""

    categories: tuple[VoiceHelpCategory, ...]
    all_spoken_text: str
    all_short_spoken_text: str

    def get_category(self, category_id: str) -> VoiceHelpCategory | None:
        for cat in self.categories:
            if cat.category_id == category_id:
                return cat
        return None

    def spoken_for(self, category_id: str, *, short: bool = False) -> str:
        if category_id == HELP_CAT_ALL:
            return self.all_short_spoken_text if short else self.all_spoken_text
        cat = self.get_category(category_id)
        if cat:
            return cat.short_spoken_text if short else cat.spoken_text
        return self.all_short_spoken_text if short else self.all_spoken_text

    def to_markdown(self, category_id: str = HELP_CAT_ALL) -> str:
        selected = (
            self.categories
            if category_id == HELP_CAT_ALL
            else tuple(c for c in self.categories if c.category_id == category_id)
        )
        blocks: list[str] = []
        for cat in selected:
            lines = [f"### {cat.title}"]
            if not cat.items:
                lines.append(f"- {cat.spoken_text}")
            else:
                for item in cat.items:
                    joined = " · ".join(f"«{p}»" for p in item.phrases)
                    lines.append(f"- **{item.label}**: {joined}" if joined else f"- **{item.label}**")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def to_dict(self, category_id: str = HELP_CAT_ALL) -> dict[str, Any]:
        selected = (
            self.categories
            if category_id == HELP_CAT_ALL
            else tuple(c for c in self.categories if c.category_id == category_id)
        )
        return {
            "category": category_id,
            "spoken_text": self.spoken_for(category_id, short=False),
            "short_spoken_text": self.spoken_for(category_id, short=True),
            "markdown": self.to_markdown(category_id),
            "categories": [c.to_dict() for c in selected],
        }


def _fit_short_tts(parts: Sequence[str], *, prefix: str = "", limit: int = 78) -> str:
    """Assemble comma-separated phrases strictly within `limit` chars without cutting words."""
    clean = [str(p).strip() for p in parts if str(p).strip()]
    if not clean:
        return prefix[:limit].strip()
    cur = prefix.strip()
    for part in clean:
        sep = ": " if (cur and cur == prefix.strip() and not cur.endswith((":", ".", "!"))) else ", "
        candidate = f"{cur}{sep}{part}" if cur else part
        if len(candidate) <= limit:
            cur = candidate
        elif not cur:
            cur = part[:limit].rsplit(" ", 1)[0] or part[:limit]
            break
    return cur.rstrip(" ,;:-")


def extract_external_yandex_intents(yaml_text: str) -> list[tuple[str, tuple[str, ...]]]:
    """Parse non-alice_tv_control intents from yandex_intents.yaml safely."""
    if not yaml_text or not yaml_text.strip():
        return []
    cleaned = yaml_text
    b_idx = cleaned.find(MARKER_BEGIN)
    e_idx = cleaned.find(MARKER_END)
    if b_idx != -1 and e_idx != -1 and e_idx >= b_idx:
        end_line = cleaned.find("\n", e_idx)
        end_pos = len(cleaned) if end_line == -1 else end_line + 1
        cleaned = cleaned[:b_idx] + cleaned[end_pos:]
    try:
        parsed = yaml.safe_load(cleaned) or {}
    except yaml.YAMLError:
        return []
    intents = (parsed.get("yandex_station_intents") or {}).get("intents")
    if not isinstance(intents, dict):
        return []
    out: list[tuple[str, tuple[str, ...]]] = []
    for name, body in intents.items():
        primary = str(name).strip()
        if not primary:
            continue
        extras: tuple[str, ...] = ()
        if isinstance(body, dict) and isinstance(body.get("extra_phrases"), list):
            extras = tuple(str(x).strip() for x in body["extra_phrases"] if str(x).strip())
        out.append((primary, extras))
    return out


def _phrases_for_template(spec: dict[str, object] | None, *, max_items: int = 3) -> tuple[str, ...]:
    if not spec:
        return ()
    primary = str(spec.get("primary") or "").strip()
    extras = [str(x).strip() for x in (spec.get("extra") or []) if str(x).strip()]
    items = [primary, *extras] if primary else extras
    return tuple(items[:max_items])


def _build_music_category(
    active: set[str],
    templates: dict[str, dict[str, object]],
    handoff_rooms: Sequence[tuple[str, str, bool]],
) -> VoiceHelpCategory:
    items: list[VoiceHelpItem] = []
    spoken_snippets: list[str] = []
    short_parts: list[str] = []

    for cmd_id, label in _MUSIC_CMD_ORDER:
        if cmd_id not in active:
            continue
        phrases = _phrases_for_template(templates.get(cmd_id), max_items=3)
        if not phrases:
            continue
        items.append(VoiceHelpItem(label=label, phrases=phrases))
        spoken_snippets.append(phrases[0])
        short_parts.append(label)

    if handoff_rooms:
        scenarios = build_room_handoff_scenarios(handoff_rooms)
        push_examples = [s.primary for s in scenarios if s.direction == "push" and s.target_kind == "speaker"]
        pull_examples = [s.primary for s in scenarios if s.direction == "pull"]
        tv_examples = [s.primary for s in scenarios if s.direction == "push" and s.target_kind == "tv"]
        room_phrases = tuple((push_examples[:2] + pull_examples[:1] + tv_examples[:1])[:4])
        if room_phrases:
            items.append(VoiceHelpItem(label="По комнатам", phrases=room_phrases))
            spoken_snippets.append(push_examples[0] if push_examples else room_phrases[0])

    if not items:
        return VoiceHelpCategory(
            category_id=HELP_CAT_MUSIC,
            title="Музыка и перенос",
            items=(),
            spoken_text="Музыкальные голосовые команды сейчас выключены в настройках.",
            short_spoken_text="Команды музыки сейчас выключены.",
        )

    spoken = "Команды музыки: " + ", ".join(spoken_snippets[:6]) + "."
    if len(spoken_snippets) > 6:
        spoken += " Также: " + ", ".join(spoken_snippets[6:]) + "."
    short = _fit_short_tts(short_parts or [i.label for i in items], prefix="Музыка")
    return VoiceHelpCategory(
        category_id=HELP_CAT_MUSIC,
        title="Музыка и перенос",
        items=tuple(items),
        spoken_text=spoken,
        short_spoken_text=short,
    )


def _build_tv_category(
    active: set[str],
    templates: dict[str, dict[str, object]],
) -> VoiceHelpCategory:
    items: list[VoiceHelpItem] = []
    spoken_snippets: list[str] = []
    short_parts: list[str] = []

    for cmd_id, label in _TV_CMD_ORDER:
        if cmd_id not in active:
            continue
        phrases = _phrases_for_template(templates.get(cmd_id), max_items=3)
        if not phrases:
            continue
        items.append(VoiceHelpItem(label=label, phrases=phrases))
        spoken_snippets.append(phrases[0])
        short_parts.append(label)

    if CMD_HELP_ALL in active:
        help_phrases = _phrases_for_template(templates.get(CMD_HELP_ALL), max_items=2)
        if help_phrases:
            items.append(VoiceHelpItem(label="Голосовая справка", phrases=help_phrases))

    if not items:
        return VoiceHelpCategory(
            category_id=HELP_CAT_TV,
            title="Телевизор и приложения",
            items=(),
            spoken_text="Команды управления телевизором сейчас выключены в настройках.",
            short_spoken_text="Команды телевизора сейчас выключены.",
        )

    spoken = "Команды телевизора: " + ", ".join(spoken_snippets[:6]) + "."
    if len(spoken_snippets) > 6:
        spoken += " Ещё: " + ", ".join(spoken_snippets[6:]) + "."
    short = _fit_short_tts(short_parts or [i.label for i in items], prefix="ТВ")
    return VoiceHelpCategory(
        category_id=HELP_CAT_TV,
        title="Телевизор и приложения",
        items=tuple(items),
        spoken_text=spoken,
        short_spoken_text=short,
    )


def _build_cameras_category(
    *,
    cameras_enabled: bool,
    cameras: Sequence[CameraRecord],
    camera_scenarios: Sequence[CameraIntentScenario],
) -> VoiceHelpCategory:
    if not cameras_enabled:
        return VoiceHelpCategory(
            category_id=HELP_CAT_CAMERAS,
            title="Камеры и PTZ",
            items=(),
            spoken_text="Управление камерами сейчас выключено в настройках интеграции.",
            short_spoken_text="Модуль камер сейчас выключен.",
        )

    scenarios = list(camera_scenarios) or build_camera_intent_scenarios(cameras)
    by_action: dict[str, list[CameraIntentScenario]] = {}
    for sc in scenarios:
        by_action.setdefault(sc.command.action, []).append(sc)

    items: list[VoiceHelpItem] = []
    if CAM_ACT_SHOW_GRID in by_action or CAM_ACT_CLOSE in by_action:
        grid_phrases: list[str] = []
        for act in (CAM_ACT_SHOW_GRID, CAM_ACT_CLOSE, CAM_ACT_NEXT, CAM_ACT_PREV):
            if act in by_action:
                grid_phrases.append(by_action[act][0].primary)
        items.append(VoiceHelpItem(label="Сетка и переключение", phrases=tuple(grid_phrases)))

    cam_names = [c.name for c in cameras if c.enabled]
    cam_triggers = [sc.primary for sc in by_action.get(CAM_ACT_SELECT_CAMERA, [])]
    if cam_triggers:
        items.append(VoiceHelpItem(label="Выбор камеры", phrases=tuple(cam_triggers)))
    elif cam_names:
        items.append(VoiceHelpItem(label="Доступные камеры", phrases=tuple(f"Покажи {n.lower()}" for n in cam_names)))

    has_ptz = any(c.enabled and c.ptz.is_ptz for c in cameras)
    if has_ptz:
        ptz_phrases: list[str] = []
        for act in (CAM_ACT_PTZ_MOVE, CAM_ACT_PTZ_ZOOM, CAM_ACT_PTZ_HOME, CAM_ACT_PTZ_TRACK_ON, CAM_ACT_PTZ_LIST_PRESETS):
            for sc in by_action.get(act, [])[:2]:
                ptz_phrases.append(sc.primary)
        preset_sc = by_action.get(CAM_ACT_PTZ_PRESET, [])
        if preset_sc:
            ptz_phrases.append(preset_sc[0].primary)
            if len(preset_sc) > 4:
                ptz_phrases.append(preset_sc[-1].primary)
        if ptz_phrases:
            items.append(VoiceHelpItem(label="Поворот PTZ и пресеты", phrases=tuple(ptz_phrases[:8])))

    help_phrases = [sc.primary for sc in by_action.get(CAM_ACT_HELP, [])]
    if help_phrases:
        items.append(VoiceHelpItem(label="Голосовая справка по камерам", phrases=tuple(help_phrases)))

    cam_list_str = ", ".join(cam_names[:5]) + (" и другие" if len(cam_names) > 5 else "")
    ptz_hint = "; на поворотных — Камеру влево, вправо, вверх, вниз, Приблизь, Камеру домой, Слежение и Пресет 1–4" if has_ptz else ""
    cams_part = f". Камеры: {cam_list_str}" if cam_list_str else ""
    spoken = f"Команды камер: Покажи камеры, Закрой камеры, Следующая камера{cams_part}{ptz_hint}."
    short = _fit_short_tts(
        ["Покажи камеры", "Следующая камера", *(cam_names[:3]), *(["Камеру влево/домой"] if has_ptz else [])],
        prefix="Камеры",
    )
    return VoiceHelpCategory(
        category_id=HELP_CAT_CAMERAS,
        title="Камеры и PTZ",
        items=tuple(items),
        spoken_text=spoken,
        short_spoken_text=short,
    )


def _build_home_category(
    external_intents: Sequence[tuple[str, tuple[str, ...]]],
) -> VoiceHelpCategory | None:
    if not external_intents:
        return None
    items = tuple(
        VoiceHelpItem(label=primary, phrases=tuple([primary, *extras[:2]]))
        for primary, extras in external_intents
    )
    names = [primary for primary, _ in external_intents]
    spoken = "Режимы дома: " + ", ".join(names[:6]) + "."
    short = _fit_short_tts(names, prefix="Режимы")
    return VoiceHelpCategory(
        category_id=HELP_CAT_HOME,
        title="Режимы дома (yandex_intents.yaml)",
        items=items,
        spoken_text=spoken,
        short_spoken_text=short,
    )


def build_voice_help_catalog(
    *,
    enabled_commands: Sequence[str] | None = None,
    device_aliases: Sequence[str] | None = None,
    allow_bare_power_intents: bool = False,
    handoff_rooms: Sequence[tuple[str, str, bool]] = (),
    cameras_enabled: bool = False,
    cameras: Sequence[CameraRecord] = (),
    camera_scenarios: Sequence[CameraIntentScenario] = (),
    external_intents: Sequence[tuple[str, tuple[str, ...]]] = (),
) -> VoiceHelpCatalog:
    """Build dynamic help catalog across Music, TV, Cameras/PTZ, and external intents."""
    active = set(enabled_commands if enabled_commands is not None else DEFAULT_ENABLED_COMMANDS)
    templates = build_intent_templates(
        device_aliases or DEFAULT_DEVICE_ALIASES,
        allow_bare_power_intents=allow_bare_power_intents,
    )

    cats: list[VoiceHelpCategory] = [
        _build_music_category(active, templates, handoff_rooms),
        _build_tv_category(active, templates),
        _build_cameras_category(
            cameras_enabled=cameras_enabled,
            cameras=cameras,
            camera_scenarios=camera_scenarios,
        ),
    ]
    home_cat = _build_home_category(external_intents)
    if home_cat:
        cats.append(home_cat)

    summary_parts: list[str] = []
    short_cats: list[str] = []
    if cats[0].items:
        summary_parts.append("музыка — Моя волна, Перекинь музыку, Пауза, Громче")
        short_cats.append("музыка")
    if cats[1].items:
        summary_parts.append("телевизор — Кинопоиск, Ютуб, громкость")
        short_cats.append("ТВ")
    if cameras_enabled and cats[2].items:
        summary_parts.append("камеры — Покажи камеры, поворот и пресеты")
        short_cats.append("камеры")
    if home_cat and home_cat.items:
        home_sample = ", ".join(i.label for i in home_cat.items[:3])
        summary_parts.append(f"дом — {home_sample}")
        short_cats.append("режимы дома")

    if summary_parts:
        all_spoken = (
            "Доступны команды: "
            + "; ".join(summary_parts)
            + ". Для деталей спроси: команды музыки, команды телевизора или команды камер."
        )
    else:
        all_spoken = "Сейчас голосовые команды отключены в настройках."
    all_short = _fit_short_tts(short_cats or ["нет команд"], prefix="Команды")

    return VoiceHelpCatalog(
        categories=tuple(cats),
        all_spoken_text=all_spoken,
        all_short_spoken_text=all_short,
    )
