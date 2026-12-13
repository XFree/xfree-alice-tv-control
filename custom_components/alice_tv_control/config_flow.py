"""Config Flow and Options Flow for Alice TV Control."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import secrets
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    ALL_COMMANDS,
    CONF_ALLOW_BARE_POWER_INTENTS,
    CONF_AUTO_BIND_BY_AREA,
    CONF_CAMERAS_ACCESS_TOKEN,
    CONF_CAMERAS_ALIASES,
    CONF_CAMERAS_ALLOW_LAN_NO_AUTH,
    CONF_CAMERAS_APK_URL,
    CONF_CAMERAS_APP_URI,
    CONF_CAMERAS_DEFAULT_AREA,
    CONF_CAMERAS_ENABLED,
    CONF_CAMERAS_FULLSCREEN_QUALITY,
    CONF_CAMERAS_GRID_FPS,
    CONF_CAMERAS_GRID_LAYOUT,
    CONF_CAMERAS_GRID_MODE,
    CONF_CAMERAS_HIDE_DISABLED,
    CONF_CAMERAS_MOSAIC_URL,
    CONF_CAMERAS_PTZ_CONFIG,
    CONF_CAMERAS_PTZ_STEP_SECONDS,
    CONF_CAMERAS_SIDEBAR_PANEL,
    CONF_CAMERAS_VOICE_RESPONSES,
    CONF_CLOUD_SEEK_DELAY,
    CONF_DEVICE_ALIASES,
    CONF_ENABLED_COMMANDS,
    CONF_FRIGATE_URL,
    CONF_GO2RTC_URL,
    CONF_GO_HOME_ON_TRANSFER,
    CONF_HANDOFF_ROOMS,
    CONF_INTENTS_FILE,
    CONF_KINOPOISK_ACTIVITY,
    CONF_MA_WAVE_URI,
    CONF_MANUAL_BINDINGS,
    CONF_MUTE_DURING_SEEK,
    CONF_MY_WAVE_MODE,
    CONF_MY_WAVE_URI,
    CONF_PULL_SOURCE_ROOMS,
    CONF_TRANSFER_RADIO_MODE,
    CONF_VOICE_HELP_ENABLED,
    CONF_VOLUME_STEPS,
    CONF_WAKE_TV_ON_TRANSFER,
    CONF_YOUTUBE_ACTIVITY,
    DATA_CAMERA_MANAGER,
    DEFAULT_CAMERAS_ALLOW_LAN_NO_AUTH,
    DEFAULT_CAMERAS_APK_URL,
    DEFAULT_CAMERAS_APP_URI,
    DEFAULT_CAMERAS_ENABLED,
    DEFAULT_CAMERAS_FULLSCREEN_QUALITY,
    DEFAULT_CAMERAS_GRID_FPS,
    DEFAULT_CAMERAS_GRID_LAYOUT,
    DEFAULT_CAMERAS_GRID_MODE,
    DEFAULT_CAMERAS_HIDE_DISABLED,
    DEFAULT_CAMERAS_MOSAIC_URL,
    DEFAULT_CAMERA_PTZ_CONFIG,
    DEFAULT_CAMERAS_PTZ_STEP_SECONDS,
    DEFAULT_CAMERAS_SIDEBAR_PANEL,
    DEFAULT_CAMERAS_VOICE_RESPONSES,
    DEFAULT_CAMERA_ALIASES,
    DEFAULT_CLOUD_SEEK_DELAY,
    DEFAULT_DEVICE_ALIASES,
    DEFAULT_ENABLED_COMMANDS,
    DEFAULT_FRIGATE_URL,
    DEFAULT_GO2RTC_URL,
    DEFAULT_GO_HOME_ON_TRANSFER,
    DEFAULT_INTENT_TEMPLATES,
    DEFAULT_INTENTS_FILE,
    DEFAULT_KINOPOISK_ACTIVITY,
    DEFAULT_MA_WAVE_URI,
    DEFAULT_MUTE_DURING_SEEK,
    DEFAULT_MY_WAVE_URI,
    DEFAULT_TRANSFER_RADIO_MODE,
    DEFAULT_VOICE_HELP_ENABLED,
    DEFAULT_VOLUME_STEPS,
    DEFAULT_WAKE_TV_ON_TRANSFER,
    DEFAULT_YOUTUBE_ACTIVITY,
    DOMAIN,
    GRID_MODE_MOSAIC,
    GRID_MODE_SNAPSHOTS,
    WAVE_MODE_MUSIC_ASSISTANT,
    WAVE_MODE_TV_APP,
)
from .cameras import normalize_grid_layout, normalize_grid_mode
from .discovery import discover_room_media, format_discovery_summary
from .templates import KNOWN_DEVICE_PAIR_MAP
from .voice_help import build_voice_help_catalog, extract_external_yandex_intents


def _device_alias_options() -> list[selector.SelectOptionDict]:
    return [
        selector.SelectOptionDict(value=key, label=f"{loc} / {acc}")
        for key, (loc, acc) in KNOWN_DEVICE_PAIR_MAP.items()
    ]


def _command_selector_options() -> list[selector.SelectOptionDict]:
    return [
        selector.SelectOptionDict(
            value=cmd_id,
            label=str(DEFAULT_INTENT_TEMPLATES[cmd_id]["primary"]),
        )
        for cmd_id in ALL_COMMANDS
    ]


def _media_room_selector_options(hass: Any) -> list[selector.SelectOptionDict]:
    discovered = discover_room_media(hass)
    opts: list[selector.SelectOptionDict] = []
    for bucket in sorted(discovered.values(), key=lambda b: b.area_name.casefold()):
        if not bucket.speakers and not bucket.ma_players:
            continue
        tags: list[str] = []
        if bucket.speakers:
            tags.append(f"{len(bucket.speakers)} кол.")
        if bucket.ma_players:
            tags.append("AirPlay/MA")
        opts.append(
            selector.SelectOptionDict(
                value=bucket.area_id,
                label=f"{bucket.area_name} ({', '.join(tags)})",
            )
        )
    return opts


class AliceTVControlConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle initial setup of Alice TV Control."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Initial setup step showing discovered room pairs."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            return self.async_create_entry(
                title="Alice TV Control",
                data={},
                options={
                    CONF_AUTO_BIND_BY_AREA: user_input[CONF_AUTO_BIND_BY_AREA],
                    CONF_ALLOW_BARE_POWER_INTENTS: user_input.get(
                        CONF_ALLOW_BARE_POWER_INTENTS, False
                    ),
                    CONF_ENABLED_COMMANDS: user_input[CONF_ENABLED_COMMANDS],
                    CONF_DEVICE_ALIASES: user_input[CONF_DEVICE_ALIASES],
                    CONF_YOUTUBE_ACTIVITY: user_input[CONF_YOUTUBE_ACTIVITY],
                    CONF_KINOPOISK_ACTIVITY: DEFAULT_KINOPOISK_ACTIVITY,
                    CONF_MY_WAVE_URI: DEFAULT_MY_WAVE_URI,
                    CONF_MY_WAVE_MODE: user_input[CONF_MY_WAVE_MODE],
                    CONF_TRANSFER_RADIO_MODE: user_input[CONF_TRANSFER_RADIO_MODE],
                    CONF_MUTE_DURING_SEEK: user_input[CONF_MUTE_DURING_SEEK],
                    CONF_WAKE_TV_ON_TRANSFER: DEFAULT_WAKE_TV_ON_TRANSFER,
                    CONF_CLOUD_SEEK_DELAY: DEFAULT_CLOUD_SEEK_DELAY,
                    CONF_HANDOFF_ROOMS: user_input.get(CONF_HANDOFF_ROOMS, []),
                    CONF_PULL_SOURCE_ROOMS: user_input.get(CONF_PULL_SOURCE_ROOMS, []),
                    CONF_MA_WAVE_URI: DEFAULT_MA_WAVE_URI,
                    CONF_VOLUME_STEPS: int(user_input[CONF_VOLUME_STEPS]),
                    CONF_INTENTS_FILE: DEFAULT_INTENTS_FILE,
                    CONF_MANUAL_BINDINGS: {},
                },
            )

        discovered = discover_room_media(self.hass)
        summary = format_discovery_summary(discovered)
        room_options = _media_room_selector_options(self.hass)
        schema = vol.Schema(
            {
                vol.Required(CONF_AUTO_BIND_BY_AREA, default=True): bool,
                vol.Required(
                    CONF_ENABLED_COMMANDS, default=list(DEFAULT_ENABLED_COMMANDS)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=_command_selector_options(),
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
                vol.Required(
                    CONF_DEVICE_ALIASES, default=list(DEFAULT_DEVICE_ALIASES)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=_device_alias_options(),
                        multiple=True,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_MY_WAVE_MODE, default=WAVE_MODE_TV_APP
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=WAVE_MODE_TV_APP,
                                label="Приложение ТВ (Кинопоиск kpatv://music)",
                            ),
                            selector.SelectOptionDict(
                                value=WAVE_MODE_MUSIC_ASSISTANT,
                                label="Music Assistant (провайдер Yandex Music)",
                            ),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_TRANSFER_RADIO_MODE, default=DEFAULT_TRANSFER_RADIO_MODE
                ): bool,
                vol.Required(
                    CONF_MUTE_DURING_SEEK, default=DEFAULT_MUTE_DURING_SEEK
                ): bool,
                vol.Optional(CONF_HANDOFF_ROOMS, default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=room_options,
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_PULL_SOURCE_ROOMS, default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=room_options,
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_YOUTUBE_ACTIVITY, default=DEFAULT_YOUTUBE_ACTIVITY
                ): str,
                vol.Required(
                    CONF_VOLUME_STEPS, default=DEFAULT_VOLUME_STEPS
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=10, step=1, mode=selector.NumberSelectorMode.BOX
                    )
                ),
            }
        )

        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            description_placeholders={"discovered_rooms": summary},
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return AliceTVControlOptionsFlow()


class AliceTVControlOptionsFlow(config_entries.OptionsFlow):
    """Options Flow: general settings + manual speaker-to-TV bindings."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        return self.async_show_menu(
            step_id="init",
            menu_options=["general", "cameras", "voice_help", "add_binding", "clear_bindings"],
        )

    async def async_step_voice_help(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            return await self.async_step_init()

        opts = dict(self.config_entry.options)
        areas = discover_room_media(self.hass)
        handoff_ids = set(opts.get(CONF_HANDOFF_ROOMS) or [])
        handoff_specs = [
            (aid, bucket.area_name, bool(bucket.ma_players))
            for aid, bucket in sorted(areas.items(), key=lambda x: x[1].area_name.casefold())
            if aid in handoff_ids
        ]

        intents_rel = str(opts.get(CONF_INTENTS_FILE) or DEFAULT_INTENTS_FILE)
        intents_path = Path(self.hass.config.path(intents_rel))

        def _read_ext() -> list[tuple[str, tuple[str, ...]]]:
            if not intents_path.exists():
                return []
            return extract_external_yandex_intents(intents_path.read_text(encoding="utf-8"))

        external_intents = await self.hass.async_add_executor_job(_read_ext)
        mgr = self.hass.data.get(DOMAIN, {}).get(DATA_CAMERA_MANAGER)
        cam_enabled = bool((mgr and mgr.enabled) or opts.get(CONF_CAMERAS_ENABLED, DEFAULT_CAMERAS_ENABLED))
        cams = list(mgr._cameras) if mgr and cam_enabled else []
        scenarios = await mgr.async_get_scenarios() if mgr and cam_enabled else []

        catalog = build_voice_help_catalog(
            enabled_commands=opts.get(CONF_ENABLED_COMMANDS, DEFAULT_ENABLED_COMMANDS),
            device_aliases=opts.get(CONF_DEVICE_ALIASES, DEFAULT_DEVICE_ALIASES),
            allow_bare_power_intents=bool(opts.get(CONF_ALLOW_BARE_POWER_INTENTS, False)),
            handoff_rooms=handoff_specs,
            cameras_enabled=cam_enabled,
            cameras=cams,
            camera_scenarios=scenarios,
            external_intents=external_intents,
        )
        return self.async_show_form(
            step_id="voice_help",
            data_schema=vol.Schema({}),
            description_placeholders={"help_markdown": catalog.to_markdown()},
        )

    async def async_step_cameras(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        opts = dict(self.config_entry.options)
        errors: dict[str, str] = {}

        if user_input is not None:
            parsed_aliases = opts.get(CONF_CAMERAS_ALIASES, dict(DEFAULT_CAMERA_ALIASES))
            parsed_ptz = opts.get(CONF_CAMERAS_PTZ_CONFIG, dict(DEFAULT_CAMERA_PTZ_CONFIG))
            try:
                raw_aliases = str(user_input.get(CONF_CAMERAS_ALIASES) or "").strip()
                if raw_aliases:
                    val = json.loads(raw_aliases)
                    if not isinstance(val, dict):
                        raise ValueError("aliases must be JSON object")
                    parsed_aliases = val
            except Exception:  # noqa: BLE001
                errors[CONF_CAMERAS_ALIASES] = "invalid_json"

            try:
                raw_ptz = str(user_input.get(CONF_CAMERAS_PTZ_CONFIG) or "").strip()
                if raw_ptz:
                    val = json.loads(raw_ptz)
                    if not isinstance(val, dict):
                        raise ValueError("ptz must be JSON object")
                    parsed_ptz = val
            except Exception:  # noqa: BLE001
                errors[CONF_CAMERAS_PTZ_CONFIG] = "invalid_json"

            if not errors:
                token = str(user_input.get(CONF_CAMERAS_ACCESS_TOKEN) or "").strip()
                if not token:
                    token = str(
                        opts.get(CONF_CAMERAS_ACCESS_TOKEN) or secrets.token_urlsafe(24)
                    )
                opts.update(
                    {
                        CONF_CAMERAS_ENABLED: bool(user_input[CONF_CAMERAS_ENABLED]),
                        CONF_FRIGATE_URL: str(user_input[CONF_FRIGATE_URL]).strip().rstrip("/"),
                        CONF_GO2RTC_URL: str(user_input[CONF_GO2RTC_URL]).strip().rstrip("/"),
                        CONF_CAMERAS_MOSAIC_URL: str(
                            user_input.get(CONF_CAMERAS_MOSAIC_URL, "")
                        ).strip().rstrip("/"),
                        CONF_CAMERAS_HIDE_DISABLED: bool(
                            user_input[CONF_CAMERAS_HIDE_DISABLED]
                        ),
                        CONF_CAMERAS_VOICE_RESPONSES: bool(
                            user_input[CONF_CAMERAS_VOICE_RESPONSES]
                        ),
                        CONF_CAMERAS_ALLOW_LAN_NO_AUTH: bool(
                            user_input[CONF_CAMERAS_ALLOW_LAN_NO_AUTH]
                        ),
                        CONF_CAMERAS_ACCESS_TOKEN: token,
                        CONF_CAMERAS_DEFAULT_AREA: str(
                            user_input.get(CONF_CAMERAS_DEFAULT_AREA) or ""
                        ).strip(),
                        CONF_CAMERAS_PTZ_STEP_SECONDS: float(
                            user_input[CONF_CAMERAS_PTZ_STEP_SECONDS]
                        ),
                        CONF_CAMERAS_FULLSCREEN_QUALITY: str(
                            user_input[CONF_CAMERAS_FULLSCREEN_QUALITY]
                        ),
                        CONF_CAMERAS_GRID_MODE: str(user_input[CONF_CAMERAS_GRID_MODE]),
                        CONF_CAMERAS_GRID_LAYOUT: str(
                            user_input.get(CONF_CAMERAS_GRID_LAYOUT, DEFAULT_CAMERAS_GRID_LAYOUT)
                        ),
                        CONF_CAMERAS_GRID_FPS: float(user_input[CONF_CAMERAS_GRID_FPS]),
                        CONF_CAMERAS_SIDEBAR_PANEL: bool(
                            user_input[CONF_CAMERAS_SIDEBAR_PANEL]
                        ),
                        CONF_CAMERAS_APP_URI: str(user_input[CONF_CAMERAS_APP_URI]).strip(),
                        CONF_CAMERAS_APK_URL: str(user_input[CONF_CAMERAS_APK_URL]).strip(),
                        CONF_CAMERAS_ALIASES: parsed_aliases,
                        CONF_CAMERAS_PTZ_CONFIG: parsed_ptz,
                    }
                )
                return self.async_create_entry(title="", data=opts)

        cur_token = str(opts.get(CONF_CAMERAS_ACCESS_TOKEN) or "").strip()
        aliases_json = json.dumps(
            opts.get(CONF_CAMERAS_ALIASES, DEFAULT_CAMERA_ALIASES),
            ensure_ascii=False,
            indent=2,
        )
        ptz_json = json.dumps(
            opts.get(CONF_CAMERAS_PTZ_CONFIG, DEFAULT_CAMERA_PTZ_CONFIG),
            ensure_ascii=False,
            indent=2,
        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_CAMERAS_ENABLED,
                    default=opts.get(CONF_CAMERAS_ENABLED, DEFAULT_CAMERAS_ENABLED),
                ): bool,
                vol.Required(
                    CONF_FRIGATE_URL,
                    default=opts.get(CONF_FRIGATE_URL, DEFAULT_FRIGATE_URL),
                ): str,
                vol.Required(
                    CONF_GO2RTC_URL,
                    default=opts.get(CONF_GO2RTC_URL, DEFAULT_GO2RTC_URL),
                ): str,
                vol.Optional(
                    CONF_CAMERAS_MOSAIC_URL,
                    default=opts.get(CONF_CAMERAS_MOSAIC_URL, DEFAULT_CAMERAS_MOSAIC_URL),
                ): str,
                vol.Required(
                    CONF_CAMERAS_HIDE_DISABLED,
                    default=opts.get(
                        CONF_CAMERAS_HIDE_DISABLED, DEFAULT_CAMERAS_HIDE_DISABLED
                    ),
                ): bool,
                vol.Required(
                    CONF_CAMERAS_VOICE_RESPONSES,
                    default=opts.get(
                        CONF_CAMERAS_VOICE_RESPONSES, DEFAULT_CAMERAS_VOICE_RESPONSES
                    ),
                ): bool,
                vol.Required(
                    CONF_CAMERAS_ALLOW_LAN_NO_AUTH,
                    default=opts.get(
                        CONF_CAMERAS_ALLOW_LAN_NO_AUTH, DEFAULT_CAMERAS_ALLOW_LAN_NO_AUTH
                    ),
                ): bool,
                vol.Optional(
                    CONF_CAMERAS_ACCESS_TOKEN,
                    default=cur_token,
                ): str,
                vol.Optional(
                    CONF_CAMERAS_DEFAULT_AREA,
                    default=str(opts.get(CONF_CAMERAS_DEFAULT_AREA) or ""),
                ): str,
                vol.Required(
                    CONF_CAMERAS_PTZ_STEP_SECONDS,
                    default=float(
                        opts.get(
                            CONF_CAMERAS_PTZ_STEP_SECONDS, DEFAULT_CAMERAS_PTZ_STEP_SECONDS
                        )
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0.2,
                        max=3.0,
                        step=0.1,
                        unit_of_measurement="с",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_CAMERAS_FULLSCREEN_QUALITY,
                    default=opts.get(
                        CONF_CAMERAS_FULLSCREEN_QUALITY, DEFAULT_CAMERAS_FULLSCREEN_QUALITY
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value="main",
                                label="Высокое качество (main-поток)",
                            ),
                            selector.SelectOptionDict(
                                value="sub",
                                label="Низкое качество (sub-поток)",
                            ),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_CAMERAS_GRID_MODE,
                    default=normalize_grid_mode(
                        opts.get(CONF_CAMERAS_GRID_MODE, DEFAULT_CAMERAS_GRID_MODE)
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=GRID_MODE_MOSAIC,
                                label="GPU Мозаика (1 видеопоток · рекомендуется)",
                            ),
                            selector.SelectOptionDict(
                                value=GRID_MODE_SNAPSHOTS,
                                label="Снапшоты (фолбэк без прокси мозаики)",
                            ),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_CAMERAS_GRID_LAYOUT,
                    default=normalize_grid_layout(
                        opts.get(CONF_CAMERAS_GRID_LAYOUT, DEFAULT_CAMERAS_GRID_LAYOUT)
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="auto", label="Авто (все камеры)"),
                            selector.SelectOptionDict(value="2x2", label="2×2 (4 камеры / стр.)"),
                            selector.SelectOptionDict(value="3x2", label="3×2 (6 камер / стр.)"),
                            selector.SelectOptionDict(value="3x3", label="3×3 (9 камер / стр.)"),
                            selector.SelectOptionDict(value="4x3", label="4×3 (12 камер / стр.)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_CAMERAS_GRID_FPS,
                    default=float(
                        opts.get(CONF_CAMERAS_GRID_FPS, DEFAULT_CAMERAS_GRID_FPS)
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0.5,
                        max=5.0,
                        step=0.5,
                        unit_of_measurement="fps",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_CAMERAS_SIDEBAR_PANEL,
                    default=bool(
                        opts.get(CONF_CAMERAS_SIDEBAR_PANEL, DEFAULT_CAMERAS_SIDEBAR_PANEL)
                    ),
                ): bool,
                vol.Required(
                    CONF_CAMERAS_APP_URI,
                    default=opts.get(CONF_CAMERAS_APP_URI, DEFAULT_CAMERAS_APP_URI),
                ): str,
                vol.Required(
                    CONF_CAMERAS_APK_URL,
                    default=opts.get(CONF_CAMERAS_APK_URL, DEFAULT_CAMERAS_APK_URL),
                ): str,
                vol.Optional(
                    CONF_CAMERAS_ALIASES,
                    default=aliases_json,
                ): selector.TextSelector(
                    selector.TextSelectorConfig(multiline=True)
                ),
                vol.Optional(
                    CONF_CAMERAS_PTZ_CONFIG,
                    default=ptz_json,
                ): selector.TextSelector(
                    selector.TextSelectorConfig(multiline=True)
                ),
            }
        )
        apk_url = (
            str(opts.get(CONF_CAMERAS_APK_URL) or DEFAULT_CAMERAS_APK_URL).strip()
            or DEFAULT_CAMERAS_APK_URL
        )
        qr_ver = hashlib.sha1(apk_url.encode("utf-8")).hexdigest()[:8]
        return self.async_show_form(
            step_id="cameras",
            data_schema=schema,
            description_placeholders={
                "apk_url": apk_url,
                "apk_qr_url": f"/api/alice_tv_control/apk_qr.svg?v={qr_ver}",
            },
            errors=errors,
        )

    async def async_step_general(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        opts = dict(self.config_entry.options)
        if user_input is not None:
            opts.update(
                {
                    CONF_AUTO_BIND_BY_AREA: user_input[CONF_AUTO_BIND_BY_AREA],
                    CONF_ALLOW_BARE_POWER_INTENTS: user_input[CONF_ALLOW_BARE_POWER_INTENTS],
                    CONF_VOICE_HELP_ENABLED: user_input[CONF_VOICE_HELP_ENABLED],
                    CONF_ENABLED_COMMANDS: user_input[CONF_ENABLED_COMMANDS],
                    CONF_DEVICE_ALIASES: user_input[CONF_DEVICE_ALIASES],
                    CONF_MY_WAVE_MODE: user_input[CONF_MY_WAVE_MODE],
                    CONF_TRANSFER_RADIO_MODE: user_input[CONF_TRANSFER_RADIO_MODE],
                    CONF_MUTE_DURING_SEEK: user_input[CONF_MUTE_DURING_SEEK],
                    CONF_WAKE_TV_ON_TRANSFER: user_input[CONF_WAKE_TV_ON_TRANSFER],
                    CONF_GO_HOME_ON_TRANSFER: user_input[CONF_GO_HOME_ON_TRANSFER],
                    CONF_CLOUD_SEEK_DELAY: float(user_input[CONF_CLOUD_SEEK_DELAY]),
                    CONF_HANDOFF_ROOMS: user_input.get(CONF_HANDOFF_ROOMS, []),
                    CONF_PULL_SOURCE_ROOMS: user_input.get(CONF_PULL_SOURCE_ROOMS, []),
                    CONF_YOUTUBE_ACTIVITY: user_input[CONF_YOUTUBE_ACTIVITY],
                    CONF_VOLUME_STEPS: int(user_input[CONF_VOLUME_STEPS]),
                    CONF_INTENTS_FILE: user_input[CONF_INTENTS_FILE],
                }
            )
            return self.async_create_entry(title="", data=opts)

        room_options = _media_room_selector_options(self.hass)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_AUTO_BIND_BY_AREA,
                    default=opts.get(CONF_AUTO_BIND_BY_AREA, True),
                ): bool,
                vol.Required(
                    CONF_ALLOW_BARE_POWER_INTENTS,
                    default=opts.get(CONF_ALLOW_BARE_POWER_INTENTS, False),
                ): bool,
                vol.Required(
                    CONF_VOICE_HELP_ENABLED,
                    default=opts.get(CONF_VOICE_HELP_ENABLED, DEFAULT_VOICE_HELP_ENABLED),
                ): bool,
                vol.Required(
                    CONF_ENABLED_COMMANDS,
                    default=opts.get(CONF_ENABLED_COMMANDS, list(DEFAULT_ENABLED_COMMANDS)),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=_command_selector_options(),
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
                vol.Required(
                    CONF_DEVICE_ALIASES,
                    default=opts.get(CONF_DEVICE_ALIASES, list(DEFAULT_DEVICE_ALIASES)),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=_device_alias_options(),
                        multiple=True,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_MY_WAVE_MODE,
                    default=opts.get(CONF_MY_WAVE_MODE, WAVE_MODE_TV_APP),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=WAVE_MODE_TV_APP,
                                label="Приложение ТВ (Кинопоиск kpatv://music)",
                            ),
                            selector.SelectOptionDict(
                                value=WAVE_MODE_MUSIC_ASSISTANT,
                                label="Music Assistant (провайдер Yandex Music)",
                            ),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_TRANSFER_RADIO_MODE,
                    default=opts.get(
                        CONF_TRANSFER_RADIO_MODE, DEFAULT_TRANSFER_RADIO_MODE
                    ),
                ): bool,
                vol.Required(
                    CONF_MUTE_DURING_SEEK,
                    default=opts.get(CONF_MUTE_DURING_SEEK, DEFAULT_MUTE_DURING_SEEK),
                ): bool,
                vol.Required(
                    CONF_WAKE_TV_ON_TRANSFER,
                    default=opts.get(
                        CONF_WAKE_TV_ON_TRANSFER, DEFAULT_WAKE_TV_ON_TRANSFER
                    ),
                ): bool,
                vol.Required(
                    CONF_GO_HOME_ON_TRANSFER,
                    default=opts.get(
                        CONF_GO_HOME_ON_TRANSFER, DEFAULT_GO_HOME_ON_TRANSFER
                    ),
                ): bool,
                vol.Required(
                    CONF_CLOUD_SEEK_DELAY,
                    default=opts.get(CONF_CLOUD_SEEK_DELAY, DEFAULT_CLOUD_SEEK_DELAY),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=3.0,
                        max=15.0,
                        step=0.5,
                        unit_of_measurement="с",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CONF_HANDOFF_ROOMS,
                    default=opts.get(CONF_HANDOFF_ROOMS, []),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=room_options,
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CONF_PULL_SOURCE_ROOMS,
                    default=opts.get(CONF_PULL_SOURCE_ROOMS, []),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=room_options,
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_YOUTUBE_ACTIVITY,
                    default=opts.get(CONF_YOUTUBE_ACTIVITY, DEFAULT_YOUTUBE_ACTIVITY),
                ): str,
                vol.Required(
                    CONF_VOLUME_STEPS,
                    default=opts.get(CONF_VOLUME_STEPS, DEFAULT_VOLUME_STEPS),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=10, step=1, mode=selector.NumberSelectorMode.BOX
                    )
                ),
                vol.Required(
                    CONF_INTENTS_FILE,
                    default=opts.get(CONF_INTENTS_FILE, DEFAULT_INTENTS_FILE),
                ): str,
            }
        )
        return self.async_show_form(step_id="general", data_schema=schema)

    async def async_step_add_binding(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        opts = dict(self.config_entry.options)
        bindings = dict(opts.get(CONF_MANUAL_BINDINGS) or {})

        if user_input is not None:
            speaker_id = user_input["speaker_entity_id"]
            tv_id = user_input["tv_entity_id"]
            bindings[speaker_id] = tv_id
            opts[CONF_MANUAL_BINDINGS] = bindings
            return self.async_create_entry(title="", data=opts)

        existing_text = (
            "\n".join(f"• {k} → {v}" for k, v in bindings.items())
            if bindings
            else "Ручных привязок нет (работает автосвязка по комнатам)."
        )
        room_options = _media_room_selector_options(self.hass)
        schema = vol.Schema(
            {
                vol.Required("speaker_entity_id"): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="media_player")
                ),
                vol.Required("tv_entity_id"): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["media_player", "remote"])
                ),
            }
        )
        return self.async_show_form(
            step_id="add_binding",
            data_schema=schema,
            description_placeholders={"existing_bindings": existing_text},
        )

    async def async_step_clear_bindings(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        opts = dict(self.config_entry.options)
        if user_input is not None:
            if user_input.get("confirm"):
                opts[CONF_MANUAL_BINDINGS] = {}
            return self.async_create_entry(title="", data=opts)

        return self.async_show_form(
            step_id="clear_bindings",
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
        )
