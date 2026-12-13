"""Automatic room discovery of Yandex speakers and TVs from HA registries."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .adapters import TargetTV
from .const import (
    PLATFORM_ANDROID_TV,
    PLATFORM_GENERIC,
    PLATFORM_MUSIC_ASSISTANT,
    PLATFORM_PRIORITY,
    PLATFORM_WEBOSTV,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


@dataclass(slots=True)
class AreaMediaDiscovery:
    """Discovered speakers and TV candidates in a single HA area."""

    area_id: str
    area_name: str
    speakers: list[str] = field(default_factory=list)
    tv_candidates: list[TargetTV] = field(default_factory=list)
    ma_players: list[str] = field(default_factory=list)

    @property
    def primary_tv(self) -> TargetTV | None:
        if not self.tv_candidates:
            return None
        return self.tv_candidates[0]


def _effective_area_id(entity_entry, device_reg) -> str | None:
    if entity_entry.area_id:
        return entity_entry.area_id
    if entity_entry.device_id:
        dev = device_reg.async_get(entity_entry.device_id)
        if dev and dev.area_id:
            return dev.area_id
    return None


def _is_yandex_speaker(entity_id: str, platform: str | None) -> bool:
    if not entity_id.startswith("media_player."):
        return False
    if platform == "yandex_station":
        return True
    return entity_id.startswith("media_player.yandex_station_")


def _normalize_tv_platform(platform: str | None, device_class: str | None) -> str | None:
    if platform == PLATFORM_ANDROID_TV:
        return PLATFORM_ANDROID_TV
    if platform == PLATFORM_WEBOSTV:
        return PLATFORM_WEBOSTV
    if platform in ("samsungtv", "braviatv", "apple_tv"):
        return platform
    if platform == PLATFORM_MUSIC_ASSISTANT:
        return PLATFORM_MUSIC_ASSISTANT
    if device_class == "tv":
        return PLATFORM_GENERIC
    return None


def _device_wol_macs(device_id: str | None, device_reg) -> tuple[str, ...]:
    if not device_id:
        return ()
    dev = device_reg.async_get(device_id)
    if not dev or not getattr(dev, "connections", None):
        return ()
    seen: set[str] = set()
    macs: list[str] = []
    for conn_type, conn_val in dev.connections:
        if conn_type == "mac" and conn_val:
            norm = str(conn_val).strip().lower()
            if norm and norm not in seen:
                seen.add(norm)
                macs.append(norm)
    return tuple(macs)


def discover_room_media(hass: HomeAssistant) -> dict[str, AreaMediaDiscovery]:
    """Scan HA registries and group Yandex speakers + TVs by area_id."""
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    area_reg = ar.async_get(hass)
    device_reg = dr.async_get(hass)
    entity_reg = er.async_get(hass)

    areas: dict[str, AreaMediaDiscovery] = {}

    def _get_bucket(area_id: str) -> AreaMediaDiscovery:
        if area_id not in areas:
            area = area_reg.async_get_area(area_id)
            areas[area_id] = AreaMediaDiscovery(
                area_id=area_id,
                area_name=area.name if area else area_id,
            )
        return areas[area_id]

    # Pre-index androidtv_remote remotes by device_id so media_player & remote pair cleanly
    remotes_by_device: dict[str, str] = {}
    for entry in entity_reg.entities.values():
        if entry.disabled_by:
            continue
        if entry.entity_id.startswith("remote.") and entry.device_id:
            if entry.platform == PLATFORM_ANDROID_TV:
                remotes_by_device[entry.device_id] = entry.entity_id

    raw_candidates: dict[str, list[tuple[int, TargetTV]]] = {}

    for entry in entity_reg.entities.values():
        if entry.disabled_by:
            continue
        if not entry.entity_id.startswith("media_player."):
            continue
        area_id = _effective_area_id(entry, device_reg)
        if not area_id:
            continue

        bucket = _get_bucket(area_id)

        if _is_yandex_speaker(entry.entity_id, entry.platform):
            bucket.speakers.append(entry.entity_id)
            continue

        if entry.platform == PLATFORM_MUSIC_ASSISTANT:
            bucket.ma_players.append(entry.entity_id)

        device_class = entry.device_class or entry.original_device_class
        norm_platform = _normalize_tv_platform(entry.platform, device_class)
        if not norm_platform:
            continue

        # Skip pure speaker music_assistant entities unless they look like TVs or AirPlay boxes
        if norm_platform == PLATFORM_MUSIC_ASSISTANT and device_class != "tv":
            continue

        remote_id = (
            remotes_by_device.get(entry.device_id) if entry.device_id else None
        )
        friendly = entry.name or entry.original_name or entry.entity_id
        prio = PLATFORM_PRIORITY.get(norm_platform, 10)
        candidate = TargetTV(
            entity_id=entry.entity_id,
            platform=norm_platform,
            area_id=area_id,
            remote_entity_id=remote_id,
            friendly_name=friendly,
            wol_macs=_device_wol_macs(entry.device_id, device_reg),
        )
        raw_candidates.setdefault(area_id, []).append((prio, candidate))

    # Sort TV candidates by platform priority and attach room MA player if available
    # Prefer AirPlay players over DLNA/generic MA players when multiple exist in the same area
    def _ma_player_sort_key(entity_id: str) -> tuple[int, str]:
        lower = entity_id.lower()
        if "dlna" in lower or "audio_airplay" in lower:
            return (1, lower)
        if "airplay" in lower:
            return (0, lower)
        return (2, lower)

    for bucket in areas.values():
        bucket.speakers.sort()
        bucket.ma_players.sort(key=_ma_player_sort_key)

    for area_id, items in raw_candidates.items():
        bucket = _get_bucket(area_id)
        items.sort(key=lambda pair: (-pair[0], pair[1].entity_id))
        default_ma = bucket.ma_players[0] if bucket.ma_players else None
        bucket.tv_candidates = [
            TargetTV(
                entity_id=tv.entity_id,
                platform=tv.platform,
                area_id=tv.area_id,
                remote_entity_id=tv.remote_entity_id,
                ma_player_entity_id=default_ma,
                friendly_name=tv.friendly_name,
                wol_macs=tv.wol_macs,
            )
            for _, tv in items
        ]

    return areas


def build_target_tv_from_entity(hass: HomeAssistant, entity_id: str) -> TargetTV:
    """Construct a TargetTV descriptor from an explicit entity_id (for manual bindings)."""
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    entity_reg = er.async_get(hass)
    device_reg = dr.async_get(hass)
    entry = entity_reg.async_get(entity_id)

    if entry is None:
        platform = PLATFORM_ANDROID_TV if entity_id.startswith("remote.") else PLATFORM_GENERIC
        return TargetTV(
            entity_id=entity_id,
            platform=platform,
            remote_entity_id=entity_id if entity_id.startswith("remote.") else None,
            friendly_name=entity_id,
        )

    area_id = _effective_area_id(entry, device_reg)
    device_class = entry.device_class or entry.original_device_class
    norm_platform = _normalize_tv_platform(entry.platform, device_class) or PLATFORM_GENERIC

    remote_id: str | None = entity_id if entity_id.startswith("remote.") else None
    if not remote_id and entry.platform == PLATFORM_ANDROID_TV and entry.device_id:
        for sibling in entity_reg.entities.values():
            if (
                sibling.device_id == entry.device_id
                and sibling.entity_id.startswith("remote.")
                and not sibling.disabled_by
            ):
                remote_id = sibling.entity_id
                break

    return TargetTV(
        entity_id=entity_id,
        platform=norm_platform,
        area_id=area_id,
        remote_entity_id=remote_id,
        friendly_name=entry.name or entry.original_name or entity_id,
        wol_macs=_device_wol_macs(entry.device_id, device_reg),
    )


def format_discovery_summary(areas: dict[str, AreaMediaDiscovery]) -> str:
    """Human-readable summary of auto-discovered room pairs for the Config Flow UI."""
    lines: list[str] = []
    for bucket in sorted(areas.values(), key=lambda b: b.area_name.casefold()):
        if not bucket.speakers or not bucket.primary_tv:
            continue
        tv = bucket.primary_tv
        lines.append(
            f"• {bucket.area_name}: {len(bucket.speakers)} кол. → {tv.friendly_name} ({tv.platform})"
        )
    if not lines:
        return "Автоматических пар «Колонка + ТВ в одной комнате» пока не найдено — их можно задать вручную в настройках."
    return "\n".join(lines)
