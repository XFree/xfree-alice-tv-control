import { el } from "../ui/primitives.js";

// Построение <select> потоков go2rtc с группировкой потоков камеры и остальных потоков.
export function buildStreamSelect(cam, allGo2rtc, currentVal, onChange) {
  const select = el("select", { class: "ha-input" });
  const camSet = new Set(cam.stream_choices || []);
  if (currentVal && !camSet.has(currentVal) && !(allGo2rtc || []).includes(currentVal)) camSet.add(currentVal);
  const camGroup = el("optgroup", { label: "Потоки этой камеры" });
  Array.from(camSet).forEach((s) => {
    const opt = el("option", { value: s }, s);
    if (s === currentVal) opt.selected = true;
    camGroup.appendChild(opt);
  });
  select.appendChild(camGroup);

  const others = (allGo2rtc || []).filter((s) => !camSet.has(s));
  if (others.length) {
    const otherGroup = el("optgroup", { label: "Все потоки go2rtc" });
    others.forEach((s) => {
      const opt = el("option", { value: s }, s);
      if (s === currentVal) opt.selected = true;
      otherGroup.appendChild(opt);
    });
    select.appendChild(otherGroup);
  }
  select.value = currentVal || "";
  select.addEventListener("change", () => onChange(select.value));
  return select;
}

// Построение <select> для выбора PTZ-пресета (дом / автофокус).
function buildPresetIdSelect(ids, currentVal, emptyLabel, onChange) {
  const select = el("select", { class: "ha-input" });
  select.appendChild(el("option", { value: "" }, emptyLabel));
  const uniq = new Set(ids || []);
  if (currentVal) uniq.add(currentVal);
  Array.from(uniq).forEach((pid) => {
    const opt = el("option", { value: pid }, pid);
    if (pid === currentVal) opt.selected = true;
    select.appendChild(opt);
  });
  select.value = currentVal || "";
  select.addEventListener("change", () => onChange(select.value));
  return select;
}

// Секция серверов Frigate / go2rtc / Mosaic с живой проверкой связи.
export function renderServersSection(g, state, { onProbeServers, onDirty, onRerender }) {
  const mkField = (label, key, placeholder) => {
    const inp = el("input", { type: "url", class: "ha-input", value: g[key] || "", placeholder });
    inp.addEventListener("input", () => { g[key] = inp.value.trim(); onDirty && onDirty(); });
    return el("label", { class: "ha-field" }, [el("span", { class: "ha-label" }, label), inp]);
  };

  const probeBtn = el(
    "button",
    {
      type: "button",
      class: "ha-btn ha-btn-accent",
      onClick: async () => {
        if (!onProbeServers || state.probing) return;
        state.probing = true;
        onRerender();
        try {
          state.probe = await onProbeServers({
            frigate_url: g.frigate_url || "",
            go2rtc_url: g.go2rtc_url || "",
            mosaic_url: g.mosaic_url || "",
          });
        } finally {
          state.probing = false;
          onRerender();
        }
      },
    },
    state.probing ? "Проверка…" : "Проверить связь"
  );

  const statusRow = el("div", { class: "ha-probe-row" });
  if (state.probe) {
    [["Frigate", state.probe.frigate], ["go2rtc", state.probe.go2rtc], ["Mosaic", state.probe.mosaic]].forEach(([name, info]) => {
      if (!info) return;
      statusRow.appendChild(
        el("span", { class: `ha-probe-chip ${info.ok ? "ok" : "err"}` }, `${name}: ${info.detail || (info.ok ? "OK" : "ошибка")}`)
      );
    });
  } else if (g.frigate_error) {
    statusRow.appendChild(el("span", { class: "ha-probe-chip err" }, `Frigate: ${g.frigate_error}`));
  }

  return el("section", { class: "ha-section" }, [
    el("div", { class: "ha-section-head" }, [
      el("div", {}, [
        el("div", { class: "ha-section-title" }, "Серверы и потоки"),
        el("div", { class: "ha-section-sub" }, "URL Frigate NVR, go2rtc и Mosaic Proxy (применяются после «Сохранить и применить»)"),
      ]),
      probeBtn,
    ]),
    el("div", { class: "ha-grid-3" }, [
      mkField("Frigate URL", "frigate_url", "http://192.168.31.140:5000"),
      mkField("go2rtc URL", "go2rtc_url", "http://192.168.31.140:1984"),
      mkField("Mosaic Proxy URL", "mosaic_url", "http://192.168.31.140:8095"),
    ]),
    statusRow.childNodes.length ? statusRow : null,
  ]);
}

// Редактор тегов голосовых алиасов камеры.
export function renderAliasTags(cam, state, { onDirty, onRerender }) {
  if (!Array.isArray(cam.phrases)) cam.phrases = [];
  const focusSel = `[data-alias-input="${cam.camera_id}"]`;
  const chips = cam.phrases.map((phrase, idx) =>
    el("span", { class: "ha-tag" }, [
      phrase,
      el("button", { type: "button", class: "ha-tag-del", title: "Удалить алиас", onClick: () => { cam.phrases.splice(idx, 1); state.focusSelector = focusSel; onDirty && onDirty(); onRerender(); } }, "×"),
    ])
  );

  const addInp = el("input", { type: "text", class: "ha-input ha-tag-input", placeholder: "Добавить алиас (Enter или через запятую)…", dataset: { aliasInput: cam.camera_id } });
  const commit = () => {
    const parts = addInp.value.split(",").map((s) => s.trim()).filter(Boolean);
    if (!parts.length) return;
    const lowSet = new Set(cam.phrases.map((p) => p.toLowerCase()));
    parts.forEach((p) => {
      if (!lowSet.has(p.toLowerCase())) { cam.phrases.push(p); lowSet.add(p.toLowerCase()); }
    });
    addInp.value = "";
    state.focusSelector = focusSel;
    onDirty && onDirty();
    onRerender();
  };
  addInp.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); ev.stopPropagation(); commit(); }
  });

  const fromNameBtn = !cam.phrases.length && cam.name
    ? el("button", {
        type: "button",
        class: "ha-btn ha-btn-sm",
        title: "Добавить имя камеры как первый алиас",
        onClick: () => {
          cam.phrases.push(cam.name.trim().toLowerCase());
          state.focusSelector = focusSel;
          onDirty && onDirty();
          onRerender();
        },
      }, "+ из имени")
    : null;

  return el("div", { class: "ha-field ha-field-full" }, [
    el("span", { class: "ha-label" }, "Голосовые алиасы Алисы (для «Алиса, покажи камеру …»)"),
    el("div", { class: "ha-tags-wrap" }, [...chips, el("div", { class: "ha-tag-adder" }, [addInp, el("button", { type: "button", class: "ha-btn ha-btn-sm", onClick: commit }, "+"), fromNameBtn])]),
  ]);
}

// Секция PTZ и пресетов внутри раскрытой карточки камеры.
export function renderPtzSection(cam, { onDirty, onRerender }) {
  if (!Array.isArray(cam.presets)) cam.presets = [];
  const allPresetIds = Array.from(new Set([...(cam.raw_presets || []), ...cam.presets.map((p) => p.id)].filter(Boolean)));

  const autoRetInp = el("input", { type: "number", min: "0", max: "3600", step: "10", class: "ha-input", value: String(Number(cam.auto_return_seconds || 0)) });
  autoRetInp.addEventListener("input", () => { cam.auto_return_seconds = Math.max(0, Math.min(3600, parseInt(autoRetInp.value, 10) || 0)); onDirty && onDirty(); });

  const presetRows = cam.presets.map((p, idx) => {
    const labelInp = el("input", { type: "text", class: "ha-input", value: p.label || "", placeholder: "Подпись пресета" });
    labelInp.addEventListener("input", () => { p.label = labelInp.value; onDirty && onDirty(); });
    const voiceInp = el("input", { type: "text", class: "ha-input", value: Array.isArray(p.voice) ? p.voice.join(", ") : "", placeholder: "Голосовые фразы через запятую" });
    voiceInp.addEventListener("input", () => { p.voice = voiceInp.value.split(",").map((s) => s.trim()).filter(Boolean); onDirty && onDirty(); });
    const delBtn = el("button", { type: "button", class: "ha-btn ha-btn-sm ha-btn-danger", title: "Убрать пресет из списка", onClick: () => { cam.presets.splice(idx, 1); onDirty && onDirty(); onRerender(); } }, "×");
    return el("div", { class: "ha-preset-row" }, [el("span", { class: "ha-preset-id" }, p.id), labelInp, voiceInp, delBtn]);
  });

  const usedIds = new Set(cam.presets.map((p) => p.id));
  const availToAdd = allPresetIds.filter((pid) => !usedIds.has(pid));
  let addBar = null;
  if (availToAdd.length) {
    const sel = el("select", { class: "ha-input" }, availToAdd.map((pid) => el("option", { value: pid }, pid)));
    const btn = el("button", { type: "button", class: "ha-btn ha-btn-sm", onClick: () => { if (!sel.value) return; cam.presets.push({ id: sel.value, label: sel.value, role: "", voice: [] }); onDirty && onDirty(); onRerender(); } }, "+ Добавить пресет");
    addBar = el("div", { class: "ha-preset-add" }, [sel, btn]);
  }

  return el("div", { class: "ha-ptz-box" }, [
    el("div", { class: "ha-sub-title" }, "PTZ и пресеты"),
    el("div", { class: "ha-grid-3" }, [
      el("label", { class: "ha-field" }, [el("span", { class: "ha-label" }, "Пресет «Дом» (home_preset)"), buildPresetIdSelect(allPresetIds, cam.home_preset || "", "— Не задан —", (v) => { cam.home_preset = v; onDirty && onDirty(); })]),
      el("label", { class: "ha-field" }, [el("span", { class: "ha-label" }, "Пресет автофокуса (AF)"), buildPresetIdSelect(allPresetIds, cam.autofocus_preset || "", "— Авто / ONVIF —", (v) => { cam.autofocus_preset = v; onDirty && onDirty(); })]),
      el("label", { class: "ha-field" }, [el("span", { class: "ha-label" }, "Автовозврат домой (сек, 0 = выкл)"), autoRetInp]),
    ]),
    presetRows.length
      ? el("div", { class: "ha-presets-list" }, [
          el("div", { class: "ha-preset-head" }, [el("span", {}, "ID"), el("span", {}, "Русская подпись"), el("span", {}, "Фразы Алисы (через запятую)"), el("span", {}, "")]),
          ...presetRows,
        ])
      : null,
    addBar,
  ]);
}
