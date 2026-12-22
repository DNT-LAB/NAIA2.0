"""외부 ComfyUI 의 기본 워크플로가 그림을 돌려주는 형식 - PNG(기본) | WEBP. COMFYUI 전용 도구 > 기본 워크플로우 줄.

왜 필요한가(2026-12-06 실측 · 1088x1600 여섯 장 평균 · 서버 회선 초당 3~4MB): 원격 서버에서는 그림을 받아 오는 시간이 생성에
더해진다. PNG 2.31MB(약 0.6~0.8초) -> WEBP 품질 95 는 0.41MB(약 0.1초). 생성 시간은 그대로고 전송만 준다.

- 기본 워크플로(체크포인트 · ANIMA)에만 쓴다. Custom · Bypass 는 올린 파일의 저장 노드를 따르고, 내장 ANIMA 엔진은
  같은 PC 라 제 그래프(PNG) 그대로다.
- 회선 사정에 딸린 값이라 프리셋 · ``remote_params`` 에 넣지 않는다. ``core/local_generation_timeout.py`` 와 같은 통로
  (``context`` 속성 · remote_web 상태의 따로 된 키 · ``options`` 메시지 · ``set_option``)를 쓴다.
- WEBP 는 손실 압축이다. NAIA 가 저장하는 PNG 는 받은 WEBP 를 다시 만든 것이라 그 손실이 남는다(메타는 다 실린다).
"""

from __future__ import annotations

from typing import Any

OPTION_KEY = "comfyui_return_format"
PNG = "png"
WEBP = "webp"
# 요청 사본에만 싣는 표식 - 기본 워크플로를 만들 때(ComfyUIWorkflowManager.apply_params_to_workflow) 읽는다.
REQUEST_KEY = "_comfyui_return_format"
WEBP_QUALITY = 95


def normalize(value: Any) -> str:
    return WEBP if str(value or "").strip().lower() == WEBP else PNG


def configured(context: Any) -> str:
    return normalize(getattr(context, OPTION_KEY, PNG))


def stamp_request(params: dict[str, Any], context: Any) -> None:
    """지금 설정을 이 요청에 적는다. PNG 면 표식이 없다 - 그래프도 기록도 예전 그대로다."""
    params.pop(REQUEST_KEY, None)
    if configured(context) == WEBP:
        params[REQUEST_KEY] = WEBP


def apply_to_basic_workflow(workflow: dict[str, Any], save_node_id: Any, params: dict[str, Any]) -> None:
    """표식이 있으면 저장 노드를 ComfyUI 기본 노드 SaveAnimatedWEBP 로 바꾼다(노드 번호는 그대로)."""
    node = workflow.get(str(save_node_id))
    if normalize(params.get(REQUEST_KEY)) != WEBP or not isinstance(node, dict) or node.get("class_type") != "SaveImage":
        return
    node["class_type"] = "SaveAnimatedWEBP"
    # 한 장이라 fps 는 뜻이 없지만 노드의 필수 칸이다. method 는 default · fastest · slowest 뿐이다.
    node["inputs"] = {**node.get("inputs", {}), "fps": 6.0, "lossless": False, "quality": WEBP_QUALITY, "method": "default"}
