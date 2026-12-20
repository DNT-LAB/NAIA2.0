#!/usr/bin/env python3
"""다른 기기에서 접속(core/remote_access.py)의 관문 시험. pytest 와 `python tools/test_remote_access.py` 둘 다 된다."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, Request, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.backend.server.remote_access_routes import register_remote_access_routes  # noqa: E402
from core.remote_access import (  # noqa: E402
    LOGIN_FAILURE_LIMIT, RemoteAccess, RemoteAccessMiddleware, install_remote_access,
)
from core.web_shell_config import can_bind_web_shell_port  # noqa: E402


LAN_HOST = "http://192.168.0.5:7243"
LOCAL = "http://127.0.0.1:7243"
PHONE = ("192.168.0.77", 5000)


class FakeTunnel:
    def __init__(self):
        self.url, self.active = "", False

    def status(self):
        return {"url": self.url, "active": self.active}


def build(**settings):
    access = RemoteAccess()
    for key, value in settings.items():
        setattr(access, key, value)
    tunnel = FakeTunnel()
    context = SimpleNamespace(
        remote_access=access, remote_params={"web_session_port": 7243},
        api_config_service=SimpleNamespace(cloudflared=tunnel),
        api_status_payload=lambda host: {"type": "api_status"},
        set_cloudflared_enabled=lambda enabled: setattr(tunnel, "active", enabled),
    )
    app = FastAPI()

    async def run_in_thread(func, *args, **kwargs):
        return func(*args, **kwargs)

    clients = set()
    register_remote_access_routes(app, context, run_in_thread=run_in_thread, clients=clients)

    @app.get("/")
    @app.post("/api/random")
    async def echo(req: Request):
        return {"client": req.client.host, "local": req.scope["naia_local"]}

    @app.websocket("/ws")
    async def ws_echo(ws: WebSocket):
        await ws.accept()
        try:
            while True:
                await ws.send_text(await ws.receive_text())
        except WebSocketDisconnect:
            pass

    install_remote_access(app, context)
    return SimpleNamespace(app=app, access=access, tunnel=tunnel, clients=clients)


def phone(env, base=LAN_HOST):
    return TestClient(env.app, base_url=base, client=PHONE)


def pc(env, base=LOCAL):
    return TestClient(env.app, base_url=base, client=("127.0.0.1", 5000))


def login(client, code):
    return client.post("/api/remote-access/login", json={"code": code})


def ws_opens(client, headers=None, url="/ws"):
    try:
        with client.websocket_connect(url, headers=headers or {}) as ws:
            ws.send_text("x")
            return ws.receive_text() == "x"
    except WebSocketDisconnect:
        return False


def is_dropped(ws):
    """서버가 먼저 끊었나. 안 끊으면 영영 기다리므로 5초만 본다."""
    result = []

    def wait():
        try:
            result.append(ws.receive_text())
        except WebSocketDisconnect:
            result.append(None)

    waiter = threading.Thread(target=wait, daemon=True)
    waiter.start()
    waiter.join(5)
    if waiter.is_alive():
        ws.send_text("stop waiting")
        waiter.join(5)
        return False
    return result == [None]


def test_off_blocks_other_devices_but_not_this_pc():
    env = build()
    assert pc(env).get("/").json() == {"client": "127.0.0.1", "local": True}
    assert ws_opens(pc(env), url="ws://127.0.0.1:7243/ws")
    assert phone(env).get("/").status_code == 403
    assert not ws_opens(phone(env), url="ws://192.168.0.5:7243/ws")
    page = phone(env).get("/", headers={"accept": "text/html"})
    assert page.status_code == 403 and "다른 기기에서 접속" in page.text
    # 꺼져 있으면 맞는 코드도 통하지 않는다
    assert login(phone(env), env.access.code).status_code == 403


def test_code_is_asked_once():
    env = build(enabled=True)
    client = phone(env)
    page = client.get("/", headers={"accept": "text/html"})
    assert page.status_code == 401 and "접속 코드" in page.text and env.access.code not in page.text
    assert client.post("/api/random").status_code == 401
    assert not ws_opens(client, url="ws://192.168.0.5:7243/ws")
    assert login(client, "WRONG234").status_code == 401
    assert login(client, f" {env.access.display_code().lower()} ").status_code == 200
    assert client.get("/").json() == {"client": "192.168.0.77", "local": False}
    assert ws_opens(client, url="ws://192.168.0.5:7243/ws")
    assert client.get("/api/remote-access/session").status_code == 204


def test_code_switch_off_opens_every_way_in_except_unknown_names():
    env = build(enabled=True, require_code=False)
    assert phone(env).get("/").status_code == 200
    for name in ("naia-pc", "naia.local", "pc.tail1234.ts.net"):
        assert phone(env, f"http://{name}:7243").get("/").status_code == 200, name
    # Cloudflared 도 스위치를 따른다(사용자 결정 2026-12-20). 이 PC 로 보는 것은 아니다.
    tunnel = pc(env, "https://abc.trycloudflare.com")
    headers = {"cf-connecting-ip": "8.8.8.8", "origin": "https://abc.trycloudflare.com"}
    assert tunnel.get("/", headers=headers).json() == {"client": "8.8.8.8", "local": False}
    assert ws_opens(tunnel, headers, "wss://abc.trycloudflare.com/ws")
    assert tunnel.get("/api/remote-access", headers=headers).status_code == 403
    env.access.update(require_code=True)
    assert tunnel.get("/", headers=headers).status_code == 401
    env.access.update(require_code=False)
    # 모르는 도메인(DNS rebinding)은 남는다. 그 페이지는 같은 출처라 전달 헤더를 마음대로 붙일 수 있다.
    for forged in ({}, {"x-forwarded-for": "8.8.8.8"}, {"cf-ray": "1", "x-forwarded-host": "abc.trycloudflare.com"},
                   {"origin": "http://evil.example:7243"}):
        assert pc(env, "http://evil.example:7243").get("/", headers=forged).status_code == 401, forged
    assert phone(env, "http://trycloudflare.com.evil.example:7243").get("/").status_code == 401


def test_tunnel_visitor_is_not_this_pc():
    env = build(enabled=True)
    # 터널은 127.0.0.1 에서 들어온다. Host 를 localhost 로 꾸며도 전달 헤더가 남는다.
    for headers in ({"cf-connecting-ip": "203.0.113.9"}, {"x-forwarded-for": "127.0.0.1"}, {"cf-ray": "1"},
                    {"x-forwarded-proto": "https"}, {"via": "1.1 proxy"}):
        assert pc(env).get("/", headers=headers).status_code == 401, headers
    client = pc(env, "https://abc.trycloudflare.com")
    headers = {"cf-connecting-ip": "203.0.113.9"}
    assert client.post("/api/remote-access/login", json={"code": env.access.code}, headers=headers).status_code == 200
    assert client.get("/", headers=headers).json() == {"client": "203.0.113.9", "local": False}
    # 주소를 127.0.0.1 로 꾸며도 앱 안의 '루프백만' 게이트를 지나지 못한다
    assert client.get("/", headers={"cf-connecting-ip": "127.0.0.1"}).json()["client"] == "0.0.0.0"
    assert client.get("/", headers={"cf-connecting-ip": "::1"}).json()["client"] == "0.0.0.0"


def test_dns_rebinding_is_not_this_pc():
    env = build()
    assert pc(env, "http://evil.example:7243").get("/").status_code == 403
    assert not ws_opens(pc(env), url="ws://evil.example:7243/ws")


def test_two_host_headers_are_not_this_pc():
    env = build()
    hosts = [("host", "127.0.0.1:7243"), ("host", "evil.example:7243")]
    assert pc(env).get("/", headers=hosts).status_code == 403


def test_a_socket_is_closed_once():
    async def run():
        access = RemoteAccess()
        access.enabled, access.require_code = True, False
        sent, ended, release = [], asyncio.Event(), asyncio.Event()

        async def closing_app(scope, receive, send):
            await send({"type": "websocket.close", "code": 1000})
            ended.set()
            await release.wait()        # 닫은 뒤 정리하는 중

        async def send(message):
            sent.append(message["code"])

        scope = {"type": "websocket", "path": "/ws", "client": PHONE, "headers": [(b"host", b"192.168.0.5:7243")]}
        task = asyncio.create_task(RemoteAccessMiddleware(closing_app, access)(scope, None, send))
        await asyncio.wait_for(ended.wait(), 5)
        access.update(enabled=False)
        await asyncio.sleep(0.05)
        release.set()
        await asyncio.wait_for(task, 5)
        assert sent == [1000]

    asyncio.run(run())


def test_other_sites_cannot_send_requests():
    env = build(enabled=True, require_code=False)
    for client, url in ((pc(env), "ws://127.0.0.1:7243/ws"), (phone(env), "ws://192.168.0.5:7243/ws")):
        for origin in ("https://evil.example", "null", "chrome-extension://abc", "http://192.168.0.5:9999"):
            assert client.post("/api/random", headers={"origin": origin}).status_code == 403, origin
            assert not ws_opens(client, {"origin": origin}, url), origin
        assert client.get("/", headers={"sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors"}).status_code == 403
        # 링크로 여는 것은 된다
        assert client.get("/", headers={"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate"}).status_code == 200
        # Origin 없는 요청(Agent CLI · ComfyUI 브리지 · curl)은 그대로
        assert client.post("/api/random").status_code == 200
    assert pc(env).post("/api/random", headers={"origin": LOCAL}).status_code == 200
    # 이 PC 의 다른 서버 화면도 남이다. 지금 켜진 터널 주소의 Origin 도 터널로 들어온 것만 통한다.
    env.tunnel.url = "https://abc.trycloudflare.com"
    for origin in ("http://localhost:8188", env.tunnel.url):
        assert pc(env).post("/api/random", headers={"origin": origin}).status_code == 403, origin
    assert phone(env).post("/api/random", headers={"origin": LAN_HOST}).status_code == 200


def test_tunnel_origin_survives_a_rewritten_host():
    env = build(enabled=True)
    env.tunnel.url = "https://abc.trycloudflare.com"
    headers = {"cf-connecting-ip": "203.0.113.9", "origin": env.tunnel.url}
    assert pc(env).post("/api/remote-access/login", json={"code": env.access.code}, headers=headers).status_code == 200


def test_proxy_that_rewrites_the_host_can_log_in():
    env = build(enabled=True)
    headers = {"x-forwarded-host": "pc.example.net", "origin": "https://pc.example.net"}
    body = {"code": env.access.code}
    assert pc(env).post("/api/remote-access/login", json=body, headers=headers).status_code == 200
    headers["origin"] = "https://evil.example"
    assert pc(env).post("/api/remote-access/login", json=body, headers=headers).status_code == 403


def test_devices_are_dropped_before_a_slow_save_and_while_busy():
    async def run():
        access = RemoteAccess()
        access.enabled = True
        sent, entered, release = [], asyncio.Event(), asyncio.Event()

        async def busy_app(scope, receive, send):
            await send({"type": "websocket.accept"})
            entered.set()
            await release.wait()        # 오래 걸리는 명령을 처리하는 중 - receive 로 돌아오지 않는다
            await send({"type": "websocket.send", "text": "late"})

        async def send(message):
            sent.append(message["type"])

        async def receive():
            await asyncio.Event().wait()

        scope = {"type": "websocket", "path": "/ws", "client": PHONE, "headers": [
            (b"host", b"192.168.0.5:7243"), (b"cookie", f"naia_access_0={access.session_token()}".encode())]}
        task = asyncio.create_task(RemoteAccessMiddleware(busy_app, access)(scope, receive, send))
        await asyncio.wait_for(entered.wait(), 5)
        closed_at_save = []
        access._save = lambda: closed_at_save.extend(item.closed for item in access._sockets)
        access.update(enabled=False)
        assert closed_at_save == [True]
        await asyncio.sleep(0.05)
        assert sent == ["websocket.accept", "websocket.close"]
        release.set()
        await asyncio.wait_for(task, 5)
        assert sent == ["websocket.accept", "websocket.close"]

    asyncio.run(run())


def test_another_naia_on_the_same_folder_is_not_undone():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "remote_access.json"
        RemoteAccess(path).update(enabled=True)
        first, second = RemoteAccess(path), RemoteAccess(path)
        first.update(enabled=False, renew_code=True)
        second.update(require_code=False)
        stored = RemoteAccess(path)
        assert (stored.enabled, stored.require_code, stored.code) == (False, False, first.code)
        assert stored.session_token() == first.session_token()


def test_closing_the_notice_keeps_what_another_naia_saved():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "remote_access.json"
        first, second = RemoteAccess(path, existing_user=True), RemoteAccess(path, existing_user=True)
        first.update(enabled=True, require_code=False)
        second.dismiss_notice()
        stored = RemoteAccess(path)
        assert (stored.enabled, stored.require_code, stored.code) == (True, False, first.code)


def test_other_windows_hear_about_every_change():
    env = build(enabled=True)
    heard = []

    class Window:
        client = None

        async def send_text(self, text):
            heard.append(json.loads(text)["type"])

    env.clients.add(Window())
    for body in ({"require_code": False}, {"new_code": True}, {"enabled": False}):
        heard.clear()
        assert pc(env).post("/api/remote-access", json=body).status_code == 200
        assert heard == ["api_status"], body


def test_changes_drop_connected_devices():
    for change in ({"renew_code": True}, {"enabled": False}):
        env = build(enabled=True)
        client = phone(env)
        assert login(client, env.access.code).status_code == 200
        with client.websocket_connect("ws://192.168.0.5:7243/ws") as ws:
            ws.send_text("x")
            assert ws.receive_text() == "x"
            env.access.update(**change)
            assert is_dropped(ws), change
        assert client.get("/").status_code in (401, 403)
        assert not env.access._sockets


def test_turning_the_code_on_drops_only_devices_without_it():
    env = build(enabled=True)
    known, unknown = phone(env), phone(env)
    assert login(known, env.access.code).status_code == 200
    env.access.update(require_code=False)
    with known.websocket_connect("ws://192.168.0.5:7243/ws") as good, \
            unknown.websocket_connect("ws://192.168.0.5:7243/ws") as bad:
        bad.send_text("x")
        assert bad.receive_text() == "x"
        env.access.update(require_code=True)
        assert is_dropped(bad)
        good.send_text("y")
        assert good.receive_text() == "y"


def test_guessing_is_slowed_down():
    access = RemoteAccess()
    assert [access.try_login("bad", now=1.0)[0] for _ in range(LOGIN_FAILURE_LIMIT)] == ["wrong"] * LOGIN_FAILURE_LIMIT
    assert access.try_login(access.code, now=2.0) == ("busy", "")
    assert access.try_login(access.code, now=62.0) == ("ok", access.session_token())
    assert access.try_login("", now=62.0) == ("wrong", "")


def test_only_this_pc_reads_or_changes_the_settings():
    env = build(enabled=True, require_code=False)
    for response in (phone(env).get("/api/remote-access"),
                     phone(env).post("/api/remote-access", json={"require_code": False, "new_code": True})):
        assert response.status_code == 403 and env.access.code[:4] not in response.text
    before = env.access.code
    state = pc(env).post("/api/remote-access", json={"new_code": True}).json()
    assert state["code"] == env.access.display_code() and env.access.code != before
    assert pc(env).post("/api/remote-access", json={"enabled": "false"}).status_code == 400
    assert env.access.enabled is True
    env.access.bind_host = "127.0.0.1"
    assert pc(env).get("/api/remote-access").json()["restart_required"] is True
    env.access.bind_host = "0.0.0.0"
    assert pc(env).get("/api/remote-access").json()["restart_required"] is False
    env.tunnel.active = True
    state = pc(env).post("/api/remote-access", json={"enabled": False}).json()
    assert (state["enabled"], state["urls"], env.tunnel.active) == (False, [], False)


def test_settings_survive_a_restart_and_broken_files_stay_closed():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "remote_access.json"
        access = RemoteAccess(path, existing_user=True)
        assert (access.enabled, access.require_code, access.notice) == (False, True, True)
        assert access.wanted_bind_host() == "127.0.0.1" and not path.exists()
        access.update(enabled=True)
        again = RemoteAccess(path, existing_user=True)
        assert (again.enabled, again.notice, again.code) == (True, False, access.code)
        assert again.session_token() == access.session_token() and again.wanted_bind_host() == "0.0.0.0"
        for broken in ({"enabled": True}, {"enabled": True, "code": access.code, "secret": ""}, {"enabled": "true"}):
            path.write_text(json.dumps(broken), encoding="utf-8")
            assert RemoteAccess(path).enabled is False, broken
        fresh = Path(folder) / "fresh.json"
        assert RemoteAccess(fresh, existing_user=False).notice is False and fresh.exists()


def test_port_taken_on_either_address_counts_as_taken():
    for holder in ("0.0.0.0", "127.0.0.1"):
        with socket.socket() as taken:
            taken.bind((holder, 0))
            taken.listen()
            for wanted in ("127.0.0.1", "0.0.0.0"):
                assert can_bind_web_shell_port(wanted, taken.getsockname()[1]) is False, (holder, wanted)
    try:        # IPv6 루프백이 없는 기계(일부 CI 컨테이너)에서는 잴 수 없다
        with socket.socket(socket.AF_INET6) as free:
            free.bind(("::1", 0))
            port = free.getsockname()[1]
    except OSError:
        return
    assert can_bind_web_shell_port("::1", port) is True


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok {name}")
