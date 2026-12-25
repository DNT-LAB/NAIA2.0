"""ComfyUI 워크플로 모드(Custom · Bypass)마다 **마지막으로 쓴 워크플로를 따로** 기억한다.

사용자 제보(2026-12-02): 기본 / Custom / Bypass 를 오갈 때마다 직전 모드의 워크플로가 증발한다.
원인 - 지금 쓰는 워크플로를 담는 자리가 `remote_params["comfyui_workflow*"]` **하나뿐**이었다.
`/workflow/default` 는 그 자리를 비우고, 다른 모드 업로드는 덮어쓰며, Custom · Bypass 단추는 파일
고르기 창만 열어 되돌아갈 길이 없었다.

여기서는 지금 자리(active)는 그대로 두고(프리셋 · 옛 빌드가 같은 키를 읽는다) 그 **옆에** 모드별 기억
칸을 따로 둔다 - `save/comfyui_workflow_slots.json`.

⚠️ `remote_params` 에 넣지 않는다. `_` 없는 키는 프리셋에 통째로 실리고(`_capture_main_settings`),
   모든 키가 params 방송 · `app_settings.json`(이미지마다 다시 쓰임)에 실린다 - 워크플로 둘을 더 얹으면
   매번 그만큼 커진다.

기억 규칙 = "그 모드에서 마지막으로 쓰던 것".
- 올리면 그 모드 칸을 새 파일로 바꾼다.
- 지금 자리가 다른 것으로 바뀌기 **직전**(기본 전환 · 다른 모드 되살리기 · 프리셋 적용) 지금 것을 그 모드 칸에 넣는다.
- 켤 때 한 번 지금 자리를 칸에 넣는다 - 옛 판(칸 없음)에서 쓰던 워크플로를 이어받는 자리다.
"""

from __future__ import annotations

import copy
import time
from typing import Any, Optional

from core.safe_json_file import read_json_safely, write_json_safely

SLOTS_FILE_NAME = "comfyui_workflow_slots.json"
SLOT_KINDS = ("custom", "bypass")

# 지금 쓰는 워크플로를 담는 remote_params 키(params_workflow_routes 의 업로드 · 기본 전환과 같은 목록).
ACTIVE_KEYS = (
    "comfyui_workflow",
    "_comfyui_workflow_ui",
    "comfyui_workflow_has_custom",
    "comfyui_workflow_label",
    "comfyui_workflow_type",
    "comfyui_workflow_model_compat",
    "comfyui_workflow_node_map",
    "comfyui_workflow_locked_loader_class",
    "comfyui_workflow_locked_model_display",
)


def _is_bypass_type(value: Any) -> bool:
    return str(value or "").strip().lower() in {"bypass", "free"}


# Bypass 잠금 동안 화면이 Model · Sampler · Scheduler 칸에 보여 주는 문구(app.js `COMFYUI_FREE_BYPASS_TEXT`).
# 값이 아니라 표시다 - 저장되거나 KSampler 로 나가면 ComfyUI 가 요청을 거절한다(사용자 제보 2026-12-22).
BYPASS_DISPLAY_TEXT = "Ignore and bypass"
_DISPLAY_TEXT_KEYS = ("model", "sampler", "scheduler")
# 원래 고른 값을 되찾을 수 없을 때 쓸 값 - 어느 ComfyUI 에나 있다. 모델은 지어낼 수 없어 두지 않는다.
_DISPLAY_TEXT_DEFAULTS = {"sampler": "euler", "scheduler": "simple"}
_WORKFLOW_KIND_KEYS = ("workflow_type", "sampling_mode", "comfyui_sampling_mode")


def is_bypass_display_text(key: Any, value: Any) -> bool:
    return key in _DISPLAY_TEXT_KEYS and str(value or "").strip().casefold() == BYPASS_DISPLAY_TEXT.casefold()


def drop_stale_bypass_kind(params: dict[str, Any]) -> None:
    """지금 워크플로가 Bypass 가 아닌데 남은 'bypass' 종류 글자를 걷는다.

    남겨 두면 서버가 시작하는 생성(Automation · Auto Gen)이 ANIMA 모델을 체크포인트 그래프에 넣고, 랜덤 프롬프트는
    ANIMA 가 아니라고 본다. 걷으면 기본 규칙(`_normalize_comfyui_workflow_type`)이 다시 정한다."""
    from core.anima_artist_tags import is_bypass_request
    if params.get("comfyui_workflow_has_custom") and is_bypass_request(params):
        return
    for key in _WORKFLOW_KIND_KEYS:
        if _is_bypass_type(params.get(key)):
            params.pop(key)


def repair_stored_params(params: dict[str, Any]) -> None:
    """이미 저장된 COMFYUI 판에서 표시 문구와 옛 Bypass 글자를 걷는다(켤 때 한 번)."""
    for key in _DISPLAY_TEXT_KEYS:
        if is_bypass_display_text(key, params.get(key)):
            params.pop(key)
            if key in _DISPLAY_TEXT_DEFAULTS:
                params[key] = _DISPLAY_TEXT_DEFAULTS[key]
            print(f"[warn] stored ComfyUI {key} was the Bypass display text - reset", flush=True)
    drop_stale_bypass_kind(params)


def repair_request_params(params: dict[str, Any], stored: dict[str, Any]) -> None:
    """생성 요청 사본을 고친다. Bypass 요청은 그대로 둔다 - 그 값들은 쓰이지 않고 생성 정보에 그렇게 남는 것이 맞다."""
    from core.anima_artist_tags import is_bypass_request
    if params.get("comfyui_workflow_has_custom") and is_bypass_request(params):
        return
    for key in _DISPLAY_TEXT_KEYS:
        if not is_bypass_display_text(key, params.get(key)):
            continue
        value = stored.get(key)
        if not value or is_bypass_display_text(key, value):
            value = _DISPLAY_TEXT_DEFAULTS.get(key)
        if value:
            params[key] = value
    drop_stale_bypass_kind(params)


def _slots_path(context: Any):
    return context._save_path(SLOTS_FILE_NAME)


def load_slots(context: Any) -> dict[str, dict[str, Any]]:
    try:
        data = read_json_safely(_slots_path(context))
    except Exception as exc:  # noqa: BLE001 - 기억 칸을 못 읽어도 생성은 돼야 한다
        print(f"[warn] comfyui workflow slots unreadable: {exc}", flush=True)
        data = None
    raw = data.get("slots") if isinstance(data, dict) else None
    slots: dict[str, dict[str, Any]] = {}
    if isinstance(raw, dict):
        for kind in SLOT_KINDS:
            entry = raw.get(kind)
            if isinstance(entry, dict) and isinstance(entry.get("workflow"), dict) and entry["workflow"]:
                slots[kind] = entry
    return slots


def _write_slots(context: Any, slots: dict[str, dict[str, Any]]) -> None:
    write_json_safely(_slots_path(context), {"version": 1, "slots": slots})


def active_entry(params: Any) -> Optional[tuple[str, dict[str, Any]]]:
    """지금 자리의 워크플로를 (모드, 칸 내용) 으로. 기본 워크플로면 None."""
    if not isinstance(params, dict) or not params.get("comfyui_workflow_has_custom"):
        return None
    workflow = params.get("comfyui_workflow")
    if not isinstance(workflow, dict) or not workflow:
        return None
    node_map = params.get("comfyui_workflow_node_map")
    node_map = dict(node_map) if isinstance(node_map, dict) else {}
    # 이름표가 아니라 검증이 정한 종류로 가른다.
    kind = "bypass" if (
        _is_bypass_type(node_map.get("workflow_type")) or _is_bypass_type(params.get("comfyui_workflow_type"))
    ) else "custom"
    entry = {
        "workflow": copy.deepcopy(workflow),
        "workflow_ui": copy.deepcopy(params.get("_comfyui_workflow_ui")),
        "node_map": copy.deepcopy(node_map),
        "label": params.get("comfyui_workflow_label"),
        "type": params.get("comfyui_workflow_type"),
        "model_compat": params.get("comfyui_workflow_model_compat"),
        "locked_loader_class": params.get("comfyui_workflow_locked_loader_class"),
        "locked_model_display": params.get("comfyui_workflow_locked_model_display"),
    }
    return kind, entry


class SlotSaveError(RuntimeError):
    """기억 칸을 디스크에 못 썼다 - 지금 워크플로를 지우는 전환은 여기서 멈춰야 한다."""


def _same_workflow(a: dict[str, Any], b: dict[str, Any]) -> bool:
    # UI 그래프도 본다 - 같은 그래프의 노드 위치만 바꿔 다시 올린 것도 새것이다(Codex 리뷰 #5).
    return (
        a.get("workflow") == b.get("workflow")
        and (a.get("node_map") or {}) == (b.get("node_map") or {})
        and a.get("workflow_ui") == b.get("workflow_ui")
    )


def remember(
    context: Any,
    params: Any = None,
    *,
    file_name: Optional[str] = None,
    strict: bool = False,
    only_if_empty: bool = False,
) -> Optional[str]:
    """지금 자리의 워크플로를 그 모드 칸에 넣는다. 넣은 모드(바뀐 게 없어도) · 기본이면 None.

    같은 워크플로가 이미 있으면 파일을 다시 쓰지 않는다(이름 · 시각도 그대로).
    `strict` - 쓰기 실패를 `SlotSaveError` 로 올린다(지우기 직전의 기억은 실패하면 전환을 멈춘다 · 리뷰 #2).
    `only_if_empty` - 그 모드 칸이 비었을 때만 채운다(켤 때 이어받기 · 리뷰 #3).

    ⚠️ 읽고-고쳐-쓰기다. 같은 칸 파일을 두 요청이 동시에 고치면 앞의 것이 지워진다(리뷰 #1) - 부르는
       쪽(전환 라우트 · 프리셋 적용)이 `pipeline_swap_lock` 을 쥐고 부른다. 켤 때는 혼자 돈다.
    """
    found = active_entry(context.remote_params if params is None else params)
    if found is None:
        return None
    kind, entry = found
    slots = load_slots(context)
    previous = slots.get(kind)
    if only_if_empty and previous is not None:
        return kind
    if previous is not None and _same_workflow(previous, entry) and (file_name is None or file_name == previous.get("file_name")):
        return kind
    entry["file_name"] = file_name if file_name is not None else (
        previous.get("file_name") if previous is not None and _same_workflow(previous, entry) else None
    )
    entry["saved_at"] = int(time.time())
    slots[kind] = entry
    try:
        _write_slots(context, slots)
    except Exception as exc:  # noqa: BLE001 - 기억 실패가 생성을 막으면 안 된다(strict 가 아닐 때)
        print(f"[warn] comfyui workflow slot save failed: {exc}", flush=True)
        if strict:
            raise SlotSaveError(f"Could not save the {kind} workflow memory: {exc}") from exc
    return kind


def remember_comfyui_plane(context: Any) -> Optional[str]:
    """COMFYUI 판(지금 모드가 아니어도)의 지금 워크플로를 칸에 넣는다 - 켤 때 옛 판 이어받기."""
    planes = getattr(context, "remote_param_planes", None)
    plane = planes.get("COMFYUI") if isinstance(planes, dict) else None
    if plane is None and str(getattr(context, "current_api_mode", "") or "").upper() == "COMFYUI":
        plane = context.remote_params
    # 빈 칸만 채운다 - 칸 파일은 app_settings 보다 먼저 쓰여서, 그 사이에 끊기면 칸이 더 새것이다(리뷰 #3).
    return remember(context, plane, only_if_empty=True) if isinstance(plane, dict) else None


def touches_active(settings: Any) -> bool:
    return isinstance(settings, dict) and any(key in settings for key in ACTIVE_KEYS)


def apply_entry(params: dict[str, Any], entry: dict[str, Any]) -> None:
    """칸 내용을 지금 자리에 놓는다(업로드 라우트가 쓰는 키 그대로)."""
    node_map = dict(entry.get("node_map") or {})
    is_bypass = _is_bypass_type(node_map.get("workflow_type")) or _is_bypass_type(entry.get("type"))
    params["comfyui_workflow"] = copy.deepcopy(entry["workflow"])
    params["_comfyui_workflow_ui"] = copy.deepcopy(entry.get("workflow_ui"))
    params["comfyui_workflow_has_custom"] = True
    params["comfyui_workflow_label"] = "Bypass Workflow" if is_bypass else "Custom Workflow"
    params["comfyui_workflow_type"] = "bypass" if is_bypass else (node_map.get("workflow_type") or entry.get("type"))
    params["comfyui_workflow_model_compat"] = node_map.get("model_compat", entry.get("model_compat"))
    params["comfyui_workflow_node_map"] = node_map
    params["comfyui_workflow_locked_loader_class"] = node_map.get("locked_loader_class", entry.get("locked_loader_class"))
    params["comfyui_workflow_locked_model_display"] = node_map.get("locked_model_display", entry.get("locked_model_display"))


def slots_summary(context: Any) -> dict[str, Optional[dict[str, Any]]]:
    """화면에 보낼 요약 - 워크플로 본문은 싣지 않는다."""
    slots = load_slots(context)
    summary: dict[str, Optional[dict[str, Any]]] = {}
    for kind in SLOT_KINDS:
        entry = slots.get(kind)
        summary[kind] = None if entry is None else {
            "file_name": entry.get("file_name") or None,
            "saved_at": entry.get("saved_at"),
            "model_compat": (entry.get("node_map") or {}).get("model_compat", entry.get("model_compat")),
        }
    return summary
