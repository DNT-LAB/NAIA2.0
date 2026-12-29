"""LoRA 학습 창의 API - 캡션 정제(읽기만)와 학습 서버 연결. 연결 키는 응답에 싣지 않는다."""
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.backend.server.install_manager_routes import _is_local_request
from core.lora_trainer import contract, local_install, remote, sidecar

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


class _NoRecord(Exception):
    """생성 기록도 캡션 파일도 없는 그림 - 화면이 그림 파일을 보내 최종 프롬프트에서 읽는다."""


def _recorded(context, url: str) -> dict:
    """NAIA 화면의 그림 주소 -> 그 그림의 생성 기록(이번 실행) 또는 저장할 때 남긴 캡션."""
    from app.backend.server.result_display_routes import validate_viewer_path

    parsed = urlsplit(url)
    path, item, place = unquote(parsed.path), None, None
    if parsed.scheme or parsed.netloc:
        raise _NoRecord
    if path.startswith("/api/history/image/"):
        item = context.result_store.get_item(path.rsplit("/", 1)[1])
        place = getattr(item, "filepath", "") or None
    elif path.startswith("/api/viewer/image/"):
        place = validate_viewer_path(context, path.removeprefix("/api/viewer/image/"))
    elif path == "/api/output-index/file":
        from core.output_index.service import output_index_service

        from app.backend.server.output_index_routes import _file_id

        query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        try:
            place = output_index_service(context).checked_path(
                int(query["row"]), _file_id(query.get("id")), int(query["epoch"]) if "epoch" in query else None)
        except (KeyError, ValueError, HTTPException) as exc:
            raise _NoRecord from exc
    if item is None and place:
        same = os.path.normcase(os.path.abspath(place))
        item = next((row for row in context.result_store.history_snapshot()
                     if row.filepath and os.path.normcase(os.path.abspath(row.filepath)) == same), None)
    made = sidecar.read(place) if place else None      # 사람이 고쳤을 수 있으므로 파일이 먼저다
    if made is None and item is not None:
        made = contract.from_item(item)
    elif item is not None:                            # 파일보다 이번 실행의 기록이 되살릴 태그를 더 잘 안다
        try:
            live = contract.from_item(item)
        except contract.CaptionError:
            live = {"caption": "", "removed": []}
        known = {tag.strip().casefold() for tag in made["caption"].split(",")} | {""}
        made["removed"] = [tag for tag in dict.fromkeys([*live["caption"].split(", "), *live["removed"], *made["removed"]])
                           if tag.casefold() not in known]
    if made is None:
        raise _NoRecord
    return made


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
        if not bundle and set(body) == {"source"} and isinstance(body["source"], str):
            return _recorded(context, body["source"])
        if not bundle and set(body) == {"latest"} and body["latest"] is True:
            item = context.result_store.latest_item
            if item is None:
                raise contract.CaptionError("최근 생성 결과가 없습니다.")
            result = contract.from_item(item)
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
        except _NoRecord:
            return _error(404, "NO_RECORD", "이 그림의 생성 기록이 없습니다.")
        except contract.CaptionError as exc:
            return _error(422, "INVALID_CAPTION", str(exc))
        except contract.VocabularyError:
            return _error(503, "VOCABULARY_UNAVAILABLE", "general 태그 사전이 없거나 손상되었습니다.")
        if bundle:
            return Response(result, media_type="application/zip", headers={
                **_NO_STORE, "Content-Disposition": 'attachment; filename="captions.zip"',
            })
        return JSONResponse({**result, "missed": contract.missed(result["removed"])}, headers=_NO_STORE)

    async def trainer(request: Request, work, limit=65536):
        """학습 서버에 관한 요청 하나. 이 PC 에서 연 화면만 부를 수 있다."""
        if not _is_local_request(request) or not _same_origin(request):
            return _error(403, "LOCAL_ONLY", "NAIA를 실행한 PC에서 같은 주소로 열어 주세요.")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > limit:
                return _error(413, "TOO_LARGE", "파일 또는 요청이 너무 큽니다.")
            data.extend(chunk)
        try:
            result = await run_in_thread(work, bytes(data))
        except remote.Error as exc:
            return _error(exc.status if 400 <= exc.status < 600 else 502, exc.code, exc.message)
        return JSONResponse({"ok": True, **result}, headers=_NO_STORE)

    def _json(raw: bytes) -> dict:
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            raise remote.Error("bad_request", "요청 형식을 확인해 주세요.")
        return body

    @app.get("/api/lora-train/link")
    async def linked(request: Request):
        return await trainer(request, lambda _raw: remote.linked())

    @app.post("/api/lora-train/link")
    async def link(request: Request):
        """{address, key} = 새 연결("" = 이 PC) · {} = 지금 연결을 깨운다."""
        def work(raw):
            body = _json(raw)
            address, key = body.get("address"), body.get("key", "")
            if address is None:
                return remote.wake()
            if not isinstance(address, str) or not isinstance(key, str):
                raise remote.Error("bad_request", "요청 형식을 확인해 주세요.")
            return remote.link(address, key)
        return await trainer(request, work)

    @app.delete("/api/lora-train/link")
    async def unlink(request: Request, link: str = ""):
        """[연결 종료]. 학습기와 돌고 있는 학습은 그대로 둔다."""
        return await trainer(request, lambda _raw: remote.unlink(link))

    @app.get("/api/lora-train/install")
    async def install_plan(request: Request, comfy: str = ""):
        """[이 PC에 설치] 를 누르기 전에 보여 줄 것과, 지금 설치가 어디까지 왔는지. 아무것도 바꾸지 않는다."""
        return await trainer(request, lambda _raw: {"plan": local_install.plan(context, comfy), "install": local_install.status(context)})

    @app.get("/api/lora-train/install/status")
    async def install_status(request: Request):
        return await trainer(request, lambda _raw: {"install": local_install.status(context)})

    @app.post("/api/lora-train/install")
    async def install(request: Request):
        """{comfy: "" = NAIA 의 ANIMA 엔진, license: 모델 라이선스를 확인했는가}"""
        def work(raw):
            body = _json(raw)
            comfy, agreed = body.get("comfy", ""), body.get("license", False)
            if not isinstance(comfy, str) or not isinstance(agreed, bool):
                raise remote.Error("bad_request", "요청 형식을 확인해 주세요.")
            return {"install": local_install.start(context, comfy, agreed)}
        return await trainer(request, work)

    @app.post("/api/lora-train/install/cancel")
    async def install_cancel(request: Request):
        return await trainer(request, lambda _raw: {"install": local_install.cancel(context)})

    @app.post("/api/lora-train/selftest")
    async def selftest(request: Request, link: str = ""):
        return await trainer(request, lambda _raw: {"job": remote.selftest(link)})

    @app.get("/api/lora-train/jobs")
    async def jobs(request: Request, link: str = ""):
        return await trainer(request, lambda _raw: remote.jobs(link))

    @app.post("/api/lora-train/stop")
    async def stop(request: Request, name: str, link: str = ""):
        return await trainer(request, lambda _raw: {"job": remote.stop(link, name)})

    @app.get("/api/lora-train/sample")
    async def sample(request: Request, name: str, file: str, link: str = ""):
        if not _is_local_request(request) or not _same_origin(request):
            return _error(403, "LOCAL_ONLY", "NAIA를 실행한 PC에서 같은 주소로 열어 주세요.")
        try:
            data = await run_in_thread(remote.sample, link, name, file)
        except remote.Error as exc:
            return _error(exc.status if 400 <= exc.status < 600 else 502, exc.code, exc.message)
        return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/lora-train/autotag")
    async def autotag(request: Request):
        return await trainer(request, lambda _raw: {"on": sidecar.enabled(context)})

    @app.post("/api/lora-train/autotag")
    async def set_autotag(request: Request):
        """[자동 태깅 활성화] - 그림을 저장할 때 캡션 TXT 를 함께 남긴다."""
        def work(raw):
            on = _json(raw).get("on")
            if not isinstance(on, bool):
                raise remote.Error("bad_request", "요청 형식을 확인해 주세요.")
            context.auto_save_state[sidecar.SETTING] = on
            context.save_remote_ui_state()
            return {"on": on}
        return await trainer(request, work)

    @app.get("/api/lora-train/manual")
    async def manual(request: Request):
        if not _is_local_request(request):
            return _error(403, "LOCAL_ONLY", "NAIA를 실행한 PC에서 열어 주세요.")
        return Response(await run_in_thread(remote.SCRIPT.with_name("MANUAL.txt").read_bytes), media_type="text/plain; charset=utf-8", headers=_NO_STORE)

    @app.get("/api/lora-train/job")
    async def job(request: Request, name: str, link: str = ""):
        return await trainer(request, lambda _raw: {"job": remote.job(link, name)})

    @app.put("/api/lora-train/dataset")
    async def dataset(request: Request, dataset: str, name: str, link: str = ""):
        return await trainer(request, lambda raw: remote.send(link, dataset, name, raw), contract.MAX_IMAGE)

    @app.delete("/api/lora-train/dataset")
    async def drop(request: Request, dataset: str, link: str = ""):
        return await trainer(request, lambda _raw: remote.drop(link, dataset))

    @app.post("/api/lora-train/start")
    async def start(request: Request, link: str = ""):
        return await trainer(request, lambda raw: {"job": remote.start(link, _json(raw))})

    @app.post("/api/lora-train/open-folder")
    async def open_folder(request: Request, name: str, link: str = ""):
        return await trainer(request, lambda _raw: remote.open_result(link, name))

    @app.get("/api/lora-train/file")
    async def file(request: Request, name: str, link: str = ""):
        """원격 학습기의 마지막 LoRA 를 브라우저로 내려받는다."""
        if not _is_local_request(request) or not _same_origin(request):
            return _error(403, "LOCAL_ONLY", "NAIA를 실행한 PC에서 같은 주소로 열어 주세요.")
        try:
            filename, size, source = await run_in_thread(remote.open_file, link, name)
        except remote.Error as exc:
            return _error(exc.status if 400 <= exc.status < 600 else 502, exc.code, exc.message)

        def chunks():
            with source:
                while chunk := source.read(1 << 20):
                    yield chunk

        return StreamingResponse(chunks(), media_type="application/octet-stream", headers={
            **_NO_STORE, "Content-Disposition": f'attachment; filename="{filename}"', **({"Content-Length": size} if size else {}),
        })

    @app.post("/api/lora-train/monitor")
    async def monitor(request: Request, link: str = ""):
        return await trainer(request, lambda _raw: {"url": remote.monitor(link)})

    @app.post("/api/lora-train/caption")
    async def caption(request: Request):
        return await handle(request)

    @app.post("/api/lora-train/captions.zip")
    async def download(request: Request):
        return await handle(request, bundle=True)
