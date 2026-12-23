"""외부 ComfyUI 의 LoRA 창 - core/comfyui_loras.py · core/comfyui_lora_catalog.py.

응답의 모양은 관리형 ANIMA 의 LoRA 창(/api/anima-engine/loras*)과 같다 - 화면이 같은 창이다(animaLoraPanel.mjs).
서버에는 GET 만 한다. 예약어 · PNG 는 이 PC 의 사용자 데이터에 둔다.
"""
from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from app.backend.server.websocket_broadcast import broadcast_json
from core import comfyui_lora_auto_thumbs as auto_thumbs
from core import comfyui_lora_catalog as catalog
from core import comfyui_lora_library as library
from core import comfyui_loras as loras_core
from core.anima_engine.profile import ProfileError
from core.anima_engine.settings import THUMB_MAX_BYTES, png_from_image
from core.comfyui_loras import ComfyLoraError

META_BATCH = 24
_server_url = loras_core.external_server


def register_comfyui_lora_routes(app: Any, context: Any, *, run_in_thread: Any, clients: set[Any]) -> None:
    async def call(action: Any, *args: Any) -> Any:
        try:
            return await run_in_thread(action, *args)
        except ComfyLoraError as exc:
            status = {"LORA_KEYWORD_TAKEN": 409, "MODE_CHANGED": 409, "CHAIN_CHANGED": 409, "LORA_NOT_FOUND": 404,
                      "THUMB_NOT_READY": 409, "THUMB_RUNNING": 409, "STORE_BUSY": 409, "FOLDER_TAKEN": 409, "FOLDER_NOT_FOUND": 404}.get(exc.code, 422)
            return JSONResponse({"ok": False, "code": exc.code, "error": exc.message}, status_code=status)
        except catalog.LoraCatalogError as exc:
            return JSONResponse({"ok": False, "code": "SERVER_UNREACHABLE", "error": str(exc)}, status_code=502)
        except ProfileError as exc:
            return JSONResponse({"ok": False, "code": exc.code, "error": "PNG 파일을 확인해 주세요(10MB 이하)."}, status_code=422)

    async def body_of(request: Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except ValueError:
            data = None
        return data if isinstance(data, dict) else {}

    def row_payload(url: str, row: dict[str, Any], keywords: dict[str, str], marks: dict[str, Any]) -> dict[str, Any]:
        meta = catalog.cached_meta(url, row)
        return {"name": row["name"], "size": row["size"], "conflict": False, "group": row["group"], "epoch": row["epoch"],
                "keyword": keywords.get(row["name"], ""), "thumb": loras_core.thumb_info(context, row["name"]),
                "triggers": (meta or {}).get("triggers", []), "meta": meta, "modified": row.get("modified"),
                **library.item_fields(marks, row["name"])}

    def require_present(name: str) -> str:
        url = _server_url(context)
        if not name or catalog.missing_names(url, [name]):
            raise ComfyLoraError("LORA_NOT_FOUND", f"서버에서 LoRA 를 찾지 못했습니다: {name}")
        return name

    def server_row(name: Any) -> dict[str, Any]:
        row = catalog.find_row(_server_url(context), str(name or "")) if name else None
        if row is None:
            raise ComfyLoraError("LORA_NOT_FOUND", f"서버에서 LoRA 를 찾지 못했습니다: {name}")
        return row

    def library_payload(marks: dict[str, Any], rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"folders": marks["folders"]}
        if rows is not None:
            payload["orphans"] = library.orphans(marks, rows)
        return payload

    def read_all() -> dict[str, Any]:
        url = _server_url(context)
        chain = loras_core.current_chain(context)
        marks = library.load(context)
        try:
            rows = catalog.group_rows(catalog.fetch_list(url))
        except catalog.LoraCatalogError as exc:
            # 서버가 꺼져 있어도 걸어 둔 목록은 보여 준다 - 파일이 '없다' 고 하지 않는다(모르는 것이다)
            return {"ok": True, "available": [], "chain": chain, "warnings": [], "reachable": False, "error": str(exc),
                    "library": library_payload(marks)}
        library.keep_marks(context, marks, rows)
        keywords = loras_core.load_keywords(context)
        return {"ok": True, "available": [row_payload(url, row, keywords, marks) for row in rows], "chain": chain,
                "warnings": [], "reachable": True, "library": library_payload(marks, rows)}

    def read_meta(names: list[str]) -> dict[str, Any]:
        return {"ok": True, "meta": catalog.read_meta(_server_url(context), names)}

    def put_keyword(data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name") or "")
        rows = {row["name"]: row for row in catalog.fetch_list(_server_url(context))}
        keyword = loras_core.set_keyword(context, name, str(data.get("keyword") or ""), set(rows))
        library.touch(context, rows[name])
        return {"ok": True, "name": name, "keyword": keyword}

    def put_item(data: dict[str, Any]) -> dict[str, Any]:
        changes = {key: data[key] for key in library.EDITABLE if key in data}
        return {"ok": True, "item": library.edit_item(context, server_row(data.get("name")), changes)}

    def put_folder(data: dict[str, Any]) -> dict[str, Any]:
        folders = library.edit_folder(context, str(data.get("op") or ""), str(data.get("id") or ""),
                                      str(data.get("name") or ""))
        return {"ok": True, "folders": folders}

    def relink(data: dict[str, Any]) -> dict[str, Any]:
        """서버에서 이름이 바뀐 파일을 다시 잇는다 - 정리 정보 · 예약어 · PNG 를 새 이름으로 옮긴다."""
        old = str(data.get("from") or "")
        rows = catalog.group_rows(catalog.fetch_list(_server_url(context)))
        if any(library.card_key(row["name"]) == old for row in rows):
            raise ComfyLoraError("CHAIN_CHANGED", "그사이 목록이 바뀌었습니다. 다시 읽어 주세요.")
        members = [row for row in rows if library.card_key(row["name"]) == data.get("to")]
        if not members:
            raise ComfyLoraError("LORA_NOT_FOUND", f"서버에서 LoRA 를 찾지 못했습니다: {data.get('to')}")
        library.move_record(context, old, {**members[0], "members": members})
        return {"ok": True}

    def put_thumb(name: str, data: bytes) -> dict[str, Any]:
        thumb = loras_core.put_thumb(context, require_present(name), data)
        library.touch(context, server_row(name), thumb=True)
        return {"ok": True, "thumb": thumb}

    def thumb_from_history(data: dict[str, Any]) -> dict[str, Any]:
        store = getattr(context, "result_store", None)
        item = store.get_item(str(data.get("history_id") or "")) if store is not None else None
        if item is None or getattr(item, "image", None) is None:
            raise ComfyLoraError("LORA_NOT_FOUND", "히스토리에서 그 그림이 사라졌습니다 - 다시 고르세요.")
        return put_thumb(str(data.get("name") or ""), png_from_image(item.image))

    def history(name: str) -> dict[str, Any]:
        store = getattr(context, "result_store", None)
        return {"ok": True, "candidates": store.comfyui_lora_candidates(name) if store is not None else []}

    @app.get("/api/comfyui-lora/status")
    async def comfyui_lora_status():
        return {"ok": True, "active": bool(await run_in_thread(_server_url, context))}

    @app.get("/api/comfyui-lora/loras")
    async def comfyui_lora_list():
        return await call(read_all)

    @app.put("/api/comfyui-lora/loras")
    async def comfyui_lora_save(request: Request):
        data = await body_of(request)

        def save() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            # 프리셋 전환과 같은 잠금 - 이 작업은 다른 스레드라, 사이에 프리셋이 바뀌면 앞 프리셋의 설정이 통째로 새
            # 프리셋에 적힌다(sync_param_into_current_preset 은 읽고 · 고치고 · 쓴다).
            from core.headless_random_prompt_service import pipeline_swap_lock
            with pipeline_swap_lock(context):
                chain = loras_core.save_chain(context, data.get("chain"), data.get("base"))
                preset = context.sync_param_into_current_preset(loras_core.PARAM_KEY)
                messages = [context.generation_param_schema_payload()]
                if preset:
                    messages.append(context.module_state_payload("prompt_engineering"))
            return chain, messages

        result = await call(save)
        if isinstance(result, JSONResponse):
            return result
        chain, messages = result
        # 다른 파라미터를 바꿨을 때(session_commands 의 set_param)와 같다 - 고른 프리셋에 바로 반영하고 모든 탭에 알린다
        for message in messages:
            await broadcast_json(clients, message)
        return {"ok": True, "chain": chain, "warnings": []}

    @app.post("/api/comfyui-lora/loras/meta")
    async def comfyui_lora_meta(request: Request):
        names = (await body_of(request)).get("names")
        names = [name for name in names if isinstance(name, str)][:META_BATCH] if isinstance(names, list) else []
        return await call(read_meta, names)

    @app.put("/api/comfyui-lora/loras/keyword")
    async def comfyui_lora_keyword(request: Request):
        return await call(put_keyword, await body_of(request))

    @app.put("/api/comfyui-lora/library/item")
    async def comfyui_lora_library_item(request: Request):
        return await call(put_item, await body_of(request))

    @app.post("/api/comfyui-lora/library/folder")
    async def comfyui_lora_library_folder(request: Request):
        return await call(put_folder, await body_of(request))

    @app.post("/api/comfyui-lora/library/relink")
    async def comfyui_lora_library_relink(request: Request):
        return await call(relink, await body_of(request))

    @app.get("/api/comfyui-lora/auto-thumbs")
    async def comfyui_lora_auto_thumbs():
        return {"ok": True, "job": auto_thumbs.current(context)}

    @app.post("/api/comfyui-lora/auto-thumbs/start")
    async def comfyui_lora_auto_thumbs_start(request: Request):
        data = await body_of(request)
        return await call(lambda: {"ok": True, "job": auto_thumbs.start(context, data)})

    @app.post("/api/comfyui-lora/auto-thumbs/stop")
    async def comfyui_lora_auto_thumbs_stop(request: Request):
        return {"ok": True, "job": auto_thumbs.stop(context, (await body_of(request)).get("id"))}

    @app.get("/api/comfyui-lora/loras/thumb")
    async def comfyui_lora_thumb(request: Request, name: str):
        def read() -> Response:
            path = loras_core.thumb_path(context, name)
            if not path.is_file():
                raise ComfyLoraError("LORA_NOT_FOUND", "PNG 가 없습니다.")
            cache = "public, max-age=31536000, immutable" if request.query_params.get("v") else "no-cache"
            return Response(path.read_bytes(), media_type="image/png", headers={"Cache-Control": cache})
        return await call(read)

    @app.put("/api/comfyui-lora/loras/thumb")
    async def comfyui_lora_thumb_put(request: Request, name: str):
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > THUMB_MAX_BYTES:
                break
        return await call(put_thumb, name, bytes(data))

    @app.delete("/api/comfyui-lora/loras/thumb")
    async def comfyui_lora_thumb_delete(name: str):
        def delete() -> dict[str, Any]:
            loras_core.thumb_path(context, name).unlink(missing_ok=True)
            return {"ok": True}
        return await call(delete)

    @app.get("/api/comfyui-lora/loras/history")
    async def comfyui_lora_history(name: str = ""):
        return await call(history, name)

    @app.post("/api/comfyui-lora/loras/thumb/history")
    async def comfyui_lora_thumb_history(request: Request):
        return await call(thumb_from_history, await body_of(request))
