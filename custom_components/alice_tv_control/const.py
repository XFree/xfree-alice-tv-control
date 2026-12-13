"""Constants and default Russian voice intent templates for Alice TV Control."""

from __future__ import annotations

from typing import Any, Final

DOMAIN: Final = "alice_tv_control"
EVENT_YANDEX_INTENT: Final = "yandex_intent"

# Configuration keys
CONF_AUTO_BIND_BY_AREA: Final = "auto_bind_by_area"
CONF_ENABLED_COMMANDS: Final = "enabled_commands"
CONF_MANUAL_BINDINGS: Final = "manual_bindings"
CONF_YOUTUBE_ACTIVITY: Final = "youtube_activity"
CONF_KINOPOISK_ACTIVITY: Final = "kinopoisk_activity"
CONF_MY_WAVE_URI: Final = "my_wave_uri"
CONF_MY_WAVE_MODE: Final = "my_wave_mode"
CONF_MA_WAVE_URI: Final = "ma_wave_uri"
CONF_VOLUME_STEPS: Final = "volume_steps"
CONF_INTENTS_FILE: Final = "intents_file"
CONF_FALLBACK_AREA_ID: Final = "fallback_area_id"
CONF_DEVICE_ALIASES: Final = "device_aliases"
CONF_TRANSFER_RADIO_MODE: Final = "transfer_radio_mode"
CONF_MUTE_DURING_SEEK: Final = "mute_during_seek"
CONF_CLOUD_SEEK_DELAY: Final = "cloud_seek_delay"
CONF_HANDOFF_ROOMS: Final = "handoff_rooms"
CONF_PULL_SOURCE_ROOMS: Final = "pull_source_rooms"
CONF_WOL_MACS: Final = "wol_macs"
CONF_ALLOW_BARE_POWER_INTENTS: Final = "allow_bare_power_intents"
CONF_WAKE_TV_ON_TRANSFER: Final = "wake_tv_on_transfer"
CONF_GO_HOME_ON_TRANSFER: Final = "go_home_on_transfer"
CONF_VOICE_HELP_ENABLED: Final = "voice_help_enabled"
DEFAULT_VOICE_HELP_ENABLED: Final = True

DEFAULT_DEVICE_ALIASES: Final[list[str]] = ["телевизор", "приставка"]
DEFAULT_TRANSFER_RADIO_MODE: Final = True
DEFAULT_MUTE_DURING_SEEK: Final = True
DEFAULT_WAKE_TV_ON_TRANSFER: Final = True
DEFAULT_GO_HOME_ON_TRANSFER: Final = True
DEFAULT_CLOUD_SEEK_DELAY: Final = 7.5
DEFAULT_WOL_WAIT_SECONDS: Final = 10.0
DEFAULT_TV_WAKE_WAIT_SECONDS: Final = 3.0

# Platforms
PLATFORM_ANDROID_TV: Final = "androidtv_remote"
PLATFORM_WEBOSTV: Final = "webostv"
PLATFORM_MUSIC_ASSISTANT: Final = "music_assistant"
PLATFORM_GENERIC: Final = "generic"

# My Wave modes
WAVE_MODE_TV_APP: Final = "tv_app"
WAVE_MODE_MUSIC_ASSISTANT: Final = "music_assistant"

# Defaults
DEFAULT_YOUTUBE_ACTIVITY: Final = "vnd.youtube://"
DEFAULT_KINOPOISK_ACTIVITY: Final = "kpatv://home"
DEFAULT_MY_WAVE_URI: Final = "kpatv://music"
DEFAULT_MA_WAVE_URI: Final = "My Wave"
DEFAULT_WEBOSTV_KINOPOISK_SOURCE: Final = "Кинопоиск"
DEFAULT_WEBOSTV_YOUTUBE_SOURCE: Final = "YouTube"
DEFAULT_VOLUME_STEPS: Final = 2
DEFAULT_INTENTS_FILE: Final = "packages/yandex_intents.yaml"

# Supported command IDs
CMD_MY_WAVE: Final = "my_wave"
CMD_TRANSFER_MUSIC: Final = "transfer_music"
CMD_RETURN_MUSIC: Final = "return_music"
CMD_PULL_MUSIC_HERE: Final = "pull_music_here"
CMD_PAUSE: Final = "pause"
CMD_PLAY: Final = "play"
CMD_STOP: Final = "stop"
CMD_NEXT_TRACK: Final = "next_track"
CMD_PREVIOUS_TRACK: Final = "previous_track"
CMD_VOLUME_UP: Final = "volume_up"
CMD_VOLUME_DOWN: Final = "volume_down"
CMD_MUTE: Final = "mute"
CMD_APP_KINOPOISK: Final = "app_kinopoisk"
CMD_APP_YOUTUBE: Final = "app_youtube"
CMD_POWER_ON: Final = "power_on"
CMD_POWER_OFF: Final = "power_off"
CMD_HELP_ALL: Final = "help_all"
CMD_HELP_MUSIC: Final = "help_music"
CMD_HELP_CAMERAS: Final = "help_cameras"
CMD_HELP_TV: Final = "help_tv"

HELP_COMMANDS: Final[tuple[str, ...]] = (
    CMD_HELP_ALL,
    CMD_HELP_MUSIC,
    CMD_HELP_CAMERAS,
    CMD_HELP_TV,
)

ALL_COMMANDS: Final[tuple[str, ...]] = (
    CMD_MY_WAVE,
    CMD_TRANSFER_MUSIC,
    CMD_RETURN_MUSIC,
    CMD_PULL_MUSIC_HERE,
    CMD_PAUSE,
    CMD_PLAY,
    CMD_STOP,
    CMD_NEXT_TRACK,
    CMD_PREVIOUS_TRACK,
    CMD_VOLUME_UP,
    CMD_VOLUME_DOWN,
    CMD_MUTE,
    CMD_APP_KINOPOISK,
    CMD_APP_YOUTUBE,
    CMD_POWER_ON,
    CMD_POWER_OFF,
    CMD_HELP_ALL,
    CMD_HELP_MUSIC,
    CMD_HELP_CAMERAS,
    CMD_HELP_TV,
)

# Power commands are opt-in by default so they don't collide with built-in Alice skills.
DEFAULT_ENABLED_COMMANDS: Final[list[str]] = [
    CMD_MY_WAVE,
    CMD_TRANSFER_MUSIC,
    CMD_RETURN_MUSIC,
    CMD_PULL_MUSIC_HERE,
    CMD_PAUSE,
    CMD_PLAY,
    CMD_STOP,
    CMD_NEXT_TRACK,
    CMD_PREVIOUS_TRACK,
    CMD_VOLUME_UP,
    CMD_VOLUME_DOWN,
    CMD_MUTE,
    CMD_APP_KINOPOISK,
    CMD_APP_YOUTUBE,
    CMD_HELP_ALL,
    CMD_HELP_MUSIC,
    CMD_HELP_CAMERAS,
    CMD_HELP_TV,
]

DEFAULT_INTENT_TEMPLATES: Final[dict[str, dict[str, object]]] = {
    CMD_MY_WAVE: {
        "primary": "Моя волна на телевизоре",
        "extra": [
            "Включи мою волну на телевизоре",
            "Поставь мою волну на телевизоре",
            "Запусти мою волну на телевизоре",
            "Открой мою волну на телевизоре",
            "Включи музыку на телевизоре",
            "Поставь музыку на телевизоре",
            "Включи мою волну на приставке",
            "Поставь мою волну на приставке",
            "Запусти мою волну на приставке",
            "Моя волна на приставке",
            "Моя волна в гостиной",
        ],
    },
    CMD_TRANSFER_MUSIC: {
        "primary": "Перекинь музыку на телевизор",
        "extra": [
            "Переключи музыку на телевизор",
            "Переведи музыку на телевизор",
            "Перенеси музыку на телевизор",
            "Передай музыку на телевизор",
            "Отправь музыку на телевизор",
            "Перекинь на телевизор",
            "Переключи звук на телевизор",
            "Перекинь музыку на приставку",
            "Переключи музыку на приставку",
            "Переведи музыку на приставку",
            "Перекинь на приставку",
        ],
    },
    CMD_RETURN_MUSIC: {
        "primary": "Верни музыку на колонку",
        "extra": [
            "Перекинь музыку на колонку",
            "Переключи музыку на колонку",
            "Верни на колонку",
        ],
    },
    CMD_PULL_MUSIC_HERE: {
        "primary": "Перекинь музыку сюда",
        "extra": [
            "Переключи музыку сюда",
            "Перенеси музыку сюда",
            "Включи это здесь",
        ],
    },
    CMD_PAUSE: {
        "primary": "Пауза на телевизоре",
        "extra": [
            "Поставь паузу на телевизоре",
            "Включи паузу на телевизоре",
            "Сделай паузу на телевизоре",
            "Поставь телевизор на паузу",
            "Поставь на паузу телевизор",
            "Поставь музыку на паузу на телевизоре",
            "Пауза на приставке",
            "Поставь паузу на приставке",
            "Поставь приставку на паузу",
            "Поставь на паузу приставку",
        ],
    },
    CMD_PLAY: {
        "primary": "Продолжи на телевизоре",
        "extra": [
            "Продолжи музыку на телевизоре",
            "Продолжи воспроизведение на телевизоре",
            "Сними телевизор с паузы",
            "Сними с паузы телевизор",
            "Сними паузу на телевизоре",
            "Убери паузу на телевизоре",
            "Включи воспроизведение на телевизоре",
            "Продолжи на приставке",
            "Сними с паузы приставку",
            "Убери паузу на приставке",
        ],
    },
    CMD_STOP: {
        "primary": "Стоп на телевизоре",
        "extra": [
            "Останови телевизор",
            "Останови музыку на телевизоре",
            "Выключи музыку на телевизоре",
            "Останови воспроизведение на телевизоре",
            "Выруби музыку на телевизоре",
            "Стоп на приставке",
            "Останови музыку на приставке",
            "Выключи музыку на приставке",
        ],
    },
    CMD_NEXT_TRACK: {
        "primary": "Следующая песня на телевизоре",
        "extra": [
            "Следующий трек на телевизоре",
            "Включи следующую песню на телевизоре",
            "Поставь следующую песню на телевизоре",
            "Включи следующий трек на телевизоре",
            "Переключи песню на телевизоре",
            "Переключи трек на телевизоре",
            "Дальше на телевизоре",
            "Следующая на телевизоре",
            "Следующая песня на приставке",
            "Следующий трек на приставке",
            "Следующая на приставке",
            "Дальше на приставке",
        ],
    },
    CMD_PREVIOUS_TRACK: {
        "primary": "Предыдущая песня на телевизоре",
        "extra": [
            "Предыдущий трек на телевизоре",
            "Включи предыдущую песню на телевизоре",
            "Поставь предыдущую песню на телевизоре",
            "Верни песню на телевизоре",
            "Предыдущая на телевизоре",
            "Предыдущая песня на приставке",
            "Предыдущий трек на приставке",
            "Предыдущая на приставке",
        ],
    },
    CMD_VOLUME_UP: {
        "primary": "Громче на телевизоре",
        "extra": [
            "Сделай громче на телевизоре",
            "Сделай телевизор громче",
            "Сделай погромче на телевизоре",
            "Погромче на телевизоре",
            "Прибавь громкость на телевизоре",
            "Прибавь звук на телевизоре",
            "Громче на приставке",
            "Сделай громче на приставке",
            "Прибавь громкость на приставке",
        ],
    },
    CMD_VOLUME_DOWN: {
        "primary": "Тише на телевизоре",
        "extra": [
            "Сделай тише на телевизоре",
            "Сделай телевизор тише",
            "Сделай потише на телевизоре",
            "Потише на телевизоре",
            "Убавь громкость на телевизоре",
            "Убавь звук на телевизоре",
            "Тише на приставке",
            "Сделай тише на приставке",
            "Убавь громкость на приставке",
        ],
    },
    CMD_MUTE: {
        "primary": "Без звука на телевизоре",
        "extra": [
            "Выключи звук на телевизоре",
            "Отключи звук на телевизоре",
            "Убери звук на телевизоре",
            "Включи звук на телевизоре",
            "Выруби звук на телевизоре",
            "Без звука на приставке",
            "Выключи звук на приставке",
            "Убери звук на приставке",
        ],
    },
    CMD_APP_KINOPOISK: {
        "primary": "Включи кинопоиск на телевизоре",
        "extra": [
            "Открой кинопоиск на телевизоре",
            "Запусти кинопоиск на телевизоре",
            "Поставь кинопоиск на телевизоре",
            "Кинопоиск на телевизоре",
            "Кинопоиск на приставке",
            "Открой кинопоиск на приставке",
            "Включи кинопоиск на приставке",
        ],
    },
    CMD_APP_YOUTUBE: {
        "primary": "Включи ютуб на телевизоре",
        "extra": [
            "Открой ютуб на телевизоре",
            "Запусти ютуб на телевизоре",
            "Поставь ютуб на телевизоре",
            "Ютуб на телевизоре",
            "Ютуб на приставке",
            "Открой ютуб на приставке",
            "Включи ютуб на приставке",
        ],
    },
    CMD_POWER_ON: {
        "primary": "Включи телевизор в комнате",
        "extra": [
            "Включи приставку",
            "Запусти приставку",
        ],
    },
    CMD_POWER_OFF: {
        "primary": "Выключи телевизор в комнате",
        "extra": [
            "Выключи приставку",
            "Отключи приставку",
        ],
    },
    CMD_HELP_ALL: {
        "primary": "Какие команды есть",
        "extra": [
            "Какие голосовые команды есть",
            "Справка по командам",
            "Напомни команды",
        ],
    },
    CMD_HELP_MUSIC: {
        "primary": "Какие команды управления музыкой есть",
        "extra": [
            "Какие команды для музыки",
            "Команды музыки",
            "Как управлять музыкой",
        ],
    },
    CMD_HELP_CAMERAS: {
        "primary": "Какие команды управления камерами есть",
        "extra": [
            "Какие команды для камер",
            "Команды камер",
            "Как управлять камерами",
        ],
    },
    CMD_HELP_TV: {
        "primary": "Какие команды управления телевизором есть",
        "extra": [
            "Какие команды для телевизора",
            "Команды телевизора",
            "Как управлять телевизором",
        ],
    },
}

# Marker comments for idempotent sync into yandex_intents.yaml
MARKER_BEGIN: Final = "    # BEGIN alice_tv_control"
MARKER_END: Final = "    # END alice_tv_control"

# Platform priority during auto-discovery inside a single area
PLATFORM_PRIORITY: Final[dict[str, int]] = {
    PLATFORM_ANDROID_TV: 100,
    PLATFORM_WEBOSTV: 90,
    "samsungtv": 80,
    "braviatv": 80,
    "apple_tv": 80,
    PLATFORM_GENERIC: 50,
    PLATFORM_MUSIC_ASSISTANT: 20,
}

# Service names
SERVICE_EXECUTE_COMMAND: Final = "execute_command"
SERVICE_EXPORT_INTENTS: Final = "export_yandex_intents"
SERVICE_SYNC_INTENTS: Final = "sync_yandex_intents"
SERVICE_CAMERA_ACTION: Final = "camera_action"
SERVICE_GET_VOICE_HELP: Final = "get_voice_help"

# Internal runtime storage keys inside hass.data[DOMAIN]
DATA_VIEWS_REGISTERED: Final = "_views_registered"
DATA_CAMERA_MANAGER: Final = "_camera_manager"
DATA_SKIP_NEXT_RELOAD: Final = "_skip_next_reload"
DATA_PANEL_REGISTERED: Final = "_panel_registered"

PANEL_URL_PATH: Final = "alice-tv-cameras"

# Frigate / TV Cameras module configuration keys
CONF_CAMERAS_ENABLED: Final = "cameras_enabled"
CONF_FRIGATE_URL: Final = "frigate_url"
CONF_GO2RTC_URL: Final = "go2rtc_url"
CONF_CAMERAS_HIDE_DISABLED: Final = "cameras_hide_disabled"
CONF_CAMERAS_VOICE_RESPONSES: Final = "cameras_voice_responses"
CONF_CAMERAS_APP_URI: Final = "cameras_app_uri"
CONF_CAMERAS_APK_URL: Final = "cameras_apk_url"
CONF_CAMERAS_ALLOW_LAN_NO_AUTH: Final = "cameras_allow_lan_no_auth"
CONF_CAMERAS_ACCESS_TOKEN: Final = "cameras_access_token"
CONF_CAMERAS_PTZ_STEP_SECONDS: Final = "cameras_ptz_step_seconds"
CONF_CAMERAS_ALIASES: Final = "cameras_aliases"
CONF_CAMERAS_PTZ_CONFIG: Final = "cameras_ptz_config"
CONF_CAMERAS_DEFAULT_AREA: Final = "cameras_default_area"
CONF_CAMERAS_FULLSCREEN_QUALITY: Final = "cameras_fullscreen_quality"
CONF_CAMERAS_GRID_MODE: Final = "cameras_grid_mode"
CONF_CAMERAS_GRID_LAYOUT: Final = "cameras_grid_layout"
CONF_CAMERAS_GRID_FPS: Final = "cameras_grid_fps"
CONF_CAMERAS_MAX_LIVE_STREAMS: Final = "cameras_max_live_streams"
CONF_CAMERAS_LIVE_HOLD_SECONDS: Final = "cameras_live_hold_seconds"
CONF_CAMERAS_LIVE_ROTATION_SECONDS: Final = "cameras_live_rotation_seconds"
CONF_CAMERAS_FILL_IDLE_SLOTS: Final = "cameras_fill_idle_slots"
CONF_CAMERAS_SIDEBAR_PANEL: Final = "cameras_sidebar_panel"
CONF_CAMERAS_MOSAIC_URL: Final = "cameras_mosaic_url"

DEFAULT_CAMERAS_ENABLED: Final = False
DEFAULT_FRIGATE_URL: Final = "http://192.168.31.140:5000"
DEFAULT_GO2RTC_URL: Final = "http://192.168.31.140:1984"
DEFAULT_CAMERAS_MOSAIC_URL: Final = "http://192.168.31.140:8095"
DEFAULT_CAMERAS_HIDE_DISABLED: Final = True
DEFAULT_CAMERAS_VOICE_RESPONSES: Final = True
DEFAULT_CAMERAS_APP_URI: Final = "alicecam://open"
DEFAULT_CAMERAS_APK_URL: Final = (
    "https://github.com/XFree/xfree-alice-tv-control/releases/latest/download/alice-tv-cameras.apk"
)
DEFAULT_CAMERAS_ALLOW_LAN_NO_AUTH: Final = True
DEFAULT_CAMERAS_PTZ_STEP_SECONDS: Final = 0.6
DEFAULT_CAMERAS_FULLSCREEN_QUALITY: Final = "main"
DEFAULT_CAMERAS_GRID_MODE: Final = "mosaic"
DEFAULT_CAMERAS_GRID_LAYOUT: Final = "auto"
VALID_GRID_LAYOUTS: Final[tuple[str, ...]] = ("auto", "2x2", "3x2", "3x3", "4x3")
DEFAULT_CAMERAS_GRID_FPS: Final = 2.5
DEFAULT_CAMERAS_MAX_LIVE_STREAMS: Final = 3
DEFAULT_CAMERAS_LIVE_HOLD_SECONDS: Final = 15
DEFAULT_CAMERAS_LIVE_ROTATION_SECONDS: Final = 15
DEFAULT_CAMERAS_FILL_IDLE_SLOTS: Final = True
DEFAULT_CAMERAS_SIDEBAR_PANEL: Final = True

GRID_MODE_ADAPTIVE: Final = "adaptive"
GRID_MODE_WEBRTC: Final = "webrtc"
GRID_MODE_SNAPSHOTS: Final = "snapshots"
GRID_MODE_MOSAIC: Final = "mosaic"

GRID_POLICY_AUTO: Final = "auto"
GRID_POLICY_ALWAYS_LIVE: Final = "always_live"
GRID_POLICY_ALWAYS_SNAPSHOT: Final = "always_snapshot"
VALID_GRID_POLICIES: Final[tuple[str, ...]] = (
    GRID_POLICY_AUTO,
    GRID_POLICY_ALWAYS_LIVE,
    GRID_POLICY_ALWAYS_SNAPSHOT,
)

# Dangerous ASECAM / OEM firmware service presets that must never be exposed in UI/voice
DANGEROUS_ASECAM_PRESETS: Final[frozenset[str]] = frozenset(
    {"preset060", "preset096", "preset253"}
)

# Camera voice action IDs
CAM_ACT_SHOW_GRID: Final = "show_grid"
CAM_ACT_SELECT_CAMERA: Final = "select_camera"
CAM_ACT_CLOSE: Final = "close"
CAM_ACT_NEXT: Final = "next"
CAM_ACT_PREV: Final = "prev"
CAM_ACT_QUALITY: Final = "quality"
CAM_ACT_PTZ_MOVE: Final = "ptz_move"
CAM_ACT_PTZ_STOP: Final = "ptz_stop"
CAM_ACT_PTZ_ZOOM: Final = "ptz_zoom"
CAM_ACT_PTZ_PRESET: Final = "ptz_preset"
CAM_ACT_PTZ_LIST_PRESETS: Final = "ptz_list_presets"
CAM_ACT_PTZ_HOME: Final = "ptz_home"
CAM_ACT_PTZ_TRACK_ON: Final = "ptz_track_on"
CAM_ACT_PTZ_TRACK_OFF: Final = "ptz_track_off"
CAM_ACT_PTZ_HOLD_TOGGLE: Final = "ptz_hold_toggle"
CAM_ACT_REFRESH: Final = "refresh"
CAM_ACT_FOCUS_CAMERA: Final = "focus_camera"
CAM_ACT_CAST_TO_TV: Final = "cast_to_tv"
PTZ_MANUAL_WATCHDOG_SECONDS: Final = 6.0

ALL_CAMERA_ACTIONS: Final[tuple[str, ...]] = (
    CAM_ACT_SHOW_GRID,
    CAM_ACT_SELECT_CAMERA,
    CAM_ACT_CLOSE,
    CAM_ACT_NEXT,
    CAM_ACT_PREV,
    CAM_ACT_QUALITY,
    CAM_ACT_PTZ_MOVE,
    CAM_ACT_PTZ_STOP,
    CAM_ACT_PTZ_ZOOM,
    CAM_ACT_PTZ_PRESET,
    CAM_ACT_PTZ_LIST_PRESETS,
    CAM_ACT_PTZ_HOME,
    CAM_ACT_PTZ_TRACK_ON,
    CAM_ACT_PTZ_TRACK_OFF,
    CAM_ACT_PTZ_HOLD_TOGGLE,
    CAM_ACT_REFRESH,
    CAM_ACT_FOCUS_CAMERA,
    CAM_ACT_CAST_TO_TV,
)

# Default camera aliases (Russian UI names + voice phrase stems)
DEFAULT_CAMERA_ALIASES: Final[dict[str, dict[str, Any]]] = {
    "camera_street_pole": {
        "name": "Столб (улица)",
        "phrases": ["столб", "ворота"],
    },
    "camera_hall": {
        "name": "Гостиная",
        "phrases": ["гостиную", "гостиная"],
    },
    "camera_hallway": {
        "name": "Прихожая",
        "phrases": ["прихожую", "прихожая"],
    },
    "camera_floor2": {
        "name": "Второй этаж",
        "phrases": ["второй этаж", "втором этаже"],
    },
    "camera_feeder": {
        "name": "Кормушка",
        "phrases": ["кормушку", "кормушка"],
    },
    "camera_utility": {
        "name": "Техпомещение",
        "phrases": ["техпомещение", "котельную"],
    },
    "camera_aquarium": {
        "name": "Аквариум",
        "phrases": ["аквариум"],
        "grid_policy": "always_snapshot",
    },
    "camera_entry": {
        "name": "Вход",
        "phrases": ["вход", "крыльцо"],
    },
    "camera_parking_zoom": {
        "name": "Парковка PTZ",
        "phrases": ["парковку", "парковка"],
    },
    "camera_parking_static": {
        "name": "Парковка обзор",
        "phrases": ["парковка обзор"],
    },
    "camera_street": {
        "name": "Улица",
        "phrases": ["улицу", "улица"],
    },
    "camera_terrasa": {
        "name": "Терраса",
        "phrases": ["террасу", "терраса"],
    },
}

# Default PTZ preset mappings & auto-return policies per camera
DEFAULT_CAMERA_PTZ_CONFIG: Final[dict[str, dict[str, Any]]] = {
    "camera_street_pole": {
        "home_preset": "preset002",
        "pre_return_preset": "preset081",
        "auto_return_seconds": 180,
        "whitelist_only": True,
        "track_on_preset": "preset080",
        "track_off_preset": "preset081",
        "presets": [
            {"id": "preset002", "label": "Дом", "role": "home", "voice": ["дом", "домой"]},
            {
                "id": "preset080",
                "label": "Слежение вкл",
                "role": "track_on",
                "voice": ["слежение вкл"],
            },
            {
                "id": "preset081",
                "label": "Слежение выкл",
                "role": "track_off",
                "voice": ["слежение выкл"],
            },
            {"id": "preset090", "label": "ИК авто", "voice": []},
            {"id": "preset088", "label": "ИК вкл", "voice": []},
            {"id": "preset089", "label": "ИК выкл", "voice": []},
            {"id": "preset082", "label": "Сигнальный свет вкл", "voice": []},
            {"id": "preset083", "label": "Сигнальный свет выкл", "voice": []},
            {"id": "preset071", "label": "Круиз", "voice": ["круиз"]},
            {"id": "preset099", "label": "Гориз. скан", "voice": []},
            {"id": "preset062", "label": "Автофокус AF", "voice": []},
            {"id": "preset064", "label": "Zoom AF (KF)", "voice": []},
        ],
    }
}
