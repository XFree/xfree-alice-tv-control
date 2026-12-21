"""Адаптер VisionProvider поверх штатного HTTP/SSE API Frigate 0.18."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
import json
import logging
import math
import time
from typing import Any

import aiohttp

from .interfaces import (
    EventMedia,
    ReviewEvent,
    VisionAnswer,
    VisionChunk,
    clean_for_tts,
)

_LOGGER = logging.getLogger(__name__)

# Системная инструкция под голосовую озвучку
VOICE_SYSTEM_INSTRUCTION = (
    "Отвечай строго на русском языке в 2–3 коротких предложениях, "
    "пригодных для озвучки голосом. Без markdown, списков, звёздочек "
    "и технических идентификаторов камер."
)

# Перевод базовых классов Frigate для fallback-описания без GenAI metadata
_OBJECT_LABELS_RU: dict[str, str] = {
    "person": "человек",
    "car": "машина",
    "dog": "собака",
    "cat": "кошка",
    "bird": "птица",
    "motorcycle": "мотоцикл",
    "bicycle": "велосипед",
    "package": "посылка",
}


class FrigateVisionError(RuntimeError):
    """Ошибка взаимодействия с API Frigate GenAI / Review."""


class FrigateVisionAdapter:
    """Реализация VisionProvider для Frigate NVR 0.18+ (HTTP + SSE)."""

    def __init__(
        self,
        frigate_url: str,
        session_getter: Callable[[], aiohttp.ClientSession],
        *,
        camera_labels: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self._base_url = (frigate_url or "").strip().rstrip("/")
        self._session_getter = session_getter
        self._camera_labels = dict(camera_labels or {})
        self._headers = dict(headers or {})

    @property
    def base_url(self) -> str:
        return self._base_url

    def _ensure_url(self) -> str:
        if not self._base_url:
            raise FrigateVisionError("URL Frigate не настроен в alice_tv_control")
        return self._base_url

    def _label_for_camera(self, camera_id: str) -> str:
        return self._camera_labels.get(camera_id) or camera_id

    def _build_live_messages(self, camera: str, prompt: str | None) -> list[dict[str, str]]:
        user_text = (
            prompt.strip()
            if prompt and prompt.strip()
            else (
                f"Проанализируй текущее изображение с камеры {camera} вместе со всеми доступными "
                f"данными контекста (детекциями, зонами и подписями, если они есть) и опиши, "
                f"что сейчас видно и происходит в кадре. Если детекций нет, опиши саму сцену по изображению. "
                f"{VOICE_SYSTEM_INSTRUCTION}"
            )
        )
        if VOICE_SYSTEM_INSTRUCTION not in user_text and prompt:
            user_text = f"{user_text} (камера: {camera}). {VOICE_SYSTEM_INSTRUCTION}"
        return [{"role": "user", "content": user_text}]

    async def describe_live(
        self,
        camera: str,
        *,
        prompt: str | None = None,
        timeout: float = 30.0,
    ) -> VisionAnswer:
        """Пакетный запрос POST /api/chat/completion с get_live_context."""
        base = self._ensure_url()
        payload = {
            "messages": self._build_live_messages(camera, prompt),
            "stream": False,
        }
        return await self._post_chat(base, payload, camera=camera, timeout=timeout)

    async def ask_history(
        self,
        question: str,
        *,
        camera: str | None = None,
        timeout: float = 30.0,
    ) -> VisionAnswer:
        """Запрос по истории событий через POST /api/chat/completion."""
        base = self._ensure_url()
        cam_hint = f" (камера: {camera})" if camera else ""
        payload = {
            "messages": [
                {
                    "role": "user",
                    "content": f"{question.strip()}{cam_hint}. {VOICE_SYSTEM_INSTRUCTION}",
                }
            ],
            "stream": False,
        }
        return await self._post_chat(base, payload, camera=camera, timeout=timeout)

    async def describe_event(
        self,
        event: ReviewEvent,
        *,
        timeout: float = 35.0,
    ) -> VisionAnswer:
        """Генерирует AI-описание конкретного события Frigate по запросу пользователя."""
        from datetime import datetime

        t_start = datetime.fromtimestamp(event.start_ts).strftime("%d.%m %H:%M:%S")
        t_end = datetime.fromtimestamp(event.end_ts).strftime("%H:%M:%S")
        objs = ", ".join(event.objects) if event.objects else "объект"
        prompt = (
            f"Найди событие на камере {event.camera} в интервале {t_start}–{t_end} "
            f"(объекты: {objs}, id: {event.event_id}) и кратко опиши, что именно произошло "
            f"в кадре, кто или что там видно и что делал объект."
        )
        return await self.ask_history(prompt, camera=event.camera, timeout=timeout)

    async def _post_chat(
        self,
        base: str,
        payload: dict[str, Any],
        *,
        camera: str | None,
        timeout: float,
    ) -> VisionAnswer:
        url = f"{base}/api/chat/completion"
        session = self._session_getter()
        t0 = time.monotonic()
        try:
            async with session.post(
                url,
                json=payload,
                headers={"Content-Type": "application/json", **self._headers},
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    raise FrigateVisionError(f"Frigate chat HTTP {resp.status}: {body[:200]}")
                data = await resp.json()
        except aiohttp.ClientError as err:
            raise FrigateVisionError(f"Нет связи с Frigate ({url}): {err}") from err
        except TimeoutError as err:
            raise FrigateVisionError(f"Таймаут ответа Frigate GenAI ({timeout:.0f} с)") from err

        elapsed = time.monotonic() - t0
        raw_content = str((data.get("message") or {}).get("content") or "").strip()
        tools = tuple(
            str(tc.get("name"))
            for tc in (data.get("tool_calls") or [])
            if isinstance(tc, Mapping) and tc.get("name")
        )
        return VisionAnswer(
            text=clean_for_tts(raw_content),
            raw_text=raw_content,
            camera=camera,
            elapsed_sec=elapsed,
            tool_calls=tools,
        )

    async def stream_live(
        self,
        camera: str,
        *,
        prompt: str | None = None,
        timeout: float = 30.0,
    ) -> AsyncIterator[VisionChunk]:
        """Потоковый SSE-запрос POST /api/chat/completion (stream: true)."""
        base = self._ensure_url()
        url = f"{base}/api/chat/completion"
        payload = {
            "messages": self._build_live_messages(camera, prompt),
            "stream": True,
        }
        session = self._session_getter()
        try:
            async with session.post(
                url,
                json=payload,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                    **self._headers,
                },
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    yield VisionChunk(kind="error", text=f"Frigate SSE HTTP {resp.status}: {body[:200]}")
                    return
                async for raw_line in resp.content:
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if not line:
                        continue
                    # Frigate 0.18 отдаёт NDJSON (`{...}\n`), также поддерживаем SSE (`data: {...}`)
                    if line.startswith("data:"):
                        data_str = line[5:].strip()
                    elif line.startswith("{"):
                        data_str = line
                    else:
                        continue
                    if data_str == "[DONE]":
                        yield VisionChunk(kind="done")
                        return
                    try:
                        evt = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    chunk = _parse_sse_event(evt)
                    if chunk is not None:
                        yield chunk
                        if chunk.kind == "done":
                            return
                yield VisionChunk(kind="done")
        except (aiohttp.ClientError, TimeoutError) as err:
            yield VisionChunk(kind="error", text=f"Ошибка SSE Frigate: {err}")

    async def list_events(
        self,
        *,
        after_ts: float,
        before_ts: float,
        camera: str | None = None,
        severity: str = "alert",
        labels: tuple[str, ...] | list[str] | None = None,
        limit: int = 10,
        timeout: float = 10.0,
    ) -> list[ReviewEvent]:
        """Читает готовые Review-события из GET /api/review без повторного вызова LLM."""
        base = self._ensure_url()
        norm_labels = tuple(
            str(lbl).strip().casefold()
            for lbl in (labels or ())
            if str(lbl).strip()
        )
        params: dict[str, Any] = {
            "after": int(after_ts),
            "before": int(before_ts),
            "limit": max(1, min(int(limit), 50)),
        }
        if camera:
            params["cameras"] = camera
        if severity and severity != "all":
            params["severity"] = severity
        if norm_labels:
            params["labels"] = ",".join(norm_labels)

        url = f"{base}/api/review"
        session = self._session_getter()
        try:
            async with session.get(
                url,
                params=params,
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    raise FrigateVisionError(f"Frigate review HTTP {resp.status}: {body[:200]}")
                raw_items = await resp.json()
        except aiohttp.ClientError as err:
            raise FrigateVisionError(f"Нет связи с Frigate ({url}): {err}") from err
        except TimeoutError as err:
            raise FrigateVisionError(f"Таймаут GET /api/review ({timeout:.0f} с)") from err

        if not isinstance(raw_items, list):
            return []

        events: list[ReviewEvent] = []
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            ev = self._parse_review_item(base, item)
            if norm_labels and ev.objects:
                ev_objs = {o.casefold() for o in ev.objects}
                if not ev_objs.intersection(norm_labels):
                    continue
            events.append(ev)
        return events

    def _parse_review_item(self, base: str, item: Mapping[str, Any]) -> ReviewEvent:
        """Преобразует JSON-объект из /api/review в нормализованный ReviewEvent."""
        event_id = str(item.get("id") or "")
        camera = str(item.get("camera") or "")
        cam_label = self._label_for_camera(camera)
        start_ts = float(item.get("start_time") or 0.0)
        end_ts = float(item.get("end_time") or (start_ts + 15.0))
        if end_ts <= start_ts:
            end_ts = start_ts + 15.0
        severity = str(item.get("severity") or "alert")

        data_block = item.get("data") if isinstance(item.get("data"), Mapping) else {}
        meta = data_block.get("metadata") if isinstance(data_block.get("metadata"), Mapping) else {}
        raw_objs = data_block.get("objects") if isinstance(data_block.get("objects"), list) else []
        cleaned_objs: list[str] = []
        for o in raw_objs:
            s = str(o or "").strip()
            if not s:
                continue
            if s.endswith("-verified"):
                s = s[: -len("-verified")]
            if s and s not in cleaned_objs:
                cleaned_objs.append(s)
        objects = tuple(cleaned_objs)
        raw_subs = data_block.get("sub_labels") if isinstance(data_block.get("sub_labels"), list) else []
        sub_labels: list[str] = []
        for sl in raw_subs:
            s = str(sl or "").strip()
            if s and s not in sub_labels:
                sub_labels.append(s)

        title = clean_for_tts(str(meta.get("title") or ""), max_chars=120)
        short_summary = clean_for_tts(str(meta.get("shortSummary") or ""), max_chars=260)
        scene = clean_for_tts(str(meta.get("scene") or ""), max_chars=450)
        try:
            threat_level = int(meta.get("potential_threat_level") or 0)
        except (TypeError, ValueError):
            threat_level = 0

        # Аккуратный fallback, если событие без GenAI metadata
        if not short_summary:
            if title:
                short_summary = title
            elif sub_labels:
                ru_objs = ", ".join(_OBJECT_LABELS_RU.get(o, o) for o in objects[:2])
                names = ", ".join(sub_labels[:2])
                short_summary = f"{names} ({ru_objs})" if ru_objs else names
            elif objects:
                ru_objs = ", ".join(_OBJECT_LABELS_RU.get(o, o) for o in objects[:3])
                short_summary = f"Зафиксированы объекты: {ru_objs}."
            else:
                short_summary = f"Событие на камере {cam_label}."
        if not title:
            title = short_summary[:80]

        thumb_path = str(item.get("thumb_path") or "").strip()
        if thumb_path:
            # Frigate 0.18 хранит thumb_path вида /media/frigate/clips/review/thumb-{cam}-{id}.webp
            rel_thumb = thumb_path.removeprefix("/media/frigate")
            if not rel_thumb.startswith("/"):
                rel_thumb = "/" + rel_thumb
            snapshot_url = f"{base}{rel_thumb}"
        else:
            snapshot_url = f"{base}/api/{camera}/latest.jpg"

        s_int = max(0, int(math.floor(start_ts)) - 2)
        e_int = max(s_int + 5, int(math.ceil(end_ts)) + 2)
        clip_url = f"{base}/api/{camera}/start/{s_int}/end/{e_int}/clip.mp4"
        vod_url = f"{base}/vod/{camera}/start/{s_int}/end/{e_int}/master.m3u8"

        return ReviewEvent(
            event_id=event_id,
            camera=camera,
            camera_label=cam_label,
            start_ts=start_ts,
            end_ts=end_ts,
            severity=severity,
            title=title,
            short_summary=short_summary,
            scene=scene or short_summary,
            threat_level=threat_level,
            objects=objects,
            media=EventMedia(snapshot_url=snapshot_url, clip_url=clip_url, vod_url=vod_url),
        )


def _parse_sse_event(evt: Mapping[str, Any]) -> VisionChunk | None:
    """Разбирает единичный JSON-кадр SSE от Frigate /api/chat/completion."""
    evt_type = str(evt.get("type") or "").lower()
    if evt_type in ("tool_call", "tool_start", "status"):
        tool_name = str(evt.get("name") or evt.get("tool") or "") or None
        return VisionChunk(kind="status", text=str(evt.get("message") or ""), tool_name=tool_name)
    if evt_type in ("done", "complete", "end"):
        return VisionChunk(kind="done", text=str(evt.get("content") or ""))
    if evt_type == "error":
        return VisionChunk(kind="error", text=str(evt.get("error") or evt.get("message") or "Ошибка"))

    # Поддержка OpenAI-подобного и Frigate delta-формата
    if isinstance(evt.get("delta"), str) and evt["delta"]:
        return VisionChunk(kind="token", text=evt["delta"])
    if isinstance(evt.get("content"), str) and evt["content"]:
        return VisionChunk(kind="token", text=evt["content"])
    choices = evt.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, Mapping):
            delta = first.get("delta")
            if isinstance(delta, Mapping) and isinstance(delta.get("content"), str):
                return VisionChunk(kind="token", text=delta["content"])
            if first.get("finish_reason") == "stop":
                return VisionChunk(kind="done")
    return None
