"""Polymorphic `wait_for` playback readiness strategies for different player types.

Different targets expose very different telemetry in Home Assistant:
- Local Glagol Yandex Stations expose real `state`, `media_title`, AND `alice_state`
  (`IDLE`, `SPEAKING`, `THINKING`, `LISTENING`, `BUSY`), so we can wait until both
  Alice finishes talking and the track starts playing.
- Music Assistant (AirPlay / DLNA / Cast) and smart TVs expose `state` and `media_title`
  without `alice_state`, requiring a short buffer settle before seeking.
- Cloud-only Yandex speakers (`assumed_state: true`, e.g. IRBIS A) do not report
  playback state or `alice_state` over Yandex Cloud IoT; for them we estimate
  delivery + Alice TTS announcement ("Включаю ...") + buffer time.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Protocol

from .const import DEFAULT_CLOUD_SEEK_DELAY

# Alice states during which a local Glagol speaker is still talking / processing.
_ALICE_BUSY_STATES: frozenset[str] = frozenset(
    {"SPEAKING", "THINKING", "LISTENING", "BUSY"}
)


@dataclass(frozen=True, slots=True)
class WaitContext:
    """Parameters passed to a PlaybackWaiter."""

    entity_id: str
    expected_title: str = ""
    expected_artist: str = ""
    prev_updated: Any = None
    timeout_secs: float = 6.0
    cloud_seek_delay: float = DEFAULT_CLOUD_SEEK_DELAY
    settle_secs: float = 0.55


@dataclass(frozen=True, slots=True)
class WaitResult:
    """Outcome returned by `PlaybackWaiter.wait_for`."""

    ready: bool
    waited_secs: float
    strategy: str
    reason: str = ""


class PlaybackWaiter(Protocol):
    """Strategy interface: wait until a target player is ready to accept seek."""

    name: str

    async def wait_for(self, hass: Any, ctx: WaitContext) -> WaitResult:
        """Wait until playback on `ctx.entity_id` is ready for seeking."""


def _title_matches(expected_title: str, current_title: str) -> bool:
    expected_norm = expected_title.strip().casefold()
    if not expected_norm:
        return True
    cur_norm = current_title.strip().casefold()
    if not cur_norm:
        return False
    return expected_norm in cur_norm or cur_norm in expected_norm


def estimate_cloud_ready_delay(
    base_delay: float,
    *,
    title: str = "",
    artist: str = "",
    min_delay: float = 3.0,
    max_delay: float = 15.0,
) -> float:
    """Estimate delay before a cloud-only Alice speaker finishes 'Включаю ...' & buffers.

    `base_delay` (default 7.5s) covers a normal ~25-char announcement + cloud push +
    buffering. Longer track/artist names add +0.07s per extra character (up to +3.5s).
    """
    spoken_len = len(f"{artist} {title}".strip())
    extra_chars = max(0, spoken_len - 25)
    tts_extra = min(3.5, extra_chars * 0.07)
    total = max(min_delay, min(max_delay, float(base_delay) + tts_extra))
    return round(total, 2)


class GlagolSpeakerWaiter:
    """Waiter for local Glagol Yandex Stations with live `alice_state` telemetry."""

    name: str = "glagol_speaker"

    def __init__(self, *, poll_interval: float = 0.2, settle_secs: float = 0.35) -> None:
        self._poll_interval = poll_interval
        self._settle_secs = settle_secs

    async def wait_for(self, hass: Any, ctx: WaitContext) -> WaitResult:
        loop = asyncio.get_running_loop()
        started = loop.time()
        deadline = started + max(0.5, float(ctx.timeout_secs))

        while loop.time() < deadline:
            st = hass.states.get(ctx.entity_id)
            if st and st.state == "playing":
                alice_state = str(st.attributes.get("alice_state") or "IDLE").upper()
                cur_title = str(st.attributes.get("media_title") or "")
                updated_changed = (
                    ctx.prev_updated is None or st.last_updated != ctx.prev_updated
                )
                if (
                    alice_state not in _ALICE_BUSY_STATES
                    and updated_changed
                    and _title_matches(ctx.expected_title, cur_title)
                ):
                    if self._settle_secs > 0:
                        await asyncio.sleep(self._settle_secs)
                    return WaitResult(
                        ready=True,
                        waited_secs=round(loop.time() - started, 2),
                        strategy=self.name,
                        reason="playing+alice_idle",
                    )
            await asyncio.sleep(self._poll_interval)

        return WaitResult(
            ready=False,
            waited_secs=round(loop.time() - started, 2),
            strategy=self.name,
            reason="timeout",
        )


class MediaPlayerStateWaiter:
    """Waiter for Music Assistant (AirPlay/DLNA) and smart TVs exposing `state`."""

    name: str = "media_player_state"

    def __init__(self, *, poll_interval: float = 0.25) -> None:
        self._poll_interval = poll_interval

    async def wait_for(self, hass: Any, ctx: WaitContext) -> WaitResult:
        loop = asyncio.get_running_loop()
        started = loop.time()
        deadline = started + max(0.5, float(ctx.timeout_secs))

        while loop.time() < deadline:
            st = hass.states.get(ctx.entity_id)
            if st and st.state == "playing":
                cur_title = str(st.attributes.get("media_title") or "")
                updated_changed = (
                    ctx.prev_updated is None or st.last_updated != ctx.prev_updated
                )
                if updated_changed and _title_matches(ctx.expected_title, cur_title):
                    if ctx.settle_secs > 0:
                        await asyncio.sleep(ctx.settle_secs)
                    return WaitResult(
                        ready=True,
                        waited_secs=round(loop.time() - started, 2),
                        strategy=self.name,
                        reason="playing+settled",
                    )
            await asyncio.sleep(self._poll_interval)

        if ctx.settle_secs > 0:
            await asyncio.sleep(ctx.settle_secs)
        return WaitResult(
            ready=False,
            waited_secs=round(loop.time() - started, 2),
            strategy=self.name,
            reason="timeout",
        )


class CloudYandexSpeakerWaiter:
    """Waiter for cloud-only Yandex speakers (`assumed_state: true`, e.g. IRBIS A).

    Yandex Cloud IoT does not expose playback state or `alice_state` for cloud-only
    speakers, so this strategy estimates push + 'Включаю ...' TTS + buffer duration.
    """

    name: str = "cloud_yandex_tts_estimate"

    async def wait_for(self, hass: Any, ctx: WaitContext) -> WaitResult:  # noqa: ARG002
        delay = estimate_cloud_ready_delay(
            ctx.cloud_seek_delay,
            title=ctx.expected_title,
            artist=ctx.expected_artist,
        )
        await asyncio.sleep(delay)
        return WaitResult(
            ready=True,
            waited_secs=delay,
            strategy=self.name,
            reason="estimated_tts_and_buffer",
        )


def select_playback_waiter(
    hass: Any,
    entity_id: str,
    *,
    is_cloud_speaker: bool | None = None,
) -> PlaybackWaiter:
    """Pick the most accurate `PlaybackWaiter` implementation for `entity_id`."""
    st = hass.states.get(entity_id)
    if is_cloud_speaker is True or (
        is_cloud_speaker is None and st is not None and bool(st.attributes.get("assumed_state"))
    ):
        return CloudYandexSpeakerWaiter()

    if st is not None and "alice_state" in st.attributes:
        return GlagolSpeakerWaiter()

    return MediaPlayerStateWaiter()
