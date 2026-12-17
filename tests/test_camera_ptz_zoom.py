"""Unit tests for zoom-adaptive PTZ velocity/step scaling and ONVIF tracker."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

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
cameras = _load_submodule("cameras")
ptz_zoom = _load_submodule("camera_ptz_zoom")


def test_zoom_divider_and_scaling_curves() -> None:
    assert ptz_zoom.compute_zoom_divider(-0.5) == 1.0
    assert ptz_zoom.compute_zoom_divider(0.0) == 1.0
    assert ptz_zoom.compute_zoom_divider(0.5) == round(30.0 ** 0.5, 3)
    assert ptz_zoom.compute_zoom_divider(1.0) == 30.0
    assert ptz_zoom.compute_zoom_divider(2.5) == 30.0

    assert ptz_zoom.compute_scaled_velocity(0.0) == 0.5
    assert ptz_zoom.compute_scaled_velocity(0.5) == round(0.5 / (30.0 ** 0.5), 3)
    assert ptz_zoom.compute_scaled_velocity(1.0) == round(0.5 / 30.0, 3)  # 0.017 >= min_velocity (0.015)

    assert ptz_zoom.compute_scaled_step_seconds(0.3, 0.0) == 0.3
    assert ptz_zoom.compute_scaled_step_seconds(0.3, 0.5) == round(0.3 / round(30.0 ** 0.5, 3), 3)
    assert ptz_zoom.compute_scaled_step_seconds(0.3, 1.0) == 0.05  # clamped to min_step


def test_onvif_xml_helpers_and_wsse_security() -> None:
    secret_pw = "SuperSecret!Onvif#Password123"
    wsse = ptz_zoom.build_wsse_header("admin<test>", secret_pw)
    assert secret_pw not in wsse
    assert "admin&lt;test&gt;" in wsse
    assert "PasswordDigest" in wsse

    caps_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:tt="http://www.onvif.org/ver10/schema" '
        'xmlns:tds="http://www.onvif.org/ver10/device/wsdl">'
        "<s:Body><tds:GetCapabilitiesResponse><tds:Capabilities>"
        "<tt:PTZ><tt:XAddr>http://192.168.31.235:8080/onvif/ptz_service</tt:XAddr></tt:PTZ>"
        "</tds:Capabilities></tds:GetCapabilitiesResponse></s:Body></s:Envelope>"
    )
    assert ptz_zoom.parse_ptz_xaddr(caps_xml) == "http://192.168.31.235:8080/onvif/ptz_service"
    assert ptz_zoom.parse_ptz_xaddr("<broken") is None

    status_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:tt="http://www.onvif.org/ver10/schema" '
        'xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl">'
        "<s:Body><tptz:GetStatusResponse><tptz:PTZStatus><tt:Position>"
        '<tt:PanTilt x="0.1" y="-0.2" /><tt:Zoom x="0.625" />'
        "</tt:Position></tptz:PTZStatus></tptz:GetStatusResponse></s:Body></s:Envelope>"
    )
    assert ptz_zoom.parse_zoom_status(status_xml) == 0.625
    neg_xml = status_xml.replace('x="0.625"', 'x="-0.2"')
    assert ptz_zoom.parse_zoom_status(neg_xml) == 0.0
    assert ptz_zoom.parse_zoom_status("") is None

    move_left = ptz_zoom.build_continuous_move_body("MainStreamProfileToken", "left", 0.125)
    assert 'PanTilt x="-0.125" y="0.0"' in move_left
    assert "<ProfileToken>MainStreamProfileToken</ProfileToken>" in move_left

    move_up = ptz_zoom.build_continuous_move_body("Main&Token", "up", 0.25)
    assert 'PanTilt x="0.0" y="0.25"' in move_up
    assert "Main&amp;Token" in move_up

    stop_xml = ptz_zoom.build_stop_body("MainStreamProfileToken")
    assert "<PanTilt>true</PanTilt>" in stop_xml
    assert "<Zoom>true</Zoom>" in stop_xml


class _FakeResp:
    def __init__(self, status: int, text: str) -> None:
        self.status = status
        self._text = text

    async def __aenter__(self) -> "_FakeResp":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def text(self) -> str:
        return self._text


class _FakeSession:
    def __init__(self, zoom_values: list[str]) -> None:
        self.zoom_values = list(zoom_values)
        self.calls: list[tuple[str, str]] = []

    def post(self, url: str, data: bytes, **_kwargs: Any) -> _FakeResp:
        body = data.decode("utf-8")
        self.calls.append((url, body))
        if "GetCapabilities" in body:
            return _FakeResp(
                200,
                '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                'xmlns:tt="http://www.onvif.org/ver10/schema">'
                "<s:Body><tt:PTZ><tt:XAddr>http://192.168.31.235:8080/onvif/ptz_service"
                "</tt:XAddr></tt:PTZ></s:Body></s:Envelope>",
            )
        if "GetStatus" in body:
            z = self.zoom_values.pop(0) if self.zoom_values else "0.0"
            return _FakeResp(
                200,
                '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                'xmlns:tt="http://www.onvif.org/ver10/schema">'
                f'<s:Body><tt:Zoom x="{z}" /></s:Body></s:Envelope>',
            )
        return _FakeResp(200, "<ok/>")


def test_ptz_zoom_tracker_estimation_and_onvif_sync() -> None:
    tracker = ptz_zoom.PtzZoomTracker(full_travel_seconds=5.0)
    tracker.update_onvif_configs(
        {
            "cameras": {
                "camera_street_pole": {
                    "onvif": {
                        "host": "192.168.31.235",
                        "port": 8080,
                        "user": "admin",
                        "password": "secret",
                    }
                }
            }
        },
        {
            "camera_street_pole": {
                "profiles": [{"name": "Main", "token": "MainStreamProfileToken"}]
            }
        },
    )
    assert tracker.has_onvif("camera_street_pole") is True
    assert tracker.get_zoom_norm("camera_street_pole") == 0.0

    # Time-integrated estimation: 2.5s / 5.0s = 0.5
    tracker.on_zoom_start("camera_street_pole", "in", now_mono=10.0)
    assert tracker.get_zoom_norm("camera_street_pole", now_mono=11.0) == 0.2
    assert tracker.on_zoom_stop("camera_street_pole", now_mono=12.5) == 0.5
    assert tracker.get_divider("camera_street_pole") == round(30.0 ** 0.5, 3)

    # Zoom out by 1.0s => 0.5 - 0.2 = 0.3
    tracker.on_zoom_start("camera_street_pole", "out", now_mono=20.0)
    assert tracker.on_zoom_stop("camera_street_pole", now_mono=21.0) == 0.3

    async def _run() -> None:
        # 1) Camera always reports 0.0: keep positive estimate (0.3)
        sess_static = _FakeSession(["0.0"])
        res1 = await tracker.async_refresh_status(sess_static, "camera_street_pole")  # type: ignore[arg-type]
        assert res1 == 0.3

        # 2) Camera reports real zoom > 0: override estimate and mark camera as zoom-reporting
        sess_real = _FakeSession(["0.8", "0.0"])
        res2 = await tracker.async_refresh_status(sess_real, "camera_street_pole")  # type: ignore[arg-type]
        assert res2 == 0.8

        # 3) Now that camera is known to report real zoom, 0.0 resets zoom to 0.0
        res3 = await tracker.async_refresh_status(sess_real, "camera_street_pole")  # type: ignore[arg-type]
        assert res3 == 0.0

        # ContinuousMove + Stop dispatch
        ok_move = await tracker.async_onvif_move(sess_real, "camera_street_pole", "right", 0.125)  # type: ignore[arg-type]
        ok_stop = await tracker.async_onvif_stop(sess_real, "camera_street_pole")  # type: ignore[arg-type]
        assert ok_move is True
        assert ok_stop is True
        assert any("ContinuousMove" in body and 'x="0.125" y="0.0"' in body for _, body in sess_real.calls)
        assert any("<Stop" in body for _, body in sess_real.calls)

    asyncio.run(_run())

    tracker.on_zoom_start("camera_street_pole", "in", now_mono=30.0)
    tracker.on_home("camera_street_pole")
    assert tracker.get_zoom_norm("camera_street_pole") == 0.0


def test_apply_settings_ptz_zoom_scaling_option() -> None:
    assert const.DEFAULT_CAMERAS_PTZ_ZOOM_SCALING is True
    off = cameras.merge_settings_into_options({}, {"general": {"ptz_zoom_scaling": False}})
    assert off[const.CONF_CAMERAS_PTZ_ZOOM_SCALING] is False
    on = cameras.merge_settings_into_options(off, {"general": {"ptz_zoom_scaling": True}})
    assert on[const.CONF_CAMERAS_PTZ_ZOOM_SCALING] is True


class _FakeImagingSession:
    def __init__(self, *, stop_status: int = 200, hi3510_status: int = 404) -> None:
        self.stop_status = stop_status
        self.hi3510_status = hi3510_status
        self.calls: list[tuple[str, str]] = []
        self.get_calls: list[str] = []

    def get(self, url: str, **_kwargs: Any) -> _FakeResp:
        self.get_calls.append(url)
        return _FakeResp(self.hi3510_status, "[Succeed]set ok." if self.hi3510_status == 200 else "not found")

    def post(self, url: str, data: bytes, **_kwargs: Any) -> _FakeResp:
        body = data.decode("utf-8")
        self.calls.append((url, body))
        if "GetCapabilities" in body:
            return _FakeResp(
                200,
                '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                'xmlns:tt="http://www.onvif.org/ver10/schema">'
                "<s:Body>"
                "<tt:Media><tt:XAddr>http://192.168.31.235:8080/onvif/media_service</tt:XAddr></tt:Media>"
                "<tt:PTZ><tt:XAddr>http://192.168.31.235:8080/onvif/ptz_service</tt:XAddr></tt:PTZ>"
                "<tt:Imaging><tt:XAddr>http://192.168.31.235:8080/onvif/image_service</tt:XAddr></tt:Imaging>"
                "</s:Body></s:Envelope>",
            )
        if "GetVideoSources" in body:
            return _FakeResp(
                200,
                '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                'xmlns:trt="http://www.onvif.org/ver10/media/wsdl">'
                '<s:Body><trt:GetVideoSourcesResponse>'
                '<trt:VideoSources token="VideoIPCameraSourceToken" />'
                "</trt:GetVideoSourcesResponse></s:Body></s:Envelope>",
            )
        if "<Stop " in body and "ver20/imaging/wsdl" in body:
            return _FakeResp(self.stop_status, "<fault/>" if self.stop_status != 200 else "<ok/>")
        return _FakeResp(200, "<ok/>")


def test_focus_xml_builders_and_parsers() -> None:
    caps = (
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body>'
        "<tt:Media><tt:XAddr>http://cam/media</tt:XAddr></tt:Media>"
        "<tt:Imaging><tt:XAddr>http://cam/image</tt:XAddr></tt:Imaging>"
        "<tt:PTZ><tt:XAddr>http://cam/ptz</tt:XAddr></tt:PTZ>"
        "</s:Body></s:Envelope>"
    )
    assert ptz_zoom.parse_service_xaddr(caps, "Media") == "http://cam/media"
    assert ptz_zoom.parse_service_xaddr(caps, "Imaging") == "http://cam/image"
    assert ptz_zoom.parse_service_xaddr(caps, "PTZ") == "http://cam/ptz"
    assert ptz_zoom.parse_ptz_xaddr(caps) == "http://cam/ptz"

    vs = '<resp xmlns:trt="http://www.onvif.org/ver10/media/wsdl"><trt:VideoSources token="VS_1"/></resp>'
    assert ptz_zoom.parse_video_source_token(vs) == "VS_1"
    assert ptz_zoom.parse_video_source_token("<invalid") is None

    mv_in = ptz_zoom.build_focus_move_body("VS_1", "in", 0.3)
    mv_out = ptz_zoom.build_focus_move_body("VS_1", "out", 2.0)
    mv_zero = ptz_zoom.build_focus_zero_speed_body("VS_1")
    stp = ptz_zoom.build_focus_stop_body("VS_1")
    af_xml = ptz_zoom.build_focus_auto_body("VS_1")
    assert "<VideoSourceToken>VS_1</VideoSourceToken>" in mv_in
    assert "<Speed>0.3</Speed>" in mv_in
    assert "<Speed>-1.0</Speed>" in mv_out
    assert "<Speed>0</Speed>" in mv_zero
    assert "<Stop xmlns=\"http://www.onvif.org/ver20/imaging/wsdl\">" in stp
    assert "<SetImagingSettings xmlns=\"http://www.onvif.org/ver20/imaging/wsdl\">" in af_xml
    assert "<VideoSourceToken>VS_1</VideoSourceToken>" in af_xml
    assert "<AutoFocusMode>AUTO</AutoFocusMode>" in af_xml


def test_ptz_focus_move_and_stop_fallback() -> None:
    def _make_tracker() -> Any:
        tr = ptz_zoom.PtzZoomTracker()
        tr.update_onvif_configs(
            {
                "cameras": {
                    "camera_street_pole": {
                        "onvif": {
                            "host": "192.168.31.235",
                            "port": 8080,
                            "user": "admin",
                            "password": "secret",
                        }
                    }
                }
            },
            {
                "camera_street_pole": {
                    "profiles": [{"name": "Main", "token": "MainStreamProfileToken"}]
                }
            },
        )
        return tr

    async def _run() -> None:
        # 1) Camera supports Imaging.Stop (200)
        tr_ok = _make_tracker()
        sess_ok = _FakeImagingSession(stop_status=200)
        assert await tr_ok.async_onvif_focus_move(sess_ok, "camera_street_pole", "in", 0.4) is True  # type: ignore[arg-type]
        assert await tr_ok.async_onvif_focus_stop(sess_ok, "camera_street_pole") is True  # type: ignore[arg-type]
        assert any("ver20/imaging/wsdl" in b and "<Speed>0.4</Speed>" in b for _, b in sess_ok.calls)
        assert any("ver20/imaging/wsdl" in b and "<Stop " in b for _, b in sess_ok.calls)
        assert not any("<Speed>0</Speed>" in b for _, b in sess_ok.calls)

        # 2) Camera returns 400 ActionNotSupported on Imaging.Stop (ASECAM): fallback to Speed=0 + PTZ.Stop
        tr_fb = _make_tracker()
        sess_fb = _FakeImagingSession(stop_status=400)
        assert await tr_fb.async_onvif_focus_move(sess_fb, "camera_street_pole", "out", 0.5) is True  # type: ignore[arg-type]
        assert await tr_fb.async_onvif_focus_stop(sess_fb, "camera_street_pole") is True  # type: ignore[arg-type]
        assert any("<Speed>0</Speed>" in b for _, b in sess_fb.calls)
        assert any("ver20/ptz/wsdl" in b and "<Stop " in b for _, b in sess_fb.calls)

        # 3) Second stop skips Imaging.Stop altogether once cached as unsupported
        sess_fb.calls.clear()
        assert await tr_fb.async_onvif_focus_stop(sess_fb, "camera_street_pole") is True  # type: ignore[arg-type]
        assert not any("ver20/imaging/wsdl" in b and "<Stop " in b for _, b in sess_fb.calls)
        assert any("<Speed>0</Speed>" in b for _, b in sess_fb.calls)

    asyncio.run(_run())


def test_hi3510_cgi_speed_detection_focus_and_ptz() -> None:
    assert ptz_zoom.compute_hi3510_speed(0.0) == 32
    assert ptz_zoom.compute_hi3510_speed(0.5) == round(32 / round(30.0 ** 0.5, 3))
    assert ptz_zoom.compute_hi3510_speed(1.0) == 1
    assert (
        ptz_zoom.build_hi3510_ptz_url("192.168.31.235", "focusout", step=0, speed=30)
        == "http://192.168.31.235/web/cgi-bin/hi3510/ptzctrl.cgi?-step=0&-act=focusout&-speed=30"
    )

    tr = ptz_zoom.PtzZoomTracker()
    tr.update_onvif_configs(
        {
            "cameras": {
                "camera_street_pole": {
                    "onvif": {
                        "host": "192.168.31.235",
                        "port": 8080,
                        "user": "admin",
                        "password": "secret",
                    }
                }
            }
        },
        {
            "camera_street_pole": {
                "profiles": [{"name": "Main", "token": "MainStreamProfileToken"}]
            }
        },
    )

    async def _run() -> None:
        sess = _FakeImagingSession(hi3510_status=200)
        assert await tr.async_onvif_focus_move(sess, "camera_street_pole", "in") is True  # type: ignore[arg-type]
        assert await tr.async_onvif_focus_stop(sess, "camera_street_pole") is True  # type: ignore[arg-type]
        assert await tr.async_hi3510_move(sess, "camera_street_pole", "left", 4) is True  # type: ignore[arg-type]
        assert await tr.async_hi3510_stop(sess, "camera_street_pole") is True  # type: ignore[arg-type]
        assert not sess.calls, "Hi3510 camera should not issue ONVIF SOAP calls for focus/move"
        assert any("param.cgi?cmd=getlanguage" in u for u in sess.get_calls)
        assert any("-act=focusout&-speed=30" in u for u in sess.get_calls)
        assert any("-act=left&-speed=4" in u for u in sess.get_calls)
        assert sum(1 for u in sess.get_calls if "-act=stop" in u) == 2

    asyncio.run(_run())


def test_redacted_frigate_password_uses_secret_passwords_override() -> None:
    tr = ptz_zoom.PtzZoomTracker()
    tr.update_onvif_configs(
        {
            "cameras": {
                "camera_street_pole": {
                    "onvif": {
                        "host": "192.168.31.235",
                        "port": 8080,
                        "user": "admin",
                        "password": "__FRIGATE_REDACTED_PASSWORD__",
                    }
                }
            }
        },
        {"camera_street_pole": {"profiles": [{"token": "MainStreamProfileToken"}]}},
        secret_passwords={"camera_street_pole": "RealCameraPass"},
    )
    assert tr._onvif["camera_street_pole"]["password"] == "RealCameraPass"
    assert const.CAM_ACT_PTZ_FOCUS in const.PTZ_CAMERA_ACTIONS
    assert const.CAM_ACT_PTZ_FOCUS in const.ALL_CAMERA_ACTIONS


def test_onvif_autofocus_and_voice_reply() -> None:
    tr = ptz_zoom.PtzZoomTracker()
    tr.update_onvif_configs(
        {
            "cameras": {
                "camera_street_pole": {
                    "onvif": {
                        "host": "192.168.31.235",
                        "port": 8080,
                        "user": "admin",
                        "password": "secret",
                    }
                }
            }
        },
        {"camera_street_pole": {"profiles": [{"token": "MainStreamProfileToken"}]}},
    )

    async def _run() -> None:
        sess = _FakeImagingSession()
        ok = await tr.async_onvif_autofocus(sess, "camera_street_pole")  # type: ignore[arg-type]
        assert ok is True
        assert any(
            url == "http://192.168.31.235:8080/onvif/image_service"
            and "SetImagingSettings" in body
            and "<AutoFocusMode>AUTO</AutoFocusMode>" in body
            for url, body in sess.calls
        )

    asyncio.run(_run())
    assert cameras.format_camera_voice_reply(const.CAM_ACT_PTZ_FOCUS, argument="auto") == "Включаю автофокус"
    ptz_info = cameras._build_ptz_info(
        "camera_street_pole",
        {"features": ["pt", "zoom", "focus"], "presets": ["preset062"]},
        {"camera_street_pole": {"presets": [{"id": "preset062", "label": "AF", "role": "autofocus"}]}},
    )
    assert ptz_info.autofocus_preset == "preset062"
    assert ptz_info.to_dict()["autofocus_preset"] == "preset062"
