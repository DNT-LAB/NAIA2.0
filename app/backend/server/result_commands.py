from __future__ import annotations

import asyncio
import copy
import io
import json
import math
from typing import Any, Awaitable, Callable

from fastapi import WebSocket

from app.backend.server.result_display_routes import (
    history_item_from_viewer_path,
    resolve_result_image_action_source,
)
from app.backend.server.websocket_broadcast import broadcast_image, broadcast_json
from core.comfyui_loras import REQUEST_KEYS as COMFYUI_LORA_REQUEST_KEYS
from core.generation_request import GenerationRequest, restore_executed_character_params
from core.ref_prompt_resolver import pin_ref_picks
from core.web_session_context import WebSessionContext


AsyncRunner = Callable[..., Awaitable[Any]]
GenerationEnqueue = Callable[[WebSessionContext, dict[str, Any]], Awaitable[Any]]
GenerationRunnerStarter = Callable[[WebSessionContext, set[WebSocket]], None]

RESULT_COMMAND_TYPES = {
    "result_enhance",
    "set_result_enhance_config",
    "result_image_action",
    "result_upscale",
    "result_outpaint",
}


async def _send_json(ws: WebSocket, payload: dict[str, Any]) -> None:
    await ws.send_text(json.dumps(payload, ensure_ascii=False))


def _clamp_result_enhance_number(value: Any, minimum: float, maximum: float, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return min(maximum, max(minimum, number))


def _coerce_result_enhance_bool(value: Any, fallback: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return fallback
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return fallback


def normalize_result_enhance_config(
    context: WebSessionContext,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = payload if isinstance(payload, dict) else {}
    current = context.result_enhance_config if isinstance(context.result_enhance_config, dict) else {}
    upscale_value = payload.get("upscale", current.get("upscale", 1.5))
    try:
        upscale = 1.0 if abs(float(upscale_value) - 1.0) < 0.01 else 1.5
    except (TypeError, ValueError):
        upscale = 1.5
    strength = round(
        _clamp_result_enhance_number(payload.get("strength", current.get("strength", 0.2)), 0.1, 0.9, 0.2),
        1,
    )
    noise = round(
        _clamp_result_enhance_number(payload.get("noise", current.get("noise", 0.0)), 0.0, 0.1, 0.0),
        1,
    )
    return {
        "type": "result_enhance_config",
        "upscale": upscale,
        "strength": strength,
        "noise": noise,
        "available": True,
        "runtime": "web",
    }


def _normalize_webui_result_enhance_hires_settings(
    context: WebSessionContext,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = payload if isinstance(payload, dict) else {}
    payload_settings = payload.get("hires_settings") if isinstance(payload.get("hires_settings"), dict) else {}
    merged = {**dict(context.remote_params or {}), **payload_settings}
    return {
        "enable_hr": True,
        "hr_scale": round(_clamp_result_enhance_number(merged.get("hr_scale"), 1.0, 4.0, 2.0), 1),
        "hr_upscaler": str(merged.get("hr_upscaler") or "Latent (nearest-exact)").strip() or "Latent (nearest-exact)",
        "denoising_strength": round(
            _clamp_result_enhance_number(merged.get("denoising_strength"), 0.0, 1.0, 0.5),
            2,
        ),
        "hires_steps": int(_clamp_result_enhance_number(merged.get("hires_steps"), 0, 150, 10)),
        "hr_cfg": round(_clamp_result_enhance_number(merged.get("hr_cfg"), 0.0, 30.0, 7.0), 1),
        "webui_hiresfix_assist": _coerce_result_enhance_bool(merged.get("webui_hiresfix_assist"), False),
        "webui_hiresfix_assist_target": 768
            if str(merged.get("webui_hiresfix_assist_target") or "").strip() == "768"
            else 512,
    }


def _round_result_enhance_size(value: float) -> int:
    return max(64, int(math.ceil(float(value) / 64.0) * 64))


def _result_enhance_dimension(value: Any, fallback: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return int(fallback)
    return max(1, number)


def _apply_webui_result_enhance_size_policy(
    context: WebSessionContext,
    params: dict[str, Any],
    base_w: int,
    base_h: int,
) -> tuple[int, int, float]:
    payload = {"width": base_w, "height": base_h}
    scale = _clamp_result_enhance_number(params.get("hr_scale"), 1.0, 4.0, 2.0)
    try:
        from core.api_service import APIService

        if params.get("webui_hiresfix_assist"):
            payload["width"], payload["height"] = APIService._nearest_hiresfix_assist_resolution(
                payload["width"],
                payload["height"],
                params.get("webui_hiresfix_assist_target", 512),
            )
            service = getattr(context, "api_service", None) or APIService(context)
            scale = service._fit_webui_hiresfix_assist_scale(payload, scale)
    except Exception:
        payload = {"width": base_w, "height": base_h}
    payload_w = _result_enhance_dimension(payload.get("width"), base_w)
    payload_h = _result_enhance_dimension(payload.get("height"), base_h)
    scale = round(_clamp_result_enhance_number(scale, 1.0, 4.0, 2.0), 1)
    params["width"] = payload_w
    params["height"] = payload_h
    params["hr_scale"] = scale
    new_w = max(1, int(math.floor((payload_w * scale) + 0.5)))
    new_h = max(1, int(math.floor((payload_h * scale) + 0.5)))
    return new_w, new_h, scale


def _enrich_img2img_source_prompt(
    image_bytes: bytes,
    generation_params: dict[str, Any] | None,
    prompt_context: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Recover an external image's prompt/negative from its embedded NAI metadata.

    Used only for the result-context-menu Img2Img/Inpaint path: external (imported /
    saved) images have empty in-app generation_params/prompt_context, so the img2img
    window would otherwise inherit the current prompt box. Leaves generated results
    untouched (they already carry a prompt). Scoped here so the enhance/upscale and
    Grok/Director paths keep their own source semantics.
    """
    gen_params = dict(generation_params or {})
    prompt_ctx = dict(prompt_context or {})
    has_prompt = bool(
        prompt_ctx.get("main_prompt")
        or prompt_ctx.get("final_prompt")
        or prompt_ctx.get("prompt")
        or gen_params.get("input")
    )
    if has_prompt and gen_params.get("model"):
        return gen_params, prompt_ctx
    try:
        from utils.image_info import extract_embedded_metadata

        extracted = extract_embedded_metadata(image_bytes)
    except Exception:
        extracted = {}
    if extracted:
        from core.nai_model_contract import nai_key_from_metadata

        if not gen_params.get("model"):
            model = nai_key_from_metadata(
                extracted.get("model") or extracted.get("model_name"),
                " ".join(str(extracted.get(key) or "") for key in ("Source", "source", "model_hash")),
            )
            if model:
                gen_params["model"] = model
        if has_prompt:
            return gen_params, prompt_ctx
        prompt = str(extracted.get("prompt") or "")
        negative = str(extracted.get("negative") or extracted.get("uc") or "")
        if prompt:
            prompt_ctx["main_prompt"] = prompt
        if negative and not gen_params.get("negative_prompt"):
            gen_params["negative_prompt"] = negative
        # ⚠️ **캐릭터도 복원한다.** 여기서 빠뜨려서, 헤더 Inpaint 버튼을 WS 로 합친 뒤
        #    외부에서 가져온 그림은 가상 캐릭터가 통째로 비었다 - HTTP 업로드로 열면
        #    나오고 버튼으로 열면 안 나오는 갈림이었다(Codex 리뷰 2026-08-26).
        #    HTTP 라우트와 **같은 함수**를 쓴다.
        if not prompt_ctx.get("character_prompts"):
            from utils.image_info import character_prompts_from_embedded

            slots = character_prompts_from_embedded(extracted)
            if slots:
                prompt_ctx["character_prompts"] = slots
    return gen_params, prompt_ctx


def _prompt_from_result_context(
    context: WebSessionContext,
    params: dict[str, Any],
    prompt_context: dict[str, Any],
) -> None:
    if not params.get("input"):
        prompt = (
            prompt_context.get("main_prompt")
            or prompt_context.get("final_prompt")
            or prompt_context.get("prompt")
            or context.prompt_text
            or ""
        )
        params["input"] = str(prompt)
    params["_raw_input"] = str(params.get("_raw_input") or params.get("input") or "")
    if not params.get("negative_prompt"):
        params["negative_prompt"] = str(
            prompt_context.get("negative_prompt")
            or prompt_context.get("uc")
            or context.negative_prompt_text
            or ""
        )


def prepare_result_enhance_command(
    context: WebSessionContext,
    payload: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    from PIL import Image
    from utils.webui_generation_info import extract_webui_seed

    payload = payload if isinstance(payload, dict) else {}
    current_mode = str(context.get_api_mode() or "").upper()
    requested_mode = str(payload.get("mode") or "").upper()
    if current_mode not in {"NAI", "WEBUI"}:
        raise RuntimeError("Enhance is available in NAI or WEBUI mode only")
    mode = current_mode
    if requested_mode in {"NAI", "WEBUI"} and requested_mode != current_mode:
        raise RuntimeError("Enhance mode changed; refresh the result selection")

    image_bytes, label, generation_params, prompt_context = resolve_result_image_action_source(context, payload)
    if not generation_params:
        raise RuntimeError("Generation parameters are unavailable")
    with Image.open(io.BytesIO(image_bytes)) as image:
        orig_w, orig_h = image.size
    params = copy.deepcopy(generation_params)
    restore_executed_character_params(params, this_image=True)
    pin_ref_picks(params)       # 이 그림을 손본다(Enhance · Upscale · Outpaint) - 캐릭터 칸 `ref:` 는 그때 고른 그림으로(2026-11-30)
    _drop_reference_inset_flags(params)
    _prompt_from_result_context(context, params, prompt_context)
    for key in ("credential", "schema_only", "options_model", "options_sampler", "options_scheduler", "options_resolution"):
        params.pop(key, None)

    if mode == "NAI":
        config = normalize_result_enhance_config(context, payload)
        upscale = float(config["upscale"])
        new_w, new_h = (orig_w, orig_h) if upscale == 1.0 else (
            _round_result_enhance_size(orig_w * 1.5),
            _round_result_enhance_size(orig_h * 1.5),
        )
        params.update({
            "image_bytes": image_bytes,
            "strength": float(config["strength"]),
            "noise": float(config["noise"]),
            "width": new_w,
            "height": new_h,
            "api_mode": "NAI",
            "result_enhance_request": True,
            "result_enhance_backend": "NAI",
            "result_enhance_upscale": upscale,
            "result_enhance_strength": float(config["strength"]),
            "result_enhance_source_size": [orig_w, orig_h],
            "result_enhance_preview_size": [new_w, new_h],
        })
    else:
        hires_settings = _normalize_webui_result_enhance_hires_settings(context, payload)
        params.update(hires_settings)
        params["api_mode"] = "WEBUI"
        seed = extract_webui_seed(generation_params)
        if seed is not None:
            params["seed"] = seed
            params["seed_fixed"] = True
        base_w = _result_enhance_dimension(params.get("width"), orig_w)
        base_h = _result_enhance_dimension(params.get("height"), orig_h)
        params.update({
            "init_image_bytes": image_bytes,
            "result_enhance_request": True,
            "result_enhance_backend": "WEBUI",
            "result_enhance_source_size": [orig_w, orig_h],
            "denoising_strength": params.get("denoising_strength", 0.5),
        })
        new_w, new_h, upscale = _apply_webui_result_enhance_size_policy(context, params, base_w, base_h)
        params.update({
            "result_enhance_upscale": upscale,
            "result_enhance_strength": params.get("denoising_strength", 0.5),
            "result_enhance_hr_upscaler": params.get("hr_upscaler", ""),
            "result_enhance_hires_steps": params.get("hires_steps", 10),
            "result_enhance_hr_cfg": params.get("hr_cfg", 7.0),
            "result_enhance_preview_size": [new_w, new_h],
        })

    params["result_enhance_source_label"] = label
    generation_command = {
        "type": "generate",
        "api_mode": mode,
        "prompt": str(params.get("input") or ""),
        "negative_prompt": str(params.get("negative_prompt") or ""),
        "overrides": params,
    }
    return generation_command, {
        "type": "result_enhance_state",
        "running": True,
        "success": None,
        "message": "Enhance queued",
        "backend": mode,
        "api_mode": mode,
        "source_size": [orig_w, orig_h],
        "preview_size": params.get("result_enhance_preview_size", [orig_w, orig_h]),
        "request_id": "",
        "runtime": "web",
    }


def _history_item_from_result_payload(context: WebSessionContext, payload: dict[str, Any] | None):
    payload = payload if isinstance(payload, dict) else {}
    source = str(payload.get("source") or "").strip().lower()
    rel_path = str(payload.get("path") or "").strip()
    item = history_item_from_viewer_path(context, rel_path) if rel_path else None
    if item is None and source in {"", "current"}:
        item = context.result_store.latest_item
    return item


async def stop_loops_for_inpaint(context, clients) -> None:
    """인페인트 세션이 열리면 **도는 것을 전부 멈춘다**(사용자 지정 2026-08-27).

    ⚠️ 세션이 화면을 잡고 있는 동안 일반 생성이 계속 나가면 안 된다. 화면은 인페인트를
       가리키는데 백엔드는 t2i 를 굽는다 - 그 사이 나가는 장수만큼 Anlas 가 엉뚱한
       데로 간다(Codex 리뷰 2026-08-27).
    ⚠️ 옵션만 내리면 안 된다. Storyteller/Automation/Sequence 가 스위치의 주인이라
       런타임이 무장한 채 남는다 - 무료 사용량 0% 정지와 **같은 함수**를 쓴다.
    """
    try:
        from app.backend.server.generation_runner import stop_all_generation_loops

        messages = await stop_all_generation_loops(context, clients)
        if messages:
            messages.append(context._toast(
                "인페인트 세션을 여는 동안 자동 생성을 껐습니다", level="info"))
        for message in messages:
            await broadcast_json(clients, message)
    except Exception as exc:   # noqa: BLE001 - 정지 하나 때문에 세션 열기가 죽으면 안 된다
        print(f"[warn] inpaint could not stop auto generation: {exc}", flush=True)


def _drop_reference_inset_flags(params: dict[str, Any]) -> None:
    """결과에서 파생된 요청(Enhance · Upscale 등)은 레퍼런스 인셋 생성이 아니다 - 인셋 태그를 다시 넣게 하는 표식을 걷는다
    (사용자 지시 2026-10-18: 생성이 끝나면 split screen 을 회수 - 그것을 다시 붙이면 후처리에 부작용)."""
    for key in ("reference_inset_tag_required", "reference_inset_vertical", "_reference_inset_injected_tags"):
        params.pop(key, None)
    # 인페인트 세션 표식(`_inpaint_session_characters` - 세션 0명이면 0명)도 걷는다. 결과에서 파생된 요청은 세션이 아니다 -
    # 남기면 캐릭터 없는 인페인트 결과의 Enhance 가 지금 켠 메인 캐릭터까지 막는다(Codex 리뷰 2026-11-05). 세션 캐릭터가
    # 있던 결과는 `sketchbook_character_prompts` 가 그대로 남아 예전과 같다.
    params.pop("_inpaint_session_characters", None)
    # Inpaint 창의 요청 옵션(원본 덮기 등)도 같은 이유로 걷는다 - 인페인트 결과의 Outpaint 가 그 옵션을 이어받아
    # add_original_image 를 끄면 안 된다. 옵션은 Inpaint 창의 생성에만 건다(core/nai_inpaint_request_options.py).
    from core.nai_inpaint_request_options import DERIVED_REQUEST_DROP_KEYS

    for key in DERIVED_REQUEST_DROP_KEYS:
        params.pop(key, None)


def _upscale_token(context: WebSessionContext) -> str:
    """Upscale 에 쓸 토큰. 지목한 계정이 있으면 그 계정, 없으면 기본값(메인).

    ⚠️ 부하 분산 **정책**은 여기 안 태운다. 정책은 "생성을 나눠 담는" 규칙이고
       Upscale 은 그 회전에 들어 있지 않다 - 여기서 회전시키면 다음 생성의 차례가
       엉킨다. 사용자가 **명시적으로 지목한** 계정만 존중한다.
    """
    try:
        from core.nai_account_service import NaiAccountService

        service = NaiAccountService(context)
        forced = service.forced_account()
        if not forced:
            return ""
        for account_id, token in service.active_accounts():
            if account_id == forced:
                return token
    except Exception as exc:   # noqa: BLE001 - 계정 하나 때문에 업스케일이 죽으면 안 된다
        print(f"[warn] upscale account pick failed: {exc}", flush=True)
    return ""


def perform_nai_result_upscale(context: WebSessionContext, payload: dict[str, Any] | None):
    if context.get_api_mode() != "NAI":
        raise RuntimeError("NAI 2x upscale is available in NAI mode only")
    image_bytes, label, generation_params, prompt_context = resolve_result_image_action_source(context, payload)
    service = getattr(context, "api_service", None)
    if service is None:
        from core.api_service import APIService

        service = APIService(context)
        context.api_service = service
    # ⚠️ 토큰을 안 주면 `upscale_NAI` 가 메인 계정을 읽는다 - 사용자가 "이 계정만
    #    사용" 으로 보조 계정을 지목해 놓아도 **Upscale 만 메인에서 빠져나간다**
    #    (Codex 리뷰 2026-08-27). 화면이 가리키는 계정과 실제 과금이 갈린다.
    result = service.upscale_NAI(None, raw_bytes=image_bytes,
                                 token=_upscale_token(context))
    if not isinstance(result, dict) or result.get("status") != "success":
        raise RuntimeError(str((result or {}).get("message") or "NAI upscale failed"))

    params = copy.deepcopy(generation_params)
    restore_executed_character_params(params, this_image=True)
    pin_ref_picks(params)       # 이 그림을 손본다(Enhance · Upscale · Outpaint) - 캐릭터 칸 `ref:` 는 그때 고른 그림으로(2026-11-30)
    _drop_reference_inset_flags(params)
    _prompt_from_result_context(context, params, prompt_context)
    for key in ("credential", "schema_only", "options_model", "options_sampler", "options_scheduler", "options_resolution"):
        params.pop(key, None)
    for key in COMFYUI_LORA_REQUEST_KEYS:      # NAI 로 만드는 그림이다 - 외부 ComfyUI 의 LoRA 기록을 물려받지 않는다
        params.pop(key, None)
    params.update({
        "api_mode": "NAI",
        "result_upscale_request": True,
        "result_upscale_source_label": label,
        "_remote_queue_source": "Result Upscale",
        "_remote_queue_label": label,
    })
    source_item = _history_item_from_result_payload(context, payload)
    request = GenerationRequest(
        params=params,
        source_row=getattr(source_item, "source_row", None),
    )
    stored = context.result_store.add_api_result(result, request)
    if context._coerce_bool(context.auto_save_state.get("auto_save", True)):
        try:
            context.save_history_item(stored.item)
        except Exception:
            pass
    return stored, str(result.get("message") or "NAI 2x upscale complete")


def perform_nai_result_outpaint(context: WebSessionContext, payload: dict[str, Any] | None):
    if context.get_api_mode() != "NAI":
        raise RuntimeError("Outpainting is available in NAI mode only")
    image_bytes, label, generation_params, prompt_context = resolve_result_image_action_source(context, payload)
    service = getattr(context, "api_service", None)
    if service is None:
        from core.api_service import APIService

        service = APIService(context)
        context.api_service = service

    params = copy.deepcopy(generation_params)
    restore_executed_character_params(params, this_image=True)
    pin_ref_picks(params)       # 이 그림을 손본다(Enhance · Upscale · Outpaint) - 캐릭터 칸 `ref:` 는 그때 고른 그림으로(2026-11-30)
    _drop_reference_inset_flags(params)
    _prompt_from_result_context(context, params, prompt_context)
    for key in ("credential", "schema_only", "options_model", "options_sampler", "options_scheduler", "options_resolution"):
        params.pop(key, None)
    # 원본 항목(img2img/inpaint/이전 outpaint)에서 상속된 raw 바이트/비직렬화 값은 저장 params에
    # 절대 남기지 않는다(메타데이터/히스토리 직렬화 계약 + 결과스토어 비대화 방지, Codex 리뷰
    # HIGH). 또한 상속된 outpaint_canvas_bytes/outpaint_mask_bytes가 api 호출로 새 나가면
    # _single_pass_outpainting이 신규 자동 캔버스 생성을 건너뛰어(잘못된 캔버스) 버린다 →
    # dict(params) 이전에 제거해 새 image_bytes만 auto_outpainting으로 나가게 한다.
    for key in [
        k for k, v in list(params.items())
        if isinstance(v, (bytes, bytearray)) or k in ("full_mask_pil", "type", "cropped_image_request")
    ]:
        params.pop(key, None)
    for key in COMFYUI_LORA_REQUEST_KEYS:      # NAI 로 만드는 그림이다 - 외부 ComfyUI 의 LoRA 기록을 물려받지 않는다
        params.pop(key, None)
    params.update({
        "api_mode": "NAI",
        "result_outpaint_request": True,
        "result_outpaint_source_label": label,
        "_remote_queue_source": "Result Outpaint",
        "_remote_queue_label": label,
    })
    api_params = dict(params)
    api_params["type"] = "auto_outpainting"
    api_params["image_bytes"] = image_bytes
    result = service.call_generation_api(api_params)
    if not isinstance(result, dict) or result.get("status") != "success":
        raise RuntimeError(str((result or {}).get("message") or "Outpainting failed"))

    source_item = _history_item_from_result_payload(context, payload)
    request = GenerationRequest(
        params=params,
        source_row=getattr(source_item, "source_row", None),
    )
    stored = context.result_store.add_api_result(result, request)
    if context._coerce_bool(context.auto_save_state.get("auto_save", True)):
        try:
            context.save_history_item(stored.item)
        except Exception:
            pass
    return stored, str(result.get("message") or "Outpainting complete")


# ---- 결과 보정(Upscale · Outpaint · Enhance)의 중복 요청 (감사 2026-12-13 · 돈이 드는 경로) ----
# ⚠️ 같은 소켓의 명령은 수신 루프가 차례로 처리한다(websocket_session). 연타한 둘째 요청은 첫째가 끝난 뒤에야
#    읽혀, 경로가 빈 'current' 가 **방금 만든 보정 결과**를 원본으로 잡았다(1024 -> 2048 -> 4096 연쇄).
#    그래서 (1) 원본을 받은 순간에 못 박고(화면이 실어 보낸 `source_path` 가 있으면 그것),
#    (2) 창 둘 · 휴대폰 리모트처럼 **다른 소켓**에서 같은 원본의 같은 동작이 겹치면 진행 중인 것 하나로 합친다.
#    합쳐진 쪽도 자기 소켓에 같은 종료 상태를 받는다 - 상태는 요청한 소켓에만 가므로, 버리면 그 화면의 잠금이 안 풀린다.
#    같은 소켓의 연타는 서버에서 겹치지 않는다 - 그것은 화면의 잠금(client_request_id)이 막는다.
_RESULT_ACTION_INFLIGHT_ATTR = "_result_action_inflight"
_PINNED_SOURCE = "pinned"   # 'current' 가 아닌 값 - 고정한 항목이 사라져도 최신 결과로 조용히 넘어가지 않게


def _client_request_echo(command: dict[str, Any]) -> dict[str, str]:
    """화면이 실어 보낸 요청 ID 를 상태 메시지에 되돌려 줄 조각. 없으면(옛 클라이언트 · Agent CLI) 빈 dict - 메시지 모양이 그대로다."""
    value = str(command.get("client_request_id") or "").strip()[:120]
    return {"client_request_id": value} if value else {}


def _pin_result_source(context: WebSessionContext, command: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """누른 순간의 원본을 못 박은 명령 사본과, 그 원본을 가리키는 열쇠.

    - `path` 가 있으면 그대로 둔다(예전과 같다).
    - `path` 가 비었으면 `resolve_result_image_action_source` 는 **실행 시점의** `latest_item` 을 읽는다. 화면이 실어 보낸
      `source_path`(보고 있던 히스토리 항목) 또는 받은 순간의 `latest_item` 으로 못 박는다.
    - label 은 고정 전과 같은 값을 적는다(결과 메타의 source label 이 `__history_item__/...` 로 바뀌지 않게).
    """
    pinned = dict(command)
    rel_path = str(command.get("path") or "").strip()
    if rel_path:
        return pinned, "path:" + rel_path.replace("\\", "/").strip("/")
    file_path = str(command.get("file_path") or command.get("filePath") or "").strip()
    label = str(command.get("label") or file_path or "Result Image")
    source_path = str(command.get("source_path") or "").replace("\\", "/").strip().strip("/")
    if source_path:
        item = history_item_from_viewer_path(context, source_path)
        if item is None:
            # 보고 있던 그림이 히스토리에서 빠졌다 - 최신 결과로 바꿔 Anlas 를 쓰지 않는다.
            raise FileNotFoundError("Result image is unavailable")
    else:
        item = getattr(getattr(context, "result_store", None), "latest_item", None)
    item_path = str(getattr(item, "rel_path", "") or "") if item is not None else ""
    if not item_path:
        # 못 박을 원본이 없다(결과 없음) - 서로 다른 요청을 한 열쇠로 합치지 않는다(요청 ID 로만 합친다).
        return pinned, None
    pinned.update({"path": item_path, "source": _PINNED_SOURCE, "label": label})
    return pinned, "path:" + item_path


def _result_action_keys(action: str, source_key: str | None, echo: dict[str, str]) -> list[str]:
    keys = [f"{action}:{source_key}"] if source_key else []
    if echo:
        keys.append(f"{action}:request:{echo['client_request_id']}")
    return keys


def _result_action_table(context: WebSessionContext) -> dict[str, asyncio.Future]:
    table = getattr(context, _RESULT_ACTION_INFLIGHT_ATTR, None)
    if not isinstance(table, dict):
        table = {}
        setattr(context, _RESULT_ACTION_INFLIGHT_ATTR, table)
    return table


def _claim_result_action(
    context: WebSessionContext,
    keys: list[str],
) -> tuple[asyncio.Future | None, asyncio.Future | None]:
    """(진행 중인 같은 요청, 내 몫) - 둘 중 하나만 돌려준다. 열쇠가 없으면 둘 다 None(합치지 않는다).

    await 없이 확인하고 등록한다 - 이벤트 루프 한 바퀴 안이라 둘이 함께 '비었다' 고 보지 않는다.
    """
    if not keys:
        return None, None
    table = _result_action_table(context)
    for key in keys:
        ongoing = table.get(key)
        if ongoing is not None and not ongoing.done():
            return ongoing, None
    mine = asyncio.get_running_loop().create_future()
    for key in keys:
        table[key] = mine
    return None, mine


def _release_result_action(
    context: WebSessionContext,
    keys: list[str],
    mine: asyncio.Future | None,
    outcome: tuple[bool, str],
) -> None:
    """실패 · 취소 · 성공 어느 쪽이든 finally 에서 부른다 - 잠금이 남지 않게. 기다리던 쪽에는 결과를 넘긴다."""
    if mine is None:
        return
    table = _result_action_table(context)
    for key in keys:
        if table.get(key) is mine:
            table.pop(key, None)
    if not mine.done():
        mine.set_result(outcome)


async def handle_result_command(
    ws: WebSocket,
    context: WebSessionContext,
    clients: set[WebSocket],
    command: dict[str, Any],
    *,
    run_in_thread: AsyncRunner,
    enqueue_generation_request: GenerationEnqueue,
    start_generation_runner: GenerationRunnerStarter,
) -> bool:
    command_type = str(command.get("type") or "").strip()
    if command_type not in RESULT_COMMAND_TYPES:
        return False

    if command_type == "result_upscale":
        echo = _client_request_echo(command)
        await _send_json(ws, {
            "type": "result_upscale_state",
            "running": True,
            "success": None,
            "message": "NAI 2x upscale running",
            "runtime": "web",
            **echo,
        })
        keys: list[str] = []
        mine = None
        outcome: tuple[bool, str] = (False, "NAI 2x upscale failed")
        try:
            try:
                pinned, source_key = _pin_result_source(context, command)
                keys = _result_action_keys("upscale", source_key, echo)
                ongoing, mine = _claim_result_action(context, keys)
                if ongoing is None:
                    stored, message = await run_in_thread(perform_nai_result_upscale, context, pinned)
            except Exception as exc:
                message = f"NAI 2x upscale failed: {exc}"
                outcome = (False, message)
                await _send_json(ws, {
                    "type": "result_upscale_state",
                    "running": False,
                    "success": False,
                    "message": message,
                    "runtime": "web",
                    **echo,
                })
                await _send_json(ws, {
                    "type": "toast",
                    "level": "error",
                    "message": message,
                    "runtime": "web",
                })
                return True
            if ongoing is not None:
                # 다른 소켓에서 같은 원본의 Upscale 이 돌고 있다 - 한 번 더 부르지 않고 그 결과를 함께 받는다.
                ok, message = await asyncio.shield(ongoing)
                await _send_json(ws, {
                    "type": "result_upscale_state",
                    "running": False,
                    "success": ok,
                    "message": message,
                    "runtime": "web",
                    "merged": True,
                    **echo,
                })
                await _send_json(ws, {
                    "type": "toast",
                    "level": "success" if ok else "error",
                    "message": message,
                    "runtime": "web",
                })
                return True
            outcome = (True, message)
            await broadcast_image(clients, stored.item.webp_bytes, stored.image_meta)
            await broadcast_json(clients, context.result_store.viewer_new_image_payload(stored.item))
            for _evicted in stored.evicted_payloads:
                await broadcast_json(clients, _evicted)
            await broadcast_json(clients, context.auto_save_state_payload())
            await _send_json(ws, {
                "type": "result_upscale_state",
                "running": False,
                "success": True,
                "message": message,
                "runtime": "web",
                **echo,
            })
            await _send_json(ws, {
                "type": "toast",
                "level": "success",
                "message": message,
                "runtime": "web",
            })
            return True
        finally:
            _release_result_action(context, keys, mine, outcome)

    if command_type == "result_outpaint":
        echo = _client_request_echo(command)
        await _send_json(ws, {
            "type": "toast",
            "level": "info",
            "message": "Outpainting running",
            "runtime": "web",
        })
        # 화면 잠금을 풀 신호(더한 메시지 - 옛 화면은 모르는 type 이라 버린다). 토스트는 예전 그대로다.
        await _send_json(ws, {
            "type": "result_outpaint_state",
            "running": True,
            "success": None,
            "message": "Outpainting running",
            "runtime": "web",
            **echo,
        })
        keys = []
        mine = None
        outcome = (False, "Outpainting failed")
        try:
            try:
                pinned, source_key = _pin_result_source(context, command)
                keys = _result_action_keys("outpaint", source_key, echo)
                ongoing, mine = _claim_result_action(context, keys)
                if ongoing is None:
                    stored, message = await run_in_thread(perform_nai_result_outpaint, context, pinned)
            except Exception as exc:
                message = f"Outpainting failed: {exc}"
                outcome = (False, message)
                await _send_json(ws, {
                    "type": "toast",
                    "level": "error",
                    "message": message,
                    "runtime": "web",
                })
                await _send_json(ws, {
                    "type": "result_outpaint_state",
                    "running": False,
                    "success": False,
                    "message": message,
                    "runtime": "web",
                    **echo,
                })
                return True
            if ongoing is not None:
                ok, message = await asyncio.shield(ongoing)
                await _send_json(ws, {
                    "type": "toast",
                    "level": "success" if ok else "error",
                    "message": message,
                    "runtime": "web",
                })
                await _send_json(ws, {
                    "type": "result_outpaint_state",
                    "running": False,
                    "success": ok,
                    "message": message,
                    "runtime": "web",
                    "merged": True,
                    **echo,
                })
                return True
            outcome = (True, message)
            await broadcast_image(clients, stored.item.webp_bytes, stored.image_meta)
            await broadcast_json(clients, context.result_store.viewer_new_image_payload(stored.item))
            for _evicted in stored.evicted_payloads:
                await broadcast_json(clients, _evicted)
            await broadcast_json(clients, context.auto_save_state_payload())
            await _send_json(ws, {
                "type": "toast",
                "level": "success",
                "message": message,
                "runtime": "web",
            })
            await _send_json(ws, {
                "type": "result_outpaint_state",
                "running": False,
                "success": True,
                "message": message,
                "runtime": "web",
                **echo,
            })
            return True
        finally:
            _release_result_action(context, keys, mine, outcome)

    if command_type == "result_enhance":
        # Enhance is a paid, parallel-capable call, so it runs OFF the shared
        # generation queue (like NAI 2x upscale) rather than through
        # enqueue/run_generation_queue. That keeps it from toggling
        # is_generating and locking the Generate button, and lets it run
        # concurrently with a normal generation.
        from app.backend.server.generation_commands import generation_service
        from app.backend.server.generation_runner import _auto_save_generated_history_item

        echo = _client_request_echo(command)
        keys = []
        mine = None
        outcome = (False, "Enhance failed")
        pinned = command

        def _build_enhance_dispatch():
            generation_command, enhance_state = prepare_result_enhance_command(context, pinned)
            dispatch = generation_service(context).enqueue_remote_request(generation_command, enqueue=False)
            return dispatch, enhance_state

        try:
            try:
                pinned, source_key = _pin_result_source(context, command)
                # 합치기는 유료인 NAI 만. WEBUI Enhance 는 화면도 일부러 연달아 보내게 둔다(로컬 · 무료) - 원본 고정만 한다.
                nai = str(context.get_api_mode() or "").upper() == "NAI"
                keys = _result_action_keys("enhance", source_key if nai else None, echo)
                ongoing, mine = _claim_result_action(context, keys)
                if ongoing is None:
                    dispatch, enhance_state = await run_in_thread(_build_enhance_dispatch)
            except Exception as exc:
                message = f"Enhance request failed: {exc}"
                outcome = (False, message)
                await _send_json(ws, {
                    "type": "result_enhance_state",
                    "running": False,
                    "success": False,
                    "message": message,
                    "runtime": "web",
                    **echo,
                })
                await _send_json(ws, {
                    "type": "toast",
                    "level": "error",
                    "message": message,
                    "runtime": "web",
                })
                return True
            if ongoing is not None:
                ok, message = await asyncio.shield(ongoing)
                await _send_json(ws, {
                    "type": "result_enhance_state",
                    "running": False,
                    "success": ok,
                    "message": message,
                    "runtime": "web",
                    "merged": True,
                    **echo,
                })
                await _send_json(ws, {
                    "type": "toast",
                    "level": "success" if ok else "error",
                    "message": message,
                    "runtime": "web",
                })
                return True
            if not dispatch.ok or dispatch.request is None:
                outcome = (False, str(dispatch.blocked_reason or "Enhance failed"))
                await _send_json(ws, dispatch.websocket_payload())
                await _send_json(ws, {
                    "type": "result_enhance_state",
                    "running": False,
                    "success": False,
                    "message": dispatch.blocked_reason,
                    "runtime": "web",
                    **echo,
                })
                await _send_json(ws, {
                    "type": "toast",
                    "level": "error",
                    "message": dispatch.blocked_reason,
                    "runtime": "web",
                })
                return True
            enhance_request_id = str(dispatch.request.request_id)
            await _send_json(ws, {**enhance_state, **echo})
            await _send_json(ws, {
                "type": "result_enhance_state",
                "running": True,
                "success": None,
                "message": "Enhance running",
                "request_id": enhance_request_id,
                "runtime": "web",
                **echo,
            })
            try:
                stored = await run_in_thread(generation_service(context).execute_request, dispatch.request)
            except Exception as exc:
                message = f"Enhance failed: {exc}"
                outcome = (False, message)
                await _send_json(ws, {
                    "type": "result_enhance_state",
                    "running": False,
                    "success": False,
                    "message": message,
                    "request_id": enhance_request_id,
                    "runtime": "web",
                    **echo,
                })
                await _send_json(ws, {
                    "type": "toast",
                    "level": "error",
                    "message": message,
                    "runtime": "web",
                })
                return True
            outcome = (True, "Enhance complete")
            await _auto_save_generated_history_item(context, stored.item)
            await broadcast_image(clients, stored.item.webp_bytes, stored.image_meta)
            await broadcast_json(clients, context.result_store.viewer_new_image_payload(stored.item))
            for _evicted in stored.evicted_payloads:
                await broadcast_json(clients, _evicted)
            await broadcast_json(clients, context.auto_save_state_payload())
            await _send_json(ws, {
                "type": "result_enhance_state",
                "running": False,
                "success": True,
                "message": "Enhance complete",
                "request_id": enhance_request_id,
                "runtime": "web",
                **echo,
            })
            await _send_json(ws, {
                "type": "toast",
                "level": "success",
                "message": "Enhance complete",
                "runtime": "web",
            })
            return True
        finally:
            _release_result_action(context, keys, mine, outcome)

    if command_type == "set_result_enhance_config":
        config = normalize_result_enhance_config(context, command)
        context.result_enhance_config = {
            "upscale": config["upscale"],
            "strength": config["strength"],
            "noise": config["noise"],
        }
        await _send_json(ws, {**config, "_session_echo": True})
        await _send_json(ws, {
            "type": "toast",
            "level": "success",
            "message": "Enhance settings updated",
            "runtime": "web",
        })
        return True

    action = str(command.get("action") or "image_action")
    if action not in {"img2img", "inpaint"}:
        await _send_json(ws, {
            "type": "toast",
            "level": "error",
            "message": "Unsupported result image action",
            "runtime": "web",
        })
        return True
    if context.get_api_mode() != "NAI":
        await _send_json(ws, {
            "type": "toast",
            "level": "error",
            "message": "Img2Img/Inpaint is available in NAI mode only",
            "runtime": "web",
        })
        return True
    try:
        image_bytes, label, generation_params, prompt_context = await run_in_thread(
            resolve_result_image_action_source,
            context,
            command,
        )
        # External images (imported/saved) carry no in-app params, so without this the
        # img2img/inpaint window would inherit the CURRENT prompt box instead of the
        # image's own prompt. Recover prompt/negative from the image's embedded NAI
        # metadata when the in-app prompt is missing.
        generation_params, prompt_context = await run_in_thread(
            _enrich_img2img_source_prompt,
            image_bytes,
            generation_params,
            prompt_context,
        )
        # 진입 해상도 옵션. 값이 아예 없으면 기존 동작(강제 1MP)을 유지한다 -
        # 옛 클라이언트가 이 키를 안 보내도 요금·결과가 달라지면 안 된다.
        raw_resize = command.get("resize_1mp")
        resize_1mp = True if raw_resize is None else context._coerce_bool(raw_resize)
        state = await run_in_thread(
            context.open_img2img_session_from_bytes,
            image_bytes,
            label=label,
            mode=action,
            generation_params=generation_params,
            prompt_context=prompt_context,
            resize_1mp=resize_1mp,
        )
    except Exception as exc:
        await _send_json(ws, {
            "type": "toast",
            "level": "error",
            "message": f"Image action failed: {exc}",
            "runtime": "web",
        })
        return True
    # 세션이 열렸으니 도는 것을 멈춘다 - 화면은 인페인트인데 t2i 가 계속 나가면 안 된다.
    await stop_loops_for_inpaint(context, clients)
    # ⚠️ **보낸 소켓에만 주면 안 된다.** 세션은 백엔드 하나를 여럿이 나눠 쓰는 것인데,
    #    이쪽만 알면 다른 탭·모바일 화면은 잠기지 않은 채 남아 옛 캐릭터를 보면서
    #    같은 세션에 생성을 건다(HTTP 업로드 경로는 처음부터 broadcast 였다 -
    #    같은 동작인데 길에 따라 갈렸다. Codex 리뷰 2026-08-26).
    await broadcast_json(clients, state)
    await _send_json(ws, {
        "type": "toast",
        "level": "success",
        "message": f"{'Inpaint' if action == 'inpaint' else 'Img2Img'} session ready",
        "runtime": "web",
    })
    return True
