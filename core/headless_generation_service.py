"""Headless Remote Web generation request normalization.

Round 35 keeps generation dispatch PyQt-free by turning the Remote Web payload
into the same queue request shape used by the desktop controller. Actual image
API execution is moved in a later round; this service owns the request contract
and queue handoff only.
"""

from __future__ import annotations

from dataclasses import dataclass
import random
import re
from typing import Any

import pandas as pd

from core import comfyui_character_prompt
from core.auto_generation_flags import apply_interactive_generation_gate, is_special_request
from core.generation_access_policy import access_policy, generation_dispatch, generation_operation
from core.event_stream_vibe import (
    EVENT_STREAM_VIBE_MARKER_KEY,
    strip_event_stream_vibe_params,
)
from core.extension_runtime import ext_lineage_fields
from core.generation_request import (
    GenerationRequest,
    strip_session_pool_controls,
    NAICharacterData,
    NAICharacterReferenceData,
    NAIVibeTransferData,
)
from core.headless_result_service import HeadlessStoredResult
from core.nai_model_contract import (
    NAI_LEGACY_KEY_ALIASES,
    apply_nai_fixed_params,
    normalize_nai_model_key,
    resolve_nai_model_for_context,
)
from core.nai_model_registry import UnknownNaiModelError
from core.resolution_utils import snap_resolution_to_multiple
from core.web_session_context import WebSessionContext


TOKEN_KEYS = {
    "NAI": "nai_token",
    "WEBUI": "webui_url",
    "COMFYUI": "comfyui_url",
}

SCHEMA_ONLY_KEYS = {
    "type",
    "schema_only",
    "options_model",
    "options_model_meta",
    "options_sampler",
    "options_scheduler",
    "options_resolution",
    "steps_range",
    "nai_flags_enabled",
}

DERIVED_GENERATION_PARAM_KEYS = (
    "api_mode",
    "model",
    "sampler",
    "scheduler",
    "steps",
    "width",
    "height",
    "resolution",
    "seed",
    "cfg_scale",
    "cfg_rescale",
    "negative_prompt",
)


def _safe_str(value: Any) -> str:
    try:
        return str(value)
    except (SystemExit, Exception):
        return "<unrepresentable>"


def _safe_repr(value: Any) -> str:
    try:
        return repr(value)
    except (SystemExit, Exception):
        return "<unrepresentable>"


def _event_safe_copy(value: Any, _depth: int = 0) -> Any:
    """dispatched 이벤트에 싣는 params 값의 fail-closed **무예외** 재귀 안전 사본.

    dict/list/tuple/set은 새 컨테이너로 재구성하고, 불변 스칼라는 그대로 통과,
    bytes는 불변 사본, 그 외 알 수 없는 타입은 **참조 대신 repr 문자열**로
    대체한다 — deepcopy 실패 폴백으로 원본 컨테이너가 노출되는 구멍을 없앤다
    (구독자가 무엇을 변조해도 실행 대기 중인 GenerationRequest.params에 절대
    닿지 않는다). 전체가 try로 감싸여 있어 적대적 컨테이너(items()/iteration/
    __str__이 예외를 던지는 서브클래스)도 사본 구성을 터뜨리지 못한다 — 요청이
    이미 큐에 들어간 뒤의 publish가 누락되는 split-brain을 차단한다.
    """
    try:
        if _depth > 6:
            return _safe_repr(value)
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, dict):
            return {
                _safe_str(key): _event_safe_copy(item, _depth + 1)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple, set)):
            return [_event_safe_copy(item, _depth + 1) for item in value]
        if isinstance(value, (bytes, bytearray)):
            return bytes(value)
        return _safe_repr(value)
    except (SystemExit, Exception):
        return "<unrepresentable>"


class NaiCharacterDataError(ValueError):
    """캐릭터 데이터가 NAI 로 나갈 수 없는 모양이다(개수 상한·길이 불일치 등).

    ⚠️ 조용히 넘어가면 캐릭터 없는 그림이 나가고 Anlas 만 쓴다. 생성을 막고
       이유를 화면에 보여 준다 - 모델 해석 실패와 같은 통로다.
    """


class TransientGenerationError(RuntimeError):
    """요청을 보내기 전 연결이 끊겨 생성이 넘어졌다(API 결과의 `transient` 표식 - 소켓 연결 · TLS 핸드셰이크).

    러너는 이 실패로 Auto Gen 을 끝내지 않고 잠시 뒤 이어 간다(generation_runner 참고).
    """


@dataclass
class HeadlessGenerationDispatch:
    request: GenerationRequest | None
    api_mode: str
    blocked_reason: str = ""
    # 시퀀스 구문(:begin/:seq/:end)이면 큐에 들어간 컷 수. `request` 는 첫 컷이다.
    sequence_count: int = 1
    # 고른 모델을 레지스트리가 몰라서 막혔다 - 화면이 PARAMS 를 열어 다시 고르게 안내한다.
    model_unknown: bool = False

    @property
    def request_id(self) -> str:
        return self.request.request_id if self.request is not None else ""

    @property
    def ok(self) -> bool:
        return self.request is not None and not self.blocked_reason

    def websocket_payload(self) -> dict[str, Any]:
        if not self.ok:
            return {
                "type": "generation_dispatched",
                "ok": False,
                "api_mode": self.api_mode,
                "message": self.blocked_reason,
                # ⚠️ 새 메시지 타입을 만들지 않고 필드만 더한다 - 웹 스모크 계약이 타입을 순서대로 센다.
                "model_unknown": self.model_unknown,
            }

        params = self.request.params
        prompt_run_id = str(getattr(self.request, "prompt_run_id", "") or params.get("prompt_run_id") or "")
        return {
            "type": "generation_dispatched",
            "ok": True,
            "request_id": self.request.request_id,
            "generation_request_id": self.request.request_id,
            "prompt_run_id": prompt_run_id,
            "api_mode": self.api_mode,
            "priority": self.request.priority,
            "queued": True,
            "sequence_count": int(self.sequence_count or 1),
            "params": {
                "width": params.get("width"),
                "height": params.get("height"),
                "model": params.get("model"),
                "sampler": params.get("sampler"),
                "scheduler": params.get("scheduler"),
                "steps": params.get("steps"),
                "cfg_scale": params.get("cfg_scale"),
                "seed": params.get("seed"),
                # 이 디스패치가 Interactive 것인지. 프론트의 '시드 고정' 이 **그 모드의**
                # 마지막 시드만 잡아야 하는데, 이 payload 는 화이트리스트라 구분할
                # 단서가 없었다 — 캐릭터 뷰어·프리셋이 중간에 끼면 남의 시드를 문다.
                "interactive_mode_request": bool(params.get("interactive_mode_request")),
                "has_prompt": bool(params.get("input")),
                "has_negative_prompt": bool(params.get("negative_prompt")),
                "credential_configured": bool(params.get("credential")),
            },
        }


def _isq_crop_result(api_result: dict[str, Any], params: dict[str, Any]) -> None:
    """I.Sequence 연쇄 프레임이면 결과를 **새로 생긴 절반**으로 줄인다(제자리 수정).

    ⚠️ `image` 와 `raw_bytes` 를 **함께** 갈아야 한다. `add_api_result` 는 raw_bytes 가
       있으면 그것을 파일로 쓰고 image 로는 WebP 를 만든다 - 하나만 자르면 저장 PNG 는
       캔버스인데 화면 썸네일만 컷인 상태가 된다.
    ⚠️ 표식은 `inpaint_sequence_canvas` 다. 1컷(t2i)에는 없으므로 안 잘린다 - 연쇄가
       씨앗을 고를 때 쓰는 표식과 **같은 것**이라 두 자리가 갈라지지 않는다.
    """
    if not params.get("inpaint_sequence_canvas"):
        return
    try:
        from utils.sequence_canvas_chain import crop_result, crop_result_png

        direction = "vertical" if str(params.get("inpaint_sequence_direction") or "") == "vertical"             else "horizontal"
        raw = api_result.get("raw_bytes")
        if isinstance(raw, (bytes, bytearray)):
            api_result["raw_bytes"] = crop_result_png(bytes(raw), direction)
        image = api_result.get("image")
        if image is not None:
            api_result["image"] = crop_result(image, direction)
    except Exception as exc:   # noqa: BLE001 - 자르기 하나 때문에 결과를 잃지 않는다
        print(f"[warn] i.sequence crop failed: {ascii(exc)}", flush=True)


def credential_for_mode(context: Any, api_mode: str) -> str:
    """생성 요청이 실을 자격 - 일반 생성 · Automation · Storyteller 가 같은 판별을 쓴다.

    COMFYUI + 내장 엔진(comfyui_engine=managed) = 내부 식별자. 외부 주소는 보지 않는다.
    설치 준비 여부는 여기서 묻지 않는다 - 생성 때 ENGINE_NOT_READY 로 처리된다.
    """
    from core.anima_engine import integration
    mode = str(api_mode or "").strip().upper()
    if mode == "COMFYUI" and integration.managed_selected(context):
        return integration.MANAGED_CREDENTIAL
    token_key = TOKEN_KEYS.get(mode, "nai_token")
    return str(context.secure_token_manager.get_token(token_key) or "")


class HeadlessGenerationService:
    """Create queue-ready generation requests without desktop widgets."""

    def __init__(self, context: WebSessionContext):
        self.context = context

    @generation_dispatch
    def enqueue_remote_request(
        self,
        command: dict[str, Any] | None = None,
        *,
        enqueue: bool = True,
    ) -> HeadlessGenerationDispatch:
        command = command if isinstance(command, dict) else {}
        api_mode = self._normalize_mode(command)
        credential = self._credential_for_mode(api_mode)
        if not credential:
            return HeadlessGenerationDispatch(
                request=None,
                api_mode=api_mode,
                blocked_reason=f"{api_mode} credential is not configured.",
            )

        params = self._normalized_params(command, api_mode, credential)
        if not params.get("preset_bench_request") and self.is_sequence_command_text(params.get("_raw_input")):
            if not enqueue or params.get("_session_pool_character") or params.get("_temporary_character"):
                # Enhance 같은 비-큐 경로는 요청 하나만 돌려줄 수 있다 - N 컷을 놓을 자리가 없다.
                return HeadlessGenerationDispatch(
                    request=None, api_mode=api_mode,
                    blocked_reason="시퀀스 구문(:begin/:seq/:end)은 이 경로에서 쓸 수 없습니다.",
                )
            return self._enqueue_sequence(command, params, api_mode)
        return self._dispatch_params(command, params, api_mode, enqueue=enqueue)

    def _dispatch_params(
        self,
        command: dict[str, Any],
        params: dict[str, Any],
        api_mode: str,
        *,
        enqueue: bool,
        shared_nai: tuple | None = None,
        shared_capture: dict | None = None,
        share_roll: bool = False,
    ) -> HeadlessGenerationDispatch:
        """정규화된 params 하나를 요청 하나로 만든다(큐 삽입 · 런 연결 · 이벤트 발행까지).
        `shared_nai` 가 있으면 캐릭터·Vibe·레퍼런스를 새로 뽑지 않고 그것을 쓴다 -
        시퀀스의 전 컷이 첫 컷의 캐릭터를 공유한다(사용자 지정 2026-09-13)."""
        source_row = self._source_row(params)
        params.pop("_source_row_data", None)
        params.pop("_source_name", None)
        nai_model_spec = None
        if api_mode == "NAI":
            # 요청이 실어 온 옛 계보 키(`NAID5.0F`)는 여기서 지금 키로 - 파라미터 목(`set_param`)을 안 거치고
            # `overrides` 로 바로 오는 길이 있다(Enhance 는 원본 생성 파라미터를 통째로 싣는다 · Codex 리뷰).
            # ⚠️ 옛 계보 키만이다. 모르는 키를 다른 모델로 바꾸는 판단은 하지 않는다(아래 엄격한 판정).
            try:
                key = normalize_nai_model_key(params.get("model"))
                if params.get("preset_bench_request") and "model" in command.get("overrides", {}) and not key:
                    raise UnknownNaiModelError(key)
                legacy_key = NAI_LEGACY_KEY_ALIASES.get(key)
                if legacy_key:
                    # 업데이트 전에 등록된 동명 커스텀이 있으면 그 모델을 그대로 쓴다.
                    getter = getattr(self.context, "_nai_model_registry", None)
                    if not callable(getter) or not getter().has_key(key):
                        params["model"] = legacy_key
                nai_model_spec = resolve_nai_model_for_context(
                    self.context,
                    params.get("model") or "NAID4.5F",
                )
            except UnknownNaiModelError as exc:
                # 생성 버튼은 **여기서** 막힌다(러너까지 안 간다). 원문을 그대로 보내면
                # "등록되지 않은 NAI 모델 키입니다" 만 뜨고 PARAMS 안내도 없었다(사용자 제보 2026-10-21).
                return HeadlessGenerationDispatch(
                    request=None,
                    api_mode=api_mode,
                    blocked_reason=exc.reselect_message,
                    model_unknown=True,
                )
            except (KeyError, RuntimeError, ValueError) as exc:
                return HeadlessGenerationDispatch(
                    request=None,
                    api_mode=api_mode,
                    blocked_reason=str(exc),
                )
        needs_character_slots = (params.get("_session_pool_character") or params.get("_temporary_character")
                                 or (params.get("preset_bench_request") and params.get("characters")))
        if needs_character_slots and nai_model_spec is not None and not nai_model_spec.uses_v4_payload:
            return HeadlessGenerationDispatch(None, api_mode, "캐릭터 슬롯을 지원하는 NAI 모델을 선택해 주세요.")
        base_negative = str(params.get("negative_prompt") or "")
        # 프롬프트 런 판정과 작가 기록은 current_prompt_context 를 읽는다 - Auto Gen 프리페치가 그것을 잠깐 바꿔 두는
        # 구간과 겹치면 다음 컷의 맥락을 읽어 이 그림의 기록을 잃는다(Codex 리뷰). 위 전개와 같은 잠금으로 묶는다.
        from core.headless_random_prompt_service import pipeline_swap_lock

        with pipeline_swap_lock(self.context):
            params.pop("_danbooru_weight_direct_run", None)
            prompt_run_id = self._prompt_run_id_for_command(command, params)
            if not prompt_run_id:
                prompt_run_id = self._create_direct_prompt_run(command, params, source_row)
                # Editing only text outside the remembered region creates a fresh
                # direct run. This is not a replay; never trust a carried marker.
                params["_danbooru_weight_direct_run"] = prompt_run_id
            if prompt_run_id:
                params["prompt_run_id"] = prompt_run_id
                # 조건부 규칙(neg 타겟)이 이 프롬프트 런에 기록한 네거티브 조작을 병합한다.
                # Direct requests record freshly evaluated negative-only operations.
                self._apply_conditional_negative(params, prompt_run_id)
            self._capture_linked_artist(params, prompt_run_id)
        priority = self._priority(command)
        self._capture_queued_characters(params, api_mode, shared_capture, share_roll=share_roll)
        try:
            if shared_nai is not None:
                nai_characters, nai_vibe_transfer, nai_character_reference = shared_nai
            else:
                nai_characters, nai_vibe_transfer, nai_character_reference = self._extract_nai_data(
                    params, api_mode
                )
        except NaiCharacterDataError as exc:
            return HeadlessGenerationDispatch(
                request=None,
                api_mode=api_mode,
                blocked_reason=f"캐릭터 프롬프트를 보낼 수 없습니다: {exc}",
            )
        self._capture_pe_preset(params, api_mode)
        params["_api_access_revision"] = access_policy(self.context).revision
        request = GenerationRequest(
            params=params,
            source_row=source_row,
            priority=priority,
            max_retries=0,
            nai_characters=nai_characters,
            nai_vibe_transfer=nai_vibe_transfer,
            nai_character_reference=nai_character_reference,
            nai_model_spec=nai_model_spec,
            prompt_run_id=prompt_run_id,
            base_negative_prompt=base_negative,
        )
        params["generation_request_id"] = request.request_id
        if params.get("result_enhance_request"):
            params["result_enhance_request_id"] = request.request_id

        queue_manager = self.context.generation_queue_manager
        if enqueue:
            if priority > 0:
                queue_manager.enqueue_with_priority(request)
            else:
                queue_manager.enqueue_request(request)

        self.context.last_generation_request = request
        self.context.last_generation_params = params
        if prompt_run_id:
            # 큐 삽입 이후~dispatched 발행 이전의 비치명 부수효과(런 연결/파생 기록)는
            # 격리한다 — 여기서 예외가 새면 요청은 큐에 있는데 dispatched 이벤트만
            # 누락되는 split-brain이 된다(이벤트를 계약으로 쓰는 확장이 요청을 영영
            # 못 보고, 호출자 재시도 시 중복 enqueue 위험).
            try:
                linker = getattr(self.context, "link_generation_to_prompt_run", None)
                if callable(linker):
                    linker(prompt_run_id, request.request_id)
                derived_recorder = getattr(self.context, "record_prompt_run_derived", None)
                if callable(derived_recorder):
                    derived_recorder(
                        prompt_run_id,
                        {
                            "generation_request_id": request.request_id,
                            "generation_params": self._derived_generation_params(params),
                        },
                    )
            except Exception as exc:
                print(
                    "Headless Remote: prompt run linkage failed (request still queued) - "
                    f"{_safe_repr(exc)}",
                    flush=True,
                )
        # Extension 표면(v1): source=명령 type(버튼 generate/depth_generate/프리셋 경로
        # 구분), ext_origin=확장이 enqueue_generation으로 만든 파생 요청 식별(재귀 가드),
        # params=자격증명·내부(_*) 키를 제외한 읽기 전용 스냅샷(값은 원본 참조 공유 —
        # 구독자는 변조 금지).
        # 구독자(확장)가 중첩 컨테이너를 변조해 실행 대기 중인 요청 params를
        # 오염시키지 못하도록 fail-closed 안전 사본을 발행한다(원본 컨테이너
        # 참조는 어떤 경우에도 이벤트에 실리지 않는다). 키 문자열화도 무예외
        # 경로(_safe_str)로 — __str__이 던지는 적대적 키가 스냅샷 구성을 터뜨려
        # enqueue 이후의 publish를 누락시키지 않게 한다.
        event_params = {}
        for key, value in params.items():
            safe_key = _safe_str(key)
            if safe_key == "credential" or safe_key.startswith("_"):
                continue
            event_params[safe_key] = _event_safe_copy(value)
        # source도 무예외 경로로 — 적대적 command type(__str__/__bool__ raising)이
        # enqueue 이후의 publish를 누락시키지 않게 한다.
        raw_source = command.get("type")
        self.context.publish("generation_request_dispatched", {
            "request_id": request.request_id,
            "generation_request_id": request.request_id,
            "prompt_run_id": prompt_run_id,
            "api_mode": api_mode,
            "priority": priority,
            "source": _safe_str(raw_source) if raw_source is not None else "",
            **ext_lineage_fields(params),
            "params": event_params,
        })
        print(
            "Headless Remote: generation request queued "
            f"id={request.request_id[:8]} mode={api_mode} "
            f"size={params.get('width')}x{params.get('height')}",
            flush=True,
        )
        return HeadlessGenerationDispatch(request=request, api_mode=api_mode)

    # ------------------------------------------------------------------
    # 시퀀스 구문 (:begin / :seq / :end) - Dev0714 패리티
    # ------------------------------------------------------------------
    #
    # 파서(`core/sequence_parser.py`)는 v2.0.0 부터 살아 있었지만 **부르는 곳이 없었다** -
    # 유일한 호출자였던 Qt `generation_controller` 가 헤드리스 전환 때 함께 지워졌고,
    # 그 뒤로 `:seq1 smile` 같은 구문이 태그로 그대로 NAI 에 나갔다(버그 리포트 2026-09-11 #2).
    #
    # 여기(목)에 거는 이유: `enqueue_remote_request` 를 부르는 진입로가 17곳이다(Generate ·
    # Auto Gen · 프리셋 · 캐릭터 뷰어 · 확장 …). Generate 하나만 고치면 나머지에서는 여전히
    # 구문이 태그로 나간다. 사용자 지정 2026-09-13: "enqueue 해야 캐릭터 프롬프트가 고정된다" -
    # 컷마다 캐릭터를 다시 뽑지 않고 **첫 컷의 NAI 데이터를 전 컷이 공유**한다.
    #
    # Dev0714 규칙(future01 `_handle_sequence_generation`, 옮길 때 지킨 것):
    #   1. 공통 구간(prefix · begin · end)의 와일드카드는 **한 번만** 전개해 전 컷이 같은 값.
    #      `:seq` 안의 와일드카드는 컷마다 새로(실행 시점 `_expand_input_wildcards`가 한다).
    #   2. 해상도는 첫 세트 기준 - `resolution:WxH` 가 있으면 그 값, 없으면 지금 설정.
    #      ⚠️ 2026-10-21 부터 Dev0714 와 다르다(사용자 제보 · 지시): 컷에 제 `resolution:WxH` 가 있으면
    #      그 컷은 그 값을 쓴다(`seed:N` 과 같은 방식). 없는 컷만 첫 세트 기준을 따른다.
    #   3. 컷별 `seed:N` 을 읽고 프롬프트에서 지운다. 없으면 NAI 는 시드 미고정일 때 컷마다
    #      새 시드, WEBUI/ComfyUI 는 기본 시드 유지.
    #   4. 네거티브(공통 구간에서 `-태그` 로 옮겨진 것 포함)는 전 컷 공유.
    #   5. 전 컷을 큐에 일괄 등록.
    #   6. 검증 실패(`:begin`/`:end` 중복 · 순서 역전 · `:seq` 0개)는 생성하지 않고 알린다.
    _SEQ_SEED_RE = re.compile(r"seed:(\d+),?\s*", re.IGNORECASE)
    _SEQ_RESOLUTION_RE = re.compile(r"resolution:(\d+)x(\d+),?\s*", re.IGNORECASE)

    @staticmethod
    def is_sequence_command_text(text: Any) -> bool:
        from core.sequence_parser import SequenceParser

        return isinstance(text, str) and bool(text.strip()) and SequenceParser.is_sequence_prompt(text)

    def _enqueue_sequence(
        self, command: dict[str, Any], params: dict[str, Any], api_mode: str,
    ) -> HeadlessGenerationDispatch:
        """시퀀스 프롬프트를 컷 N개로 갈라 전부 큐에 넣는다. 반환은 **첫 컷**의 dispatch 에
        `sequence_count` 를 실은 것 - 기존 호출자는 request 하나만 보므로 그대로 동작한다."""
        from core.sequence_parser import SequenceParser

        raw = str(params.get("_raw_input") or params.get("input") or "")
        try:
            parsed = SequenceParser.parse_prompt(raw)
        except ValueError as exc:
            return HeadlessGenerationDispatch(request=None, api_mode=api_mode,
                                              blocked_reason=f"시퀀스 파싱 오류: {exc}")
        ok, message = SequenceParser.validate_structure(parsed)
        if not ok:
            return HeadlessGenerationDispatch(request=None, api_mode=api_mode,
                                              blocked_reason=f"시퀀스 검증 실패: {message}")
        parsed = self._expand_sequence_static_sections(parsed, params)
        prompt_sets = SequenceParser.generate_prompt_sets(parsed)
        if not prompt_sets:
            return HeadlessGenerationDispatch(request=None, api_mode=api_mode,
                                              blocked_reason="시퀀스에 컷이 없습니다.")

        width, height = self._sequence_resolution(prompt_sets[0], params)
        sizes: list[str] = []
        # 컷 자신의 해상도는 **그 `:seq` 원문**에서 찾는다 - 합친 세트에서 찾으면 prefix · begin 의 값이
        # 먼저 잡히고, 값 없는 컷이 end 의 값을 집는다(Codex 리뷰). prompt_sets 와 1:1 이다.
        cut_sources = list(parsed.get("sequences") or [])
        seed_fixed = self._to_bool(params.get("seed_fixed"))
        # 관리형 ANIMA 참조의 캐릭터 문장(reference.snapshot 이 input 끝에 실었다) - 컷 글로 input 을 바꾸면 빠지므로
        # 컷마다 다시 싣는다. 참조 칸(해시)은 params 의 _anima_reference 로 그대로 넘어간다(Codex 리뷰 2026-11-06).
        captured_ref = params.get("_anima_reference")
        ref_block = captured_ref.get("prompt") if isinstance(captured_ref, dict) else ""
        shared_nai: tuple | None = None
        shared_capture: dict | None = None
        first: HeadlessGenerationDispatch | None = None
        total = len(prompt_sets)
        for index, text in enumerate(prompt_sets, 1):
            cut = dict(params)
            seed_match = self._SEQ_SEED_RE.search(text)
            if seed_match:
                cut["seed"] = int(seed_match.group(1))
                text = self._SEQ_SEED_RE.sub("", text).strip().strip(",").strip()
            elif api_mode == "NAI" and not seed_fixed:
                # `_normalize_numbers` 가 이미 시드 하나를 뽑아 params 에 박았다 - 그대로
                # 복사하면 전 컷이 **같은 시드**가 된다. Dev0714 처럼 컷마다 새로 뽑는다.
                cut["seed"] = random.randint(0, 9_999_999_999)
            own = str(cut_sources[index - 1]) if index - 1 < len(cut_sources) else ""
            cut_width, cut_height = self._sequence_resolution(own, params, fallback=(width, height))
            text = self._SEQ_RESOLUTION_RE.sub("", text).strip().strip(",").strip()
            cut["_raw_input"] = text
            if ref_block:
                from core.anima_engine.reference import with_block
                text = with_block(text, ref_block)
            cut["input"] = text
            cut["width"] = cut_width
            cut["height"] = cut_height
            cut["resolution"] = f"{cut_width} x {cut_height}"
            sizes.append(f"{cut_width}x{cut_height}")
            cut["_sequence_cut"] = {"index": index, "total": total}
            dispatch = self._dispatch_params(command, cut, api_mode, enqueue=True, shared_nai=shared_nai,
                                             shared_capture=shared_capture, share_roll=True)
            if not dispatch.ok or dispatch.request is None:
                queued = index - 1
                reason = dispatch.blocked_reason or "요청을 만들지 못했습니다."
                if queued:
                    reason = f"시퀀스 {index}/{total}번째 컷에서 막혔습니다({queued}컷은 큐에 있음): {reason}"
                return HeadlessGenerationDispatch(request=None, api_mode=api_mode, blocked_reason=reason,
                                                  model_unknown=dispatch.model_unknown)
            if shared_nai is None:
                request = dispatch.request
                shared_nai = (request.nai_characters, request.nai_vibe_transfer, request.nai_character_reference)
                from core.character_settings import QUEUED_CHARACTER_CAPTURE_KEY

                shared_capture = request.params.get(QUEUED_CHARACTER_CAPTURE_KEY)
            if first is None:
                first = dispatch
        assert first is not None
        first.sequence_count = total
        print(f"Headless Remote: sequence prompt queued cuts={total} sizes={','.join(sizes)}", flush=True)
        return first

    def _expand_sequence_static_sections(self, parsed: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        """공통 구간(prefix · begin · end)의 와일드카드·프리셋·`-태그` 를 **지금 한 번** 전개한다.
        `:seq` 구간은 원문으로 둔다 - 실행 시점에 컷마다 새로 뽑힌다(Dev0714 규칙 1).
        공통 구간에서 네거티브로 옮겨진 `-태그` 는 params 의 네거티브에 쌓여 전 컷이 공유한다."""
        expanded = dict(parsed)
        negative = str(params.get("negative_prompt") or "")
        for section in ("prefix", "begin", "end"):
            text = str(expanded.get(section) or "")
            if not text.strip():
                continue
            probe = {"input": text, "negative_prompt": negative}
            self._expand_input_wildcards(probe)
            expanded[section] = str(probe.get("input") or "")
            negative = str(probe.get("negative_prompt") or "")
        params["negative_prompt"] = negative
        return expanded

    def _sequence_resolution(
        self, prompt: str, params: dict[str, Any], fallback: tuple[int, int] | None = None,
    ) -> tuple[int, int]:
        """`prompt` 의 `resolution:WxH` 우선, 없으면 `fallback`(컷이면 첫 세트 기준), 그것도 없으면 지금 설정.
        NAI 는 64 배수로 맞춘다 - `_normalize_resolution` 과 같은 잣대."""
        match = self._SEQ_RESOLUTION_RE.search(prompt)
        if match:
            width, height = int(match.group(1)), int(match.group(2))
        elif fallback is not None:
            return fallback
        else:
            width = self._to_int(params.get("width"), 832) or 832
            height = self._to_int(params.get("height"), 1216) or 1216
        if str(params.get("api_mode") or "").strip().upper() == "NAI":
            width, height = snap_resolution_to_multiple(width, height, 64)
        return width, height

    # 토큰 첫머리 `/` + 공백 아닌 글자 = 슬래시 명령. 프리셋 토큰의 `/`(`preset:events/…`)는 토큰
    # **안**이라 안 걸리고, `1.2::/seq::` 같은 가중치 안의 것은 그대로 둔다(명령이 아니라 사용자 글).
    _SLASH_COMMAND_RE = re.compile(r"^\s*/\S")

    @classmethod
    def _strip_slash_commands(cls, text: Any) -> str:
        """메인 프롬프트에서 회수 안 된 `/명령` 토큰을 뺀다. 구분자(`,`·줄바꿈)는 보존한다 -
        `:seq1 …` 줄바꿈 구문이 뭉개지면 안 된다."""
        if not isinstance(text, str) or "/" not in text:
            return text if isinstance(text, str) else ""
        out: list[str] = []
        for line in text.split("\n"):
            parts = line.split(",")
            kept = [part for part in parts if not cls._SLASH_COMMAND_RE.match(part)]
            if kept and len(kept) < len(parts) and parts and cls._SLASH_COMMAND_RE.match(parts[0]):
                # 맨 앞 토큰을 뺐으면 뒤에 남은 첫 토큰의 앞 공백을 정리한다
                kept[0] = kept[0].lstrip()
            out.append(",".join(kept))
        return "\n".join(out)

    @staticmethod
    def _derived_generation_params(params: dict[str, Any]) -> dict[str, Any]:
        return {
            key: params.get(key)
            for key in DERIVED_GENERATION_PARAM_KEYS
            if key in params
        }

    @generation_operation
    def execute_request(self, request: GenerationRequest, preview_callback=None, progress_callback=None) -> HeadlessStoredResult:
        """Execute one queued request and store its result in server state.

        preview_callback/progress_callback: NAI 스트리밍 미리보기용 콜백.
        제너레이션 러너(asyncio.to_thread)에서 워커 스레드로 호출되므로,
        콜백 내부에서 이벤트 루프 접근은 스레드 안전하게 처리해야 한다.
        """

        params = dict(request.params or {})
        with access_policy(self.context).operation(params.get("_api_access_revision")):
            pass
        params["_generation_request"] = request
        # 실행본 기록 키는 이번 실행에서 다시 계산된다 — 리플레이된 params에 남은 직전
        # 실행의 값이 이번 결과 메타데이터로 둔갑하지 않게 항상 비우고 시작한다
        # (NAI가 아니거나 캐릭터가 꺼진 실행에서 stale 캐릭터 표시 방지).
        params.pop("_executed_characters", None)
        params.pop("_executed_character_ids", None)
        params.pop("_executed_characters_uc", None)
        params.pop("_executed_character_positions", None)
        params.pop("_executed_character_centers", None)
        params.pop("_executed_characters_source", None)
        params.pop("_executed_characters_uc_source", None)
        # Storyteller Use Vibe: 정지 후 실행되는 큐 잔존 페이지가 휘발성 스트림 vibe를
        # 보내지 않도록 실행 시점 검증 — 마커의 run_id가 활성 스트림과 다르면 스트림
        # 발급분만 제거한다(일반 vibe 불변; Codex 설계검수 #4).
        marker = params.get(EVENT_STREAM_VIBE_MARKER_KEY)
        if isinstance(marker, dict):
            runtime = getattr(self.context, "event_stream_runtime", None)
            active_run = (
                str(getattr(runtime, "run_id", "") or "")
                if runtime is not None and getattr(runtime, "is_active", False)
                else ""
            )
            if str(marker.get("run_id") or "") != active_run:
                strip_event_stream_vibe_params(params)
        # 프롬프트 입력창에 직접 친 와일드카드를 생성 시점에 전개한다(desktop
        # generation_controller 패리티). request.params 원본은 건드리지 않으므로
        # prompt_fixed Auto Gen 반복마다 여기서 새로 전개 = 매 생성 재롤.
        # 다음 컷을 미리 만드는 파이프라인(Auto Gen 프리페치)이 current_prompt_context 를 잠깐 바꿔 두는
        # 구간과 겹치지 않게 잠근다 — 아래 추적 수집도 같다.
        from core.headless_random_prompt_service import pipeline_swap_lock

        if params.get("_remote_queue_source") == "E621":
            from core.e621_prompt_composer import clean_prompt
            params["input"] = clean_prompt(params.get("input", ""))
        # ComfyUI · WEBUI - 캐릭터 슬롯을 프롬프트에 끼운다(사용자 지정 2026-12-29 · core/comfyui_character_prompt.py). 프리픽스 끝은
        # 전개가 지우는 주석(`#랜덤프롬프트`)뿐이라 전개 앞에서 표를 해 둔다.
        inserts = comfyui_character_prompt.inserts_into_prompt(params.get("api_mode"))
        kept = inserts and comfyui_character_prompt.keep_record(params)
        if inserts and not kept:
            comfyui_character_prompt.rewind(params)
        with pipeline_swap_lock(self.context):
            from core.danbooru_weight_reroll import reroll

            reroll(self.context, params)
            mark = comfyui_character_prompt.mark_prefix_end(params) if inserts and not kept else None
            self._expand_input_wildcards(params)
            prefix_end = comfyui_character_prompt.take_prefix_end(params, mark)
        selected = params.get("_session_pool_character")
        temporary = params.get("_temporary_character")
        if isinstance(selected, dict) or isinstance(temporary, dict):
            from core.character_settings import session_pool_request_characters, record_session_pool_request_pick

            if isinstance(selected, dict):
                with pipeline_swap_lock(self.context):
                    characters = session_pool_request_characters(self.context, selected)
            else:
                # Characters 창 [생성(메인화면)] · [랜덤+생성](사용자 지시 2026-10-22) - 이 요청에만 임시 C1 하나.
                # 메인 화면의 캐릭터 슬롯은 이 그림에 쓰지 않고, 어떤 슬롯 · 풀 · 고정도 바꾸지 않는다.
                characters = {"characters": [str(temporary.get("prompt") or "")],
                              "uc": [str(temporary.get("uc") or "")],
                              "character_ids": ["character-window-c1"], "character_positions": [None]}
            # 눈 구도 동기화(사용자 지정 12-07) - 비-NAI 는 이 캐릭터 글이 메인에 합쳐진다. NAI 는 api_service 가 슬롯에서.
            # 끼우는 모드는 끼우는 쪽(insert_into_request)이 같은 판정으로 숨긴다.
            if params.get("api_mode") != "NAI" and not inserts:
                from core.eye_composition_sync import request_decision, strip_caption

                if request_decision(self.context, params):
                    characters = {**characters, "characters": [strip_caption(text)[0] for text in characters["characters"]]}
            params["_session_pool_characters"] = characters
            # 결과에 남는 출처 표시 - 파생 요청은 이 그림만 실행된 캐릭터로 묶는다(일반 결과는 late binding 그대로).
            params["_session_pool_executed"] = True
            # Native character captions exist only in NAI. SD providers use the same
            # captured slot order as literal prompt/UC additions for this one request.
            if inserts:
                comfyui_character_prompt.insert_into_request(
                    self.context, params, {**characters, "settings": selected.get("settings") if isinstance(selected, dict) else None},
                    prefix_end)
            elif params.get("api_mode") != "NAI":
                params["input"] = ", ".join(filter(None, [str(params.get("input") or ""), *characters["characters"]]))
                params["negative_prompt"] = ", ".join(filter(None, [str(params.get("negative_prompt") or ""), *characters["uc"]]))
                params["_executed_characters"] = list(characters["characters"])
                params["_executed_character_ids"] = list(characters["character_ids"])
                params["_executed_characters_uc"] = list(characters["uc"])
            if isinstance(selected, dict):
                record_session_pool_request_pick(self.context, selected)
        elif inserts and not kept and not self._owns_characters(params, str(params["api_mode"]).upper()):
            comfyui_character_prompt.insert_into_request(self.context, params, self._slot_characters(params), prefix_end)
        request.mark_processing()
        api_service = self._api_service()
        api_result = api_service.call_generation_api(
            params,
            progress_callback=progress_callback,
            preview_callback=preview_callback,
        )
        if api_result.get("status") == "cancelled":
            # 사용자가 멈춘 로컬 생성(core/local_generation_cancel.py) - 실패가 아니다. 러너가 오류와 따로 처리한다.
            from core.local_generation_cancel import CANCELLED_MESSAGE, GenerationCancelled

            message = str(api_result.get("message") or CANCELLED_MESSAGE)
            request.mark_failed(message)
            raise GenerationCancelled(message)
        if api_result.get("status") == "error":
            error_message = str(api_result.get("message") or "Unknown API error")
            request.mark_failed(error_message)
            if api_result.get("transient"):
                raise TransientGenerationError(error_message)
            raise RuntimeError(error_message)
        # I.Sequence 캔버스 연쇄: 사용자가 보고 저장할 것은 **컷**이지 캔버스가 아니다.
        # 여기가 이미지가 저장물로 굳기 직전의 유일한 목이라, 자르려면 여기서 잘라야
        # 한다(아래 `add_api_result` 가 파일·히스토리·WebP 를 전부 여기서 파생시킨다).
        # 안 자르면 2컷부터 [직전 절반 | 새 절반] 이 함께 남아 같은 인물이 두 번 쌓인
        # 그림이 된다(2026-08-28 라이브 실행에서 확인). 원본도 결과를 잘라 저장한다.
        _isq_crop_result(api_result, params)
        strip_session_pool_controls(params)
        if inserts:
            comfyui_character_prompt.finish_record(params)
        api_result["generation_params"] = params
        api_result["source_row"] = request.source_row
        # 읽기 전용 생성 추적(파이프라인 단계 델타 + 적용된 와일드카드)을 이 이미지에 붙인다.
        # current_prompt_context 는 process()와 _expand_input_wildcards를 거친 직후라 권위본.
        with pipeline_swap_lock(self.context):
            trace_payload = self._build_generation_trace(request)
        if trace_payload:
            api_result["naia_generation_trace"] = trace_payload
        stored = self.context.result_store.add_api_result(api_result, request)
        # ComfyUI 자동 EPS↔ANIMA 스왑이 일어나 3회차에 성공한 경우, 러너가 UI 확정 +
        # 노란 경고 토스트를 처리하도록 신호를 stored 에 싣는다(성공 시에만 존재).
        swap = api_result.get("naia_comfyui_mode_swap")
        if isinstance(swap, dict):
            stored.comfyui_mode_swap = swap
        # Inpaint 'add original image = 공홈' 의 붙이기 실패 - 그림은 안 덮은 채로 남았다. 러너가 알린다.
        stored.inpaint_blend_error = str(api_result.get("naia_inpaint_blend_error") or "")
        request.mark_completed()
        # ext_origin/ext_chain_depth: dispatched와 동일한 lineage를 결과 이벤트에도
        # 싣는다 — 확장이 자기 파생 요청의 "결과"를 구독해 재-enqueue하는 경로가
        # 깊이 추적을 우회(매번 depth 1로 초기화)해 무한 연쇄가 되는 것을 막는다.
        self.context.publish("generation_result_available", {
            "request_id": request.request_id,
            "generation_request_id": request.request_id,
            "prompt_run_id": str(getattr(request, "prompt_run_id", "") or params.get("prompt_run_id") or ""),
            "api_mode": params.get("api_mode", ""),
            **ext_lineage_fields(params),
        })
        print(
            "Headless Remote: generation completed "
            f"id={request.request_id[:8]} mode={params.get('api_mode', '')} "
            f"size={stored.item.image.width}x{stored.item.image.height}",
            flush=True,
        )
        return stored

    def _build_generation_trace(self, request=None) -> dict[str, Any]:
        """직전 파이프라인 실행(current_prompt_context)에서 읽기 전용 생성 추적을 수집한다.

        - ``pipeline_trace``: 각 파이프라인 단계가 프롬프트에 한 일(added/removed/note) — Hooker 대체.
          prompt_processor 가 ``context.metadata['pipeline_trace']`` 에 누적해 둔다.
        - ``wildcards``: ``{history:[{name,value}], state:[{name,current,total,...}]}`` —
          이 이미지에 실제 적용된 와일드카드(Wildcard Watch). 셰이프는 headless_wildcard_service.
          _collect_runtime_state 와 동일해 프론트 렌더를 재사용한다.

        JSON-safe(문자열/정수/리스트/딕트)만 담는다 — 매 PNG ``naia_prompt_context`` 청크와 모든
        메타데이터 페이로드에 임베드되므로 raw bytes/Series 는 절대 넣지 않는다. 실패해도 절대
        raise 하지 않는다(결과 저장을 막지 않음)."""
        trace: dict[str, Any] = {}
        try:
            ctx = getattr(self.context, "current_prompt_context", None)
            if ctx is None:
                return trace

            meta = getattr(ctx, "metadata", None)
            # 리플레이 안전: 이 요청이 명시적으로 *다른* prompt run 에 속하면(예: '원본 유지' 큐
            # 리플레이가 과거 run_id 를 실어오면) current_prompt_context 는 이 이미지의 것이 아니다
            # → 추적을 붙이지 않는다. 둘 중 하나라도 비어 있으면(일반 경로) 억제하지 않는다.
            ctx_run = str((meta or {}).get("prompt_run_id") or "")
            req_run = str(getattr(request, "prompt_run_id", "") or "")
            if req_run and ctx_run and req_run != ctx_run:
                return trace

            # 매 저장 PNG(naia_prompt_context 청크)와 모든 메타데이터 페이로드에 임베드되므로
            # 항목 수·문자열 길이를 캡해 비정상적으로 긴 프롬프트/다수 와일드카드에서도 바운드한다
            # (pipeline_trace 는 prompt_processor 에서 이미 캡됨).

            if isinstance(meta, dict):
                stages = meta.get("pipeline_trace")
                if isinstance(stages, list) and stages:
                    trace["pipeline_trace"] = list(stages)

            # 와일드카드 기록은 Random 응답(PE 디버그 1차)과 **같은 함수**로 모은다 - 두 화면이 같은 모양을 받는다.
            from core.headless_prompt_engineering_service import wildcard_trace_from_context

            wildcards = wildcard_trace_from_context(ctx)
            if wildcards:
                trace["wildcards"] = wildcards
        except Exception:
            pass
        return trace

    def _expand_input_wildcards(self, params: dict[str, Any]) -> None:
        """프롬프트 입력창의 와일드카드(__wc__/__*wc__/__$m:s__/$wc/<wc>)를 생성 직전에
        전개한다 — future01 ``generation_controller._expand_wildcards_in_input`` 패리티.

        함께 처리(desktop 동일): 주석(#)/개행 제거, ``-태그``(`::` 없는 경우)를 네거티브로
        이동, 와일드카드 라인의 global append 소비. 랜덤 경로 산출물처럼 토큰이 없는
        프롬프트는 빠르게 통과한다. ``params``는 execute_request의 로컬 복사본이므로
        요청 원본에는 토큰이 남아 반복 생성 시 매번 재전개(재롤)된다."""
        if params.get("_literal_input") is True:
            return
        if params.get("_remote_queue_source") == "E621" and params.get("_e621_use_main_pipeline") is False:
            return
        text = params.get("input")
        if not isinstance(text, str) or not text.strip():
            return
        # 빠른 통과: 와일드카드/프리셋 문법 후보가 전혀 없으면 손대지 않는다.
        #
        # ⚠️ `preset:` 를 빼먹었었다. 프리셋 토큰만 있는 프롬프트는 여기서 즉시
        # return 해서, 토큰이 NAI 로 그대로 나가 메타데이터에 문자열로 박혔다
        # (사용자 제보 2026-08-21: "preset으로 적용해도 메타데이터를 보니까 그대로
        # 들어가네요").
        # ⚠️ `-태그`(네거티브 이동)도 이 함수가 하는 일인데 조건에서 빠져 있었다.
        #    그래서 와일드카드나 프리셋이 **같이 있을 때만** 마이너스가 먹었고, 평범한
        #    프롬프트의 `-bad hands` 는 그 문자열 그대로 NAI 로 나갔다(실측).
        #    바로 위 `preset:` 누락과 같은 계열의 두 번째 사고다.
        #
        #    `"-" in text` 로 잡으면 `long-sleeves` 같은 흔한 태그 때문에 거의 모든
        #    프롬프트가 통과해 매 생성마다 전개기를 헛돌린다. **태그 맨 앞의 `-`** 만 본다.
        if ("__" not in text and "<" not in text and "$" not in text
                and "preset:" not in text.lower()
                and not any(part.strip().startswith("-") for part in text.split(","))):
            return
        try:
            from core.anima_engine.prompt_loras import split_lora_lines
            from core.prompt_context import PromptContext
            from core.wildcard_processor import WildcardProcessor, split_tags_smart

            prompt_context = getattr(self.context, "current_prompt_context", None)
            if prompt_context is None:
                # 순차(__*wc__) 카운터 공유를 위해 AppContext에 보관한다(desktop 동일).
                prompt_context = PromptContext(
                    source_row=pd.Series(dtype=object), settings={}
                )
                self.context.current_prompt_context = prompt_context

            # 없으면 세우고 청크(인스턴트 와일드카드)까지 싣는다 - 규칙은 한 곳(core/wildcard_runtime)
            from core.wildcard_runtime import ensure_wildcard_manager

            wildcard_manager = ensure_wildcard_manager(self.context)

            processor = WildcardProcessor(wildcard_manager)

            restore_network_tokens = None
            if params.get("api_mode", getattr(self.context, "current_api_mode", "")) in ("WEBUI", "COMFYUI"):
                from core.webui_prompt_tokens import protect_webui_tokens
                text, restore_network_tokens = protect_webui_tokens(text)
            negative = str(params.get("negative_prompt") or "")
            cleaned_tags: list[str] = []
            # [줄바꿈시 생성 요청에 \n 포함](NAI 전용) - 토막마다 앞뒤 줄바꿈을 따로 쥐고 태그만 전개한다
            from core.nai_newline_option import input_pieces, keeps_newlines

            keep_newlines = keeps_newlines(params, self.context)
            expanded_tags: list[str] = []
            carried = ""
            for lead, tag, trail in (input_pieces(text) if keep_newlines else ()):
                lead, carried = carried + lead, ""
                if tag.startswith("-") and "::" not in tag:
                    negative_tag = tag[1:].strip()
                    if negative_tag:
                        negative = f"{negative}, {negative_tag}" if negative else negative_tag
                    carried = lead + trail
                    continue
                produced = processor.expand_tags([tag], prompt_context, location='main')
                if not produced:
                    carried = lead + trail
                    continue
                produced[0] = lead + produced[0]
                produced[-1] += trail
                expanded_tags.extend(produced)
            # lora:예약어 줄이 든 조각은 줄마다 - 여기서 개행을 먼저 지우면 뒤의 API 정리가 되살리지 못한다(Codex 09-30)
            for tag in (piece for part in (() if keep_newlines else split_tags_smart(text))
                        for piece in split_lora_lines(part)):
                processed = tag.replace("\n", "").strip()
                if not processed or processed.startswith("#"):
                    continue
                if processed.startswith("-") and "::" not in processed:
                    negative_tag = processed[1:].strip()
                    if negative_tag:
                        negative = f"{negative}, {negative_tag}" if negative else negative_tag
                    continue
                cleaned_tags.append(processed)

            # 입력창 와일드카드는 메인 프롬프트로 취급(location='main')해 위치 인식 롤에 기록.
            if not keep_newlines:
                expanded_tags = processor.expand_tags(cleaned_tags, prompt_context, location='main')
            expanded_tags = self._expand_input_presets(expanded_tags, prompt_context)
            result_parts = list(expanded_tags)
            if prompt_context.global_append_tags:
                result_parts.extend(prompt_context.global_append_tags)
                prompt_context.global_append_tags.clear()

            expanded_text = ", ".join(result_parts) if result_parts else text
            if restore_network_tokens:
                expanded_text = restore_network_tokens(expanded_text)
                negative = restore_network_tokens(negative)
            if expanded_text != params["input"]:
                params["input"] = expanded_text
            params["negative_prompt"] = negative
        except Exception as exc:  # pragma: no cover - defensive
            print(f"⚠️ 입력 와일드카드 전개 실패(원본 사용): {exc}")

    def _expand_input_presets(self, tags: list[str], prompt_context: Any) -> list[str]:
        """입력창의 `preset:` 토큰을 전개한다. **와일드카드 전개 직후**에 부른다.

        순서는 파이프라인(`PromptProcessor._step_3_expand_wildcards`)과 같다 -
        와일드카드 -> preset. 반대로 하면 `__wc__` 가 뱉은 preset 토큰이 안 풀린다.

        ⚠️ **실패해도 와일드카드 결과는 살린다.** 바깥 try/except 에 맡기면 preset
        하나가 넘어졌을 때 프롬프트 전체가 미전개 원본으로 떨어진다.

        ⚠️ `prompt_context` 는 이 경로에서 **생성 간 재사용**된다
        (`context.current_prompt_context`). `_expand_preset_tokens` 가 결과를
        `metadata["preset_prompt_resolutions"]` 에 append 하므로, 전개 전에 비운다.
        안 그러면 생성할 때마다 쌓여 메타데이터와 트레이스가 부풀어 오른다.
        """
        if not any(str(tag or "").strip().lower().startswith("preset:") for tag in tags):
            return tags
        try:
            service = getattr(self.context, "prompt_generation_service", None)
            if service is None:
                from core.prompt_generation_service import PromptGenerationService

                service = PromptGenerationService(self.context)
                self.context.prompt_generation_service = service
            metadata = getattr(prompt_context, "metadata", None)
            if isinstance(metadata, dict):
                metadata["preset_prompt_resolutions"] = []
            return service.processor.expand_preset_tokens(tags, prompt_context)
        except Exception as exc:  # noqa: BLE001 - 프리셋 실패가 프롬프트를 통째로 되돌리면 안 된다
            print(f"[warn] input preset expand failed (keeping wildcards): {exc}", flush=True)
            return tags

    def _api_service(self):
        service = getattr(self.context, "api_service", None)
        if service is None:
            from core.api_service import APIService

            service = APIService(self.context)
            self.context.api_service = service
        return service

    def _normalize_mode(self, command: dict[str, Any]) -> str:
        overrides = command.get("overrides") if isinstance(command.get("overrides"), dict) else {}
        requested = str(command.get("api_mode") or overrides.get("api_mode") or self.context.get_api_mode() or "NAI")
        normalized = requested.strip().upper()
        return normalized if normalized in TOKEN_KEYS else "NAI"

    def _credential_for_mode(self, api_mode: str) -> str:
        return credential_for_mode(self.context, api_mode)

    def _normalized_params(self, command: dict[str, Any], api_mode: str, credential: str) -> dict[str, Any]:
        schema = self.context.generation_param_schema_payload()
        params = {
            key: value
            for key, value in schema.items()
            if key not in SCHEMA_ONLY_KEYS and not key.startswith("options_")
        }
        # 저장 옵션만 싣는다 - 세션 옵션은 요청(-> 그림의 생성 정보)에 실을 것이 아니다.
        params.update(self.context.persistent_options())
        params.update(self.context.remote_params)

        overrides = command.get("overrides") if isinstance(command.get("overrides"), dict) else {}
        if overrides.get("preset_bench_request"):
            # A bench item owns its entire cast, including an explicitly empty cast.
            for key in (*self._EXPLICIT_CHARACTER_KEYS, "character_positions", "character_ids"):
                params.pop(key, None)
        params.update(overrides)

        # Interactive 요청이면 충돌 플래그를 **요청 단위로** 끈다. 바로 위
        # `params.update(self.context.get_options())` 가 저장 옵션을 통째로 실어서,
        # Interactive 를 켜기 전에 Prompt Fixed / WC Solo 를 켜 뒀다면 그대로 새 들어온다
        # (프론트의 비활성화는 표시 전용 - 저장값을 끄면 다른 탭까지 꺼지고 영속된다).
        # 실측 2026-08-11: `wildcard_standalone` 이 살아 `_source_row` 가 사용자의 실제
        # 행 대신 빈 행을 돌려줬다. 마커가 붙은 요청에만 건다 - 무조건 걸면 모든 생성이
        # Interactive 로 둔갑한다.
        if self._to_bool(params.get("interactive_mode_request")):
            apply_interactive_generation_gate(params)

        # 확장 lineage 키의 신뢰된 발급자는 ExtensionContext.enqueue_generation뿐이다.
        # 다른 ingress(프론트/외부 브릿지)가 보낸 _ext_* 값은 여기서 안전 형태로
        # 강제 변환해, 이후 publish/체인 캡 로직이 예외나 캡 우회를 겪지 않게 한다
        # (형식이 깨진 깊이는 상한으로 간주 = fail-closed).
        if "_ext_origin" in params or "_ext_chain_depth" in params:
            lineage = ext_lineage_fields(params)
            params["_ext_origin"] = lineage["ext_origin"]
            params["_ext_chain_depth"] = lineage["ext_chain_depth"]

        # Seed Fix가 꺼져 있으면, 이 요청(overrides)이 시드를 명시하지 않는 한 직전
        # 생성이 remote_params/스키마에 남긴 구체 시드를 재사용하지 않도록 리셋한다 —
        # 프리셋 탭 Generate·Event/Sequence Preset·Refine 등 시드를 안 보내는 경로가
        # 같은 시드로 반복 생성되는 버그 방지(-1은 _normalize_numbers가 NAI면 재추첨,
        # WEBUI/COMFYUI면 백엔드 랜덤화에 위임). 시드 재현 경로(Enhance replay)는
        # seed_fixed=True와 함께 시드를 명시하므로 영향 없다(result_commands.py).
        if "seed" not in overrides and not self._to_bool(params.get("seed_fixed")):
            params["seed"] = -1

        prompt = command.get("prompt")
        from core.event_map.draft import active
        if active(self.context) and str(params.get("_remote_queue_source") or "Web") == "Web":
            prompt = self.context.prompt_text
        negative = command.get("negative_prompt")
        if prompt is not None:
            params["input"] = str(prompt)
            params["_raw_input"] = str(prompt)
        elif "input" not in params:
            params["input"] = str(self.context.prompt_text or "")
            params["_raw_input"] = params["input"]
        if negative is not None:
            params["negative_prompt"] = str(negative)
        elif "negative_prompt" not in params:
            params["negative_prompt"] = str(self.context.negative_prompt_text or "")
        # 회수 안 된 슬래시 명령(`/seq` 를 치고 고르지 않은 채 둔 것)은 태그가 아니다 - 여기서
        # 걷는다(사용자 지정 2026-09-13). 시퀀스 판정보다 **앞**이어야 `/seq, :begin …` 도 맞다.
        params["input"] = self._strip_slash_commands(params.get("input"))
        params["_raw_input"] = self._strip_slash_commands(params.get("_raw_input"))

        params["api_mode"] = api_mode
        params["credential"] = credential
        from core.anima_engine import integration
        managed = integration.is_managed_credential(credential)
        params["_remote_web_session_params"] = True
        params["_remote_queue_source"] = str(params.get("_remote_queue_source") or "Web")

        self._normalize_booleans(params)
        # Managed slots use strict parsing at the end; float/int fallback here
        # would round uint64 seeds and hide malformed user input.
        if not managed:
            self._normalize_resolution(params)
            self._normalize_numbers(params, api_mode)
        # 모델이 고정하는 값(Medium: 14스텝 · Euler A · karras · rescale 0)으로 맞춘다 - 큐 요약 ·
        # 유료 판정이 저장된 값(예: steps 40)이 아니라 **실제로 나갈 값**을 보게 한다.
        # 요청 사본에만 쓴다(`remote_params` 는 그대로) - 다른 모델로 돌아가면 사용자 값이 되살아난다.
        if api_mode == "NAI":
            apply_nai_fixed_params(self.context, params)
        if api_mode == "COMFYUI":
            from core.comfyui_workflow_slots import repair_request_params
            repair_request_params(params, self.context.remote_params)
        if api_mode == "COMFYUI" and "workflow_type" not in overrides:
            # 프리셋이 남긴 workflow_type 은 화면에서 ANIMA <-> EPS 를 바꿔도 그대로다(화면은 sampling_mode 만 저장한다).
            # 화면을 거치지 않는 요청(Auto Gen · Automation)이 앞 모드의 그래프로 나갔다 - 지금 모드로 다시 정한다.
            sampling = str(params.get("sampling_mode") or "").strip().lower()
            if (sampling in {"anima", "eps", "v_prediction"}
                    and str(params.get("workflow_type") or "").strip().lower() in {"unet", "checkpoint"}):
                params["workflow_type"] = "unet" if sampling == "anima" else "checkpoint"
        self._normalize_comfyui_workflow_type(params, api_mode)
        apply_image_modules = getattr(self.context, "apply_headless_image_module_params", None)
        if callable(apply_image_modules):
            apply_image_modules(params, api_mode)
        if managed:
            integration.snapshot_request(self.context, params)
        elif api_mode == "COMFYUI" and params.get("sampler") == "euler_spd":
            # euler_spd 는 관리형 ANIMA 만의 이름(Euler + SPD · 2026-11-06). 같은 COMFYUI 세션 값을 쓰는 외부 ComfyUI 는
            # 이 이름을 모른다 - Euler 로 보낸다.
            params["sampler"] = "euler"
        # 외부 ComfyUI 의 LoRA(Basic · ANIMA) - 큐에 넣는 순간의 목록. 거는 자리가 아니면 키를 걷는다.
        from core.comfyui_loras import snapshot_request
        snapshot_request(self.context, params, managed=managed)
        return params

    @staticmethod
    def _normalize_comfyui_workflow_type(params: dict[str, Any], api_mode: str) -> None:
        """Derive the COMFYUI ``workflow_type`` discriminator when it is missing.

        The web UI computes ``workflow_type`` (``unet`` for ANIMA, ``checkpoint``
        otherwise) at generate time in ``_collectCurrentParams`` and only ships it
        with frontend-issued generate commands. Server-initiated generations
        (Automation, Auto Generate continuation) only see the persisted
        ``sampling_mode`` and would otherwise fall back to the ``checkpoint``
        default in ``ComfyUIWorkflowManager.apply_params_to_workflow`` — building
        the wrong base workflow and getting rejected at ComfyUI ``/prompt``.
        Mirror the frontend mapping so every server path builds the same workflow.
        """
        if str(api_mode or "").strip().upper() != "COMFYUI":
            return
        existing = str(params.get("workflow_type") or "").strip().lower()
        if existing in {"unet", "checkpoint", "bypass", "free", "locked"}:
            return
        sampling_mode = str(
            params.get("comfyui_sampling_mode")
            or params.get("sampling_mode")
            or ""
        ).strip().lower()
        if sampling_mode == "bypass":
            params["workflow_type"] = "bypass"
        elif sampling_mode == "anima":
            params["workflow_type"] = "unet"
        elif sampling_mode:
            # An explicit non-ANIMA choice (eps/v_prediction) maps to checkpoint.
            params["workflow_type"] = "checkpoint"
        else:
            # No sampling_mode persisted: ANIMA is the default COMFYUI model, so
            # build the unet (ANIMA) workflow rather than checkpoint.
            params["workflow_type"] = "unet"

    def _normalize_resolution(self, params: dict[str, Any]) -> None:
        width = self._to_int(params.get("width"))
        height = self._to_int(params.get("height"))
        if width is None or height is None:
            parsed = self._parse_resolution(params.get("resolution"))
            if parsed:
                width, height = parsed
        if width is None or height is None or width <= 0 or height <= 0:
            width, height = 832, 1216
        # NAI rejects any width/height that is not a multiple of 64 (HTTP 500).
        # This is the single chokepoint every headless generation request flows
        # through (AutoRes overrides, manual entry, preset restore, automation,
        # inline fix:WxH), so snap here as a backstop regardless of the source.
        # WEBUI/COMFYUI allow finer steps, so only normalize for NAI.
        if str(params.get("api_mode") or "").strip().upper() == "NAI":
            width, height = snap_resolution_to_multiple(width, height, 64)
        params["width"] = width
        params["height"] = height
        params["resolution"] = f"{width} x {height}"

    def _normalize_numbers(self, params: dict[str, Any], api_mode: str) -> None:
        int_defaults = {
            "steps": 28,
            "width": 832,
            "height": 1216,
        }
        for key, default in int_defaults.items():
            params[key] = self._to_int(params.get(key), default)

        float_defaults = {
            "cfg_scale": 5.0,
            "cfg_rescale": 0.0,
            "hr_scale": 2.0,
            "denoising_strength": 0.5,
            "hr_cfg": 7.0,
        }
        for key, default in float_defaults.items():
            if key in params:
                params[key] = self._to_float(params.get(key), default)

        if params.get("seed_fixed"):
            params["seed"] = self._to_int(params.get("seed"), 0)
        elif api_mode == "NAI":
            params["seed"] = self._to_int(params.get("seed"), None)
            if params["seed"] is None or params["seed"] < 0:
                params["seed"] = random.randint(0, 9_999_999_999)
        elif "seed" in params:
            params["seed"] = self._to_int(params.get("seed"), -1)

    def _normalize_booleans(self, params: dict[str, Any]) -> None:
        for key in (
            "seed_fixed",
            "random_resolution",
            "auto_fit_resolution",
            "prompt_fixed",
            "auto_generate",
            "wildcard_standalone",
            "enable_hr",
            "webui_hiresfix_assist",
            "webui_custom_payload_enabled",
        ):
            if key in params:
                params[key] = self._to_bool(params.get(key))

    def _source_row(self, params: dict[str, Any]) -> pd.Series:
        source_row_data = params.get("_source_row_data")
        if isinstance(source_row_data, dict):
            return pd.Series(
                source_row_data,
                name=str(params.get("_source_name") or "web_headless"),
            )
        if params.get("wildcard_standalone"):
            return pd.Series({
                "general": None,
                "character": None,
                "copyright": None,
                "artist": None,
                "meta": None,
            }, name="wildcard_standalone")
        source_row = self.context.current_source_row
        if isinstance(source_row, pd.Series):
            return source_row
        if isinstance(source_row, dict):
            return pd.Series(source_row)
        return pd.Series({
            "general": None,
            "character": None,
            "copyright": None,
            "artist": None,
            "meta": None,
        }, name="web_headless")

    def _capture_pe_preset(self, params: dict[str, Any], api_mode: str) -> None:
        """History provenance, captured once at dispatch, never a wire parameter."""
        params.pop("_pe_preset", None)
        if (api_mode != "NAI" or is_special_request(params, self._to_bool)
                or params.get("image_bytes") is not None
                or self.is_sequence_command_text(params.get("_raw_input"))):
            return
        try:
            from core.prompt_engineering_settings import get_prompt_engineering_store

            store = get_prompt_engineering_store(self.context)
            name = str(store.state("NAI").get("current_preset") or "")
            settings = store.collect_settings("NAI")
            if name:
                params["_pe_preset"] = {
                    "name": name,
                    "pre": str(settings.get("pre_prompt") or ""),
                    "post": str(settings.get("post_prompt") or ""),
                }
        except Exception:
            pass

    def _capture_linked_artist(self, params: dict[str, Any], prompt_run_id: str) -> None:
        """[메인 랜덤 버튼 연결] 이 이 프롬프트에 붙인 작가를 요청에 싣는다 - 히스토리가 그림마다 작가를 안다.

        Auto Gen 은 다음 컷을 미리 만들므로 '마지막으로 뽑힌 작가' 는 보이는 그림의 작가가 아닐 수 있다.
        그래서 요청을 만드는 지금 **같은 prompt run** 의 맥락에서만 옮긴다. 손으로 고쳐 작가를 지웠으면 싣지 않는다."""
        params.pop("_linked_artist", None)       # 리플레이가 실어 온 옛 값은 이 요청의 것이 아니다
        if not prompt_run_id:
            return
        ctx = getattr(self.context, "current_prompt_context", None)
        meta = getattr(ctx, "metadata", None) if ctx is not None else None
        if not isinstance(meta, dict) or str(meta.get("prompt_run_id") or "") != str(prompt_run_id):
            return
        linked = meta.get("linked_artist")
        artist = str((linked or {}).get("artist") or "").strip() if isinstance(linked, dict) else ""
        if not artist:
            return
        # 최종 서식이 괄호를 이스케이프한다(`nns \(sobchan\)`) - 역슬래시를 떼고 견준다.
        prompt = str(params.get("input") or params.get("_raw_input") or "").replace("\\", "").casefold()
        if artist.replace("\\", "").casefold() not in prompt:
            return
        params["_linked_artist"] = {"artist": artist, "weight": linked.get("weight")}

    def _prompt_run_id_for_command(self, command: dict[str, Any], params: dict[str, Any]) -> str:
        # Matching the main text must never replay another run's conditional negative.
        if params.get("preset_bench_request"):
            return ""
        explicit = (
            command.get("prompt_run_id")
            or command.get("promptRunId")
            or params.get("prompt_run_id")
            or params.get("promptRunId")
        )
        if explicit:
            return str(explicit)

        current_context = getattr(self.context, "current_prompt_context", None)
        metadata = getattr(current_context, "metadata", {}) if current_context is not None else {}
        current_prompt_run_id = str(metadata.get("prompt_run_id") or "") if isinstance(metadata, dict) else ""
        if not current_prompt_run_id:
            return ""

        current_prompt = str(getattr(current_context, "final_prompt", "") or self.context.prompt_text or "")
        request_prompt = str(params.get("input") or params.get("_raw_input") or "")
        if current_prompt.strip() and current_prompt.strip() == request_prompt.strip():
            return current_prompt_run_id
        return ""

    def merge_conditional_negative(self, negative: str, prompt_run_id: str) -> str:
        """조건부 규칙(neg 타겟)이 프롬프트 런에 기록한 네거티브 조작을 base 네거티브에
        병합한 **문자열**을 반환한다(컨텍스트/네거티브 박스 비오염 — 사본만 다룬다).

        enqueue 합류점(`_apply_conditional_negative`)을 지나지 않고 random 응답의
        네거티브를 직접 소비하는 경로(외부 NAIA Bridge ComfyUI 클라이언트가 자기
        서버에서 생성하는 경우)가 NAIA 자체 생성과 **동일한** 조건부 네거티브를 받도록
        하는 공개 진입점. 내부적으로 `_apply_conditional_negative`와 같은 로직을 재사용해
        set/append 의미·중복 제거·레지스트리 트림 폴백이 한 곳에서만 정의되게 한다.
        조작이 없으면 base 네거티브를 그대로 반환한다(자연 no-op)."""
        params: dict[str, Any] = {"negative_prompt": str(negative or "")}
        self._apply_conditional_negative(params, str(prompt_run_id or ""))
        return str(params.get("negative_prompt") or "")

    def _apply_conditional_negative(self, params: dict[str, Any], prompt_run_id: str) -> None:
        """조건부 규칙(neg 타겟)이 프롬프트 런에 기록한 네거티브 조작을 이 생성에 병합한다.

        desktop(future01)은 네거티브 위젯을 직접 수정 후 생성 완료 시 스냅샷 복원했지만,
        헤드리스는 위젯이 없다. 엔진이 PromptContext.metadata['conditional_negative_ops']에
        기록 → complete_prompt_run이 런 레코드로 승계 → 여기(수동 Generate/Auto Gen/시퀀스·
        이벤트 프리셋/Refine 모두가 지나는 단일 합류점)에서 prompt_run_id 바인딩으로 병합.

        append는 기존 네거티브에 없는 태그만 추가(같은 런 재생성 시 중복 방지), set은 전체
        교체(future01 `neg=` 패리티). 런에 조작이 없으면 no-op. 요청 params 사본에만 반영
        하므로 프론트 네거티브 박스/컨텍스트 상태는 오염되지 않는다.
        """
        ops = self._conditional_negative_ops(prompt_run_id)
        if not ops:
            return
        params["negative_prompt"] = self.merge_negative_ops(str(params.get("negative_prompt") or ""), ops)
        params["_conditional_negative_applied"] = True

    @staticmethod
    def merge_negative_ops(negative: str, ops: list[dict[str, Any]]) -> str:
        """Shared ordered set/append semantics for generation and Test previews."""
        for op in ops:
            kind = str(op.get("op") or "")
            tags = [str(tag).strip() for tag in (op.get("tags") or []) if str(tag).strip()]
            if kind == "set":
                negative = ", ".join(tags)
            elif kind == "append" and tags:
                existing = {tag.strip() for tag in negative.split(",") if tag.strip()}
                fresh = [tag for tag in tags if tag not in existing]
                if fresh:
                    joined = ", ".join(fresh)
                    negative = f"{negative}, {joined}" if negative.strip() else joined
        return negative

    def _conditional_negative_ops(self, prompt_run_id: str) -> list[dict[str, Any]]:
        if not prompt_run_id:
            return []
        registry = getattr(self.context, "pipeline_run_registry", None)
        run = registry.get_prompt_run(prompt_run_id) if registry is not None else None
        metadata = getattr(run, "metadata", None)
        if isinstance(metadata, dict):
            ops = metadata.get("conditional_negative_ops")
            if isinstance(ops, list):
                return [op for op in ops if isinstance(op, dict)]
        # 방어: 레지스트리가 없거나 런이 트림된 경우, 현재 컨텍스트가 같은 런이면 직접 읽는다.
        current = getattr(self.context, "current_prompt_context", None)
        current_meta = getattr(current, "metadata", None)
        if isinstance(current_meta, dict) and str(current_meta.get("prompt_run_id") or "") == prompt_run_id:
            ops = current_meta.get("conditional_negative_ops")
            if isinstance(ops, list):
                return [op for op in ops if isinstance(op, dict)]
        return []

    def _create_direct_prompt_run(
        self,
        command: dict[str, Any],
        params: dict[str, Any],
        source_row: pd.Series,
    ) -> str:
        starter = getattr(self.context, "start_prompt_run", None)
        completer = getattr(self.context, "complete_prompt_run", None)
        if not callable(starter) or not callable(completer):
            return ""
        settings = {
            key: value
            for key, value in params.items()
            if key != "credential" and not str(key).startswith("_")
        }
        external_request_id = str(
            command.get("request_id")
            or command.get("requestId")
            or params.get("request_id")
            or params.get("requestId")
            or ""
        )
        # A manually edited prompt no longer belongs to the previous Random run.
        # Evaluate only neg actions on this request, never replay the main pipeline.
        from core.conditional_prompt_runtime import ConditionalPromptHeadlessHook

        negative_ops = ConditionalPromptHeadlessHook(self.context).direct_negative_ops(params)
        run = starter(
            source="direct_generation",
            source_row=source_row,
            settings=settings,
            external_request_id=external_request_id,
            metadata={"direct_generation": True},
        )
        completer(
            run.prompt_run_id,
            final_prompt=str(params.get("input") or ""),
            metadata={
                "prompt_source": "direct_generation",
                "api_mode": params.get("api_mode", ""),
                "conditional_negative_ops": negative_ops,
                "conditional_evaluation_scope": "request_negative_only",
            },
        )
        return run.prompt_run_id

    def _priority(self, command: dict[str, Any]) -> int:
        if self._to_bool(command.get("urgent")):
            return 100
        priority = self._to_int(command.get("priority"), 0)
        return max(0, priority)

    # 요청이 캐릭터를 직접 정한 경우 - 이 요청은 메인 슬롯을 읽지 않는다(api_service 의 캐릭터 출처 분기와 같은 목록).
    _EXPLICIT_CHARACTER_KEYS = (
        "_session_pool_character", "_session_pool_characters", "_temporary_character",
        "sketchbook_character_prompts", "characters", "character_asset_request",
        "_skip_character_late_binding", "_reference_inset_skip_characters",
        "_inpaint_session_characters",
    )

    # 프롬프트에 끼우는 모드에서는 이 요청들도 자기 글이 전부다 - NAI 처럼 캐릭터를 따로 싣지 않아 위 열쇠로는 안 보인다. 메인 슬롯을
    # 끼우면 Characters 창의 캐릭터 · 작가 썸네일에 남의 캐릭터가 섞인다.
    _LOCAL_OWN_PROMPT_KEYS = ("character_viewer_request", "interactive_mode_request", "artist_thumb_request",
                              "_literal_input", comfyui_character_prompt.KEEP_KEY)

    def _owns_characters(self, params: dict[str, Any], api_mode: str) -> bool:
        """요청이 캐릭터를 직접 정했나 - 메인 캐릭터 슬롯을 읽지 않는다."""
        keys = self._EXPLICIT_CHARACTER_KEYS
        if comfyui_character_prompt.inserts_into_prompt(api_mode):
            keys = keys + self._LOCAL_OWN_PROMPT_KEYS
        return any(params.get(key) for key in keys)

    def _slot_characters(self, params: dict[str, Any]) -> dict[str, Any]:
        """프롬프트에 끼우는 요청의 캐릭터 - 이야기가 얼린 것이 먼저, 없으면 메인 슬롯(NAI 와 같은 차례 · 같은 굴림)."""
        from core.api_service import resolve_slot_characters

        getter = getattr(getattr(self.context, "event_stream_runtime", None), "get_frozen_character_params", None)
        if callable(getter):
            try:
                frozen = getter()
            except Exception:
                frozen = None
            if frozen and frozen.get("characters"):
                return {**frozen, "settings": None}
        return resolve_slot_characters(self.context, params)

    def _capture_queued_characters(self, params: dict[str, Any], api_mode: str,
                                   shared_capture: dict | None = None, *, share_roll: bool = False) -> None:
        """누른 순간의 캐릭터 설정을 요청에 떠 둔다(사용자 제보 2026-11-02).

        메인 프롬프트는 누를 때의 글이 요청에 실려 나가는데, 캐릭터는 실행 직전에 지금 설정에서 읽혀
        생성 중에 고친 캐릭터가 이미 쌓인 장에 들어갔다. 실행 쪽(api_service 5-1)이 이 사본으로 푼다.
        ⚠️ 밖에서 온 같은 키는 믿지 않는다 - 늘 지우고 새로 뜬다(Enhance 등이 옛 params 를 통째로 싣는다).
        ⚠️ 뜨지 못하면(캐릭터 서비스가 없는 맥락) 예전처럼 실행 때 읽는다.
        """
        from core.character_settings import QUEUED_CHARACTER_CAPTURE_KEY, capture_queued_characters

        params.pop(QUEUED_CHARACTER_CAPTURE_KEY, None)
        if api_mode not in ("NAI", *comfyui_character_prompt.MODES) or self._owns_characters(params, api_mode):
            return
        if shared_capture is not None:
            # 시퀀스의 뒤 컷 - 첫 컷과 **같은 사본 객체**를 든다. 첫 컷이 굴리면 그 값을 사본에 적고(`shared_roll`)
            # 뒤 컷이 그것을 쓴다(api_service 5-1).
            params[QUEUED_CHARACTER_CAPTURE_KEY] = shared_capture
            return
        try:
            capture = capture_queued_characters(self.context, params.get("api_mode") or api_mode)
        except Exception as exc:  # noqa: BLE001 - 사본 실패가 생성을 막지 않는다(실행 때 읽기로 돌아간다)
            print(f"Headless Remote: queued character capture failed: {exc}", flush=True)
            capture = None
        if capture is not None:
            if share_roll:
                # 시퀀스 첫 컷 - 큐에 들어가기 **전에** 표식을 단다. 러너가 이미 돌고 있으면 넣자마자 실행돼서,
                # 넣은 뒤에 달면 첫 컷의 굴림이 공유되지 않는다(Codex 리뷰 2차: ROLL_1/ROLL_2/ROLL_2).
                capture["share_roll"] = True
            params[QUEUED_CHARACTER_CAPTURE_KEY] = capture

    def _extract_nai_data(
        self,
        params: dict[str, Any],
        api_mode: str,
    ) -> tuple[NAICharacterData | None, NAIVibeTransferData | None, NAICharacterReferenceData | None]:
        if api_mode != "NAI":
            return None, None, None
        nai_characters = None
        nai_vibe_transfer = None
        nai_character_reference = None
        # ⚠️ 캐릭터 실패는 **삼키면 안 된다.** 예전에는 여기서 None 으로 눕혔는데,
        #    그러면 캐릭터가 하나 빠지는 것이 아니라 **통째로 빠진 채** 그림이 나간다
        #    (실측: 슬롯 6개 -> ValueError -> None -> 캐릭터 0명으로 생성).
        #    사용자는 Anlas 를 쓰고 엉뚱한 그림을 받는다. 위로 올려 생성을 막는다.
        try:
            nai_characters = NAICharacterData.from_params(params)
        except ValueError as exc:
            raise NaiCharacterDataError(str(exc)) from exc
        try:
            nai_vibe_transfer = NAIVibeTransferData.from_params(params)
        except Exception:
            nai_vibe_transfer = None
        try:
            nai_character_reference = NAICharacterReferenceData.from_params(params)
        except Exception:
            nai_character_reference = None
        return nai_characters, nai_vibe_transfer, nai_character_reference

    @staticmethod
    def _parse_resolution(value: Any) -> tuple[int, int] | None:
        match = re.search(r"(\d+)\s*x\s*(\d+)", str(value or ""), re.IGNORECASE)
        if not match:
            return None
        width = int(match.group(1))
        height = int(match.group(2))
        if width <= 0 or height <= 0:
            return None
        return width, height

    @staticmethod
    def _to_int(value: Any, default: int | None = None) -> int | None:
        try:
            if value is None or value == "":
                return default
            return int(float(value))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _to_float(value: Any, default: float) -> float:
        try:
            if value is None or value == "":
                return default
            return float(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _to_bool(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"1", "true", "yes", "on"}:
                return True
            if normalized in {"0", "false", "no", "off", ""}:
                return False
        return bool(value)


__all__ = ["HeadlessGenerationDispatch", "HeadlessGenerationService"]
