"""Пакет голосового зрения и истории событий Frigate для alice_tv_control."""

from __future__ import annotations

from .frigate_adapter import FrigateVisionAdapter, FrigateVisionError
from .intents import (
    VisionVoiceMatch,
    build_vision_intent_scenarios,
    match_vision_voice_command,
)
from .interfaces import (
    EventMedia,
    OutputChannel,
    ReviewEvent,
    VisionAnswer,
    VisionChunk,
    VisionProvider,
    clean_for_tts,
)
from .outputs import (
    EVENT_VISION_DISPLAY,
    TvOutput,
    VoiceOutput,
    format_event_media_for_voice,
    format_events_for_voice,
)
from .session_store import EventSessionStore, RoomEventSession, resolve_time_window

__all__ = [
    "EVENT_VISION_DISPLAY",
    "EventMedia",
    "EventSessionStore",
    "FrigateVisionAdapter",
    "FrigateVisionError",
    "OutputChannel",
    "ReviewEvent",
    "RoomEventSession",
    "TvOutput",
    "VisionAnswer",
    "VisionChunk",
    "VisionProvider",
    "VoiceOutput",
    "clean_for_tts",
    "format_event_media_for_voice",
    "format_events_for_voice",
    "resolve_time_window",
]
