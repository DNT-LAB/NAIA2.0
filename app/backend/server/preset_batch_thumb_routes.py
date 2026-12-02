"""Manage Preset 썸네일 일괄 생성 라우트(사용자 지시 2026-12-01) - 사양은 core/preset_batch_thumbs.py 머리말.

화면이 한 장씩 차례로 보낸다(순차) - 한 장의 결과(prompt_engineering_preset_batch_thumb_updated)나 오류
(preset_bench_generation_error - 벤치 조립을 써서 같은 표식으로 돌아온다)를 받고 다음 장을 보낸다.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, Response

from core import preset_batch_thumbs as batch


def _no_cache() -> dict[str, str]:
    return {"Cache-Control": "no-store"}


def register_preset_batch_thumb_routes(
    app: FastAPI,
    session_context,
    *,
    run_in_thread,
    clients: set[Any],
    broadcast_json,
    start_generation_runner,
    save_thumbnail_bytes,
) -> None:

    # 프리셋 삭제 · 이름 바꾸기(core.headless_prompt_engineering_service)가 일괄 결과를 휴지통으로 보낼 때 쓴다 -
    # core 는 app 을 부르지 않으므로 여기서 건넨다(core.preset_batch_thumbs.forget_result).
    from app.backend.server.result_display_routes import _move_to_trash as _trash
    session_context.preset_batch_thumb_trash = _trash

    async def guarded(method, *args):
        try:
            return await run_in_thread(method, *args), None
        except KeyError:
            return None, JSONResponse({"ok": False, "error": "프리셋을 찾을 수 없습니다."}, status_code=404)
        except ValueError as exc:
            return None, JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.get("/api/prompt-engineering/preset-batch-thumbs")
    async def api_batch_thumbs(mode: str = "NAI"):  # 모든 모드(일괄 결과는 NAI 만 - 다른 모드는 빈 items)
        items, error = await guarded(batch.list_results, session_context, mode)
        if error:
            return error
        # presets = 파일이 있는 프리셋(일괄 생성 대상) - 파일 없는 'default' 같은 합성 이름은 화면이 건너뛴다.
        presets = await run_in_thread(batch.mode_preset_names, session_context, mode)
        return JSONResponse({"ok": True, "mode": str(mode).upper(), "items": items, "presets": presets},
                            headers=_no_cache())

    @app.get("/api/prompt-engineering/preset-batch-thumbs/image")
    async def api_batch_thumb_image(mode: str = "NAI", name: str = "", v: str = ""):
        path, error = await guarded(batch.image_path, session_context, mode, name)
        if error:
            return error
        if path is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(str(path), media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/prompt-engineering/preset-batch-thumbs/generate")
    async def api_batch_thumb_generate(payload: dict):
        from app.backend.server.generation_commands import generation_service
        from core.generation_access_policy import access_policy
        from core.headless_generation_service import HeadlessGenerationDispatch

        if session_context.get_api_mode() != "NAI":
            return JSONResponse({"ok": False, "error": "NAI 모드에서만 생성할 수 있습니다"}, status_code=409)
        built, error = await guarded(batch.build_command, session_context, payload)
        if error:
            return error
        bench_id, command, sent = built
        service = generation_service(session_context)
        policy = access_policy(session_context)
        if policy.blocked or not service._credential_for_mode("NAI"):
            reason = policy.reason() if policy.blocked else "NAI credential is not configured."
            blocked = HeadlessGenerationDispatch(None, "NAI", reason).websocket_payload()
            return JSONResponse({**blocked, "ok": False, "error": reason}, status_code=409)
        # 결과 저장은 이 id 만 받는다(core.preset_batch_thumbs.pending_ids) - 큐에 넣기 전에 적는다(빠른 완료와 겨루지 않게).
        pending = batch.pending_ids(session_context)
        pending.add(bench_id)
        dispatch = await run_in_thread(service.enqueue_remote_request, command)
        result = dispatch.websocket_payload()
        if not dispatch.ok:
            pending.discard(bench_id)
            # 이 프리셋만의 거절(모르는 모델 · 캐릭터 칸을 못 쓰는 모델 등) - 422. 화면은 이 카드만 실패로 두고 다음 장으로 간다.
            # 409 는 모드 · 자격 · 정책처럼 다음 장도 같이 막히는 것만.
            return JSONResponse({**result, "ok": False, "error": dispatch.blocked_reason or "큐에 넣지 못했습니다"},
                                status_code=422)
        await broadcast_json(clients, session_context.queue_state_payload())
        if session_context.headless_generation_execute_enabled:
            start_generation_runner(session_context, clients)
        return {"ok": True, "request_id": bench_id, "queue_request_id": result.get("request_id", ""),
                "name": payload.get("name"), "sent": sent}

    @app.post("/api/prompt-engineering/preset-batch-thumbs/promote")
    async def api_batch_thumb_promote(payload: dict):
        """일괄 결과 한 장을 그 프리셋의 썸네일로 옮긴다 - 사용자가 누를 때만(평소에는 따로 보관)."""
        mode = str(payload.get("mode") or "NAI")
        name = str(payload.get("name") or "")
        path, error = await guarded(batch.image_path, session_context, mode, name)
        if error:
            return error
        if path is None:
            return JSONResponse({"ok": False, "error": "일괄 생성 결과가 없습니다."}, status_code=404)
        try:
            data = await run_in_thread(path.read_bytes)
            saved = await run_in_thread(save_thumbnail_bytes, session_context, name, mode, data)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        await broadcast_json(clients, {"type": "prompt_engineering_preset_thumbnail_updated", **saved})
        return saved

    @app.post("/api/prompt-engineering/preset-batch-thumbs/remove")
    async def api_batch_thumb_remove(payload: dict):
        """카드 우클릭 [썸네일 제거](사용자 지시 2026-12-02) - 카드가 보여 주는 그림을 휴지통으로(core.remove_thumbnail)."""
        from app.backend.server.result_display_routes import _move_to_trash

        mode = str(payload.get("mode") or "NAI")
        name = str(payload.get("name") or "")
        target = str(payload.get("target") or "auto")
        try:
            removed, error = await guarded(batch.remove_thumbnail, session_context, mode, name, target, _move_to_trash)
        except OSError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        if error:
            return error
        mode_key = str(mode).strip().upper()
        if removed == "batch":
            await broadcast_json(clients, {"type": "prompt_engineering_preset_batch_thumb_updated", "ok": True,
                                           "removed": True, "mode": mode_key, "name": name})
        elif removed == "preset":
            await broadcast_json(clients, {"type": "prompt_engineering_preset_thumbnail_updated", "ok": True,
                                           "name": name, "mode": mode_key, "has_thumbnail": False, "thumbnail_url": ""})
        return {"ok": True, "removed": removed, "name": name, "mode": mode_key}

    @app.post("/api/prompt-engineering/preset-batch-thumbs/report")
    async def api_batch_thumb_report(payload: dict):
        names = payload.get("names")
        names = [str(n) for n in names][:2000] if isinstance(names, list) else None
        page, error = await guarded(batch.report_html, session_context, payload.get("mode") or "NAI", names)
        if error:
            return error
        filename = f"NAIA_preset_report_{datetime.now().strftime('%Y%m%d_%H%M')}.html"
        return Response(content=page, media_type="text/html; charset=utf-8", headers={
            **_no_cache(), "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})
