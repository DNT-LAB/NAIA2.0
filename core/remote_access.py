"""다른 기기에서 NAIA 를 여는 것을 막고 여는 관문.

사용자 제보(2026-12-20): 가만히 둔 NAIA 가 다른 그림을 만들고 프롬프트도 바뀌었다. 침입이었는지는 밝히지 못했지만,
서버가 기본으로 0.0.0.0 에 열리고 아무 확인 없이 명령을 받는 것은 사실이었다. 사용자가 정한 스위치는 둘이다.

- **다른 기기에서 접속**(기본 꺼짐): 끄면 이 PC 에서 온 요청만 받는다. 수신 주소도 127.0.0.1 로 좁힌다(다음 시작부터).
- **접속 코드 사용**(기본 켜짐): 새 기기는 처음 한 번 코드를 넣는다. 새 코드를 만들면 들어와 있던 기기가 모두 끊긴다.

스위치 없이 **늘** 하는 일:
- 다른 사이트가 보낸 요청(Origin · Sec-Fetch-Site)을 거절한다. 사용자가 연 아무 웹페이지가 127.0.0.1 의 NAIA 에 명령을
  보낼 수 있었고, 이것은 수신 주소를 좁혀도 막히지 않는다.
- '이 PC' 판정은 상대 주소만 보지 않는다. Cloudflared 같은 터널 · 프록시는 127.0.0.1 에서 들어오고, DNS rebinding 은
  브라우저가 127.0.0.1 로 붙지만 Host 가 남의 도메인이다. 셋(상대 주소 · Host · 전달 헤더)이 모두 이 PC 여야 한다.
- 코드 스위치는 Cloudflared 로 들어올 때도 그대로 따른다(사용자 결정 2026-12-20). 예외는 모르는 도메인 하나다 - 남의
  웹페이지가 DNS rebinding 으로 들어오는 길이고, 그 페이지는 전달 헤더도 마음대로 붙일 수 있어 Host 로만 가른다.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import secrets
import threading
import time
from collections import deque
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from core.safe_json_file import read_json_safely, write_json_safely


SETTINGS_FILE = "remote_access.json"
# 헷갈리는 글자(0 O 1 I L)를 뺐다 - 휴대폰으로 보고 친다.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
LOGIN_PATH = "/api/remote-access/login"
SESSION_PATH = "/api/remote-access/session"
# 코드 맞히기 시도 제한(모든 기기 합쳐서). 8자리는 약 8,500억 가지라 이 속도로는 맞힐 수 없다.
LOGIN_FAILURE_LIMIT = 20
LOGIN_FAILURE_WINDOW_S = 60.0
LOGIN_BODY_LIMIT = 1024
COOKIE_MAX_AGE_S = 365 * 24 * 60 * 60

_FORWARD_HEADERS = frozenset({b"forwarded", b"via", b"x-real-ip", b"cf-connecting-ip", b"cf-ray", b"cdn-loop"})
_FORWARD_PREFIXES = (b"x-forwarded-", b"tailscale-")
_TRUSTED_SUFFIXES = (".local", ".ts.net", ".trycloudflare.com")


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def clean_code(value: Any) -> str:
    return "".join(ch for ch in str(value or "").upper() if ch.isalnum())


def is_loopback_bind(host: Any) -> bool:
    return _is_loopback_name(str(host or "").strip().lower())


def _is_loopback_name(name: str) -> bool:
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _split_host(value: str) -> tuple[str, int | None]:
    """`Host` 값이나 주소의 netloc 을 (이름, 포트) 로. 못 읽으면 ("", None)."""
    try:
        parts = urlsplit(f"//{value.strip()}")
        if parts.username is not None or parts.password is not None:
            return "", None
        return (parts.hostname or "").rstrip("."), parts.port
    except ValueError:
        return "", None


def _is_direct_host(name: str) -> bool:
    """주소로 직접 들어온 것인가 - 남이 이름을 가로챌 수 있는 공개 도메인이면 False(DNS rebinding)."""
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    # 점이 없는 이름(PC 이름) · mDNS · Tailscale · Cloudflared 임시 주소 · Docker 는 공개 DNS 로 남이 만들어 줄 수 없다.
    return "." not in name or name.endswith(_TRUSTED_SUFFIXES) or name == "host.docker.internal"


class RemoteAccess:
    """두 스위치 · 코드 · 들어와 있는 다른 기기의 소켓."""

    def __init__(self, path: Path | str | None = None, *, existing_user: bool | None = None):
        self.path = Path(path) if path is not None else None
        self.enabled = False
        self.require_code = True
        self.code = new_code()
        self.secret = secrets.token_hex(32)
        self.notice = False
        self.bind_host = ""
        self._lock = threading.Lock()
        self._failures: deque[float] = deque()
        self._sockets: set[_RemoteSocket] = set()
        self._seen: tuple[int, int] | None = None
        stored = self._read()
        if stored is None:
            # 파일이 없다 = 이 기능을 처음 만난다. 쓰던 사람에게만 '꺼졌다' 고 한 번 알린다.
            if existing_user is True:
                self.notice = True
            elif existing_user is False:
                self._save_quietly()

    def _read(self) -> dict[str, Any] | None:
        self._seen = self._stamp()
        if self._seen is None:
            return None
        data = read_json_safely(self.path)
        if not isinstance(data, dict):
            data = {}
        code, secret = clean_code(data.get("code")), str(data.get("secret") or "")
        # 코드 · 비밀값이 온전할 때만 연다 - 깨진 파일은 꺼진 쪽으로 읽는다.
        intact = len(code) == CODE_LENGTH and len(secret) >= 32
        if intact:
            self.code, self.secret = code, secret
        self.enabled = intact and data.get("enabled") is True
        self.require_code = data.get("require_code") is not False
        return data

    def _stamp(self) -> tuple[int, int] | None:
        try:
            stat = self.path.stat() if self.path is not None else None
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size) if stat else None

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json_safely(self.path, {
            "enabled": self.enabled, "require_code": self.require_code, "code": self.code, "secret": self.secret,
        })
        self._seen = self._stamp()

    def _save_quietly(self) -> None:
        try:
            self._save()
        except OSError as exc:
            print(f"[warn] remote access settings not saved: {ascii(exc)}", flush=True)

    # --- 설정 ---

    def update(self, *, enabled: bool | None = None, require_code: bool | None = None, renew_code: bool = False) -> None:
        """값을 바꾸고 저장한다. 더는 허용되지 않는 기기는 저장하기 **전에** 끊는다 - 디스크가 느리거나 실패해도."""
        with self._lock:
            self._pick_up_other_changes()
            if enabled is not None:
                self.enabled = bool(enabled)
            if require_code is not None:
                self.require_code = bool(require_code)
            if renew_code:
                self.code, self.secret = new_code(), secrets.token_hex(32)
            self.notice = False
            self._drop_disallowed()
            self._save()

    def _pick_up_other_changes(self) -> None:
        """같은 데이터 폴더를 쓰는 다른 NAIA 가 그새 바꿨으면 그 값 위에 얹는다 - 안 그러면 거기서 버린 코드와
        꺼 둔 스위치를 내 저장이 되살린다."""
        stamp = self._stamp()
        if stamp is not None and stamp != self._seen:
            self._read()

    def dismiss_notice(self) -> None:
        with self._lock:
            self._pick_up_other_changes()
            self.notice = False
            self._drop_disallowed()
            self._save()

    def wanted_bind_host(self) -> str:
        return "0.0.0.0" if self.enabled else "127.0.0.1"

    def display_code(self) -> str:
        return f"{self.code[:4]} {self.code[4:]}"

    # --- 기기 확인 ---

    def session_token(self) -> str:
        return hmac.new(self.secret.encode(), self.code.encode(), hashlib.sha256).hexdigest()

    def token_ok(self, token: str) -> bool:
        return hmac.compare_digest(str(token or "").encode(), self.session_token().encode())

    def try_login(self, code: Any, *, now: float | None = None) -> tuple[str, str]:
        """('ok', 쿠키 값) · ('wrong', '') · ('busy', ''). 쿠키 값도 잠금 안에서 만든다 - 옛 코드로 들어온 기기가
        그 순간 바뀐 새 코드의 쿠키를 받아 가지 않게."""
        now = time.monotonic() if now is None else now
        with self._lock:
            while self._failures and now - self._failures[0] > LOGIN_FAILURE_WINDOW_S:
                self._failures.popleft()
            if len(self._failures) >= LOGIN_FAILURE_LIMIT:
                return "busy", ""
            if hmac.compare_digest(clean_code(code).encode(), self.code.encode()):
                return "ok", self.session_token()
            self._failures.append(now)
            return "wrong", ""

    def allows(self, *, force_code: bool, token: str) -> bool:
        if not self.enabled:
            return False
        return (not self.require_code and not force_code) or self.token_ok(token)

    def _drop_disallowed(self) -> None:
        for socket in list(self._sockets):
            if not self.allows(force_code=socket.force_code, token=socket.token):
                socket.revoke()


class _RemoteSocket:
    """다른 기기의 WebSocket 하나. 허용이 거둬지면 앱에는 '끊겼다' 고 알리고 더 보내지 않는다."""

    def __init__(self, receive, send, *, force_code: bool, token: str):
        self._receive, self._send = receive, send
        self.force_code, self.token = force_code, token
        self._loop = asyncio.get_running_loop()
        self._revoked = asyncio.Event()
        self._closing: asyncio.Task | None = None
        self._ended = False     # close 는 한 번만 나간다(앱이 먼저 닫았어도)
        self.closed = False

    def revoke(self) -> None:
        self.closed = True      # 이벤트 루프가 돌기 전에도 더 나가지 않게 먼저 세운다
        try:
            self._loop.call_soon_threadsafe(self._start_close)
        except RuntimeError:    # 루프가 이미 닫혔다
            pass

    def _start_close(self) -> None:
        # 앱이 오래 걸리는 명령을 처리하느라 receive 로 안 돌아와도 여기서 바로 끊는다.
        self._revoked.set()
        if self._closing is None:
            self._closing = asyncio.ensure_future(self.close())

    async def close(self) -> None:
        if self._ended:
            return
        self._ended = True
        try:
            await self._send({"type": "websocket.close", "code": 1008})
        except Exception:       # 이미 끊긴 소켓
            pass

    async def receive(self):
        if not self.closed:
            incoming = asyncio.ensure_future(self._receive())
            revoked = asyncio.ensure_future(self._revoked.wait())
            try:
                await asyncio.wait({incoming, revoked}, return_when=asyncio.FIRST_COMPLETED)
                if not self.closed and incoming.done():
                    return incoming.result()
            finally:
                for task in (incoming, revoked):
                    if not task.done():
                        task.cancel()
        return {"type": "websocket.disconnect", "code": 1008}

    async def send(self, message) -> None:
        if not self.closed:
            self._ended = self._ended or message["type"] == "websocket.close"
            await self._send(message)


class RemoteAccessMiddleware:
    """모든 HTTP · WebSocket 요청의 맨 앞. 앱 안의 라우트는 `scope["naia_local"]` 로 '이 PC' 인지 안다."""

    def __init__(self, app, access: RemoteAccess, tunnel_host: Callable[[], str] | None = None, port: int = 0):
        self.app = app
        self.access = access
        self.tunnel_host = tunnel_host or (lambda: "")
        # 쿠키는 포트를 가리지 않는다 - 한 PC 에 NAIA 를 둘 띄우면 서로의 쿠키를 지운다.
        self.cookie_name = f"naia_access_{int(port or 0)}"

    async def __call__(self, scope, receive, send):
        if scope["type"] not in {"http", "websocket"}:
            return await self.app(scope, receive, send)

        headers: dict[bytes, str] = {}
        for key, value in scope.get("headers") or ():
            headers.setdefault(key.lower(), value.decode("latin-1"))
        peer = str((scope.get("client") or ("",))[0] or "")
        # Host 가 두 줄이면 어느 쪽이 진짜인지 모른다 - 이 PC 로 보지 않는다(브라우저는 한 줄만 보낸다).
        hosts = [key for key, _value in scope.get("headers") or () if key.lower() == b"host"]
        host, port = _split_host(headers[b"host"]) if len(hosts) == 1 else ("", None)
        forwarded = any(name in _FORWARD_HEADERS or name.startswith(_FORWARD_PREFIXES) for name in headers)
        local = not forwarded and (
            (_is_loopback_name(peer) and _is_loopback_name(host))
            or (peer == "testclient" and (host == "testserver" or _is_loopback_name(host)))
        )

        if not self._same_site(headers, scope, host, port, forwarded):
            return await self._deny(scope, send, 403, "cross_site", headers)

        if local:
            return await self.app({**scope, "naia_local": True}, receive, send)

        # 앱 안의 '루프백만 허용' 게이트(토큰 · 폴더 열기 · 설치)가 터널 손님을 이 PC 로 보지 않게 한다.
        if _is_loopback_name(peer) or peer == "testclient":
            peer = headers.get(b"cf-connecting-ip", "").strip()
            try:
                peer = "0.0.0.0" if ipaddress.ip_address(peer).is_loopback else peer
            except ValueError:
                peer = "0.0.0.0"
            scope = {**scope, "client": (peer, 0)}
        scope = {**scope, "naia_local": False}

        access = self.access
        if not access.enabled:
            return await self._deny(scope, send, 403, "off", headers)
        force_code = not _is_direct_host(host)
        if scope["type"] == "http" and scope["path"] == LOGIN_PATH and scope["method"] == "POST":
            return await self._login(scope, receive, send)
        token = self._cookie(headers)
        if not access.allows(force_code=force_code, token=token):
            return await self._deny(scope, send, 401, "code", headers)
        if scope["type"] == "http":
            if scope["path"] == SESSION_PATH:
                return await _respond(send, 204, b"", "text/plain")
            return await self.app(scope, receive, send)

        socket = _RemoteSocket(receive, send, force_code=force_code, token=token)
        access._sockets.add(socket)
        try:
            # 확인과 등록 사이에 다른 스레드가 거뒀을 수 있다 - 등록한 뒤 한 번 더 본다.
            if not access.allows(force_code=force_code, token=token):
                return await socket.close()
            await self.app(scope, socket.receive, socket.send)
        finally:
            access._sockets.discard(socket)

    def _same_site(self, headers, scope, host: str, port: int | None, forwarded: bool) -> bool:
        origin = headers.get(b"origin")
        if origin is not None:
            try:
                parts = urlsplit(origin)
                name, origin_port, scheme = (parts.hostname or "").rstrip("."), parts.port, parts.scheme
            except ValueError:
                return False
            if scheme not in {"http", "https"} or not name:
                return False        # "null"(샌드박스 iframe · file://) · 브라우저 확장
            default = 443 if scheme == "https" else 80
            if name == host and (origin_port or default) == (port or default):
                return True
            # Host 를 안쪽 주소로 바꿔 넘기는 프록시는 원래 이름을 따로 적어 준다. 남의 페이지는 이 헤더를 붙일 수 없다.
            outside = _split_host(headers.get(b"x-forwarded-host", "").split(",")[0])[0]
            return forwarded and name in {outside, self.tunnel_host()}
        # Origin 없이 오는 교차 사이트 읽기(<img> · <script>). 주소창 · 링크로 여는 것(navigate)은 그대로 둔다.
        return not (headers.get(b"sec-fetch-site") == "cross-site"
                    and headers.get(b"sec-fetch-mode") != "navigate")

    def _cookie(self, headers) -> str:
        try:
            morsel = SimpleCookie(headers.get(b"cookie", "")).get(self.cookie_name)
        except CookieError:
            return ""
        return morsel.value if morsel else ""

    async def _login(self, scope, receive, send) -> None:
        body = b""
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return
            body += message.get("body", b"")
            if len(body) > LOGIN_BODY_LIMIT:
                return await _respond_json(send, 413, {"ok": False, "reason": "too_large"})
            if not message.get("more_body"):
                break
        try:
            payload = json.loads(body)
        except ValueError:
            payload = None
        result, token = self.access.try_login(payload.get("code") if isinstance(payload, dict) else "")
        if result != "ok":
            return await _respond_json(send, 429 if result == "busy" else 401, {"ok": False, "reason": result})
        secure = "; Secure" if scope.get("scheme") == "https" else ""
        cookie = (f"{self.cookie_name}={token}; Path=/; Max-Age={COOKIE_MAX_AGE_S}; "
                  f"HttpOnly; SameSite=Lax{secure}")
        await _respond_json(send, 200, {"ok": True}, [(b"set-cookie", cookie.encode())])

    async def _deny(self, scope, send, status: int, reason: str, headers) -> None:
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008, "reason": reason})
        if (reason != "cross_site" and scope["method"] == "GET" and "text/html" in headers.get(b"accept", "")):
            page = _CODE_PAGE if reason == "code" else _OFF_PAGE
            return await _respond(send, status, page.encode("utf-8"), "text/html; charset=utf-8")
        await _respond_json(send, status, {"error": "remote_access_denied", "reason": reason})


async def _respond(send, status: int, body: bytes, media_type: str, extra=()) -> None:
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", media_type.encode()), (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"), (b"x-frame-options", b"DENY"), *extra,
    ]})
    await send({"type": "http.response.body", "body": body})


async def _respond_json(send, status: int, payload: dict[str, Any], extra=()) -> None:
    await _respond(send, status, json.dumps(payload).encode(), "application/json", extra)


def remote_access(context: Any) -> RemoteAccess:
    """이 세션의 관문. 진입점이 먼저 만들어 둔 것이 있으면 그것을 쓴다."""
    access = getattr(context, "remote_access", None)
    if isinstance(access, RemoteAccess):
        return access
    save_path = getattr(context, "_save_path", None)
    access = RemoteAccess(save_path(SETTINGS_FILE) if callable(save_path) else None)
    context.remote_access = access
    return access


def install_remote_access(app: Any, context: Any) -> RemoteAccess:
    """모든 라우트 · 미들웨어를 붙인 **다음에** 부른다 - 나중에 붙인 미들웨어가 바깥(먼저)이다."""
    access = remote_access(context)

    def tunnel_host() -> str:
        try:
            return urlsplit(context.api_config_service.cloudflared.status().get("url") or "").hostname or ""
        except Exception:
            return ""

    params = getattr(context, "remote_params", None) or {}
    app.add_middleware(RemoteAccessMiddleware, access=access, tunnel_host=tunnel_host,
                       port=params.get("web_session_port") or 0)
    return access


_PAGE_HEAD = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>NAIA</title><style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#14141a;color:#e8e8f0;
font:15px/1.6 system-ui,sans-serif}main{width:min(340px,calc(100vw - 40px))}h1{font-size:19px;margin:0 0 6px}
p{margin:0 0 16px;color:#a6a6b8;font-size:14px}input,button{box-sizing:border-box;width:100%;padding:12px;font-size:18px;
border-radius:8px;border:1px solid #3a3a4a}input{background:#1e1e28;color:#fff;text-align:center;letter-spacing:3px;
text-transform:uppercase}button{margin-top:10px;background:#7c96ec;color:#101018;border:0;font-size:15px;font-weight:600}
#m{min-height:22px;margin:10px 0 0;color:#ff8c8c}</style></head><body><main>"""

_OFF_PAGE = _PAGE_HEAD + """<h1>다른 기기에서 접속할 수 없습니다</h1>
<p>NAIA를 실행한 PC의 API 설정에서 '다른 기기에서 접속'을 켜 주세요.</p></main></body></html>"""

_CODE_PAGE = _PAGE_HEAD + """<h1>NAIA 접속 코드</h1><p>NAIA를 실행한 PC의 API 설정에 보이는 코드를 입력해 주세요.</p>
<form id="f"><input id="c" aria-label="접속 코드" autocomplete="off" autocapitalize="characters" spellcheck="false"
maxlength="12" autofocus><button>접속</button></form><p id="m" role="alert"></p></main><script>
const f=document.getElementById('f'),c=document.getElementById('c'),m=document.getElementById('m');
c.oninput=()=>{m.textContent=''};
f.onsubmit=async e=>{e.preventDefault();if(!c.value.trim()){m.textContent='접속 코드를 입력해 주세요.';return}
try{const r=await fetch('/api/remote-access/login',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({code:c.value})});if(r.ok){location.reload();return}
m.textContent=r.status===429?'시도가 너무 많습니다. 1분 뒤 다시 입력해 주세요.':
r.status===403?'다른 기기에서 접속이 꺼져 있습니다.':'코드가 맞지 않습니다.'}
catch(_){m.textContent='NAIA에 연결할 수 없습니다.'}};</script></body></html>"""


__all__ = [
    "RemoteAccess", "RemoteAccessMiddleware", "SETTINGS_FILE", "install_remote_access", "is_loopback_bind", "remote_access",
]
