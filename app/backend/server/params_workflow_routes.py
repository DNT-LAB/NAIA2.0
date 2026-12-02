from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.backend.server.search_runtime import (
    install_custom_parquet_frame,
    merge_base_frame,
    normalize_custom_parquet_frame,
    pool_provenance,
)
from core import comfyui_basic_profiles, comfyui_workflow_slots
from core.custom_parquet_library import merge_recipe
from core.web_session_context import WebSessionContext


REMOTE_RESOLUTION_MODES = ("NAI", "WEBUI", "COMFYUI")
AsyncRunner = Callable[..., Awaitable[Any]]
JsonBroadcaster = Callable[[set[Any], dict[str, Any]], Awaitable[None]]


def _normalize_remote_mode(context: WebSessionContext, mode: str | None = None) -> str:
    normalized = str(mode or context.get_api_mode() or "NAI").strip().upper()
    return normalized if normalized in REMOTE_RESOLUTION_MODES else "NAI"


def _default_resolutions_for_mode(mode: str) -> list[str]:
    # COMFYUI/ANIMA defaults to the 1MP band (1024x1024 .. 832x1216 .. 1216x832), same as
    # NAI/WEBUI. The full ANIMA range (512..1792) is opt-in via the Res Preset bands
    # (draft/compact/standard/hd/.../max) or by adding entries in Manage Resolution, so a
    # fresh COMFYUI session no longer lists every 512..1536 resolution by default.
    from core.resolution_utils import STANDARD_1MP_RESOLUTION_LABELS

    return list(STANDARD_1MP_RESOLUTION_LABELS)


def _resolution_store_path(context: WebSessionContext) -> Path:
    return context._save_path("resolutions.json")


def _load_resolutions_by_mode(context: WebSessionContext) -> dict[str, list[str]]:
    # SSOT: 파싱/폴백(레거시 list·"resolutions" 키 포함)은 세션 상태 서비스의
    # resolution_options_for_mode가 담당한다 — 스키마 페이로드·Auto Gen reroll과
    # 동일한 해석을 보장.
    return {mode: list(context.resolution_options_for_mode(mode)) for mode in REMOTE_RESOLUTION_MODES}


def _write_resolutions_by_mode(context: WebSessionContext, mode_map: dict[str, list[str]]) -> None:
    path = _resolution_store_path(context)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(mode_map, ensure_ascii=False, indent=2), encoding="utf-8")


def _parse_resolution_pair(value: Any) -> tuple[int, int] | None:
    match = re.search(r"(\d+)\s*x\s*(\d+)", str(value or ""), flags=re.IGNORECASE)
    if not match:
        return None
    width = int(match.group(1))
    height = int(match.group(2))
    if width <= 0 or height <= 0:
        return None
    return width, height


def _resolution_multiple_for_mode(mode: str) -> int:
    return 64 if mode == "NAI" else 8


def _normalize_resolution_items_for_save(raw_items: Any, mode: str) -> list[str]:
    if not isinstance(raw_items, list):
        raise ValueError("resolutions must be a list")
    multiple = _resolution_multiple_for_mode(mode)
    normalized: list[str] = []
    seen = set()
    for item in raw_items:
        pair = _parse_resolution_pair(item)
        if not pair:
            raise ValueError(f"invalid resolution: {item}")
        width, height = pair
        if width > 8192 or height > 8192:
            raise ValueError("width and height must be 8192 or less")
        if width % multiple != 0 or height % multiple != 0:
            raise ValueError(f"width and height must be multiples of {multiple}")
        label = f"{width} x {height}"
        if label in seen:
            continue
        seen.add(label)
        normalized.append(label)
    if not normalized:
        raise ValueError("resolution list cannot be empty")
    return normalized


def _resolution_manager_state(context: WebSessionContext, mode: str | None = None) -> dict[str, Any]:
    normalized_mode = _normalize_remote_mode(context, mode)
    resolutions = list(_load_resolutions_by_mode(context).get(normalized_mode) or _default_resolutions_for_mode(normalized_mode))
    current = str(context.remote_params.get("resolution") or "").strip()
    if current not in resolutions:
        current = resolutions[0] if resolutions else ""
    return {
        "ok": True,
        "api_mode": normalized_mode,
        "multiple": _resolution_multiple_for_mode(normalized_mode),
        "max_value": 8192,
        "warning_pixel_area": 1024 * 1024,
        "defaults": _default_resolutions_for_mode(normalized_mode),
        "resolutions": resolutions,
        "current_resolution": current,
    }


def _save_resolution_manager_state(context: WebSessionContext, mode: str, raw_items: Any) -> dict[str, Any]:
    normalized_mode = _normalize_remote_mode(context, mode)
    cleaned = _normalize_resolution_items_for_save(raw_items, normalized_mode)
    mode_map = _load_resolutions_by_mode(context)
    mode_map[normalized_mode] = cleaned
    _write_resolutions_by_mode(context, mode_map)
    if normalized_mode == context.get_api_mode():
        # options_resolution은 더 이상 remote_params에 기록하지 않는다 — 스키마
        # 페이로드가 매번 resolutions.json을 재해석하므로(스테일 방지) 여기서는
        # 현재 해상도가 목록을 벗어났을 때의 보정과 브로드캐스트만 수행한다.
        context.remote_params.pop("options_resolution", None)
        if str(context.remote_params.get("resolution") or "") not in cleaned:
            # ⚠️ `remote_params` 를 **직접** 쓰면 width/height 가 낡은 채 남아 라벨과
            #    갈린다(하류는 치수를 먼저 본다). `set_param` 이 둘을 함께 옮긴다 -
            #    해상도를 쓰는 자리가 둘이었고 이쪽만 새고 있었다.
            context.set_param("resolution", cleaned[0])
        context.publish("remote_params_changed", context.generation_param_schema_payload())
    return _resolution_manager_state(context, normalized_mode)


def _comfyui_workflow_state_payload(context: WebSessionContext) -> dict[str, Any]:
    has_custom = bool(context.remote_params.get("comfyui_workflow_has_custom", False))
    workflow_type = context.remote_params.get("comfyui_workflow_type")
    workflow_type_text = str(workflow_type or "").strip().lower()
    is_bypass = workflow_type_text in {"bypass", "free"}
    workflow_label = str(
        context.remote_params.get("comfyui_workflow_label")
        or ("Bypass Workflow" if is_bypass else ("Custom Workflow" if has_custom else "Basic Workflow"))
    )
    return {
        "type": "comfyui_workflow_state",
        "has_custom": has_custom,
        "workflow_label": workflow_label,
        "workflow_type": "bypass" if is_bypass else workflow_type,
        "model_compat": context.remote_params.get("comfyui_workflow_model_compat"),
        "locked_loader_class": context.remote_params.get("comfyui_workflow_locked_loader_class"),
        "locked_model_display": context.remote_params.get("comfyui_workflow_locked_model_display"),
        # 모드(Custom · Bypass)마다 마지막으로 쓴 워크플로 - 화면이 [되살리기] 를 그린다(core/comfyui_workflow_slots.py).
        "workflow_mode": "bypass" if (has_custom and is_bypass) else ("custom" if has_custom else "basic"),
        "slots": comfyui_workflow_slots.slots_summary(context),
        # 기본 워크플로의 두 얼굴(기본 · Turbo)과 각 값 요약 - 메뉴의 [Turbo] 와 두 줄 요약(core/comfyui_basic_profiles.py).
        "basic_profiles": comfyui_basic_profiles.summary(context),
    }


def _workflow_file_name(req: Request) -> str | None:
    """업로드한 파일 이름(기억 칸 표시용) - 화면이 X-NAIA-Workflow-Name 에 encodeURIComponent 로 싣는다."""
    from urllib.parse import unquote

    raw = str(req.headers.get("x-naia-workflow-name") or "").strip()
    if not raw:
        return None
    name = Path(unquote(raw)).name.strip()
    return name[:200] or None


def _extract_comfyui_workflow_metadata_from_image(image_bytes: bytes) -> dict[str, Any]:
    from utils.comfyui_png_metadata import extract_comfyui_workflow_metadata_from_upload_bytes

    if not image_bytes:
        raise ValueError("Workflow upload payload is empty")
    if len(image_bytes) > 64 * 1024 * 1024:
        raise ValueError("Workflow upload is too large")
    info = extract_comfyui_workflow_metadata_from_upload_bytes(image_bytes)
    workflow_text = info.get("workflow") or info.get("workflow_api")
    prompt_text = info.get("prompt") or info.get("workflow_api")
    if not workflow_text or not prompt_text:
        raise ValueError("Image does not include ComfyUI workflow metadata")
    try:
        workflow = json.loads(workflow_text) if isinstance(workflow_text, str) else workflow_text
        prompt_api = json.loads(prompt_text) if isinstance(prompt_text, str) else prompt_text
    except Exception as exc:
        raise ValueError(f"ComfyUI workflow metadata is invalid: {exc}") from exc
    if not isinstance(workflow, dict) or not isinstance(prompt_api, dict):
        raise ValueError("ComfyUI workflow metadata is invalid")
    return {
        "workflow": prompt_api if "nodes" in workflow else workflow,
        "workflow_ui": workflow if "nodes" in workflow else None,
        "metadata": info,
    }


def _apply_comfyui_workflow_metadata(
    context: WebSessionContext,
    metadata: dict[str, Any] | None,
    *,
    workflow_mode: str = "custom",
    file_name: str | None = None,
) -> dict[str, Any]:
    from core.comfyui_workflow_manager import ComfyUIWorkflowManager

    metadata = metadata or {}
    raw_metadata = metadata.get("metadata")
    if not isinstance(raw_metadata, dict):
        raise ValueError("ComfyUI workflow metadata is invalid")

    manager = ComfyUIWorkflowManager()
    analysis = manager.analyze_workflow_for_ui(raw_metadata, workflow_mode=workflow_mode)
    if not analysis.get("success"):
        raise ValueError(str(analysis.get("error_message") or "ComfyUI workflow validation failed"))
    if not manager.load_workflow_from_metadata(raw_metadata, workflow_mode=workflow_mode):
        raise ValueError("ComfyUI workflow could not be loaded")

    node_map = manager.user_workflow_node_map or {}
    workflow = manager.user_workflow
    if not isinstance(workflow, dict):
        raise ValueError("ComfyUI workflow metadata is invalid")
    workflow_type = node_map.get("workflow_type")
    is_bypass = str(workflow_type or "").strip().lower() in {"bypass", "free"}
    with _workflow_switch_lock(context):
        # 덮어쓰기 전에 지금 것을 그 모드 칸에 - Custom 을 쓰다 Bypass 를 올려도 Custom 이 남는다.
        comfyui_workflow_slots.remember(context, strict=True)
        # Turbo 인 채 Custom · Bypass 로 가면 그쪽 값이 다음 '기본' 때 Turbo 칸에 들어간다 - 먼저 기본으로(Codex 리뷰 #3).
        comfyui_basic_profiles.leave_turbo(context)
        _set_active_workflow(context, workflow, manager.user_workflow_ui, node_map, is_bypass, workflow_type)
        # ⚠️ 순서: 지금 워크플로(app_settings)를 **먼저** 디스크에 쓰고 칸을 나중에 쓴다. 거꾸로면 그 사이에 끊겼을 때
        #    칸(새 B)이 지금 것(옛 A)보다 새것이 되고, 켠 뒤 첫 전환이 A 를 칸에 넣어 B 를 지운다(Codex 재리뷰 #3).
        _save_remote_ui_state(context)
        comfyui_workflow_slots.remember(context, file_name=file_name)
        return _comfyui_workflow_changed_response(context, saved=True)


def _workflow_switch_lock(context: WebSessionContext):
    """지금 워크플로를 바꾸는 일(기억 칸 읽고-고쳐-쓰기 포함)을 API 모드 전환 · 프리셋 적용과 한 줄로 세운다(리뷰 #1 · #4)."""
    from core.headless_random_prompt_service import pipeline_swap_lock

    return pipeline_swap_lock(context)


def _set_active_workflow(
    context: WebSessionContext,
    workflow: dict[str, Any],
    workflow_ui: Any,
    node_map: dict[str, Any],
    is_bypass: bool,
    workflow_type: Any,
) -> None:
    context.remote_params["comfyui_workflow"] = workflow
    context.remote_params["_comfyui_workflow_ui"] = workflow_ui
    context.remote_params["comfyui_workflow_has_custom"] = True
    context.remote_params["comfyui_workflow_label"] = "Bypass Workflow" if is_bypass else "Custom Workflow"
    context.remote_params["comfyui_workflow_type"] = "bypass" if is_bypass else workflow_type
    context.remote_params["comfyui_workflow_model_compat"] = node_map.get("model_compat")
    context.remote_params["comfyui_workflow_node_map"] = dict(node_map)
    context.remote_params["comfyui_workflow_locked_loader_class"] = node_map.get("locked_loader_class")
    context.remote_params["comfyui_workflow_locked_model_display"] = node_map.get("locked_model_display")


def _save_remote_ui_state(context: WebSessionContext) -> None:
    # 재시작 뒤에도 지금 모드가 남게 바로 저장한다(전엔 다음 이미지 저장 때까지 디스크에 없었다).
    try:
        context.save_remote_ui_state()
    except Exception as exc:  # noqa: BLE001 - 저장 실패가 전환을 되돌리면 안 된다
        print(f"[warn] remote ui state save failed after workflow switch: {exc}", flush=True)


def _comfyui_workflow_changed_response(context: WebSessionContext, *, saved: bool = False) -> dict[str, Any]:
    if not saved:
        _save_remote_ui_state(context)
    context.publish("comfyui_workflow_changed", _comfyui_workflow_state_payload(context))
    return {
        "ok": True,
        "workflow": _comfyui_workflow_state_payload(context),
        "params": context.generation_param_schema_payload(),
    }


def _restore_comfyui_workflow(context: WebSessionContext, kind: str) -> dict[str, Any]:
    """그 모드(custom · bypass)에서 마지막으로 쓴 워크플로를 지금 자리에 되살린다."""
    kind = str(kind or "").strip().lower()
    if kind == "free":
        kind = "bypass"
    if kind not in comfyui_workflow_slots.SLOT_KINDS:
        raise ValueError(f"Unknown workflow mode: {kind}")
    with _workflow_switch_lock(context):
        # 다른 창이 그새 NAI 로 바꿨으면 NAI 판에 ComfyUI 워크플로를 쓰게 된다 - 잠금 안에서 본다(리뷰 #4).
        if str(context.get_api_mode() or "").upper() != "COMFYUI":
            raise ValueError("ComfyUI mode is required")
        entry = comfyui_workflow_slots.load_slots(context).get(kind)
        if entry is None:
            raise LookupError(f"No remembered {kind} workflow")
        comfyui_workflow_slots.remember(context, strict=True)
        comfyui_basic_profiles.leave_turbo(context)  # 업로드와 같다(Codex 리뷰 #3)
        comfyui_workflow_slots.apply_entry(context.remote_params, entry)
        return _comfyui_workflow_changed_response(context)


def _clear_comfyui_workflow(context: WebSessionContext) -> dict[str, Any]:
    with _workflow_switch_lock(context):
        # 지우기 전에 지금 것을 그 모드 칸에 - 기본으로 갔다 돌아와도 되살릴 수 있다. 못 쓰면 지우지 않는다(리뷰 #2).
        comfyui_workflow_slots.remember(context, strict=True)
        # Turbo 였으면 Turbo 값을 칸에 넣고 Turbo 를 누르기 직전의 기본 값을 되살린다. ComfyUI 판일 때만 -
        # 다른 모드 판에 ComfyUI 모델 · 샘플러를 쓰면 안 된다.
        comfyui_basic_profiles.leave_turbo(context)
        return _clear_active_workflow(context)


def _is_comfyui_mode(context: WebSessionContext) -> bool:
    return str(context.get_api_mode() or "").upper() == "COMFYUI"


def _comfyui_model_options(context: WebSessionContext) -> list[str]:
    cache = getattr(context, "remote_option_cache", None)
    options = (cache or {}).get("COMFYUI") if isinstance(cache, dict) else None
    return list((options or {}).get("options_model") or [])


def _resolve_turbo_model(context: WebSessionContext) -> str | None:
    """서버 모델 목록에서 가장 높은 anima-turbo. 받아 둔 목록에 없으면 한 번 새로 받는다(방금 깐 모델)."""
    model = comfyui_basic_profiles.pick_turbo_model(_comfyui_model_options(context))
    if model:
        return model
    try:
        context.refresh_api_options("COMFYUI")
    except Exception as exc:  # noqa: BLE001 - 못 받으면 '모델 없음' 으로 안내한다
        print(f"[warn] comfyui model list refresh failed for turbo: {exc}", flush=True)
        return None
    return comfyui_basic_profiles.pick_turbo_model(_comfyui_model_options(context))


def _switch_comfyui_turbo(context: WebSessionContext) -> dict[str, Any]:
    """기본(내장 ANIMA) 워크플로로 가면서 Turbo 값을 넣는다. Turbo 모델이 없으면 아무것도 안 바꾼다."""
    if not _is_comfyui_mode(context):
        raise ValueError("ComfyUI mode is required")
    model = _resolve_turbo_model(context)  # 네트워크 - 잠금 밖에서
    if not model:
        raise LookupError("anima-turbo 모델이 없습니다")
    with _workflow_switch_lock(context):
        if not _is_comfyui_mode(context):
            raise ValueError("ComfyUI mode is required")
        # 커스텀 · Bypass 를 쓰던 중이면 그 워크플로를 칸에 넣는다(기본 전환과 같다). 못 쓰면 멈춘다.
        comfyui_workflow_slots.remember(context, strict=True)
        comfyui_basic_profiles.switch(context, "turbo", turbo_model=model)
        return _clear_active_workflow(context)


def _clear_active_workflow(context: WebSessionContext) -> dict[str, Any]:
    for key in (
        "comfyui_workflow",
        "_comfyui_workflow_ui",
        "comfyui_workflow_has_custom",
        "comfyui_workflow_label",
        "comfyui_workflow_type",
        "comfyui_workflow_model_compat",
        "comfyui_workflow_node_map",
        "comfyui_workflow_locked_loader_class",
        "comfyui_workflow_locked_model_display",
    ):
        context.remote_params.pop(key, None)
    return _comfyui_workflow_changed_response(context)


def _uploaded_recipe(content: bytes, filename: str) -> dict[str, Any]:
    """업로드한 파일의 출처 - 그 파일이 명함을 품고 있으면 그대로 이어받는다."""
    recipe = None
    try:
        import json

        import pyarrow as pa
        import pyarrow.parquet as pq
        from core.custom_parquet_library import NAIA_META_KEY

        raw = (pq.read_schema(pa.BufferReader(content)).metadata or {}).get(NAIA_META_KEY)
        if raw:
            recipe = (json.loads(raw.decode("utf-8")) or {}).get("recipe")
    except Exception:
        recipe = None
    return {"source": "file", "name": filename, "recipe": recipe, "uploaded": True}


def _apply_uploaded_search_parquet(context: WebSessionContext, content: bytes, action: str, filename: str) -> dict[str, Any]:
    if action not in {"load", "merge"}:
        raise ValueError("action must be load or merge")
    safe_filename = Path(str(filename or "uploaded.parquet")).name
    if not safe_filename.lower().endswith(".parquet"):
        raise ValueError("Only .parquet files are supported")
    if not content:
        raise ValueError("Uploaded parquet is empty")

    import pandas as pd
    from core.parquet_chunk_loader import read_parquet_chunked, make_search_load_progress

    # Chunked read of the uploaded bytes + progress broadcast (Tag/Tag-Filter lock
    # + '풀 로딩 N%'), matching the saved load/merge path.
    progress, done = make_search_load_progress(context)
    try:
        uploaded = normalize_custom_parquet_frame(read_parquet_chunked(content, progress=progress))
        frame = uploaded
        provenance = _uploaded_recipe(content, safe_filename)
        if action == "merge":
            # 진입점 둘(목록 합치기 · 업로드 합치기)이 같은 기준을 써야 한다 - merge_base_frame 참조.
            current = merge_base_frame(context)
            if current is not None and not current.empty:
                frame = normalize_custom_parquet_frame(pd.concat([current, uploaded], ignore_index=True))
                provenance = merge_recipe(pool_provenance(context), provenance)
        install_custom_parquet_frame(context, frame, provenance=provenance)
    finally:
        done()
    # runner 는 install_custom_parquet_frame 이 백그라운드로 복사한다(core/search_pool_writer.py).
    return {
        "ok": True,
        "action": action,
        "filename": safe_filename,
        "rows": int(len(uploaded)),
        "total": int(context.search_results.get_count()),
    }


def register_params_workflow_routes(
    app: FastAPI,
    session_context: WebSessionContext,
    *,
    run_in_thread: AsyncRunner,
    clients: set[Any],
    broadcast_json: JsonBroadcaster,
) -> None:
    @app.get("/api/resolutions")
    async def api_resolutions(mode: str = "", api_mode: str = ""):
        return _resolution_manager_state(session_context, mode or api_mode)

    @app.post("/api/resolutions")
    async def api_save_resolutions(req: Request):
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        try:
            result = await run_in_thread(
                _save_resolution_manager_state,
                session_context,
                payload.get("api_mode") or payload.get("mode"),
                payload.get("resolutions"),
            )
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        await broadcast_json(clients, session_context.generation_param_schema_payload())
        return result

    @app.post("/api/search/parquet/upload")
    async def api_search_parquet_upload(req: Request):
        action = str(req.query_params.get("action") or "").strip().lower()
        filename = str(req.query_params.get("filename") or "uploaded.parquet")
        content = await req.body()
        try:
            result = await run_in_thread(_apply_uploaded_search_parquet, session_context, content, action, filename)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"error": f"Parquet upload failed: {exc}"}, status_code=400)
        # Carry the pool-swap marker (loaded/merged) so the frontend auto re-applies
        # the tag filter to the new pool — same as the WS load_parquet/merge_parquet path.
        state = session_context.search_state_payload()
        if isinstance(state, dict):
            key = "merged" if action == "merge" else "loaded"
            state[key] = (result.get("filename") if isinstance(result, dict) else None) or True
        await broadcast_json(clients, state)
        return result

    @app.get("/api/comfyui/workflow/state")
    async def api_comfyui_workflow_state():
        return _comfyui_workflow_state_payload(session_context)

    @app.get("/api/comfyui/web")
    async def api_comfyui_web():
        from core.anima_engine import integration
        if integration.managed_selected(session_context):
            return JSONResponse({"ok": False, "code": "MANAGED_NO_WEB_UI", "error": "관리형 ANIMA 엔진은 ComfyUI 웹 화면을 열지 않습니다."}, status_code=404)
        url = str(session_context.secure_token_manager.get_token("comfyui_url") or "").strip()
        if not url:
            return JSONResponse({"ok": False, "error": "ComfyUI URL is not configured"}, status_code=404)
        if not url.startswith(("http://", "https://")):
            url = f"http://{url}"
        return RedirectResponse(url)

    @app.post("/api/comfyui/workflow/upload")
    async def api_comfyui_workflow_upload(req: Request):
        image_bytes = await req.body()
        try:
            metadata = await run_in_thread(_extract_comfyui_workflow_metadata_from_image, image_bytes)
            result = await run_in_thread(
                _apply_comfyui_workflow_metadata, session_context, metadata,
                workflow_mode="custom", file_name=_workflow_file_name(req),
            )
        except comfyui_workflow_slots.SlotSaveError as exc:
            return JSONResponse({"ok": False, "code": "SLOT_SAVE_FAILED", "error": str(exc)}, status_code=500)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        await broadcast_json(clients, result["workflow"])
        await broadcast_json(clients, result["params"])
        return result

    @app.post("/api/comfyui/workflow/bypass/upload")
    async def api_comfyui_workflow_bypass_upload(req: Request):
        image_bytes = await req.body()
        try:
            metadata = await run_in_thread(_extract_comfyui_workflow_metadata_from_image, image_bytes)
            result = await run_in_thread(
                _apply_comfyui_workflow_metadata, session_context, metadata,
                workflow_mode="bypass", file_name=_workflow_file_name(req),
            )
        except comfyui_workflow_slots.SlotSaveError as exc:
            return JSONResponse({"ok": False, "code": "SLOT_SAVE_FAILED", "error": str(exc)}, status_code=500)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        await broadcast_json(clients, result["workflow"])
        await broadcast_json(clients, result["params"])
        return result

    @app.post("/api/comfyui/workflow/free/upload")
    async def api_comfyui_workflow_free_upload(req: Request):
        return await api_comfyui_workflow_bypass_upload(req)

    @app.post("/api/comfyui/workflow/default")
    async def api_comfyui_workflow_default():
        try:
            result = await run_in_thread(_clear_comfyui_workflow, session_context)
        except (comfyui_workflow_slots.SlotSaveError, comfyui_basic_profiles.ProfileSaveError) as exc:
            return JSONResponse({"ok": False, "code": "SLOT_SAVE_FAILED", "error": str(exc)}, status_code=500)
        await broadcast_json(clients, result["workflow"])
        await broadcast_json(clients, result["params"])
        return result

    @app.post("/api/comfyui/workflow/turbo")
    async def api_comfyui_workflow_turbo():
        try:
            result = await run_in_thread(_switch_comfyui_turbo, session_context)
        except LookupError as exc:
            return JSONResponse({"ok": False, "code": "NO_TURBO_MODEL", "error": str(exc)}, status_code=404)
        except (comfyui_workflow_slots.SlotSaveError, comfyui_basic_profiles.ProfileSaveError) as exc:
            return JSONResponse({"ok": False, "code": "SLOT_SAVE_FAILED", "error": str(exc)}, status_code=500)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        await broadcast_json(clients, result["workflow"])
        await broadcast_json(clients, result["params"])
        return result

    @app.post("/api/comfyui/workflow/restore")
    async def api_comfyui_workflow_restore(req: Request):
        try:
            body = await req.json()
        except Exception:
            body = {}
        kind = body.get("mode") if isinstance(body, dict) else None
        try:
            result = await run_in_thread(_restore_comfyui_workflow, session_context, str(kind or ""))
        except LookupError as exc:
            return JSONResponse({"ok": False, "code": "NO_SLOT", "error": str(exc)}, status_code=404)
        except comfyui_workflow_slots.SlotSaveError as exc:
            return JSONResponse({"ok": False, "code": "SLOT_SAVE_FAILED", "error": str(exc)}, status_code=500)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        await broadcast_json(clients, result["workflow"])
        await broadcast_json(clients, result["params"])
        return result
