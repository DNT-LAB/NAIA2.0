"""PyQt-free result and history state for the headless Remote Web runtime."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
import io
import math
import re
from pathlib import Path
import threading
import uuid
import zipfile
from typing import Any, Optional

from PIL import Image

from core import result_image_payload_service as result_images
from core import character_session_history as pool_history
from core.event_stream_vibe import strip_event_stream_vibe_params
from core.generation_request import strip_session_pool_controls


HISTORY_ITEM_PREFIX = "__history_item__/"


@dataclass
class HeadlessHistoryItem:
    image: Image.Image
    raw_bytes: bytes
    webp_bytes: bytes
    generation_params: dict[str, Any]
    prompt_context: dict[str, Any]
    source_row: Any = None
    api_metadata: dict[str, Any] = field(default_factory=dict)
    filepath: str = ""
    history_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: datetime = field(default_factory=datetime.now)
    # 비-PNG(WEBP 등) ComfyUI 결과에서 raw_bytes는 원본을 보존하고, 저장/PNG 합류점이 쓸
    # 메타데이터-임베드 PNG를 여기에 둔다(history_item_png_payload가 우선 사용). None이면 미사용.
    png_payload_override: bytes | None = None
    # png_payload_override 를 아직 안 만들었으면 만드는 함수(메타는 이미 굳어 있다 · resolve_png_payload_override).
    # ComfyUI 무손실 WebP 결과의 PNG 인코딩을 다음 장 요청 뒤로 미룬다(12-12).
    png_payload_factory: Any = field(default=None, repr=False, compare=False)
    _png_lock: Any = field(default_factory=threading.Lock, repr=False, compare=False)
    # 뒤에서 도는 자동 저장이 끝나면 세워지는 threading.Event(없으면 None). 손 저장 · Ctrl+S 가 기다린다.
    auto_save_pending: Any = field(default=None, repr=False, compare=False)
    # 이 항목을 Ctrl+S 로 남긴 경로(없으면 빈 문자열). 같은 이미지를 다시 저장할 때
    # 사본을 또 만들거나(복사) 이미 옮긴 파일을 또 옮기는 것(이동)을 막는다.
    quicksave_path: str = ""
    # 이 항목이 추가된 시점의 히스토리 세대. 브로드캐스트는 락 밖에서 나가므로
    # 알림 시점의 세대를 읽으면 이미 지워진 항목이 살아있는 세대를 달고 나간다.
    epoch: int = 0

    def resolve_png_payload_override(self) -> bytes | None:
        """저장용 메타 PNG. 미뤄 둔 인코딩이 있으면 한 번만 만든다(동시에 불려도 한 번 · 이 잠금 안에서는 다른 잠금을 잡지 않는다)."""
        if self.png_payload_factory is None:
            return self.png_payload_override
        with self._png_lock:
            factory = self.png_payload_factory
            if factory is not None:
                try:
                    self.png_payload_override = factory()
                except Exception as exc:  # pragma: no cover - 예전 enrich 실패와 같이 메타 없는 PNG 로 물러선다
                    print(f"⚠️ ComfyUI PNG 메타데이터 보강 실패(원본 사용): {exc}")
                finally:
                    self.png_payload_factory = None
        return self.png_payload_override

    @property
    def rel_path(self) -> str:
        return f"{HISTORY_ITEM_PREFIX}{self.history_id}"

    @property
    def filename(self) -> str:
        timestamp = self.created_at.strftime("%Y%m%d_%H%M%S")
        return f"naia_result_{timestamp}_{self.history_id[:8]}.png"


@dataclass
class HeadlessStoredResult:
    item: HeadlessHistoryItem
    image_meta: dict[str, Any]
    metadata_payload: dict[str, Any]
    # viewer_history_removed payloads for items dropped by overflow eviction, so
    # callers can broadcast them and the frontend trims the matching thumbnails.
    evicted_payloads: list[dict[str, Any]] = field(default_factory=list)
    # True when this is a ComfyUI result whose downloaded image carried NO native
    # metadata (e.g. server ran with --disable-metadata) and NAIA injected its own.
    # The caller surfaces a one-time warning toast on the first such image.
    comfyui_metadata_injected: bool = False
    # Set when the ComfyUI generation only succeeded after an automatic EPS↔ANIMA
    # sampling-mode swap (2 failures → 3rd attempt swapped). Shape:
    # {from, to, from_workflow_type, to_workflow_type}. The caller commits the swap
    # to the UI flags + remote_params and shows a yellow warning toast.
    comfyui_mode_swap: Optional[dict[str, Any]] = None
    # Inpaint 'add original image = 공홈' 의 붙이기가 실패한 사유(api_service._blend_inpaint_result_over_original). 그림은 NAI 가
    # 준 그대로(원본을 안 덮은 것) 남는다 - 러너가 경고 토스트로 알린다.
    inpaint_blend_error: str = ""
    history_limit_stop_reason: str = ""


class HeadlessResultStore:
    """Stores latest result, history entries, and image export payloads."""

    # Interactive 스냅샷 훅이 세션 컨텍스트를 찾을 때 쓴다. 컨텍스트가 자기 필드로
    # 이 저장소를 들고 있으므로(WebSessionContext.result_store) 생성 뒤 주입한다.
    # 없으면 훅은 조용히 아무것도 하지 않는다.
    _context = None

    def __init__(self, max_items: int | None = None):
        # Production retention is owned by Auto Save settings. An explicit cap
        # remains available for standalone stores; None means no hidden cap.
        self.max_items = max(1, int(max_items)) if max_items is not None else None
        self._items: list[HeadlessHistoryItem] = []
        self._history_search_cache: dict[str, dict[str, Any]] = {}
        # _items 와 latest_* 는 항상 같은 것을 가리켜야 한다. 생성 워커(add_api_result),
        # 외부 이미지 삽입, 삭제, 히스토리 초기화가 서로 다른 스레드에서 들어오므로
        # **목록을 바꾸는 구간만** 직렬화한다(이미지 인코딩 같은 무거운 작업은 락 밖).
        # 재진입 가능해야 한다 — 변형 메서드가 서로를 부른다.
        self._mutation_lock = threading.RLock()
        self._history_mutation_state = threading.local()
        # 히스토리를 비울 때마다 올라간다. 항목 추가와 브로드캐스트 사이에는 락이
        # 없으므로(브로드캐스트는 async I/O), 그 틈에 초기화가 끼면 방금 지운 항목이
        # 새-이미지 알림으로 되살아난다. 알림에 세대를 실어 보내면 프론트가 낡은
        # 알림을 버릴 수 있다.
        self._epoch = 0
        self.latest_item: HeadlessHistoryItem | None = None
        self.latest_webp: bytes | None = None
        self.latest_metadata_payload: dict[str, Any] | None = None

    @contextmanager
    def history_mutation(self):
        """Pool -> commit -> store, including reentrant save-before-evict calls.

        Callers must not enter this guard while holding only _mutation_lock.
        Standalone stores without a character service retain their original lock.
        """
        # SESSION_POOL_LOCK is deliberately non-reentrant. Nested retention,
        # save and removal calls reuse only this thread's already-held guard.
        if getattr(self._history_mutation_state, "active", False):
            yield
            return
        character_service = getattr(self._context, "_character_service", None)
        if character_service is None:
            with self._mutation_lock:
                yield
            return
        from core.character_settings import SESSION_POOL_LOCK

        with SESSION_POOL_LOCK, character_service()._commit_lock, self._mutation_lock:
            self._history_mutation_state.active = True
            try:
                yield
            finally:
                self._history_mutation_state.active = False

    def _attach_interactive_snapshot_thumb(self, request, image_bytes: bytes) -> None:
        """Interactive 에셋에 결과 썸네일을 붙인다(있을 때만).

        캐릭터 한 명이 에셋 하나라 id 가 여럿 온다. 그림은 한 장뿐이므로 **같은
        그림을 전부에 붙인다**(사용자 결정 2026-08-07). 옛 형태(문자열 하나)도
        그대로 받는다.
        """
        params = getattr(request, "params", {}) or {}

        def _ids(key: str) -> list[str]:
            raw = params.get(key)
            got = [str(x).strip() for x in (raw if isinstance(raw, (list, tuple)) else [raw])]
            return [x for x in got if x and x != "None"]

        char_ids = _ids("interactive_snapshot_id")
        # 씬(이벤트)도 같은 그림을 쓴다. 생성 1회 = 씬 1장이라 보통 하나지만,
        # 형태는 캐릭터 쪽과 맞춰 목록으로 받는다(프론트가 무엇을 실든 깨지지 않게).
        scene_ids = _ids("interactive_scene_id")
        if (not char_ids and not scene_ids) or not image_bytes:
            return
        context = getattr(self, "_context", None) or getattr(request, "context", None)
        if context is None:
            return
        try:
            from app.backend.server.interactive_assets_routes import (
                interactive_assets_service,
            )

            service = interactive_assets_service(context)
            for snapshot_id in char_ids:
                service.attach_thumb(snapshot_id, image_bytes)
            for scene_id in scene_ids:
                service.attach_scene_thumb(scene_id, image_bytes)
        except Exception as exc:                     # 썸네일 실패가 생성을 막지 않는다
            print(f"[interactive-assets] thumb attach skipped: {exc}")

    @staticmethod
    def _resolve_executed_seed(api_result: dict[str, Any], params: dict[str, Any]) -> int | None:
        """요청 시드가 -1(백엔드에 맡김)이었고 백엔드가 실제 시드를 알려 줬으면 params 에 적고 그 값을 돌려준다.

        WEBUI 는 Seed Fix OFF 일 때 seed=-1 로 나가 실제 시드를 응답 info 로만 알려 준다
        (api_service 가 `actual_seed` 로 꺼내 둔다). 요청 시드를 그대로 저장하면 메타데이터 보기 ·
        히스토리 · 시드 고정 · Enhance 가 전부 -1 을 본다. NAI 는 처음부터 구체 시드라 해당 없다.
        """
        actual = api_result.get("actual_seed")
        if isinstance(actual, bool) or not isinstance(actual, int) or actual < 0:
            return None
        try:
            requested = int(params.get("seed", -1))
        except (TypeError, ValueError):
            requested = -1
        if requested >= 0:
            return None
        params["seed"] = actual
        return actual

    def add_api_result(self, api_result: dict[str, Any], request) -> HeadlessStoredResult:
        image = self._coerce_image(api_result)
        raw_bytes = self._coerce_raw_bytes(api_result, image)
        # WEBUI returns the infotext only in the API `info` field; the image bytes forge
        # sends back usually have NO `parameters` chunk, so a NAIA-saved WEBUI PNG would
        # carry no metadata. Bake the infotext into the PNG here (no-op if forge already
        # embedded it, or for NAI/ComfyUI which never set generation_info).
        info_text = api_result.get("generation_info")
        if info_text:
            from utils.webui_generation_info import embed_webui_parameters

            raw_bytes = embed_webui_parameters(raw_bytes, info_text)
        webp_bytes = self._image_to_webp(image)
        # Interactive 조합 스냅샷에 384px 썸네일을 붙인다. 프론트가 생성 요청에
        # `interactive_snapshot_id` 를 실었을 때만 돈다 — 그 밖의 경로는 영향 없다.
        # 실패해도 생성 결과 저장을 막지 않는다(썸네일은 부가 정보다).
        self._attach_interactive_snapshot_thumb(request, raw_bytes or webp_bytes)
        params = dict(getattr(request, "params", {}) or {})
        params.pop("credential", None)
        strip_session_pool_controls(params)
        executed_seed = self._resolve_executed_seed(api_result, params)
        # Storyteller Use Vibe: 스트림 발급 vibe는 휘발성 — 히스토리 메타/리플레이에
        # 남기지 않는다(마커로 그 1장만 정밀 제거, 일반 vibe refs는 리플레이 의미 보존).
        strip_event_stream_vibe_params(params)
        # 입력창 와일드카드는 실행 시점에 로컬 복사본에서 전개된다(execute_request의
        # _expand_input_wildcards — 요청 원본에는 토큰이 남아 반복 시 재롤). 저장 메타의
        # 프롬프트는 "이 이미지가 실제로 생성된 값"이어야 하므로 실행본의 input/negative만
        # 덮어쓴다. 그 외 파라미터는 요청 원본 유지(리플레이/큐 의미 보존).
        executed = api_result.get("generation_params")
        if isinstance(executed, dict):
            for key in ("input", "negative_prompt"):
                value = executed.get(key)
                if isinstance(value, str) and value and value != params.get(key):
                    params[key] = value
            # ComfyUI 자동 EPS↔ANIMA 스왑이 성공한 경우, 저장 메타/리플레이가 "실제 생성된
            # 모드"를 반영하도록 스왑된 sampling_mode/workflow_type 도 실행본에서 덮어쓴다
            # (스왑 미발생 시엔 naia_comfyui_mode_swap 부재 → 원본 모드 그대로 유지).
            if isinstance(api_result.get("naia_comfyui_mode_swap"), dict):
                for key in ("sampling_mode", "comfyui_sampling_mode", "workflow_type"):
                    value = executed.get(key)
                    if value:
                        params[key] = value
            # NAI 캐릭터는 페이로드 빌드 시점 늦은 바인딩이라 요청 params에 없다 —
            # api_service가 기록한 실행본(_executed_*)을 메타데이터로 보존한다
            # (메타데이터 뷰어 캐릭터 슬롯 표시용). 리플레이된 request.params에 직전
            # 실행의 값이 남아 있을 수 있으므로 항상 실행본 기준으로 재설정한다.
            for key in ("_executed_characters", "_executed_character_ids", "_executed_characters_uc",
                        "_executed_character_positions", "_executed_character_centers", "_executed_characters_source", "_executed_characters_uc_source"):
                params.pop(key, None)
                value = executed.get(key)
                if isinstance(value, list) and value:
                    params[key] = list(value)
            # ComfyUI · WEBUI 에서 프롬프트에 끼운 캐릭터 기록(끼우기 전 글) - 다시 생성할 때 두 번 끼우지 않으려고 쓴다
            # (core/comfyui_character_prompt.py). 요청 원본의 옛 값은 실행본으로 바꾼다.
            for key in ("_inserted_characters", "_keep_inserted_characters"):
                params.pop(key, None)
            if isinstance(executed.get("_inserted_characters"), dict):
                params["_inserted_characters"] = dict(executed["_inserted_characters"])
            # 세션 풀 줄 동작으로 만든 그림인지 - 이 그림의 파생 요청만 실행본 캐릭터로 묶는다
            # (restore_executed_character_params). 리플레이 원본에 남은 값은 실행본 기준으로 재설정.
            params.pop("_session_pool_executed", None)
            if executed.get("_session_pool_executed"):
                params["_session_pool_executed"] = True
            # 레퍼런스 기록(우클릭 '레퍼런스 정보') - CR 모듈 칸 · ref: 호출. 그림 base64 는 없다.
            for key in ("_executed_reference_slots", "ref_prompt_picks"):
                params.pop(key, None)
                value = executed.get(key)
                if isinstance(value, list) and value:
                    params[key] = [dict(entry) for entry in value if isinstance(entry, dict)]
        # WEBUI custom payload is a LIVE editor/session setting (remote_params), not a per-image
        # baked param. Never persist it into a stored result, so EVERY replay path (Result Enhance,
        # history replay/reopen, queue 'original', and any future one) injects the user's CURRENT
        # payload from remote_params instead of resurrecting a stale enabled/disabled state.
        params.pop("webui_custom_payload", None)
        params.pop("webui_custom_payload_enabled", None)
        params.pop("webui_custom_payload_disabled", None)
        # NOTE: input image/mask bytes (image_bytes/mask_bytes/init_image_bytes/...) are KEPT here
        # on purpose. "큐 앞/뒤에 추가 → 원본 프롬프트 유지"(queue_mode='original') replays the stored
        # params directly, and APIService picks img2img/inpaint from those byte fields. Stripping them
        # would silently downgrade an img2img/inpaint replay to txt2img / drop the mask. They are freed
        # with the item on delete (proven by the weakref GC test), so this is not a leak.
        prompt_context = {
            "main_prompt": params.get("input", ""),
            "final_prompt": params.get("input", ""),
            "negative_prompt": params.get("negative_prompt", ""),
        }
        # 읽기 전용 생성 추적을 이 이미지에 영속한다(execute_request 가 current_prompt_context
        # 에서 떠서 api_result 에 실어 보낸다). prompt_context 는 HeadlessHistoryItem·메타데이터
        # API 3종·PNG naia_prompt_context 청크로 자동 전파되므로 한 번 쓰면 모든 조회면에 보인다.
        #  • pipeline_trace: 단계별 added/removed/note (제거된 Hooker의 코드 실행을 관측으로 대체)
        #  • wildcards: 이 이미지에 적용된 와일드카드 history/state (Wildcard Watch)
        # 전부 JSON-safe(문자열/정수/리스트/딕트) — raw bytes 없음(과거 image_bytes 직렬화 500 회피).
        trace_payload = api_result.get("naia_generation_trace")
        if isinstance(trace_payload, dict):
            stages = trace_payload.get("pipeline_trace")
            if isinstance(stages, list) and stages:
                prompt_context["pipeline_trace"] = stages
            wildcards = trace_payload.get("wildcards")
            if isinstance(wildcards, dict) and (wildcards.get("history") or wildcards.get("state")):
                prompt_context["wildcards"] = wildcards
        # ComfyUI 결과 메타데이터 보강 (단일 저장 합류점 패턴, WEBUI embed_webui_parameters와 동형).
        # 데스크톱 generation_controller 보강(82856b6)이 헤드리스 이관(30542db 아카이브) 시
        # 누락된 회귀를 복구하는 경로. prompt_context/params가 조립된 이 시점에서 호출한다.
        #  • PNG: 서버가 네이티브 메타(prompt/workflow 청크)를 남겼으면 보존(사용자 요청:
        #    누락 시에만 대응). ``--disable-metadata`` 서버처럼 비어 있으면 naia_* 를 in-place
        #    보강한다(원본도 PNG라 손실 없음).
        #  • 비-PNG(WEBP/JPEG — 워크플로우의 SaveAnimatedWEBP / WebP 저장 노드 출력):
        #    원본 바이트는 raw_bytes로 **그대로 보존**한다 — /api/history/image, /api/result/
        #    image/original, img2img 소스가 raw_bytes를 verbatim 사용하므로 애니메이션/원본을
        #    잃으면 안 된다(Codex 적대리뷰). 다만 저장 합류점 history_item_png_payload가 비-PNG를
        #    PNG로 재인코딩하며 메타를 잃으므로, 메타 임베드 PNG를 png_payload_override에 별도
        #    보관해 **저장/PNG 경로만** 그것을 쓰게 한다(PNG 저장은 원래 단일 프레임으로 평탄화
        #    되므로 애니메이션 손실은 기존 동작과 동일).
        # NAI/WEBUI는 게이트로 건너뛴다. ⚠️add_api_result는 외부 이미지 임포트
        # (insert_external_image_to_history)도 거치는데 거긴 api_mode를 현재 UI 모드 태그로만
        # 박는다 — 실제 ComfyUI 생성 신호(prompt_id/workflow_api/source_node_id)가 있고
        # imported_external이 아닌 경우로 한정한다.
        comfyui_metadata_injected = False
        comfyui_png_override: bytes | None = None
        comfyui_png_factory = None
        is_comfyui_generation = (
            str(params.get("api_mode") or "").strip().upper() == "COMFYUI"
            and not params.get("imported_external")
            and bool(
                api_result.get("prompt_id")
                or api_result.get("workflow_api")
                or api_result.get("source_node_id")
            )
        )
        item_api_metadata = dict(api_result.get("api_metadata", {}) or {})
        # 이 장을 실제로 만든 엔진. 관리형(ANIMA) 표식은 실행본 params 에만 붙고 요청 원본(= 히스토리 params)은
        # COMFYUI 로만 보인다 - 모드 문(core/generation_mode.py)이 읽게 이번 실행의 api_metadata 에 적는다.
        # 아래 PNG 보강보다 먼저 만든다 - 보강한 저장본의 naia_api_metadata 에도 실려야 디스크 · 색인에서
        # 읽어도 ANIMA 다(Codex 리뷰 2차 H1).
        # params 에 적지 않는다: 리플레이 요청에 실려 다른 엔진의 그림에 ANIMA 가 박힌다.
        executed_params = api_result.get("generation_params")
        if isinstance(executed_params, dict) and (
                executed_params.get("_anima_meta") or executed_params.get("_comfyui_workflow_mode") == "managed"):
            item_api_metadata["generation_mode"] = "ANIMA"
        # 외부 ComfyUI 에 실제로 건 LoRA(프롬프트의 lora:예약어 포함)도 실행본에만 있다 - 히스토리 후보가 읽는다.
        if isinstance(executed_params, dict) and executed_params.get("_comfyui_lora_applied"):
            item_api_metadata["comfyui_loras"] = executed_params["_comfyui_lora_applied"]
        # 요청 원본의 예약어 표는 전체다 - 기록에는 이 그림이 쓴 것만(실행본이 추려 둔다 · keep_used_keywords)
        params.pop("_comfyui_lora_keywords", None)
        params.pop("_comfyui_lora_live", None)
        if isinstance(executed_params, dict) and executed_params.get("_comfyui_lora_keywords"):
            params["_comfyui_lora_keywords"] = dict(executed_params["_comfyui_lora_keywords"])
        if is_comfyui_generation:
            from utils.comfyui_png_metadata import (
                enrich_comfyui_png_bytes,
                png_has_generation_metadata,
            )

            raw_is_png = result_images.is_png_bytes(raw_bytes)
            if raw_is_png:
                source_has_metadata = png_has_generation_metadata(raw_bytes)
            else:
                # WEBP/JPEG: ComfyUI(예: SaveAnimatedWEBP)가 EXIF에 prompt/workflow를 남겼는지.
                try:
                    from utils.comfyui_png_metadata import (
                        extract_comfyui_workflow_metadata_from_image_bytes,
                    )

                    extract_comfyui_workflow_metadata_from_image_bytes(raw_bytes)
                    source_has_metadata = True
                except Exception:
                    source_has_metadata = False
            # PNG: 네이티브 메타가 없을 때만 보강(있으면 보존). 비-PNG: 저장 시 PNG 재인코딩으로
            # 메타를 잃으므로 원본 메타 유무와 무관하게 항상 PNG 오버라이드를 만든다.
            should_enrich = (not raw_is_png) or (not source_has_metadata)
            if should_enrich:
                try:
                    enrich_kwargs = dict(
                        workflow_api=api_result.get("workflow_api") or params.get("workflow"),
                        workflow_ui=api_result.get("workflow_ui") or params.get("_comfyui_workflow_ui"),
                        generation_params=params,
                        prompt_context=prompt_context,
                        api_metadata=item_api_metadata or {"backend": "COMFYUI"},
                    )
                    if raw_is_png:
                        enriched_bytes, _enriched_image, _changed = enrich_comfyui_png_bytes(raw_bytes, image, **enrich_kwargs)
                        raw_bytes = enriched_bytes              # PNG: in-place(원본도 PNG라 무손실)
                    else:
                        # 비-PNG: 원본 raw_bytes 보존 + 저장용 PNG 별도. 메타는 지금 굳히고 픽셀 인코딩(368ms)은 처음 쓰일 때
                        # (뒤에서 도는 자동 저장 · PNG 내려받기) 한다 - 다음 장 요청을 막지 않는다(12-12).
                        from utils.comfyui_png_metadata import prepare_comfyui_png_encode

                        comfyui_png_factory = prepare_comfyui_png_encode(image, **enrich_kwargs)
                    # "--disable-metadata" 경고 토스트는 원본에 메타가 정말 없었을 때만 1회 띄운다
                    # (네이티브 메타를 가진 WEBP를 PNG로 변환·임베드한 경우엔 오발 금지).
                    comfyui_metadata_injected = not source_has_metadata
                except Exception as exc:  # pragma: no cover - defensive
                    print(f"⚠️ ComfyUI PNG 메타데이터 보강 실패(원본 사용): {exc}")
        item = HeadlessHistoryItem(
            image=image,
            raw_bytes=raw_bytes,
            webp_bytes=webp_bytes,
            generation_params=params,
            prompt_context=prompt_context,
            source_row=getattr(request, "source_row", None),
            api_metadata=item_api_metadata,
            png_payload_override=comfyui_png_override,
            png_payload_factory=comfyui_png_factory,
        )
        with self.history_mutation():
            item.epoch = self._epoch
            self._items.insert(0, item)
            pool_history.record_result(self._context, item)
            evicted = []
            history_limit_stop_reason = ""
            if self.max_items is not None:
                evicted = self._items[self.max_items:]
                del self._items[self.max_items:]
                for removed in evicted:
                    self._history_search_cache.pop(removed.history_id, None)
                    pool_history.record_removed(self._context, removed.history_id)
            elif self._context is not None:
                evicted, history_limit_stop_reason = self._context._save_service().enforce_history_limit()
            image_meta = self._set_latest_item(item) or {}
            metadata_payload = self.latest_metadata_payload or {}
            # Build removal payloads AFTER eviction so their `total` reflects the capped count.
            evicted_payloads = [self.viewer_removed_payload(ev) for ev in evicted]
        if executed_seed is not None:
            # 화면이 시드 박스·좌하단 알약·고정 값을 이 시드로 맞추라는 신호. **새 결과 방송분에만** 싣는다 -
            # 재접속·히스토리 열람 때 다시 만드는 메타(`_build_image_meta`)에 있으면 그때마다 시드 박스를 덮는다.
            # ⚠️ 새 WS 메시지 타입이 아니라 image_meta 의 필드다(웹 스모크 계약이 타입 순서를 센다).
            image_meta = {
                **image_meta,
                "executed_seed_sync": {
                    "seed": executed_seed,
                    # 그림 크기가 아니라 **요청 해상도**다(디스패치 경로와 같은 값). hires-fix 를 켜면
                    # 그림은 이미 확대된 크기라, 그걸 고정하면 다음 장이 또 확대된다.
                    "width": params.get("width"),
                    "height": params.get("height"),
                    "interactive_mode_request": bool(params.get("interactive_mode_request")),
                },
            }
        return HeadlessStoredResult(
            item=item,
            image_meta=image_meta,
            metadata_payload=metadata_payload,
            evicted_payloads=evicted_payloads,
            comfyui_metadata_injected=comfyui_metadata_injected,
            history_limit_stop_reason=history_limit_stop_reason,
        )

    @staticmethod
    def _mix_prompt_artists(prompt: str) -> dict[str, list[float]]:
        """쉼표 토큰의 NAI/SD 껍데기를 읽는다. NAI 묶음 가중치는 닫힐 때까지 유지한다."""
        found: dict[str, list[float]] = {}
        stack: list[float] = []
        number = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
        for raw in str(prompt or "").split(","):
            token = raw.strip()
            while head := re.match(rf"^({number})::\s*", token):
                stack.append(float(head[1]))
                token = token[head.end():]
            weight = math.prod(stack)
            while token.endswith("::"):
                token = token[:-2].rstrip()
                if stack:
                    stack.pop()
            sd = re.fullmatch(rf"\((.*):\s*({number})\)", token)
            if sd:
                token, weight = sd[1].strip(), float(sd[2]) * weight
            name = " ".join(token.split()).casefold()
            if name.startswith("artist:"):
                name = name[7:].strip()
            if name:
                found.setdefault(name, []).append(round(weight, 2))
        return found

    def mix_candidates(self, artists: Any, limit: Any = 24) -> list[dict]:
        if not isinstance(artists, list):
            raise ValueError("artists list is required")
        wanted: dict[str, list[float]] = {}
        for row in artists[:400]:
            if not isinstance(row, dict) or row.get("enabled") is False:
                continue
            name = " ".join(str(row.get("artist") or "").split()).casefold()
            if name.startswith("artist:"):
                name = name[7:].strip()
            if not name:
                continue
            weight = float(row.get("weight", 1))
            if not math.isfinite(weight):
                raise ValueError("artist weight must be finite")
            wanted.setdefault(name, []).append(round(weight, 2))
        if not wanted:
            return []
        count = max(1, min(24, int(limit)))
        with self._mutation_lock:
            items = list(self._items)
        candidates = []
        for item in items:
            found = self._mix_prompt_artists(item.generation_params.get("input", ""))
            if not all(name in found for name in wanted):
                continue
            exact = True
            for name, weights in wanted.items():
                available = list(found[name])
                for weight in weights:
                    if weight in available:
                        available.remove(weight)
                    else:
                        exact = False
            candidates.append({"history_id": item.history_id,
                               "thumb_url": f"/api/history/thumb/{item.history_id}",
                               "exact_weights": exact, "created_at": item.created_at.isoformat()})
        candidates.sort(key=lambda row: (row["exact_weights"], row["created_at"]), reverse=True)
        return candidates[:count]

    def lora_candidates(self, name: Any, limit: Any = None) -> list[dict]:
        """LoRA 창 PNG 칸의 [히스토리] 후보 - 그 LoRA 를 켜고 만든 그림이 앞, 그다음 다른 그림(각각 새것부터).

        켰는지는 생성이 큐에 들어갈 때 요청에 박힌 체인(`_anima_lora_chain`)으로 본다 - 지금 창의 체인이 아니다.
        프롬프트의 lora:예약어(09-30)로 켠 것은 엔진이 실제로 쓴 목록(`_anima_meta.loras`)에 있다.
        """
        name = str(name or "").strip()
        with self._mutation_lock:
            items = list(self._items)
        rows = []
        for item in items:
            params = item.generation_params or {}
            chain = params.get("_anima_lora_chain")
            applied = (params.get("_anima_meta") or {}).get("loras") if isinstance(params.get("_anima_meta"), dict) else None
            used = bool(name) and (isinstance(chain, list) and any(
                isinstance(entry, dict) and entry.get("name") == name and entry.get("enabled", True) is not False
                for entry in chain) or isinstance(applied, list) and any(
                isinstance(entry, dict) and entry.get("name") == name for entry in applied))
            rows.append({"history_id": item.history_id, "thumb_url": f"/api/history/thumb/{item.history_id}",
                         "zoom_url": f"/api/history/thumb/{item.history_id}?size=640", "used": used,
                         "created_at": item.created_at.isoformat()})
        rows.sort(key=lambda row: row["used"], reverse=True)   # 안정 정렬 - 각 무리 안은 새것부터 그대로
        # 기본은 전부 - 36장에서 자르면 이 LoRA 로 만든 그림이 많을 때 '다른 그림' 이 통째로 사라졌다(Codex 09-30).
        # 세션 히스토리가 곧 상한(max_items)이다.
        return rows if limit is None else rows[:max(1, int(limit))]

    def comfyui_lora_candidates(self, name: str) -> list[dict]:
        """외부 ComfyUI 의 LoRA 창 - 그 LoRA(다른 에폭도)를 실제로 걸고 만든 그림이 앞."""
        from core.comfyui_lora_catalog import split_epoch
        key = split_epoch(name)[0]
        with self._mutation_lock:
            items = list(self._items)
        rows = []
        for item in items:
            chain = (item.api_metadata or {}).get("comfyui_loras")
            used = isinstance(chain, list) and any(
                isinstance(row, dict) and split_epoch(row.get("name"))[0] == key for row in chain)
            url = f"/api/history/thumb/{item.history_id}"
            rows.append({"history_id": item.history_id, "thumb_url": url, "zoom_url": url + "?size=640", "used": used})
        return sorted(rows, key=lambda row: row["used"], reverse=True)

    def webui_lora_candidates(self, name: str) -> list[dict]:
        prefix = f"<lora:{name}:".casefold()
        with self._mutation_lock:
            items = list(self._items)
        rows = []
        for item in items:
            url = f"/api/history/thumb/{item.history_id}"
            prompt = str(item.generation_params.get("input") or "")
            rows.append({"history_id": item.history_id, "thumb_url": url, "zoom_url": url + "?size=640",
                         "used": prefix in prompt.casefold()})
        return sorted(rows, key=lambda row: row["used"], reverse=True)

    def get_item(self, history_id: str) -> HeadlessHistoryItem | None:
        history_id = str(history_id or "")
        for item in self._items:
            if item.history_id == history_id:
                return item
        return None

    def find_by_generation_request_id(self, request_id: str) -> HeadlessHistoryItem | None:
        """생성 요청 id로 히스토리 항목 조회(없으면 None) — 확장 ctx의
        get_result_image가 쓰는 public 표면(비공개 _items 직접 스캔 대체)."""
        clean = str(request_id or "")
        if not clean:
            return None
        for item in list(self._items):  # add/evict 동시 변경 대비 스냅샷 순회
            params = getattr(item, "generation_params", None) or {}
            if str(params.get("generation_request_id") or "") == clean:
                return item
        return None

    def find_by_rel_path(self, rel_path: str) -> HeadlessHistoryItem | None:
        """상대 경로로 히스토리 항목 조회(없으면 None).

        뷰어/Ctrl+S 는 history_id 가 아니라 상대 경로로 돈다 — 그쪽에서 온
        요청이 히스토리에 닿을 수 있는 유일한 통로다.
        """
        target = str(rel_path or "").replace("\\", "/").strip("/")
        if not target:
            return None
        for item in list(self._items):  # add/evict 동시 변경 대비 스냅샷 순회
            if str(item.rel_path or "").replace("\\", "/").strip("/") == target:
                return item
        return None

    def history_total(self) -> int:
        return len(self._items)

    def unsaved_items(self, *, oldest_first: bool = False) -> list[HeadlessHistoryItem]:
        """아직 파일로 안 남은 기록들.

        ⚠️ `_items` 는 **새것이 앞**이다(`insert(0, ...)`). 그래서 기본 순서로
        일괄 저장하면 **가장 나중에 만든 것부터** 번호가 붙는다 - 사용자 제보로
        확인된 동작이다. `oldest_first=True` 면 만든 순서대로 번호가 붙는다.
        """
        items = [item for item in self._items if not item.filepath]
        return list(reversed(items)) if oldest_first else items

    def unsaved_history_count(self) -> int:
        return len(self.unsaved_items())

    def holds_history_mutation(self) -> bool:
        """이 스레드가 history_mutation 안에 있는가 - 그 안에서는 뒤의 저장을 기다리면 안 된다(저장이 이 잠금을 잡는다)."""
        return bool(getattr(self._history_mutation_state, "active", False))

    def mark_saved(self, item: HeadlessHistoryItem, filepath: str | Path) -> None:
        with self.history_mutation():
            item.filepath = str(filepath)
            pool_history.record_saved(self._context, item, filepath)

    def remember_saved_path(self, item: HeadlessHistoryItem, filepath: str | Path) -> None:
        # Copy/export leaves Auto Save's unsaved count untouched. A saved
        # original remains authoritative; only memory-only images need the copy.
        with self.history_mutation():
            original = str(getattr(item, "filepath", "") or "")
            target = original if original and Path(original).is_file() else filepath
            pool_history.record_saved(self._context, item, target)

    def remove_item(self, item_or_history_id: HeadlessHistoryItem | str,
                    *, deleted: bool = False) -> HeadlessHistoryItem | None:
        history_id = (
            item_or_history_id.history_id
            if isinstance(item_or_history_id, HeadlessHistoryItem)
            else str(item_or_history_id or "")
        )
        with self.history_mutation():
            pool_history.record_removed(self._context, history_id, deleted=deleted)
            for index, item in enumerate(self._items):
                if item.history_id != history_id:
                    continue
                removed = self._items.pop(index)
                self._history_search_cache.pop(history_id, None)
                if self.latest_item and self.latest_item.history_id == history_id:
                    self._set_latest_item(self._items[0] if self._items else None)
                return removed
        return None

    def clear_history(self) -> dict[str, int]:
        """메모리 히스토리를 통째로 비운다(Ctrl+S/자동저장으로 이미 디스크에
        내려간 파일은 건드리지 않는다 — 사라지는 것은 미저장분뿐이다)."""
        with self.history_mutation():
            total = len(self._items)
            unsaved = self.unsaved_history_count()
            for item in self._items:
                pool_history.record_removed(self._context, item.history_id, deleted=True)
            self._items.clear()
            self._history_search_cache.clear()
            self._set_latest_item(None)
            self._epoch += 1
            epoch = self._epoch
        # 동시에 두 번 비우면 알림 payload 를 각각 만들 때 둘 다 최종 세대를 읽어
        # 같은 값이 나간다. 자기가 만든 세대를 돌려줘 호출부가 그 값으로 알리게 한다.
        return {"removed": total, "discarded_unsaved": unsaved, "epoch": epoch}

    def viewer_cleared_payload(self, epoch: int | None = None) -> dict[str, Any]:
        return {"type": "viewer_history_cleared", "total": len(self._items),
                "epoch": int(self._epoch if epoch is None else epoch)}

    def viewer_removed_payload(self, item: HeadlessHistoryItem) -> dict[str, Any]:
        return {
            "type": "viewer_history_removed",
            "rel_path": item.rel_path,
            "history_id": item.history_id,
            "total": len(self._items),
        }

    def unsaved_zip_payload(self, *, oldest_first: bool = False) -> tuple[bytes, str]:
        items = self.unsaved_items(oldest_first=oldest_first)
        if not items:
            raise FileNotFoundError("No unsaved history")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for item in items:
                png_bytes, filename = result_images.history_item_png_payload(item, label=item.filename)
                archive.writestr(filename, png_bytes)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return buffer.getvalue(), f"naia_unsaved_history_{timestamp}.zip"

    def history_summary(self, item: HeadlessHistoryItem, index: int = 0) -> dict[str, Any]:
        mtime = item.created_at.timestamp()
        # 그림의 크기. 화면이 썸네일 칸의 **자리를 미리** 잡는 데 쓴다 - 자리가 없으면 아직 안 불러온 썸네일은
        # 높이가 0 이라 수백 장이 전부 '화면 안' 으로 읽히고, 접어 둔 히스토리를 펼치는 순간 한꺼번에 불러온다
        # (히스토리가 200장에서 잘리지 않게 되면서 1천 장 단위가 됐다 - 사용자 지적 2026-10-06).
        width, height = (getattr(item.image, "size", None) or (0, 0))[:2]
        return {
            "rel_path": item.rel_path,
            "history_id": item.history_id,
            "width": int(width or 0),
            "height": int(height or 0),
            "filename": item.filename,
            "file_path": item.filepath,
            "source": "file" if item.filepath else "memory",
            "size_bytes": len(item.raw_bytes or item.webp_bytes or b""),
            "mtime": mtime,
            "mtime_iso": item.created_at.isoformat(),
            "index": index,
            "thumb_url": f"/api/history/thumb/{item.history_id}",
            "image_url": f"/api/history/image/{item.history_id}",
            "metadata_url": f"/api/history/meta/{item.history_id}",
            **self._history_pipeline_ids(item),
            **self._history_linked_artist(item),
        }

    def history_snapshot(self) -> list[HeadlessHistoryItem]:
        with self._mutation_lock:
            return list(self._items)

    @classmethod
    def _history_search_data(cls, item: HeadlessHistoryItem) -> dict[str, Any]:
        # 그림 하나의 메타가 깨져 있어도 찾기 전체가 500 이 되지 않게 - 그 그림은 태그 없이 남는다.
        try:
            return cls._history_search_data_unsafe(item)
        except Exception:
            return {"tags": frozenset(), "prompt": "", "text": "", "seed": None, "model": None, "api_mode": None}

    @staticmethod
    def _history_search_data_unsafe(item: HeadlessHistoryItem) -> dict[str, Any]:
        from core.output_index.tags import prompt_tags
        from utils.image_info import character_prompts_from_embedded

        meta = result_images.history_item_meta_payload(item, include_full=True)
        params = item.generation_params if isinstance(item.generation_params, dict) else {}
        context = item.prompt_context if isinstance(item.prompt_context, dict) else {}
        characters, negatives = [], []
        for values in (meta.get("characters"), context.get("character_prompts"),
                       params.get("_executed_characters"), params.get("character_prompts")):
            for value in values if isinstance(values, list) else []:
                if isinstance(value, str):
                    characters.append(value)
                elif isinstance(value, dict):
                    characters.append(str(value.get("prompt") or value.get("char_caption") or ""))
                    negatives.append(str(value.get("uc") or value.get("negative_prompt") or ""))
        for source in (params, meta.get("raw", {}).get("extracted_metadata", {})):
            for slot in character_prompts_from_embedded(source):
                characters.append(slot["prompt"])
                negatives.append(slot["uc"])
        negatives.extend(v for v in params.get("_executed_characters_uc", []) if isinstance(v, str))
        prompt = meta.get("prompt", "")
        summary = meta.get("summary", {})
        return {"tags": frozenset(prompt_tags(prompt, characters)), "prompt": prompt,
                "text": "\n".join([prompt, meta.get("negative", ""), *characters, *negatives]).casefold(),
                "seed": params.get("seed", summary.get("seed")),
                "model": params.get("model", summary.get("model")),
                "api_mode": params.get("api_mode") or (item.api_metadata or {}).get("source")}

    def _history_search_snapshot(self):
        with self._mutation_lock:
            items = list(self._items)
            cached = dict(self._history_search_cache)
            unsaved = self.unsaved_history_count()
        data = {item.history_id: cached.get(item.history_id) or self._history_search_data(item)
                for item in items}
        with self._mutation_lock:
            live = {item.history_id for item in self._items}
            self._history_search_cache.update({key: value for key, value in data.items() if key in live})
        return items, data, unsaved

    @staticmethod
    def _history_conditions(data, include, exclude):
        from core.output_index.tags import normalize_tag

        vocabulary = set().union(*(value["tags"] for value in data.values()))
        matched, positive, negative = set(), [], []
        for chips, groups in ((include, positive), (exclude, negative)):
            for chip in chips:
                exact = chip.startswith("*")
                text = normalize_tag(chip[1:] if exact else chip)
                names = {text} & vocabulary if exact else {tag for tag in vocabulary if text in tag}
                groups.append(names)
                if not exact:
                    matched.update(names)
        keep = {key for key, value in data.items()
                if all(value["tags"] & names for names in positive)
                and not any(value["tags"] & names for names in negative)}
        return keep, sorted(matched)

    def history_query(self, *, include=(), exclude=(), text="", sort="mtime_desc", offset=0, limit=80):
        items, data, unsaved = self._history_search_snapshot()
        keep, matched = self._history_conditions(data, include, exclude)
        selected = [(index, item) for index, item in enumerate(items)
                    if item.history_id in keep and text.casefold() in data[item.history_id]["text"]]
        if sort == "mtime_asc":
            selected.reverse()
        result = []
        for index, item in selected[offset:offset + limit]:
            entry = data[item.history_id]
            summary = {**self.history_summary(item, index), "prompt": entry["prompt"][:300],
                       "seed": entry["seed"], "model": entry["model"], "saved": bool(item.filepath)}
            if entry["api_mode"]:
                summary["api_mode"] = entry["api_mode"]
            result.append(summary)
        return {"count": len(selected), "total": len(items), "unsaved": unsaved,
                "matched": matched[:200], "matched_total": len(matched), "items": result}

    def history_suggest(self, q="", limit=20, include=(), exclude=()):
        from collections import Counter

        _, data, _ = self._history_search_snapshot()
        keep, _ = self._history_conditions(data, include, exclude)
        counts, conditions = Counter(), Counter()
        for key, value in data.items():
            tags = [tag for tag in value["tags"] if q.casefold() in tag]
            counts.update(tags)
            if key in keep:
                conditions.update(tags)
        tags = sorted(counts, key=lambda tag: (-conditions[tag], tag))[:limit]
        return {"items": [{"tag": tag, "count": counts[tag], "condition_count": conditions[tag]} for tag in tags]}

    def history_list(self, page: int = 0, per_page: int = 30) -> dict[str, Any]:
        page = max(0, int(page or 0))
        per_page = min(100, max(1, int(per_page or 30)))
        start = page * per_page
        with self._mutation_lock:   # 페이지와 total 이 서로 다른 시점을 가리키지 않게
            selected = self._items[start:start + per_page]
            total = len(self._items)   # 목록과 같은 스냅샷이어야 한다
        return {
            "images": [
                self.history_summary(item, index=start + offset)
                for offset, item in enumerate(selected)
            ],
            "total": total,
            "page": page,
            "per_page": per_page,
        }

    def latest_image_payload(self) -> tuple[bytes, str]:
        if not self.latest_webp:
            raise FileNotFoundError("No image generated yet")
        return self.latest_webp, "image/webp"

    def current_png_payload(self) -> tuple[bytes, str]:
        if not self.latest_item:
            raise FileNotFoundError("No image generated yet")
        return result_images.history_item_png_payload(self.latest_item, label=self.latest_item.filename)

    def history_image_payload(self, history_id: str) -> tuple[bytes, str]:
        item = self.get_item(history_id)
        if item is None:
            raise FileNotFoundError("History item not found")
        return result_images.history_item_image_payload(item)

    def history_thumb_image(self, history_id: str) -> Image.Image | None:
        item = self.get_item(history_id)
        if item is None:
            raise FileNotFoundError("History item not found")
        return getattr(item, "image", None)

    def history_thumb_payload(self, history_id: str, max_side: int = 0) -> bytes:
        return result_images.memory_thumbnail_payload(self.history_thumb_image(history_id), max_side)

    def history_meta_payload(self, history_id: str, include_full: bool = False) -> dict[str, Any]:
        from utils.image_info import json_safe_generation_params

        item = self.get_item(history_id)
        if item is None:
            raise FileNotFoundError("History item not found")
        # full=1 응답의 raw에는 generation_params가 그대로 실린다 — img2img/inpaint
        # 항목의 리플레이용 bytes가 JSON 직렬화를 500으로 만들지 않도록 위생 처리.
        payload = result_images.history_item_meta_payload(
            item,
            include_full=include_full,
            metadata_json_safe=json_safe_generation_params,
        )
        payload.update(self._history_pipeline_ids(item))
        payload.update(self._history_linked_artist(item))
        return payload

    def viewer_new_image_payload(self, item: HeadlessHistoryItem) -> dict[str, Any]:
        payload = self.history_summary(item, index=0)
        payload.update({"type": "viewer_new_image", "total": len(self._items),
                        "epoch": int(getattr(item, "epoch", 0))})
        return payload

    def _set_latest_item(self, item: HeadlessHistoryItem | None) -> dict[str, Any] | None:
        self.latest_item = item
        if item is None:
            self.latest_webp = None
            self.latest_metadata_payload = None
            return None
        image_meta = self._build_image_meta(item)
        self.latest_webp = item.webp_bytes
        self.latest_metadata_payload = self._build_metadata_payload(item, image_meta)
        return image_meta

    def _build_image_meta(self, item: HeadlessHistoryItem) -> dict[str, Any]:
        params = item.generation_params
        payload = {
            "width": item.image.width,
            "height": item.image.height,
            "size_kb": len(item.webp_bytes) // 1024,
            "timestamp": item.created_at.isoformat(),
            "can_enhance": bool(params),
            "prompt": params.get("input", ""),
            "negative_prompt": params.get("negative_prompt", ""),
            "seed": params.get("seed", ""),
            "steps": params.get("steps", ""),
            "cfg_scale": params.get("cfg_scale", ""),
            "sampler": params.get("sampler", ""),
            "model": params.get("model", ""),
            "remote_queue_source": str(params.get("_remote_queue_source") or ""),
            "prompt_run_id": str(params.get("prompt_run_id") or ""),
            "generation_request_id": str(params.get("generation_request_id") or ""),
            **self._history_linked_artist(item),
        }
        for key, value in params.items():
            if str(key).startswith("artist_thumb_"):
                payload[key] = value
            elif str(key).startswith("event_preset_"):
                payload[key] = value
            elif str(key).startswith("remote_preset_"):
                payload[key] = value
            elif str(key).startswith(("character_asset_", "preset_bench_")):
                payload[key] = value
        if payload.get("character_asset_request") or payload.get("preset_bench_request"):
            payload["history_id"] = str(getattr(item, "history_id", "") or "")
        if payload.get("artist_thumb_request") and not payload.get("artist_thumb_artist"):
            payload["artist_thumb_artist"] = str(params.get("_remote_queue_label") or "")
        return payload

    @staticmethod
    def _history_pipeline_ids(item: HeadlessHistoryItem) -> dict[str, str]:
        params = item.generation_params if isinstance(item.generation_params, dict) else {}
        return {
            "prompt_run_id": str(params.get("prompt_run_id") or ""),
            "generation_request_id": str(params.get("generation_request_id") or ""),
            # Sequence 로 만든 그림의 이야기 번호 - 화면이 히스토리에서 고른 그림의 이야기를 Sequence 칸에 띄운다
            # (사용자 2026-10-18 · 히스토리가 메모리에 있는 이번 서버 세션만).
            "sequence_group_id": str(params.get("sequence_preset_group_id") or ""),
        }

    @staticmethod
    def _history_linked_artist(item: HeadlessHistoryItem) -> dict[str, Any]:
        """[메인 랜덤 버튼 연결] 이 이 그림에 붙인 작가 - 결과 화면의 작가 패널이 **보이는 그림의** 작가를 다룬다.
        붙인 작가가 없으면 빈 dict(키 없음)."""
        params = item.generation_params if isinstance(item.generation_params, dict) else {}
        linked = params.get("_linked_artist")
        if not isinstance(linked, dict) or not str(linked.get("artist") or "").strip():
            return {}
        return {"linked_artist": {"artist": str(linked["artist"]), "weight": linked.get("weight")}}

    def _build_metadata_payload(self, item: HeadlessHistoryItem, image_meta: dict[str, Any]) -> dict[str, Any]:
        summary = {
            "width": item.image.width,
            "height": item.image.height,
            "mode": item.image.mode,
            "size_kb": len(item.webp_bytes) // 1024,
            "prompt": item.generation_params.get("input", ""),
            "negative": item.generation_params.get("negative_prompt", ""),
            "seed": item.generation_params.get("seed", ""),
            "steps": item.generation_params.get("steps", ""),
            "sampler": item.generation_params.get("sampler", ""),
            "cfg_scale": item.generation_params.get("cfg_scale", ""),
            "model": item.generation_params.get("model", ""),
        }
        raw: dict[str, Any] = {
            "image": {
                "width": item.image.width,
                "height": item.image.height,
                "mode": item.image.mode,
                "format": item.image.format,
                "size_kb": len(item.webp_bytes) // 1024,
            },
            "generation_params": item.generation_params,
            "prompt_context": item.prompt_context,
            "api_metadata": item.api_metadata,
            "image_meta": image_meta,
        }
        mode, extracted = result_images.history_generation_metadata(item, need_prompt=not summary["prompt"])
        if extracted:
            raw["extracted_metadata"] = extracted
            summary["prompt"] = summary["prompt"] or str(extracted.get("prompt") or "")
            summary["negative"] = summary["negative"] or str(
                extracted.get("negative") or extracted.get("uc") or ""
            )
            ext_params = extracted.get("parameters") if isinstance(extracted.get("parameters"), dict) else {}
            for key in ("seed", "steps", "sampler", "cfg_scale", "scale", "model"):
                if summary.get(key) in ("", None):
                    value = extracted.get(key)
                    if value in ("", None):
                        value = ext_params.get(key)
                    if value not in ("", None):
                        summary[key] = value

        # img2img/inpaint params는 리플레이용 원시 bytes(image_bytes/mask_bytes)를
        # 보존한다(add_api_result NOTE) — 응답 경계에서 자리표시자로 치환하지 않으면
        # FastAPI의 strict UTF-8 bytes 디코드가 /api/result/metadata를 500으로 만든다.
        # 저장본(item.generation_params)은 사본 변환이라 영향 없다.
        from utils.image_info import json_safe_generation_params

        summary = {key: value for key, value in summary.items() if value not in ("", None)}
        summary["generation_mode"] = mode
        return {
            "source": "current",
            "label": "Current Result",
            "generation_mode": mode,
            "summary": summary,
            "raw": json_safe_generation_params(raw),
            "has_metadata": True,
        }

    @staticmethod
    def _coerce_image(api_result: dict[str, Any]) -> Image.Image:
        image = api_result.get("image")
        if image is not None:
            image.load()
            return image.copy()
        raw_bytes = api_result.get("raw_bytes")
        if raw_bytes:
            with Image.open(io.BytesIO(raw_bytes)) as opened:
                opened.load()
                return opened.copy()
        raise ValueError("API result does not include an image")

    @staticmethod
    def _coerce_raw_bytes(api_result: dict[str, Any], image: Image.Image) -> bytes:
        raw_bytes = api_result.get("raw_bytes")
        if isinstance(raw_bytes, bytes):
            return raw_bytes
        if isinstance(raw_bytes, bytearray):
            return bytes(raw_bytes)
        return result_images.pil_image_to_png_bytes(image)

    @staticmethod
    def _image_to_webp(image: Image.Image) -> bytes:
        buffer = io.BytesIO()
        image.save(buffer, format="WEBP", quality=85, method=0)
        return buffer.getvalue()


__all__ = [
    "HISTORY_ITEM_PREFIX",
    "HeadlessHistoryItem",
    "HeadlessResultStore",
    "HeadlessStoredResult",
]
