"""HTTP, SSE, APK download, and go2rtc WebRTC/MP4 proxy views for TV Cameras."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import re
from typing import Any

import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .camera_manager import AliceCameraManager
from .cameras import (
    CAMERA_ID_RE,
    STREAM_ID_RE,
    is_authorized_request,
    normalize_grid_layout,
    normalize_grid_mode,
    render_qr_svg,
)
from .const import (
    ALL_CAMERA_ACTIONS,
    DATA_CAMERA_MANAGER,
    DEFAULT_CAMERAS_APK_URL,
    DOMAIN,
    PTZ_CAMERA_ACTIONS,
    SERVICE_DESCRIBE_CAMERA,
    SERVICE_REVIEW_SUMMARY,
    SERVICE_SHOW_EVENT,
    SERVICE_SYNC_INTENTS,
)
from .pairing import (
    AuthResult,
    DEVICE_ROLE_ADMIN,
    DEVICE_ROLE_PTZ,
    PAIRING_TTL_SECONDS,
    build_pair_deep_link,
    has_proxy_headers,
    is_private_lan_ip,
    role_allows,
)

_LOGGER = logging.getLogger(__name__)

EVENT_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,80}$")

FRONTEND_DIR = Path(__file__).parent / "frontend"
ASSET_CONTENT_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}


def _get_manager(hass: HomeAssistant) -> AliceCameraManager | None:
    mgr = hass.data.get(DOMAIN, {}).get(DATA_CAMERA_MANAGER)
    if isinstance(mgr, AliceCameraManager) and mgr.enabled:
        return mgr
    return None


def _extract_token(request: web.Request) -> str | None:
    tok = request.query.get("token")
    if tok:
        return tok
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    cookie_tok = request.cookies.get("alice_cam_token")
    if cookie_tok:
        return cookie_tok.strip() or None
    return None


def _is_https_request(request: web.Request) -> bool:
    proto = str(request.headers.get("X-Forwarded-Proto") or "").strip().lower()
    return request.scheme == "https" or proto == "https"


def _is_external_request(request: web.Request) -> bool:
    """Return True when the request arrived via reverse proxy or a non-LAN IP."""
    return has_proxy_headers(request.headers) or not is_private_lan_ip(request.remote)


def _authorize(request: web.Request, mgr: AliceCameraManager) -> AuthResult:
    return mgr.authorize_http_request(
        request.remote,
        _extract_token(request),
        request.headers,
    )


_PANEL_AUTH_HTML = """<!doctype html>
<html lang="ru">
  <head><meta charset="utf-8" /><title>Alice TV Камеры</title></head>
  <body style="background:#0b1018;color:#e5e7eb;font-family:sans-serif;display:flex;flex-direction:column;gap:14px;align-items:center;justify-content:center;height:100vh;margin:0;padding:20px;text-align:center">
    <div id="msg">Авторизация панели Home Assistant...</div>
    <button id="retry" style="display:none;padding:10px 18px;border-radius:8px;border:1px solid #38bdf8;background:#0f172a;color:#e5e7eb;cursor:pointer;font-size:14px">Повторить</button>
    <script>
      const msgEl = document.getElementById("msg");
      const retryBtn = document.getElementById("retry");
      const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

      function readStoredToken() {
        try {
          const raw = localStorage.getItem("hassTokens");
          const parsed = raw ? JSON.parse(raw) : null;
          return (parsed && parsed.access_token) || "";
        } catch (_) {
          return "";
        }
      }

      async function findParentHass() {
        for (let i = 0; i < 20; i++) {
          try {
            const ha = window.parent && window.parent.document
              ? window.parent.document.querySelector("home-assistant")
              : null;
            if (ha && ha.hass) return ha.hass;
          } catch (_) {
            return null;
          }
          await sleep(150);
        }
        return null;
      }

      async function runAuth() {
        retryBtn.style.display = "none";
        msgEl.textContent = "Авторизация панели Home Assistant...";
        try {
          let resp = null;
          const hass = await findParentHass();
          if (hass && typeof hass.fetchWithAuth === "function") {
            resp = await hass.fetchWithAuth("/api/alice_tv_control/panel/auth", {
              method: "POST",
              credentials: "same-origin",
            });
          } else {
            const tok = (hass && hass.auth && hass.auth.data && hass.auth.data.access_token)
              || readStoredToken();
            if (!tok) {
              msgEl.textContent = "Откройте эту страницу внутри авторизованного Home Assistant.";
              retryBtn.style.display = "inline-block";
              return;
            }
            resp = await fetch("/api/alice_tv_control/panel/auth", {
              method: "POST",
              headers: { "Authorization": "Bearer " + tok },
              credentials: "same-origin",
            });
          }
          if (resp && resp.ok) {
            window.location.reload();
          } else {
            msgEl.textContent = "Ошибка авторизации панели (" + (resp ? resp.status : "?") + ").";
            retryBtn.style.display = "inline-block";
          }
        } catch (err) {
          msgEl.textContent = "Требуется авторизация Home Assistant.";
          retryBtn.style.display = "inline-block";
        }
      }

      retryBtn.addEventListener("click", runAuth);
      runAuth();
    </script>
  </body>
</html>
"""


class TvCamerasPageView(HomeAssistantView):
    """Serve TV Cameras SPA (`tv_cameras.html`) with injected bootstrap config."""

    url = "/api/alice_tv_control/tv"
    name = "api:alice_tv_control:tv"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="Alice TV Control cameras module is disabled")
        is_panel = (request.query.get("panel") or "").strip().lower() in ("1", "true")
        auth = _authorize(request, mgr)
        if not auth.ok:
            if is_panel:
                return web.Response(
                    text=_PANEL_AUTH_HTML,
                    content_type="text/html",
                    headers={"Cache-Control": "no-store, no-cache, max-age=0"},
                )
            return web.Response(status=403, text="Forbidden")

        html_path = FRONTEND_DIR / "tv_cameras.html"
        raw_html = await hass.async_add_executor_job(
            lambda: html_path.read_text(encoding="utf-8") if html_path.is_file() else ""
        )
        if not raw_html:
            return web.Response(status=500, text="TV UI template missing")

        await mgr.async_refresh_cameras()
        area = (request.query.get("area") or mgr.default_area_id()).strip()
        raw_session = (request.query.get("session") or "").strip()
        initial_camera = (request.query.get("camera") or "").strip() or None
        initial_mode = (request.query.get("mode") or "").strip() or None
        raw_grid_mode = (request.query.get("grid_mode") or "").strip().lower()
        grid_mode_override = normalize_grid_mode(raw_grid_mode) if raw_grid_mode else None
        token = _extract_token(request) or ""

        state_payload = mgr.build_state_payload(area, session_id=raw_session or None)
        state_payload["apk_direct_url"] = mgr.apk_url or DEFAULT_CAMERAS_APK_URL
        is_external = _is_external_request(request)
        bootstrap = {
            "area": area,
            "sessionId": raw_session,
            "initialCamera": initial_camera,
            "initialMode": initial_mode,
            "gridModeOverride": grid_mode_override,
            "isPanel": is_panel,
            "isExternal": is_external,
            "transports": mgr.get_transport_plan(is_external=is_external),
            "token": token,
            "role": auth.role,
            "state": state_payload,
        }
        html = raw_html.replace(
            "= __ALICE_CAM_BOOTSTRAP__",
            "= " + json.dumps(bootstrap, ensure_ascii=False).replace("</", "<\\/"),
            1,
        )
        ver_suffix = "v=17"
        if token:
            from urllib.parse import quote
            q_tok = quote(token, safe="")
            html = html.replace(
                "/api/alice_tv_control/tv/assets/tv_cameras.css",
                f"/api/alice_tv_control/tv/assets/tv_cameras.css?token={q_tok}&{ver_suffix}",
            ).replace(
                "/api/alice_tv_control/tv/assets/app.js",
                f"/api/alice_tv_control/tv/assets/app.js?token={q_tok}&{ver_suffix}",
            )
        else:
            html = html.replace(
                "/api/alice_tv_control/tv/assets/tv_cameras.css",
                f"/api/alice_tv_control/tv/assets/tv_cameras.css?{ver_suffix}",
            ).replace(
                "/api/alice_tv_control/tv/assets/app.js",
                f"/api/alice_tv_control/tv/assets/app.js?{ver_suffix}",
            )
        resp = web.Response(
            text=html,
            content_type="text/html",
            headers={"Cache-Control": "no-store, no-cache, max-age=0"},
        )
        if token:
            resp.set_cookie(
                "alice_cam_token",
                token,
                path="/api/alice_tv_control/",
                httponly=True,
                samesite="Lax",
                secure=_is_https_request(request),
            )
        return resp


class TvCamerasAssetView(HomeAssistantView):
    """Serve static CSS/JS/ES-module assets for TV Cameras UI."""

    url = "/api/alice_tv_control/tv/assets/{asset_path:.*}"
    name = "api:alice_tv_control:tv_assets"
    requires_auth = False

    async def get(self, request: web.Request, asset_path: str) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")

        rel = asset_path.strip("/")
        if not rel or ".." in rel.split("/") or "\\" in rel:
            return web.Response(status=404, text="not found")

        base_dir = FRONTEND_DIR.resolve()
        target = (FRONTEND_DIR / rel).resolve()
        if not target.is_relative_to(base_dir):
            return web.Response(status=404, text="not found")

        ctype = ASSET_CONTENT_TYPES.get(target.suffix.lower())
        if not ctype:
            return web.Response(status=404, text="not found")

        data = await hass.async_add_executor_job(
            lambda: target.read_bytes() if target.is_file() else None
        )
        if data is None:
            return web.Response(status=404, text="not found")
        return web.Response(
            body=data,
            headers={
                "Content-Type": ctype,
                "Cache-Control": "no-store, no-cache, max-age=0",
            },
        )


class TvCamerasApkView(HomeAssistantView):
    """Download bundled/local Android TV APK or redirect to GitHub Release asset."""

    url = "/api/alice_tv_control/app.apk"
    name = "api:alice_tv_control:app_apk"
    requires_auth = False

    async def get(self, request: web.Request) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")

        local_apk = mgr.find_local_apk_path()
        if local_apk is not None:
            return web.FileResponse(
                path=local_apk,
                headers={
                    "Content-Type": "application/vnd.android.package-archive",
                    "Content-Disposition": 'attachment; filename="alice-tv-cameras.apk"',
                    "Cache-Control": "no-cache",
                },
            )
        if mgr.apk_url:
            raise web.HTTPFound(location=mgr.apk_url)
        return web.Response(status=404, text="APK not available")


class TvCamerasApkQrView(HomeAssistantView):
    """Serve local SVG QR code pointing to the Android TV APK download URL."""

    url = "/api/alice_tv_control/apk_qr.svg"
    name = "api:alice_tv_control:apk_qr"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = hass.data.get(DOMAIN, {}).get(DATA_CAMERA_MANAGER)
        apk_url = (
            mgr.apk_url
            if isinstance(mgr, AliceCameraManager) and mgr.apk_url
            else DEFAULT_CAMERAS_APK_URL
        )
        svg = await hass.async_add_executor_job(render_qr_svg, apk_url)
        if svg is None:
            return web.Response(status=503, text="QR encoder unavailable")
        return web.Response(
            body=svg,
            content_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=300"},
        )


class TvCamerasStateView(HomeAssistantView):
    """Return current room viewer state & camera list."""

    url = "/api/alice_tv_control/cameras/state"
    name = "api:alice_tv_control:cameras_state"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")

        force = request.query.get("refresh") in ("1", "true")
        await mgr.async_refresh_cameras(force=force)
        area = (request.query.get("area") or mgr.default_area_id()).strip()
        raw_session = (request.query.get("session") or "").strip() or None
        payload = mgr.build_state_payload(area, session_id=raw_session)
        payload["apk_direct_url"] = mgr.apk_url or DEFAULT_CAMERAS_APK_URL
        return web.json_response(payload)


class TvCamerasEventsView(HomeAssistantView):
    """SSE (`text/event-stream`) pushing live camera/PTZ state changes to TVs."""

    url = "/api/alice_tv_control/cameras/events"
    name = "api:alice_tv_control:cameras_events"
    requires_auth = False

    async def get(self, request: web.Request) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")

        area = (request.query.get("area") or mgr.default_area_id()).strip()
        raw_session = (request.query.get("session") or "").strip() or None
        sid, aid = mgr.resolve_session_id(raw_session, area)
        await mgr.async_refresh_cameras()

        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
        await response.prepare(request)

        q = mgr.subscribe(aid, session_id=sid)
        try:
            init_payload = json.dumps(
                mgr.build_state_payload(aid, session_id=sid), ensure_ascii=False
            )
            await response.write(f"event: state\ndata: {init_payload}\n\n".encode("utf-8"))
            pending_vision = mgr.get_vision_overlay(sid)
            if pending_vision:
                v_payload = json.dumps(pending_vision, ensure_ascii=False)
                await response.write(
                    f"event: vision_display\ndata: {v_payload}\n\n".encode("utf-8")
                )

            while True:
                try:
                    event_type, payload = await asyncio.wait_for(q.get(), timeout=20.0)
                    encoded = json.dumps(payload, ensure_ascii=False)
                    await response.write(
                        f"event: {event_type}\ndata: {encoded}\n\n".encode("utf-8")
                    )
                except asyncio.TimeoutError:
                    await response.write(b": keepalive\n\n")
        except (asyncio.CancelledError, ConnectionResetError, aiohttp.ClientError):
            pass
        finally:
            mgr.unsubscribe(aid, q, session_id=sid)
        return response


class TvCamerasActionView(HomeAssistantView):
    """Handle UI / D-pad actions from the TV page."""

    url = "/api/alice_tv_control/cameras/action"
    name = "api:alice_tv_control:cameras_action"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        auth = _authorize(request, mgr)
        if not auth.ok:
            return web.Response(status=403, text="Forbidden")

        try:
            body: dict[str, Any] = await request.json()
        except Exception:  # noqa: BLE001
            return web.Response(status=400, text="invalid json")

        action = str(body.get("action") or "").strip()
        if action not in ALL_CAMERA_ACTIONS:
            return web.Response(status=400, text="unknown action")
        if action in PTZ_CAMERA_ACTIONS and not role_allows(auth.role, DEVICE_ROLE_PTZ):
            return web.Response(status=403, text="Forbidden: view-only device")

        area = str(body.get("area_id") or mgr.default_area_id()).strip()
        session_id = str(body.get("session_id") or "").strip() or None
        camera_id = str(body.get("camera_id") or "").strip() or None
        argument = str(body.get("argument") or "").strip() or None
        timed_ptz = bool(body.get("timed", False))
        keep_moving = bool(body.get("keep_moving", False))

        result = await mgr.async_execute_action(
            action=action,
            area_id=area,
            session_id=session_id,
            camera_id=camera_id,
            argument=argument,
            timed_ptz=timed_ptz,
            keep_moving=keep_moving,
            from_voice=False,
        )
        return web.json_response(result)


class TvCamerasSnapshotView(HomeAssistantView):
    """Proxy lightweight Frigate JPEG snapshots for the TV Grid."""

    url = "/api/alice_tv_control/cameras/snapshot/{camera}"
    name = "api:alice_tv_control:cameras_snapshot"
    requires_auth = False

    async def get(self, request: web.Request, camera: str) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")
        if not CAMERA_ID_RE.match(camera):
            return web.Response(status=400, text="invalid camera")

        h_param = request.query.get("h", "360")
        try:
            height = max(160, min(1080, int(h_param)))
        except ValueError:
            height = 360

        q_param = request.query.get("q", "65")
        try:
            quality = max(30, min(95, int(q_param)))
        except ValueError:
            quality = 65

        upstream = f"{mgr.frigate_url}/api/{camera}/latest.jpg?h={height}&quality={quality}"
        session = async_get_clientsession(hass)
        try:
            async with session.get(
                upstream, timeout=aiohttp.ClientTimeout(total=6)
            ) as resp:
                if resp.status != 200:
                    return web.Response(status=resp.status, text="snapshot unavailable")
                data = await resp.read()
        except aiohttp.ClientError as err:
            _LOGGER.debug("snapshot proxy %s failed: %s", camera, err)
            return web.Response(status=502, text="snapshot upstream error")

        return web.Response(
            body=data,
            content_type="image/jpeg",
            headers={"Cache-Control": "no-store, no-cache, max-age=0"},
        )


class TvCamerasWebRtcView(HomeAssistantView):
    """Proxy WebRTC SDP exchange to go2rtc `/api/webrtc?src={stream}`."""

    url = "/api/alice_tv_control/cameras/webrtc/{stream}"
    name = "api:alice_tv_control:cameras_webrtc"
    requires_auth = False

    async def post(self, request: web.Request, stream: str) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")
        if not STREAM_ID_RE.match(stream):
            return web.Response(status=400, text="invalid stream")

        raw_body = await request.read()
        ctype = request.headers.get("Content-Type", "application/sdp")
        try:
            status, resp_ctype, resp_body = await mgr.async_proxy_webrtc_offer(
                stream,
                raw_body,
                content_type=ctype,
                is_external=_is_external_request(request),
            )
            return web.Response(
                status=status,
                body=resp_body,
                content_type=resp_ctype,
            )
        except aiohttp.ClientError as err:
            _LOGGER.warning("webrtc proxy %s failed: %s", stream, err)
            return web.Response(status=502, text="webrtc upstream error")


class TvCamerasMp4StreamView(HomeAssistantView):
    """Proxy fMP4 HTTP video stream from go2rtc `/api/stream.mp4?src={stream}`."""

    url = "/api/alice_tv_control/cameras/stream/{stream}.mp4"
    name = "api:alice_tv_control:cameras_stream_mp4"
    requires_auth = False

    async def get(self, request: web.Request, stream: str) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")
        if not STREAM_ID_RE.match(stream):
            return web.Response(status=400, text="invalid stream")

        upstream = (
            f"{mgr.mosaic_url}/api/stream.mp4/{stream}"
            if (stream == "mosaic_grid" or stream.startswith("mosaic_"))
            else f"{mgr.go2rtc_url}/api/stream.mp4?src={stream}"
        )
        timeout = aiohttp.ClientTimeout(total=None, connect=8, sock_read=30)
        session = async_get_clientsession(hass)
        try:
            async with session.get(upstream, timeout=timeout) as resp:
                if resp.status != 200:
                    return web.Response(status=resp.status, text="stream unavailable")
                out = web.StreamResponse(
                    status=200,
                    headers={
                        "Content-Type": resp.headers.get("Content-Type", "video/mp4"),
                        "Cache-Control": "no-store",
                        "X-Accel-Buffering": "no",
                    },
                )
                await out.prepare(request)
                async for chunk in resp.content.iter_chunked(8192):
                    if chunk:
                        await out.write(chunk)
                return out
        except (asyncio.CancelledError, ConnectionResetError, aiohttp.ClientError):
            return web.Response(status=499, text="closed")


class TvCamerasMosaicLayoutView(HomeAssistantView):
    """Proxy GPU mosaic cell layout and keepalive to bluehome-mosaic."""

    url = "/api/alice_tv_control/cameras/mosaic/layout"
    name = "api:alice_tv_control:cameras_mosaic_layout"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")

        raw_layout = request.query.get("layout")
        layout = normalize_grid_layout(raw_layout) if raw_layout else mgr.grid_layout
        try:
            page = max(1, int(request.query.get("page") or 1))
        except (TypeError, ValueError):
            page = 1

        data = await mgr.async_fetch_mosaic_layout(layout=layout, page=page, keepalive=True)
        if data is None:
            return web.Response(status=502, text="mosaic service unavailable")
        return web.json_response(data)


class TvCamerasSettingsView(HomeAssistantView):
    """Read and save TV Cameras & PTZ settings directly from the TV UI."""

    url = "/api/alice_tv_control/cameras/settings"
    name = "api:alice_tv_control:cameras_settings"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")

        area = (request.query.get("area") or mgr.default_area_id()).strip()
        payload = await mgr.async_get_settings_payload(
            area, is_external=_is_external_request(request)
        )
        return web.json_response(payload)

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        auth = _authorize(request, mgr)
        if not auth.ok:
            return web.Response(status=403, text="Forbidden")
        if not role_allows(auth.role, DEVICE_ROLE_PTZ):
            return web.Response(status=403, text="Forbidden: view-only device")

        try:
            body: dict[str, Any] = await request.json()
        except Exception:  # noqa: BLE001
            return web.Response(status=400, text="invalid json")
        if not isinstance(body, dict):
            return web.Response(status=400, text="expected json object")

        area = str(
            (body.get("general") or {}).get("area_id")
            or body.get("area_id")
            or mgr.default_area_id()
        ).strip()
        session_id = str(
            body.get("session_id") or request.query.get("session") or ""
        ).strip() or None
        res = await mgr.async_update_settings(body, area, session_id=session_id)
        return web.json_response(res)


class TvCamerasSyncIntentsView(HomeAssistantView):
    """Trigger `alice_tv_control.sync_yandex_intents` from TV Settings."""

    url = "/api/alice_tv_control/cameras/sync_intents"
    name = "api:alice_tv_control:cameras_sync_intents"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        auth = _authorize(request, mgr)
        if not auth.ok:
            return web.Response(status=403, text="Forbidden")
        if not role_allows(auth.role, DEVICE_ROLE_ADMIN):
            return web.Response(status=403, text="Forbidden: admin role required")

        res = await hass.services.async_call(
            DOMAIN,
            SERVICE_SYNC_INTENTS,
            blocking=True,
            return_response=True,
        )
        return web.json_response({"ok": True, "result": res})


class TvCamerasWsView(HomeAssistantView):
    """Unified single-socket WebSocket for state, actions, PTZ, WebRTC SDP, and JPEG frames."""

    url = "/api/alice_tv_control/cameras/ws"
    name = "api:alice_tv_control:cameras_ws"
    requires_auth = False

    async def get(self, request: web.Request) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        auth = _authorize(request, mgr)
        if not auth.ok:
            return web.Response(status=403, text="Forbidden")

        area = (request.query.get("area") or mgr.default_area_id()).strip()
        raw_session = (request.query.get("session") or "").strip() or None
        sid, aid = mgr.resolve_session_id(raw_session, area)
        await mgr.async_refresh_cameras()

        ws = web.WebSocketResponse(heartbeat=20.0, autoping=True)
        await ws.prepare(request)

        client = mgr.subscribe_ws(aid, session_id=sid)

        async def _writer() -> None:
            ctrl_task: asyncio.Task[dict[str, Any]] | None = None
            frame_task: asyncio.Task[bytes] | None = None
            try:
                while not ws.closed:
                    # Priority 1: drain all queued JSON control/state messages before binary frames
                    while not client.ctrl_q.empty():
                        msg = client.ctrl_q.get_nowait()
                        await ws.send_str(json.dumps(msg, ensure_ascii=False))
                    if ctrl_task is None:
                        ctrl_task = asyncio.create_task(client.ctrl_q.get())
                    if frame_task is None:
                        frame_task = asyncio.create_task(client.frame_q.get())

                    done, _ = await asyncio.wait(
                        {ctrl_task, frame_task}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if ctrl_task in done:
                        msg = ctrl_task.result()
                        ctrl_task = None
                        await ws.send_str(json.dumps(msg, ensure_ascii=False))
                    if frame_task in done and not ws.closed:
                        frame = frame_task.result()
                        frame_task = None
                        while not client.ctrl_q.empty():
                            cmsg = client.ctrl_q.get_nowait()
                            await ws.send_str(json.dumps(cmsg, ensure_ascii=False))
                        if not ws.closed:
                            await ws.send_bytes(frame)
            except (asyncio.CancelledError, ConnectionResetError, aiohttp.ClientError):
                pass
            finally:
                for t in (ctrl_task, frame_task):
                    if t and not t.done():
                        t.cancel()

        async def _send_reply(
            req_id: Any, *, ok: bool, data: Any = None, error: str | None = None
        ) -> None:
            if req_id is None:
                return
            payload: dict[str, Any] = {"type": "response", "id": req_id, "ok": ok}
            if data is not None:
                payload["data"] = data
            if error:
                payload["error"] = error
            await client.ctrl_q.put(payload)

        writer_task = asyncio.create_task(_writer())
        in_flight: set[asyncio.Task[Any]] = set()
        action_lock = asyncio.Lock()
        is_external = _is_external_request(request)

        def _spawn(coro: Any) -> None:
            task = asyncio.create_task(coro)
            in_flight.add(task)

            def _on_done(done_task: asyncio.Task[Any]) -> None:
                in_flight.discard(done_task)
                if done_task.cancelled():
                    return
                exc = done_task.exception()
                if exc is not None:
                    _LOGGER.debug("alice_tv_control ws task error: %s", exc)

            task.add_done_callback(_on_done)

        async def _handle_action(req_id: Any, data: dict[str, Any]) -> None:
            act = str(data.get("action") or "").strip()
            if act not in ALL_CAMERA_ACTIONS:
                await _send_reply(req_id, ok=False, error="unknown action")
                return
            if act in PTZ_CAMERA_ACTIONS and not role_allows(
                auth.role, DEVICE_ROLE_PTZ
            ):
                await _send_reply(
                    req_id, ok=False, error="forbidden: view-only device"
                )
                return
            act_area = str(data.get("area_id") or aid).strip() or aid
            async with action_lock:
                res = await mgr.async_execute_action(
                    action=act,
                    area_id=act_area,
                    session_id=sid,
                    camera_id=str(data.get("camera_id") or "").strip() or None,
                    argument=str(data.get("argument") or "").strip() or None,
                    timed_ptz=bool(data.get("timed", False)),
                    keep_moving=bool(data.get("keep_moving", False)),
                    from_voice=False,
                )
            await _send_reply(req_id, ok=True, data=res)

        async def _handle_webrtc_offer(req_id: Any, data: dict[str, Any]) -> None:
            stream = str(data.get("stream") or "").strip()
            sdp = str(data.get("sdp") or "")
            if not STREAM_ID_RE.match(stream) or not sdp:
                await _send_reply(req_id, ok=False, error="invalid offer")
                return
            try:
                status, _ct, raw_ans = await mgr.async_proxy_webrtc_offer(
                    stream,
                    sdp.encode("utf-8"),
                    content_type="application/sdp",
                    is_external=is_external,
                )
                ans_text = raw_ans.decode("utf-8", errors="replace")
                if status in (200, 201):
                    try:
                        parsed = json.loads(ans_text)
                        if isinstance(parsed, dict) and parsed.get("sdp"):
                            ans_text = str(parsed["sdp"])
                    except Exception:  # noqa: BLE001
                        pass
                    await _send_reply(req_id, ok=True, data={"sdp": ans_text})
                else:
                    await _send_reply(
                        req_id, ok=False, error=f"webrtc upstream {status}"
                    )
            except aiohttp.ClientError as err:
                await _send_reply(req_id, ok=False, error=str(err))

        async def _handle_get_settings(req_id: Any, data: dict[str, Any]) -> None:
            q_area = str(data.get("area_id") or aid).strip() or aid
            payload = await mgr.async_get_settings_payload(
                q_area, is_external=is_external
            )
            await _send_reply(req_id, ok=True, data=payload)

        async def _handle_save_settings(req_id: Any, data: dict[str, Any]) -> None:
            nonlocal aid
            if not role_allows(auth.role, DEVICE_ROLE_PTZ):
                await _send_reply(
                    req_id, ok=False, error="forbidden: view-only device"
                )
                return
            payload = data.get("payload")
            if not isinstance(payload, dict):
                await _send_reply(req_id, ok=False, error="expected object")
                return
            s_area = str(
                (payload.get("general") or {}).get("area_id")
                or payload.get("area_id")
                or aid
            ).strip()
            res = await mgr.async_update_settings(
                payload, s_area, session_id=sid
            )
            aid = s_area or aid
            await _send_reply(req_id, ok=True, data=res)

        async def _handle_sync_intents(req_id: Any) -> None:
            if not role_allows(auth.role, DEVICE_ROLE_ADMIN):
                await _send_reply(
                    req_id, ok=False, error="forbidden: admin role required"
                )
                return
            res = await hass.services.async_call(
                DOMAIN,
                SERVICE_SYNC_INTENTS,
                blocking=True,
                return_response=True,
            )
            await _send_reply(
                req_id, ok=True, data={"ok": True, "result": res}
            )

        async def _handle_probe_servers(req_id: Any, data: dict[str, Any]) -> None:
            if not role_allows(auth.role, DEVICE_ROLE_PTZ):
                await _send_reply(
                    req_id, ok=False, error="forbidden: view-only device"
                )
                return
            res = await mgr.async_probe_servers(
                frigate_url=data.get("frigate_url"),
                go2rtc_url=data.get("go2rtc_url"),
                mosaic_url=data.get("mosaic_url"),
            )
            await _send_reply(req_id, ok=True, data=res)

        async def _handle_vision_summary(req_id: Any, data: dict[str, Any]) -> None:
            sdata: dict[str, Any] = {
                "period": str(data.get("period") or "today"),
                "severity": str(data.get("severity") or "all"),
                "limit": max(1, min(int(data.get("limit") or 6), 10)),
                "area_id": aid,
                "announce": False,
                "show_on_tv": True,
            }
            if data.get("labels"):
                sdata["labels"] = data["labels"]
            if data.get("camera"):
                sdata["camera"] = str(data["camera"])
            res = await hass.services.async_call(
                DOMAIN,
                SERVICE_REVIEW_SUMMARY,
                service_data=sdata,
                blocking=True,
                return_response=True,
            )
            await _send_reply(req_id, ok=True, data=res)

        async def _handle_vision_describe(req_id: Any, data: dict[str, Any]) -> None:
            cam = str(data.get("camera") or "").strip()
            if not cam:
                await _send_reply(req_id, ok=False, error="camera required")
                return
            res = await hass.services.async_call(
                DOMAIN,
                SERVICE_DESCRIBE_CAMERA,
                service_data={
                    "camera": cam,
                    "area_id": aid,
                    "announce": False,
                    "show_on_tv": True,
                },
                blocking=True,
                return_response=True,
            )
            await _send_reply(req_id, ok=True, data=res)

        async def _handle_vision_describe_event(req_id: Any, data: dict[str, Any]) -> None:
            from .vision import FrigateVisionAdapter, FrigateVisionError
            from . import _get_vision_store

            ref = data.get("ref", "last")
            store = _get_vision_store(hass)
            resolved = store.resolve(aid, ref)
            if resolved is None:
                await _send_reply(req_id, ok=False, error="event not found")
                return
            idx, ev = resolved
            cam_labels = {c.camera_id: (c.name or c.camera_id) for c in mgr.cameras}
            adapter = FrigateVisionAdapter(
                mgr.frigate_url,
                lambda: async_get_clientsession(hass),
                camera_labels=cam_labels,
            )
            try:
                ans = await adapter.describe_event(ev)
            except FrigateVisionError as err:
                await _send_reply(req_id, ok=False, error=str(err))
                return
            from dataclasses import replace

            updated = replace(ev, short_summary=ans.text, scene=ans.raw_text or ans.text)
            store.update_event(aid, idx, updated)
            await _send_reply(
                req_id,
                ok=True,
                data={"index": idx, "text": ans.text, "event": updated.to_dict(index=idx)},
            )

        async def _handle_vision_show_event(req_id: Any, data: dict[str, Any]) -> None:
            ref = data.get("ref", "last")
            mode = "snapshot" if str(data.get("mode") or "clip") == "snapshot" else "clip"
            res = await hass.services.async_call(
                DOMAIN,
                SERVICE_SHOW_EVENT,
                service_data={
                    "ref": ref,
                    "mode": mode,
                    "area_id": aid,
                    "announce": False,
                },
                blocking=True,
                return_response=True,
            )
            await _send_reply(req_id, ok=True, data=res)

        try:
            init_payload = mgr.build_state_payload(aid, session_id=sid)
            await ws.send_str(
                json.dumps({"type": "state", "payload": init_payload}, ensure_ascii=False)
            )
            pending_vision = mgr.get_vision_overlay(sid)
            if pending_vision:
                await ws.send_str(
                    json.dumps(
                        {"type": "vision_display", "payload": pending_vision},
                        ensure_ascii=False,
                    )
                )

            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    if msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                        break
                    continue
                try:
                    data = json.loads(msg.data)
                except Exception:  # noqa: BLE001
                    continue
                if not isinstance(data, dict):
                    continue

                mtype = str(data.get("type") or "").strip()
                req_id = data.get("id")

                if mtype == "grid_snapshots":
                    cams = data.get("cameras")
                    mgr.set_ws_snapshot_cameras(
                        client, cams if isinstance(cams, list) else []
                    )
                elif mtype == "action":
                    _spawn(_handle_action(req_id, data))
                elif mtype == "webrtc_offer":
                    _spawn(_handle_webrtc_offer(req_id, data))
                elif mtype == "get_settings":
                    _spawn(_handle_get_settings(req_id, data))
                elif mtype == "save_settings":
                    _spawn(_handle_save_settings(req_id, data))
                elif mtype == "sync_intents":
                    _spawn(_handle_sync_intents(req_id))
                elif mtype == "probe_servers":
                    _spawn(_handle_probe_servers(req_id, data))
                elif mtype == "vision_dismiss":
                    mgr.dismiss_vision_overlay(sid)
                    await _send_reply(req_id, ok=True, data={"ok": True})
                elif mtype == "vision_summary":
                    _spawn(_handle_vision_summary(req_id, data))
                elif mtype == "vision_describe":
                    _spawn(_handle_vision_describe(req_id, data))
                elif mtype == "vision_describe_event":
                    _spawn(_handle_vision_describe_event(req_id, data))
                elif mtype == "vision_show_event":
                    _spawn(_handle_vision_show_event(req_id, data))
        except (asyncio.CancelledError, ConnectionResetError, aiohttp.ClientError):
            pass
        finally:
            for task in list(in_flight):
                task.cancel()
            if in_flight:
                await asyncio.gather(*in_flight, return_exceptions=True)
            writer_task.cancel()
            try:
                await writer_task
            except BaseException:  # noqa: BLE001
                pass
            mgr.unsubscribe_ws(client)
        return ws


class TvCamerasPanelAuthView(HomeAssistantView):
    """Exchange HA logged-in Bearer token for an HttpOnly panel camera cookie."""

    url = "/api/alice_tv_control/panel/auth"
    name = "api:alice_tv_control:panel_auth"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        tok = mgr.pairing.issue_panel_session_token()
        resp = web.json_response({"ok": True})
        resp.set_cookie(
            "alice_cam_token",
            tok,
            path="/api/alice_tv_control/",
            httponly=True,
            samesite="Lax",
            secure=_is_https_request(request),
        )
        return resp


class TvCamerasPairStartView(HomeAssistantView):
    """Initiate a LAN-only 6-digit TV pairing session awaiting admin approval."""

    url = "/api/alice_tv_control/pair/start"
    name = "api:alice_tv_control:pair_start"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if has_proxy_headers(request.headers) or not is_private_lan_ip(request.remote):
            return web.Response(status=403, text="LAN pairing only")
        body: dict[str, Any] = {}
        try:
            raw = await request.json()
            if isinstance(raw, dict):
                body = raw
        except Exception:  # noqa: BLE001
            pass
        device_name = str(body.get("device_name") or "Android TV").strip()
        area_id = str(body.get("area_id") or "").strip()
        pending = mgr.pairing.start_tv_pairing(
            device_name, request.remote or "", area_id=area_id
        )
        hass.async_create_task(mgr.async_notify_pending_pairing(pending))
        return web.json_response(
            {
                "code": pending.code_display,
                "secret": pending.poll_secret,
                "expires_in": int(PAIRING_TTL_SECONDS),
            },
            headers={"Cache-Control": "no-store, no-cache, max-age=0"},
        )


class TvCamerasPairStatusView(HomeAssistantView):
    """Poll status of a 6-digit TV pairing session using its poll secret."""

    url = "/api/alice_tv_control/pair/status"
    name = "api:alice_tv_control:pair_status"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if has_proxy_headers(request.headers) or not is_private_lan_ip(request.remote):
            return web.Response(status=403, text="LAN pairing only")
        code = str(request.query.get("code") or "").strip()
        secret = str(request.query.get("secret") or "").strip()
        res = mgr.pairing.poll_tv_pairing(code, secret)
        return web.json_response(
            res,
            headers={"Cache-Control": "no-store, no-cache, max-age=0"},
        )


class TvCamerasPairExchangeView(HomeAssistantView):
    """Atomically exchange a single-use QR/voice code for a scoped device token."""

    url = "/api/alice_tv_control/pair/exchange"
    name = "api:alice_tv_control:pair_exchange"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        try:
            body: dict[str, Any] = await request.json()
        except Exception:  # noqa: BLE001
            return web.Response(status=400, text="invalid json")
        if not isinstance(body, dict):
            return web.Response(status=400, text="expected json object")
        code = str(body.get("code") or "").strip()
        device_name = str(body.get("device_name") or "").strip()
        exchanged = mgr.pairing.exchange_qr_code(
            code, device_name=device_name, remote_ip=request.remote or ""
        )
        if exchanged is None:
            return web.Response(status=403, text="invalid or expired pairing code")
        dev_id, record, raw_token = exchanged
        await mgr.async_add_paired_device(dev_id, record)
        resp = web.json_response(
            {
                "ok": True,
                "token": raw_token,
                "device_id": dev_id,
                "area_id": record["area_id"],
                "role": record["role"],
            },
            headers={"Cache-Control": "no-store, no-cache, max-age=0"},
        )
        resp.set_cookie(
            "alice_cam_token",
            raw_token,
            path="/api/alice_tv_control/",
            httponly=True,
            samesite="Lax",
            secure=_is_https_request(request),
        )
        return resp


class TvCamerasPairQrView(HomeAssistantView):
    """Serve a one-time SVG QR code gated by an unguessable short-lived ticket."""

    url = "/api/alice_tv_control/pair_qr.svg"
    name = "api:alice_tv_control:pair_qr"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        ticket = str(request.query.get("ticket") or "").strip()
        grant = mgr.pairing.get_qr_grant_by_ticket(ticket)
        if grant is None:
            return web.Response(status=404, text="pairing ticket invalid or expired")
        uri = build_pair_deep_link(
            mgr.get_ha_lan_url(), grant.exchange_code, grant.area_id
        )
        svg = await hass.async_add_executor_job(render_qr_svg, uri)
        if svg is None:
            return web.Response(status=503, text="QR encoder unavailable")
        return web.Response(
            body=svg,
            content_type="image/svg+xml",
            headers={"Cache-Control": "no-store, no-cache, max-age=0"},
        )


class TvVisionEventSnapshotView(HomeAssistantView):
    """Проксирует превью (WebP/JPEG) review-события Frigate для ТВ-оверлея и панели HA."""

    url = "/api/alice_tv_control/vision/review/{camera}/{event_id}/thumb.webp"
    name = "api:alice_tv_control:vision_review_thumb"
    requires_auth = False

    async def get(self, request: web.Request, camera: str, event_id: str) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")
        if not CAMERA_ID_RE.match(camera) or not EVENT_ID_RE.match(event_id):
            return web.Response(status=400, text="invalid camera or event_id")

        upstream = f"{mgr.frigate_url}/clips/review/thumb-{camera}-{event_id}.webp"
        session = async_get_clientsession(hass)
        try:
            async with session.get(
                upstream, timeout=aiohttp.ClientTimeout(total=8)
            ) as resp:
                if resp.status != 200:
                    return web.Response(status=resp.status, text="review thumb unavailable")
                data = await resp.read()
                ctype = resp.headers.get("Content-Type", "image/webp").split(";")[0].strip()
        except aiohttp.ClientError as err:
            _LOGGER.debug("vision review thumb proxy %s/%s failed: %s", camera, event_id, err)
            return web.Response(status=502, text="thumb upstream error")

        return web.Response(
            body=data,
            content_type=ctype,
            headers={"Cache-Control": "private, max-age=300"},
        )


class TvVisionEventClipView(HomeAssistantView):
    """Проксирует MP4-клип Frigate по интервалу времени с поддержкой Range для HTML5 <video>."""

    url = "/api/alice_tv_control/vision/clip/{camera}/{start_ts}/{end_ts}.mp4"
    name = "api:alice_tv_control:vision_clip"
    requires_auth = False

    async def get(
        self, request: web.Request, camera: str, start_ts: str, end_ts: str
    ) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr).ok:
            return web.Response(status=403, text="Forbidden")
        if not CAMERA_ID_RE.match(camera):
            return web.Response(status=400, text="invalid camera")
        try:
            s_int = int(start_ts)
            e_int = int(end_ts)
        except ValueError:
            return web.Response(status=400, text="invalid timestamps")
        if s_int <= 0 or e_int <= s_int or (e_int - s_int) > 1800:
            return web.Response(status=400, text="invalid clip range")

        upstream = f"{mgr.frigate_url}/api/{camera}/start/{s_int}/end/{e_int}/clip.mp4"
        fwd_headers: dict[str, str] = {}
        range_hdr = request.headers.get("Range")
        if range_hdr:
            fwd_headers["Range"] = range_hdr

        timeout = aiohttp.ClientTimeout(total=None, connect=8, sock_read=30)
        session = async_get_clientsession(hass)
        try:
            async with session.get(upstream, headers=fwd_headers, timeout=timeout) as resp:
                if resp.status not in (200, 206):
                    return web.Response(status=resp.status, text="clip unavailable")
                out_headers = {
                    "Content-Type": resp.headers.get("Content-Type", "video/mp4"),
                    "Accept-Ranges": resp.headers.get("Accept-Ranges", "bytes"),
                    "Cache-Control": "private, max-age=300",
                    "X-Accel-Buffering": "no",
                }
                for h_name in ("Content-Length", "Content-Range"):
                    if h_name in resp.headers:
                        out_headers[h_name] = resp.headers[h_name]
                out = web.StreamResponse(status=resp.status, headers=out_headers)
                await out.prepare(request)
                async for chunk in resp.content.iter_chunked(32768):
                    if chunk:
                        await out.write(chunk)
                return out
        except (asyncio.CancelledError, ConnectionResetError, aiohttp.ClientError):
            return web.Response(status=499, text="closed")


def register_camera_views(hass: HomeAssistant) -> None:
    """Register all TV camera HTTP/SSE/WS views once per HA lifetime."""
    hass.http.register_view(TvCamerasPageView())
    hass.http.register_view(TvCamerasAssetView())
    hass.http.register_view(TvCamerasApkView())
    hass.http.register_view(TvCamerasApkQrView())
    hass.http.register_view(TvCamerasPanelAuthView())
    hass.http.register_view(TvCamerasPairStartView())
    hass.http.register_view(TvCamerasPairStatusView())
    hass.http.register_view(TvCamerasPairExchangeView())
    hass.http.register_view(TvCamerasPairQrView())
    hass.http.register_view(TvCamerasStateView())
    hass.http.register_view(TvCamerasEventsView())
    hass.http.register_view(TvCamerasWsView())
    hass.http.register_view(TvCamerasActionView())
    hass.http.register_view(TvCamerasSettingsView())
    hass.http.register_view(TvCamerasSyncIntentsView())
    hass.http.register_view(TvCamerasSnapshotView())
    hass.http.register_view(TvCamerasWebRtcView())
    hass.http.register_view(TvCamerasMp4StreamView())
    hass.http.register_view(TvCamerasMosaicLayoutView())
    hass.http.register_view(TvVisionEventSnapshotView())
    hass.http.register_view(TvVisionEventClipView())
