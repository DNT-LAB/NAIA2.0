"""외부 ComfyUI 서버의 LoRA 목록 - 서버에게 묻기만 한다(GET).

관리형 엔진은 이 PC 의 폴더를 훑지만(core/anima_engine/settings.py), 외부 ComfyUI 는 다른 PC 일 수 있다. 이름은 서버가
준 글자 그대로 쥔다 - ComfyUI 는 lora_name 을 자기 목록과 정확히 대조한다(Windows 서버는 하위 폴더가 `\\`).

- 이름 = `/object_info/LoraLoaderModelOnly` 의 선택지(그래프에 넣을 수 있는 바로 그 글자)
- 크기 · 시각 = `/experiment/models/loras`(없는 판이면 비운다)
- 종류 · 트리거 = `/view_metadata/loras` - 파일마다 한 번이라 화면이 보여 줄 것만 나눠서 읽는다
"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Iterable
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter

LIST_TIMEOUT = 10
META_TIMEOUT = 15
META_WORKERS = 6
FRESH_SECONDS = 60.0      # 생성 직전 확인 - 이 안에 받은 목록에 이름이 다 있으면 다시 묻지 않는다
_META_CACHE_MAX = 4096

# kohya 는 에폭마다 `이름-000005.safetensors` 를, 마지막에 `이름.safetensors` 를 남긴다.
_EPOCH = re.compile(r"^(?P<base>.+)-(?P<epoch>\d{6})$")
_EXTENSION = re.compile(r"\.(?:safetensors|ckpt|pt2?|bin|pth)$", re.IGNORECASE)

_LOCK = threading.RLock()
_LISTS: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_META: dict[tuple, dict[str, Any]] = {}
_SESSIONS: dict[str, requests.Session] = {}


class LoraCatalogError(RuntimeError):
    """서버에 닿지 못했거나 목록을 주지 않는 판이다."""


def normalize_url(url: Any) -> str:
    text = str(url or "").strip().rstrip("/")
    return text if not text or text.startswith("http") else f"http://{text}"


def split_epoch(name: Any) -> tuple[str, int | None]:
    """이름 -> (같은 학습을 묶는 열쇠, 에폭). 이름만 본다 - 목록이 없어도 같은 답이다."""
    stem = _EXTENSION.sub("", str(name or "").replace("\\", "/"))
    match = _EPOCH.match(stem)
    return (match.group("base"), int(match.group("epoch"))) if match else (stem, None)


def _session(url: str) -> requests.Session:
    with _LOCK:
        session = _SESSIONS.get(url)
        if session is None:
            session = requests.Session()
            for scheme in ("http://", "https://"):
                session.mount(scheme, HTTPAdapter(pool_maxsize=META_WORKERS + 2, max_retries=1))
            _SESSIONS.clear()          # 서버는 하나만 쓴다 - 바꾸면 옛 연결은 버린다
            _SESSIONS[url] = session
        return session


def _get_json(url: str, path: str, timeout: float) -> Any:
    try:
        response = _session(url).get(f"{url}{path}", timeout=timeout)
    except requests.RequestException as exc:
        raise LoraCatalogError(f"ComfyUI 서버에 연결하지 못했습니다: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise LoraCatalogError(f"ComfyUI 서버가 LoRA 목록을 주지 않았습니다(HTTP {response.status_code}).")
    try:
        return response.json()
    except ValueError as exc:
        raise LoraCatalogError("ComfyUI 서버의 LoRA 목록을 읽지 못했습니다.") from exc


def fetch_list(url: Any) -> list[dict[str, Any]]:
    """서버의 LoRA 목록을 새로 받는다 - [{name, size, modified}] 서버가 준 차례."""
    from core.headless_api_option_service import extract_combo_options
    url = normalize_url(url)
    if not url:
        raise LoraCatalogError("ComfyUI 서버 주소가 없습니다.")
    info = _get_json(url, "/object_info/LoraLoaderModelOnly", LIST_TIMEOUT)
    node = info.get("LoraLoaderModelOnly") if isinstance(info, dict) else None
    if not isinstance(node, dict):
        raise LoraCatalogError("이 ComfyUI 에는 LoraLoaderModelOnly 노드가 없습니다. ComfyUI 를 업데이트해 주세요.")
    spec = ((node.get("input") or {}).get("required") or {}).get("lora_name")
    names = [value for value in extract_combo_options(spec) if isinstance(value, str) and value]
    stats: dict[str, dict[str, Any]] = {}
    try:
        for row in _get_json(url, "/experiment/models/loras", LIST_TIMEOUT) or []:
            if isinstance(row, dict):
                stats.setdefault(str(row.get("name") or "").replace("\\", "/"), row)
    except (LoraCatalogError, TypeError):
        pass                            # 크기를 안 주는 판 - 이름만으로도 쓸 수 있다
    rows = []
    for name in dict.fromkeys(names):
        row = stats.get(name.replace("\\", "/"), {})
        rows.append({"name": name, "size": int(row.get("size") or 0), "modified": row.get("modified")})
    with _LOCK:
        _LISTS.clear()
        _LISTS[url] = (time.monotonic(), rows)
    return rows


def forget_list(url: Any) -> None:
    with _LOCK:
        _LISTS.pop(normalize_url(url), None)


def cached_list(url: Any) -> list[dict[str, Any]]:
    """받아 둔 목록(없으면 새로 받는다)."""
    url = normalize_url(url)
    with _LOCK:
        cached = _LISTS.get(url)
    return cached[1] if cached else fetch_list(url)


def find_row(url: Any, name: str) -> dict[str, Any] | None:
    """목록의 한 줄 {name, size, modified}. 이 PC 의 정보만 고칠 때 쓴다 - 받아 둔 목록에 있으면 서버에 다시 묻지 않는다."""
    found = next((row for row in cached_list(url) if row["name"] == name), None)
    return found or next((row for row in fetch_list(url) if row["name"] == name), None)


def fresh_list(url: Any) -> list[dict[str, Any]]:
    """생성 직전에 이름을 찾는 목록 - 오래됐으면 새로 받는다(그사이 생긴 에폭 · 같은 이름을 놓치지 않게)."""
    with _LOCK:
        cached = _LISTS.get(normalize_url(url))
    return cached[1] if cached and time.monotonic() - cached[0] < FRESH_SECONDS else fetch_list(url)


def missing_names(url: Any, names: Iterable[str]) -> list[str]:
    """서버에 없는 이름. 방금 받은 목록에 다 있으면 다시 묻지 않는다."""
    wanted = list(names)
    url = normalize_url(url)
    with _LOCK:
        cached = _LISTS.get(url)
    if cached and time.monotonic() - cached[0] < FRESH_SECONDS:
        have = {row["name"] for row in cached[1]}
        if all(name in have for name in wanted):
            return []
    have = {row["name"] for row in fetch_list(url)}
    return [name for name in wanted if name not in have]


def _describe(metadata: dict[str, Any]) -> dict[str, Any]:
    from core.anima_engine.settings import _caption_triggers, _trigger_words
    phrase = metadata.get("modelspec.trigger_phrase")
    triggers = _trigger_words(phrase.split(","), "modelspec") if isinstance(phrase, str) else []
    if not triggers:
        try:
            triggers = _caption_triggers(metadata)
        except (ValueError, TypeError, AttributeError):
            triggers = []
    base = str(metadata.get("modelspec.architecture") or metadata.get("ss_base_model_version") or "").strip()
    try:
        epoch = int(metadata.get("ss_epoch"))
    except (TypeError, ValueError):
        epoch = None
    kind = "unknown" if not base else "anima" if "anima" in base.lower() else "other"
    return {"kind": kind, "base": base[:80], "triggers": triggers, "epoch": epoch}


def _meta_key(url: str, row: dict[str, Any]) -> tuple:
    return url, row["name"], row.get("size"), str(row.get("modified"))


def cached_meta(url: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    with _LOCK:
        return _META.get(_meta_key(normalize_url(url), row))


def read_meta(url: Any, names: Iterable[str]) -> dict[str, dict[str, Any]]:
    """이름마다 {kind, base, triggers, epoch}. 읽지 못한 것은 'unknown' 이고 기억하지 않는다(다음에 다시 묻는다)."""
    url = normalize_url(url)
    rows = {row["name"]: row for row in cached_list(url)}
    wanted = [rows[name] for name in dict.fromkeys(names) if name in rows]

    def one(row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        known = cached_meta(url, row)
        if known is not None:
            return row["name"], known
        try:
            response = _session(url).get(f"{url}/view_metadata/loras?filename={quote(row['name'], safe='')}",
                                         timeout=META_TIMEOUT)
            if response.status_code not in (200, 404):       # 404 = 메타가 없는 파일. 그 밖은 잠깐의 실패다
                return row["name"], _describe({})
            data = response.json() if response.status_code == 200 else {}
        except (requests.RequestException, ValueError):
            return row["name"], _describe({})
        described = _describe(data if isinstance(data, dict) else {})
        with _LOCK:
            if len(_META) >= _META_CACHE_MAX:
                _META.clear()
            _META[_meta_key(url, row)] = described
        return row["name"], described

    if not wanted:
        return {}
    with ThreadPoolExecutor(max_workers=min(META_WORKERS, len(wanted))) as pool:
        return dict(pool.map(one, wanted))


def group_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """같은 학습의 에폭 파일을 묶는다 - 둘 이상일 때만 `group` 이 붙는다. `epoch` 가 None 이면 마지막 파일이다."""
    members: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        members.setdefault(split_epoch(row["name"])[0], []).append(row)
    out = []
    for row in rows:
        key, epoch = split_epoch(row["name"])
        grouped = len(members[key]) > 1
        out.append({**row, "group": key if grouped else "", "epoch": epoch if grouped else None})
    return out
