"""PyQt-free API setup and Cloudflared services for Remote Web."""

from __future__ import annotations

import ipaddress
import json
import socket
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from core import api_verification
from core.web_shell_config import DEFAULT_WEB_SHELL_PORT


VERIFY_TIMESTAMP_FILE = Path("NAIA_api_timestamps.json")

# LAN IP 열거 캐시 (TTL 초). status_payload는 api_status 이벤트마다 불리므로
# getaddrinfo를 매번 때리지 않는다. NIC 변경은 TTL 후 자연 반영.
_LAN_IP_CACHE_TTL_SECONDS = 60.0
_lan_ip_cache: tuple[float, list[str]] = (0.0, [])


def _is_displayable_private_ip(text: str) -> bool:
    """같은 공유기(사설망) 안에서 접속 가능한 IPv4만 노출한다."""
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    return ip.version == 4 and ip.is_private and not ip.is_loopback and not ip.is_link_local


def private_lan_ips(*, max_count: int = 3) -> list[str]:
    """이 호스트의 사설 IPv4 목록 (기본 라우트 우선, 최대 max_count개).

    UDP connect 트릭은 패킷을 보내지 않고 기본 경로의 소스 IP만 알아낸다 —
    멀티 NIC(가상 어댑터 포함)에서 실제 와이파이/이더넷 IP가 첫 번째로 온다.
    """
    global _lan_ip_cache
    now = time.monotonic()
    cached_at, cached = _lan_ip_cache
    if cached and now - cached_at < _LAN_IP_CACHE_TTL_SECONDS:
        return list(cached[:max_count])
    ips: list[str] = []
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            primary = probe.getsockname()[0]
        finally:
            probe.close()
        if _is_displayable_private_ip(primary):
            ips.append(primary)
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidate = str(info[4][0])
            if _is_displayable_private_ip(candidate) and candidate not in ips:
                ips.append(candidate)
    except OSError:
        pass
    _lan_ip_cache = (now, list(ips))
    return ips[:max_count]


@dataclass
class CloudflaredStatus:
    active: bool = False
    url: str = ""
    status_text: str = ""

    def to_payload(self) -> dict[str, Any]:
        return {
            "active": bool(self.active),
            "url": self.url or "",
            "status_text": self.url or self.status_text or "",
        }


class CloudflaredService:
    """PyQt-free Cloudflared quick-tunnel controller."""

    def __init__(
        self,
        *,
        port: int = DEFAULT_WEB_SHELL_PORT,
        bin_dir: Path | str | None = None,
        start_tunnel: Callable[..., Any] | None = None,
        stop_tunnel: Callable[[int], Any] | None = None,
    ):
        self.port = int(port or DEFAULT_WEB_SHELL_PORT)
        self.bin_dir = Path(bin_dir) if bin_dir is not None else None
        self._start_tunnel = start_tunnel
        self._stop_tunnel = stop_tunnel
        self._status = CloudflaredStatus()

    def status(self) -> dict[str, Any]:
        return self._status.to_payload()

    def set_status(self, *, active: bool, url: str = "", status_text: str = "") -> dict[str, Any]:
        self._status = CloudflaredStatus(
            active=bool(active),
            url=url or "",
            status_text=status_text or "",
        )
        return self.status()

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        if enabled:
            return self.start()
        return self.stop()

    def start(self) -> dict[str, Any]:
        if self._status.active and self._status.url:
            return {"success": True, **self.status()}

        self.set_status(active=True, status_text="Cloudflared 연결 중...")
        try:
            start_tunnel = self._start_tunnel
            if start_tunnel is None:
                from utils.cloudflared import start_tunnel as start_tunnel
                info = start_tunnel(self.port, on_progress=self._on_progress, bin_dir=self.bin_dir)
            else:
                info = start_tunnel(self.port, on_progress=self._on_progress)
            tunnel_url = str(getattr(info, "tunnel_url", "") or "")
            self.set_status(active=True, url=tunnel_url, status_text=tunnel_url)
            return {"success": True, **self.status()}
        except Exception as exc:
            message = f"Cloudflared 실패: {exc}"
            self.set_status(active=False, url="", status_text=message)
            return {"success": False, "error": str(exc), **self.status()}

    def stop(self) -> dict[str, Any]:
        try:
            stop_tunnel = self._stop_tunnel
            if stop_tunnel is None:
                from utils.cloudflared import stop_tunnel as stop_tunnel
            stop_tunnel(self.port)
        except Exception:
            pass
        self.set_status(active=False, url="", status_text="")
        return {"success": True, **self.status()}

    def _on_progress(self, message: str) -> None:
        self.set_status(active=True, url=self._status.url, status_text=str(message or ""))


class ApiConfigService:
    """Server-owned API setup state and commands without desktop widgets."""

    def __init__(
        self,
        token_manager,
        *,
        timestamp_path: Path | str = VERIFY_TIMESTAMP_FILE,
        cloudflared: CloudflaredService | None = None,
        verify_nai_token: Callable[[str], api_verification.VerifyResult] = api_verification.verify_nai_token,
        verify_webui_url: Callable[[str], api_verification.VerifyResult] = api_verification.verify_webui_url,
        verify_comfyui_url: Callable[[str], api_verification.VerifyResult] = api_verification.verify_comfyui_url,
        bind_host: str = "0.0.0.0",
        lan_ip_provider: Callable[[], list[str]] = private_lan_ips,
        managed_ready: Callable[[], bool] | None = None,
    ):
        self.token_manager = token_manager
        self.timestamp_path = Path(timestamp_path)
        self.cloudflared = cloudflared or CloudflaredService()
        self._verify_nai_token = verify_nai_token
        self._verify_webui_url = verify_webui_url
        self._verify_comfyui_url = verify_comfyui_url
        # 서버 바인드 호스트 — 루프백 바인드(127.0.0.1 등)면 LAN 링크를 숨긴다.
        self.bind_host = str(bind_host or "0.0.0.0").strip()
        self._lan_ip_provider = lan_ip_provider
        self._managed_ready = managed_ready or (lambda: False)

    def lan_access_urls(self) -> list[str]:
        """같은 네트워크(Wi-Fi/유선)에서 접속 가능한 Remote Web 주소 목록.

        바인드가 루프백이면 외부에서 접속 불가하므로 빈 목록. Cloudflared와
        달리 서버 상태를 바꾸지 않는 표시 전용 정보다.
        """
        if self._is_loopback_host(self.bind_host):
            return []
        try:
            ips = list(self._lan_ip_provider() or [])
        except Exception:
            return []
        port = int(self.cloudflared.port or DEFAULT_WEB_SHELL_PORT)
        return [f"http://{ip}:{port}/" for ip in ips]

    def timestamps(self) -> dict[str, str]:
        try:
            if self.timestamp_path.exists():
                with self.timestamp_path.open("r", encoding="utf-8") as handle:
                    loaded = json.load(handle) or {}
                return loaded if isinstance(loaded, dict) else {}
        except Exception:
            pass
        return {}

    def save_timestamp(self, key: str) -> None:
        data = self.timestamps()
        data[f"{key}_last_verified"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            self.timestamp_path.parent.mkdir(parents=True, exist_ok=True)
            with self.timestamp_path.open("w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def setup_required(self) -> bool:
        if self._managed_ready():
            return False
        return not any((
            (self.token_manager.get_token("nai_token") or "").strip(),
            (self.token_manager.get_token("webui_url") or "").strip(),
            (self.token_manager.get_token("comfyui_url") or "").strip(),
        ))

    def status_payload(
        self,
        *,
        active_mode: str = "NAI",
        autocomplete: dict[str, Any] | None = None,
        client_host: str | None = None,
    ) -> dict[str, Any]:
        timestamps = self.timestamps()
        nai_token = (self.token_manager.get_token("nai_token") or "").strip()
        setup_required = self.setup_required()
        payload = {
            "type": "api_status",
            "nai_configured": bool(nai_token),
            "nai_token_preview": nai_token[:7] if len(nai_token) >= 7 else nai_token,
            "webui_url": self.token_manager.get_token("webui_url") or "",
            "comfyui_url": self.token_manager.get_token("comfyui_url") or "",
            "comfyui_engine": self.token_manager.get_token("comfyui_engine") or "external",
            "anima_ready": self._managed_ready(),
            "comfyui_default_model": self.token_manager.get_token("comfyui_default_model") or "",
            "comfyui_sampling_mode": self.token_manager.get_token("comfyui_sampling_mode") or "",
            "active_mode": active_mode or "",
            "setup_required": setup_required,
            "last_verified": {
                "nai": timestamps.get("nai_token_last_verified", ""),
                "webui": timestamps.get("webui_url_last_verified", ""),
                "comfyui": timestamps.get("comfyui_url_last_verified", ""),
            },
            "autocomplete": autocomplete or {},
        }
        cloudflared = self.cloudflared.status()
        payload["cloudflared_active"] = cloudflared["active"]
        payload["cloudflared_url"] = cloudflared["url"]
        payload["cloudflared_status_text"] = cloudflared["status_text"]
        # 같은 네트워크(LAN) 접속 링크 — 표시 전용. Cloudflared(공개 터널)보다
        # 노출 범위가 좁고, 민감 라우트는 어차피 루프백 게이트가 막는다.
        payload["lan_urls"] = self.lan_access_urls()
        if client_host is not None:
            allowed, reason = self.setup_gate(client_host)
            payload["setup_allowed"] = allowed
            payload["setup_block_reason"] = reason
            payload["setup_required"] = setup_required and allowed
            cf_allowed, cf_reason = self.cloudflared_gate(client_host)
            payload["cloudflared_control_allowed"] = cf_allowed
            payload["cloudflared_control_block_reason"] = cf_reason
        return payload

    def setup_gate(self, client_host: str) -> tuple[bool, str]:
        if not self._is_loopback_host(client_host):
            return False, "초기 설정은 로컬(127.0.0.1) 접속에서만 가능합니다."
        if self.cloudflared.status().get("active"):
            return False, "Cloudflared 터널 활성 중 — 초기 설정이 차단됩니다."
        return True, ""

    def cloudflared_gate(self, client_host: str) -> tuple[bool, str]:
        if not self._is_loopback_host(client_host):
            return False, "Cloudflared 제어는 로컬(127.0.0.1) 접속에서만 가능합니다."
        return True, ""

    def account_gate(self, client_host: str) -> tuple[bool, str]:
        """다중 계정(Multi Token)의 **켬/끔·정책** 변경 게이트.

        `setup_gate` 와 달리 터널이 떠 있어도 통과시킨다 - 이건 자격 증명이 아니라
        생성 설정이고, LAN 링크를 켠 채로도 바꿀 수 있어야 한다. 토큰을 넣거나
        계정을 더하고 지우는 쪽은 그대로 `setup_gate` 를 쓴다.
        """
        if not self._is_loopback_host(client_host):
            return False, "계정 설정 변경은 로컬(127.0.0.1) 접속에서만 가능합니다."
        return True, ""

    def probe(self) -> dict[str, bool | None]:
        checks = (
            ("NAI", "nai_token", self._verify_nai_token),
            ("WEBUI", "webui_url", self._verify_webui_url),
            ("COMFYUI", "comfyui_url", self._verify_comfyui_url),
        )
        results: dict[str, bool | None] = {}
        for mode, token_key, verifier in checks:
            from core.anima_engine import integration
            if mode == "COMFYUI" and integration.managed_selected(self.token_manager):
                results[mode] = bool(self._managed_ready())
                continue
            value = (self.token_manager.get_token(token_key) or "").strip()
            if not value:
                results[mode] = None
                continue
            try:
                results[mode] = bool(verifier(value).success)
            except Exception:
                results[mode] = False
        return results

    def verify(self, mode: str, value: str) -> dict[str, Any]:
        normalized_mode = str(mode or "").strip().upper()
        raw_value = str(value or "").strip()
        if normalized_mode == "NAI":
            result = self._verify_nai_token(raw_value)
            token_key = "nai_token"
            save_value = result.value or raw_value
        elif normalized_mode == "WEBUI":
            result = self._verify_webui_url(raw_value)
            token_key = "webui_url"
            protocol = (result.extra or {}).get("protocol", "http")
            save_value = f"{protocol}://{result.value}" if result.value else raw_value
        elif normalized_mode == "COMFYUI":
            result = self._verify_comfyui_url(raw_value)
            token_key = "comfyui_url"
            protocol = (result.extra or {}).get("protocol", "http")
            save_value = f"{protocol}://{result.value}" if result.value else raw_value
        else:
            return {
                "type": "verify_result",
                "mode": normalized_mode,
                "success": False,
                "message": "알 수 없는 API 모드입니다.",
                "message_type": "error",
                "extra": {},
            }

        if result.success:
            self.token_manager.save_token(token_key, save_value)
            self.save_timestamp(token_key)

        return {
            "type": "verify_result",
            "mode": normalized_mode,
            "success": bool(result.success),
            "message": result.message,
            "message_type": result.message_type,
            "extra": result.extra,
        }

    def clear(self, mode: str) -> dict[str, Any]:
        normalized_mode = str(mode or "").strip().upper()
        key_map = {
            "NAI": ("nai_token",),
            "WEBUI": ("webui_url",),
            # 엔진 선택(comfyui_engine)은 지우지 않는다 - 외부 서버의 연결 정보가 아니다. 함께 지웠을 때는 외부 COMFYUI 를
            # 해제하면 ANIMA 선택까지 풀려, ANIMA 만 쓰는 PC 에 NO API 모드만 남았다(제보 2026-12-30).
            "COMFYUI": ("comfyui_url", "comfyui_default_model", "comfyui_sampling_mode"),
        }
        keys = key_map.get(normalized_mode)
        if not keys:
            return {
                "type": "clear_api_result",
                "mode": normalized_mode,
                "success": False,
                "message": "알 수 없는 API 모드입니다.",
                "message_type": "error",
            }

        failed = [key for key in keys if not self.token_manager.delete_token(key)]
        if failed:
            return {
                "type": "clear_api_result",
                "mode": normalized_mode,
                "success": False,
                "message": "연결 해제 실패: 저장된 설정을 삭제하지 못했습니다 "
                f"({', '.join(failed)}).",
                "message_type": "error",
            }
        return {
            "type": "clear_api_result",
            "mode": normalized_mode,
            "success": True,
            "message": "연결 해제됨",
            "message_type": "info",
        }

    @staticmethod
    def _is_loopback_host(host: str) -> bool:
        clean_host = str(host or "").strip()
        if clean_host in {"127.0.0.1", "::1", "localhost"}:
            return True
        try:
            import ipaddress

            return ipaddress.ip_address(clean_host).is_loopback
        except Exception:
            return False


__all__ = [
    "ApiConfigService",
    "CloudflaredService",
    "CloudflaredStatus",
    "VERIFY_TIMESTAMP_FILE",
]
