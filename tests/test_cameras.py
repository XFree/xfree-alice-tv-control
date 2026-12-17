"""Unit tests for Frigate camera parsing, PTZ presets, voice matching, and LAN auth."""

from __future__ import annotations

import importlib.util
import re
import sys
import types
from pathlib import Path

import yaml

PKG_DIR = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "alice_tv_control"
)


def _load_submodule(name: str):
    pkg_name = "alice_tv_control_pkg"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(PKG_DIR)]  # type: ignore[attr-defined]
        sys.modules[pkg_name] = pkg
    full = f"{pkg_name}.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PKG_DIR / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


const = _load_submodule("const")
router = _load_submodule("router")
cameras = _load_submodule("cameras")


SAMPLE_FRIGATE_CONFIG = {
    "cameras": {
        "camera_street_pole": {
            "enabled": True,
            "live": {
                "streams": {
                    "Высокое качество": "camera_street_pole",
                    "Низкое качество": "camera_street_pole_sub",
                }
            },
        },
        "camera_hall": {
            "enabled": True,
            "live": {
                "streams": {
                    "Высокое качество": "camera_hall",
                    "Низкое качество": "camera_hall_sub",
                }
            },
        },
        "camera_aquarium": {
            "enabled": True,
            "live": {"streams": {"Высокое качество": "camera_aquarium"}},
        },
        "camera_entry": {
            "enabled": False,
            "live": {
                "streams": {
                    "Высокое качество": "camera_entry",
                    "Низкое качество": "camera_camera_entry_sub",
                }
            },
        },
    }
}

SAMPLE_PTZ_INFO = {
    "camera_street_pole": {
        "features": ["pt", "zoom", "pt-r", "zoom-r", "zoom-a", "focus"],
        "presets": [f"preset{i:03d}" for i in range(1, 257)],
    },
    "camera_hall": {
        "features": ["pt", "pt-r"],
        "presets": [f"preset{i}" for i in range(1, 9)],
    },
}

SAMPLE_ALIASES = {
    "camera_street_pole": {"name": "Столб (улица)", "phrases": ["столб", "ворота"]},
    "camera_hall": {"name": "Гостиная", "phrases": ["гостиную", "гостиная"]},
    "camera_aquarium": {"name": "Аквариум", "phrases": ["аквариум"], "grid_policy": "always_snapshot"},
}

SAMPLE_PTZ_CONFIG = {
    "camera_street_pole": {
        "home_preset": "preset002",
        "pre_return_preset": "preset081",
        "auto_return_seconds": 180,
        "whitelist_only": True,
        "track_on_preset": "preset080",
        "track_off_preset": "preset081",
        "presets": [
            {"id": "preset002", "label": "Дом", "role": "home", "voice": ["дом", "домой"]},
            {"id": "preset080", "label": "Слежение вкл", "role": "track_on", "voice": ["слежение вкл"]},
            {"id": "preset081", "label": "Слежение выкл", "role": "track_off", "voice": ["слежение выкл"]},
            {"id": "preset071", "label": "Круиз", "voice": ["круиз"]},
        ],
    }
}


def test_parse_frigate_cameras_hide_disabled_and_whitelist() -> None:
    recs = cameras.parse_frigate_cameras(
        SAMPLE_FRIGATE_CONFIG,
        SAMPLE_PTZ_INFO,
        hide_disabled=True,
        aliases_cfg=SAMPLE_ALIASES,
        ptz_cfg=SAMPLE_PTZ_CONFIG,
    )
    ids = [r.camera_id for r in recs]
    assert "camera_entry" not in ids
    assert set(ids) == {"camera_street_pole", "camera_hall", "camera_aquarium"}

    pole = next(r for r in recs if r.camera_id == "camera_street_pole")
    assert pole.name == "Столб (улица)"
    assert pole.main_stream == "camera_street_pole"
    assert pole.sub_stream == "camera_street_pole_sub"
    assert pole.ptz.has_pt is True
    assert pole.ptz.has_zoom is True
    assert pole.ptz.home_preset == "preset002"
    assert pole.ptz.pre_return_preset == "preset081"
    assert pole.ptz.auto_return_seconds == 180

    pole_preset_ids = {p.id for p in pole.ptz.presets}
    assert "preset002" in pole_preset_ids
    assert "preset080" in pole_preset_ids
    # Dangerous ASECAM firmware resets/clears must never appear
    assert not (pole_preset_ids & const.DANGEROUS_ASECAM_PRESETS)
    assert len(pole.ptz.presets) < 20  # whitelisted, not raw 256 dump

    hall = next(r for r in recs if r.camera_id == "camera_hall")
    assert hall.ptz.has_pt is True
    assert hall.ptz.has_zoom is False
    assert [p.id for p in hall.ptz.presets] == [f"preset{i}" for i in range(1, 9)]

    aq = next(r for r in recs if r.camera_id == "camera_aquarium")
    assert aq.main_stream == "camera_aquarium"
    assert aq.sub_stream == "camera_aquarium"
    assert aq.ptz.is_ptz is False


def test_parse_frigate_cameras_show_disabled_at_end() -> None:
    recs = cameras.parse_frigate_cameras(
        SAMPLE_FRIGATE_CONFIG,
        SAMPLE_PTZ_INFO,
        hide_disabled=False,
    )
    assert recs[-1].camera_id == "camera_entry"
    assert recs[-1].enabled is False
    assert recs[-1].sub_stream == "camera_camera_entry_sub"


def test_build_camera_intent_scenarios_respects_yandex_4_phrase_limit() -> None:
    recs = cameras.parse_frigate_cameras(
        SAMPLE_FRIGATE_CONFIG,
        SAMPLE_PTZ_INFO,
        hide_disabled=True,
        aliases_cfg=SAMPLE_ALIASES,
        ptz_cfg=SAMPLE_PTZ_CONFIG,
    )
    scenarios = cameras.build_camera_intent_scenarios(recs)
    assert scenarios
    for sc in scenarios:
        assert 1 + len(sc.extra) <= 4

    # Render inside yandex_intents.yaml block and validate YAML + <=3 extra_phrases
    extra_pairs = [(sc.primary, sc.extra) for sc in scenarios]
    block = router.render_yandex_intents_block(extra_scenarios=extra_pairs)
    parsed = yaml.safe_load("yandex_station_intents:\n  intents:\n" + block)
    intents = parsed["yandex_station_intents"]["intents"]
    assert "Покажи камеры" in intents
    assert "Покажи столб" in intents
    assert "Камеру влево" in intents
    for _, body in intents.items():
        if body and "extra_phrases" in body:
            assert len(body["extra_phrases"]) <= 3


def test_match_camera_voice_commands() -> None:
    recs = cameras.parse_frigate_cameras(
        SAMPLE_FRIGATE_CONFIG,
        SAMPLE_PTZ_INFO,
        hide_disabled=True,
        aliases_cfg=SAMPLE_ALIASES,
        ptz_cfg=SAMPLE_PTZ_CONFIG,
    )
    scenarios = cameras.build_camera_intent_scenarios(recs)

    m_grid = cameras.match_camera_voice_command("  открой   камеры ", scenarios)
    assert m_grid and m_grid.action == const.CAM_ACT_SHOW_GRID

    m_pole = cameras.match_camera_voice_command("Покажи ворота", scenarios)
    assert m_pole and m_pole.action == const.CAM_ACT_SELECT_CAMERA
    assert m_pole.camera_id == "camera_street_pole"

    m_left = cameras.match_camera_voice_command("Поверни влево", scenarios)
    assert m_left and m_left.action == const.CAM_ACT_PTZ_MOVE and m_left.argument == "left"

    m_home = cameras.match_camera_voice_command("Камеру домой", scenarios)
    assert m_home and m_home.action == const.CAM_ACT_PTZ_HOME

    m_track = cameras.match_camera_voice_command("Включи слежение", scenarios)
    assert m_track and m_track.action == const.CAM_ACT_PTZ_TRACK_ON

    m_cruise = cameras.match_camera_voice_command("Включи круиз", scenarios)
    assert m_cruise and m_cruise.action == const.CAM_ACT_PTZ_PRESET
    assert m_cruise.camera_id == "camera_street_pole"
    assert m_cruise.argument == "preset071"


def test_lan_and_token_authorization() -> None:
    assert cameras.is_authorized_request("192.168.31.104", None, "secret", allow_lan_no_auth=True)
    assert cameras.is_authorized_request("127.0.0.1", None, "secret", allow_lan_no_auth=True)
    assert cameras.is_authorized_request("::ffff:192.168.31.30", None, "secret", allow_lan_no_auth=True)
    assert not cameras.is_authorized_request("8.8.8.8", None, "secret", allow_lan_no_auth=True)
    assert not cameras.is_authorized_request("8.8.8.8", "wrong", "secret", allow_lan_no_auth=True)
    assert cameras.is_authorized_request("8.8.8.8", "secret", "secret", allow_lan_no_auth=True)
    assert not cameras.is_authorized_request("192.168.31.104", None, "secret", allow_lan_no_auth=False)
    assert cameras.is_authorized_request("192.168.31.104", "secret", "secret", allow_lan_no_auth=False)
    assert not cameras.is_authorized_request(
        "127.0.0.1",
        None,
        "secret",
        allow_lan_no_auth=True,
        headers={"X-Forwarded-For": "8.8.8.8"},
    )


def test_voice_replies_and_deep_link() -> None:
    assert cameras.format_camera_voice_reply(const.CAM_ACT_SHOW_GRID) == "Открываю камеры"
    assert (
        cameras.format_camera_voice_reply(const.CAM_ACT_SELECT_CAMERA, camera_name="Столб")
        == "Показываю Столб"
    )
    assert (
        cameras.format_camera_voice_reply(const.CAM_ACT_PTZ_HOME, error="Эта камера не поворотная")
        == "Эта камера не поворотная"
    )
    uri = cameras.build_deep_link(
        "alicecam://open",
        ha_url="http://192.168.31.30:8123/",
        area_id="gostinaia",
        camera_id="camera_street_pole",
    )
    assert uri.startswith("alicecam://open?")
    assert "ha_url=http%3A%2F%2F192.168.31.30%3A8123" in uri
    assert "area=gostinaia" in uri
    assert "camera=camera_street_pole" in uri


def test_per_camera_quality_and_stream_overrides() -> None:
    st = cameras.RoomViewerState(area_id="gostinaia")
    assert st.quality == "main"

    recs = cameras.parse_frigate_cameras(
        SAMPLE_FRIGATE_CONFIG,
        SAMPLE_PTZ_INFO,
        hide_disabled=True,
        default_fullscreen_quality="main",
        aliases_cfg={
            "camera_hall": {
                "name": "Гостиная HD",
                "phrases": ["гостиную"],
                "default_quality": "sub",
                "main_stream": "camera_hall_custom_hd",
                "sub_stream": "camera_hall_custom_sd",
            }
        },
    )
    pole = next(r for r in recs if r.camera_id == "camera_street_pole")
    assert pole.default_quality == "main"
    assert pole.streams == {
        "Высокое качество": "camera_street_pole",
        "Низкое качество": "camera_street_pole_sub",
    }

    hall = next(r for r in recs if r.camera_id == "camera_hall")
    assert hall.name == "Гостиная HD"
    assert hall.default_quality == "sub"
    assert hall.main_stream == "camera_hall_custom_hd"
    assert hall.sub_stream == "camera_hall_custom_sd"


def test_normalize_grid_mode_and_merge_settings() -> None:
    assert cameras.normalize_grid_mode(None) == "mosaic"
    assert cameras.normalize_grid_mode("adaptive") == "mosaic"
    assert cameras.normalize_grid_mode("webrtc") == "mosaic"
    assert cameras.normalize_grid_mode("webrtc_sub") == "mosaic"
    assert cameras.normalize_grid_mode("fast_snapshots") == "snapshots"
    assert cameras.normalize_grid_mode("eco_snapshots") == "snapshots"
    assert cameras.normalize_grid_mode("snapshots") == "snapshots"
    assert cameras.normalize_grid_mode("mosaic") == "mosaic"
    assert cameras.normalize_grid_mode("gpu_mosaic") == "mosaic"

    assert cameras.normalize_grid_layout(None) == "auto"
    assert cameras.normalize_grid_layout("3X2") == "3x2"
    assert cameras.normalize_grid_layout("2x2") == "2x2"
    assert cameras.normalize_grid_layout("invalid") == "auto"

    recs = cameras.parse_frigate_cameras(
        SAMPLE_FRIGATE_CONFIG,
        SAMPLE_PTZ_INFO,
        aliases_cfg=SAMPLE_ALIASES,
        ptz_cfg=SAMPLE_PTZ_CONFIG,
    )
    base_opts = {
        const.CONF_CAMERAS_GRID_MODE: "snapshots",
        const.CONF_CAMERAS_FULLSCREEN_QUALITY: "main",
        const.CONF_CAMERAS_ALIASES: SAMPLE_ALIASES,
        const.CONF_CAMERAS_PTZ_CONFIG: SAMPLE_PTZ_CONFIG,
    }
    merged = cameras.merge_settings_into_options(
        base_opts,
        {
            "general": {
                "grid_mode": "adaptive",
                "grid_layout": "3x2",
                "grid_fps": 3.0,
                "max_live_streams": 4,
                "live_hold_seconds": 25,
                "live_rotation_seconds": 20,
                "fill_idle_slots": False,
                "sidebar_panel": False,
                "fullscreen_quality": "sub",
                "hide_disabled": False,
                "voice_responses": False,
                "ptz_step_seconds": 0.8,
                "default_area": "nasha_komnata",
            },
            "cameras": [
                {
                    "camera_id": "camera_hall",
                    "default_quality": "main",
                    "main_stream": "camera_hall",
                    "sub_stream": "camera_hall_sub",
                    "grid_policy": "always_live",
                    "auto_return_seconds": 60,
                    "home_preset": "preset1",
                },
                {
                    "camera_id": "camera_street_pole",
                    "default_quality": "inherit",
                    "grid_policy": "auto",
                    "home_preset": "preset096",  # dangerous ASECAM factory reset must be ignored!
                    "auto_return_seconds": 120,
                },
            ],
        },
        known_cameras=recs,
    )
    assert merged[const.CONF_CAMERAS_GRID_MODE] == "mosaic"
    assert merged[const.CONF_CAMERAS_GRID_LAYOUT] == "3x2"
    assert merged[const.CONF_CAMERAS_GRID_FPS] == 3.0
    assert merged[const.CONF_CAMERAS_MAX_LIVE_STREAMS] == 4
    assert merged[const.CONF_CAMERAS_LIVE_HOLD_SECONDS] == 25
    assert merged[const.CONF_CAMERAS_LIVE_ROTATION_SECONDS] == 20
    assert merged[const.CONF_CAMERAS_FILL_IDLE_SLOTS] is False
    assert merged[const.CONF_CAMERAS_SIDEBAR_PANEL] is False
    assert merged[const.CONF_CAMERAS_FULLSCREEN_QUALITY] == "sub"
    assert merged[const.CONF_CAMERAS_HIDE_DISABLED] is False
    assert merged[const.CONF_CAMERAS_VOICE_RESPONSES] is False
    assert merged[const.CONF_CAMERAS_PTZ_STEP_SECONDS] == 0.8
    assert merged[const.CONF_CAMERAS_DEFAULT_AREA] == "nasha_komnata"

    hall_alias = merged[const.CONF_CAMERAS_ALIASES]["camera_hall"]
    assert hall_alias["default_quality"] == "main"
    assert hall_alias["main_stream"] == "camera_hall"
    assert hall_alias["grid_policy"] == "always_live"
    assert merged[const.CONF_CAMERAS_PTZ_CONFIG]["camera_hall"]["auto_return_seconds"] == 60
    assert merged[const.CONF_CAMERAS_PTZ_CONFIG]["camera_hall"]["home_preset"] == "preset1"

    pole_alias = merged[const.CONF_CAMERAS_ALIASES]["camera_street_pole"]
    assert "default_quality" not in pole_alias
    assert pole_alias["grid_policy"] == "auto"
    # Dangerous preset096 did NOT overwrite safe home_preset preset002
    assert merged[const.CONF_CAMERAS_PTZ_CONFIG]["camera_street_pole"]["home_preset"] == "preset002"
    assert merged[const.CONF_CAMERAS_PTZ_CONFIG]["camera_street_pole"]["auto_return_seconds"] == 120


def _make_cam(
    cid: str,
    *,
    grid_policy: str = "auto",
    detect_enabled: bool = True,
    motion_enabled: bool = True,
    enabled: bool = True,
) -> cameras.CameraRecord:
    return cameras.CameraRecord(
        camera_id=cid,
        entity_id=f"camera.{cid}",
        name=cid,
        enabled=enabled,
        main_stream=cid,
        sub_stream=f"{cid}_sub",
        ptz=cameras.CameraPtzInfo(),
        grid_policy=grid_policy,
        detect_enabled=detect_enabled,
        motion_enabled=motion_enabled,
    )


def test_adaptive_grid_scheduler_priorities_hold_and_rotation() -> None:
    cams = [
        _make_cam("cam_pin", grid_policy="always_live"),
        _make_cam("cam_fish", grid_policy="always_snapshot"),
        _make_cam("cam_nomotion", detect_enabled=False, motion_enabled=False),
        _make_cam("cam_motion_only", detect_enabled=False, motion_enabled=True),
        _make_cam("cam_a"),
        _make_cam("cam_b"),
        _make_cam("cam_c"),
        _make_cam("cam_d"),
    ]
    now = 100.0
    signals = {
        "cam_fish": cameras.CameraActivitySignal(
            object_active=True, object_last_changed=now, motion_active=True, motion_last_changed=now
        ),
        "cam_nomotion": cameras.CameraActivitySignal(
            object_active=False, motion_active=True, motion_last_changed=now
        ),
        "cam_motion_only": cameras.CameraActivitySignal(
            object_active=False, motion_active=True, motion_last_changed=now
        ),
        "cam_a": cameras.CameraActivitySignal(
            object_active=False, object_last_changed=now - 5.0, motion_active=False
        ),
        "cam_b": cameras.CameraActivitySignal(
            object_active=True, object_last_changed=now - 1.0
        ),
        "cam_c": cameras.CameraActivitySignal(
            motion_active=True, motion_last_changed=now
        ),
        "cam_d": cameras.CameraActivitySignal(),
    }

    # max_live=3: cam_pin (always_live), cam_b (active object), cam_a (object hold <=15s).
    # cam_fish excluded by always_snapshot, cam_nomotion ignored for motion because motion_enabled=False.
    sel, reasons = cameras.select_live_grid_cameras(
        cams, signals, now=now, max_live=3, hold_seconds=15.0, rotation_seconds=15.0
    )
    assert sel == ["cam_pin", "cam_b", "cam_a"]
    assert reasons == {"cam_pin": "always_live", "cam_b": "object", "cam_a": "object"}

    # After object hold expires on cam_a (now + 20s -> elapsed 25s > 15s), active motion on cam_motion_only takes slot 3
    sel2, reasons2 = cameras.select_live_grid_cameras(
        cams, signals, now=now + 20.0, max_live=3, hold_seconds=15.0, rotation_seconds=15.0
    )
    assert sel2 == ["cam_pin", "cam_b", "cam_motion_only"]
    assert reasons2 == {"cam_pin": "always_live", "cam_b": "object", "cam_motion_only": "motion"}

    # Simultaneous active objects exceeding cap rotate cleanly every rotation_seconds
    overflow_cams = [_make_cam(f"c{i}") for i in range(4)]
    overflow_sigs = {f"c{i}": cameras.CameraActivitySignal(object_active=True, object_last_changed=100.0) for i in range(4)}
    s0, _ = cameras.select_live_grid_cameras(
        overflow_cams, overflow_sigs, now=0.0, max_live=2, rotation_seconds=15.0
    )
    s1, _ = cameras.select_live_grid_cameras(
        overflow_cams, overflow_sigs, now=15.0, max_live=2, rotation_seconds=15.0
    )
    s2, _ = cameras.select_live_grid_cameras(
        overflow_cams, overflow_sigs, now=30.0, max_live=2, rotation_seconds=15.0
    )
    assert s0 == ["c0", "c1"]
    assert s1 == ["c1", "c2"]
    assert s2 == ["c2", "c3"]

    # Idle slots: fill_idle_slots=False keeps only pinned/active; fill_idle_slots=True prioritizes focused_camera_id
    idle_sel_off, _ = cameras.select_live_grid_cameras(
        overflow_cams, {}, now=50.0, max_live=2, fill_idle_slots=False
    )
    assert idle_sel_off == []
    idle_sel_focus, idle_reasons = cameras.select_live_grid_cameras(
        overflow_cams, {}, now=50.0, max_live=2, fill_idle_slots=True, focused_camera_id="c3"
    )
    assert idle_sel_focus == ["c3", "c0"]
    assert idle_reasons == {"c3": "idle", "c0": "idle"}


def test_frontend_web_components_design_budget() -> None:
    frontend_dir = (
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "alice_tv_control"
        / "frontend"
    )
    assert not (frontend_dir / "tv_cameras.js").exists(), "legacy monolith tv_cameras.js must be removed"

    html = (frontend_dir / "tv_cameras.html").read_text(encoding="utf-8")
    assert 'type="module"' in html
    assert "/api/alice_tv_control/tv/assets/app.js" in html
    assert "<alice-camera-app></alice-camera-app>" in html

    js_files = sorted(frontend_dir.rglob("*.js"))
    assert len(js_files) >= 11
    for jf in js_files:
        lines = jf.read_text(encoding="utf-8").splitlines()
        assert len(lines) <= 400, f"{jf.relative_to(frontend_dir)} has {len(lines)} lines (max 400)"

    expected_tags = {
        frontend_dir / "app.js": 'defineElement("alice-camera-app"',
        frontend_dir / "components" / "camera-grid.js": 'defineElement("alice-camera-grid"',
        frontend_dir / "components" / "camera-fullscreen.js": 'defineElement("alice-camera-fullscreen"',
        frontend_dir / "components" / "camera-settings.js": 'defineElement("alice-camera-settings"',
        frontend_dir / "components" / "install-prompt.js": 'defineElement("alice-install-prompt"',
    }
    for path, marker in expected_tags.items():
        assert marker in path.read_text(encoding="utf-8"), f"Missing {marker} in {path.name}"


def test_fullscreen_css_overlay_stacking_context() -> None:
    css = (
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "alice_tv_control"
        / "frontend"
        / "tv_cameras.css"
    ).read_text(encoding="utf-8")

    def _extract_z(selector: str) -> int:
        m = re.search(rf"(?:^|\n){re.escape(selector)}\s*\{{([^}}]*)\}}", css)
        assert m, f"Missing CSS rule for {selector}"
        zm = re.search(r"z-index:\s*(\d+)\s*;", m.group(1))
        assert zm, f"Missing numeric z-index in {selector}"
        return int(zm.group(1))

    z_stage = _extract_z(".video-stage")
    z_ptz = _extract_z(".ptz-crosshair")
    z_hud = _extract_z(".fs-hud")
    assert z_ptz > z_stage, f".ptz-crosshair ({z_ptz}) must stack above .video-stage ({z_stage})"
    assert z_hud > z_ptz, f".fs-hud ({z_hud}) must stack above .ptz-crosshair ({z_ptz})"


def test_fullscreen_tap_hud_wake_and_dimmed_pointer_events() -> None:
    fe_dir = (
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "alice_tv_control"
        / "frontend"
    )
    css = (fe_dir / "tv_cameras.css").read_text(encoding="utf-8")
    fs_js = (fe_dir / "components" / "camera-fullscreen.js").read_text(encoding="utf-8")
    ctrl_js = (fe_dir / "components" / "camera-fullscreen-controls.js").read_text(encoding="utf-8")

    assert re.search(
        r"\.fs-hud\.dimmed\s+\.fs-hud-top[\s\S]*?\.fs-hud\.dimmed\s+\.fs-title-group[\s\S]*?\.fs-hud\.dimmed\s+\.fs-status-group[\s\S]*?\{[^}]*pointer-events:\s*none\s*;",
        css,
    ), ".fs-hud.dimmed HUD containers must release pointer-events so video taps reach .video-stage"
    assert "bindFullscreenInteractions(" in fs_js
    assert "dimHud(" in fs_js
    assert 'host.listen(stageEl, "click"' in ctrl_js
    assert 'hudEl.classList.contains("dimmed")' in ctrl_js
    assert "host.wakeHud()" in ctrl_js


def test_badge_order_circular_dot_and_external_fmp4_streaming() -> None:
    comp_dir = Path(__file__).resolve().parents[1] / "custom_components" / "alice_tv_control"
    fe_dir = comp_dir / "frontend"

    prim_js = (fe_dir / "ui" / "primitives.js").read_text(encoding="utf-8")
    i_plate = prim_js.index("badge-plate")
    i_person = prim_js.index("badge-person")
    i_ptz = prim_js.index("badge-ptz")
    i_live = prim_js.index("badge-live")
    assert i_plate < i_person < i_ptz < i_live, "Dynamic badges must sit left of PTZ and rightmost LIVE dot"

    css = (fe_dir / "tv_cameras.css").read_text(encoding="utf-8")
    m = re.search(r'html\[data-device="tablet"\]\s+\.cam-card\.mosaic-card\s+\.badge-live\s*\{([^}]*)\}', css)
    assert m, "Missing compact tablet mosaic .badge-live rule"
    rule = m.group(1)
    assert re.search(r"letter-spacing:\s*0\s*;", rule)
    assert re.search(r"width:\s*14px\s*;", rule)
    assert re.search(r"height:\s*14px\s*;", rule)

    views_py = (comp_dir / "camera_views.py").read_text(encoding="utf-8")
    assert '"isExternal":' in views_py
    assert '"X-Accel-Buffering": "no"' in views_py

    mosaic_js = (fe_dir / "components" / "grid-mosaic-layer.js").read_text(encoding="utf-8")
    assert "this._preferMp4" in mosaic_js
    assert "this._startMp4(gen, streamName)" in mosaic_js

    fs_stream_js = (fe_dir / "components" / "fullscreen-stream.js").read_text(encoding="utf-8")
    assert "this._preferMp4" in fs_stream_js
    assert 'this._activateTransport("MP4"' in fs_stream_js


def test_backend_transport_plan_and_external_webrtc_detection() -> None:
    assert cameras.has_external_webrtc_candidates(None) is False
    assert cameras.has_external_webrtc_candidates(["192.168.31.140:8557"]) is False
    assert cameras.has_external_webrtc_candidates(["192.168.31.140:8555", "stun:8555"]) is True
    assert cameras.has_external_webrtc_candidates(["turn:example.com:3478"]) is True
    assert cameras.has_external_webrtc_candidates(["8.8.8.8:8555"]) is True
    assert cameras.has_external_webrtc_candidates(["cam.example.com:8555"]) is True

    assert cameras.build_transport_plan(
        is_external=False, frigate_external_webrtc=False, mosaic_external_webrtc=False
    ) == {"camera": ["webrtc", "mp4"], "mosaic": ["webrtc", "mp4"]}

    assert cameras.build_transport_plan(
        is_external=True, frigate_external_webrtc=True, mosaic_external_webrtc=False
    ) == {"camera": ["webrtc", "mp4"], "mosaic": ["mp4", "webrtc"]}

    assert cameras.build_transport_plan(
        is_external=True, frigate_external_webrtc=True, mosaic_external_webrtc=True
    ) == {"camera": ["webrtc", "mp4"], "mosaic": ["webrtc", "mp4"]}

    assert cameras.build_transport_plan(
        is_external=True, frigate_external_webrtc=False, mosaic_external_webrtc=False
    ) == {"camera": ["mp4", "webrtc"], "mosaic": ["mp4", "webrtc"]}

    comp_dir = Path(__file__).resolve().parents[1] / "custom_components" / "alice_tv_control"
    views_py = (comp_dir / "camera_views.py").read_text(encoding="utf-8")
    assert '"transports": mgr.get_transport_plan(is_external=is_external)' in views_py
    assert "is_external=_is_external_request(request)" in views_py

    fe_dir = comp_dir / "frontend"
    vp_js = (fe_dir / "core" / "view-profile.js").read_text(encoding="utf-8")
    assert 'return cameraPreferMp4 ? "snapshots" : "webrtc"' in vp_js
    app_js = (fe_dir / "app.js").read_text(encoding="utf-8")
    assert "this._boot.transports" in app_js
    assert "this._mosaicPreferMp4" in app_js
    assert "this._cameraPreferMp4" in app_js


def test_viewport_tile_optimal_stream_and_settings_help() -> None:
    comp_dir = Path(__file__).resolve().parents[1] / "custom_components" / "alice_tv_control"
    fe_dir = comp_dir / "frontend" / "components"

    tile_js = (fe_dir / "grid-tile-layer.js").read_text(encoding="utf-8")
    assert "IntersectionObserver" in tile_js
    assert 'PREWARM_MARGIN = "240px 0px"' in tile_js
    assert "OFFSCREEN_GRACE_MS = 14000" in tile_js
    assert "_startOptimalStream(" in tile_js
    assert "_attachMp4(" in tile_js
    assert "_parkTile(" in tile_js
    assert "tile.visible" in tile_js

    mgr_py = (comp_dir / "camera_manager.py").read_text(encoding="utf-8")
    assert '"transport_info":' in mgr_py

    settings_js = (fe_dir / "camera-settings.js").read_text(encoding="utf-8")
    assert '["help", "Справка"]' in settings_js
    rows_js = (fe_dir / "camera-settings-rows.js").read_text(encoding="utf-8")
    assert "Алгоритм подбора оптимального потока" in rows_js
    assert "fallback" not in rows_js.lower()


def test_normalize_session_id_and_room_state_serialization() -> None:
    assert cameras.normalize_session_id(None, area_id="gostinaia") == "tv:gostinaia"
    assert cameras.normalize_session_id("  ", area_id="spalnia") == "tv:spalnia"
    assert cameras.normalize_session_id("dev-abc123", area_id="gostinaia") == "dev-abc123"
    assert cameras.normalize_session_id("bad/path?x", area_id="gostinaia") == "tv:gostinaia"

    st_default = cameras.RoomViewerState(area_id="gostinaia")
    assert st_default.session_id == "tv:gostinaia"
    payload = st_default.to_dict(now_mono=10.0, hold_return=True, return_deadline=42.0)
    assert payload["session_id"] == "tv:gostinaia"
    assert payload["hold_return"] is True
    assert payload["auto_return_remaining"] == 32

    st_dev = cameras.RoomViewerState(
        area_id="gostinaia",
        session_id="dev-phone-1",
        mode="fullscreen",
        active_camera="camera_floor2",
    )
    assert st_dev.to_dict()["session_id"] == "dev-phone-1"


def test_sort_sensor_prefixes_longest_match_first() -> None:
    prefixes = [
        ("binary_sensor.camera_street_", "camera_street"),
        ("binary_sensor.street_", "camera_street"),
        ("binary_sensor.camera_street_pole_", "camera_street_pole"),
        ("binary_sensor.street_pole_", "camera_street_pole"),
    ]
    ordered = cameras.sort_sensor_prefixes(prefixes)
    assert ordered[0][0] == "binary_sensor.camera_street_pole_"
    assert ordered[0][1] == "camera_street_pole"

    matched_cid = next(
        cid
        for pref, cid in ordered
        if "binary_sensor.camera_street_pole_motion".startswith(pref)
    )
    assert matched_cid == "camera_street_pole"


def test_camera_actions_include_cast_and_focus_and_watchdog() -> None:
    assert const.CAM_ACT_FOCUS_CAMERA in const.ALL_CAMERA_ACTIONS
    assert const.CAM_ACT_CAST_TO_TV in const.ALL_CAMERA_ACTIONS
    assert const.PTZ_MANUAL_WATCHDOG_SECONDS >= 4.0


def test_encode_decode_snapshot_frame() -> None:
    jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF"
    pkt = cameras.encode_snapshot_frame("camera_aquarium", jpeg)
    cid, out = cameras.decode_snapshot_frame(pkt)
    assert cid == "camera_aquarium"
    assert out == jpeg

    for bad in (b"", b"\x00", b"\x10abc"):
        raised = False
        try:
            cameras.decode_snapshot_frame(bad)
        except ValueError:
            raised = True
        assert raised


def _load_camera_manager():
    """Load camera_manager with lightweight Home Assistant stubs for offline unit tests."""
    import asyncio as _asyncio

    stubs: dict[str, types.ModuleType] = {}

    def _ensure_mod(name: str, attrs: dict | None = None) -> types.ModuleType:
        if name in sys.modules:
            return sys.modules[name]
        mod = types.ModuleType(name)
        if attrs:
            for k, v in attrs.items():
                setattr(mod, k, v)
        sys.modules[name] = mod
        stubs[name] = mod
        return mod

    if "aiohttp" not in sys.modules:
        class _DummyTimeout:
            def __init__(self, total=None):
                self.total = total

        _ensure_mod("aiohttp", {"ClientTimeout": _DummyTimeout})

    if "homeassistant" not in sys.modules:
        _ensure_mod("homeassistant")
    _ensure_mod("homeassistant.config_entries", {"ConfigEntry": object})
    _ensure_mod(
        "homeassistant.core",
        {"Event": object, "HomeAssistant": object, "callback": lambda fn: fn},
    )
    _ensure_mod("homeassistant.helpers")
    _ensure_mod("homeassistant.helpers.aiohttp_client", {"async_get_clientsession": lambda hass: None})
    _ensure_mod("homeassistant.helpers.event", {"async_track_state_change_event": lambda *a, **kw: (lambda: None)})

    class _NoUrl(Exception):
        pass

    _ensure_mod(
        "homeassistant.helpers.network",
        {"NoURLAvailableError": _NoUrl, "get_url": lambda *a, **kw: "http://127.0.0.1:8123"},
    )
    _load_submodule("adapters")
    _load_submodule("templates")
    _load_submodule("router")
    _load_submodule("discovery")
    cm = _load_submodule("camera_manager")
    assert hasattr(cm, "AliceCameraManager")
    return cm, _asyncio


def test_async_dismiss_tv_viewer_only_targets_connected_tv_session() -> None:
    cm, asyncio = _load_camera_manager()

    async def _run() -> None:
        bg_calls: list[str] = []

        class _FakeStates:
            @staticmethod
            def get(_eid):
                return None

        class _FakeHass:
            states = _FakeStates()

            def async_create_background_task(self, coro, *, name: str):
                bg_calls.append(name)
                return asyncio.create_task(coro)

            def async_create_task(self, coro):
                return asyncio.create_task(coro)

        entry = types.SimpleNamespace(options={const.CONF_CAMERAS_ENABLED: True})

        async def _noop(*_a, **_kw):
            return None

        mgr = cm.AliceCameraManager(
            _FakeHass(),
            entry,
            wake_fn=_noop,
            announce_fn=_noop,
            manual_bindings_fn=lambda *_a: {},
        )

        # No TV client connected yet
        assert await mgr.async_dismiss_tv_viewer("gostinaia") is False

        # Connect a separate browser session — TV viewer should still report False
        dev_client = mgr.subscribe_ws("gostinaia", session_id="dev-abc123")
        assert await mgr.async_dismiss_tv_viewer("gostinaia") is False
        assert dev_client.ctrl_q.empty()

        # Connect the TV session and put it in fullscreen PTZ mode
        tv_client = mgr.subscribe_ws("gostinaia", session_id="tv:gostinaia")
        tv_state = mgr.get_session_state("tv:gostinaia", "gostinaia")
        tv_state.mode = "fullscreen"
        tv_state.ptz_mode = True

        assert await mgr.async_dismiss_tv_viewer("gostinaia") is True
        assert tv_state.mode == "grid"
        assert tv_state.ptz_mode is False
        assert dev_client.ctrl_q.empty()

        msg = tv_client.ctrl_q.get_nowait()
        assert msg == {
            "type": "close",
            "payload": {"area_id": "gostinaia", "session_id": "tv:gostinaia"},
        }

        mgr.unsubscribe_ws(dev_client)
        mgr.unsubscribe_ws(tv_client)
        await mgr.async_stop()
        assert bg_calls == []

    asyncio.run(_run())


def test_background_tasks_use_async_create_background_task() -> None:
    cm, asyncio = _load_camera_manager()

    async def _run() -> None:
        bg_calls: list[str] = []
        fg_calls: int = 0

        class _FakeStates:
            @staticmethod
            def get(_eid):
                return None

        class _FakeHass:
            states = _FakeStates()

            def async_create_background_task(self, coro, *, name: str):
                bg_calls.append(name)
                return asyncio.create_task(coro)

            def async_create_task(self, coro):
                nonlocal fg_calls
                fg_calls += 1
                return asyncio.create_task(coro)

        entry = types.SimpleNamespace(options={const.CONF_CAMERAS_ENABLED: True})

        async def _noop(*_a, **_kw):
            return None

        mgr = cm.AliceCameraManager(
            _FakeHass(),
            entry,
            wake_fn=_noop,
            announce_fn=_noop,
            manual_bindings_fn=lambda *_a: {},
        )
        cm.discover_room_media = lambda _hass: {}
        mgr._cameras = cameras.parse_frigate_cameras(SAMPLE_FRIGATE_CONFIG, SAMPLE_PTZ_INFO)
        mgr._all_cameras = list(mgr._cameras)

        cl = mgr.subscribe_ws("gostinaia", session_id="tv:gostinaia")
        mgr.set_ws_snapshot_cameras(cl, ["camera_hall"])

        assert "alice_tv_control_snapshot_hub" in bg_calls
        assert fg_calls == 0

        mgr.unsubscribe_ws(cl)
        await mgr.async_stop()

    asyncio.run(_run())


def test_clean_install_defaults_have_no_hardcoded_lan_ips() -> None:
    assert const.DEFAULT_FRIGATE_URL == ""
    assert const.DEFAULT_GO2RTC_URL == ""
    assert const.DEFAULT_CAMERAS_MOSAIC_URL == ""
    assert const.DEFAULT_CAMERAS_GRID_MODE == "snapshots"
    assert const.DEFAULT_CAMERAS_ALLOW_LAN_NO_AUTH is False
    assert const.DEFAULT_CAMERA_ALIASES == {}
    assert const.DEFAULT_CAMERA_PTZ_CONFIG == {}


def test_derive_frigate_companion_urls() -> None:
    assert cameras.derive_frigate_companion_urls("http://10.0.0.50:5000/") == (
        "http://10.0.0.50:1984",
        "http://10.0.0.50:8095",
    )
    assert cameras.derive_frigate_companion_urls("https://frigate.local:5000") == (
        "https://frigate.local:1984",
        "https://frigate.local:8095",
    )
    assert cameras.derive_frigate_companion_urls("http://[fd00::10]:5000") == (
        "http://[fd00::10]:1984",
        "http://[fd00::10]:8095",
    )
    assert cameras.derive_frigate_companion_urls("") == ("", "")
    assert cameras.derive_frigate_companion_urls("not-a-url") == ("", "")


def test_camera_manager_frigate_autodiscovery_and_legacy_mosaic_compat() -> None:
    cm, _asyncio = _load_camera_manager()

    class _FakeEntries:
        @staticmethod
        def async_entries(domain: str):
            if domain == "frigate":
                return [types.SimpleNamespace(data={"url": "http://10.0.0.50:5000/"})]
            return []

    class _FakeHass:
        config_entries = _FakeEntries()
        config = types.SimpleNamespace(path=lambda p: f"/tmp/{p}")

    async def _noop(*_a, **_kw):
        return None

    # (a) Clean entry with Frigate config entry auto-derives frigate/go2rtc, defaults to snapshots
    clean_entry = types.SimpleNamespace(options={const.CONF_CAMERAS_ENABLED: True})
    mgr_clean = cm.AliceCameraManager(
        _FakeHass(),
        clean_entry,
        wake_fn=_noop,
        announce_fn=_noop,
        manual_bindings_fn=lambda *_a: {},
    )
    assert mgr_clean.frigate_url == "http://10.0.0.50:5000"
    assert mgr_clean.go2rtc_url == "http://10.0.0.50:1984"
    assert mgr_clean.mosaic_url == ""
    assert mgr_clean.grid_mode == const.GRID_MODE_SNAPSHOTS

    # (b) Legacy entry with grid_mode='mosaic' and omitted cameras_mosaic_url derives :8095
    legacy_entry = types.SimpleNamespace(
        options={
            const.CONF_CAMERAS_ENABLED: True,
            const.CONF_FRIGATE_URL: "http://10.0.0.50:5000",
            const.CONF_CAMERAS_GRID_MODE: const.GRID_MODE_MOSAIC,
        }
    )
    mgr_legacy = cm.AliceCameraManager(
        _FakeHass(),
        legacy_entry,
        wake_fn=_noop,
        announce_fn=_noop,
        manual_bindings_fn=lambda *_a: {},
    )
    assert mgr_legacy.mosaic_url == "http://10.0.0.50:8095"
    assert mgr_legacy.grid_mode == const.GRID_MODE_MOSAIC

    # (c) Explicit empty cameras_mosaic_url stays empty and falls back to snapshots
    explicit_empty = types.SimpleNamespace(
        options={
            const.CONF_CAMERAS_ENABLED: True,
            const.CONF_FRIGATE_URL: "http://10.0.0.50:5000",
            const.CONF_CAMERAS_MOSAIC_URL: "",
            const.CONF_CAMERAS_GRID_MODE: const.GRID_MODE_MOSAIC,
        }
    )
    mgr_empty = cm.AliceCameraManager(
        _FakeHass(),
        explicit_empty,
        wake_fn=_noop,
        announce_fn=_noop,
        manual_bindings_fn=lambda *_a: {},
    )
    assert mgr_empty.mosaic_url == ""
    assert mgr_empty.grid_mode == const.GRID_MODE_SNAPSHOTS



def test_apk_qr_svg_and_translations() -> None:
    import json

    for rel in ("strings.json", "translations/ru.json", "translations/en.json"):
        data = json.loads((PKG_DIR / rel).read_text(encoding="utf-8"))
        desc = data["options"]["step"]["cameras"]["description"]
        assert "{apk_url}" in desc, f"missing {{apk_url}} in {rel}"
        assert "{apk_qr_url}" in desc, f"missing {{apk_qr_url}} in {rel}"

    assert cameras.render_qr_svg("") is None
    svg = cameras.render_qr_svg(const.DEFAULT_CAMERAS_APK_URL)
    has_lib = (
        importlib.util.find_spec("segno") is not None
        or importlib.util.find_spec("pyqrcode") is not None
    )
    if has_lib:
        assert isinstance(svg, bytes) and b"<svg" in svg
    else:
        assert svg is None


def test_ptz_list_presets_voice_command_and_reply() -> None:
    ptz_cam = cameras.CameraRecord(
        camera_id="camera_street_pole",
        entity_id="camera.camera_street_pole",
        name="Столб (улица)",
        enabled=True,
        main_stream="camera_street_pole",
        sub_stream="camera_street_pole_sub",
        ptz=cameras.CameraPtzInfo(
            has_pt=True,
            presets=(
                cameras.PtzPresetSpec(id="preset002", label="Дом", role="home", voice=("дом",)),
                cameras.PtzPresetSpec(id="preset080", label="Слежение вкл", role="track_on", voice=("слежение вкл",)),
                cameras.PtzPresetSpec(id="preset081", label="Слежение выкл", role="track_off", voice=("слежение выкл",)),
                cameras.PtzPresetSpec(id="preset090", label="ИК авто"),
                cameras.PtzPresetSpec(id="preset071", label="Круиз", voice=("круиз",)),
            ),
        ),
    )
    plain_cam = cameras.CameraRecord(
        camera_id="camera_aquarium",
        entity_id="camera.camera_aquarium",
        name="Аквариум",
        enabled=True,
        main_stream="camera_aquarium",
        sub_stream="camera_aquarium",
        ptz=cameras.CameraPtzInfo(),
    )

    assert const.CAM_ACT_PTZ_LIST_PRESETS in const.ALL_CAMERA_ACTIONS
    scenarios = cameras.build_camera_intent_scenarios([ptz_cam, plain_cam])
    for phrase in ("Предустановки на камере", "Какие пресеты на камере"):
        cmd = cameras.match_camera_voice_command(phrase, scenarios)
        assert cmd is not None
        assert cmd.action == const.CAM_ACT_PTZ_LIST_PRESETS

    reply = cameras.format_camera_presets_reply(ptz_cam)
    assert "Столб (улица)" in reply
    assert "1 — Дом (команда «Камеру домой»)" in reply
    assert "2 — Слежение вкл (команда «Включи слежение»)" in reply
    assert "3 — Слежение выкл (команда «Выключи слежение»)" in reply
    assert "4 — ИК авто" in reply
    assert "«Камеру на круиз»" in reply
    assert "Всего на экране 5 пресетов." in reply

    plain_reply = cameras.format_camera_presets_reply(plain_cam)
    assert plain_reply == "На камере Аквариум предустановок нет"


def test_camera_contextual_voice_help_single_and_overview() -> None:
    cm, asyncio = _load_camera_manager()
    ptz_cam = cameras.CameraRecord(
        camera_id="camera_street_pole",
        entity_id="camera.camera_street_pole",
        name="Столб (улица)",
        enabled=True,
        main_stream="camera_street_pole",
        sub_stream="camera_street_pole_sub",
        ptz=cameras.CameraPtzInfo(
            has_pt=True,
            has_zoom=True,
            home_preset="preset002",
            auto_return_seconds=180,
            track_on_preset="preset080",
            presets=(
                cameras.PtzPresetSpec(id="preset002", label="Дом", role="home"),
                cameras.PtzPresetSpec(id="preset071", label="Ворота"),
            ),
        ),
    )
    fixed_cam = cameras.CameraRecord(
        camera_id="camera_aquarium",
        entity_id="camera.camera_aquarium",
        name="Аквариум",
        enabled=True,
        main_stream="camera_aquarium",
        sub_stream="camera_aquarium",
        ptz=cameras.CameraPtzInfo(),
    )

    assert const.CAM_ACT_HELP in const.ALL_CAMERA_ACTIONS
    scenarios = cameras.build_camera_intent_scenarios([ptz_cam, fixed_cam])
    for phrase in ("Расскажи про камеру", "Справка по камере", "Что умеет эта камера"):
        cmd = cameras.match_camera_voice_command(phrase, scenarios)
        assert cmd is not None and cmd.action == const.CAM_ACT_HELP and cmd.argument == "camera"
    for phrase in ("Расскажи про камеры", "Справка по камерам", "Какие камеры есть"):
        cmd = cameras.match_camera_voice_command(phrase, scenarios)
        assert cmd is not None and cmd.action == const.CAM_ACT_HELP and cmd.argument == "cameras"

    for sc in scenarios:
        assert 1 + len(sc.extra) <= 4

    single_ptz = cameras.format_camera_help_reply(
        cameras=[ptz_cam, fixed_cam],
        active_camera=ptz_cam,
        mode="fullscreen",
        quality="main",
        scope="camera",
    )
    assert "Камера Столб (улица): поворотная с зумом" in single_ptz
    assert "качество высокое" in single_ptz
    assert "автовозврат домой через 3 мин" in single_ptz
    assert "Приблизь" in single_ptz and "Камеру домой" in single_ptz and "Включи слежение" in single_ptz

    single_fixed = cameras.format_camera_help_reply(
        cameras=[ptz_cam, fixed_cam],
        active_camera=fixed_cam,
        mode="fullscreen",
        quality="sub",
        scope="camera",
    )
    assert "Камера Аквариум: фиксированная" in single_fixed
    assert "качество низкое" in single_fixed
    assert "Следующая камера" in single_fixed

    grid_fallback = cameras.format_camera_help_reply(
        cameras=[ptz_cam, fixed_cam],
        active_camera=None,
        mode="grid",
        scope="camera",
    )
    assert "Всего камер: 2 — Столб (улица), Аквариум" in grid_fallback
    assert "Поворотных: 1" in grid_fallback

    overview_from_fs = cameras.format_camera_help_reply(
        cameras=[ptz_cam, fixed_cam],
        active_camera=ptz_cam,
        mode="fullscreen",
        scope="cameras",
    )
    assert overview_from_fs.startswith("Сейчас открыта камера Столб (улица). Всего камер: 2")

    async def _run() -> None:
        spoken: list[tuple[str | None, str]] = []

        class _FakeStates:
            @staticmethod
            def get(_eid):
                return None

        class _FakeHass:
            states = _FakeStates()
            config = types.SimpleNamespace(path=lambda p: f"/tmp/{p}")

            def async_create_background_task(self, coro, *, name: str):
                return asyncio.create_task(coro)

            def async_create_task(self, coro):
                return asyncio.create_task(coro)

        async def _noop(*_a, **_kw):
            return None

        async def _announce(_hass, speaker, msg):
            spoken.append((speaker, msg))

        entry = types.SimpleNamespace(
            options={
                const.CONF_CAMERAS_ENABLED: True,
                const.CONF_CAMERAS_VOICE_RESPONSES: True,
            }
        )
        mgr = cm.AliceCameraManager(
            _FakeHass(),
            entry,
            wake_fn=_noop,
            announce_fn=_announce,
            manual_bindings_fn=lambda *_a: {},
        )
        cm.discover_room_media = lambda _hass: {}
        mgr._cameras = [ptz_cam, fixed_cam]
        mgr._all_cameras = [ptz_cam, fixed_cam]

        # Grid overview
        res_grid = await mgr.async_execute_action(
            action=const.CAM_ACT_HELP,
            area_id="gostinaia",
            argument="camera",
            speaker_entity_id="media_player.yandex_station",
            from_voice=True,
        )
        assert "Всего камер: 2" in res_grid["reply"]

        # Switch room TV to fullscreen PTZ camera, then ask about camera vs cameras
        st = mgr.get_session_state("tv:gostinaia", "gostinaia")
        st.mode = "fullscreen"
        st.active_camera = "camera_street_pole"
        res_single = await mgr.async_execute_action(
            action=const.CAM_ACT_HELP,
            area_id="gostinaia",
            argument="camera",
            speaker_entity_id="media_player.yandex_station",
            from_voice=True,
        )
        assert "Камера Столб (улица): поворотная с зумом" in res_single["reply"]

        res_all = await mgr.async_execute_action(
            action=const.CAM_ACT_HELP,
            area_id="gostinaia",
            argument="cameras",
            speaker_entity_id="media_player.yandex_station",
            from_voice=True,
        )
        assert "Сейчас открыта камера Столб (улица)" in res_all["reply"]

        await asyncio.sleep(0.02)
        assert len(spoken) == 3
        await mgr.async_stop()

    asyncio.run(_run())


def test_ptz_dispatch_non_blocking_supersedes_slow_move_and_cleans_up() -> None:
    cm, asyncio = _load_camera_manager()

    async def _run() -> None:
        bg_calls: list[str] = []
        fg_calls: int = 0
        service_calls: list[tuple[str, str, dict]] = []
        move_started = asyncio.Event()
        move_cancelled = asyncio.Event()

        class _FakeStates:
            @staticmethod
            def get(_eid):
                return None

        class _FakeServices:
            async def async_call(self, domain, service, target=None, service_data=None, blocking=False):
                service_calls.append((domain, service, dict(service_data or {})))
                if (service_data or {}).get("action") == "move":
                    move_started.set()
                    try:
                        await asyncio.sleep(5.0)
                    except asyncio.CancelledError:
                        move_cancelled.set()
                        raise

        class _FakeHass:
            states = _FakeStates()
            services = _FakeServices()
            config = types.SimpleNamespace(path=lambda p: f"/tmp/{p}")

            def async_create_background_task(self, coro, *, name: str):
                bg_calls.append(name)
                return asyncio.create_task(coro)

            def async_create_task(self, coro):
                nonlocal fg_calls
                fg_calls += 1
                return asyncio.create_task(coro)

        entry = types.SimpleNamespace(options={const.CONF_CAMERAS_ENABLED: True})

        async def _noop(*_a, **_kw):
            return None

        mgr = cm.AliceCameraManager(
            _FakeHass(),
            entry,
            wake_fn=_noop,
            announce_fn=_noop,
            manual_bindings_fn=lambda *_a: {},
        )
        cm.discover_room_media = lambda _hass: {}
        mgr._cameras = cameras.parse_frigate_cameras(
            SAMPLE_FRIGATE_CONFIG,
            SAMPLE_PTZ_INFO,
            aliases_cfg=SAMPLE_ALIASES,
            ptz_cfg=SAMPLE_PTZ_CONFIG,
        )
        mgr._all_cameras = list(mgr._cameras)

        # ptz_move must return immediately without awaiting slow ONVIF call
        t0 = asyncio.get_running_loop().time()
        res = await mgr.async_execute_action(
            action=const.CAM_ACT_PTZ_MOVE,
            area_id="gostinaia",
            session_id="tv:gostinaia",
            camera_id="camera_street_pole",
            argument="left",
        )
        elapsed = asyncio.get_running_loop().time() - t0
        assert res["ok"] is True
        assert elapsed < 0.25

        await asyncio.wait_for(move_started.wait(), timeout=1.0)
        assert "alice_tv_control_ptz_camera_street_pole" in bg_calls
        assert "alice_tv_control_auto_return_camera_street_pole" in bg_calls
        assert fg_calls == 0

        # ptz_stop must supersede/cancel the slow in-flight move and dispatch stop immediately
        res_stop = await mgr.async_execute_action(
            action=const.CAM_ACT_PTZ_STOP,
            area_id="gostinaia",
            session_id="tv:gostinaia",
            camera_id="camera_street_pole",
        )
        assert res_stop["ok"] is True
        await asyncio.wait_for(move_cancelled.wait(), timeout=1.0)
        await asyncio.sleep(0.02)
        assert any(sc[2].get("action") == "stop" for sc in service_calls)

        await mgr.async_stop()
        assert mgr._ptz_dispatch_tasks == {}
        assert mgr._ptz_stop_tasks == {}
        assert mgr._ptz_active_motion == {}
        assert mgr._auto_return_tasks == {}

    asyncio.run(_run())


def test_ptz_sequential_step_clamp_and_keep_moving_extension() -> None:
    import asyncio

    const = _load_submodule("const")
    cameras = _load_submodule("cameras")
    cm = _load_submodule("camera_manager")

    recs = cameras.parse_frigate_cameras(
        SAMPLE_FRIGATE_CONFIG,
        SAMPLE_PTZ_INFO,
        aliases_cfg=SAMPLE_ALIASES,
        ptz_cfg=SAMPLE_PTZ_CONFIG,
    )
    m_fine = cameras.merge_settings_into_options(
        {}, {"general": {"ptz_step_seconds": 0.15}}, known_cameras=recs
    )
    assert m_fine[const.CONF_CAMERAS_PTZ_STEP_SECONDS] == 0.15
    m_low = cameras.merge_settings_into_options(
        {}, {"general": {"ptz_step_seconds": 0.02}}, known_cameras=recs
    )
    assert m_low[const.CONF_CAMERAS_PTZ_STEP_SECONDS] == 0.1

    async def _run() -> None:
        calls: list[dict[str, str]] = []

        class _FakeStates:
            @staticmethod
            def get(_eid):
                return None

        class _FakeServices:
            async def async_call(self, _d, _s, target=None, service_data=None, blocking=False):
                calls.append(dict(service_data or {}))

        class _FakeHass:
            states = _FakeStates()
            services = _FakeServices()
            config = types.SimpleNamespace(path=lambda p: f"/tmp/{p}")

            def async_create_background_task(self, coro, *, name: str):
                return asyncio.create_task(coro)

            def async_create_task(self, coro):
                return asyncio.create_task(coro)

        entry = types.SimpleNamespace(
            options={
                const.CONF_CAMERAS_ENABLED: True,
                const.CONF_CAMERAS_PTZ_STEP_SECONDS: 0.12,
            }
        )

        async def _noop(*_a, **_kw):
            return None

        mgr = cm.AliceCameraManager(
            _FakeHass(),
            entry,
            wake_fn=_noop,
            announce_fn=_noop,
            manual_bindings_fn=lambda *_a: {},
        )
        cm.discover_room_media = lambda _hass: {}
        mgr._cameras = recs
        mgr._all_cameras = list(recs)

        await mgr.async_execute_action(
            action=const.CAM_ACT_PTZ_MOVE,
            area_id="gostinaia",
            session_id="tv:gostinaia",
            camera_id="camera_street_pole",
            argument="right",
            timed_ptz=True,
        )
        await asyncio.sleep(0.03)
        assert [c.get("action") for c in calls] == ["move"]

        # Extending active motion via keep_moving must NOT send a duplicate move
        await mgr.async_execute_action(
            action=const.CAM_ACT_PTZ_MOVE,
            area_id="gostinaia",
            session_id="tv:gostinaia",
            camera_id="camera_street_pole",
            argument="right",
            keep_moving=True,
        )
        await asyncio.sleep(0.18)
        assert [c.get("action") for c in calls] == ["move"]

        # Releasing calls explicit stop cleanly
        await mgr.async_execute_action(
            action=const.CAM_ACT_PTZ_STOP,
            area_id="gostinaia",
            session_id="tv:gostinaia",
            camera_id="camera_street_pole",
        )
        await asyncio.sleep(0.03)
        assert [c.get("action") for c in calls] == ["move", "stop"]

        await mgr.async_stop()

    asyncio.run(_run())


def test_clean_install_defaults_have_no_hardcoded_lan_ips() -> None:
    assert const.DEFAULT_FRIGATE_URL == ""
    assert const.DEFAULT_GO2RTC_URL == ""
    assert const.DEFAULT_CAMERAS_MOSAIC_URL == ""
    assert const.DEFAULT_CAMERAS_GRID_MODE == "snapshots"
    assert const.DEFAULT_CAMERAS_ALLOW_LAN_NO_AUTH is False
    assert const.DEFAULT_CAMERA_ALIASES == {}
    assert const.DEFAULT_CAMERA_PTZ_CONFIG == {}


def test_derive_frigate_companion_urls() -> None:
    assert cameras.derive_frigate_companion_urls("http://10.0.0.50:5000/") == (
        "http://10.0.0.50:1984",
        "http://10.0.0.50:8095",
    )
    assert cameras.derive_frigate_companion_urls("https://frigate.local:5000") == (
        "https://frigate.local:1984",
        "https://frigate.local:8095",
    )
    assert cameras.derive_frigate_companion_urls("http://[fd00::10]:5000") == (
        "http://[fd00::10]:1984",
        "http://[fd00::10]:8095",
    )
    assert cameras.derive_frigate_companion_urls("") == ("", "")
    assert cameras.derive_frigate_companion_urls("not-a-url") == ("", "")


def test_camera_manager_frigate_autodiscovery_and_legacy_mosaic_compat() -> None:
    cm, _asyncio = _load_camera_manager()

    class _FakeEntries:
        @staticmethod
        def async_entries(domain: str):
            if domain == "frigate":
                return [types.SimpleNamespace(data={"url": "http://10.0.0.50:5000/"})]
            return []

    class _FakeHass:
        config_entries = _FakeEntries()
        config = types.SimpleNamespace(path=lambda p: f"/tmp/{p}")

    async def _noop(*_a, **_kw):
        return None

    # (a) Clean entry with Frigate config entry auto-derives frigate/go2rtc, defaults to snapshots
    clean_entry = types.SimpleNamespace(options={const.CONF_CAMERAS_ENABLED: True})
    mgr_clean = cm.AliceCameraManager(
        _FakeHass(),
        clean_entry,
        wake_fn=_noop,
        announce_fn=_noop,
        manual_bindings_fn=lambda *_a: {},
    )
    assert mgr_clean.frigate_url == "http://10.0.0.50:5000"
    assert mgr_clean.go2rtc_url == "http://10.0.0.50:1984"
    assert mgr_clean.mosaic_url == ""
    assert mgr_clean.grid_mode == const.GRID_MODE_SNAPSHOTS

    # (b) Legacy entry with grid_mode='mosaic' and omitted cameras_mosaic_url derives :8095
    legacy_entry = types.SimpleNamespace(
        options={
            const.CONF_CAMERAS_ENABLED: True,
            const.CONF_FRIGATE_URL: "http://10.0.0.50:5000",
            const.CONF_CAMERAS_GRID_MODE: const.GRID_MODE_MOSAIC,
        }
    )
    mgr_legacy = cm.AliceCameraManager(
        _FakeHass(),
        legacy_entry,
        wake_fn=_noop,
        announce_fn=_noop,
        manual_bindings_fn=lambda *_a: {},
    )
    assert mgr_legacy.mosaic_url == "http://10.0.0.50:8095"
    assert mgr_legacy.grid_mode == const.GRID_MODE_MOSAIC

    # (c) Explicit empty cameras_mosaic_url stays empty and falls back to snapshots
    explicit_empty = types.SimpleNamespace(
        options={
            const.CONF_CAMERAS_ENABLED: True,
            const.CONF_FRIGATE_URL: "http://10.0.0.50:5000",
            const.CONF_CAMERAS_MOSAIC_URL: "",
            const.CONF_CAMERAS_GRID_MODE: const.GRID_MODE_MOSAIC,
        }
    )
    mgr_empty = cm.AliceCameraManager(
        _FakeHass(),
        explicit_empty,
        wake_fn=_noop,
        announce_fn=_noop,
        manual_bindings_fn=lambda *_a: {},
    )
    assert mgr_empty.mosaic_url == ""
    assert mgr_empty.grid_mode == const.GRID_MODE_SNAPSHOTS








