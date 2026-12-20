"""Headless Remote Web entrypoint.

This launcher starts a PyQt-free FastAPI/core-service runtime for the Remote
Web shell. Random prompt generation, request normalization, and headless result
delivery are handled by core services without starting the PyQt desktop app.
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path


def _force_utf8_console() -> None:
    """Force UTF-8 stdout/stderr so emoji log/print calls never crash on a
    non-UTF-8 Windows console (e.g. Korean cp949). Covers the .bat, Electron and
    direct ``python NAIA_web_headless.py`` launch paths; a no-op when already
    UTF-8. Must run before any module-import-time prints."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


_force_utf8_console()

import uvicorn

from app.backend.server import WebSessionContext, create_headless_app
from core.remote_access import SETTINGS_FILE, RemoteAccess
from core.runtime_paths import resolve_runtime_paths
from core.web_shell_config import (
    DEFAULT_WEB_SHELL_HOST,
    DEFAULT_WEB_SHELL_PORT,
    build_web_shell_url,
    can_bind_web_shell_port,
    normalize_web_shell_port,
    select_web_shell_port,
)


def _env_flag(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _wait_for_web_server(port: int, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + max(0.1, timeout)
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((DEFAULT_WEB_SHELL_HOST, port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def _open_browser_when_ready(port: int) -> None:
    url = build_web_shell_url(DEFAULT_WEB_SHELL_HOST, port, embedded=False)

    def worker() -> None:
        ready = _wait_for_web_server(port)
        if ready:
            print(f"Opening NAIA Web UI: {url}", flush=True)
        else:
            print(f"NAIA Web UI readiness timed out; opening anyway: {url}", flush=True)
        try:
            opened = webbrowser.open(url, new=2)
        except Exception as exc:
            print(f"NAIA Web UI browser open failed: {exc}", flush=True)
            return
        if not opened:
            print(f"NAIA Web UI browser open was not accepted by the system: {url}", flush=True)

    threading.Thread(target=worker, daemon=True, name="naia-web-browser-open").start()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Start the NAIA headless Remote Web server.")
    parser.add_argument(
        "--host",
        default=None,
        help="Bind address. Default: 127.0.0.1, or 0.0.0.0 when access from other devices is on.",
    )
    parser.add_argument(
        "--remote-access",
        choices=("on", "off"),
        help="Turn access from other devices on or off, save it, and print the access code when on.",
    )
    parser.add_argument("--port", default=str(DEFAULT_WEB_SHELL_PORT))
    parser.add_argument(
        "--auto-port",
        action="store_true",
        help="If the requested port is busy, bind the next available port.",
    )
    parser.add_argument("--log-level", default="warning")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not open the Web UI in the system browser after the server starts.",
    )
    return parser.parse_args()


def _load_remote_access() -> RemoteAccess:
    """수신 주소를 정하려면 세션을 만들기 전에 스위치를 읽어야 한다."""
    root = Path(__file__).resolve().parent
    save_dir = resolve_runtime_paths(root, portable=False).save_dir
    settings = "app_settings.json"
    existing_user = any(path.exists() for path in (save_dir / settings, root / "save" / settings, root / settings))
    return RemoteAccess(save_dir / SETTINGS_FILE, existing_user=existing_user)


def main() -> int:
    args = parse_args()
    access = _load_remote_access()
    if args.remote_access:
        access.update(enabled=args.remote_access == "on")
        if access.enabled:
            print(f"NAIA access code: {access.display_code()}", flush=True)
    args.host = args.host or access.wanted_bind_host()
    access.bind_host = args.host
    requested_port = normalize_web_shell_port(args.port)
    port = select_web_shell_port(args.host, requested_port, auto_port=args.auto_port)
    if os.name == "nt" and not args.auto_port and not can_bind_web_shell_port(args.host, port):
        # Windows 는 겹쳐 앉는 것을 막아 주지 않는다 - 조용히 다른 NAIA 의 포트를 가로채지 않게 여기서 멈춘다.
        print(f"NAIA Headless Web: port {port} is already in use.", flush=True)
        return 1
    if port != requested_port:
        print(
            f"NAIA Headless Web: port {requested_port} is busy; using {port}.",
            flush=True,
        )
    context = WebSessionContext(remote_params={
        "web_session_port": port,
        # LAN 접속 링크 노출 판단용 — 0.0.0.0(기본)일 때만 같은 네트워크 주소를 안내한다.
        "web_session_bind_host": str(args.host or ""),
    })
    context.remote_access = access
    app = create_headless_app(context)
    print(f"NAIA Headless Web backend: http://127.0.0.1:{port} (bind {args.host})", flush=True)
    if not args.no_browser and _env_flag("NAIA_HEADLESS_OPEN_BROWSER", default=True):
        _open_browser_when_ready(port)
    uvicorn.run(app, host=args.host, port=port, log_level=args.log_level)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
