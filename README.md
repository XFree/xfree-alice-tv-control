# Alice TV Control (HACS Integration + Android TV APK)

Покомнатное голосовое управление телевизорами и ТВ-приставками (Android TV, Google TV, LG webOS, Music Assistant), межкомнатный перенос музыки из Яндекс Станций, а также **единая 1-поточная GPU-мозаика камер Frigate на ТВ с голосовым и пультовым PTZ-управлением**.

## Возможности (`v0.7.0`)

### 1. ТВ и музыка (`alice_tv_control`)
- **Автосвязка комнат из коробки:** сканирует `area_registry`, `device_registry` и `entity_registry` Home Assistant и связывает Яндекс Станции с телевизором и Music Assistant плеерами в той же комнате (приоритет AirPlay > DLNA > прочие MA).
- **Поддержка платформ ТВ:** `androidtv_remote`, `webostv`, `music_assistant`, универсальный `media_player.*`.
- **Бесшовный двусторонний и межкомнатный перенос музыки (`handoff`):** точный поиск трека в MA, маскировка `mute → seek → unmute`, обратный возврат на локальные (Glagol) и облачные колонки, межкомнатный перенос (`handoff_rooms`, `pull_source_rooms`).
- **Wake-on-LAN & генератор интентов:** автонарезка сценариев по ≤ 4 фразы (`TRIGGERS_LIMIT_REACHED`), сервисы `export_yandex_intents` и `sync_yandex_intents`.

### 2. Камеры Frigate, GPU Мозаика и PTZ на ТВ
- **1 поток на весь экран (GPU Мозаика):** совместно с прокси [**`xfree-frigate-mosaic-proxy`**](https://github.com/XFree/xfree-frigate-mosaic-proxy) склеивает камеры на стороне NVR в единый WebRTC `ICE-TCP` / `fMP4` поток, снимая ограничение декодеров ТВ-приставок (Amlogic S905W2 и др.). Если прокси не указан или недоступен, интеграция прозрачно работает в режиме быстрых WS-снапшотов (`snapshots`).
- **Пресеты сетки и страницы:** в настройках доступны режимы **`Авто`**, **`2×2`**, **`3×2`**, **`3×3`** и **`4×3`**; лишние камеры автоматически переносятся на следующие страницы (листание кнопками пульта `CH+ / CH-`, с краёв сетки или в шапке `◀ 1/2 ▶`).
- **Мгновенный старт и плавный прогрев:** в первые 1–2 с запуска пайплайна поверх подложки отображается превью с полосой загрузки и статусом `Подкл.`, которое плавно переходит в `LIVE`.
- **Полный экран и PTZ (`Main`/`Sub`):** принудительный `ICE-TCP` WebRTC со счётчиком FPS, безопасные пресеты (блокировка сервисных OEM-пресетов `preset060`/`096`/`253`), таймер автовозврата на домашний пресет, HUD-панель с `Зум +`/`Зум −`/`Дом` для 5-кнопочных пультов и подсветка стрелок при удержании.
- **Встроенная панель HA и настройки с пульта:** боковая панель `/alice-tv-cameras` и полноценный экран `⚙ Настройки` с модальным выбором опций по `OK`.
- **Android TV WebView-киоск APK (`android_tv_app/`):** готовый APK публикуется в каждый релиз GitHub, поддерживает deep-link `alicecam://open?...` и управление с пульта без курсора-мыши.

## Установка через HACS

1. В Home Assistant: **Настройки → HACS → Пользовательские репозитории** → добавьте `https://github.com/XFree/xfree-alice-tv-control` (категория **Интеграция**) → **Установить**.
2. Перезапустите Home Assistant и настройте **Alice TV Control** (*Настройки → Устройства и службы → Настроить → Камеры Frigate, PTZ и ТВ-клиент*).
3. При необходимости разверните прокси мозаики ([`xfree-frigate-mosaic-proxy`](https://github.com/XFree/xfree-frigate-mosaic-proxy)) и укажите его адрес в поле **URL Mosaic GPU Proxy**.
4. Для Android TV скачайте `alice-tv-cameras.apk` со страницы [GitHub Releases](https://github.com/XFree/xfree-alice-tv-control/releases/latest) или соберите локально:
   ```bash
   ./android_tv_app/scripts/build-apk.sh
   ```

## Сервисы

- `alice_tv_control.execute_command` — выполнить ТВ/музыкальную команду по `area_id` или `speaker_entity_id`.
- `alice_tv_control.camera_action` — открыть сетку/камеру или выполнить PTZ-действие (`show_grid`, `select_camera`, `next`, `prev`, `close`, `quality`, `ptz_move`, `ptz_stop`, `ptz_zoom`, `ptz_preset`, `ptz_home`, `ptz_track_on`, `ptz_track_off`, `ptz_hold_toggle`, `refresh`).
- `alice_tv_control.export_yandex_intents` — вернуть готовый YAML-блок фраз для `yandex_station_intents`.
- `alice_tv_control.sync_yandex_intents` — обновить маркерный блок `# BEGIN alice_tv_control` … `# END alice_tv_control` в `packages/yandex_intents.yaml` и синхронизировать с УДЯ.
