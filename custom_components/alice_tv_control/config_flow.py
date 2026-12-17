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
    CONF_CAMERAS_PAIRED_DEVICES,
    CONF_CAMERAS_PTZ_CONFIG,
    CONF_CAMERAS_PTZ_STEP_SECONDS,
    CONF_CAMERAS_PTZ_ZOOM_SCALING,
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
    DEFAULT_CAMERAS_PTZ_ZOOM_SCALING,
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
from .camera_manager import async_probe_mosaic_proxy, discover_frigate_entry_url
from .cameras import (
    derive_frigate_companion_urls,
    normalize_grid_layout,
    normalize_grid_mode,
)
from .discovery import discover_room_media, format_discovery_summary
from .pairing import (
    DEVICE_ROLE_ADMIN,
    DEVICE_ROLE_PTZ,
    DEVICE_ROLE_VIEW,
    build_pair_deep_link,
)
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

        discovered_frigate = discover_frigate_entry_url(self.hass)
        if user_input is not None:
            options: dict[str, Any] = {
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
            }
            if user_input.get(CONF_CAMERAS_ENABLED):
                go2rtc_url, mosaic_cand = derive_frigate_companion_urls(discovered_frigate)
                detected_mosaic = await async_probe_mosaic_proxy(
                    self.hass,
                    [c for c in (mosaic_cand, "http://127.0.0.1:8095") if c],
                )
                options.update(
                    {
                        CONF_CAMERAS_ENABLED: True,
                        CONF_FRIGATE_URL: discovered_frigate,
                        CONF_GO2RTC_URL: go2rtc_url,
                        CONF_CAMERAS_MOSAIC_URL: detected_mosaic,
                        CONF_CAMERAS_GRID_MODE: (
                            GRID_MODE_MOSAIC if detected_mosaic else GRID_MODE_SNAPSHOTS
                        ),
                        CONF_CAMERAS_SIDEBAR_PANEL: True,
                        CONF_CAMERAS_ACCESS_TOKEN: secrets.token_urlsafe(24),
                        CONF_CAMERAS_ALIASES: {},
                        CONF_CAMERAS_PTZ_CONFIG: {},
                    }
                )
            else:
                options[CONF_CAMERAS_ENABLED] = False
            return self.async_create_entry(
                title="Alice TV Control",
                data={},
                options=options,
            )

        discovered = discover_room_media(self.hass)
        summary = format_discovery_summary(discovered)
        room_options = _media_room_selector_options(self.hass)
        schema = vol.Schema(
            {
                vol.Required(CONF_AUTO_BIND_BY_AREA, default=True): bool,
                vol.Required(
                    CONF_CAMERAS_ENABLED, default=bool(discovered_frigate)
                ): bool,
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
            description_placeholders={
                "discovered_rooms": summary,
                "discovered_frigate": (
                    discovered_frigate or "не найдена (можно указать позже в настройках)"
                ),
            },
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
            menu_options=[
                "general",
                "cameras",
                "devices",
                "voice_help",
                "add_binding",
                "clear_bindings",
            ],
        )

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        return self.async_show_menu(
            step_id="devices",
            menu_options=["approve_device", "pair_qr", "revoke_device"],
        )

    def _pairing_role_options(self) -> list[selector.SelectOptionDict]:
        return [
            selector.SelectOptionDict(
                value=DEVICE_ROLE_PTZ,
                label="Просмотр + PTZ + настройки (ТВ-пульт, рекомендуется)",
            ),
            selector.SelectOptionDict(
                value=DEVICE_ROLE_VIEW,
                label="Только просмотр (планшет у входа / киоск)",
            ),
            selector.SelectOptionDict(
                value=DEVICE_ROLE_ADMIN,
                label="Полный доступ (включая синхронизацию фраз Алисы)",
            ),
        ]

    def _pairing_area_options(self) -> list[selector.SelectOptionDict]:
        areas = discover_room_media(self.hass)
        opts = [selector.SelectOptionDict(value="", label="Авто / по умолчанию")]
        for bucket in sorted(areas.values(), key=lambda b: b.area_name.casefold()):
            opts.append(
                selector.SelectOptionDict(
                    value=bucket.area_id,
                    label=f"{bucket.area_name} ({bucket.area_id})",
                )
            )
        return opts

    async def async_step_approve_device(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        mgr = self.hass.data.get(DOMAIN, {}).get(DATA_CAMERA_MANAGER)
        if not mgr or not mgr.enabled:
            if user_input is not None:
                return await self.async_step_devices()
            return self.async_show_form(
                step_id="approve_device",
                data_schema=vol.Schema({}),
                description_placeholders={"pending_list": "Модуль камер сейчас выключен."},
            )

        pending = mgr.pairing.list_pending_tv()
        if not pending:
            if user_input is not None:
                return await self.async_step_devices()
            return self.async_show_form(
                step_id="approve_device",
                data_schema=vol.Schema({}),
                description_placeholders={
                    "pending_list": "Нет активных запросов. На ТВ нажмите «Привязать по коду» — код появится здесь."
                },
            )

        errors: dict[str, str] = {}
        if user_input is not None:
            code = str(user_input.get("code") or "")
            action = str(user_input.get("action") or "approve")
            if action == "reject":
                mgr.pairing.reject_tv_pairing(code)
                await mgr.async_dismiss_pairing_notification(code)
                return await self.async_step_devices()
            approved = mgr.pairing.approve_tv_pairing(
                code,
                name=str(user_input.get("device_name") or "").strip() or None,
                area_id=str(user_input.get("area_id") or "").strip(),
                role=str(user_input.get("role") or DEVICE_ROLE_PTZ),
            )
            if approved is None:
                errors["code"] = "pairing_expired"
            else:
                dev_id, record = approved
                await mgr.async_add_paired_device(dev_id, record)
                await mgr.async_dismiss_pairing_notification(code)
                return await self.async_step_devices()

        code_opts = [
            selector.SelectOptionDict(
                value=p.code_digits,
                label=f"{p.code_display} — {p.device_name} ({p.remote_ip or 'LAN'})",
            )
            for p in pending
        ]
        schema = vol.Schema(
            {
                vol.Required("code", default=pending[0].code_digits): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=code_opts,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional("device_name", default=pending[0].device_name): str,
                vol.Optional("area_id", default=pending[0].area_id): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=self._pairing_area_options(),
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required("role", default=DEVICE_ROLE_PTZ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=self._pairing_role_options(),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required("action", default="approve"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="approve", label="Разрешить доступ"),
                            selector.SelectOptionDict(value="reject", label="Отклонить запрос"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        summary = "\n".join(
            f"• **{p.code_display}** — {p.device_name} (`{p.remote_ip or 'LAN'}`)"
            for p in pending
        )
        return self.async_show_form(
            step_id="approve_device",
            data_schema=schema,
            description_placeholders={"pending_list": summary},
            errors=errors,
        )

    async def async_step_pair_qr(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        mgr = self.hass.data.get(DOMAIN, {}).get(DATA_CAMERA_MANAGER)
        if user_input is not None:
            if not mgr or not mgr.enabled:
                return await self.async_step_devices()
            self._last_qr_grant = mgr.pairing.create_qr_pairing(
                name=str(user_input.get("device_name") or "Экран камер").strip(),
                area_id=str(user_input.get("area_id") or "").strip(),
                role=str(user_input.get("role") or DEVICE_ROLE_PTZ),
            )
            return await self.async_step_pair_qr_show()

        schema = vol.Schema(
            {
                vol.Required("device_name", default="Планшет / Экран"): str,
                vol.Optional("area_id", default=""): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=self._pairing_area_options(),
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required("role", default=DEVICE_ROLE_PTZ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=self._pairing_role_options(),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="pair_qr", data_schema=schema)

    async def async_step_pair_qr_show(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            return await self.async_step_devices()
        grant = getattr(self, "_last_qr_grant", None)
        mgr = self.hass.data.get(DOMAIN, {}).get(DATA_CAMERA_MANAGER)
        if grant is None or not mgr or not mgr.enabled:
            return await self.async_step_devices()
        pair_uri = build_pair_deep_link(
            mgr.get_ha_lan_url(), grant.exchange_code, grant.area_id
        )
        qr_url = f"/api/alice_tv_control/pair_qr.svg?ticket={grant.qr_ticket}"
        return self.async_show_form(
            step_id="pair_qr_show",
            data_schema=vol.Schema({}),
            description_placeholders={
                "pair_qr_url": qr_url,
                "pair_uri": pair_uri,
                "device_name": grant.name,
                "role": grant.role,
            },
        )

    async def async_step_revoke_device(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        mgr = self.hass.data.get(DOMAIN, {}).get(DATA_CAMERA_MANAGER)
        opts = dict(self.config_entry.options)
        devices = dict(opts.get(CONF_CAMERAS_PAIRED_DEVICES) or {})
        if not devices:
            if user_input is not None:
                return await self.async_step_devices()
            return self.async_show_form(
                step_id="revoke_device",
                data_schema=vol.Schema({}),
                description_placeholders={"devices_list": "Подключённых экранов пока нет."},
            )

        if user_input is not None:
            selected = list(user_input.get("device_ids") or [])
            for dev_id in selected:
                if mgr:
                    await mgr.async_revoke_paired_device(dev_id)
                else:
                    devices.pop(dev_id, None)
            if not mgr and selected:
                opts[CONF_CAMERAS_PAIRED_DEVICES] = devices
                return self.async_create_entry(title="", data=opts)
            return await self.async_step_devices()

        dev_opts = [
            selector.SelectOptionDict(
                value=dev_id,
                label=(
                    f"{rec.get('name', dev_id)} [{rec.get('role', 'ptz')}] · "
                    f"{rec.get('area_id') or 'auto'} · {rec.get('remote_ip') or '—'}"
                ),
            )
            for dev_id, rec in devices.items()
            if isinstance(rec, dict)
        ]
        summary = "\n".join(
            f"• **{rec.get('name', dev_id)}** (`{rec.get('role', 'ptz')}`, комната: `{rec.get('area_id') or 'auto'}`, IP: `{rec.get('remote_ip') or '—'}`)"
            for dev_id, rec in devices.items()
            if isinstance(rec, dict)
        )
        schema = vol.Schema(
            {
                vol.Optional("device_ids", default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=dev_opts,
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="revoke_device",
            data_schema=schema,
            description_placeholders={"devices_list": summary},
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

        discovered_frigate = discover_frigate_entry_url(self.hass)
        default_frigate = (
            str(opts.get(CONF_FRIGATE_URL) or discovered_frigate).strip().rstrip("/")
        )
        derived_go2rtc, derived_mosaic = derive_frigate_companion_urls(default_frigate)
        default_go2rtc = (
            str(opts.get(CONF_GO2RTC_URL) or derived_go2rtc).strip().rstrip("/")
        )
        if CONF_CAMERAS_MOSAIC_URL in opts:
            default_mosaic = (
                str(opts.get(CONF_CAMERAS_MOSAIC_URL) or "").strip().rstrip("/")
            )
            default_grid_mode = normalize_grid_mode(
                opts.get(
                    CONF_CAMERAS_GRID_MODE,
                    GRID_MODE_MOSAIC if default_mosaic else GRID_MODE_SNAPSHOTS,
                )
            )
        else:
            detected_mosaic = await async_probe_mosaic_proxy(
                self.hass,
                [c for c in (derived_mosaic, "http://127.0.0.1:8095") if c],
            )
            default_mosaic = detected_mosaic
            default_grid_mode = normalize_grid_mode(
                opts.get(
                    CONF_CAMERAS_GRID_MODE,
                    GRID_MODE_MOSAIC if detected_mosaic else GRID_MODE_SNAPSHOTS,
                )
            )

        if user_input is not None:
            parsed_aliases = opts.get(CONF_CAMERAS_ALIASES, {})
            parsed_ptz = opts.get(CONF_CAMERAS_PTZ_CONFIG, {})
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
                frigate_val = str(user_input.get(CONF_FRIGATE_URL) or "").strip().rstrip("/")
                go2rtc_val = str(user_input.get(CONF_GO2RTC_URL) or "").strip().rstrip("/")
                if not go2rtc_val and frigate_val:
                    go2rtc_val = derive_frigate_companion_urls(frigate_val)[0]
                mosaic_val = (
                    str(user_input.get(CONF_CAMERAS_MOSAIC_URL) or "").strip().rstrip("/")
                )
                opts.update(
                    {
                        CONF_CAMERAS_ENABLED: bool(user_input[CONF_CAMERAS_ENABLED]),
                        CONF_FRIGATE_URL: frigate_val,
                        CONF_GO2RTC_URL: go2rtc_val,
                        CONF_CAMERAS_MOSAIC_URL: mosaic_val,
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
                        CONF_CAMERAS_PTZ_ZOOM_SCALING: bool(
                            user_input[CONF_CAMERAS_PTZ_ZOOM_SCALING]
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
            opts.get(CONF_CAMERAS_ALIASES, {}),
            ensure_ascii=False,
            indent=2,
        )
        ptz_json = json.dumps(
            opts.get(CONF_CAMERAS_PTZ_CONFIG, {}),
            ensure_ascii=False,
            indent=2,
        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_CAMERAS_ENABLED,
                    default=opts.get(CONF_CAMERAS_ENABLED, DEFAULT_CAMERAS_ENABLED),
                ): bool,
                vol.Optional(
                    CONF_FRIGATE_URL,
                    default=default_frigate,
                ): str,
                vol.Optional(
                    CONF_GO2RTC_URL,
                    default=default_go2rtc,
                ): str,
                vol.Optional(
                    CONF_CAMERAS_MOSAIC_URL,
                    default=default_mosaic,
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
                        min=0.1,
                        max=2.0,
                        step=0.05,
                        unit_of_measurement="с",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_CAMERAS_PTZ_ZOOM_SCALING,
                    default=bool(
                        opts.get(
                            CONF_CAMERAS_PTZ_ZOOM_SCALING, DEFAULT_CAMERAS_PTZ_ZOOM_SCALING
                        )
                    ),
                ): bool,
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
                    default=default_grid_mode,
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
                "discovery_status": (
                    f"Frigate: {default_frigate or 'не задан'} · "
                    f"Mosaic Proxy: {default_mosaic or 'не подключён (режим снапшотов)'}"
                ),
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
