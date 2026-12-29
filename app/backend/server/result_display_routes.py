from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Literal
from urllib.parse import quote, urlparse

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from core import result_image_payload_service as result_images
from core.event_stream_vibe import strip_event_stream_vibe_params
from core.headless_payload_utils import is_loopback_host
from core.web_session_context import WebSessionContext


IMAGE_VIEWER_EXTENSIONS = {".png", ".webp", ".jpg", ".jpeg"}
SELECTED_HISTORY_MAX_ITEMS = 200
# sentence = Assist 결과의 끝 문장(source_row['sentence'], 09-30) — 태그를 지우고 문장만 넣은 행도 다시 생성할 수 있다(Codex H1 ③)
PROMPT_SOURCE_KEYS = ("general", "character", "copyright", "artist", "meta", "prompt", "input", "tags", "sentence")
AsyncRunner = Callable[..., Awaitable[Any]]
JsonBroadcaster = Callable[[set[Any], dict[str, Any]], Awaitable[None]]


class _HistoryQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    text: str = ""
    sort: Literal["mtime_desc", "mtime_asc"] = "mtime_desc"
    offset: int = Field(0, ge=0)
    limit: int = Field(80, ge=1, le=200)


def _forget_index_paths(context, paths):
    try:
        service = getattr(context, "_output_index_service", None)
        if service is not None:
            service.forget_paths(paths)
    except Exception:
        pass


def _open_history_location(item):
    path = Path(os.path.abspath(item.filepath)) if item.filepath else None
    if path is None or not path.is_file():
        return JSONResponse({"error": "not saved"}, status_code=409)
    if os.name == "nt":
        args = ["explorer.exe", f"/select,{path}"]
    elif sys.platform == "darwin":
        args = ["open", "-R", str(path)]
    else:
        args = ["xdg-open", str(path.parent)]
    subprocess.Popen(args)
    return {"ok": True, "folder": str(path.parent)}


def _image_action_result(result: Any, added_message: str) -> tuple[Any, str]:
    """CR · VT `upload_image` 결과 -> (module_state, 알림 문구). 같은 그림이 이미 있으면 서비스가 [toast, state] 를
    돌려준다(사용자 제보 2026-10-23 - Set as ... 가 같은 그림을 쌓았다) - 그때는 'added' 대신 그 문구를 쓴다."""
    if isinstance(result, list):
        state = next((item for item in result if isinstance(item, dict) and item.get("type") == "module_state"), None)
        toast = next((item for item in result if isinstance(item, dict) and item.get("type") == "toast"), None)
        return state, str((toast or {}).get("message") or added_message)
    return result, added_message


def _viewer_save_dir(context: WebSessionContext) -> Path:
    return context._current_save_directory()


def _rescue_unsaved_to_trash(context: WebSessionContext, item: Any) -> str:
    """저장된 적 없는 히스토리 그림을 지우기 전에 **휴지통에 한 벌 남긴다.**

    사용자 지정 2026-08-30. 저장된 그림은 이미 휴지통을 거치지만(되돌릴 수 있다),
    저장된 적 없는 그림은 서버 메모리에만 있어 히스토리에서 빼는 순간 사라졌다.
    그 비대칭 때문에 화면이 "되돌릴 수 없다" 며 한 번 더 물어야 했고, 사용자가 원한
    '딸깍 한 번' 이 막혔다. 휴지통 사양을 이쪽까지 넓히면 물을 이유가 없어진다.

    ⚠️ 저장 폴더 밑 `_deleted/` 에 쓴다. 저장 폴더 **바로 밑**에 쓰면 사용자가 저장한
       그림들 사이에 안 지운 파일이 섞일 수 있다(휴지통 이동이 실패하는 경우).
    ⚠️ 휴지통 이동이 실패하면 **그 파일을 지우지 않는다.** 지우면 보존하려던 목적이
       무너진다 - 남겨 두고 그 경로를 돌려준다.
    ⚠️ 어떤 이유로든 실패하면 **빈 문자열**이다. 호출부는 그래도 삭제를 진행한다 -
       사용자가 원한 것은 지우는 것이고, 이것은 안전망일 뿐이다.

    반환: 남긴 자리(휴지통으로 갔으면 원래 있던 경로). 못 남겼으면 "".
    """
    try:
        from core.result_image_payload_service import history_item_png_payload

        payload, name = history_item_png_payload(item)
        if not payload:
            return ""
        folder = Path(_viewer_save_dir(context)) / "_deleted"
        folder.mkdir(parents=True, exist_ok=True)
        history_id = str(getattr(item, "history_id", "") or "")
        stem = Path(str(name or "naia-result.png")).stem or "naia-result"
        target = folder / f"{stem}_{history_id[:8]}.png"
        target.write_bytes(payload)
    except Exception as exc:   # noqa: BLE001 - 안전망 실패가 삭제를 막으면 안 된다
        print(f"[warn] unsaved rescue write failed: {ascii(exc)}", flush=True)
        return ""
    try:
        _move_to_trash(target)
    except Exception as exc:   # noqa: BLE001
        print(f"[warn] unsaved rescue trash failed: {ascii(exc)}", flush=True)
    return str(target)


def history_item_from_viewer_path(context: WebSessionContext, rel_path: str):
    normalized = str(rel_path or "").replace("\\", "/").strip("/")
    prefix = "__history_item__/"
    if not normalized.startswith(prefix):
        return None
    history_id = normalized[len(prefix):].split("/", 1)[0]
    return context.result_store.get_item(history_id)


def validate_viewer_path(context: WebSessionContext, rel_path: str) -> Path | None:
    if history_item_from_viewer_path(context, rel_path):
        return None
    save_dir = _viewer_save_dir(context).resolve()
    target = (save_dir / str(rel_path or "")).resolve()
    try:
        target.relative_to(save_dir)
    except ValueError:
        return None
    if target.is_file() and target.suffix.lower() in IMAGE_VIEWER_EXTENSIONS:
        return target
    return None


def history_item_from_action_payload(context: WebSessionContext, payload: dict[str, Any] | None):
    payload = payload if isinstance(payload, dict) else {}
    rel_path = str(payload.get("path") or "").strip()
    if not rel_path:
        return None
    return history_item_from_viewer_path(context, rel_path)


def _selected_history_items(
    context: WebSessionContext,
    paths: Any,
) -> tuple[list[tuple[str, Any]], list[dict[str, str]], int | None]:
    """Resolve a bounded, de-duplicated list of in-memory history paths."""
    if not isinstance(paths, list) or not paths:
        return [], [{"path": "", "error": "Select at least one history item"}], 400
    if len(paths) > SELECTED_HISTORY_MAX_ITEMS:
        return [], [{
            "path": "",
            "error": f"At most {SELECTED_HISTORY_MAX_ITEMS} history items can be changed at once",
        }], 413

    requested: list[tuple[str, Any]] = []
    failures: list[dict[str, str]] = []
    seen_paths: set[str] = set()
    for raw_path in paths:
        rel_path = str(raw_path or "").replace("\\", "/").strip()
        if rel_path in seen_paths:
            continue
        seen_paths.add(rel_path)
        normalized = rel_path.strip("/")
        prefix = "__history_item__/"
        history_id = normalized[len(prefix):] if normalized.startswith(prefix) else ""
        if not history_id or "/" in history_id or history_id in {".", ".."}:
            failures.append({"path": rel_path, "error": "invalid history path"})
            continue
        item = history_item_from_viewer_path(context, normalized)
        if item is None:
            failures.append({"path": normalized, "error": "history item not found"})
            continue
        requested.append((normalized, item))
    return requested, failures, None


def _request_host(value: str) -> str:
    raw = str(value or "").strip().lower()
    if raw.startswith("[") and "]" in raw:
        return raw[1:raw.index("]")]
    if raw.count(":") == 1:
        return raw.rsplit(":", 1)[0]
    return raw


def _is_local_request(req: Request) -> bool:
    client_host = ""
    try:
        if req.client is not None:
            client_host = _request_host(str(req.client.host or ""))
    except Exception:
        client_host = ""

    request_host = _request_host(req.headers.get("host") or getattr(req.url, "hostname", "") or "")
    if client_host == "testclient":
        return request_host in {"", "testserver"} or is_loopback_host(request_host)
    return is_loopback_host(client_host) and is_loopback_host(request_host)


def _open_location_target(target: Path) -> Path:
    resolved = target.resolve()
    folder = resolved.parent if resolved.is_file() else resolved
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("darwin"):
        subprocess.Popen(["open", str(folder)])
    elif os.name == "nt":
        os.startfile(str(folder))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(folder)])
    return folder


def _move_to_trash(target: Path) -> bool:
    """그림을 휴지통으로 보낸다. 자동 태깅이 옆에 남긴 캡션(같은 이름의 .txt)도 따라간다."""
    from core.lora_trainer import sidecar

    try:
        caption = sidecar.owned(target)
    except Exception:   # noqa: BLE001 - 곁다리 파일이 삭제를 막으면 안 된다
        caption = None
    if not _trash_file(target):
        return False
    if caption is not None and sidecar.find(target) == caption:      # 그 사이 사용자가 메모로 바꿨으면 둔다
        _trash_file(caption)
    return True


def _trash_file(target: Path) -> bool:
    """Move a file to the OS trash / Windows Recycle Bin (reversible).

    Returns True on success. Tries the cross-platform send2trash package first,
    then a dependency-free native Recycle Bin call on Windows (portable builds do
    not bundle send2trash). Never performs a permanent delete here — the caller
    decides what to do on failure (we keep the file rather than hard-delete)."""
    try:
        target = Path(target)
        if not target.exists():
            return False
    except Exception:
        return False
    # 1) send2trash when available (dev env / properly bundled builds)
    try:
        from send2trash import send2trash as _send2trash
        _send2trash(str(target))
        return True
    except Exception:
        pass
    # 2) Native Windows Recycle Bin via SHFileOperationW with FOF_ALLOWUNDO (no deps)
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _SHFILEOPSTRUCTW(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_uint16),
                    ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR),
                ]

            FO_DELETE = 0x0003
            FOF_ALLOWUNDO = 0x0040
            FOF_NOCONFIRMATION = 0x0010
            FOF_SILENT = 0x0004
            FOF_NOERRORUI = 0x0400
            path_str = str(target.resolve())
            # pFrom must be double-null terminated; buffer of len+2 zero-fills the tail.
            buf = ctypes.create_unicode_buffer(path_str, len(path_str) + 2)
            op = _SHFILEOPSTRUCTW()
            op.wFunc = FO_DELETE
            op.pFrom = ctypes.cast(buf, wintypes.LPCWSTR)
            op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
            res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
            if res == 0 and not op.fAnyOperationsAborted:
                return True
        except Exception:
            pass
    return False


def _result_location_target(context: WebSessionContext, payload: dict[str, Any] | None) -> Path | None:
    payload = payload if isinstance(payload, dict) else {}
    rel_path = str(payload.get("path") or "").strip()
    item = history_item_from_viewer_path(context, rel_path) if rel_path else None
    if item is None and str(payload.get("source") or "").strip().lower() in {"", "current"}:
        item = context.result_store.latest_item
    if item is not None:
        item_path = Path(str(getattr(item, "filepath", "") or ""))
        if item_path.is_file():
            return item_path

    target = validate_viewer_path(context, rel_path)
    if target is not None:
        return target

    file_path = str(payload.get("file_path") or payload.get("filePath") or "").strip()
    if not file_path:
        return None
    candidate = Path(file_path).expanduser().resolve()
    save_dir = _viewer_save_dir(context).resolve()
    try:
        candidate.relative_to(save_dir)
    except ValueError:
        return None
    return candidate if candidate.exists() else None


def _source_row_dict(source_row: Any) -> dict[str, Any]:
    if source_row is None:
        return {}
    if isinstance(source_row, dict):
        return dict(source_row)
    to_dict = getattr(source_row, "to_dict", None)
    if callable(to_dict):
        try:
            data = to_dict()
        except Exception:
            return {}
        return dict(data) if isinstance(data, dict) else {}
    return {}


def _source_value_has_content(value: Any) -> bool:
    if value is None:
        return False
    try:
        if value != value:
            return False
    except Exception:
        pass
    if isinstance(value, dict):
        return any(_source_value_has_content(item) for item in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_source_value_has_content(item) for item in value)
    text = str(value).strip()
    if text.lower() in {"", "nan", "nat", "none", "<na>"}:
        return False
    return True


def _source_row_available(source_row: Any) -> bool:
    data = _source_row_dict(source_row)
    return any(_source_value_has_content(data.get(key)) for key in PROMPT_SOURCE_KEYS)


def _source_row_json_safe(source_row: Any) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for key, value in _source_row_dict(source_row).items():
        if value is None:
            safe[str(key)] = None
            continue
        try:
            if value != value:
                safe[str(key)] = None
                continue
        except Exception:
            pass
        if isinstance(value, (str, int, float, bool)):
            text = str(value).strip()
            safe[str(key)] = None if text.lower() in {"nan", "nat", "none", "<na>"} else value
        elif isinstance(value, (list, tuple)):
            safe[str(key)] = [
                item if isinstance(item, (str, int, float, bool)) or item is None else str(item)
                for item in value
            ]
        else:
            safe[str(key)] = str(value)
    return safe


def _history_item_replay_params(item: Any) -> dict[str, Any]:
    from core.generation_request import restore_executed_character_params

    params = dict(getattr(item, "generation_params", {}) or {})
    restore_executed_character_params(params)
    for key in (
        "credential",
        "_generation_request",
        "prompt_run_id",
        "promptRunId",
        "generation_request_id",
        "request_id",
        "requestId",
    ):
        params.pop(key, None)
    # LoRA 없이 만든 그림은 목록 키가 아예 없다 - 비었다고 적어야 지금 창에 켜 둔 LoRA 가 걸리지 않는다.
    if str(params.get("api_mode") or "").strip().upper() == "COMFYUI":
        params.setdefault("comfyui_loras", [])
    # Storyteller Use Vibe 방어 strip: 저장 시점(add_api_result)에 정리되지만, 구버전
    # 항목/우회 경로 대비 — 마커가 없으면 no-op라 일반 항목엔 영향 없다.
    strip_event_stream_vibe_params(params)
    source_row = getattr(item, "source_row", None)
    if _source_row_available(source_row):
        params["_source_row_data"] = _source_row_json_safe(source_row)
        params["_source_name"] = str(getattr(source_row, "name", "") or "result_history")
    return params


def _image_media_type_for_path(image_path: str | Path) -> str:
    return result_images.image_media_type_for_path(image_path)


def _scan_viewer_folder(context: WebSessionContext) -> list[dict[str, Any]]:
    save_dir = _viewer_save_dir(context)
    if not save_dir.exists():
        return []
    entries: list[dict[str, Any]] = []
    for path in save_dir.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in IMAGE_VIEWER_EXTENSIONS:
            continue
        try:
            stat = path.stat()
            rel_path = path.relative_to(save_dir).as_posix()
        except Exception:
            continue
        entries.append({
            "rel_path": rel_path,
            "filename": path.name,
            "size_bytes": stat.st_size,
            "mtime": stat.st_mtime,
            "mtime_iso": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime)),
        })
    entries.sort(key=lambda item: item["mtime"], reverse=True)
    return entries


def _has_wildcards(prompt_context: Any) -> bool:
    """True if the per-image prompt_context carries applied-wildcard data (Wildcard
    Watch). Gates the result context-menu '와일드카드' item so it hides when empty.
    Disk-only images (no in-session item) report False — their wildcards, if any,
    live in the PNG chunk and surface via the Payload viewer instead."""
    if not isinstance(prompt_context, dict):
        return False
    wildcards = prompt_context.get("wildcards")
    return bool(isinstance(wildcards, dict) and (wildcards.get("history") or wildcards.get("state")))


def _has_references(generation_params: Any) -> bool:
    """이 그림에 레퍼런스 기록(CR 모듈 칸 · ref: 호출)이 있는가 - 우클릭 '레퍼런스 정보' 게이트.
    이 세션의 히스토리 항목만 가진다(디스크 전용 · 바깥 그림은 False - 메뉴가 안 뜬다)."""
    if not isinstance(generation_params, dict):
        return False
    return any(isinstance(generation_params.get(key), list) and generation_params.get(key)
               for key in ("_executed_reference_slots", "ref_prompt_picks"))


def _current_wildcard_frozen_state(context: WebSessionContext) -> dict[str, Any]:
    try:
        service = context._wildcard_service()
        getter = getattr(service, "_frozen_state", None)
        state = getter() if callable(getter) else None
    except Exception:
        state = None
    if not isinstance(state, dict):
        return {"locations": [], "legacy": [], "characters": []}
    return {
        "locations": list(state.get("locations") or []),
        "legacy": list(state.get("legacy") or []),
        "characters": list(state.get("characters") or []),
    }


def _with_current_wildcard_frozen_state(context: WebSessionContext, payload: Any) -> Any:
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    out["frozen"] = _current_wildcard_frozen_state(context)
    return out


def _linked_artist_fields(context: WebSessionContext, item) -> dict[str, Any]:
    """[메인 랜덤 버튼 연결] 이 이 그림에 붙인 작가 - 결과 화면 작가 패널이 보이는 그림의 작가를 다룬다."""
    if item is None:
        return {}
    try:
        return context.result_store._history_linked_artist(item)
    except Exception:
        return {}


PENDING_AUTO_SAVE_READ_WAIT_SECONDS = 5.0


async def _wait_recent_auto_saves(context: WebSessionContext) -> None:
    """막 나온 그림의 자동 저장이 뒤에서 도는 중이면(한 장 0.35초 안팎) 끝난 뒤 답한다(12-12).

    안 기다리면 그 순간 물은 목록은 그 그림을 '미저장' 으로 받고, 뒤이어 오는 viewer_new_image 는 '이미 있다' 로
    걸러져 표시가 그대로 남는다(Auto Gen 중 목록 응답의 18% 실측). 기다리는 것은 앞쪽 몇 장뿐이다.
    """
    store = getattr(context, "result_store", None)
    snapshot = getattr(store, "history_snapshot", None)
    if not callable(snapshot):
        return
    pending = [getattr(item, "auto_save_pending", None) for item in snapshot()[:4]]
    pending = [event for event in pending if event is not None and not event.is_set()]
    if not pending:
        return
    import asyncio
    import time

    deadline = time.monotonic() + PENDING_AUTO_SAVE_READ_WAIT_SECONDS

    def wait_all() -> None:
        for event in pending:
            event.wait(max(0.0, deadline - time.monotonic()))

    await asyncio.to_thread(wait_all)


def _build_current_result_asset_payload(context: WebSessionContext) -> dict[str, Any]:
    item = context.result_store.latest_item
    metadata_payload = context.result_store.latest_metadata_payload if isinstance(context.result_store.latest_metadata_payload, dict) else {}
    raw = metadata_payload.get("raw", {}) if isinstance(metadata_payload, dict) else {}
    raw = raw if isinstance(raw, dict) else {}
    summary = metadata_payload.get("summary", {}) if isinstance(metadata_payload, dict) else {}
    summary = summary if isinstance(summary, dict) else {}
    generation_params = getattr(item, "generation_params", None) or raw.get("generation_params", {})
    prompt_context = getattr(item, "prompt_context", None) or raw.get("prompt_context", {})
    source_row = getattr(item, "source_row", None) if item else None
    filepath = str(getattr(item, "filepath", "") or "") if item else ""
    has_file = bool(filepath and Path(filepath).is_file())
    rel_path = getattr(item, "rel_path", "") if item else ""
    mode = str(context.get_api_mode() or "").upper()
    nai_mode = mode == "NAI"
    webui_mode = mode == "WEBUI"
    has_image = bool(item or context.result_store.latest_webp)
    has_generation_params = bool(generation_params)
    has_source_row = _source_row_available(source_row)
    has_prompt = bool(
        (isinstance(prompt_context, dict) and (prompt_context.get("main_prompt") or prompt_context.get("final_prompt")))
        or (isinstance(generation_params, dict) and generation_params.get("input"))
        or summary.get("prompt")
    )
    has_negative = bool(
        summary.get("negative")
        or (isinstance(generation_params, dict) and generation_params.get("negative_prompt"))
    )
    can_enhance = bool(item and has_generation_params and (nai_mode or webui_mode))
    return {
        **_linked_artist_fields(context, item),
        "id": "current",
        "source": "current",
        "path": rel_path,
        "file_path": filepath if has_file else "",
        "label": Path(filepath).name if filepath else (getattr(item, "filename", "Current Result") if item else "Current Result"),
        "image_url": f"/api/history/image/{item.history_id}" if item else ("/api/latest-image" if has_image else ""),
        "metadata_url": f"/api/history/meta/{item.history_id}" if item else "/api/result/metadata",
        "has_image": has_image,
        "has_metadata": bool(metadata_payload or rel_path),
        "can_enhance": can_enhance,
        "capabilities": {
            # 네거티브만 든 그림도 '프롬프트 불러오기' 가 된다(불러오기는 네거티브까지 넣는다 - Codex 리뷰 2차 M6).
            "load_prompt": bool(has_prompt or has_negative),
            "reroll": bool(has_source_row),
            "queue": has_generation_params,
            "restore_params": has_generation_params,
            "metadata": bool(metadata_payload or rel_path),
            "paste_image": True,
            "open_file": has_file,
            "save_image": has_image,
            "copy_png": has_image,
            "image_action": bool(has_image and nai_mode),
            "upscale_nai": bool(has_image and nai_mode),
            "enhance": can_enhance,
            "inpaint": bool(has_image and nai_mode),
            "character_reference": bool(item),
            "remote_event": bool(has_source_row),
            # delete capability gates the result context-menu "이미지 삭제" action.
            # True whenever a history item backs this result (saved or unsaved);
            # the route resolves the item by its __history_item__ rel_path.
            "delete": bool(item),
            # Wildcard Watch '와일드카드' 항목 게이트 — 적용된 와일드카드가 있을 때만 노출.
            "has_wildcards": _has_wildcards(prompt_context),
            "has_references": _has_references(getattr(item, "generation_params", None) if item else None),
        },
    }


def _build_saved_result_asset_payload(context: WebSessionContext, rel_path: str) -> dict[str, Any] | None:
    item = history_item_from_viewer_path(context, rel_path)
    target = validate_viewer_path(context, rel_path)
    if not item and target is None:
        return None
    normalized_path = str(rel_path or "").replace("\\", "/")
    if target is not None:
        try:
            normalized_path = target.relative_to(_viewer_save_dir(context).resolve()).as_posix()
        except Exception:
            pass
    stat = None
    if target is not None:
        try:
            stat = target.stat()
        except Exception:
            stat = None
    item_file = Path(str(getattr(item, "filepath", "") or "")) if item else None
    item_has_file = bool(item_file and item_file.is_file())
    mode = str(context.get_api_mode() or "").upper()
    nai_mode = mode == "NAI"
    webui_mode = mode == "WEBUI"
    has_generation_params = bool(getattr(item, "generation_params", None)) if item else False
    has_source_row = _source_row_available(getattr(item, "source_row", None)) if item else False
    can_enhance = bool(item and has_generation_params and (nai_mode or webui_mode))
    image_url = f"/api/history/image/{item.history_id}" if item else f"/api/viewer/image/{quote(normalized_path)}"
    metadata_url = f"/api/history/meta/{item.history_id}" if item else f"/api/viewer/meta?path={quote(normalized_path, safe='')}"
    return {
        **_linked_artist_fields(context, item),
        "id": f"saved:{normalized_path}",
        "source": "saved",
        "path": normalized_path,
        "file_path": str(target) if target is not None else (str(item_file) if item_has_file else ""),
        "label": target.name if target is not None else (item_file.name if item_has_file else getattr(item, "filename", "History Image")),
        "image_url": image_url,
        "metadata_url": metadata_url,
        "has_image": True,
        "has_metadata": True,
        "can_enhance": can_enhance,
        "size_bytes": stat.st_size if stat else None,
        "mtime": stat.st_mtime if stat else None,
        "capabilities": {
            "load_prompt": True,
            "reroll": has_source_row,
            "queue": has_generation_params,
            "restore_params": True,
            "metadata": True,
            "paste_image": True,
            "open_file": bool(target is not None or item_has_file),
            "save_image": True,
            "copy_png": True,
            "image_action": bool(item and nai_mode),
            "upscale_nai": nai_mode,
            "enhance": can_enhance,
            # Saved/history images support inpaint the same way they support img2img
            # (resolve_result_image_action_source reads the file/item bytes either way);
            # keep this in lock-step with image_action instead of hardcoding False.
            "inpaint": bool(item and nai_mode),
            "character_reference": False,
            "remote_event": False,
            # delete enabled for any history-backed saved result; disk-only viewer
            # targets (no item) stay false — this route can only remove history items.
            "delete": bool(item),
            # Wildcard Watch '와일드카드' 항목 게이트(in-session 항목 한정; 디스크 전용은 False).
            "has_wildcards": _has_wildcards(getattr(item, "prompt_context", None) if item else None),
            "has_references": _has_references(getattr(item, "generation_params", None) if item else None),
        },
    }


def resolve_result_image_action_source(
    context: WebSessionContext,
    payload: dict[str, Any] | None,
) -> tuple[bytes, str, dict[str, Any], dict[str, Any]]:
    payload = payload if isinstance(payload, dict) else {}
    source = str(payload.get("source") or "").strip().lower()
    rel_path = str(payload.get("path") or "").strip()
    file_path = str(payload.get("file_path") or payload.get("filePath") or "").strip()
    label = str(payload.get("label") or rel_path or file_path or "Result Image")

    item = history_item_from_viewer_path(context, rel_path) if rel_path else None
    if item is None and (source in {"", "current"} or not rel_path):
        item = context.result_store.latest_item
    if item is not None:
        png_bytes, _ = result_images.history_item_png_payload(item, label=getattr(item, "filename", "") or label)
        generation_params = dict(getattr(item, "generation_params", {}) or {})
        from core.generation_request import strip_session_pool_controls
        strip_session_pool_controls(generation_params)
        prompt_context = dict(getattr(item, "prompt_context", {}) or {})
        return png_bytes, label or getattr(item, "filename", "") or "Result Image", generation_params, prompt_context

    target = validate_viewer_path(context, rel_path)
    if target is None and file_path:
        candidate = Path(file_path)
        try:
            if candidate.is_file():
                target = candidate
        except Exception:
            target = None
    if target is not None:
        png_bytes, _ = result_images.image_file_to_png_payload(target)
        return png_bytes, label or target.name, {}, {}

    if source in {"", "current"}:
        png_bytes, _ = context.result_store.current_png_payload()
        return png_bytes, label or "Current Result", {}, {}

    raise FileNotFoundError("Result image is unavailable")


def insert_external_image_to_history(context: WebSessionContext, image_bytes: bytes, label: str = "Imported Image",
                                     *, source: str = "Imported Image", auto_save: bool = True,
                                     extra_params: dict[str, Any] | None = None):
    """Insert an arbitrary external image into the result history WITHOUT a prompt.

    Lets a pasted / dropped / detected image enter the standard result pipeline
    (result_store.add_api_result) so it gains a __history_item__ rel_path and can then
    be right-clicked for Grok I2I/I2V (and, in NAI mode, Img2Img/Inpaint/Vibe) exactly
    like a generated result. No source_row is attached → reroll/queue stay disabled (it
    has no prompt to replay). api_mode only tags the current backend for the metadata
    panel; insertion itself is mode-agnostic so external images work in every mode."""
    from PIL import Image
    from core.generation_request import GenerationRequest

    if not image_bytes:
        raise ValueError("No image data")
    with Image.open(io.BytesIO(image_bytes)) as opened:
        opened.load()
        image = opened.copy()
    # Preserve the original embedded NAI metadata (Comment / stealth-PNG / EXIF)
    # byte-for-byte when the upload is already a PNG; only re-encode other formats.
    # Re-encoding keeps the text chunks but stripping to the original bytes is lossless
    # so the imported history item keeps its full metadata for the viewer.
    api_metadata = {}
    if result_images.is_png_bytes(image_bytes):
        png_bytes = bytes(image_bytes)
    else:
        png_bytes = result_images.pil_image_to_png_bytes(image)
        # PNG 로 바꾸면 EXIF(WebP 의 NAIA 봉투 · ComfyUI 그래프)가 빠진다 - 바꾸기 전 원본으로 모드를 읽어
        # 히스토리 항목에 적어 둔다(Codex 리뷰 2차 M10). params 가 아니라 api_metadata 다(리플레이에 안 실린다).
        try:
            from utils.image_info import ImageMetadataExtractor

            with Image.open(io.BytesIO(image_bytes)) as original:
                original.load()
                mode = result_images.image_generation_mode(
                    original, ImageMetadataExtractor.extract_metadata(original) or {})
            if mode:
                api_metadata["generation_mode"] = mode
        except Exception:
            pass
    safe_label = str(label or "Imported Image")[:120]
    result = {"status": "success", "image": image, "raw_bytes": png_bytes, "api_metadata": api_metadata}
    params = {
        **(extra_params or {}),
        "api_mode": str(context.get_api_mode() or "").upper(),
        "imported_external": True,
        "_remote_queue_source": str(source or "Imported Image"),
        "_remote_queue_label": safe_label,
    }
    request = GenerationRequest(params=params, source_row=None)
    stored = context.result_store.add_api_result(result, request)
    if auto_save and context._coerce_bool(context.auto_save_state.get("auto_save", True)):
        try:
            context.save_history_item(stored.item)
        except Exception:
            pass
    return stored, "이미지를 히스토리에 추가했습니다."


def insert_snapshot_image_to_history(context: WebSessionContext, name: str):
    """불러온 스냅샷의 그림을 결과 히스토리 맨 앞에 올린다(사용자 지정 2026-10-05). 올렸으면 저장 결과, 아니면 None.

    스냅샷은 그림 한 장과 함께 담긴다. 설정만 되돌리면 그 설정이 어떤 그림을 내던 것인지 화면에 없다 - 불러올 때
    그 그림도 히스토리에 올려, 결과 그림처럼 보고 우클릭(Img2Img · Vibe · 스냅샷 저장)할 수 있게 한다.
    프롬프트 없는 '가져온 그림' 으로 넣는다(`insert_external_image_to_history`): 담긴 그림은 히스토리의 WebP 사본이라
    생성 정보가 박혀 있지 않고, 스냅샷의 설정이 그 그림을 만든 설정이라는 보장도 없다 - 설정은 스냅샷이 되돌린다.
    자동 저장은 하지 않는다 - 불러올 때마다 출력 폴더에 사본이 쌓인다(그림은 이미 스냅샷이 쥐고 있다).
    같은 스냅샷을 연달아 불러오면 한 번만 올린다(맨 앞이 이미 그 그림이면 건너뛴다).
    """
    service = context._snapshot_service()
    payload = service.image_payload(name)
    if payload is None:
        return None
    image_bytes, _media_type = payload
    data = service.store().read(name) or {}
    marker = {"snapshot_source": str(data.get("name") or name), "snapshot_saved_at": str(data.get("saved_at") or "")}
    latest = context.result_store.latest_item
    if latest is not None and all(latest.generation_params.get(key) == value for key, value in marker.items()):
        return None
    stored, _message = insert_external_image_to_history(
        context, image_bytes, marker["snapshot_source"], source="Snapshot", auto_save=False, extra_params=marker)
    return stored


def _build_input_metadata_payload(image, image_bytes: bytes, label: str, mime_type: str = "") -> dict[str, Any]:
    info = dict(getattr(image, "info", {}) or {})
    parsed_info: dict[str, Any] = {}
    for key, value in info.items():
        if isinstance(value, bytes):
            try:
                value = value.decode("utf-8", errors="replace")
            except Exception:
                value = str(value)
        if isinstance(value, str) and value.strip().startswith(("{", "[")):
            try:
                parsed_info[key] = json.loads(value)
                continue
            except Exception:
                pass
        if isinstance(value, (str, int, float, bool)) or value is None:
            parsed_info[key] = value
        else:
            parsed_info[key] = str(value)

    # Full extraction so EXTERNAL images work too: NAI "Comment"/stealth-PNG,
    # WebUI "parameters"/EXIF, ComfyUI workflow, plus NAIA's own naia_* chunks.
    # Without this the viewer only read naia_* chunks (i.e. images generated
    # in-session), so any downloaded / re-saved NAI/WebUI/ComfyUI image — even one
    # this app saved with the original NAI "Comment" — showed "No prompt metadata".
    extracted: dict[str, Any] = {}
    try:
        from utils.image_info import ImageMetadataExtractor

        extracted = ImageMetadataExtractor.extract_metadata(image) or {}
    except Exception:
        extracted = {}
    extracted_params = extracted.get("parameters") if isinstance(extracted.get("parameters"), dict) else {}

    raw_params = parsed_info.get("naia_generation_params") if isinstance(parsed_info.get("naia_generation_params"), dict) else {}
    prompt_context = parsed_info.get("naia_prompt_context") if isinstance(parsed_info.get("naia_prompt_context"), dict) else {}
    prompt = ""
    negative = ""
    if isinstance(prompt_context, dict):
        prompt = str(prompt_context.get("main_prompt") or prompt_context.get("final_prompt") or "")
    if isinstance(raw_params, dict):
        prompt = prompt or str(raw_params.get("input") or raw_params.get("prompt") or "")
        negative = str(raw_params.get("negative_prompt") or raw_params.get("uc") or "")
    if not prompt:
        prompt = str(extracted.get("prompt") or parsed_info.get("prompt") or "")
    if not negative:
        negative = str(
            extracted.get("negative")
            or extracted.get("uc")
            or parsed_info.get("negative")
            or parsed_info.get("uc")
            or ""
        )

    generation_mode = result_images.image_generation_mode(image, extracted)
    summary = {
        "generation_mode": generation_mode,
        "width": image.width,
        "height": image.height,
        "mode": image.mode,
        "mime_type": mime_type,
    }
    if prompt:
        summary["prompt"] = prompt
    if negative:
        summary["negative"] = negative
    for key in ("seed", "steps", "sampler", "cfg_scale", "scale", "model"):
        if isinstance(raw_params, dict) and raw_params.get(key) not in ("", None):
            summary[key] = raw_params.get(key)
        elif extracted.get(key) not in ("", None):
            summary[key] = extracted.get(key)
        elif extracted_params.get(key) not in ("", None):
            summary[key] = extracted_params.get(key)
        elif parsed_info.get(key) not in ("", None):
            summary[key] = parsed_info.get(key)
    # 관리형 ANIMA 의 Euler + SPD - 추출기가 그래프로 정한 euler_spd 를 원본 청크의 'euler'(v2.0.67 이하는 SPD 가 늘
    # 켜져 있었다)가 덮지 않게. [설정 복원]이 이 요약을 먼저 읽는다(Codex 재리뷰 2026-11-06).
    if extracted_params.get("sampler") == "euler_spd" and summary.get("sampler") == "euler":
        summary["sampler"] = "euler_spd"

    raw_payload: dict[str, Any] = {
        "image": {
            "width": image.width,
            "height": image.height,
            "mode": image.mode,
            "format": image.format,
            "size_kb": len(image_bytes) // 1024,
            "mime_type": mime_type,
        },
        "metadata": parsed_info,
    }
    if extracted:
        from utils.image_info import json_safe_metadata

        raw_payload["extracted_metadata"] = json_safe_metadata(extracted)

    return {
        "source": "input",
        "label": label,
        "generation_mode": generation_mode,
        "summary": summary,
        "raw": raw_payload,
        "has_metadata": bool(parsed_info or extracted),
    }


def _metadata_for_disk_image(path: Path, label: str = "", include_full: bool = False) -> dict[str, Any]:
    from PIL import Image

    raw_bytes = path.read_bytes()
    with Image.open(io.BytesIO(raw_bytes)) as image:
        image.load()
        payload = _build_input_metadata_payload(
            image,
            raw_bytes,
            label or path.name,
            _image_media_type_for_path(path),
        )
    payload["source"] = "saved"
    if not include_full:
        return payload.get("summary", {})
    return payload


class _Img2ImgSwapConflict(ValueError):
    """The session disappeared or changed while a swap was being prepared."""


def _img2img_prompt_swap(context, payload: dict[str, Any], *, apply: bool = False) -> dict[str, Any]:
    from core.headless_img2img_service import HeadlessImg2ImgService
    from core.prompt_artist_strip import compose_swap, guess_source_preset, preset_tags
    from core.prompt_engineering_settings import get_prompt_engineering_store
    from app.backend.server.artist_thumbnail_routes import _mix_known_artists

    session = context.img2img_session
    if not isinstance(session, dict) or not session.get("active"):
        raise _Img2ImgSwapConflict("No active Img2Img session")
    if not isinstance(payload, dict):
        raise ValueError("Invalid payload")
    # 화면이 본 세션에만 쓴다. 요청이 오는 사이에 세션을 닫고 다른 그림을 열면, 번호 없이는 새 세션을
    # 옛 그림의 결과로 덮는다(Codex 리뷰 2026-11-03). 아래의 `is session` 검사는 계산 중의 교체만 본다.
    window_id = payload.get("window_id")
    if window_id not in (None, "") and str(window_id) != str(session.get("window_id")):
        raise _Img2ImgSwapConflict("Img2Img session changed")
    service = HeadlessImg2ImgService(context)
    original_main = str(session.get("original_main_prompt") or "")
    original_negative = str(session.get("original_negative_prompt") or "")
    if apply and payload.get("original") is True:
        try:
            original_model = service.validate_model_override(session.get("source_model") or "")
        except ValueError:
            original_model = ""
        session.update(main_prompt=original_main, negative_prompt=original_negative,
                       model_override=original_model, swap=None)
        return {"ok": True, "main_prompt": original_main, "negative_prompt": original_negative,
                "model": original_model, "removed": [], "target_removed": [],
                "state": service.module_state()}

    name = payload.get("preset")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Unknown PE preset")
    name = name.strip()
    model = service.validate_model_override(payload.get("model"))
    if not model:
        raise ValueError("A NAI v4.5 or v5 model is required")
    artist_mode = payload.get("artist_mode", "preset")
    negative_mode = payload.get("negative_mode", "preset")
    if artist_mode not in ("preset", "keep") or negative_mode not in ("preset", "keep"):
        raise ValueError("Invalid swap mode")
    keep = payload.get("keep", [])
    if not isinstance(keep, list) or not all(isinstance(value, str) for value in keep):
        raise ValueError("keep must be a list of strings")

    store = get_prompt_engineering_store(context)
    current = str(store.state("NAI").get("current_preset") or "")
    target = store.read_preset_data(name, "NAI")
    if not target and name != current:
        raise ValueError("Unknown PE preset")
    target_settings = (store.collect_settings("NAI") if name == current
                       else target.get("module_settings") or {})
    target_negative = (target.get("main_settings") or {}).get("negative")
    if name == current and str(context.get_api_mode()).upper() == "NAI":
        target_negative = context.negative_prompt_text
    known = _mix_known_artists(context)
    recorded = session.get("source_preset")
    source = None
    source_info = None
    if (isinstance(recorded, dict) and recorded.get("name")
            and "pre" in recorded and "post" in recorded):
        # ⚠️ 기록은 **생성할 때의** 프리셋이다. 랜덤으로 글을 만든 뒤 프리셋을 바꾸고 생성하면 그림의 앞뒤 태그는
        #    옛 프리셋 것이라 하나도 안 맞는다 - 그때는 기록을 버리고 아래의 추정으로 간다.
        #    단 앞뒤가 **작가뿐인** 프리셋은 견줄 태그가 없어 늘 0개다 - 그것은 맞는 기록이다. 버리면 남의 프리셋을
        #    추정해 그림의 본문 태그를 지운다(Codex 리뷰 2026-11-03).
        recorded = dict(recorded)
        match = guess_source_preset(original_main, [recorded], known=known)
        if match or not preset_tags(recorded["pre"], recorded["post"], known=known):
            source = recorded
            source_info = dict(match or {"name": recorded["name"], "matched": 0, "total": 0}, recorded=True)
    if source is None:
        presets = []
        for candidate in store.list_preset_names("NAI"):
            data = store.read_preset_data(candidate, "NAI")
            settings = data.get("module_settings") or {}
            presets.append({"name": candidate, "pre": str(settings.get("pre_prompt") or ""),
                            "post": str(settings.get("post_prompt") or "")})
        source_info = guess_source_preset(original_main, presets, known=known)
        if source_info:
            source = next(preset for preset in presets if preset["name"] == source_info["name"])
            source_info["recorded"] = False
    result = compose_swap(
        original_main, source_pre=(source or {}).get("pre", ""),
        source_post=(source or {}).get("post", ""),
        target_pre=str(target_settings.get("pre_prompt") or ""),
        target_post=str(target_settings.get("post_prompt") or ""),
        artist_mode=artist_mode, known=known, keep=keep,
    )
    # 비워 둔 프리셋 네거티브("")도 그 프리셋의 값이다 - 원본을 지키는 것은 값이 아예 없을 때뿐(Codex 리뷰 11-06 M1).
    result.update(negative_prompt=(str(target_negative) if negative_mode == "preset" and target_negative is not None
                                   else original_negative), model=model, source_preset=source_info)
    if apply:
        # Like restore-prompts, computation runs in one worker. Never write a
        # result into a different session opened while preset files were read.
        if context.img2img_session is not session or not session.get("active"):
            raise _Img2ImgSwapConflict("Img2Img session changed")
        session.update(main_prompt=result["main_prompt"], negative_prompt=result["negative_prompt"],
                       model_override=model, swap={"preset": name, "model": model,
                                                   "artist_mode": artist_mode, "negative_mode": negative_mode})
        result.update(ok=True, state=service.module_state())
    return result


def register_result_display_routes(
    app: FastAPI,
    session_context: WebSessionContext,
    *,
    run_in_thread: AsyncRunner,
    clients: set[Any],
    broadcast_json: JsonBroadcaster,
) -> None:

    @app.get("/api/latest-image")
    async def api_latest_image():
        try:
            image_bytes, media_type = session_context.result_store.latest_image_payload()
        except FileNotFoundError:
            return JSONResponse({"error": "No image generated yet"}, status_code=404)
        return Response(
            content=image_bytes,
            media_type=media_type,
            headers={"Content-Disposition": result_images.download_content_disposition("naia_latest.webp")},
        )

    @app.get("/api/result/image/png")
    async def api_result_image_png(source: str = "", path: str = ""):
        try:
            requested_path = str(path or "").strip()
            normalized_source = str(source or "").strip().lower()
            item = history_item_from_viewer_path(session_context, path)
            target = validate_viewer_path(session_context, path)
            if item is not None:
                png_bytes, filename = result_images.history_item_png_payload(item, label=item.filename)
            elif target is not None:
                png_bytes, filename = result_images.image_file_to_png_payload(target)
            elif requested_path or normalized_source == "saved":
                raise FileNotFoundError("Image not found")
            else:
                png_bytes, filename = session_context.result_store.current_png_payload()
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Content-Disposition": result_images.download_content_disposition(filename)},
        )

    @app.get("/api/result/image/original")
    async def api_result_image_original(source: str = "", path: str = ""):
        requested_path = str(path or "").strip()
        normalized_source = str(source or "").strip().lower()
        item = history_item_from_viewer_path(session_context, path)
        target = validate_viewer_path(session_context, path)
        try:
            if item is not None:
                image_bytes, media_type = result_images.history_item_image_payload(item)
                filename = item.filename
            elif target is not None:
                return FileResponse(
                    str(target),
                    media_type=_image_media_type_for_path(target),
                    filename=target.name,
                    headers={"Content-Disposition": result_images.download_content_disposition(target.name)},
                )
            elif requested_path or normalized_source == "saved":
                raise FileNotFoundError("Image not found")
            else:
                image_bytes, media_type = session_context.result_store.latest_image_payload()
                filename = "naia_latest.webp"
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        return Response(
            content=image_bytes,
            media_type=media_type,
            headers={"Content-Disposition": result_images.download_content_disposition(filename)},
        )

    @app.post("/api/result/clipboard/png")
    async def api_result_clipboard_png():
        return JSONResponse({
            "error": "Native clipboard copy is not available in this runtime; use the browser clipboard path.",
            "runtime": "web",
        }, status_code=400)

    @app.get("/api/clipboard/png")
    async def api_clipboard_png():
        return JSONResponse({
            "error": "Native clipboard read is not available in this runtime.",
            "runtime": "web",
        }, status_code=404)

    @app.get("/api/result/asset/current")
    async def api_current_result_asset():
        # 자동 저장이 뒤에서 도는 중이면 끝난 뒤 답한다 - 안 그러면 막 나온 그림에 '저장 안 됨' 단추가 잠깐 떴다 사라진다(12-12).
        await _wait_recent_auto_saves(session_context)
        asset = _build_current_result_asset_payload(session_context)
        if not asset.get("has_image"):
            return JSONResponse({"error": "No image generated yet"}, status_code=404)
        return asset

    @app.get("/api/result/asset/saved")
    async def api_saved_result_asset(path: str = ""):
        asset = _build_saved_result_asset_payload(session_context, path)
        if not asset:
            return JSONResponse({"error": "not found"}, status_code=404)
        return asset

    @app.post("/api/image/fetch")
    async def api_image_fetch(req: Request):
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        url = str(payload.get("url") or req.query_params.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return JSONResponse({"error": "Only http/https image URLs are supported"}, status_code=400)

        def _fetch_remote_image() -> tuple[bytes, str]:
            import ipaddress
            import socket
            import urllib.request
            from PIL import Image

            def validate_public_url(candidate_url: str) -> None:
                candidate = urlparse(candidate_url)
                if candidate.scheme not in {"http", "https"} or not candidate.hostname:
                    raise ValueError("Only http/https image URLs are supported")
                addresses = socket.getaddrinfo(candidate.hostname, None)
                for address in addresses:
                    ip = ipaddress.ip_address(address[4][0])
                    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast:
                        raise ValueError("Private or loopback image URLs are not allowed")

            validate_public_url(url)
            request = urllib.request.Request(url, headers={"User-Agent": "NAIA-Remote/1.0"})
            with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - URL is validated above.
                final_url = response.geturl()
                if final_url and final_url != url:
                    validate_public_url(final_url)
                image_bytes = response.read(64 * 1024 * 1024 + 1)
                if len(image_bytes) > 64 * 1024 * 1024:
                    raise ValueError("Image is too large")
                media_type = str(response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if not media_type.startswith("image/"):
                with Image.open(io.BytesIO(image_bytes)) as opened:
                    opened.load()
                    media_type = {
                        "PNG": "image/png",
                        "JPEG": "image/jpeg",
                        "WEBP": "image/webp",
                        "GIF": "image/gif",
                        "BMP": "image/bmp",
                        "TIFF": "image/tiff",
                    }.get((opened.format or "").upper(), "")
            if not media_type.startswith("image/"):
                raise ValueError("URL did not return an image")
            return image_bytes, media_type

        try:
            image_bytes, media_type = await run_in_thread(_fetch_remote_image)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return Response(content=image_bytes, media_type=media_type, headers={"Cache-Control": "no-store"})

    @app.post("/api/metadata/extract")
    async def api_metadata_extract(req: Request):
        image_bytes = await req.body()
        if not image_bytes:
            return JSONResponse({"error": "No image data"}, status_code=400)
        if len(image_bytes) > 64 * 1024 * 1024:
            return JSONResponse({"error": "Image is too large"}, status_code=413)
        label = (req.query_params.get("label") or "Input Image")[:120]
        mime_type = req.headers.get("content-type", "")

        def _extract():
            from PIL import Image

            with Image.open(io.BytesIO(image_bytes)) as image:
                image.load()
                return _build_input_metadata_payload(image, image_bytes, label, mime_type)

        try:
            return await run_in_thread(_extract)
        except Exception as exc:
            return JSONResponse({"error": f"Invalid image: {exc}"}, status_code=400)

    @app.get("/api/result/metadata")
    async def api_result_metadata():
        payload = session_context.result_store.latest_metadata_payload
        if payload is None:
            return JSONResponse({"error": "No image generated yet"}, status_code=404)
        return _with_current_wildcard_frozen_state(session_context, payload)

    @app.post("/api/history/query")
    async def api_history_query(body: _HistoryQuery):
        await _wait_recent_auto_saves(session_context)
        return await run_in_thread(session_context.result_store.history_query, **body.model_dump())

    @app.get("/api/history/suggest")
    async def api_history_suggest(req: Request, q: str = "", limit: int = Query(20, ge=1, le=50),
                                  include: list[str] = Query(default=[]), exclude: list[str] = Query(default=[])):
        if req.query_params.keys() - {"q", "limit", "include", "exclude"}:
            raise HTTPException(422, "Unexpected query parameter")
        return await run_in_thread(session_context.result_store.history_suggest, q, limit, include, exclude)

    @app.post("/api/history/open-location")
    async def api_history_open_location(req: Request):
        if not _is_local_request(req):
            return JSONResponse({"error": "Opening a location requires a loopback client."}, status_code=403)
        try:
            body = await req.json()
        except ValueError as exc:
            raise HTTPException(422, "Expected a history_id") from exc
        if not isinstance(body, dict) or body.keys() != {"history_id"} or not isinstance(body["history_id"], str):
            raise HTTPException(422, "Expected a history_id")
        item = session_context.result_store.get_item(body["history_id"])
        if item is None:
            raise HTTPException(404, "History item not found")
        return await run_in_thread(_open_history_location, item)

    @app.get("/api/history/list")
    async def api_history_list(page: int = 0, per_page: int = 30):
        await _wait_recent_auto_saves(session_context)
        return session_context.result_store.history_list(page=page, per_page=per_page)

    @app.post("/api/result/quicksave")
    async def api_result_quicksave(req: Request):
        """Ctrl+S — 보고 있는 이미지를 빠른 저장 경로로 남긴다.

        Auto Save 가 켜져 있어 원본이 디스크에 있으면 **복사하거나 옮긴다**(설정).
        다시 인코딩하지 않는다 — 메타데이터가 상하고 파일이 커진다.
        """
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        history_id = str((payload or {}).get("history_id") or "")
        rel_path = str((payload or {}).get("path") or "")
        if not history_id and not rel_path:
            return JSONResponse({"ok": False, "error": "history_id or path required"},
                                status_code=400)

        # 원격에서 부르면 '이동'을 허용하지 않는다(복사로 내린다). 복사는 파일을
        # 하나 더 만들 뿐이지만, 이동은 주인이 놔둔 자리에서 원본을 치운다.
        allow_move = _is_local_request(req)

        def _run():
            store = session_context.result_store
            item = store.get_item(history_id) if history_id else None
            if item is None and rel_path:
                # 뷰어는 history_id 가 아니라 상대 경로로 돈다. 그쪽에서도 닿아야 한다.
                target = rel_path.replace("\\", "/").lstrip("/")
                item = store.find_by_rel_path(target)
            if item is None:
                raise KeyError("history item not found")
            return session_context._save_service().quicksave_item(item, allow_move=allow_move)

        try:
            result = await run_in_thread(_run)
        except KeyError as exc:
            # str(KeyError) 는 따옴표까지 붙여 온다 — 토스트에 그대로 노출되므로 벗긴다.
            return JSONResponse({"ok": False, "error": (exc.args[0] if exc.args else str(exc))},
                                status_code=404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        return result

    @app.post("/api/history/selected/quicksave")
    async def api_history_selected_quicksave(req: Request):
        """고른 여러 장을 Ctrl+S 빠른 저장 경로로 남긴다 — **단건 Ctrl+S 를 여러 장에**.

        `selected/save` 와 헷갈리면 안 된다. 그쪽은 *미저장 항목을 저장 폴더에
        구제*하는 일이라 이미 자동 저장된 그림에는 "이미 있음"만 내고 끝난다.
        이쪽은 이미 저장돼 있어도 **골라 둔 폴더에 한 벌 더** 남긴다 —
        마음에 든 것만 따로 모으는 손버릇이 이것이다(사용자 지적으로 갈라냄).
        """
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        paths = payload.get("paths") if isinstance(payload, dict) else None
        requested, failures, status_code = _selected_history_items(session_context, paths)
        if status_code is not None:
            return JSONResponse({"ok": False, "error": failures[0]["error"], "failed": failures},
                                status_code=status_code)
        if not requested:
            return JSONResponse({
                "ok": False,
                "error": failures[0]["error"] if failures else "History item not found",
                "failed": failures,
            }, status_code=404)

        # 단건 Ctrl+S 와 같은 규칙 — 원격에서는 이동을 복사로 내린다. 이쪽은 한
        # 번에 여러 장이라 같은 실수의 대가가 그만큼 크다(Codex 리뷰 P1).
        allow_move = _is_local_request(req)

        def _run():
            service = session_context._save_service()
            saved = 0
            skipped = 0
            errors = list(failures)
            directory = str(service.quicksave_directory())
            for rel_path, item in requested:
                try:
                    result = service.quicksave_item(item, allow_move=allow_move)
                    directory = str(result.get("directory") or directory)
                    # 같은 세션에서 이미 빠른 저장한 것은 다시 쓰지 않는다
                    # (quicksave_item 이 `noop` 으로 알려 준다).
                    if str(result.get("mode")) == "noop":
                        skipped += 1
                    else:
                        saved += 1
                except Exception as exc:
                    errors.append({"path": rel_path, "error": str(exc)})
            return saved, skipped, errors, directory

        try:
            saved, skipped, errors, directory = await run_in_thread(_run)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        # 이동 모드면 원본이 옮겨가 미저장 개수가 달라질 수 있다 — 상태를 다시 뿌린다.
        await broadcast_json(clients, session_context.auto_save_state_payload())
        return {
            "ok": bool(saved or skipped),
            "saved": saved,
            "skipped": skipped,
            "failed": errors,
            "directory": directory,
        }

    @app.post("/api/history/open-folder")
    async def api_history_open_folder(target: str = "save"):
        # target=quicksave 면 Ctrl+S 빠른 저장 폴더를 연다(비어 있으면 저장 폴더와 같다).
        want_quicksave = str(target or "save").strip().lower() == "quicksave"

        def _open_folder():
            import os
            import subprocess
            import sys

            folder = (session_context._save_service().quicksave_directory()
                      if want_quicksave else _viewer_save_dir(session_context))
            folder.mkdir(parents=True, exist_ok=True)
            if sys.platform.startswith("darwin"):
                subprocess.Popen(["open", str(folder)])
            elif os.name == "nt":
                os.startfile(str(folder))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(folder)])
            return str(folder)

        try:
            opened = await run_in_thread(_open_folder)
            return {"ok": True, "path": opened}
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/viewer/open-folder")
    async def api_viewer_open_folder():
        return await api_history_open_folder()

    @app.post("/api/history/clear")
    async def api_history_clear():
        """메모리 히스토리를 통째로 비운다.

        디스크에 저장된 파일은 그대로다 — 사라지는 것은 아직 저장되지 않은
        이미지뿐이다. 되돌릴 수 없으므로 프론트에서 확인 팝업을 띄운다.

        생성 중에는 거부한다: 결과 스토어에 락이 없어 생성 워커의 결과 추가와
        교차하면 _items 와 latest 가 어긋나고, 방금 지운 항목이 완료 브로드캐스트로
        되살아난다.
        """
        if bool(getattr(session_context, "is_generating", False)
                or getattr(session_context, "headless_generation_runner_active", False)):
            return JSONResponse(
                {"ok": False, "error": "생성 중에는 히스토리를 비울 수 없습니다."},
                status_code=409)
        try:
            stats = await run_in_thread(session_context.result_store.clear_history)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        await broadcast_json(
            clients,
            session_context.result_store.viewer_cleared_payload(stats.get("epoch")))
        await broadcast_json(clients, session_context.auto_save_state_payload())
        return {"ok": True, **stats}

    @app.get("/api/viewer/list")
    async def api_viewer_list(page: int = 0, per_page: int = 30, scope: str = "memory"):
        page = max(0, int(page or 0))
        per_page = min(100, max(1, int(per_page or 30)))
        if str(scope or "").lower() in {"disk", "saved", "all"}:
            entries = await run_in_thread(_scan_viewer_folder, session_context)
            resolved_scope = "disk"
        else:
            payload = session_context.result_store.history_list(page=page, per_page=per_page)
            payload["scope"] = "memory"
            return payload
        start = page * per_page
        end = start + per_page
        return {
            "total": len(entries),
            "page": page,
            "per_page": per_page,
            "scope": resolved_scope,
            "images": entries[start:end],
        }

    # 저장·생성의 asyncio 기본 실행기와 분리한다. 요청이 취소돼도 실행 중인 변환은 두 개까지다.
    thumb_pool: ThreadPoolExecutor | None = None

    @asynccontextmanager
    async def thumb_lifespan(_app: FastAPI) -> AsyncIterator[None]:
        nonlocal thumb_pool
        try:
            yield
        finally:
            if thumb_pool is not None:
                thumb_pool.shutdown(wait=True)
                thumb_pool = None

    async def convert_thumb(convert: Callable[..., bytes], source: Any, size: int) -> bytes:
        nonlocal thumb_pool
        if thumb_pool is None:
            thumb_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="history-thumb")
        return await asyncio.get_running_loop().run_in_executor(thumb_pool, convert, source, size)

    # 라우트 없는 빈 라우터로 **종료 정리만** 건다(include_router 는 lifespan 을 앱 것과 합친다).
    # 라우트는 @app.get 그대로 둔다 - 계약 검사(tools/check_remote_web_feature_contract.py)가 그 모양만 센다.
    app.include_router(APIRouter(lifespan=thumb_lifespan))

    @app.get("/api/viewer/thumb/{path:path}")
    async def api_viewer_thumb(path: str, size: int = 0):
        item = history_item_from_viewer_path(session_context, path)
        target = validate_viewer_path(session_context, path)
        if item is None and target is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        if item is not None:
            thumb_bytes = await convert_thumb(
                result_images.memory_thumbnail_payload, getattr(item, "image", None), size,
            )
        else:
            # 검증한 파일의 바이트를 고정한다. 대기 중 같은 경로의 파일이 교체될 수 있다.
            thumb_bytes = await convert_thumb(result_images.viewer_thumbnail_payload, target.read_bytes(), size)
        return Response(content=thumb_bytes, media_type="image/webp")

    @app.get("/api/viewer/image/{path:path}")
    async def api_viewer_image(path: str):
        item = history_item_from_viewer_path(session_context, path)
        target = validate_viewer_path(session_context, path)
        if item is not None:
            try:
                image_bytes, media_type = result_images.history_item_image_payload(item)
            except FileNotFoundError:
                return JSONResponse({"error": "not found"}, status_code=404)
            return Response(content=image_bytes, media_type=media_type)
        if target is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(str(target), media_type=_image_media_type_for_path(target))

    @app.get("/api/viewer/image/")
    async def api_viewer_image_empty():
        return JSONResponse({"error": "not found"}, status_code=404)

    @app.get("/api/viewer/meta")
    async def api_viewer_meta_query(path: str = "", full: bool = False):
        return await api_viewer_meta(path, full)

    @app.get("/api/viewer/meta/{path:path}")
    async def api_viewer_meta(path: str, full: bool = False):
        item = history_item_from_viewer_path(session_context, path)
        target = validate_viewer_path(session_context, path)
        if item is not None:
            payload = session_context.result_store.history_meta_payload(item.history_id, include_full=full)
            return _with_current_wildcard_frozen_state(session_context, payload)
        if target is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        try:
            payload = await run_in_thread(_metadata_for_disk_image, target, target.name, full)
            return _with_current_wildcard_frozen_state(session_context, payload)
        except Exception as exc:
            return JSONResponse({"error": f"Metadata extract failed: {exc}"}, status_code=400)

    @app.get("/api/viewer/{kind}/{path:path}")
    async def api_viewer_dynamic_kind(kind: str, path: str, size: int = 0, full: bool = False):
        normalized_kind = str(kind or "").strip().lower()
        if normalized_kind == "thumb":
            return await api_viewer_thumb(path, size)
        if normalized_kind == "image":
            return await api_viewer_image(path)
        if normalized_kind == "meta":
            return await api_viewer_meta(path, full)
        return JSONResponse({"error": "unsupported viewer asset kind"}, status_code=400)

    @app.get("/api/history/image/{history_id}")
    async def api_history_image(history_id: str):
        try:
            image_bytes, media_type = session_context.result_store.history_image_payload(history_id)
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        return Response(content=image_bytes, media_type=media_type)

    @app.get("/api/history/thumb/{history_id}")
    async def api_history_thumb(history_id: str, size: int = 0):
        try:
            image = session_context.result_store.history_thumb_image(history_id)
            thumb_bytes = await convert_thumb(result_images.memory_thumbnail_payload, image, size)
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        return Response(content=thumb_bytes, media_type="image/webp")

    @app.get("/api/history/meta/{history_id}")
    async def api_history_meta(history_id: str, full: bool = False):
        try:
            payload = session_context.result_store.history_meta_payload(history_id, include_full=full)
            return _with_current_wildcard_frozen_state(session_context, payload)
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)

    @app.post("/api/history/unsaved/save-all")
    async def api_history_unsaved_save_all():
        try:
            # 자동 저장의 완료 처리는 이벤트 루프에서 돌아야 한다. 동기 대기는 작업 스레드에서만 한다.
            return await run_in_thread(session_context.save_unsaved_history)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=500)

    @app.get("/api/history/unsaved/download")
    async def api_history_unsaved_download():
        try:
            # 압축 안의 순서도 일괄 저장과 같은 규칙을 따른다 - 두 버튼이
            # 나란히 있는데 순서가 다르면 사용자가 둘을 못 믿는다.
            oldest_first = (session_context.auto_save_state.get("bulk_save_order") or "oldest") != "newest"
            zip_bytes, filename = session_context.result_store.unsaved_zip_payload(
                oldest_first=oldest_first)
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": result_images.download_content_disposition(filename)},
        )

    @app.post("/api/history/selected/save")
    async def api_history_selected_save(req: Request):
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        paths = payload.get("paths") if isinstance(payload, dict) else None
        requested, failures, status_code = _selected_history_items(session_context, paths)
        if status_code is not None:
            return JSONResponse({"ok": False, "error": failures[0]["error"], "failed": failures}, status_code=status_code)
        if not requested:
            return JSONResponse({
                "ok": False,
                "error": failures[0]["error"] if failures else "History item not found",
                "failed": failures,
            }, status_code=404)
        try:
            result = await run_in_thread(
                session_context.save_history_items,
                [item for _, item in requested],
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        service_failures = list(result.get("failed") or [])
        all_failures = [*failures, *service_failures]
        await broadcast_json(clients, session_context.auto_save_state_payload())
        # 건너뜀(이미 저장됨)은 **실패가 아니다.** `saved` 만 보면 전부 이미
        # 저장된 선택에서 saved=0 이 되어 "실패" 로 뜬다(실측).
        return {
            "ok": not all_failures,
            **result,
            "failed": all_failures,
            "requested": len(requested),
        }

    @app.post("/api/history/selected/delete")
    async def api_history_selected_delete(req: Request):
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        paths = payload.get("paths") if isinstance(payload, dict) else None
        requested, failures, status_code = _selected_history_items(session_context, paths)
        if status_code is not None:
            return JSONResponse({"ok": False, "error": failures[0]["error"], "failed": failures}, status_code=status_code)
        if not requested:
            return JSONResponse({
                "ok": False,
                "error": failures[0]["error"] if failures else "History item not found",
                "failed": failures,
            }, status_code=404)
        keep_file = bool(payload.get("keep_file")) if isinstance(payload, dict) else False

        def _delete_items():
            removed_payloads: list[dict[str, Any]] = []
            delete_failures = list(failures)
            for rel_path, item in requested:
                deleted_file = False
                rescued = ""
                rescue_attempted = False
                try:
                    session_context._save_service().wait_pending_auto_save(item)
                    file_path = str(getattr(item, "filepath", "") or "")
                    if file_path and not keep_file:
                        target = Path(file_path)
                        if target.is_file():
                            if not _move_to_trash(target):
                                raise OSError(f"Could not move file to recycle bin: {target}")
                            deleted_file = True
                            _forget_index_paths(session_context, [target])
                    elif not file_path and not keep_file:
                        # **저장된 적 없는 그림도 휴지통을 거친다**(사용자 지정 2026-08-30:
                        # "디스크에서 삭제 옵션의 사양이 휴지통으로 보내는 것이니 그대로
                        # 확대 적용").
                        #
                        # 이 그림은 서버 메모리에만 있어서, 예전에는 히스토리에서 빼는
                        # 순간 **영영 사라졌다**. 그래서 화면이 "되돌릴 수 없다" 며 한 번
                        # 더 물었고, 사용자가 원한 '딸깍 한 번' 을 막고 있었다.
                        # 지우기 전에 한 벌 써서 휴지통에 넣으면 그 전제가 사라진다 -
                        # 물을 이유도 함께 사라진다.
                        #
                        # ⚠️ 실패해도 **삭제를 막지 않는다.** 사용자가 원한 것은 지우는
                        #    것이고, 보존은 안전망이다. 안전망이 찢어졌다고 문을 잠그면
                        #    안 된다 - 대신 결과에 적어 화면이 말할 수 있게 한다.
                        # ⚠️ 휴지통 이동이 실패하면 **쓴 파일을 그대로 둔다.** 지우면
                        #    보존하려던 목적이 무너진다.
                        rescue_attempted = True
                        rescued = _rescue_unsaved_to_trash(session_context, item)
                    removed = session_context.result_store.remove_item(item, deleted=True)
                    if removed is None:
                        raise FileNotFoundError("History item not found")
                    removed_payloads.append({
                        **session_context.result_store.viewer_removed_payload(removed),
                        "file_path": file_path,
                        "deleted_file": deleted_file,
                        "trashed": deleted_file,
                        # 저장된 적 없던 그림을 지우기 전에 한 벌 남긴 자리(빈 문자열이면
                        # 못 남겼다 - 그때만 진짜로 되돌릴 수 없다).
                        "rescued_path": rescued,
                        # ⚠️ 빈 `rescued_path` 만으로는 **시도조차 안 한 경우**와 구분되지
                        #    않는다(저장된 그림도 빈 문자열이다). 화면이 "성공" 이라고
                        #    거짓말하지 않으려면 이 표식이 필요하다(Codex BLOCK 5).
                        "rescue_failed": bool(rescue_attempted and not rescued),
                    })
                except Exception as exc:
                    delete_failures.append({"path": rel_path, "error": str(exc)})
            return removed_payloads, delete_failures

        removed_payloads, delete_failures = await run_in_thread(_delete_items)
        for removed_payload in removed_payloads:
            await broadcast_json(clients, removed_payload)
        await broadcast_json(clients, session_context.auto_save_state_payload())
        return {
            "ok": bool(removed_payloads),
            "deleted": len(removed_payloads),
            "failed": delete_failures,
            "removed": removed_payloads,
            "total": session_context.result_store.history_total(),
            "remaining": session_context.result_store.unsaved_history_count(),
        }

    # ── 뷰어 숏컷 바인딩 ────────────────────────────────────────────────────
    # Dev0714 데스크톱 뷰어의 '버튼 하나로 정해 둔 폴더에 넘기기'. 실행 요청은
    # 경로를 담지 않는다 — 어디에 쓸지는 서버가 저장된 설정에서 찾는다. 그러지
    # 않으면 '아무 경로에나 파일을 쓰는 라우트'가 열리고, LAN 으로 붙은 다른
    # 사람도 그걸 부를 수 있다.
    # 셋 다 **로컬 요청만** 받는다. 같은 파일의 `/api/result/open-location` 은
    # 폴더를 여는 것뿐인데도 이 검사를 하는데, 이쪽은 파일을 옮기고 휴지통에
    # 보낸다 — 더 위험한 쪽을 열어 두면 앞의 검사가 무의미하다. 프런트에서
    # 앱 전용으로 숨긴 것은 HTTP 접근을 막지 못한다(Codex 리뷰 P1).
    def _binding_guard(req: Request):
        if _is_local_request(req):
            return None
        return JSONResponse({
            "ok": False,
            "error": "Viewer shortcuts are available from the local app only.",
            "runtime": "web",
        }, status_code=403)

    @app.get("/api/viewer/bindings")
    async def api_viewer_bindings_get(req: Request):
        denied = _binding_guard(req)
        if denied is not None:
            return denied
        return session_context._viewer_binding_service().load()

    @app.post("/api/viewer/bindings")
    async def api_viewer_bindings_set(req: Request):
        denied = _binding_guard(req)
        if denied is not None:
            return denied
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        service = session_context._viewer_binding_service()
        try:
            saved = await run_in_thread(lambda: service.save(payload))
        except OSError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        return {"ok": True, **saved}

    @app.post("/api/viewer/bindings/dispatch")
    async def api_viewer_bindings_dispatch(req: Request):
        denied = _binding_guard(req)
        if denied is not None:
            return denied
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        service = session_context._viewer_binding_service()
        binding = service.find_binding(payload.get("input_id"))
        if binding is None:
            return JSONResponse({"ok": False, "error": "binding not found"}, status_code=404)
        item = history_item_from_action_payload(session_context, payload)
        if item is None:
            return JSONResponse({"ok": False, "error": "history item not found"}, status_code=404)

        try:
            await run_in_thread(session_context._save_service().wait_pending_auto_save, item)
        except TimeoutError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)
        action = binding["action"]
        if action == "trash":
            file_path = str(getattr(item, "filepath", "") or "")

            def _trash():
                trashed = False
                if file_path:
                    target = Path(file_path)
                    if target.is_file():
                        if not _move_to_trash(target):
                            raise OSError(f"Could not move file to recycle bin: {target}")
                        trashed = True
                        _forget_index_paths(session_context, [target])
                removed = session_context.result_store.remove_item(item, deleted=True)
                if removed is None:
                    raise FileNotFoundError("History item not found")
                return {
                    **session_context.result_store.viewer_removed_payload(removed),
                    "file_path": file_path,
                    "deleted_file": trashed,
                    "trashed": trashed,
                }

            try:
                removed_payload = await run_in_thread(_trash)
            except Exception as exc:
                return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
            await broadcast_json(clients, removed_payload)
            await broadcast_json(clients, session_context.auto_save_state_payload())
            return {"ok": True, "action": action, "removed": removed_payload,
                    "total": session_context.result_store.history_total()}

        try:
            result = await run_in_thread(lambda: service.copy_or_move(item, binding))
        except (OSError, ValueError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "action": action, **result}

    @app.get("/api/history/{kind}/{history_id}")
    async def api_history_dynamic_kind(kind: str, history_id: str, size: int = 0, full: bool = False):
        normalized_kind = str(kind or "").strip().lower()
        if normalized_kind == "thumb":
            return await api_history_thumb(history_id, size)
        if normalized_kind == "image":
            return await api_history_image(history_id)
        if normalized_kind == "meta":
            return await api_history_meta(history_id, full)
        return JSONResponse({"error": "unsupported history asset kind"}, status_code=400)

    @app.post("/api/result/open-location")
    async def api_result_open_location(req: Request):
        if not _is_local_request(req):
            return JSONResponse({
                "ok": False,
                "error": "Opening local folders is available from the local browser only.",
                "runtime": "web",
            }, status_code=403)
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        target = _result_location_target(session_context, payload)
        if target is None:
            return JSONResponse({
                "ok": False,
                "error": "Saved image location is unavailable.",
                "runtime": "web",
            }, status_code=400)
        try:
            opened = await run_in_thread(_open_location_target, target)
            return {
                "ok": True,
                "path": str(target),
                "folder": str(opened),
                "runtime": "web",
            }
        except Exception as exc:
            return JSONResponse({
                "ok": False,
                "error": str(exc),
                "runtime": "web",
            }, status_code=500)

    @app.post("/api/result/action/reroll")
    async def api_result_action_reroll(req: Request):
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        item = history_item_from_action_payload(session_context, payload)
        if item is None:
            return JSONResponse({"ok": False, "error": "History item not found"}, status_code=400)
        source_row = getattr(item, "source_row", None)
        if not _source_row_available(source_row):
            return JSONResponse({"ok": False, "error": "Reroll source is unavailable"}, status_code=400)

        from app.backend.server.generation_commands import random_service

        request_id = str(payload.get("request_id") or payload.get("requestId") or uuid.uuid4())
        result = await run_in_thread(
            random_service(session_context).generate_from_source_row,
            source_row,
            overrides=_history_item_replay_params(item),
            random_request_id=request_id,
            source="result_reroll",
            update_context=True,
        )
        if not result.success:
            return JSONResponse({"ok": False, "error": result.error or "Prompt reroll failed"}, status_code=400)
        message = result.websocket_payload()
        await broadcast_json(clients, message)
        for extra in result.extra_messages:
            await broadcast_json(clients, extra)
        return {
            "ok": True,
            "source": "result_reroll",
            "prompt": result.prompt,
            "prompt_run_id": result.prompt_run_id,
            "request_id": request_id,
        }

    @app.post("/api/result/action/queue")
    async def api_result_action_queue(req: Request):
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        item = history_item_from_action_payload(session_context, payload)
        if item is None:
            return JSONResponse({"ok": False, "error": "History item not found"}, status_code=400)

        from app.backend.server.generation_commands import generation_service, random_service

        queue_mode = str(payload.get("queue_mode") or payload.get("mode") or "original").strip().lower()
        position = str(payload.get("position") or "back").strip().lower()
        overrides = _history_item_replay_params(item)
        prompt = str(overrides.get("input") or overrides.get("_raw_input") or "")
        prompt_run_id = ""

        if queue_mode == "reopen":
            source_row = getattr(item, "source_row", None)
            if not _source_row_available(source_row):
                return JSONResponse({"ok": False, "error": "Reroll source is unavailable"}, status_code=400)
            request_id = str(payload.get("request_id") or payload.get("requestId") or uuid.uuid4())
            reroll = await run_in_thread(
                random_service(session_context).generate_from_source_row,
                source_row,
                overrides=overrides,
                random_request_id=request_id,
                source="result_reroll",
                update_context=False,
            )
            if not reroll.success:
                return JSONResponse({"ok": False, "error": reroll.error or "Prompt reroll failed"}, status_code=400)
            prompt = reroll.prompt
            prompt_run_id = reroll.prompt_run_id
            overrides["input"] = prompt
            overrides["_raw_input"] = prompt
            overrides["_remote_queue_source"] = "Result Reopen"
        elif queue_mode == "current_character":
            for key in ("characters", "uc", "character_positions", "character_ids", "_replay_character_centers"):
                overrides.pop(key, None)
            overrides["_remote_queue_source"] = "Result Current Character"
        else:
            # [그대로 다시] = 이 그림 다시 - 캐릭터 칸 `ref:` 와일드카드도 그때 고른 그림으로(사용자 결정 2026-11-30)
            from core.generation_request import restore_executed_character_params
            from core.ref_prompt_resolver import pin_ref_picks

            restore_executed_character_params(overrides, this_image=True)     # 그 그림의 캐릭터 그대로
            pin_ref_picks(overrides)
            overrides["_remote_queue_source"] = "Result Replay"

        if queue_mode != "reopen":
            overrides["_comfyui_lora_pinned"] = True      # 같은 글이다 - `lora:예약어` 도 그때의 LoRA 로
        if not prompt.strip():
            return JSONResponse({"ok": False, "error": "Queued result has no prompt"}, status_code=400)
        overrides["_remote_queue_label"] = str(payload.get("label") or getattr(item, "filename", "") or queue_mode)
        command: dict[str, Any] = {
            "type": "generate",
            "prompt": prompt,
            "negative_prompt": str(overrides.get("negative_prompt") or ""),
            "overrides": overrides,
            "priority": 100 if position == "front" else 0,
        }
        if prompt_run_id:
            command["prompt_run_id"] = prompt_run_id
        dispatch = await run_in_thread(generation_service(session_context).enqueue_remote_request, command)
        if not dispatch.ok:
            return JSONResponse({"ok": False, "error": dispatch.blocked_reason}, status_code=400)
        await broadcast_json(clients, dispatch.websocket_payload())
        await broadcast_json(clients, session_context.queue_state_payload())
        return {
            "ok": True,
            "mode": queue_mode,
            "position": "front" if position == "front" else "back",
            "request_id": dispatch.request_id,
            "generation_request_id": dispatch.request_id,
            "prompt_run_id": prompt_run_id,
            "queue": session_context.queue_state_payload(),
        }

    @app.post("/api/result/action/save")
    async def api_result_action_save(req: Request):
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        item = history_item_from_action_payload(session_context, payload)
        if item is None:
            return JSONResponse({"ok": False, "error": "History item not found"}, status_code=400)
        try:
            result = await run_in_thread(session_context.save_history_item, item)
            asset = _build_saved_result_asset_payload(session_context, item.rel_path)
            await broadcast_json(clients, session_context.auto_save_state_payload())
            return {"ok": True, **result, "asset": asset}
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/result/action/delete")
    async def api_result_action_delete(req: Request):
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        item = history_item_from_action_payload(session_context, payload)
        if item is None:
            return JSONResponse({"ok": False, "error": "History item not found"}, status_code=400)
        # keep_file=True → history-only removal (skip the irreversible disk unlink).
        # Default False preserves the legacy behaviour (disk + history) for existing callers.
        keep_file = bool(payload.get("keep_file"))

        def _delete_item():
            session_context._save_service().wait_pending_auto_save(item)
            file_path = str(getattr(item, "filepath", "") or "")
            deleted_file = False
            if file_path and not keep_file:
                target = Path(file_path)
                if target.is_file():
                    # 디스크 모드는 영구삭제 대신 휴지통으로 이동 (복구 가능).
                    # 휴지통 이동 실패 시 영구삭제하지 않고 실패시킨다(파일·히스토리 보존 → 재시도 가능).
                    if not _move_to_trash(target):
                        raise OSError(f"Could not move file to recycle bin: {target}")
                    deleted_file = True
                    _forget_index_paths(session_context, [target])
            removed = session_context.result_store.remove_item(item, deleted=True)
            if removed is None:
                raise FileNotFoundError("History item not found")
            return removed, deleted_file, file_path

        try:
            removed, deleted_file, file_path = await run_in_thread(_delete_item)
            removed_payload = session_context.result_store.viewer_removed_payload(removed)
            await broadcast_json(clients, removed_payload)
            await broadcast_json(clients, session_context.auto_save_state_payload())
            return {
                "ok": True,
                "deleted": True,
                "rel_path": removed.rel_path,
                "history_id": removed.history_id,
                "file_path": file_path,
                "deleted_file": deleted_file,
                "trashed": deleted_file,
                "total": removed_payload["total"],
                "remaining": session_context.result_store.unsaved_history_count(),
            }
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def _prompt_swap_response(req: Request, *, apply: bool):
        try:
            payload = await req.json()
            result = await run_in_thread(lambda: _img2img_prompt_swap(session_context, payload, apply=apply))
        except _Img2ImgSwapConflict as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        except (ValueError, TypeError, KeyError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if apply:
            await broadcast_json(clients, result["state"])
        return result

    @app.post("/api/img2img/prompt-swap/preview")
    async def api_img2img_prompt_swap_preview(req: Request):
        return await _prompt_swap_response(req, apply=False)

    @app.post("/api/img2img/prompt-swap/apply")
    async def api_img2img_prompt_swap_apply(req: Request):
        return await _prompt_swap_response(req, apply=True)

    @app.post("/api/img2img/restore-prompts")
    async def api_img2img_restore_prompts(req: Request):
        """열려 있는 인페인트/img2img 세션에 **프롬프트만** 다른 출처에서 되살린다.

        제보(2026-09-10): 포토샵 등으로 고쳐 EXIF 가 사라진 그림을 들여와 인페인트하면
        캐릭터·메인 프롬프트가 비어 있다. 세션은 "그 그림의 캐릭터만" 쓰므로 빈 것이
        의도된 동작이고, 사용자가 출처를 직접 지목하는 길이 없던 것이 문제였다.

        두 갈래를 받는다:
          - JSON  `{path|file_path|source, label}` : 히스토리/디스크 이미지
          - 이미지 바이트                          : EXIF 가 살아 있는 파일 업로드

        ⚠️ 그림·마스크·캔버스는 건드리지 않는다. 세션 자체를 다시 열면 사용자가 잡아 둔
           마스크와 배치가 날아간다 - 그래서 `open_...` 이 아니라 `set_param` 을 쓴다.
        """
        if not session_context.img2img_session.get("active"):
            return JSONResponse({"error": "열려 있는 인페인트 세션이 없습니다"}, status_code=409)

        content_type = (req.headers.get("content-type") or "").lower()
        body = await req.body()
        # 2단계: 대화상자에서 고른 뒤에는 **쥐고 있던 것**에 scope 만 얹어 적용한다
        # (그림을 다시 나르지 않는다).
        if str(req.query_params.get("pending") or "").strip().lower() in {"1", "true", "yes"}:
            pending = session_context.img2img_session.get("_restore_pending")
            if not isinstance(pending, dict):
                return JSONResponse({"error": "고른 이미지가 만료됐습니다. 다시 골라 주세요"},
                                    status_code=409)
            scope = str(req.query_params.get("scope") or "both").strip().lower()
            pending = dict(pending)
            pending["scope"] = scope if scope in {"main", "characters", "both"} else "both"

            def _apply_pending():
                from core.headless_img2img_service import HeadlessImg2ImgService

                return HeadlessImg2ImgService(session_context).set_param("restore_prompts", pending)

            state = await run_in_thread(_apply_pending)
            session_context.img2img_session.pop("_restore_pending", None)
            if state:
                await broadcast_json(clients, state)
            return {"ok": True, "state": state}
        if not body:
            return JSONResponse({"error": "No data"}, status_code=400)

        def _from_image_bytes(image_bytes: bytes, label: str) -> dict[str, Any]:
            # 세션을 열 때와 **같은 추출기**를 쓴다(두 길이 갈리지 않게).
            from utils.image_info import character_prompts_from_embedded, extract_embedded_metadata

            embedded = extract_embedded_metadata(image_bytes) or {}
            prompt_ctx: dict[str, Any] = {}
            if str(embedded.get("prompt") or ""):
                prompt_ctx["main_prompt"] = str(embedded.get("prompt") or "")
            slots = character_prompts_from_embedded(embedded)
            if slots:
                prompt_ctx["character_prompts"] = slots
            return {"prompt_context": prompt_ctx, "generation_params": {}, "label": label}

        try:
            if "application/json" in content_type:
                payload = json.loads(body.decode("utf-8"))
                if not isinstance(payload, dict):
                    return JSONResponse({"error": "Invalid payload"}, status_code=400)

                def _resolve():
                    _png, label, params, prompt_ctx = resolve_result_image_action_source(
                        session_context, payload)
                    return {"prompt_context": dict(prompt_ctx or {}),
                            "generation_params": dict(params or {}),
                            "label": str(payload.get("label") or label or "")}

                value = await run_in_thread(_resolve)
            else:
                if len(body) > 64 * 1024 * 1024:
                    return JSONResponse({"error": "Image is too large"}, status_code=413)
                label = (req.query_params.get("label") or "Uploaded Image")[:120]
                value = await run_in_thread(_from_image_bytes, body, label)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

        # 이미지를 먼저 고르고, **무엇을 복원할지는 그 뒤에 묻는다**(사용자 지정 2026-09-10).
        # 그래서 고른 직후에는 적용하지 않고 내용만 돌려준다 - 대화상자가 없는 선택지를
        # 내밀지 않도록.
        probe = str(req.query_params.get("probe") or "").strip().lower() in {"1", "true", "yes"}
        scope = str(req.query_params.get("scope") or "").strip().lower()
        if scope in {"main", "characters", "both"}:
            value["scope"] = scope

        def _service():
            from core.headless_img2img_service import HeadlessImg2ImgService

            return HeadlessImg2ImgService(session_context)

        if probe:
            found = await run_in_thread(lambda: _service().preview_restore_source(value))
            # ⚠️ 고른 것을 **서버가 쥐고 있는다.** 브라우저로 돌려보냈다가 되받으면
            #    업로드한 그림을 두 번 나르고(수 MB), 히스토리 갈래는 값이 왕복하는
            #    사이에 바뀔 수 있다. module_state 는 키를 골라 담으므로 이 키는 새지 않는다.
            session_context.img2img_session["_restore_pending"] = value
            return {"ok": True, "probe": True, "found": found}

        state = await run_in_thread(lambda: _service().set_param("restore_prompts", value))
        if state:
            await broadcast_json(clients, state)
        return {"ok": True, "state": state}

    @app.post("/api/img2img/layer")
    async def api_img2img_add_layer(req: Request):
        """열려 있는 V5 인페인트 캔버스에 이미지를 **레이어로** 올린다(사용자 지정 2026-10-03).

        두 갈래를 받는다:
          - JSON  `{path|source, label}` : 히스토리/결과 이미지(끌어다 놓기 · 고르기)
          - 이미지 바이트                : 파일 열기 · 바탕화면에서 끌어다 놓기

        ⚠️ WS 로 나르지 않는다. 그림은 수 MB 라 `set_module_param` 한 통에 싣기엔 크고,
           캔버스 마스크(`mask_png`)처럼 작게 줄일 수도 없다. 상태는 여기서 방송한다 -
           다른 탭과 분리창도 같은 레이어 목록을 본다.
        """
        if not session_context.img2img_session.get("active"):
            return JSONResponse({"error": "열려 있는 인페인트 세션이 없습니다"}, status_code=409)
        # 어느 세션에 올리는가. 화면이 보낸 창 번호가 없으면 **요청이 도착한 순간**의 세션이다 -
        # 본문을 받고 그림을 푸는 사이에 세션이 바뀌면 넣지 않는다(Codex 리뷰 2026-10-03 HIGH).
        window_id = (req.query_params.get("window") or "").strip() or session_context.img2img_session.get("window_id")
        content_type = (req.headers.get("content-type") or "").lower()
        body = await req.body()
        if not body:
            return JSONResponse({"error": "No data"}, status_code=400)
        if len(body) > 64 * 1024 * 1024:
            return JSONResponse({"error": "Image is too large"}, status_code=413)
        try:
            if "application/json" in content_type:
                payload = json.loads(body.decode("utf-8"))
                if not isinstance(payload, dict):
                    return JSONResponse({"error": "Invalid payload"}, status_code=400)

                def _resolve():
                    png, label, _params, _ctx = resolve_result_image_action_source(session_context, payload)
                    return png, str(payload.get("label") or label or "")

                image_bytes, label = await run_in_thread(_resolve)
            else:
                image_bytes = body
                label = (req.query_params.get("label") or "")[:120]
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

        # 캐시(디코드한 레이어 · 베이스)를 쥔 **같은 서비스**를 쓴다 - 새로 만들면
        # 첫 합성이 모든 레이어를 다시 푼다.
        from core.headless_img2img_service import LayerSessionChanged

        service = session_context._img2img_service()
        try:
            # 느린 일(디코드 · 축소 · PNG · 썸네일)만 워커에서. 세션에 넣는 것은 **이벤트 루프**
            # 에서 한다 - WS 명령과 같은 줄에 서야 동시 업로드 · 삭제와 엉키지 않는다.
            prepared = await run_in_thread(lambda: service.prepare_layer(image_bytes, name=label))
            state = service.insert_layer(prepared, window_id=window_id)
        except LayerSessionChanged as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        except RuntimeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if state:
            await broadcast_json(clients, state)
        return {"ok": True, "state": state}

    @app.post("/api/image-action/{action}")
    async def api_image_action(action: str, req: Request):
        action = (action or "").strip().lower()
        if action not in {"img2img", "inpaint", "vibe", "character_reference", "danbooru"}:
            return JSONResponse({"error": "Unsupported action"}, status_code=400)
        image_bytes = await req.body()
        if not image_bytes:
            return JSONResponse({"error": "No image data"}, status_code=400)
        if len(image_bytes) > 64 * 1024 * 1024:
            return JSONResponse({"error": "Image is too large"}, status_code=413)
        label = (req.query_params.get("label") or "Input Image")[:120]
        try:
            if action in {"img2img", "inpaint"}:
                if session_context.get_api_mode() != "NAI":
                    return JSONResponse({"error": "Img2Img/Inpaint is available in NAI mode only"}, status_code=403)

                def _open_img2img_with_embedded_prompt():
                    # Carry the image's OWN embedded NAI prompt/negative into the
                    # img2img/inpaint window so external images don't lose their prompt
                    # when sent here. Falls back to the current prompt box when the
                    # image has no embedded metadata. Extraction (stealth-PNG scan) runs
                    # inside this worker thread so it never blocks the event loop.
                    seed_prompt_ctx = None
                    seed_gen_params = None
                    try:
                        from utils.image_info import extract_embedded_metadata

                        embedded = extract_embedded_metadata(image_bytes)
                        if embedded:
                            embedded_prompt = str(embedded.get("prompt") or "")
                            embedded_negative = str(
                                embedded.get("negative") or embedded.get("uc") or ""
                            )
                            from core.nai_model_contract import nai_key_from_metadata

                            embedded_model = nai_key_from_metadata(
                                embedded.get("model") or embedded.get("model_name"),
                                " ".join(str(embedded.get(key) or "")
                                         for key in ("Source", "source", "model_hash")),
                            )
                            if embedded_model:
                                seed_gen_params = {"model": embedded_model}
                            if embedded_prompt:
                                seed_prompt_ctx = {"main_prompt": embedded_prompt}
                            if embedded_negative:
                                seed_gen_params = dict(seed_gen_params or {})
                                seed_gen_params["negative_prompt"] = embedded_negative
                            # ⚠️ **캐릭터도 넘긴다.** 예전에는 프롬프트/네거티브만 넘겨서
                            #    V5 가상 캐릭터 퀵 프롬프트가 늘 비어 있었다(사용자 제보
                            #    2026-08-26). 조립은 WS 경로와 **같은 함수**가 한다 -
                            #    여기서 손으로 짜다가 두 길이 갈렸다(Codex 리뷰).
                            from utils.image_info import character_prompts_from_embedded

                            slots = character_prompts_from_embedded(embedded)
                            if slots:
                                seed_prompt_ctx = dict(seed_prompt_ctx or {})
                                seed_prompt_ctx["character_prompts"] = slots
                    except Exception:
                        pass
                    return session_context.open_img2img_session_from_bytes(
                        image_bytes,
                        label=label,
                        mode=action,
                        generation_params=seed_gen_params,
                        prompt_context=seed_prompt_ctx,
                    )

                state = await run_in_thread(_open_img2img_with_embedded_prompt)
                # 캐릭터 에셋 액자 맞추기: 저장 전에 **고정 크기 캔버스**로 먼저 맞춘다
                # (사용자 지정 2026-08-31 - 가로 이미지를 그대로 저장해 오작동했다).
                # 크기는 질의로 받는다 - 여기서 704x1344 를 박으면 다른 규격이
                # 생겼을 때 두 곳이 갈린다.
                purpose = (req.query_params.get("purpose") or "").strip()
                canvas = (req.query_params.get("canvas") or "").strip()
                if action == "inpaint" and canvas:
                    def _frame():
                        from core.headless_img2img_service import HeadlessImg2ImgService

                        service = HeadlessImg2ImgService(session_context)
                        # 연 뒤 여기 오기 전에 닫혔으면 빈 세션에 값을 적지 않는다(Codex 조사 2026-11-14 F3).
                        if not session_context.img2img_session.get("active"):
                            return service.module_state()
                        # ⚠️ **크기를 바꾸기 전에** 적는다. `set_param` 이 돌려주는
                        #    상태는 그 시점에 만들어지므로, 뒤에 적으면 화면까지
                        #    안 실려 저장 버튼이 안 뜬다(실측으로 잡았다).
                        if purpose:
                            session_context.img2img_session["canvas_purpose"] = purpose
                        framed = service.set_param("canvas_size", canvas)
                        return framed or service.module_state()

                    state = await run_in_thread(_frame)
                # 진입점이 둘이다(WS 우클릭 · 여기 HTTP 업로드) - **같은 함수**를 쓴다.
                from app.backend.server.result_commands import stop_loops_for_inpaint

                await stop_loops_for_inpaint(session_context, clients)
                await broadcast_json(clients, state)
                return {
                    "ok": True,
                    "action": action,
                    "state": state,
                    "message": f"{'Inpaint' if action == 'inpaint' else 'Img2Img'} session ready",
                }
            if action == "vibe":
                if session_context.get_api_mode() != "NAI":
                    return JSONResponse({"error": "Vibe Transfer is available in NAI mode only"}, status_code=403)
                module_state = await run_in_thread(
                    session_context.set_module_param,
                    "vibe_transfer",
                    "upload_image",
                    base64.b64encode(image_bytes).decode("ascii"),
                )
                module_state, message = _image_action_result(module_state, "Vibe Transfer image added")
                if isinstance(module_state, dict):
                    await broadcast_json(clients, module_state)
                return {
                    "ok": True,
                    "action": action,
                    "state": module_state,
                    "message": message,
                }
            if action == "character_reference":
                if session_context.get_api_mode() != "NAI":
                    return JSONResponse({"error": "Character Reference is available in NAI mode only"}, status_code=403)
                # Character Reference only applies to models whose shared contract
                # declares v4.5 compatibility. Refuse unsupported profiles instead of
                # silently appending a frame the panel cannot apply.
                if not session_context._is_naid45_model():
                    return JSONResponse(
                        {"error": "Character Reference requires a v4.5-compatible NAI model"},
                        status_code=403,
                    )
                module_state = await run_in_thread(
                    session_context.set_module_param,
                    "character_reference",
                    "upload_image",
                    base64.b64encode(image_bytes).decode("ascii"),
                )
                module_state, message = _image_action_result(module_state, "Character Reference image added")
                if isinstance(module_state, dict):
                    await broadcast_json(clients, module_state)
                return {
                    "ok": True,
                    "action": action,
                    "state": module_state,
                    "message": message,
                }
        except Exception as exc:
            return JSONResponse({"error": f"Image action failed: {exc}"}, status_code=500)
        return JSONResponse({
            "error": "Danbooru image analysis from uploads is not supported. Use the Danbooru browser by post ID or URL.",
            "runtime": "web",
        }, status_code=400)

    @app.post("/api/image/insert-history")
    async def api_image_insert_history(req: Request):
        # Insert an external image into the result history WITHOUT a prompt so it can be
        # fed to Grok I2I/I2V (and NAI Img2Img/Inpaint/Vibe) by right-click. Mode-agnostic.
        image_bytes = await req.body()
        if not image_bytes:
            return JSONResponse({"error": "No image data"}, status_code=400)
        if len(image_bytes) > 64 * 1024 * 1024:
            return JSONResponse({"error": "Image is too large"}, status_code=413)
        label = (req.query_params.get("label") or "Imported Image")[:120]
        from app.backend.server.websocket_broadcast import broadcast_image

        try:
            stored, message = await run_in_thread(
                insert_external_image_to_history,
                session_context,
                image_bytes,
                label,
            )
        except Exception as exc:
            return JSONResponse({"error": f"Insert failed: {exc}"}, status_code=400)

        await broadcast_image(clients, stored.item.webp_bytes, stored.image_meta)
        await broadcast_json(clients, session_context.result_store.viewer_new_image_payload(stored.item))
        for evicted in stored.evicted_payloads:
            await broadcast_json(clients, evicted)
        try:
            await broadcast_json(clients, session_context.auto_save_state_payload())
        except Exception:
            pass
        return {
            "ok": True,
            "message": message,
            "history_id": stored.item.history_id,
            "rel_path": stored.item.rel_path,
        }
