from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from core.web_session_context import WebSessionContext


AsyncRunner = Callable[..., Awaitable[Any]]
JsonBroadcaster = Callable[[set[Any], dict[str, Any]], Awaitable[None]]
GenerationRunnerStarter = Callable[[WebSessionContext, set[Any]], None]


def register_state_routes(
    app: FastAPI,
    session_context: WebSessionContext,
    *,
    run_in_thread: AsyncRunner,
    clients: set[Any],
    broadcast_json: JsonBroadcaster,
    start_generation_runner: GenerationRunnerStarter,
) -> None:
    @app.get("/api/status")
    async def api_status():
        return session_context.http_status_payload()

    @app.get("/api/pipeline/prompt-runs")
    async def api_pipeline_prompt_runs(limit: int = 50):
        return session_context.prompt_runs_payload(limit=limit)

    @app.get("/api/pipeline/prompt-runs/{prompt_run_id}")
    async def api_pipeline_prompt_run(prompt_run_id: str):
        payload = session_context.get_prompt_run_payload(prompt_run_id, include_source_row=True)
        if payload is None:
            return JSONResponse({"error": "prompt run not found"}, status_code=404)
        return payload

    @app.post("/api/session/prepare-shutdown")
    async def api_session_prepare_shutdown():
        """종료 전 저장(사용자 2026-10-18): Electron 이 백엔드를 강제로 끄기(taskkill /F) **전에** 부르고 답을 기다린다.
        Tag Filter 이어 하기 색인(core/tag_filter_remaining)을 쓰고, 같은 때에 AI 모델 엔진(llama-server)을 정리한다 —
        새로 올리기를 막고 도는 요청을 최대 5초 기다린 뒤 내린다(Electron 은 8초 기다린다). 실패해도 종료는 막지 않는다."""
        from app.backend.server.boost_v2_service import shutdown_boost_runtime
        from app.backend.server.generation_runner import drain_auto_saves
        from core.tag_filter_remaining import save_remaining

        # Electron의 8초 한도 안에서 모델 종료와 병렬로 최대 5초만 기다린다.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5.0
        remaining, llm, saved = await asyncio.gather(
            run_in_thread(save_remaining, session_context),
            run_in_thread(shutdown_boost_runtime, session_context, 5.0),
            drain_auto_saves(session_context),
            return_exceptions=True,
        )
        if isinstance(llm, BaseException):
            llm = {"error": ascii(str(llm))}
        if isinstance(remaining, BaseException):
            return {"ok": False, "error": ascii(str(remaining)), "llm": llm}
        if saved is True and getattr(session_context, "_runner_save_tasks", None):
            # 모델이 내려가는 동안 마친 생성의 파일 쓰기도 남은 시간 안에만 기다린다.
            saved = await drain_auto_saves(session_context, timeout=max(0.0, deadline - loop.time()))
        if saved is not True:
            return {"ok": False, "error": "Auto Save did not finish before shutdown",
                    "tag_filter_remaining": remaining, "llm": llm}
        return {"ok": True, "tag_filter_remaining": remaining, "llm": llm}

    @app.post("/api/generation/cancel")
    async def api_generation_cancel(req: Request):
        """지금 도는 로컬 생성(외부 ComfyUI · 내장 ANIMA) **한 장**을 멈춘다(core/local_generation_cancel.py).
        도는 것이 없으면 아무것도 하지 않는다 · NAI · WebUI 는 멈출 수 없다고 답한다(accepted=false).
        본문 ``{"request_id": ...}`` 가 있으면 그 장이 지금 도는 장일 때만 멈춘다(아니면 accepted=false · reason not_running).
        본문이 없으면 지금 도는 장을 멈춘다(하위 호환).
        큐에 쌓인 다른 Generate 는 건드리지 않는다. 마무리(status 'cancelled' · 토스트 · 다음 장)는 러너가 WS 로 알린다."""
        from core.local_generation_cancel import cancel_local_generation

        # 본문이 **없으면** 지금 도는 장(하위 호환). 본문이 있는데 읽을 수 없거나 request_id 가 글이 아니면 아무것도 멈추지
        # 않는다 — 깨진 요청이 '지금 도는 장' 으로 읽혀 다음 장을 멈추면 안 된다(Codex 리뷰 11-12).
        bad = {"ok": True, "accepted": False, "reason": "bad_request", "message": "요청을 읽을 수 없습니다."}
        raw = await req.body()
        payload: Any = {}
        if raw.strip():
            try:
                payload = json.loads(raw)
            except Exception:
                return bad
        if not isinstance(payload, dict):
            return bad
        request_id = payload.get("request_id")
        if "request_id" in payload and not isinstance(request_id, str):   # null 도 글이 아니다
            return bad
        return cancel_local_generation(session_context, request_id=(request_id or "").strip() or None)

    @app.get("/api/queue/state")
    async def api_queue_state():
        return session_context.queue_state_payload()

    @app.post("/api/queue/action")
    async def api_queue_action(req: Request):
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        action = str(payload.get("action") or "").strip().lower()
        manager = session_context.generation_queue_manager
        img2img_lifecycle_changed = False
        if action == "pause":
            await run_in_thread(manager.pause_queue)
        elif action == "resume":
            await run_in_thread(manager.resume_queue)
            if session_context.headless_generation_execute_enabled:
                start_generation_runner(session_context, clients)
        elif action == "clear":
            pending_requests = await run_in_thread(manager.clear_queue)
            service = session_context._img2img_service()
            for request in pending_requests or []:
                img2img_lifecycle_changed = (
                    service.record_generation_failed(
                        getattr(request, "params", {}) or {},
                        str(getattr(request, "request_id", "") or ""),
                        "Removed from generation queue",
                    )
                    or img2img_lifecycle_changed
                )
        elif action == "remove":
            request_id = str(payload.get("request_id") or payload.get("id") or "").strip()
            if not request_id:
                return JSONResponse({"error": "request_id is required"}, status_code=400)
            pending_request = next(
                (request for request in await run_in_thread(manager.get_all_requests)
                 if str(getattr(request, "request_id", "") or "") == request_id),
                None,
            )
            removed = await run_in_thread(manager.remove_request, request_id)
            if not removed:
                return JSONResponse({"error": "request not found"}, status_code=404)
            if pending_request is not None:
                img2img_lifecycle_changed = session_context._img2img_service().record_generation_failed(
                    getattr(pending_request, "params", {}) or {},
                    request_id,
                    "Removed from generation queue",
                )
        else:
            return JSONResponse({"error": "Unsupported queue action"}, status_code=400)
        state = session_context.queue_state_payload()
        await broadcast_json(clients, state)
        if img2img_lifecycle_changed:
            await broadcast_json(clients, session_context._img2img_service().generation_event_payload())
        return {"ok": True, "action": action, "queue": state}

    def runtime_capabilities_payload() -> dict[str, Any]:
        return {
            "runtime": "web",
            "right_tabs": {
                "result": True,
                "pngInfo": True,
                "thumb": True,
                "artists": True,
                "characters": True,
                "studio": True,
                # Settings 탭(좌: 카테고리, 우: 콘텐츠) — Global(placeholder) + Extension 관리.
                "settings": True,
            },
            "retired_tabs": {},
        }

    @app.get("/api/runtime/capabilities")
    async def api_runtime_capabilities():
        return runtime_capabilities_payload()
