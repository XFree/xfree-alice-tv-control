"""HTTP, SSE, APK download, and go2rtc WebRTC/MP4 proxy views for TV Cameras."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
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
    SERVICE_SYNC_INTENTS,
)

_LOGGER = logging.getLogger(__name__)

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


def _authorize(request: web.Request, mgr: AliceCameraManager) -> bool:
    return is_authorized_request(
        request.remote,
        _extract_token(request),
        mgr.access_token,
        allow_lan_no_auth=mgr.allow_lan_no_auth,
    )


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
        if not _authorize(request, mgr):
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
        is_panel = (request.query.get("panel") or "").strip().lower() in ("1", "true")
        token = _extract_token(request) or ""

        state_payload = mgr.build_state_payload(area, session_id=raw_session or None)
        state_payload["apk_direct_url"] = mgr.apk_url or DEFAULT_CAMERAS_APK_URL
        bootstrap = {
            "area": area,
            "sessionId": raw_session,
            "initialCamera": initial_camera,
            "initialMode": initial_mode,
            "gridModeOverride": grid_mode_override,
            "isPanel": is_panel,
            "token": token,
            "state": state_payload,
        }
        html = raw_html.replace(
            "= __ALICE_CAM_BOOTSTRAP__",
            "= " + json.dumps(bootstrap, ensure_ascii=False).replace("</", "<\\/"),
            1,
        )
        ver_suffix = "v=5"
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
        if not _authorize(request, mgr):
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
        if not _authorize(request, mgr):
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
        if not _authorize(request, mgr):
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
        if not _authorize(request, mgr):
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
        if not _authorize(request, mgr):
            return web.Response(status=403, text="Forbidden")

        try:
            body: dict[str, Any] = await request.json()
        except Exception:  # noqa: BLE001
            return web.Response(status=400, text="invalid json")

        action = str(body.get("action") or "").strip()
        if action not in ALL_CAMERA_ACTIONS:
            return web.Response(status=400, text="unknown action")

        area = str(body.get("area_id") or mgr.default_area_id()).strip()
        session_id = str(body.get("session_id") or "").strip() or None
        camera_id = str(body.get("camera_id") or "").strip() or None
        argument = str(body.get("argument") or "").strip() or None
        timed_ptz = bool(body.get("timed", False))

        result = await mgr.async_execute_action(
            action=action,
            area_id=area,
            session_id=session_id,
            camera_id=camera_id,
            argument=argument,
            timed_ptz=timed_ptz,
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
        if not _authorize(request, mgr):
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
        if not _authorize(request, mgr):
            return web.Response(status=403, text="Forbidden")
        if not STREAM_ID_RE.match(stream):
            return web.Response(status=400, text="invalid stream")

        raw_body = await request.read()
        ctype = request.headers.get("Content-Type", "application/sdp")
        try:
            status, resp_ctype, resp_body = await mgr.async_proxy_webrtc_offer(
                stream, raw_body, content_type=ctype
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
        if not _authorize(request, mgr):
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
                    },
                )
                await out.prepare(request)
                async for chunk in resp.content.iter_chunked(32768):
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
        if not _authorize(request, mgr):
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
        if not _authorize(request, mgr):
            return web.Response(status=403, text="Forbidden")

        area = (request.query.get("area") or mgr.default_area_id()).strip()
        payload = await mgr.async_get_settings_payload(area)
        return web.json_response(payload)

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        mgr = _get_manager(hass)
        if not mgr:
            return web.Response(status=503, text="disabled")
        if not _authorize(request, mgr):
            return web.Response(status=403, text="Forbidden")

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
        if not _authorize(request, mgr):
            return web.Response(status=403, text="Forbidden")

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
        if not _authorize(request, mgr):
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
        try:
            init_payload = mgr.build_state_payload(aid, session_id=sid)
            await ws.send_str(
                json.dumps({"type": "state", "payload": init_payload}, ensure_ascii=False)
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
                    act = str(data.get("action") or "").strip()
                    if act not in ALL_CAMERA_ACTIONS:
                        await _send_reply(req_id, ok=False, error="unknown action")
                        continue
                    act_area = str(data.get("area_id") or aid).strip() or aid
                    res = await mgr.async_execute_action(
                        action=act,
                        area_id=act_area,
                        session_id=sid,
                        camera_id=str(data.get("camera_id") or "").strip() or None,
                        argument=str(data.get("argument") or "").strip() or None,
                        timed_ptz=bool(data.get("timed", False)),
                        from_voice=False,
                    )
                    await _send_reply(req_id, ok=True, data=res)
                elif mtype == "webrtc_offer":
                    stream = str(data.get("stream") or "").strip()
                    sdp = str(data.get("sdp") or "")
                    if not STREAM_ID_RE.match(stream) or not sdp:
                        await _send_reply(req_id, ok=False, error="invalid offer")
                        continue
                    try:
                        status, _ct, raw_ans = await mgr.async_proxy_webrtc_offer(
                            stream, sdp.encode("utf-8"), content_type="application/sdp"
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
                elif mtype == "get_settings":
                    q_area = str(data.get("area_id") or aid).strip() or aid
                    payload = await mgr.async_get_settings_payload(q_area)
                    await _send_reply(req_id, ok=True, data=payload)
                elif mtype == "save_settings":
                    payload = data.get("payload")
                    if not isinstance(payload, dict):
                        await _send_reply(req_id, ok=False, error="expected object")
                        continue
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
                elif mtype == "sync_intents":
                    res = await hass.services.async_call(
                        DOMAIN,
                        SERVICE_SYNC_INTENTS,
                        blocking=True,
                        return_response=True,
                    )
                    await _send_reply(
                        req_id, ok=True, data={"ok": True, "result": res}
                    )
        except (asyncio.CancelledError, ConnectionResetError, aiohttp.ClientError):
            pass
        finally:
            writer_task.cancel()
            try:
                await writer_task
            except BaseException:  # noqa: BLE001
                pass
            mgr.unsubscribe_ws(client)
        return ws


def register_camera_views(hass: HomeAssistant) -> None:
    """Register all TV camera HTTP/SSE/WS views once per HA lifetime."""
    hass.http.register_view(TvCamerasPageView())
    hass.http.register_view(TvCamerasAssetView())
    hass.http.register_view(TvCamerasApkView())
    hass.http.register_view(TvCamerasApkQrView())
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
