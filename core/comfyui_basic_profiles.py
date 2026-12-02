"""기본(내장) ComfyUI 워크플로의 두 얼굴 - **기본** 과 **Turbo** - 의 값을 따로 기억한다.

사용자 요청(2026-12-02): 원격 ComfyUI 에 `anima-turbo-v1.2.safetensors` 를 깔았다. 메뉴 '기본 워크플로우
전환' 줄 오른쪽의 [Turbo] 를 누르면 기본(내장 ANIMA) 워크플로로 가면서 Turbo 모델과 권장값(8 step · CFG 1 ·
euler · simple)을 넣는다. Turbo 를 누르기 직전의 기본 값(모델 · 스텝 · CFG · 샘플러 · 스케줄러 · Rescale ·
샘플링 모드)은 따로 기억했다가 '기본 워크플로우 전환' 을 누르면 되살린다. Turbo 에서 고친 값도 Turbo 칸에
남아 다음 Turbo 에 쓰인다. 둘 다 재시작 뒤에도 남는다.

워크플로 기억 칸(`core/comfyui_workflow_slots.py`)과 같은 틀이다: 값은 `remote_params` 밖의 저장 파일
`save/comfyui_basic_profiles.json` 에 두고(프리셋 · params 방송에 안 실린다), 지금 어느 쪽인지(`active`)도
여기 적는다. 지금 쪽의 값은 늘 `remote_params` 가 진실이고, 파일의 그쪽 칸은 **떠날 때** 채운다.

⚠️ 읽고-고쳐-쓰기다 - 부르는 쪽(전환 라우트)이 `pipeline_swap_lock` 을 쥐고 부른다.
⚠️ 순서: 이 파일(나가는 값 + 새 active)을 **먼저** 쓰고, 그 뒤에 `remote_params` 를 바꾸고 app_settings 를 쓴다.
   거꾸로면 그 사이에 끊겼을 때 켠 뒤 active 가 옛 쪽이라, 다음 전환이 지금 값(새 쪽)을 옛 쪽 칸에 넣어
   옛 쪽 기억(대개 기본 값)을 지운다. 이 순서면 끊겨도 잃는 것은 기껏 Turbo 칸 하나다.
"""

from __future__ import annotations

import re
import time
from typing import Any, Optional

from core.comfyui_workflow_slots import SlotSaveError
from core.safe_json_file import read_json_safely, write_json_safely

PROFILES_FILE_NAME = "comfyui_basic_profiles.json"
PROFILE_KINDS = ("basic", "turbo")
# 두 얼굴이 따로 갖는 값(remote_params 키). 해상도 · 시드 · 프롬프트는 같이 쓴다.
VALUE_KEYS = ("model", "steps", "cfg_scale", "sampler", "scheduler", "rescale_cfg", "sampling_mode")
TURBO_MODEL_PREFIX = "anima-turbo"
# 처음 Turbo 값 - Circlestone 모델 카드 "CFG 1 · 8~12 steps" · euler · ComfyUI 공식 Anima 템플릿 simple.
# rescale_cfg 는 넣지 않는다 - CFG 1 에서 RescaleCFG 는 값을 바꾸지 않는다(지금 값을 그대로 둔다).
TURBO_DEFAULTS = {"steps": 8, "cfg_scale": 1.0, "sampler": "euler", "scheduler": "simple"}


class ProfileSaveError(SlotSaveError):
    """기억 파일을 못 썼다 - 값을 바꾸는 전환은 여기서 멈춰야 한다(나가는 값이 어디에도 안 남는다)."""


def _path(context: Any):
    return context._save_path(PROFILES_FILE_NAME)


def load(context: Any) -> dict[str, Any]:
    try:
        data = read_json_safely(_path(context))
    except Exception as exc:  # noqa: BLE001 - 기억을 못 읽어도 생성은 돼야 한다
        print(f"[warn] comfyui basic profiles unreadable: {exc}", flush=True)
        data = None
    data = data if isinstance(data, dict) else {}
    active = data.get("active") if data.get("active") in PROFILE_KINDS else "basic"
    raw = data.get("values") if isinstance(data.get("values"), dict) else {}
    values = {kind: dict(raw[kind]) if isinstance(raw.get(kind), dict) and raw[kind] else None for kind in PROFILE_KINDS}
    return {"active": active, "values": values}


def _write(context: Any, data: dict[str, Any]) -> None:
    write_json_safely(_path(context), {"version": 1, "active": data["active"], "values": data["values"],
                                       "saved_at": int(time.time())})


def active_profile(context: Any) -> str:
    return load(context)["active"]


def leave_turbo(context: Any) -> bool:
    """Turbo 였으면 Turbo 값을 Turbo 칸에 넣고 기본 값을 되살린다(기본으로 돌아간다). 한 일이 있으면 True.

    Turbo 는 기본 워크플로의 얼굴이다. Custom · Bypass 로 가거나 프리셋이 값을 갈아 끼울 때 Turbo 로 남겨 두면,
    그 뒤의 값(커스텀에서 고친 값 · 프리셋 값)이 다음 '기본' 전환 때 Turbo 칸에 들어가 Turbo 기억을 지운다(Codex 리뷰 #2 · #3).
    ComfyUI 판이 아니면 하지 않는다 - 다른 모드 판에 ComfyUI 값을 쓰면 안 된다. 부르는 쪽이 pipeline_swap_lock 을 쥔다.
    """
    if str(context.get_api_mode() or "").upper() != "COMFYUI" or active_profile(context) == "basic":
        return False
    switch(context, "basic")
    return True


# 화면이 보여 주는 모델 · 샘플러 · 스케줄러는 `remote_params` 가 아니라 옵션 캐시의 고른 값이 이긴다
# (`generation_param_schema_payload` 가 remote_params 위에 덮는다). 기억도 그 값으로 해야 화면과 같다.
CACHED_SELECTION_KEYS = ("model", "sampler", "scheduler")


def capture(context: Any) -> dict[str, Any]:
    """지금 화면에 걸린 값(그 쪽 칸에 넣을 것)."""
    params = getattr(context, "remote_params", None)
    if not isinstance(params, dict):
        return {}
    values = {key: params[key] for key in VALUE_KEYS if key in params and params[key] not in (None, "")}
    cache = getattr(context, "remote_option_cache", None)
    selected = cache.get("COMFYUI") if isinstance(cache, dict) else None
    if isinstance(selected, dict):
        for key in CACHED_SELECTION_KEYS:
            chosen = selected.get(key)
            if isinstance(chosen, list) and chosen and chosen[0] not in (None, ""):
                values[key] = chosen[0]
    return values


def _apply(context: Any, values: dict[str, Any]) -> None:
    # set_param 의 목을 지난다 - 형 맞춤 · 옵션 캐시의 고른 값까지 같이 바뀐다(안 그러면 화면은 옛 모델을 보인다).
    # 저장 · 방송은 부르는 쪽(전환 응답)이 한 번에 한다.
    service = context._remote_state_service()
    for key, value in values.items():
        if key in VALUE_KEYS:
            service.set_param(key, value, notify=False)


def _version_key(name: str) -> tuple[tuple[int, ...], str]:
    base = re.split(r"[\\/]", name)[-1]
    return tuple(int(part) for part in re.findall(r"\d+", base[len(TURBO_MODEL_PREFIX):])), base.lower()


def pick_turbo_model(options: Any) -> Optional[str]:
    """`anima-turbo` 로 시작하는 모델 중 버전이 가장 높은 것(하위 폴더 이름은 보지 않는다). 없으면 None."""
    found = [str(name) for name in (options or []) if isinstance(name, str)
             and re.split(r"[\\/]", name)[-1].lower().startswith(TURBO_MODEL_PREFIX)]
    return max(found, key=_version_key) if found else None


def switch(context: Any, target: str, *, turbo_model: Optional[str] = None) -> dict[str, Any]:
    """기본 워크플로의 얼굴을 `target` 으로. 나가는 쪽 값을 칸에 넣고 들어오는 쪽 값을 `remote_params` 에 놓는다.

    같은 쪽이면 지금 값을 그 칸에 새로 적기만 한다(Turbo 는 모델 · 샘플링 모드만 다시 맞춘다).
    파일을 못 쓰면 `ProfileSaveError` - 그때는 `remote_params` 를 건드리지 않는다.
    돌려주는 것 = 놓은 값.
    """
    if target not in PROFILE_KINDS:
        raise ValueError(f"Unknown basic workflow profile: {target}")
    if target == "turbo" and not turbo_model:
        raise ValueError("Turbo needs a model")
    data = load(context)
    outgoing = data["active"]
    values = dict(data["values"])
    values[outgoing] = capture(context)
    if target == "turbo":
        incoming = {**TURBO_DEFAULTS, **(values.get("turbo") or {})}
        incoming.update(model=turbo_model, sampling_mode="anima")
    else:
        incoming = dict(values.get("basic") or {}) if outgoing != "basic" else {}
    data = {"active": target, "values": values}
    try:
        _write(context, data)
    except Exception as exc:  # noqa: BLE001
        raise ProfileSaveError(f"Could not save the basic/turbo memory: {exc}") from exc
    _apply(context, incoming)
    return incoming


def summary(context: Any) -> dict[str, Any]:
    """화면 요약 - 지금 쪽은 `remote_params`(고치는 중인 값), 다른 쪽은 칸. Turbo 칸이 비면 처음 값."""
    data = load(context)
    current = capture(context)
    out: dict[str, Any] = {"active": data["active"]}
    for kind in PROFILE_KINDS:
        stored = current if kind == data["active"] else data["values"].get(kind)
        if kind == "turbo" and kind != data["active"]:
            stored = {**TURBO_DEFAULTS, **(stored or {})}
        out[kind] = None if not stored else {
            "steps": stored.get("steps"),
            "cfg_scale": stored.get("cfg_scale"),
            "model": stored.get("model"),
        }
    return out
