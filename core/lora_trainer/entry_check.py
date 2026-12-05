"""ComfyUI 주소 하나를 받아 LoRA 학습 최소 요구사항을 줄마다 판정한다(읽기만 - GET 세 종류).

    /system_stats              연결 · Python · torch · GPU · VRAM   (손대지 않은 ComfyUI 도 답한다)
    /object_info/<Loader>      학습에 쓰는 모델 세 개가 보이는가
    /naia/lora-train/health    NAIA 학습 노드 · sd-scripts · 학습 패키지 · 디스크

판정 = pass / warn / fail / skip. 앞 줄이 막혀 확인할 수 없는 줄은 skip.
준비됨(ready) = fail 0 · skip 0 (warn 은 허용 - 순간값 · 미검증 판).

⚠️ 주소는 화면이 준 값이다. 평가만 하고 저장된 comfyui_url · 모드는 건드리지 않는다.
"""
from __future__ import annotations

import json
import math
import re
import time
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import requests
import urllib3.exceptions

from core.headless_api_option_service import extract_combo_options
from core.lora_trainer import contract

_SCHEME_ONLY = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:(?!\d)")


STATS_TIMEOUT = 5
OBJECT_TIMEOUT = 10
HEALTH_TIMEOUT = 5
MAX_BODY_BYTES = 4 * 1024 * 1024      # 모델 수백 개인 /object_info/UNETLoader 도 수백 KB
_CHUNK = 64 * 1024


class _TooBig(Exception):
    pass


class _Deadline(Exception):
    pass


class _NoRedirectSession(requests.Session):
    """3xx 를 리디렉션으로 보지 않는 세션. ⚠️ allow_redirects=False 여도 requests 는 '다음 요청' 을 준비하려고
    resolve_redirects 에서 3xx 본문을 끝까지 읽는다(실측: 6MB 302 본문이 get() 안에서 다 읽혔다 - Codex 3차).
    리디렉션 대상을 None 으로 답하면 그 읽기가 일어나지 않는다."""

    def get_redirect_target(self, resp):
        return None


def _session_get(url, **kwargs):
    """요청마다 세션 하나 - 응답을 닫을 때 같이 닫는다(_Probe.json 의 finally)."""
    session = _NoRedirectSession()
    try:
        res = session.get(url, **kwargs)
    except BaseException:
        session.close()
        raise
    res._naia_session = session
    return res


def _chunks(res):
    """도착한 만큼씩 꺼낸다. ⚠️ iter_content(64KB) 는 64KB 가 모일 때까지 막혀 그 사이 기한을 못 잰다 -
    조금씩 흘리는 서버가 기한의 몇 배를 붙잡았다(실측 0.2초 기한에 0.98초). urllib3 2.x 의 read1 은 받은 만큼만
    돌려준다 - 기한을 넘는 폭은 조각 사이 read timeout(= timeout) 하나로 묶인다."""
    raw = getattr(res, "raw", None)
    read1 = getattr(raw, "read1", None)
    if callable(read1):
        while True:
            chunk = read1(_CHUNK, decode_content=True)
            if not chunk:
                return
            yield chunk
    else:   # 시험의 가짜 응답 · 옛 urllib3
        for chunk in res.iter_content(_CHUNK):
            if chunk:
                yield chunk


class _Probe:
    """요청 하나 = 본문까지 다 받는 데 timeout 초 · MAX_BODY_BYTES 까지.

    requests 의 timeout 은 '조각 사이' 기한이라, 조금씩 끝없이 흘리는 서버는 작업 스레드를 영영 붙잡는다 -
    본문을 조각으로 받으며 전체 기한과 크기를 직접 잰다.
    """

    def __init__(self, get: Callable, clock: Callable[[], float]):
        self.get, self.clock = get, clock

    def json(self, url: str, timeout: float) -> tuple[Optional[Any], str]:
        """(payload, 실패 사유). 200 + JSON 일 때만 payload."""
        deadline = self.clock() + timeout
        try:
            # 리디렉션은 따라가지 않는다 - requests 가 중간 응답의 본문을 상한 없이 읽어 버린다(Codex 재리뷰)
            res = self.get(url, timeout=timeout, stream=True, allow_redirects=False)
        except requests.exceptions.Timeout:
            return None, "시간 초과"
        except requests.exceptions.RequestException:
            return None, "연결 실패"
        except Exception as exc:  # pragma: no cover - 알 수 없는 전송 오류도 줄 하나로
            return None, type(exc).__name__
        try:
            if res.status_code != 200:
                return None, f"HTTP {res.status_code}"
            body = bytearray()
            for chunk in _chunks(res):
                body.extend(chunk)
                if len(body) > MAX_BODY_BYTES:
                    raise _TooBig()
                if self.clock() > deadline:
                    raise _Deadline()
            return json.loads(bytes(body).decode("utf-8")), ""
        except _TooBig:
            return None, "응답이 너무 큼"
        except (_Deadline, requests.exceptions.Timeout, urllib3.exceptions.TimeoutError):
            return None, "시간 초과"
        # read1 은 urllib3 를 직접 부르므로 requests 의 예외로 감싸지지 않는다(본문 중간에 끊김 = ProtocolError 등)
        except (requests.exceptions.RequestException, urllib3.exceptions.HTTPError, OSError):
            return None, "연결 실패"
        except (ValueError, UnicodeDecodeError, RecursionError):
            return None, "JSON 아님"
        finally:
            close = getattr(res, "close", None)
            if close:
                close()
            session = getattr(res, "_naia_session", None)
            if session is not None:
                session.close()


def normalize_url(raw: str) -> tuple[Optional[list[str]], str]:
    """시도할 base URL 목록 · 실패 사유. 이름만 준 주소는 http → https 순서."""
    text = str(raw or "").strip()
    if not text:
        return None, "주소가 비어 있습니다"
    if "://" in text:
        scheme = text.split("://", 1)[0].lower()
        if scheme not in ("http", "https"):
            return None, "http(s) 주소만 됩니다"
        candidates = [scheme]
        rest = text.split("://", 1)[1]
    else:
        if _SCHEME_ONLY.match(text):
            return None, "http(s) 주소만 됩니다"
        candidates = ["http", "https"]
        rest = text
    try:
        parts = urlsplit("http://" + rest)
        parts.port                                  # 범위 밖 · 숫자 아닌 포트는 여기서 ValueError
        ok = bool(parts.netloc) and "@" not in parts.netloc and bool(parts.hostname)
    except ValueError:                              # 닫히지 않은 [::1 · [x] 같은 IPv6 자리
        ok = False
    if not ok:
        return None, "주소 형식이 아닙니다"
    path = parts.path.rstrip("/")
    return [f"{scheme}://{parts.netloc}{path}" for scheme in candidates], ""


_MAX_BYTES_SANE = 1024 ** 5          # 1PB - 이보다 큰 VRAM · 디스크 값은 깨진 응답


def _gib(value) -> Optional[float]:
    """바이트 → GiB. 음수 · 무한 · NaN · 터무니없이 큰 값 · 숫자 아닌 값은 None(= 모름)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value < 0 or value > _MAX_BYTES_SANE:
        return None
    return value / contract.GIB


def _version(text, pattern=r"^\s*(\d+)\.(\d+)") -> Optional[tuple[int, int]]:
    match = re.match(pattern, str(text or ""))
    return (int(match.group(1)), int(match.group(2))) if match else None


def _gpu_name(raw: str) -> str:
    name = str(raw or "")
    name = re.sub(r"^cuda:\d+\s*", "", name)
    return name.split(" : ", 1)[0].strip() or "CUDA GPU"


def _basename(name) -> str:
    return str(name or "").replace("\\", "/").rsplit("/", 1)[-1].lower()


class _Rows:
    def __init__(self):
        self.table = {row["id"]: row for row in contract.REQUIREMENTS}
        self.out: dict[str, dict] = {}

    def set(self, row_id: str, status: str, value: str = "", hint: Optional[str] = None):
        spec = self.table[row_id]
        if hint is None:
            hint = spec["hint"].get(status, "") if status in ("fail", "warn") else ""
        self.out[row_id] = {"id": row_id, "group": spec["group"], "label": spec["label"], "need": spec["need"],
                            "status": status, "value": value, "hint": hint}

    def skip_rest(self):
        for row_id in self.table:
            if row_id not in self.out:
                self.set(row_id, "skip")

    def result(self, url: str) -> dict:
        self.skip_rest()
        rows = [self.out[row["id"]] for row in contract.REQUIREMENTS]
        summary = {k: sum(1 for r in rows if r["status"] == k) for k in ("pass", "warn", "fail", "skip")}
        overall = "ready" if summary["fail"] == 0 and summary["skip"] == 0 else "blocked"
        return {"ok": True, "url": url, "overall": overall, "summary": summary, "rows": rows,
                "contract": contract.contract_summary()}


def evaluate(url: str, *, get: Optional[Callable] = None, clock: Callable[[], float] = time.monotonic) -> dict:
    probe = _Probe(get if get is not None else _session_get, clock)
    rows = _Rows()

    bases, reason = normalize_url(url)
    if not bases:
        rows.set("comfyui", "fail", reason)
        return rows.result(str(url or "").strip())

    stats, base, why = None, bases[0], ""
    for candidate in bases:
        payload, why = probe.json(candidate + "/system_stats", timeout=STATS_TIMEOUT)
        if isinstance(payload, dict) and isinstance(payload.get("system"), dict):
            stats, base = payload, candidate
            break
        if payload is not None:
            why = "ComfyUI 응답이 아님"
    if stats is None:
        rows.set("comfyui", "fail", why)
        return rows.result(bases[0])

    _grade_stats(rows, stats)
    _grade_models(rows, probe, base)
    _grade_node(rows, probe, base)
    return rows.result(base)


def _grade_stats(rows: _Rows, stats: dict):
    system = stats["system"]
    os_name = {"nt": "Windows", "win32": "Windows", "posix": "Linux", "linux": "Linux",
               "darwin": "macOS"}.get(str(system.get("os", "")).lower(), str(system.get("os", "") or "?"))
    flavor = " · 포터블" if system.get("embedded_python") is True else ""
    rows.set("comfyui", "pass", f"ComfyUI {system.get('comfyui_version') or '?'} · {os_name}{flavor}")

    devices = stats.get("devices") if isinstance(stats.get("devices"), list) else []
    cuda = [d for d in devices if isinstance(d, dict) and d.get("type") == "cuda"]
    if not cuda:
        kinds = sorted({str(d.get("type")) for d in devices if isinstance(d, dict)}) or ["장치 없음"]
        rows.set("gpu", "fail", " · ".join(kinds))
    else:
        best = max(cuda, key=lambda d: _gib(d.get("vram_total")) or 0)
        rows.set("gpu", "pass", _gpu_name(best.get("name")))
        total, free = _gib(best.get("vram_total")), _gib(best.get("vram_free"))
        if total is None:
            rows.set("vram", "fail", "모름")
        else:
            value = f"{total:.1f}GB" + (f" · 여유 {free:.1f}GB" if free is not None else "")
            if total < contract.VRAM_TOTAL_MIN_GB - 0.5:      # 12GB 카드는 11.6GiB 쯤으로 보인다
                rows.set("vram", "fail", value)
            elif free is not None and free < contract.VRAM_FREE_WARN_GB:
                rows.set("vram", "warn", value)
            else:
                rows.set("vram", "pass", value)

    py_text = str(system.get("python_version") or "")
    py = _version(py_text)
    shown = re.match(r"^\s*(\d+(?:\.\d+)*)", py_text)
    py_value = shown.group(1) if shown else "모름"
    rows.set("python", "pass" if py and py >= contract.PYTHON_MIN else "fail", py_value)

    torch_text = str(system.get("pytorch_version") or "")
    torch = _version(torch_text)
    local = torch_text.split("+", 1)[1].lower() if "+" in torch_text else ""
    if torch is None or local.startswith(("cpu", "rocm")) or not cuda:
        rows.set("torch", "fail", torch_text or "모름")
    elif torch < contract.TORCH_MIN:
        rows.set("torch", "fail", torch_text)
    elif torch in contract.TORCH_VERIFIED:
        rows.set("torch", "pass", torch_text)
    else:
        rows.set("torch", "warn", torch_text + " (미검증)")


def _grade_models(rows: _Rows, probe: _Probe, base: str):
    cache: dict[str, Any] = {}
    for row_id, spec in contract.MODELS.items():
        loader = spec["loader"]
        if loader not in cache:
            cache[loader] = probe.json(f"{base}/object_info/{loader}", timeout=OBJECT_TIMEOUT)
        payload, why = cache[loader]
        try:
            options = extract_combo_options(payload[loader]["input"]["required"][spec["field"]])
        except (KeyError, TypeError):
            rows.set(row_id, "fail", f"{loader} 노드 없음" if not why else f"{loader} {why}")
            continue
        want = spec["filename"].lower()
        hit = next((name for name in options if _basename(name) == want), None)
        rows.set(row_id, "pass", str(hit)) if hit else rows.set(row_id, "fail", "목록에 없음")


def _grade_node(rows: _Rows, probe: _Probe, base: str):
    health, why = probe.json(base + contract.HEALTH_PATH, timeout=HEALTH_TIMEOUT)
    if not isinstance(health, dict) or health.get("contract") != contract.NODE_CONTRACT:
        if why == "HTTP 404":
            value = "설치 안 됨"
        elif why in ("연결 실패", "시간 초과") or why.startswith("HTTP"):
            value = why
        else:
            value = "노드 응답이 아님"         # HTML · 로그인 쪽 · 남의 JSON
        rows.set("node", "fail", value)
        return
    version = health.get("contract_version")
    if isinstance(version, bool) or not isinstance(version, int) or version != contract.NODE_CONTRACT_VERSION:
        rows.set("node", "fail", f"계약 v{version} (NAIA 는 v{contract.NODE_CONTRACT_VERSION})",
                 hint="노드 판이 NAIA 와 다릅니다. 이 NAIA 가 주는 naia_lora_trainer 폴더로 바꾸세요.")
        return
    rows.set("node", "pass", f"v{health.get('node_version') or '?'}")

    sd = health.get("sd_scripts") if isinstance(health.get("sd_scripts"), dict) else {}
    commit = sd.get("commit")
    if sd.get("present") is not True:
        rows.set("sd_scripts", "fail", "없음")
    elif not isinstance(commit, str) or len(commit) < 7:
        rows.set("sd_scripts", "fail", "판 모름(설치 영수증 없음)")
    elif contract.SD_SCRIPTS_COMMIT.startswith(commit.lower()):
        rows.set("sd_scripts", "pass", commit[:7])
    else:
        rows.set("sd_scripts", "fail", f"{commit[:7]} (필요: {contract.SD_SCRIPTS_COMMIT[:7]})")

    deps = health.get("deps") if isinstance(health.get("deps"), dict) else {}
    if deps.get("present") is True:
        rows.set("deps", "pass", "설치됨")
    else:
        missing = [str(m) for m in deps.get("missing") or [] if isinstance(m, str)] if isinstance(deps.get("missing"), list) else []
        reason = str(deps.get("reason") or "")
        if missing:
            value = "없음: " + ", ".join(missing[:4]) + (f" 외 {len(missing) - 4}" if len(missing) > 4 else "")
        else:
            value = reason or "설치 안 됨"
        rows.set("deps", "fail", value)

    disk = health.get("disk") if isinstance(health.get("disk"), dict) else {}
    free = _gib(disk.get("free_bytes"))
    if free is None:
        rows.set("disk", "fail", "모름")
    else:
        status = "pass" if free >= contract.DISK_WARN_GB else ("warn" if free >= contract.DISK_FAIL_GB else "fail")
        rows.set("disk", status, f"{free:.1f}GB")
