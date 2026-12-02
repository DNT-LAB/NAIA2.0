"""Inpaint 창의 NAI 요청 옵션 - ⚙ 팝업의 '원본 덮기' · '강도 100% 일 때 img2img' · 'color_correct'.

사용자 요청 2026-12-02: NAI 웹과 NAIA 의 인페인트 요청이 갈리는 자리를 고를 수 있게.

    add original image(``inpaint_original_overlay`` · 화면의 [공홈 | NAIA])
        naia = ``add_original_image: true`` - NAI 서버가 마스크 밖을 원본으로 되돌린다(예전 그대로 · 기본).
        web  = ``add_original_image: false`` 로 받고, **NAIA 가** 넓히고 흐린 마스크로 원본 위에 붙인다(NAI 웹이
               브라우저에서 하는 방식 · ``utils/inpaint_local_blend.py``).
        '안 덮고 그대로 두기' 는 두지 않는다(사용자 결정 2026-12-02) - false 로 받은 그림은 마스크 밖 전체가 다시
        인코딩돼 있다(실측: V5F 평균 3/255 · 가장자리 최대 143).
    강도 100% 일 때 img2img(``inpaint_img2img_at_full``)
        send = 늘 ``img2img: {strength, color_correct}`` 를 싣는다(예전 그대로 · 기본).
        omit = 강도가 1.0 이면 ``img2img`` 를 뺀다(NAI 웹 방식). 1.0 미만이면 싣는다.
    color_correct(``inpaint_color_correct``)
        ``img2img.color_correct`` 값(기본 True).

값은 서버가 쥔다(``context.inpaint_request_options`` · remote_web 상태에 저장 · ``options`` 메시지로 화면에 · 화면은
``set_option`` 으로 바꾼다 - ``core/local_generation_timeout.py`` 와 같은 통로). 세션을 어느 길로 열었든 같은 값이 나간다.

⚠️ **Inpaint 창의 생성에만** 건다. 요청에 싣는 자리는 ``HeadlessImg2ImgService.generation_commands`` 하나고,
   **기본값이면 아무 키도 안 싣는다** - 그래서 기본 설정의 요청 · 생성 정보는 이 기능 전과 글자 하나 다르지 않다.
   아웃페인트 · 레퍼런스 인셋 · 캐릭터 에셋 · 시퀀스 같은 다른 infill 은 이 키가 없어 예전 길을 그대로 탄다.
⚠️ 결과에서 파생된 요청(Enhance · Upscale · Outpaint)은 인페인트 창의 요청이 아니다 - ``result_commands`` 가 키를 걷는다.
"""

from __future__ import annotations

import base64
from typing import Any

# 화면 <-> 서버 옵션 키(set_option · options 메시지)
OVERLAY_KEY = "inpaint_original_overlay"
IMG2IMG_AT_FULL_KEY = "inpaint_img2img_at_full"
COLOR_CORRECT_KEY = "inpaint_color_correct"
OPTION_KEYS = (OVERLAY_KEY, IMG2IMG_AT_FULL_KEY, COLOR_CORRECT_KEY)
# context 속성 · 저장 상태의 키(셋을 한 dict 로)
STATE_KEY = "inpaint_request_options"

OVERLAY_NAIA, OVERLAY_WEB = "naia", "web"
OVERLAY_VALUES = (OVERLAY_NAIA, OVERLAY_WEB)
IMG2IMG_SEND, IMG2IMG_OMIT = "send", "omit"
IMG2IMG_AT_FULL_VALUES = (IMG2IMG_SEND, IMG2IMG_OMIT)

DEFAULTS: dict[str, Any] = {
    OVERLAY_KEY: OVERLAY_NAIA,
    IMG2IMG_AT_FULL_KEY: IMG2IMG_SEND,
    COLOR_CORRECT_KEY: True,
}

# 요청 파라미터에 싣는 키(기본값이 아닐 때만) - 밑줄 접두는 "NAI 로 안 나가는 NAIA 내부 표식" 관례.
REQUEST_KEYS = {key: f"_{key}" for key in OPTION_KEYS}
# `web` 으로 실제 보낸 요청의 표식 = NAI 가 **실제로 받은** 그림 · 마스크(최종 payload 의 base64 글 그대로).
# 결과를 받은 목(call_generation_api)이 한 번 쓰고 걷는다.
LOCAL_BLEND_MARK = "_inpaint_local_blend_sent"
# 파생 요청에서 걷을 키 전부
DERIVED_REQUEST_DROP_KEYS = (*REQUEST_KEYS.values(), LOCAL_BLEND_MARK)


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "on"}:
        return True
    if text in {"false", "0", "no", "off"}:
        return False
    return default


def normalize_value(key: str, value: Any) -> Any:
    """옵션 하나를 받아들일 수 있는 값으로. 모르는 값은 기본값(= 예전 동작)."""
    if key == OVERLAY_KEY:
        text = str(value or "").strip().lower()
        return text if text in OVERLAY_VALUES else DEFAULTS[key]
    if key == IMG2IMG_AT_FULL_KEY:
        text = str(value or "").strip().lower()
        return text if text in IMG2IMG_AT_FULL_VALUES else DEFAULTS[key]
    if key == COLOR_CORRECT_KEY:
        return _coerce_bool(value, DEFAULTS[key])
    raise KeyError(key)


def normalize(state: Any) -> dict[str, Any]:
    """저장본 · context 값을 셋 다 갖춘 dict 로. 옛 파일(키 없음) · 깨진 값은 기본값."""
    source = state if isinstance(state, dict) else {}
    return {key: normalize_value(key, source.get(key, DEFAULTS[key])) for key in OPTION_KEYS}


def configured(context: Any) -> dict[str, Any]:
    """지금 설정. context 에 값이 없으면(옛 AppContext · 시험용 가짜) 기본값."""
    return normalize(getattr(context, STATE_KEY, None))


def set_option(context: Any, key: str, value: Any) -> dict[str, Any]:
    """옵션 하나를 바꾼 새 dict 를 context 에 둔다(저장 · 알림은 부르는 쪽)."""
    options = configured(context)
    options[key] = normalize_value(key, value)
    setattr(context, STATE_KEY, options)
    return options


def request_overrides(context: Any) -> dict[str, Any]:
    """Inpaint 창의 생성 요청에 실을 키. **기본값과 다른 것만** - 기본 설정이면 빈 dict."""
    options = configured(context)
    return {REQUEST_KEYS[key]: options[key] for key in OPTION_KEYS if options[key] != DEFAULTS[key]}


def _request_value(params: dict[str, Any], key: str) -> Any:
    request_key = REQUEST_KEYS[key]
    if request_key not in params:
        return DEFAULTS[key]
    return normalize_value(key, params.get(request_key))


def _is_full_strength(api_parameters: dict[str, Any]) -> bool:
    img2img = api_parameters.get("img2img")
    strength = img2img.get("strength") if isinstance(img2img, dict) else None
    if strength is None:
        strength = api_parameters.get("inpaintImg2ImgStrength", 1.0)
    try:
        return float(strength) >= 1.0
    except (TypeError, ValueError):
        return False


def apply_to_api_parameters(api_parameters: dict[str, Any], params: dict[str, Any]) -> list[str]:
    """infill 요청의 ``parameters`` 에 '원본 덮기' · 'color_correct' 를 입힌다. 바꾼 것을 한 줄씩 돌려준다(로그용).

    ⚠️ 부르는 자리: V4 블록(``add_original_image`` 를 다시 True 로 쓴다)과 Character Reference 미러(``img2img`` 를 다시
       만든다) **뒤**, 사용자 Custom JSON **앞** - 사용자가 직접 적은 JSON 이 끝까지 이긴다.
    ⚠️ '강도 100% 일 때 img2img 뺌' 은 여기서 하지 않는다 - 강도는 Custom JSON 이 바꿀 수 있어 **최종** payload 에서
       정한다(``apply_img2img_at_full``).
    """
    notes: list[str] = []
    overlay = _request_value(params, OVERLAY_KEY)
    if overlay == OVERLAY_WEB:
        api_parameters["add_original_image"] = False
        notes.append("add_original_image=false (web - NAIA blends the result over the original)")
    img2img = api_parameters.get("img2img")
    if isinstance(img2img, dict) and not _request_value(params, COLOR_CORRECT_KEY):
        img2img["color_correct"] = False
        notes.append("img2img.color_correct=false")
    return notes


def apply_img2img_at_full(api_parameters: dict[str, Any], params: dict[str, Any], *,
                          explicit_img2img: bool = False) -> list[str]:
    """'강도 100% 일 때 img2img = 뺌' 을 **최종** payload 에 입힌다(Custom JSON · 모델 규칙이 다 지나간 뒤에 부른다).

    강도는 그때의 값으로 본다 - Custom JSON 이 강도를 낮췄으면 싣고, 100% 로 올렸으면 뺀다. 먼저 빼 버리면 Custom
    JSON 의 평면 강도가 중첩 ``img2img.strength`` 로 못 옮겨져 V4.5 에서 무시됐다(Codex 리뷰 2026-12-02).
    ``explicit_img2img`` = 사용자 Custom JSON 이나 모델 규칙이 ``img2img`` 를 직접 적었다 -> 그대로 둔다.
    평면 ``inpaintImg2ImgStrength`` 는 건드리지 않는다(NAI 웹도 늘 싣는다).
    ⚠️ 강도는 **중첩** ``img2img.strength`` 로 본다 - V4 계열 서버가 읽는 값이다. 모델 규칙이 평면 강도만 덮어쓰면
       '보냄' 에서도 중첩은 그대로라 실제 강도가 안 바뀐다(이 기능 전부터) - '뺌' 도 같은 값을 따른다.
    """
    if explicit_img2img or _request_value(params, IMG2IMG_AT_FULL_KEY) != IMG2IMG_OMIT:
        return []
    if not isinstance(api_parameters.get("img2img"), dict) or not _is_full_strength(api_parameters):
        return []
    del api_parameters["img2img"]
    return ["img2img omitted (strength 1.0)"]


def mark_local_blend(params: dict[str, Any], api_parameters: dict[str, Any], action_type: str) -> bool:
    """**최종** payload 를 보고 NAIA 합성을 걸지 정한다(Custom JSON · 모델 규칙이 다 지나간 뒤에 부른다).

    서버가 이미 덮는 요청(``add_original_image`` 가 False 가 아님)에는 걸지 않는다 - 두 번 덮지 않는다.
    표식에는 최종 payload 의 그림 · 마스크를 그대로 둔다(같은 글 객체 - 복사하지 않는다). Custom JSON 이 둘을
    바꿨어도 NAI 가 실제로 받은 짝으로 붙인다(Codex 리뷰 2026-12-02 - 세션의 그림 · 마스크로 붙이면 어긋났다).
    """
    params.pop(LOCAL_BLEND_MARK, None)
    if action_type != "infill" or _request_value(params, OVERLAY_KEY) != OVERLAY_WEB:
        return False
    if api_parameters.get("add_original_image") is not False:
        return False
    image, mask = api_parameters.get("image"), api_parameters.get("mask")
    if not (isinstance(image, str) and image and isinstance(mask, str) and mask):
        return False
    params[LOCAL_BLEND_MARK] = {"image": image, "mask": mask}
    return True


def sent_pair(mark: Any) -> tuple[bytes, bytes]:
    """표식에서 NAI 가 받은 그림 · 마스크를 바이트로 꺼낸다. 표식이 그 모양이 아니면 ValueError."""
    if not isinstance(mark, dict):
        raise ValueError("no record of the image that was sent")
    try:
        return base64.b64decode(mark["image"]), base64.b64decode(mark["mask"])
    except Exception as exc:
        raise ValueError(f"the sent image/mask could not be read back ({type(exc).__name__})") from exc
