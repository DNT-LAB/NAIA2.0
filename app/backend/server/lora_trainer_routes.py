"""Read-only LoRA caption API. No filesystem paths, installation or remote requests."""
import json
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from app.backend.server.install_manager_routes import _is_local_request
from core.lora_trainer import contract

_NO_STORE = {"Cache-Control": "no-store"}
_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp"}


def _error(status: int, code: str, message: str):
    return JSONResponse({"ok": False, "code": code, "error": message}, status_code=status, headers=_NO_STORE)


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is None:
        return True
    try:
        parsed = urlsplit(origin)
        return parsed.scheme == request.url.scheme and parsed.netloc.lower() == request.headers.get("host", "").lower()
    except ValueError:
        return False


def _process(context, raw, media_type, bundle):
    if media_type != "application/json":
        return contract.from_image(raw)
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        body = None
    if isinstance(body, dict):
        if bundle and set(body) == {"items"}:
            return contract.archive(body["items"])
        if not bundle and set(body) == {"prompt"} and isinstance(body["prompt"], str):
            return contract.caption(body["prompt"])
        if not bundle and set(body) == {"latest"} and body["latest"] is True:
            item = context.result_store.latest_item
            if item is None:
                raise contract.CaptionError("최근 생성 결과가 없습니다.")
            result = contract.from_metadata({"generation_params": item.generation_params,
                                             "prompt_context": item.prompt_context})
            result["name"] = Path(item.filepath).name if item.filepath else item.filename
            return result
    raise contract.CaptionError("요청 형식을 확인해 주세요.")


def register_lora_trainer_routes(app, context, *, run_in_thread):
    async def handle(request: Request, *, bundle=False):
        if not _is_local_request(request) or not _same_origin(request):
            return _error(403, "LOCAL_ONLY", "NAIA를 실행한 PC에서 같은 주소로 열어 주세요.")
        media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if media_type == "application/json":
            limit = contract.MAX_ARCHIVE_REQUEST if bundle else contract.MAX_TEXT * 4
        elif not bundle and media_type in _IMAGE_TYPES:
            limit = contract.MAX_IMAGE
        else:
            return _error(415, "UNSUPPORTED_MEDIA_TYPE", "지원하지 않는 파일 형식입니다.")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > limit:
                return _error(413, "TOO_LARGE", "파일 또는 요청이 너무 큽니다. 크기나 개수를 줄여 주세요.")
            data.extend(chunk)
        try:
            result = await run_in_thread(_process, context, data, media_type, bundle)
        except contract.CaptionError as exc:
            return _error(422, "INVALID_CAPTION", str(exc))
        except contract.VocabularyError:
            return _error(503, "VOCABULARY_UNAVAILABLE", "general 태그 사전이 없거나 손상되었습니다.")
        if bundle:
            return Response(result, media_type="application/zip", headers={
                **_NO_STORE, "Content-Disposition": 'attachment; filename="captions.zip"',
            })
        return JSONResponse(result, headers=_NO_STORE)

    @app.post("/api/lora-train/caption")
    async def caption(request: Request):
        return await handle(request)

    @app.post("/api/lora-train/captions.zip")
    async def download(request: Request):
        return await handle(request, bundle=True)
