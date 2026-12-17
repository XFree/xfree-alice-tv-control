"""Zoom-adaptive PTZ velocity & step scaling via ONVIF + runtime tracking."""

from __future__ import annotations

import asyncio
import base64
import datetime
import hashlib
import logging
import os
import time
from typing import Any, Mapping
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

try:
    import aiohttp  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - standalone unit tests without aiohttp
    aiohttp = None  # type: ignore[assignment]

_CLIENT_ERR = getattr(aiohttp, "ClientError", None) if aiohttp is not None else None
_NETWORK_ERRORS: tuple[type[BaseException], ...] = (
    (asyncio.TimeoutError, ValueError, _CLIENT_ERR)
    if isinstance(_CLIENT_ERR, type)
    else (asyncio.TimeoutError, ValueError)
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_MAX_ZOOM_DIVIDER = 30.0
DEFAULT_BASE_PTZ_VELOCITY = 0.5
DEFAULT_MIN_PTZ_VELOCITY = 0.015
DEFAULT_MIN_STEP_SECONDS = 0.05
DEFAULT_MAX_TIME_DIVIDER = 8.0
DEFAULT_FULL_ZOOM_TRAVEL_SECONDS = 5.0
ZOOM_ACTIVE_THRESHOLD = 0.02
DEFAULT_FOCUS_SPEED = 0.5
DEFAULT_HI3510_BASE_SPEED = 32
DEFAULT_HI3510_MIN_SPEED = 1
DEFAULT_HI3510_FOCUS_SPEED = 30

_DIR_VECTORS: dict[str, tuple[float, float]] = {
    "left": (-1.0, 0.0),
    "right": (1.0, 0.0),
    "up": (0.0, 1.0),
    "down": (0.0, -1.0),
}


def compute_zoom_divider(
    zoom_norm: float, *, max_divider: float = DEFAULT_MAX_ZOOM_DIVIDER
) -> float:
    """Compute exponential zoom divider (`max_divider ** z`) for `z` in `[0.0, 1.0]`."""
    z = max(0.0, min(1.0, float(zoom_norm)))
    if z <= 0.0:
        return 1.0
    return round(float(max_divider) ** z, 3)


def compute_scaled_velocity(
    zoom_norm: float,
    *,
    base_velocity: float = DEFAULT_BASE_PTZ_VELOCITY,
    min_velocity: float = DEFAULT_MIN_PTZ_VELOCITY,
    max_divider: float = DEFAULT_MAX_ZOOM_DIVIDER,
) -> float:
    """Compute ONVIF pan/tilt velocity scaled down inversely with zoom divider."""
    div = compute_zoom_divider(zoom_norm, max_divider=max_divider)
    return round(max(float(min_velocity), min(float(base_velocity), float(base_velocity) / div)), 3)


def compute_scaled_step_seconds(
    base_step: float,
    zoom_norm: float,
    *,
    min_step: float = DEFAULT_MIN_STEP_SECONDS,
    max_time_divider: float = DEFAULT_MAX_TIME_DIVIDER,
) -> float:
    """Compute fallback timed step duration when ONVIF velocity scaling is unavailable."""
    div = min(float(max_time_divider), compute_zoom_divider(zoom_norm))
    return round(max(float(min_step), float(base_step) / div), 3)


def compute_hi3510_speed(
    zoom_norm: float,
    *,
    base_speed: int = DEFAULT_HI3510_BASE_SPEED,
    min_speed: int = DEFAULT_HI3510_MIN_SPEED,
    max_divider: float = DEFAULT_MAX_ZOOM_DIVIDER,
) -> int:
    """Compute integer Hi3510 PTZ speed (1..63) scaled inversely with optical zoom."""
    div = compute_zoom_divider(zoom_norm, max_divider=max_divider)
    scaled = round(float(base_speed) / div)
    return max(int(min_speed), min(63, scaled))


def build_hi3510_ptz_url(
    host: str,
    action: str,
    *,
    step: int = 0,
    speed: int = DEFAULT_HI3510_BASE_SPEED,
) -> str:
    """Build Hi3510 HTTP CGI PTZ/focus control URL."""
    safe_host = str(host).strip()
    sp = max(1, min(63, int(speed)))
    return f"http://{safe_host}/web/cgi-bin/hi3510/ptzctrl.cgi?-step={int(step)}&-act={action}&-speed={sp}"


def build_wsse_header(user: str, password: str) -> str:
    """Build ONVIF WS-Security UsernameToken PasswordDigest SOAP header."""
    nonce = os.urandom(16)
    created = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    digest = hashlib.sha1(nonce + created.encode("utf-8") + password.encode("utf-8")).digest()
    safe_user = escape(user or "")
    digest_b64 = base64.b64encode(digest).decode("ascii")
    nonce_b64 = base64.b64encode(nonce).decode("ascii")
    return (
        '<wsse:Security xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/'
        'oasis-200401-wss-wssecurity-secext-1.0.xsd" '
        'xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/'
        'oasis-200401-wss-wssecurity-utility-1.0.xsd">'
        "<wsse:UsernameToken>"
        f"<wsse:Username>{safe_user}</wsse:Username>"
        '<wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/'
        f'oasis-200401-wss-username-token-profile-1.0#PasswordDigest">{digest_b64}</wsse:Password>'
        '<wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/'
        f'oasis-200401-wss-soap-message-security-1.0#Base64Binary">{nonce_b64}</wsse:Nonce>'
        f"<wsu:Created>{created}</wsu:Created>"
        "</wsse:UsernameToken>"
        "</wsse:Security>"
    )


def _wrap_soap(body_xml: str, user: str, password: str) -> str:
    wsse = build_wsse_header(user, password) if user else ""
    header = f"<s:Header>{wsse}</s:Header>" if wsse else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
        f"{header}<s:Body>{body_xml}</s:Body></s:Envelope>"
    )


def parse_service_xaddr(xml_text: str, service_name: str) -> str | None:
    """Extract XAddr URL for an ONVIF service (e.g. PTZ, Media, Imaging) from GetCapabilities."""
    if not xml_text or not service_name:
        return None
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    suffix = f"}}{service_name}"
    for elem in root.iter():
        if elem.tag.endswith(suffix) or elem.tag == service_name:
            for child in elem:
                if (child.tag.endswith("}XAddr") or child.tag == "XAddr") and child.text:
                    url = child.text.strip()
                    if url:
                        return url
    return None


def parse_ptz_xaddr(xml_text: str) -> str | None:
    """Extract PTZ service XAddr URL from an ONVIF GetCapabilities response."""
    return parse_service_xaddr(xml_text, "PTZ")


def parse_video_source_token(xml_text: str) -> str | None:
    """Extract the first VideoSource token from an ONVIF Media GetVideoSources response."""
    if not xml_text:
        return None
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    for elem in root.iter():
        if elem.tag.endswith("}VideoSources") or elem.tag == "VideoSources":
            token = (elem.attrib.get("token") or "").strip()
            if token:
                return token
    return None


def parse_zoom_status(xml_text: str) -> float | None:
    """Extract normalized zoom `[0.0, 1.0]` from an ONVIF GetStatus response."""
    if not xml_text:
        return None
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    for elem in root.iter():
        if elem.tag.endswith("}Zoom") or elem.tag == "Zoom":
            raw_x = elem.attrib.get("x")
            if raw_x is None:
                continue
            try:
                val = float(raw_x)
            except (TypeError, ValueError):
                return None
            return max(0.0, min(1.0, val))
    return None


def build_continuous_move_body(profile_token: str, direction: str, speed: float) -> str:
    """Build ONVIF ContinuousMove SOAP body for a cardinal pan/tilt direction."""
    vx_unit, vy_unit = _DIR_VECTORS.get(direction, (-1.0, 0.0))
    mag = max(0.01, min(1.0, float(speed)))
    vx = round(vx_unit * mag, 4)
    vy = round(vy_unit * mag, 4)
    safe_token = escape(profile_token)
    return (
        '<ContinuousMove xmlns="http://www.onvif.org/ver20/ptz/wsdl">'
        f"<ProfileToken>{safe_token}</ProfileToken>"
        "<Velocity>"
        '<PanTilt x="'
        f'{vx}" y="{vy}" '
        'space="http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace" '
        'xmlns="http://www.onvif.org/ver10/schema"/>'
        "</Velocity>"
        "</ContinuousMove>"
    )


def build_stop_body(profile_token: str) -> str:
    """Build ONVIF Stop SOAP body halting both PanTilt and Zoom motion."""
    safe_token = escape(profile_token)
    return (
        '<Stop xmlns="http://www.onvif.org/ver20/ptz/wsdl">'
        f"<ProfileToken>{safe_token}</ProfileToken>"
        "<PanTilt>true</PanTilt>"
        "<Zoom>true</Zoom>"
        "</Stop>"
    )


def build_focus_move_body(
    video_source_token: str,
    direction: str,
    speed: float = DEFAULT_FOCUS_SPEED,
) -> str:
    """Build ONVIF Imaging Continuous Move SOAP body for near (`in`) or far (`out`) focus."""
    sign = 1.0 if direction in ("in", "near", "+", "plus") else -1.0
    mag = max(0.05, min(1.0, abs(float(speed))))
    vel = round(sign * mag, 4)
    safe_token = escape(video_source_token)
    return (
        '<Move xmlns="http://www.onvif.org/ver20/imaging/wsdl">'
        f"<VideoSourceToken>{safe_token}</VideoSourceToken>"
        "<Focus>"
        '<Continuous xmlns="http://www.onvif.org/ver10/schema">'
        f"<Speed>{vel}</Speed>"
        "</Continuous>"
        "</Focus>"
        "</Move>"
    )


def build_focus_zero_speed_body(video_source_token: str) -> str:
    """Build ONVIF Imaging Continuous Move SOAP body with Speed=0 as a stop fallback."""
    safe_token = escape(video_source_token)
    return (
        '<Move xmlns="http://www.onvif.org/ver20/imaging/wsdl">'
        f"<VideoSourceToken>{safe_token}</VideoSourceToken>"
        "<Focus>"
        '<Continuous xmlns="http://www.onvif.org/ver10/schema">'
        "<Speed>0</Speed>"
        "</Continuous>"
        "</Focus>"
        "</Move>"
    )


def build_focus_stop_body(video_source_token: str) -> str:
    """Build ONVIF Imaging Stop SOAP body halting continuous focus motion."""
    safe_token = escape(video_source_token)
    return (
        '<Stop xmlns="http://www.onvif.org/ver20/imaging/wsdl">'
        f"<VideoSourceToken>{safe_token}</VideoSourceToken>"
        "</Stop>"
    )


def build_focus_auto_body(video_source_token: str) -> str:
    """Build ONVIF Imaging SetImagingSettings SOAP body enabling AutoFocusMode=AUTO."""
    safe_token = escape(video_source_token)
    return (
        '<SetImagingSettings xmlns="http://www.onvif.org/ver20/imaging/wsdl">'
        f"<VideoSourceToken>{safe_token}</VideoSourceToken>"
        '<ImagingSettings xmlns="http://www.onvif.org/ver10/schema">'
        "<Focus><AutoFocusMode>AUTO</AutoFocusMode></Focus>"
        "</ImagingSettings>"
        "<ForcePersistence>true</ForcePersistence>"
        "</SetImagingSettings>"
    )


def _is_redacted_secret(value: str) -> bool:
    """Return True when Frigate /api/config masked a camera password (e.g. __FRIGATE_REDACTED__)."""
    val = str(value or "").strip()
    if not val:
        return True
    if val.startswith("__FRIGATE") or val.startswith("{FRIGATE"):
        return True
    return len(val) >= 3 and set(val) == {"*"}


class PtzZoomTracker:
    """Tracks camera optical zoom state via ONVIF GetStatus + time-integrated zoom estimation."""

    def __init__(
        self, *, full_travel_seconds: float = DEFAULT_FULL_ZOOM_TRAVEL_SECONDS
    ) -> None:
        self._full_travel_seconds = max(0.5, float(full_travel_seconds))
        self._onvif: dict[str, dict[str, Any]] = {}
        self._zoom_norm: dict[str, float] = {}
        self._onvif_reports_zoom: dict[str, bool] = {}
        self._zoom_motion: dict[str, tuple[str, float]] = {}

    def clear(self) -> None:
        """Reset all stored ONVIF endpoints and zoom states."""
        self._onvif.clear()
        self._zoom_norm.clear()
        self._onvif_reports_zoom.clear()
        self._zoom_motion.clear()

    def update_onvif_configs(
        self,
        frigate_cfg: Mapping[str, Any],
        ptz_map: Mapping[str, Mapping[str, Any]],
        *,
        secret_passwords: Mapping[str, str] | None = None,
    ) -> None:
        """Extract ONVIF host/credentials and profile tokens from Frigate config + ptz/info."""
        raw_cams = frigate_cfg.get("cameras") if isinstance(frigate_cfg, Mapping) else None
        if not isinstance(raw_cams, Mapping):
            return
        secrets_map = secret_passwords if isinstance(secret_passwords, Mapping) else {}
        new_configs: dict[str, dict[str, Any]] = {}
        for cid, cdata in raw_cams.items():
            if not isinstance(cdata, Mapping):
                continue
            onvif = cdata.get("onvif")
            if not isinstance(onvif, Mapping) or not onvif.get("host"):
                continue
            cam_id = str(cid)
            host = str(onvif.get("host") or "").strip()
            try:
                port = int(onvif.get("port") or 80)
            except (TypeError, ValueError):
                port = 80
            user = str(onvif.get("user") or "")
            raw_pwd = str(onvif.get("password") or "")
            if _is_redacted_secret(raw_pwd):
                password = str(secrets_map.get(cam_id) or "").strip()
            else:
                password = raw_pwd
            pinfo = ptz_map.get(cam_id)
            profiles = pinfo.get("profiles") if isinstance(pinfo, Mapping) else None
            token = ""
            if isinstance(profiles, (list, tuple)) and profiles:
                first = profiles[0]
                if isinstance(first, Mapping):
                    token = str(first.get("token") or "").strip()
            prev = self._onvif.get(cam_id)
            same_endpoint = bool(
                prev
                and prev.get("host") == host
                and prev.get("port") == port
                and prev.get("password") == password
            )
            new_configs[cam_id] = {
                "host": host,
                "port": port,
                "user": user,
                "password": password,
                "profile_token": token,
                "ptz_xaddr": prev.get("ptz_xaddr") if same_endpoint else None,
                "imaging_xaddr": prev.get("imaging_xaddr") if same_endpoint else None,
                "media_xaddr": prev.get("media_xaddr") if same_endpoint else None,
                "video_source_token": prev.get("video_source_token") if same_endpoint else None,
                "imaging_stop_supported": (
                    prev.get("imaging_stop_supported") if same_endpoint else None
                ),
                "hi3510_cgi": prev.get("hi3510_cgi") if same_endpoint else None,
            }
        self._onvif = new_configs

    def has_onvif(self, camera_id: str) -> bool:
        """Return True when ONVIF host and profile token are available for `camera_id`."""
        cfg = self._onvif.get(camera_id)
        return bool(cfg and cfg.get("host") and cfg.get("profile_token"))

    def _compute_motion_delta(
        self, camera_id: str, now_mono: float
    ) -> float:
        motion = self._zoom_motion.get(camera_id)
        if not motion:
            return 0.0
        direction, started = motion
        dt = max(0.0, float(now_mono) - float(started))
        sign = 1.0 if direction == "in" else -1.0
        return sign * (dt / self._full_travel_seconds)

    def get_zoom_norm(
        self, camera_id: str, *, now_mono: float | None = None
    ) -> float:
        """Return current normalized zoom `[0.0, 1.0]` including active zoom travel."""
        base = self._zoom_norm.get(camera_id, 0.0)
        if camera_id in self._zoom_motion:
            now = time.monotonic() if now_mono is None else float(now_mono)
            base += self._compute_motion_delta(camera_id, now)
        return max(0.0, min(1.0, round(base, 4)))

    def get_divider(self, camera_id: str, *, now_mono: float | None = None) -> float:
        """Return effective zoom divider for `camera_id`."""
        return compute_zoom_divider(self.get_zoom_norm(camera_id, now_mono=now_mono))

    def on_zoom_start(
        self, camera_id: str, direction: str, *, now_mono: float | None = None
    ) -> None:
        """Start tracking continuous zoom movement in `direction` (`in` / `out`)."""
        now = time.monotonic() if now_mono is None else float(now_mono)
        if camera_id in self._zoom_motion:
            self.on_zoom_stop(camera_id, now_mono=now)
        zdir = "in" if direction == "in" else "out"
        self._zoom_motion[camera_id] = (zdir, now)

    def on_zoom_stop(
        self, camera_id: str, *, now_mono: float | None = None
    ) -> float:
        """Commit elapsed zoom movement into `_zoom_norm` and return new level."""
        now = time.monotonic() if now_mono is None else float(now_mono)
        if camera_id not in self._zoom_motion:
            return self.get_zoom_norm(camera_id, now_mono=now)
        delta = self._compute_motion_delta(camera_id, now)
        self._zoom_motion.pop(camera_id, None)
        updated = max(0.0, min(1.0, round(self._zoom_norm.get(camera_id, 0.0) + delta, 4)))
        self._zoom_norm[camera_id] = updated
        return updated

    def on_home(self, camera_id: str) -> None:
        """Reset zoom estimate when returning to home preset."""
        self._zoom_motion.pop(camera_id, None)
        self._zoom_norm[camera_id] = 0.0

    async def _post_soap(
        self,
        session: aiohttp.ClientSession,
        url: str,
        body_xml: str,
        user: str,
        password: str,
        *,
        timeout: float,
    ) -> tuple[int, str]:
        envelope = _wrap_soap(body_xml, user, password)
        kwargs: dict[str, Any] = {}
        if aiohttp is not None and hasattr(aiohttp, "ClientTimeout"):
            kwargs["timeout"] = aiohttp.ClientTimeout(total=timeout)
        async with session.post(
            url,
            data=envelope.encode("utf-8"),
            headers={"Content-Type": "application/soap+xml; charset=utf-8"},
            **kwargs,
        ) as resp:
            text = await resp.text()
            return resp.status, text

    async def async_ensure_xaddr(
        self, session: aiohttp.ClientSession, camera_id: str
    ) -> str | None:
        """Discover and cache ONVIF PTZ service XAddr via GetCapabilities."""
        cfg = self._onvif.get(camera_id)
        if not cfg or not cfg.get("host"):
            return None
        cached = cfg.get("ptz_xaddr")
        if cached:
            return str(cached)
        device_url = f"http://{cfg['host']}:{cfg['port']}/onvif/device_service"
        body = (
            '<GetCapabilities xmlns="http://www.onvif.org/ver10/device/wsdl">'
            "<Category>PTZ</Category>"
            "</GetCapabilities>"
        )
        try:
            status, text = await self._post_soap(
                session, device_url, body, cfg["user"], cfg["password"], timeout=1.0
            )
            if status == 200:
                xaddr = parse_ptz_xaddr(text)
                if xaddr:
                    cfg["ptz_xaddr"] = xaddr
                    return xaddr
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("ONVIF GetCapabilities failed for %s: %s", camera_id, err)
        return None

    async def async_refresh_status(
        self, session: aiohttp.ClientSession, camera_id: str
    ) -> float | None:
        """Poll ONVIF GetStatus to synchronize real optical zoom when supported."""
        if not self.has_onvif(camera_id):
            return None
        cfg = self._onvif[camera_id]
        xaddr = await self.async_ensure_xaddr(session, camera_id)
        if not xaddr:
            return None
        safe_token = escape(cfg["profile_token"])
        body = (
            '<GetStatus xmlns="http://www.onvif.org/ver20/ptz/wsdl">'
            f"<ProfileToken>{safe_token}</ProfileToken>"
            "</GetStatus>"
        )
        try:
            status, text = await self._post_soap(
                session, xaddr, body, cfg["user"], cfg["password"], timeout=0.8
            )
            if status != 200:
                return None
            zoom_val = parse_zoom_status(text)
            if zoom_val is None:
                return None
            if zoom_val > 0.001:
                self._onvif_reports_zoom[camera_id] = True
                self._zoom_norm[camera_id] = round(zoom_val, 4)
            elif self._onvif_reports_zoom.get(camera_id) or self._zoom_norm.get(camera_id, 0.0) == 0.0:
                self._zoom_norm[camera_id] = 0.0
            return self._zoom_norm.get(camera_id, 0.0)
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("ONVIF GetStatus failed for %s: %s", camera_id, err)
            return None

    async def async_onvif_move(
        self,
        session: aiohttp.ClientSession,
        camera_id: str,
        direction: str,
        speed: float,
    ) -> bool:
        """Send ONVIF ContinuousMove with explicit scaled pan/tilt speed."""
        if not self.has_onvif(camera_id):
            return False
        cfg = self._onvif[camera_id]
        xaddr = await self.async_ensure_xaddr(session, camera_id)
        if not xaddr:
            return False
        body = build_continuous_move_body(cfg["profile_token"], direction, speed)
        try:
            status, _ = await self._post_soap(
                session, xaddr, body, cfg["user"], cfg["password"], timeout=1.0
            )
            return status == 200
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("ONVIF ContinuousMove failed for %s: %s", camera_id, err)
            return False

    async def async_onvif_stop(
        self, session: aiohttp.ClientSession, camera_id: str
    ) -> bool:
        """Send ONVIF Stop to halt an active ContinuousMove."""
        if not self.has_onvif(camera_id):
            return False
        cfg = self._onvif[camera_id]
        xaddr = await self.async_ensure_xaddr(session, camera_id)
        if not xaddr:
            return False
        body = build_stop_body(cfg["profile_token"])
        try:
            status, _ = await self._post_soap(
                session, xaddr, body, cfg["user"], cfg["password"], timeout=1.0
            )
            return status == 200
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("ONVIF Stop failed for %s: %s", camera_id, err)
            return False

    async def _get_hi3510(
        self,
        session: aiohttp.ClientSession,
        camera_id: str,
        url: str,
        *,
        timeout: float = 1.0,
    ) -> tuple[int, str]:
        cfg = self._onvif[camera_id]
        headers: dict[str, str] = {}
        user = str(cfg.get("user") or "")
        password = str(cfg.get("password") or "")
        if user:
            token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        kwargs: dict[str, Any] = {"headers": headers}
        if aiohttp is not None and hasattr(aiohttp, "ClientTimeout"):
            kwargs["timeout"] = aiohttp.ClientTimeout(total=timeout)
        async with session.get(url, **kwargs) as resp:
            text = await resp.text()
            return resp.status, text

    async def async_ensure_hi3510_cgi(
        self, session: aiohttp.ClientSession, camera_id: str
    ) -> bool:
        """Detect and cache whether the camera exposes Hi3510 HTTP PTZ/focus CGI."""
        cfg = self._onvif.get(camera_id)
        if not cfg or not cfg.get("host"):
            return False
        cached = cfg.get("hi3510_cgi")
        if cached is not None:
            return bool(cached)
        probe_url = f"http://{cfg['host']}/cgi-bin/hi3510/param.cgi?cmd=getlanguage"
        try:
            status, _ = await self._get_hi3510(session, camera_id, probe_url, timeout=0.8)
            supported = status == 200
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("Hi3510 CGI probe failed for %s: %s", camera_id, err)
            supported = False
        cfg["hi3510_cgi"] = supported
        return supported

    async def async_hi3510_move(
        self,
        session: aiohttp.ClientSession,
        camera_id: str,
        direction: str,
        speed: int,
    ) -> bool:
        """Start continuous pan/tilt via Hi3510 HTTP CGI with explicit integer speed (1..63)."""
        if not await self.async_ensure_hi3510_cgi(session, camera_id):
            return False
        cfg = self._onvif[camera_id]
        act = direction if direction in ("left", "right", "up", "down") else "left"
        url = build_hi3510_ptz_url(cfg["host"], act, step=0, speed=speed)
        try:
            status, _ = await self._get_hi3510(session, camera_id, url, timeout=1.0)
            return status == 200
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("Hi3510 CGI move failed for %s: %s", camera_id, err)
            return False

    async def async_hi3510_stop(
        self, session: aiohttp.ClientSession, camera_id: str
    ) -> bool:
        """Stop an active Hi3510 CGI PTZ or focus motion."""
        cfg = self._onvif.get(camera_id)
        if not cfg or not cfg.get("host"):
            return False
        url = build_hi3510_ptz_url(
            cfg["host"], "stop", step=0, speed=DEFAULT_HI3510_BASE_SPEED
        )
        try:
            status, _ = await self._get_hi3510(session, camera_id, url, timeout=1.0)
            return status == 200
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("Hi3510 CGI stop failed for %s: %s", camera_id, err)
            return False

    async def async_ensure_imaging(
        self, session: aiohttp.ClientSession, camera_id: str
    ) -> tuple[str, str] | None:
        """Discover and cache ONVIF Imaging XAddr and VideoSourceToken."""
        cfg = self._onvif.get(camera_id)
        if not cfg or not cfg.get("host"):
            return None
        cached_img = cfg.get("imaging_xaddr")
        cached_tok = cfg.get("video_source_token")
        if cached_img and cached_tok:
            return str(cached_img), str(cached_tok)

        imaging_xaddr = str(cached_img) if cached_img else None
        media_xaddr = str(cfg.get("media_xaddr")) if cfg.get("media_xaddr") else None
        if not imaging_xaddr or not media_xaddr:
            device_url = f"http://{cfg['host']}:{cfg['port']}/onvif/device_service"
            body = (
                '<GetCapabilities xmlns="http://www.onvif.org/ver10/device/wsdl">'
                "<Category>All</Category>"
                "</GetCapabilities>"
            )
            try:
                status, text = await self._post_soap(
                    session, device_url, body, cfg["user"], cfg["password"], timeout=1.0
                )
                if status == 200:
                    imaging_xaddr = imaging_xaddr or parse_service_xaddr(text, "Imaging")
                    media_xaddr = media_xaddr or parse_service_xaddr(text, "Media")
                    if not cfg.get("ptz_xaddr"):
                        ptz_xaddr = parse_service_xaddr(text, "PTZ")
                        if ptz_xaddr:
                            cfg["ptz_xaddr"] = ptz_xaddr
                    if imaging_xaddr:
                        cfg["imaging_xaddr"] = imaging_xaddr
                    if media_xaddr:
                        cfg["media_xaddr"] = media_xaddr
            except _NETWORK_ERRORS as err:
                _LOGGER.debug("ONVIF GetCapabilities(All) failed for %s: %s", camera_id, err)
                return None

        if not imaging_xaddr:
            return None

        vsrc_token = str(cached_tok) if cached_tok else None
        if not vsrc_token and media_xaddr:
            body_vs = '<GetVideoSources xmlns="http://www.onvif.org/ver10/media/wsdl"/>'
            try:
                status, text = await self._post_soap(
                    session, media_xaddr, body_vs, cfg["user"], cfg["password"], timeout=1.0
                )
                if status == 200:
                    vsrc_token = parse_video_source_token(text)
                    if vsrc_token:
                        cfg["video_source_token"] = vsrc_token
            except _NETWORK_ERRORS as err:
                _LOGGER.debug("ONVIF GetVideoSources failed for %s: %s", camera_id, err)
                return None

        if not vsrc_token:
            return None
        return imaging_xaddr, vsrc_token

    async def async_onvif_focus_move(
        self,
        session: aiohttp.ClientSession,
        camera_id: str,
        direction: str,
        speed: float = DEFAULT_FOCUS_SPEED,
    ) -> bool:
        """Start focus motion using optimal model protocol (Hi3510 CGI first, ONVIF Imaging fallback)."""
        if await self.async_ensure_hi3510_cgi(session, camera_id):
            cfg = self._onvif[camera_id]
            act = "focusout" if direction in ("in", "near", "+", "plus") else "focusin"
            url = build_hi3510_ptz_url(
                cfg["host"], act, step=0, speed=DEFAULT_HI3510_FOCUS_SPEED
            )
            try:
                status, _ = await self._get_hi3510(session, camera_id, url, timeout=1.0)
                if status == 200:
                    return True
            except _NETWORK_ERRORS as err:
                _LOGGER.debug("Hi3510 focus move failed for %s: %s", camera_id, err)

        ensured = await self.async_ensure_imaging(session, camera_id)
        if not ensured:
            return False
        imaging_xaddr, vsrc_token = ensured
        cfg = self._onvif[camera_id]
        body = build_focus_move_body(vsrc_token, direction, speed)
        try:
            status, _ = await self._post_soap(
                session, imaging_xaddr, body, cfg["user"], cfg["password"], timeout=1.0
            )
            return status == 200
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("ONVIF Imaging Move failed for %s: %s", camera_id, err)
            return False

    async def async_onvif_focus_stop(
        self, session: aiohttp.ClientSession, camera_id: str
    ) -> bool:
        """Stop focus via Hi3510 CGI when active for the model, otherwise ONVIF Imaging Stop/fallback."""
        cfg = self._onvif.get(camera_id)
        if cfg and cfg.get("hi3510_cgi"):
            if await self.async_hi3510_stop(session, camera_id):
                return True

        ensured = await self.async_ensure_imaging(session, camera_id)
        if not ensured:
            return False
        imaging_xaddr, vsrc_token = ensured
        cfg = self._onvif[camera_id]

        if cfg.get("imaging_stop_supported") is not False:
            try:
                status, _ = await self._post_soap(
                    session,
                    imaging_xaddr,
                    build_focus_stop_body(vsrc_token),
                    cfg["user"],
                    cfg["password"],
                    timeout=1.0,
                )
                if status == 200:
                    cfg["imaging_stop_supported"] = True
                    return True
                if status in (400, 405, 500, 501):
                    cfg["imaging_stop_supported"] = False
            except _NETWORK_ERRORS as err:
                _LOGGER.debug("ONVIF Imaging Stop failed for %s: %s", camera_id, err)

        # Fallback for firmware like ASECAM where Imaging.Stop returns ActionNotSupported
        zero_ok = False
        try:
            status, _ = await self._post_soap(
                session,
                imaging_xaddr,
                build_focus_zero_speed_body(vsrc_token),
                cfg["user"],
                cfg["password"],
                timeout=1.0,
            )
            zero_ok = status == 200
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("ONVIF Imaging Move(Speed=0) failed for %s: %s", camera_id, err)

        ptz_ok = False
        if self.has_onvif(camera_id):
            ptz_ok = await self.async_onvif_stop(session, camera_id)

        return zero_ok or ptz_ok

    async def async_onvif_autofocus(
        self, session: aiohttp.ClientSession, camera_id: str
    ) -> bool:
        """Включает однократный/автоматический режим фокусировки через ONVIF Imaging."""
        ensured = await self.async_ensure_imaging(session, camera_id)
        if not ensured:
            return False
        imaging_xaddr, vsrc_token = ensured
        cfg = self._onvif[camera_id]
        body = build_focus_auto_body(vsrc_token)
        try:
            status, _ = await self._post_soap(
                session, imaging_xaddr, body, cfg["user"], cfg["password"], timeout=1.5
            )
            return status == 200
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("ONVIF Imaging AutoFocus failed for %s: %s", camera_id, err)
            return False
