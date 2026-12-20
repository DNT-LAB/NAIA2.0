"""Settings > 다른 기기에서 접속: 두 스위치와 접속 코드. 전부 이 PC 화면에서만 읽고 바꾼다(core/remote_access.py)."""

from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse

from core.api_config_service import private_lan_ips
from core.remote_access import is_loopback_bind, remote_access
from core.web_session_context import WebSessionContext
from core.web_shell_config import DEFAULT_WEB_SHELL_PORT


def register_remote_access_routes(
    app: FastAPI,
    context: WebSessionContext,
    *,
    run_in_thread: Callable[..., Awaitable[Any]],
    clients: set[WebSocket],
) -> None:
    def denied(req: Request) -> JSONResponse | None:
        # 코드를 넣고 들어온 기기도 코드 · 스위치는 못 본다 - 한 번 빌려준 기기가 문을 열어 둘 수 없게.
        if req.scope.get("naia_local") is True:
            return None
        return JSONResponse({"error": "이 설정은 NAIA를 실행한 PC에서만 바꿀 수 있습니다."}, status_code=403)

    def payload(**extra: Any) -> dict[str, Any]:
        access = remote_access(context)
        port = int(context.remote_params.get("web_session_port") or DEFAULT_WEB_SHELL_PORT)
        return {
            "enabled": access.enabled,
            "require_code": access.require_code,
            "code": access.display_code(),
            "urls": [f"http://{ip}:{port}/" for ip in private_lan_ips()] if access.enabled else [],
            # 켰는데 아직 127.0.0.1 로만 듣고 있다 = 재시작해야 다른 기기가 닿는다.
            "restart_required": access.enabled and is_loopback_bind(access.bind_host),
            "notice": access.notice,
            **extra,
        }

    @app.get("/api/remote-access")
    async def remote_access_state(req: Request):
        return denied(req) or await run_in_thread(payload)

    @app.post("/api/remote-access")
    async def remote_access_update(req: Request):
        if blocked := denied(req):
            return blocked
        try:
            body = await req.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return JSONResponse({"error": "invalid request"}, status_code=400)
        changes = {key: body[key] for key in ("enabled", "require_code") if key in body}
        renew = body.get("new_code") is True
        if any(not isinstance(value, bool) for value in changes.values()):
            return JSONResponse({"error": "invalid request"}, status_code=400)
        access = remote_access(context)
        saved = True
        try:
            if changes or renew:
                await run_in_thread(access.update, **changes, renew_code=renew)
            elif body.get("dismiss_notice") is True:
                await run_in_thread(access.dismiss_notice)
        except OSError as exc:
            saved = False
            print(f"[warn] remote access settings not saved: {ascii(exc)}", flush=True)
        if changes or renew:
            # 끄면 터널도 내린다 - 관문이 이미 막지만, 쓸 수 없는 공개 주소를 남겨 둘 이유가 없다.
            if not access.enabled and context.api_config_service.cloudflared.status().get("active"):
                await run_in_thread(context.set_cloudflared_enabled, False)
            # 같은 PC 의 다른 창도 새 코드 · 스위치를 다시 읽는다(api_status 를 받으면 패널이 새로 읽는다).
            for client in list(clients):
                host = getattr(getattr(client, "client", None), "host", None) or ""
                try:
                    await client.send_text(json.dumps(context.api_status_payload(host), ensure_ascii=False))
                except Exception:
                    continue
        return await run_in_thread(payload, saved=saved)
