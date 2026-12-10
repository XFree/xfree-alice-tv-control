"""Config Flow and Options Flow for Alice TV Control."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    ALL_COMMANDS,
    CONF_ALLOW_BARE_POWER_INTENTS,
    CONF_AUTO_BIND_BY_AREA,
    CONF_CLOUD_SEEK_DELAY,
    CONF_DEVICE_ALIASES,
    CONF_ENABLED_COMMANDS,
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
    CONF_VOLUME_STEPS,
    CONF_WAKE_TV_ON_TRANSFER,
    CONF_YOUTUBE_ACTIVITY,
    DEFAULT_CLOUD_SEEK_DELAY,
    DEFAULT_DEVICE_ALIASES,
    DEFAULT_ENABLED_COMMANDS,
    DEFAULT_INTENT_TEMPLATES,
    DEFAULT_INTENTS_FILE,
    DEFAULT_KINOPOISK_ACTIVITY,
    DEFAULT_MA_WAVE_URI,
    DEFAULT_MUTE_DURING_SEEK,
    DEFAULT_MY_WAVE_URI,
    DEFAULT_TRANSFER_RADIO_MODE,
    DEFAULT_VOLUME_STEPS,
    DEFAULT_WAKE_TV_ON_TRANSFER,
    DEFAULT_YOUTUBE_ACTIVITY,
    DOMAIN,
    WAVE_MODE_MUSIC_ASSISTANT,
    WAVE_MODE_TV_APP,
)
from .discovery import discover_room_media, format_discovery_summary
from .templates import KNOWN_DEVICE_PAIR_MAP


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
            menu_options=["general", "add_binding", "clear_bindings"],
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
                    CONF_ENABLED_COMMANDS: user_input[CONF_ENABLED_COMMANDS],
                    CONF_DEVICE_ALIASES: user_input[CONF_DEVICE_ALIASES],
                    CONF_MY_WAVE_MODE: user_input[CONF_MY_WAVE_MODE],
                    CONF_TRANSFER_RADIO_MODE: user_input[CONF_TRANSFER_RADIO_MODE],
                    CONF_MUTE_DURING_SEEK: user_input[CONF_MUTE_DURING_SEEK],
                    CONF_WAKE_TV_ON_TRANSFER: user_input[CONF_WAKE_TV_ON_TRANSFER],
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
