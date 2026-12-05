"""LoRA 학습 최소 진입로 HTTP 계약 - 요구사항 목록 · ComfyUI 주소 점검(읽기만).

점검은 백엔드가 화면이 준 주소로 GET 을 보낸다 → 로컬 PC 에서만(터널 · 원격 휴대폰에서는 막는다).
점검 결과는 저장하지 않고, 저장된 comfyui_url · API 모드도 바꾸지 않는다.
"""
import threading
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

from app.backend.server.install_manager_routes import _is_local_request
from core.lora_trainer import contract, entry_check

# 점검은 한 번에 하나 - 느린 주소를 여러 번 눌러 작업 스레드를 다 붙잡지 않게
_CHECK_LOCK = threading.Lock()


def _check_once(url):
    """작업 스레드 안에서 잠그고 푼다. ⚠️ 요청 태스크에서 잠그면, 태스크가 취소될 때(asyncio.to_thread 는 작업을
    멈추지 않는다) 점검이 아직 도는데 잠금이 먼저 풀린다(Codex 재리뷰 12-05). 바쁘면 None."""
    if not _CHECK_LOCK.acquire(blocking=False):
        return None
    try:
        return entry_check.evaluate(url)
    finally:
        _CHECK_LOCK.release()


def _foreign_origin(request) -> bool:
    """다른 사이트 페이지가 보낸 요청인가. Origin 이 없으면(같은 출처 GET · 도구) 통과, 있으면 Host 와 같아야 한다."""
    origin = request.headers.get("origin")
    if origin is None:
        return False
    try:
        netloc = urlsplit(origin).netloc.lower()
    except ValueError:
        return True
    return not netloc or netloc != (request.headers.get("host") or "").lower()


def register_lora_trainer_routes(app, context, *, run_in_thread):
    def guard(request):
        host = request.client.host if request.client else ""
        allowed, reason = context.setup_gate(host)
        if not _is_local_request(request) or not allowed:
            return JSONResponse({"ok": False, "code": "LOCAL_ONLY",
                                 "error": reason or "이 작업은 로컬 PC에서만 가능합니다."}, status_code=403)
        return None

    def saved_comfyui_url():
        try:
            return str(context.secure_token_manager.get_token("comfyui_url") or "")
        except Exception:
            return ""

    @app.get("/api/lora-train/requirements")
    async def requirements():
        summary = contract.contract_summary()
        return {"ok": True, "rows": contract.requirements(),
                "node": {"folder": summary["node_folder"], "health_path": summary["health_path"],
                         "contract_version": summary["node_contract_version"],
                         "sd_scripts_commit": summary["sd_scripts_commit"]},
                "saved_comfyui_url": saved_comfyui_url()}

    @app.post("/api/lora-train/check")
    async def check(request: Request):
        denied = guard(request)
        if denied is not None:
            return denied
        # ⚠️ 로컬 가드만으로는 부족하다 - 사용자의 브라우저에 열린 다른 사이트도 localhost 로 보낼 수 있다.
        #    JSON 만 받으면 다른 출처는 preflight 에서 막히고, Origin 이 있으면 같은 출처인지 본다.
        if _foreign_origin(request):
            return JSONResponse({"ok": False, "code": "FOREIGN_ORIGIN", "error": "다른 사이트에서 온 요청입니다."},
                                status_code=403)
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            return JSONResponse({"ok": False, "code": "UNSUPPORTED_MEDIA_TYPE", "error": "JSON 으로 보내 주세요."},
                                status_code=415)
        try:
            body = await request.json()
        except Exception:
            body = None
        if not isinstance(body, dict) or ("url" in body and not isinstance(body["url"], str)):
            return JSONResponse({"ok": False, "code": "PARAM_OUT_OF_RANGE", "error": "요청 형식을 확인해 주세요."},
                                status_code=422)
        url = body.get("url") or saved_comfyui_url()
        result = await run_in_thread(_check_once, url)
        if result is None:
            return JSONResponse({"ok": False, "code": "CHECK_BUSY", "error": "이미 점검 중입니다."}, status_code=409)
        return result
