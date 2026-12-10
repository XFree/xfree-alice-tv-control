"""Constants and default Russian voice intent templates for Alice TV Control."""

from __future__ import annotations

from typing import Final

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

DEFAULT_DEVICE_ALIASES: Final[list[str]] = ["телевизор", "приставка"]
DEFAULT_TRANSFER_RADIO_MODE: Final = True
DEFAULT_MUTE_DURING_SEEK: Final = True
DEFAULT_WAKE_TV_ON_TRANSFER: Final = True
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
