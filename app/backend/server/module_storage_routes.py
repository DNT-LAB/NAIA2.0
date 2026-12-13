from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from core.web_session_context import WebSessionContext
from core.headless_payload_utils import is_loopback_host
from core.ref_vibe_library import LibraryError, get_ref_vibe_library


AsyncRunner = Callable[..., Awaitable[Any]]


def _safe_name(value: str) -> str:
    name = Path(str(value or "").strip()).name
    return "" if name in {"", ".", ".."} else name


def _thumbnail_cache(context: WebSessionContext) -> dict[tuple[str, int, int], bytes]:
    cache = getattr(context, "module_storage_thumbnail_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        context.module_storage_thumbnail_cache = cache
    return cache


# 미리보기(마우스를 올렸을 때 크게)는 큰 판을 받는다(REF & VIBE 2026-10-23). 고를 수 있는 크기는 둘뿐 - 아무 숫자나 받으면
# 캐시가 크기마다 갈린다.
_THUMB_SIZES = (256, 640)


def _thumb_size(size: int) -> int:
    return _THUMB_SIZES[-1] if int(size or 0) > _THUMB_SIZES[0] else _THUMB_SIZES[0]


def _thumbnail_payload(context: WebSessionContext, image_path: Path, size: int = 256) -> bytes:
    stat = image_path.stat()
    size = _thumb_size(size)
    cache_key = (str(image_path), int(stat.st_mtime_ns), int(stat.st_size), size)
    cache = _thumbnail_cache(context)
    cached = cache.get(cache_key)
    if isinstance(cached, bytes):
        return cached

    from PIL import Image

    with Image.open(image_path) as image:
        image.load()
        thumb = image.convert("RGB")
        thumb.thumbnail((size, size), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        thumb.save(buffer, "WEBP", quality=78, method=4)
    payload = buffer.getvalue()
    if len(cache) > 256:
        cache.clear()
    cache[cache_key] = payload
    return payload


def _character_reference_thumb(context: WebSessionContext, file_hash: str, size: int = 256) -> bytes:
    safe_hash = _safe_name(file_hash)
    if not safe_hash:
        raise FileNotFoundError("Character Reference thumbnail not found")
    image_path = context._existing_save_path("character_reference", "images", f"{safe_hash}.png")
    if not image_path.exists():
        raise FileNotFoundError("Character Reference thumbnail not found")
    return _thumbnail_payload(context, image_path, size)


def _vibe_transfer_thumb(context: WebSessionContext, model: str, file_hash: str, size: int = 256) -> bytes:
    safe_model = _safe_name(model)
    safe_hash = _safe_name(file_hash)
    if not safe_model or not safe_hash:
        raise FileNotFoundError("Vibe Transfer thumbnail not found")
    image_path = context._existing_save_path("vibe_transfer", safe_model, "images", f"{safe_hash}.png")
    if not image_path.exists():
        raise FileNotFoundError("Vibe Transfer thumbnail not found")
    return _thumbnail_payload(context, image_path, size)


def register_module_storage_routes(
    app: FastAPI,
    session_context: WebSessionContext,
    *,
    run_in_thread: AsyncRunner,
) -> None:
    async def library_call(method, *args, **kwargs):
        def work():
            library = get_ref_vibe_library(session_context)
            return getattr(library, method)(*args, **kwargs)

        try:
            return JSONResponse(await run_in_thread(work))
        except LibraryError as exc:
            return JSONResponse({"error": str(exc)}, status_code=exc.status)

    @app.get("/api/ref-vibe/library")
    async def api_ref_vibe_library(kind: str, model: str = "", filter: str = "all", category_id: str = "",
                                   q: str = "", sort: str = "recent", offset: int = 0, limit: int = 60,
                                   group: str = ""):
        return await library_call("list_items", kind, model=model, filter=filter, category_id=category_id,
                                  q=q, sort=sort, offset=offset, limit=limit, group=group)

    @app.get("/api/ref-vibe/library/describe")
    async def api_ref_vibe_describe(token: str = "", scope: str = "main"):
        # 프롬프트 칸의 `ref:` 호출 하나 - 마우스를 올렸을 때의 카드(차례를 굴리지 않는다)
        from core.ref_prompt_resolver import describe_ref_call

        def work():
            return describe_ref_call(get_ref_vibe_library(session_context), token,
                                     "char" if scope == "char" else "main")

        return JSONResponse(await run_in_thread(work))

    @app.post("/api/ref-vibe/library/item")
    async def api_ref_vibe_item(body: dict):
        return await library_call("edit_item", body.get("kind"), body.get("file_hash"),
                                  model=body.get("model", ""),
                                  **{k: body[k] for k in ("name", "favorite", "reference_type", "group",
                                                         "call_prompt", "call_uc", "call_prompt_on") if k in body})

    @app.post("/api/ref-vibe/library/character-prompt")
    async def api_ref_vibe_character_prompt(body: dict):
        return await library_call("set_character_prompt", body.get("file_hash"),
                                  body.get("prompt"), body.get("uc", ""))

    @app.post("/api/ref-vibe/library/extract-features")
    async def api_ref_vibe_extract_features(body: dict):
        from core.wd_tagger_service import TaggerError

        try:
            result = await run_in_thread(
                get_ref_vibe_library(session_context).extract_character_features, body.get("file_hash")
            )
        except LibraryError as exc:
            return JSONResponse({"error": str(exc)}, status_code=exc.status)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except TaggerError as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)
        except Exception as exc:
            return JSONResponse({"error": f"Character Reference feature extraction failed: {exc}"}, status_code=500)
        return {**result, "space_url": "https://huggingface.co/spaces/SmilingWolf/wd-tagger", "notice": "\uc6f9\uc5d0\uc11c \uc0ac\uc6a9"}

    @app.post("/api/ref-vibe/library/category")
    async def api_ref_vibe_category(body: dict):
        return await library_call("change_category", body.get("kind"), body.get("op"),
                                  category_id=body.get("category_id", ""), name=body.get("name", ""),
                                  order=body.get("order"), model=body.get("model", ""), group=body.get("group", ""))

    @app.post("/api/ref-vibe/library/move")
    async def api_ref_vibe_move(body: dict):
        return await library_call("move_items", body.get("kind"), body.get("file_hashes"),
                                  category_id=body.get("category_id", ""), model=body.get("model", ""),
                                  group=body.get("group"))

    async def clusters_call(method, *args):
        from core.ref_vibe_clusters import get_ref_vibe_clusters

        def work():
            return getattr(get_ref_vibe_clusters(session_context), method)(*args)

        try:
            return JSONResponse(await run_in_thread(work))
        except LibraryError as exc:
            return JSONResponse({"error": str(exc)}, status_code=exc.status)

    @app.get("/api/ref-vibe/clusters")
    async def api_ref_vibe_clusters():
        return await clusters_call("list_clusters")

    @app.post("/api/ref-vibe/clusters")
    async def api_ref_vibe_change_cluster(request: Request, body: dict):
        if body.get("op") == "delete" and not is_loopback_host(request.client.host if request.client else ""):
            return JSONResponse({"error": "Cluster deletion is loopback only"}, status_code=403)
        return await clusters_call("change_cluster", body)

    @app.post("/api/ref-vibe/library/duplicate")
    async def api_ref_vibe_duplicate(body: dict):
        # 보관 그림 복제(우클릭 · 사용자 2026-11-25) - 같은 그림을 다른 프롬프트로 따로 쓰려고
        if body.get("kind") != "character_reference":
            return JSONResponse({"error": "Only Character Reference items can be duplicated"}, status_code=400)
        return await library_call("duplicate_character", body.get("file_hash"))

    @app.get("/api/ref-vibe/library/image")
    async def api_ref_vibe_image(file_hash: str = ""):
        # 크롭 창이 그리는 원본(썸네일은 640 까지라 원본 픽셀로 자를 수 없다)
        def work():
            return get_ref_vibe_library(session_context).character_image_path(file_hash)

        try:
            image_path = await run_in_thread(work)
        except LibraryError as exc:
            return JSONResponse({"error": str(exc)}, status_code=exc.status)
        return FileResponse(image_path, media_type="image/png", headers={"Cache-Control": "private, no-store"})

    @app.post("/api/ref-vibe/library/crop")
    async def api_ref_vibe_crop(request: Request, body: dict):
        # 보관 그림 자르기(우클릭 > 이미지 크롭 · 사용자 2026-11-25) - mode new = 새 그림 · replace = 원본 자리(옛 그림을 지운다)
        if body.get("kind") != "character_reference":
            return JSONResponse({"error": "Only Character Reference items can be cropped"}, status_code=400)
        mode = body.get("mode", "new")
        # 원본을 바꾸는 저장은 옛 그림을 지운다 - 보관함 삭제와 같이 이 기계에서만
        from app.backend.server.install_manager_routes import _is_local_request
        if mode == "replace" and not _is_local_request(request):
            return JSONResponse({"error": "원본을 바꾸는 저장은 이 PC 에서만 됩니다 - 새 그림으로 저장해 주세요"},
                                status_code=403)
        try:
            return await library_call("crop_character", body.get("file_hash"), body.get("box"), mode)
        except OSError:
            return JSONResponse({"error": "보관함 파일을 읽거나 저장하지 못했습니다. 파일 사용 여부와 저장 공간을 확인하세요."}, status_code=500)

    @app.post("/api/ref-vibe/library/delete")
    async def api_ref_vibe_delete(request: Request, body: dict):
        if not is_loopback_host(request.client.host if request.client else ""):
            return JSONResponse({"error": "Storage deletion is loopback only"}, status_code=403)
        if body.get("kind") != "character_reference":
            return JSONResponse({"error": "Use Vibe delete_storage for vibe items"}, status_code=400)
        return await library_call("delete_character", body.get("file_hash"))

    @app.get("/api/module-storage/character-reference/thumb")
    async def api_character_reference_storage_thumb(file_hash: str = "", size: int = 256):
        try:
            payload = await run_in_thread(_character_reference_thumb, session_context, file_hash, size)
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"error": f"Character Reference thumbnail failed: {exc}"}, status_code=500)
        return Response(
            content=payload,
            media_type="image/webp",
            headers={"Cache-Control": "private, max-age=3600"},
        )

    @app.get("/api/module-storage/vibe/thumb")
    async def api_vibe_transfer_storage_thumb(model: str = "", file_hash: str = "", size: int = 256):
        try:
            payload = await run_in_thread(_vibe_transfer_thumb, session_context, model, file_hash, size)
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"error": f"Vibe Transfer thumbnail failed: {exc}"}, status_code=500)
        return Response(
            content=payload,
            media_type="image/webp",
            headers={"Cache-Control": "private, max-age=3600"},
        )
