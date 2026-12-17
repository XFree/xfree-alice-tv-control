import {
  getGridStreamPref,
  getViewProfilePref,
  setGridStreamPref,
  setViewProfilePref,
} from "../core/view-profile.js";

const BOOL_OPTIONS = [
  { value: true, label: "Вкл" },
  { value: false, label: "Выкл" },
];

function optionRow({ label, desc, options, getValue, setValue }) {
  return {
    label,
    desc,
    options,
    getValue,
    setValue,
    value: () => {
      const cur = getValue();
      const found = options.find((o) => o.value === cur);
      return found ? found.label : String(cur ?? "—");
    },
  };
}

function buildGeneralRows(g, ctx = {}) {
  const mode = g.grid_mode === "snapshots" ? "snapshots" : "mosaic";
  const rows = [
    { type: "group", label: "Отображение сетки и потока" },
    optionRow({
      label: "Вид интерфейса (на этом экране)",
      desc: "Хранится локально: ТВ — крупный пульт, Планшет — компактные подписи, Телефон — вертикальный список",
      options: [
        { value: "auto", label: "Авто (по экрану)" },
        { value: "tv", label: "ТВ (крупный пульт)" },
        { value: "tablet", label: "Планшет / Горизонт. телефон" },
        { value: "mobile", label: "Телефон (вертикальный список)" },
      ],
      getValue: () => getViewProfilePref(),
      setValue: (v) => {
        setViewProfilePref(v);
        if (typeof ctx.onViewProfileChange === "function") ctx.onViewProfileChange(v);
      },
    }),
    optionRow({
      label: "Поток сетки (на этом экране)",
      desc: "Локально для устройства: прямой WebRTC всех камер для телефонов/мощных экранов или 1-поточная Мозаика",
      options: [
        { value: "auto", label: "Авто (ТВ → Мозаика, Телефон → WebRTC)" },
        { value: "webrtc", label: "Прямой WebRTC (все камеры · мощные устр.)" },
        { value: "mosaic", label: "GPU Мозаика (1 поток · ТВ-приставки)" },
        { value: "snapshots", label: "Снапшоты (экономичный)" },
      ],
      getValue: () => getGridStreamPref(),
      setValue: (v) => {
        setGridStreamPref(v);
        if (typeof ctx.onViewProfileChange === "function") ctx.onViewProfileChange(v);
      },
    }),
    optionRow({
      label: "Режим сетки камер",
      desc: "Мозаика склеивает камеры на NVR в 1 поток; Снапшоты используются без прокси мозаики",
      options: [
        { value: "mosaic", label: "Мозаика (1 видеопоток · авто)" },
        { value: "snapshots", label: "Снапшоты (фолбэк без прокси)" },
      ],
      getValue: () => mode,
      setValue: (v) => {
        g.grid_mode = v;
      },
    }),
    optionRow({
      label: "Размер сетки камер",
      desc: "При фиксированной сетке лишние камеры переносятся на 2-ю страницу (кнопки CH+/CH- или ◀ ▶)",
      options: [
        { value: "auto", label: "Авто (все на 1 странице)" },
        { value: "2x2", label: "2×2 (4 крупные камеры / стр.)" },
        { value: "3x2", label: "3×2 (6 камер / стр.)" },
        { value: "3x3", label: "3×3 (9 камер / стр.)" },
        { value: "4x3", label: "4×3 (12 камер / стр.)" },
      ],
      getValue: () => g.grid_layout || "auto",
      setValue: (v) => {
        g.grid_layout = v;
      },
    }),
  ];
  if (mode === "snapshots") {
    rows.push(
      optionRow({
        label: "Частота снапшотов",
        desc: "Частота обновления кадров в режиме «Снапшоты» и при прогреве",
        options: [1, 2, 2.5, 3, 5].map((fps) => ({ value: fps, label: `${fps} FPS` })),
        getValue: () => Number(g.grid_fps || 2.5),
        setValue: (v) => {
          g.grid_fps = v;
        },
      })
    );
  }
  rows.push(
    optionRow({
      label: "Раздел «Камеры ТВ» в боковом меню HA",
      desc: "Встроенная панель Home Assistant без всплывающего окна установки APK",
      options: BOOL_OPTIONS,
      getValue: () => g.sidebar_panel !== false,
      setValue: (v) => {
        g.sidebar_panel = Boolean(v);
      },
    }),
    optionRow({
      label: "Качество на полном экране (по умолчанию)",
      desc: "Можно переопределить отдельно для каждой камеры во вкладке «Камеры»",
      options: [
        { value: "main", label: "Высокое (main)" },
        { value: "sub", label: "Низкое (sub)" },
      ],
      getValue: () => (g.fullscreen_quality === "sub" ? "sub" : "main"),
      setValue: (v) => {
        g.fullscreen_quality = v;
      },
    }),
    optionRow({
      label: "Скрывать выключенные во Frigate камеры",
      desc: "Не показывать в сетке камеры с enabled: false",
      options: BOOL_OPTIONS,
      getValue: () => Boolean(g.hide_disabled),
      setValue: (v) => {
        g.hide_disabled = Boolean(v);
      },
    }),
    { type: "group", label: "Алиса и PTZ" },
    optionRow({
      label: "Голосовые ответы Алисы",
      desc: "Подтверждать переключение камер и ошибки через Яндекс Станцию",
      options: BOOL_OPTIONS,
      getValue: () => Boolean(g.voice_responses),
      setValue: (v) => {
        g.voice_responses = Boolean(v);
      },
    }),
    optionRow({
      label: "Шаг поворота/зума PTZ",
      desc: "Длительность короткого шага с пульта, HUD и голосом (меньше = мягче)",
      options: [
        [0.15, "0.15 с (очень мягко)"],
        [0.2, "0.2 с (мягко)"],
        [0.3, "0.3 с (стандарт)"],
        [0.4, "0.4 с"],
        [0.6, "0.6 с"],
        [0.8, "0.8 с"],
        [1.0, "1.0 с"],
      ].map(([value, label]) => ({ value, label })),
      getValue: () => Number(g.ptz_step_seconds || 0.3),
      setValue: (v) => {
        g.ptz_step_seconds = v;
      },
    }),
    optionRow({
      label: "Адаптивный шаг PTZ при зуме",
      desc: "Плавно снижает скорость и шаг поворота пропорционально приближению",
      options: BOOL_OPTIONS,
      getValue: () => g.ptz_zoom_scaling !== false,
      setValue: (v) => {
        g.ptz_zoom_scaling = Boolean(v);
      },
    })
  );
  return rows;
}

function buildCameraRows(data) {
  const g = data.general;
  const rows = [];
  (data.cameras || []).forEach((cam) => {
    const statusTxt = cam.enabled ? (cam.is_ptz ? "вкл · PTZ" : "вкл") : "выкл";
    rows.push({ type: "group", label: `${cam.name} (${cam.camera_id} · ${statusTxt})` });
    rows.push(
      optionRow({
        label: `${cam.name}: качество на полном экране`,
        desc: "По умолчанию берётся из «Общих», либо задаётся индивидуально",
        options: [
          {
            value: "inherit",
            label: `По умолчанию (${g.fullscreen_quality === "sub" ? "sub" : "main"})`,
          },
          { value: "main", label: "Высокое (main)" },
          { value: "sub", label: "Низкое (sub)" },
        ],
        getValue: () => cam.default_quality || "inherit",
        setValue: (v) => {
          cam.default_quality = v;
        },
      })
    );
    const baseChoices =
      cam.stream_choices && cam.stream_choices.length
        ? [...cam.stream_choices]
        : [cam.main_stream, cam.sub_stream].filter(Boolean);
    const mainChoices = baseChoices.includes(cam.main_stream)
      ? baseChoices
      : [cam.main_stream, ...baseChoices].filter(Boolean);
    const subChoices = baseChoices.includes(cam.sub_stream)
      ? baseChoices
      : [cam.sub_stream, ...baseChoices].filter(Boolean);

    rows.push(
      optionRow({
        label: `${cam.name}: основной поток (High)`,
        desc: "Поток go2rtc для высокого качества",
        options: mainChoices.map((s) => ({ value: s, label: s })),
        getValue: () => cam.main_stream,
        setValue: (v) => {
          cam.main_stream = v;
        },
      })
    );
    rows.push(
      optionRow({
        label: `${cam.name}: обзорный поток (Sub)`,
        desc: "Поток go2rtc для сетки WebRTC и низкого качества",
        options: subChoices.map((s) => ({ value: s, label: s })),
        getValue: () => cam.sub_stream,
        setValue: (v) => {
          cam.sub_stream = v;
        },
      })
    );
    if (cam.is_ptz) {
      rows.push(
        optionRow({
          label: `${cam.name}: автовозврат домой`,
          desc: cam.home_preset
            ? `Пресет возврата: ${cam.home_preset}`
            : "Задайте home_preset при необходимости",
          options: [0, 60, 120, 180, 300].map((s) => ({
            value: s,
            label: s > 0 ? `${s} с` : "Выкл",
          })),
          getValue: () => Number(cam.auto_return_seconds || 0),
          setValue: (v) => {
            cam.auto_return_seconds = v;
          },
        })
      );
    }
  });
  return rows;
}

function buildAppRows(data, ctx) {
  const g = data.general;
  const areas = Array.isArray(data.areas) ? data.areas : [];
  const areaOptions = areas.map((a) => ({
    value: a.area_id,
    label: `${a.name} (${a.area_id})`,
  }));
  if (!areaOptions.some((o) => o.value === g.area_id)) {
    areaOptions.unshift({ value: g.area_id, label: g.area_id });
  }
  return [
    { type: "group", label: "Привязка комнаты и команды" },
    optionRow({
      label: "Текущая комната экрана",
      desc: "К какой комнате HA привязан этот телевизор / приставка",
      options: areaOptions,
      getValue: () => g.area_id,
      setValue: (v) => {
        g.area_id = v;
      },
    }),
    {
      label: "Синхронизировать фразы Алисы (yandex_intents.yaml)",
      desc: "Обновить сценарии УДЯ после добавления новых камер во Frigate",
      value: () => "Выполнить",
      run: () => ctx.onSyncIntents(),
    },
    {
      label: "Обновить список камер с Frigate NVR",
      desc: "Перечитать /api/config и ONVIF PTZ с NVR",
      value: () => "Обновить",
      run: () => ctx.onRefreshCameras(),
    },
    {
      label: ctx.isNative ? "Настройки подключения Android TV APK" : "Скачать / установить Android TV APK",
      desc: ctx.isNative
        ? "Открыть диалог URL HA / комнаты / токена"
        : "Установить приложение для пульта и запуска Алисой",
      value: () => (ctx.isNative ? "Открыть" : "Скачать"),
      run: () => ctx.onApkAction(),
    },
  ];
}

function buildTransportHelpRows(ti) {
  if (!ti || typeof ti !== "object") return [];
  const tr = ti.transports || {};
  const fmtChain = (arr) =>
    (Array.isArray(arr) ? arr : ["webrtc", "mp4"])
      .map((x) => (x === "mp4" ? "fMP4" : "WebRTC"))
      .concat(["Фото"])
      .join(" → ");
  const cands = Array.isArray(ti.frigate_webrtc_candidates) && ti.frigate_webrtc_candidates.length
    ? ti.frigate_webrtc_candidates.join(", ")
    : "не заданы";
  const mosaicModeMap = {
    frigate_go2rtc: "через Frigate go2rtc (порт 8555)",
    embedded_stun: "встроенный STUN (порт 8557)",
    external_ip: "внешний IP мозаики",
    lan_only: "только LAN (по LTE — 1 поток fMP4)",
  };
  return [
    { type: "group", label: "Алгоритм подбора оптимального потока" },
    {
      label: "Текущее подключение",
      desc: "Определяется автоматически по заголовкам прокси и IP клиента",
      value: () => (ti.is_external ? "Внешняя сеть (LTE / Proxy)" : "Локальная сеть (LAN)"),
    },
    {
      label: "Камеры Frigate (портрет и полный экран)",
      desc: `Внешний WebRTC: ${ti.frigate_external_webrtc ? "да" : "нет"} · candidates: ${cands}`,
      value: () => fmtChain(tr.camera),
    },
    {
      label: "GPU Мозаика (альбомная сетка)",
      desc: `Режим WebRTC: ${mosaicModeMap[ti.mosaic_webrtc_mode] || ti.mosaic_webrtc_mode || "только LAN"}`,
      value: () => fmtChain(tr.mosaic),
    },
    {
      label: "Как включить внешний WebRTC",
      desc: "Frigate: задайте go2rtc.webrtc.candidates (например stun:8555) и пробросьте порт 8555. Mosaic Proxy: включите frigate_webrtc_relay (без новых портов через Frigate) или webrtc_stun + порт 8557. Без этого по LTE идёт общий поток fMP4.",
      value: () => "Схема",
    },
  ];
}

const PTZ_HELP_ITEMS = [
  ["Вход и выход из PTZ", "На полном экране PTZ-камеры", "OK / Back"],
  ["Поворот камеры", "Короткое нажатие — шаг, удержание — плавно", "▲ ▼ ◀ ▶"],
  ["Зум или ручной фокус", "Серые кнопки вверх/вниз на пульте Ugoos", "CH+ / CH-"],
  ["Переключить Зум ↔ Фокус", "Для камер с поддержкой ONVIF-фокуса (столб)", "⏯ / Жёлтая"],
  ["Удержание автовозврата", "Короткое — пауза/возобновление; долгое — настройки APK", "Menu (≡)"],
  ["Пресеты и возврат домой", "▼ вне PTZ — список; 1–9 — пресет, 0 — дом", "▼ / 1–9 / 0"],
];

function buildHelpRows(data) {
  const ptzRows = [
    { type: "group", label: "Управление PTZ с пульта" },
    ...PTZ_HELP_ITEMS.map(([label, desc, key]) => ({ label, desc, value: () => key })),
  ];
  const rows = [...ptzRows, ...buildTransportHelpRows(data.transport_info)];
  const cats = Array.isArray(data.voice_help) ? data.voice_help : [];
  if (!cats.length) {
    if (!rows.length) rows.push({ type: "group", label: "Справочник голосовых команд пока пуст" });
    return rows;
  }
  cats.forEach((cat) => {
    rows.push({ type: "group", label: cat.title || cat.id });
    const items = Array.isArray(cat.items) ? cat.items : [];
    if (!items.length && cat.spoken_text) {
      rows.push({ label: "Статус", desc: cat.spoken_text, value: () => "—" });
      return;
    }
    items.forEach((item) => {
      const phrases = Array.isArray(item.phrases) ? item.phrases : [];
      rows.push({
        label: item.label || "",
        desc: phrases.join(" · "),
        value: () => (phrases[0] ? `«${phrases[0]}»` : "—"),
      });
    });
  });
  return rows;
}

export function buildSettingsRows(tab, data, ctx) {
  if (!data) return [];
  if (tab === "general") return buildGeneralRows(data.general, ctx);
  if (tab === "cameras") return buildCameraRows(data);
  if (tab === "app") return buildAppRows(data, ctx);
  if (tab === "help") return buildHelpRows(data);
  return [];
}
