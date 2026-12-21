import { el } from "../ui/primitives.js";
import { buildStreamSelect, renderAliasTags, renderPtzSection, renderServersSection } from "./camera-settings-ha-parts.js";

// Карточка одной камеры в Конфигураторе HA.
function renderCameraCard(cam, idx, total, data, state, { onDirty, onRerender }) {
  const expanded = state.expandedId === cam.camera_id;
  const moveCam = (delta) => {
    const target = idx + delta;
    if (target < 0 || target >= data.cameras.length) return;
    const [moved] = data.cameras.splice(idx, 1);
    data.cameras.splice(target, 0, moved);
    data.cameras.forEach((c, i) => { c.order = i; });
    onDirty && onDirty();
    onRerender();
  };

  const phrases = Array.isArray(cam.phrases) ? cam.phrases : [];
  const badges = [];
  if (cam.is_ptz) badges.push(el("span", { class: "ha-badge ha-badge-ptz" }, "PTZ"));
  if (!cam.enabled) badges.push(el("span", { class: "ha-badge ha-badge-off" }, "Выкл во Frigate"));
  if (cam.hidden) badges.push(el("span", { class: "ha-badge ha-badge-hid" }, "Скрыта"));
  badges.push(el("span", { class: `ha-badge ${phrases.length ? "" : "ha-badge-empty"}` }, phrases.length ? `${phrases.length} алиас.` : "нет алиасов"));

  const aliasPreview = phrases.length ? ` · «${phrases.slice(0, 2).join("», «")}${phrases.length > 2 ? "…" : ""}»` : "";
  const head = el("div", { class: "ha-cam-head" }, [
    el("div", { class: "ha-order-btns" }, [
      el("button", { type: "button", class: "ha-icon-btn", disabled: idx === 0, title: "Поднять выше в сетке", onClick: (ev) => { ev.stopPropagation(); moveCam(-1); } }, "▲"),
      el("button", { type: "button", class: "ha-icon-btn", disabled: idx === total - 1, title: "Опустить ниже в сетке", onClick: (ev) => { ev.stopPropagation(); moveCam(1); } }, "▼"),
    ]),
    el("div", { class: "ha-cam-title-wrap", onClick: () => { state.expandedId = expanded ? null : cam.camera_id; onRerender(); } }, [
      el("div", { class: "ha-cam-name" }, cam.name || cam.camera_id),
      el("div", { class: "ha-cam-id" }, `${cam.camera_id} · ${cam.main_stream} / ${cam.sub_stream}${aliasPreview}`),
    ]),
    el("div", { class: "ha-cam-badges" }, badges),
    el("button", {
      type: "button",
      class: `ha-btn ha-btn-sm ${cam.hidden ? "ha-btn-warn" : ""}`,
      title: cam.hidden ? "Показать в сетке" : "Скрыть из сетки",
      onClick: (ev) => { ev.stopPropagation(); cam.hidden = !cam.hidden; onDirty && onDirty(); onRerender(); },
    }, cam.hidden ? "Скрыта" : "Видна"),
    el("button", { type: "button", class: "ha-icon-btn", title: expanded ? "Свернуть" : "Настроить камеру", onClick: () => { state.expandedId = expanded ? null : cam.camera_id; onRerender(); } }, expanded ? "▴" : "▾"),
  ]);

  if (!expanded) return el("div", { class: `ha-cam-card ${cam.hidden ? "is-hidden" : ""}` }, [head]);

  const nameInp = el("input", { type: "text", class: "ha-input", value: cam.name || "", placeholder: "Например: Улица — столб" });
  nameInp.addEventListener("input", () => {
    cam.name = nameInp.value;
    const titleNode = head.querySelector(".ha-cam-name");
    if (titleNode) titleNode.textContent = cam.name || cam.camera_id;
    onDirty && onDirty();
  });

  const qualSel = el("select", { class: "ha-input" }, [
    el("option", { value: "inherit" }, `По умолчанию (${data.general?.fullscreen_quality === "sub" ? "sub" : "main"})`),
    el("option", { value: "main" }, "Высокое (main)"),
    el("option", { value: "sub" }, "Низкое (sub)"),
  ]);
  qualSel.value = cam.default_quality || "inherit";
  qualSel.addEventListener("change", () => { cam.default_quality = qualSel.value; onDirty && onDirty(); });

  const body = el("div", { class: "ha-cam-body" }, [
    el("div", { class: "ha-grid-2" }, [
      el("label", { class: "ha-field" }, [el("span", { class: "ha-label" }, "Отображаемое имя"), nameInp]),
      el("label", { class: "ha-field" }, [el("span", { class: "ha-label" }, "Качество на полном экране"), qualSel]),
    ]),
    renderAliasTags(cam, state, { onDirty, onRerender }),
    el("div", { class: "ha-grid-2" }, [
      el("label", { class: "ha-field" }, [el("span", { class: "ha-label" }, "Основной поток go2rtc (High / main)"), buildStreamSelect(cam, data.go2rtc_streams, cam.main_stream, (v) => { cam.main_stream = v; onDirty && onDirty(); })]),
      el("label", { class: "ha-field" }, [el("span", { class: "ha-label" }, "Обзорный поток go2rtc (Sub / сетка)"), buildStreamSelect(cam, data.go2rtc_streams, cam.sub_stream, (v) => { cam.sub_stream = v; onDirty && onDirty(); })]),
    ]),
    cam.is_ptz ? renderPtzSection(cam, { onDirty, onRerender }) : null,
  ]);

  return el("div", { class: `ha-cam-card expanded ${cam.hidden ? "is-hidden" : ""}` }, [head, body]);
}

// Главный рендерер вкладки «Конфигуратор HA» с сохранением скролла и фокуса.
export function renderHaConfigTab({ container, data, state, onProbeServers, onRefreshCameras, onSyncIntents, onDirty, onToast, onRerender }) {
  const prevScroll = container.scrollTop;
  container.innerHTML = "";
  if (!data) return;
  const g = data.general || {};
  const cameras = Array.isArray(data.cameras) ? data.cameras : [];

  const filterInp = el("input", { type: "search", class: "ha-input ha-search-input", value: state.filter || "", placeholder: "Поиск камеры по имени, ID или алиасу…" });
  filterInp.addEventListener("input", () => { state.filter = filterInp.value; renderCards(); });

  const copyFriendlyNames = async () => {
    const map = {};
    cameras.forEach((c) => { if (c.camera_id && c.name) map[c.camera_id] = c.name; });
    const txt = JSON.stringify(map, null, 2);
    try {
      await navigator.clipboard.writeText(txt);
      onToast && onToast("friendly_names.json скопирован в буфер обмена");
    } catch (_) {
      window.prompt("Скопируйте friendly_names.json для Mosaic Proxy:", txt);
    }
  };

  const toolbar = el("div", { class: "ha-toolbar" }, [
    filterInp,
    el("button", { type: "button", class: "ha-btn", onClick: () => onRefreshCameras && onRefreshCameras() }, "Обновить с Frigate"),
    el("button", { type: "button", class: "ha-btn", onClick: () => onSyncIntents && onSyncIntents() }, "Синхронизировать Алису"),
    el("button", { type: "button", class: "ha-btn", title: "Скопировать JSON имён камер для Mosaic Proxy", onClick: copyFriendlyNames }, "JSON имён (Mosaic)"),
  ]);

  const listWrap = el("div", { class: "ha-cam-list" });
  const renderCards = () => {
    listWrap.innerHTML = "";
    const q = (state.filter || "").trim().toLowerCase();
    const filtered = q
      ? cameras.filter((c) => [c.name, c.camera_id, ...(c.phrases || [])].join(" ").toLowerCase().includes(q))
      : cameras;
    if (!filtered.length) return void listWrap.appendChild(el("div", { class: "ha-empty" }, "Камеры не найдены"));
    filtered.forEach((cam) => listWrap.appendChild(renderCameraCard(cam, cameras.indexOf(cam), cameras.length, data, state, { onDirty, onRerender })));
  };
  renderCards();

  container.appendChild(
    el("div", { class: "ha-config-root" }, [
      renderServersSection(g, state, { onProbeServers, onDirty, onRerender }),
      el("section", { class: "ha-section" }, [
        el("div", { class: "ha-section-head" }, [
          el("div", {}, [
            el("div", { class: "ha-section-title" }, `Камеры Frigate (${cameras.length})`),
            el("div", { class: "ha-section-sub" }, "Имена, голосовые алиасы, порядок в сетке, маппинг go2rtc и PTZ-пресеты"),
          ]),
        ]),
        toolbar,
        listWrap,
      ]),
    ])
  );
  container.scrollTop = prevScroll;
  if (state.focusSelector) {
    const target = container.querySelector(state.focusSelector);
    state.focusSelector = null;
    if (target && typeof target.focus === "function") target.focus();
  }
}
