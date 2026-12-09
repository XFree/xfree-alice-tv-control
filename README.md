# Alice TV Control (HACS / Marketplace Integration)

Покомнатное голосовое управление телевизорами и ТВ-приставками (Android TV, Google TV, LG webOS, Music Assistant) и межкомнатный перенос музыки из Яндекс Станций для Home Assistant.

## Возможности (`v0.5.0`)

- **Автосвязка комнат из коробки:** сканирует `area_registry`, `device_registry` и `entity_registry` Home Assistant и связывает Яндекс Станции с телевизором и Music Assistant плеерами в той же комнате (приоритет AirPlay > DLNA > прочие MA).
- **Поддержка платформ ТВ:**
  - `androidtv_remote` (Android TV / Google TV / slimBOXtv) — `remote.turn_on` (в т.ч. `kpatv://music` для мгновенного старта «Моей волны» в Кинопоиске) и `remote.send_command`;
  - `webostv` (LG webOS) — `webostv.button`, `media_player.select_source`, управление треками и питанием;
  - `music_assistant` — перенос треков в lossless/FLAC через AirPlay/DLNA и автоматический перехват транспортных команд (пауза, стоп, следующий/предыдущий трек);
  - универсальный fallback на `media_player.*`.
- **Бесшовный двусторонний и межкомнатный перенос музыки (`handoff`):**
  - **На ТВ / приставку** (*«Перекинь / Переключи музыку на телевизор»*): точный поиск трека в Music Assistant, выключение `shuffle`, быстрый старт нужного трека с `radio_mode=False`, маскировка `mute → seek → unmute` до точной секунды и фоновое добавление похожих треков (`enqueue="add", radio_mode=True`).
  - **Обратно на колонку** (*«Верни / Перекинь музыку на колонку»*): тихий `playMusic` + `media_seek` для локальных Glagol Станций, либо голосовой лайфхак (`Перемотай трек на ... вперед`) с настраиваемой задержкой `cloud_seek_delay` для облачных колонок (`assumed_state: true`, например IRBIS A).
  - **Межкомнатный перенос и «Перекинь музыку сюда»:** настраиваемые `handoff_rooms` (*«на кухню / из гостиной / в спальню / на телевизор в гостиной»*), белый список источников `pull_source_rooms` (защита детских комнат от перехвата сказок) и голосовое уточнение Алисы, если музыка играет в 2+ комнатах.
- **Полиморфный интерфейс ожидания готовности (`waiters.py`):**
  - `GlagolSpeakerWaiter` — ждёт `state == "playing"` + выход `alice_state` из `SPEAKING/THINKING/BUSY` + обновление `media_title`;
  - `MediaPlayerStateWaiter` — ждёт `state == "playing"` + новый `media_title` + буферный `settle`;
  - `CloudYandexSpeakerWaiter` — адаптивная оценка задержки доставки, озвучки *«Включаю …»* и буферизации для облачных колонок.
- **Комбинаторный генератор фраз и автосинк с УДЯ:** настраиваемые синонимы устройств (`device_aliases`), автонарезка сценариев по ≤ 4 фразы (`TRIGGERS_LIMIT_REACHED`), сервисы `export_yandex_intents` и `sync_yandex_intents`.

## Установка через HACS / Marketplace

1. Выложите папку `plugins/alice_tv_control` как отдельный Git-репозиторий (например, в Forgejo `blue-home/alice-tv-control` с Push Mirror на GitHub).
2. В Home Assistant: **Настройки → Marketplace (HACS) → Добавить пользовательский репозиторий** → категория **Интеграция** → **Установить**.
3. Перезапустите Home Assistant и добавьте интеграцию **Alice TV Control** в *Настройки → Устройства и службы*.

## Сервисы

- `alice_tv_control.execute_command` — выполнить команду (`my_wave`, `transfer_music`, `return_music`, `pull_music_here`, `pause`, `play`, `stop`, `next_track`, `previous_track`, `volume_up`, `volume_down`, `mute`, `app_kinopoisk`, `app_youtube`, `power_on`, `power_off`) по `area_id` или `speaker_entity_id`.
- `alice_tv_control.export_yandex_intents` — вернуть готовый YAML-фрагмент для `yandex_station_intents`.
- `alice_tv_control.sync_yandex_intents` — обновить маркерный блок `# BEGIN alice_tv_control` … `# END alice_tv_control` в `packages/yandex_intents.yaml` и синхронизировать с УДЯ.
