"""Intent matching, per-room routing, and yandex_intents.yaml generation."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .adapters import TargetTV
from .const import (
    DEFAULT_DEVICE_ALIASES,
    DEFAULT_ENABLED_COMMANDS,
    HELP_COMMANDS,
    MARKER_BEGIN,
    MARKER_END,
)
from .templates import (
    MAX_YANDEX_PHRASES_PER_SCENARIO,
    build_intent_templates,
    build_room_handoff_scenarios,
)

_WHITESPACE_RE = re.compile(r"\s+")


def resolve_enabled_commands(
    configured: Sequence[str] | None,
    *,
    voice_help_enabled: bool = True,
) -> list[str]:
    """Return effective enabled command IDs, auto-enabling voice help unless opted out."""
    base = list(configured if configured is not None else DEFAULT_ENABLED_COMMANDS)
    if not voice_help_enabled:
        return [c for c in base if c not in HELP_COMMANDS]
    for h_cmd in HELP_COMMANDS:
        if h_cmd not in base:
            base.append(h_cmd)
    return base


def normalize_phrase(text: str) -> str:
    """Normalize a Russian voice phrase for resilient matching."""
    cleaned = _WHITESPACE_RE.sub(" ", text.strip().casefold())
    return cleaned.replace("ё", "е")


def match_command(
    text: str,
    enabled_commands: Sequence[str] | None = None,
    templates: Mapping[str, Mapping[str, object]] | None = None,
    device_aliases: Sequence[str] | None = None,
    *,
    allow_bare_power_intents: bool = False,
) -> str | None:
    """Resolve an incoming yandex_intent text to a command ID."""
    needle = normalize_phrase(text)
    if not needle:
        return None

    active = set(enabled_commands if enabled_commands is not None else DEFAULT_ENABLED_COMMANDS)
    source = (
        templates
        if templates is not None
        else build_intent_templates(
            device_aliases or DEFAULT_DEVICE_ALIASES,
            allow_bare_power_intents=allow_bare_power_intents,
        )
    )

    for cmd_id, spec in source.items():
        if cmd_id not in active:
            continue
        primary = str(spec.get("primary", ""))
        if primary and normalize_phrase(primary) == needle:
            return cmd_id
        extras = spec.get("extra") or []
        if isinstance(extras, (list, tuple)):
            for phrase in extras:
                if normalize_phrase(str(phrase)) == needle:
                    return cmd_id
    return None


@dataclass(frozen=True, slots=True)
class RoomHandoffMatch:
    """Resolved cross-room handoff intent from yandex_intent text."""

    direction: str  # "push" or "pull"
    area_id: str
    target_kind: str  # "speaker" or "tv"


def match_room_handoff(
    text: str,
    handoff_rooms: Sequence[tuple[str, str, bool]],
) -> RoomHandoffMatch | None:
    """Match an incoming yandex_intent phrase against dynamic cross-room handoff scenarios."""
    needle = normalize_phrase(text)
    if not needle or not handoff_rooms:
        return None
    for scenario in build_room_handoff_scenarios(handoff_rooms):
        if normalize_phrase(scenario.primary) == needle:
            return RoomHandoffMatch(
                direction=scenario.direction,
                area_id=scenario.area_id,
                target_kind=scenario.target_kind,
            )
        for extra in scenario.extra:
            if normalize_phrase(extra) == needle:
                return RoomHandoffMatch(
                    direction=scenario.direction,
                    area_id=scenario.area_id,
                    target_kind=scenario.target_kind,
                )
    return None


def resolve_target_tv(
    *,
    speaker_entity_id: str | None,
    speaker_area_id: str | None,
    discovered_by_area: Mapping[str, TargetTV],
    manual_bindings: Mapping[str, TargetTV] | None = None,
    auto_bind_by_area: bool = True,
    fallback_area_id: str | None = None,
) -> TargetTV | None:
    """Resolve which TV should handle a command from the given speaker.

    Precedence:
      1. Explicit manual binding for speaker_entity_id
      2. Explicit manual binding for speaker_area_id
      3. Auto-discovered TV in speaker_area_id (if auto_bind_by_area is enabled)
      4. Optional fallback_area_id (None by default -> strict same-room behavior)
    """
    manual = manual_bindings or {}
    if speaker_entity_id and speaker_entity_id in manual:
        return manual[speaker_entity_id]
    if speaker_area_id and speaker_area_id in manual:
        return manual[speaker_area_id]
    if auto_bind_by_area and speaker_area_id and speaker_area_id in discovered_by_area:
        return discovered_by_area[speaker_area_id]
    if fallback_area_id and fallback_area_id in discovered_by_area:
        return discovered_by_area[fallback_area_id]
    return None


def render_yandex_intents_block(
    enabled_commands: Sequence[str] | None = None,
    templates: Mapping[str, Mapping[str, object]] | None = None,
    device_aliases: Sequence[str] | None = None,
    max_phrases_per_scenario: int = MAX_YANDEX_PHRASES_PER_SCENARIO,
    handoff_rooms: Sequence[tuple[str, str, bool]] | None = None,
    extra_scenarios: Sequence[tuple[str, Sequence[str]]] | None = None,
    *,
    allow_bare_power_intents: bool = False,
) -> str:
    """Render an indented YAML fragment for yandex_station_intents.intents.

    Automatically splits commands with >4 phrases into multiple Yandex scenarios
    (1 primary + up to 3 extra_phrases each) to satisfy Yandex Smart Home's
    TRIGGERS_LIMIT_REACHED constraint.
    """
    active = list(enabled_commands if enabled_commands is not None else DEFAULT_ENABLED_COMMANDS)
    source = (
        templates
        if templates is not None
        else build_intent_templates(
            device_aliases or DEFAULT_DEVICE_ALIASES,
            allow_bare_power_intents=allow_bare_power_intents,
        )
    )
    chunk_size = max(1, int(max_phrases_per_scenario))
    valid_phrase_re = re.compile(r"^[а-яА-ЯёЁa-zA-Z0-9 ]+$")

    def _validate_phrase(raw: object) -> str:
        """Fail-fast проверка фразы на соответствие правилам yandex_station_intents."""
        phrase = str(raw or "").strip()
        if not phrase:
            return ""
        if not valid_phrase_re.match(phrase):
            raise ValueError(
                f"Недопустимая фраза для yandex_station_intents: {phrase!r} "
                "(разрешены только кириллица, латиница, цифры и пробелы)"
            )
        return phrase

    lines: list[str] = [MARKER_BEGIN]
    for cmd_id in active:
        spec = source.get(cmd_id)
        if not spec:
            continue
        primary = _validate_phrase(spec.get("primary", ""))
        if not primary:
            continue
        extras = [p for p in (_validate_phrase(x) for x in (spec.get("extra") or [])) if p]
        all_phrases = [primary, *extras]
        for idx in range(0, len(all_phrases), chunk_size):
            chunk = all_phrases[idx : idx + chunk_size]
            head, tail = chunk[0], chunk[1:]
            lines.append(f"    {head}:")
            if tail:
                lines.append("      extra_phrases:")
                for phrase in tail:
                    lines.append(f"        - {phrase}")

    if handoff_rooms:
        for scenario in build_room_handoff_scenarios(handoff_rooms):
            head = _validate_phrase(scenario.primary)
            if not head:
                continue
            lines.append(f"    {head}:")
            tail = [p for p in (_validate_phrase(x) for x in (scenario.extra or ())) if p][: max(0, chunk_size - 1)]
            if tail:
                lines.append("      extra_phrases:")
                for phrase in tail:
                    lines.append(f"        - {phrase}")

    if extra_scenarios:
        for primary_raw, extras_raw in extra_scenarios:
            head_str = _validate_phrase(primary_raw)
            if not head_str:
                continue
            tail_list = [p for p in (_validate_phrase(x) for x in (extras_raw or [])) if p]
            combined = [head_str, *tail_list]
            for idx in range(0, len(combined), chunk_size):
                chunk = combined[idx : idx + chunk_size]
                head, tail = chunk[0], chunk[1:]
                lines.append(f"    {head}:")
                if tail:
                    lines.append("      extra_phrases:")
                    for phrase in tail:
                        lines.append(f"        - {phrase}")

    lines.append(MARKER_END)
    return "\n".join(lines)


def merge_yandex_intents_yaml(existing_content: str, block: str) -> str:
    """Idempotently merge the alice_tv_control marked block into yandex_intents.yaml.

    Preserves all unrelated intents (e.g., home modes) outside the markers.
    """
    if not existing_content.strip():
        return (
            "yandex_station_intents:\n"
            "  mode: websocket\n"
            "  intents:\n"
            f"{block}\n"
        )

    begin_idx = existing_content.find(MARKER_BEGIN)
    end_idx = existing_content.find(MARKER_END)
    if begin_idx != -1 and end_idx != -1 and end_idx >= begin_idx:
        end_line_end = existing_content.find("\n", end_idx)
        if end_line_end == -1:
            end_line_end = len(existing_content)
        before = existing_content[:begin_idx].rstrip("\n")
        after = existing_content[end_line_end:].lstrip("\n")
        parts = [before, block]
        if after:
            parts.append(after.rstrip("\n"))
        return "\n".join(p for p in parts if p) + "\n"

    # No markers yet: append cleanly at the end of the intents mapping
    trimmed = existing_content.rstrip("\n")
    if "intents:" not in trimmed:
        return f"{trimmed}\n\nyandex_station_intents:\n  mode: websocket\n  intents:\n{block}\n"
    return f"{trimmed}\n{block}\n"
