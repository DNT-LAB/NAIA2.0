import copy
import random
import re
import threading
from contextlib import contextmanager
from typing import Any, Set

from core.artist_anchor import expand_tags as expand_anchor_tags
from core import eye_composition_sync as eye_sync
from core.prompt_context import PromptContext
from core.prompt_engineering_settings import (
    get_prompt_engineering_store,
    is_randomized_preset_name,
    normalize_preset_main_settings,
)
from core.tag_filter_helpers import apply_tag_filters
from core.wildcard_processor import split_tags_smart


_PERSON_TAGS = frozenset({
    "1boy", "2boys", "3boys", "4boys", "5boys", "6+boys",
    "1girl", "2girls", "3girls", "4girls", "5girls", "6+girls",
    "1other", "2others", "3others", "4others", "5others", "6+others",
})


def _split_settings(settings: dict[str, Any]) -> dict[str, Any]:
    return {
        "pre_prompt": split_tags_smart(settings.get("pre_prompt", "")),
        "post_prompt": split_tags_smart(settings.get("post_prompt", "")),
        "auto_hide": split_tags_smart(settings.get("auto_hide_prompt", "")),
        "preprocessing_options": dict(settings.get("preprocessing_options") or {}),
    }


def _json_safe_debug_value(value):
    if value is None or value != value:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "item"):
        try:
            return _json_safe_debug_value(value.item())
        except Exception:
            pass
    return str(value)


def _remove_eye_feature_tags(tags: list, should_hide=eye_sync.is_hide_tag) -> tuple[list, list]:
    """눈 구도 동기화: 숨김 대상(눈 색 · 눈동자)만 빼고 괄호 · NAI 가중치 묶음 짝을 지킨다(core/eye_composition_sync.py)."""
    return eye_sync.strip_tags(tags, should_hide)


def _sync_closed_eyes_character_list(characters: Any) -> list[dict]:
    if not isinstance(characters, list):
        return []
    changes = []
    new_characters = []
    for idx, prompt in enumerate(characters):
        if not isinstance(prompt, str):
            new_characters.append(prompt)
            continue
        prompt_tags = split_tags_smart(prompt)
        kept, removed = _remove_eye_feature_tags(prompt_tags)
        if removed:
            changes.append({"index": idx, "removed": removed})
            new_characters.append(", ".join(kept))
        else:
            new_characters.append(prompt)
    if changes:
        characters[:] = new_characters
    return changes


def _sync_closed_eyes_loaded_character_module(
    app_context,
    already_synced: Any = None,
    *,
    require_same_source: bool = False,
) -> list[dict]:
    controller = getattr(app_context, "middle_section_controller", None)
    if not controller or not hasattr(controller, "get_loaded_module_instance"):
        return []
    try:
        char_mod = controller.get_loaded_module_instance("CharacterModule")
    except Exception:
        return []
    if not char_mod or not getattr(char_mod, "activate_checkbox", None):
        return []
    try:
        if not char_mod.activate_checkbox.isChecked():
            return []
    except Exception:
        return []

    try:
        clone = char_mod.get_character_modifiable_clone()
    except Exception:
        clone = getattr(char_mod, "modifiable_clone", None)
    if not isinstance(clone, dict):
        return []

    characters = clone.get("characters")
    if require_same_source and characters is not already_synced:
        return []
    if already_synced is not None and characters is already_synced:
        changes = []
    else:
        changes = _sync_closed_eyes_character_list(characters)

    if changes or characters is already_synced:
        sync_fn = getattr(char_mod, "sync_external_prompt_edits", None)
        if callable(sync_fn):
            try:
                sync_fn()
            except Exception:
                pass
    return changes


def _compress_implied_main_tags(main_tags: list) -> list:
    entries = []
    for tag in main_tags:
        text = tag.strip()
        if text and not text.startswith("#"):
            entries.append((tag, set(text.split())))
    if len(entries) < 2:
        return []
    to_remove = {}
    for i, (tag_a, words_a) in enumerate(entries):
        for j, (tag_b, words_b) in enumerate(entries):
            if i != j and words_a < words_b:
                to_remove[tag_a] = tag_b
                break
    if not to_remove:
        return []
    main_tags[:] = [tag for tag in main_tags if tag not in to_remove]
    return [{"removed": key, "by": value} for key, value in sorted(to_remove.items())]


# ---- 요청별 임시 PE 설정 ------------------------------------------------------
#
# ⚠️ 예전에는 라우트가 공용 `context.session_p_eng_override` 에 씌웠다가 끝나면 되돌렸다. 두 요청이 겹치면
#    (A 씌움 -> B 씌움(이전=A) -> A 끝(지금 값이 B 라 안 되돌림) -> B 끝(A 로 되돌림)) A 의 임시 설정이 재시작
#    때까지 남아, 화면 · 프리셋 파일은 멀쩡한데 **모든 생성에서 Prefix · Postfix · 전처리가 빠졌다**(RCA 2026-12-07).
#    또 씌운 채 생성 잠금을 기다리는 틈에 Auto Gen 이 다음 컷을 뽑으면 그 컷도 남의 임시 설정으로 조립됐다.
#    이제 임시 설정은 **그 요청을 처리하는 스레드에만** 실린다 - 다른 요청 · Auto Gen 은 보지 못한다.
_REQUEST_PE_OVERRIDE = threading.local()


def current_request_pe_override() -> dict | None:
    """이 스레드에서 처리 중인 요청의 임시 PE 설정(없으면 None)."""
    return getattr(_REQUEST_PE_OVERRIDE, "value", None)


@contextmanager
def request_pe_override(override: dict | None):
    """이 스레드에서만 `override` 를 PE 설정으로 쓴다. None 이면 아무것도 안 한다(빈 dict 는 '빈 설정' 이다)."""
    if override is None:
        yield
        return
    previous = getattr(_REQUEST_PE_OVERRIDE, "value", None)
    _REQUEST_PE_OVERRIDE.value = override
    try:
        yield
    finally:
        _REQUEST_PE_OVERRIDE.value = previous


def call_with_request_pe_override(override: dict | None, fn, /, *args, **kwargs):
    """`asyncio.to_thread(call_with_request_pe_override, override, fn, ...)` - 임시 설정을 **작업 스레드 안에서** 씌운다."""
    with request_pe_override(override):
        return fn(*args, **kwargs)

class _PromptEngineeringAdvancedModuleBridge:
    def __init__(self, app_context):
        self.app_context = app_context

    def module(self):
        controller = getattr(self.app_context, "middle_section_controller", None)
        if not controller or not hasattr(controller, "get_module_instance"):
            # Headless 런타임에는 데스크톱 MiddleSectionController 가 없다
            # (headless_context_bootstrap: middle_section_controller=None).
            # e621 Auto-Boost / Danbooru Auto-Weight 알고리즘은 Qt-free 서비스로
            # 포팅되어 데스크톱 모듈의 메서드 인터페이스를 그대로 노출하므로,
            # post_processing / after_wildcard 훅 배선이 무수정으로 이 서비스를 구동한다.
            from core.headless_prompt_boost_service import get_headless_prompt_boost_service
            return get_headless_prompt_boost_service(self.app_context)
        try:
            module = controller.get_module_instance("PromptEngineeringModule")
            if module and hasattr(module, "apply_settings"):
                module.apply_settings(get_prompt_engineering_store(self.app_context).collect_settings())
            return module
        except Exception as exc:
            print(f"[WARN] Prompt Engineering advanced module load failed: {exc}")
            return None


class PromptEngineeringHeadlessPostHook:
    def __init__(self, app_context):
        self.app_context = app_context
        self._advanced = _PromptEngineeringAdvancedModuleBridge(app_context)

    def get_title(self):
        return "Prompt Engineering"

    def get_pipeline_hook_info(self):
        return {
            "target_pipeline": "PromptProcessor",
            "hook_point": "post_processing",
            "priority": 10,
        }

    def _current_options(self) -> dict[str, Any]:
        event_stream = getattr(self.app_context, "event_stream_runtime", None)
        frozen = (
            event_stream.get_frozen_prompt_engineering_options()
            if event_stream and event_stream.should_freeze_prompt_engineering()
            else None
        )
        if frozen is not None:
            return frozen

        # 요청별 임시 설정이 먼저다(외부 ComfyUI 랜덤 · Artist Thumb 랜덤). 공용 `session_p_eng_override` 는
        # 옛 호출자 · 시험용으로만 남는다 - 라우트는 더 쓰지 않는다(위 request_pe_override).
        session_override = current_request_pe_override()
        if session_override is None:
            session_override = getattr(self.app_context, "session_p_eng_override", None)
        if session_override is not None:
            return {
                "pre_prompt": split_tags_smart(session_override.get("pre_prompt", "")),
                "post_prompt": split_tags_smart(session_override.get("post_prompt", "")),
                "auto_hide": split_tags_smart(session_override.get("auto_hide", "")),
                "preprocessing_options": dict(session_override.get("preprocessing_options") or {}),
                # 앵커 그룹은 오버라이드에 얹혀 온다 - 수명·복원 경로를 하나로 둔다.
                "anchor_groups": dict(session_override.get("anchor_groups") or {}),
                # [이 작가만](휴대폰 Artists) - 삽입 솔로가 다른 작가를 다시 넣지 않게 한다.
                "exclusive_artist": session_override.get("exclusive_artist") is True,
            }

        controller = getattr(self.app_context, "middle_section_controller", None)
        loaded_module = None
        if controller and hasattr(controller, "get_loaded_module_instance"):
            loaded_module = controller.get_loaded_module_instance("PromptEngineeringModule")
        if loaded_module and hasattr(loaded_module, "get_parameters"):
            try:
                return copy.deepcopy(loaded_module.get_parameters())
            except Exception as exc:
                print(f"⚠️ PromptEngineering loaded module parameters unavailable: {exc}")

        settings = get_prompt_engineering_store(self.app_context).collect_settings()
        return _split_settings(settings)

    @staticmethod
    def _filter_variable_plan(context, main_tags, checkbox_options, auto_hide, filter_manager,
                              category_overrides) -> None:
        """가변 프롬프트를 [생성] 때 다시 바꿀 때 넣을 후보 · 되살릴 태그도 같은 필터(Auto Hide · 제거 · 숨김)를
        거친다 - [Random] 때 넣은 태그가 거친 것과 같다. 필터가 실패하면 그 목록은 비운다(거르지 않은 태그를 넣지 않게).
        보고의 '넣은 태그' 도 필터 뒤 본문에 남은 것만 - 화면의 판이 숨겨진 태그를 + 로 보이지 않게(Codex 리뷰 12-07)."""
        PromptEngineeringHeadlessPostHook._reconcile_variable_report(context, main_tags)
        plan = context.metadata.get("_danbooru_variable_plan")
        if not plan:
            return
        for key in ("choices", "removed"):
            kept = list(plan.get(key) or [])
            try:
                apply_tag_filters(kept, [], checkbox_options, auto_hide, filter_manager,
                                  category_overrides=category_overrides, quiet=True)
            except Exception:
                kept = []
            plan[key] = kept

    @staticmethod
    def _note_variable_compression(context, main_tags, compressed) -> None:
        """함의 압축이 켜져 있을 때 가변 프롬프트 몫 - 판은 압축 뒤 본문으로 맞추고, [생성] 다시 바꾸기는 그 결과에
        같은 압축을 건다(Codex 5차 리뷰). Random 이 넣은 태그 때문에 압축이 지운 원래 태그(summer festival 옆의
        festival)는 '뺀 태그' 로 둔다 - [생성] 이 그 추가를 안 뽑으면 돌아오고, 또 뽑으면 [생성] 의 압축이 다시 뺀다(6차)."""
        PromptEngineeringHeadlessPostHook._reconcile_variable_report(context, main_tags)
        plan = context.metadata.get("_danbooru_variable_plan")
        if not isinstance(plan, dict):
            return
        plan["compress"] = True
        random_added = {str(tag).strip() for tag in plan.get("added") or []}
        removed = plan.setdefault("removed", [])
        for item in compressed or []:
            tag = str(item.get("removed", "")).strip()
            if str(item.get("by", "")).strip() in random_added and tag and tag not in removed and tag not in random_added:
                removed.append(tag)

    @staticmethod
    def _reconcile_variable_report(context, main_tags) -> None:
        """보고의 '넣은 태그' 는 지금 본문에 남은 것만 - 필터 · 함의 압축이 뺀 태그를 화면의 판이 + 로 보이지 않게
        (Codex 리뷰 12-07 · 5차)."""
        kept = {str(tag).strip() for tag in main_tags}
        report = context.metadata.get("danbooru_variable_report")
        if isinstance(report, dict) and report.get("added"):
            report["added"] = [tag for tag in report["added"] if str(tag).strip() in kept]
        # 계획의 '넣은 태그' 도 - 필터가 지운 Random 의 추가를 나중에 사용자 추가 프롬프트(S · 조합)가 같은 이름으로
        # 다시 넣으면, [생성] 출발점이 그것을 Random 의 추가로 알고 지웠다(Codex 8차 리뷰 12-07)
        plan = context.metadata.get("_danbooru_variable_plan")
        if isinstance(plan, dict) and plan.get("added"):
            plan["added"] = [tag for tag in plan["added"] if str(tag).strip() in kept]

    @staticmethod
    def _auto_hidden(auto_hide: list):
        """가변 프롬프트 후보 중 이 사용자의 Auto Hide 가 지울 것 - PE 필터와 같은 함수로 판정한다(~ 보호 · 패턴 포함)."""
        if not auto_hide:
            return None
        from core.tag_filter_helpers import _process_auto_hide

        def hidden(names: list) -> set:
            kept, gone = list(names), []
            _process_auto_hide(kept, gone, list(auto_hide), quiet=True)
            return set(gone)
        return hidden

    def _vary_main_tags(self, main_tags: list, context, source_row, auto_hide=None) -> None:
        """가변 프롬프트 - 켜져 있으면 랜덤 본문에서 일부를 빼고 연관 태그를 넣는다(core/danbooru_weight_variable.py).
        Draft(순서 · 내용이 사용자 것) · 와일드카드 단독(본문이 아직 없다)은 건너뛴다. 실패하면 원문 그대로."""
        if context.settings.get("wildcard_standalone", False):
            return
        if source_row is not None and source_row.get("draft_protected") is not None:
            return
        module = self._advanced.module()
        if module is None or not hasattr(module, "_refresh_danbooru_settings"):
            return
        try:
            from core import danbooru_weight_variable as variable
            from core.danbooru_weight_post import effective_settings
            from core.event_map.random_link import ensure_event_map_service

            module._refresh_danbooru_settings()
            settings = effective_settings(module._danbooru_weight_settings)
            if not settings.get("variable_on"):
                return
            rating = settings.get("rating_override") if settings.get("rating_override_on") else None
            if rating not in ("g", "s", "q", "e"):
                raw = source_row.get("rating") if source_row is not None else None
                rating = str(raw or "").strip().lower()
                rating = rating if rating in ("g", "s", "q", "e") else None
            working = list(main_tags)
            report = variable.vary(working, settings, random.Random(), ensure_event_map_service(self.app_context),
                                   rating=rating, hidden=self._auto_hidden(auto_hide))
        except Exception as exc:   # 색인 · 설정 문제로 Random 을 깨뜨리지 않는다
            print(f"[Variable Prompt] skipped: {type(exc).__name__}")
            return
        if report is not None:
            main_tags[:] = working
            plan = report.pop("_plan", None)
            context.metadata["danbooru_variable_report"] = report
            if plan:   # [생성] 때 다시 바꾸기 - 필터 뒤 · 가중치 뒤에 다듬어진다(밑줄 키 = 런 기록에 안 남는다)
                context.metadata["_danbooru_variable_plan"] = plan

    def _category_filter_overrides(self) -> dict:
        """카테고리별 전처리 필터 오버라이드를 context 캐시에서 lazy load.

        매 생성마다 디스크를 읽지 않도록 context._pp_category_filter_cache 에 1회
        적재하고, 저장 커맨드(set_param category_filters)가 write-through 로 갱신한다."""
        ctx = self.app_context
        cache = getattr(ctx, "_pp_category_filter_cache", None)
        if cache is None:
            from core.prompt_engineering_settings import load_category_filter_overrides

            runtime_paths = getattr(ctx, "runtime_paths", None)
            try:
                cache = load_category_filter_overrides(save_root=getattr(runtime_paths, "save_dir", None))
            except Exception:
                cache = {}
            setattr(ctx, "_pp_category_filter_cache", cache)
        return cache if isinstance(cache, dict) else {}

    def execute_pipeline_hook(self, context: PromptContext) -> PromptContext:
        if getattr(self.app_context, "skip_prompt_engineering_hook", False):
            return context

        options = self._current_options()
        # [메인 랜덤 버튼 연결](아티스트 리모컨 · 2026-10-19) - 이번 생성에 뽑힌 작가를 프리픽스 맨 앞에. 토큰은 이 스레드의
        # 생성 한 번에만 실려 있다(`core.headless_random_prompt_service.random_artist_link`).
        from core.headless_random_prompt_service import (
            current_random_artist,
            current_random_artist_exclusive,
            current_random_artist_token,
        )

        # 삽입 솔로는 생성 사본에만 적용한다. 프리셋·모드가 바뀌었으면 자동 확정.
        tracker = getattr(self.app_context, "artist_insert_tracker", None)
        tracker_state = tracker.snapshot() if tracker is not None else None
        solo = tracker_state and tracker_state["solo"] and not options.get("exclusive_artist")
        if solo:
            from core.artist_insert_tracker import solo_options

            options = solo_options(self.app_context, options, tracker_state)
            if isinstance(getattr(context, "metadata", None), dict):
                context.metadata.pop("linked_artist", None)
        artist_token = "" if solo else current_random_artist_token()
        if artist_token:
            # 붙인 작가를 이 프롬프트의 맥락에 적는다 - 생성 요청이 같은 프롬프트일 때 그림에 옮겨 담는다
            # (`HeadlessGenerationService._capture_linked_artist`). 미리 만든 컷도 이 맥락째 설치된다.
            linked = current_random_artist()
            if linked and isinstance(getattr(context, "metadata", None), dict):
                context.metadata["linked_artist"] = linked
            options = dict(options)
            if current_random_artist_exclusive():
                # [다른 작가 숨김](작가 패널) - 붙일 작가만 남기고 PE · 랜덤 행의 다른 작가를 이번 사본에서 걷는다.
                from core.artist_insert_tracker import exclusive_options

                options = exclusive_options(self.app_context, options)
            pre = options.get("pre_prompt")
            if isinstance(pre, list):
                options["pre_prompt"] = [artist_token, *pre]
            else:
                pre_text = str(pre or "").strip()
                options["pre_prompt"] = split_tags_smart(f"{artist_token}, {pre_text}" if pre_text else artist_token)
        # E621 directly authored selections/templates are authoritative, unlike
        # sampled source tags. Still run this hook's prefix/suffix and wildcards.
        skip_preprocessing = bool(getattr(self.app_context, "skip_prompt_engineering_auto_hide", False)
                                  or context.settings.get("e621_explicit_tags", False))
        filter_manager = getattr(self.app_context, "filter_data_manager", None)

        prefix_tags = list(options.get("pre_prompt") or []) + list(context.prefix_tags)
        postfix_tags = list(context.postfix_tags) + list(options.get("post_prompt") or [])
        # `<anchor:ID>` 를 그 그룹의 아티스트 태그로 갈아 끼운다(사용자 지정).
        # ⚠️ 그룹이 없어도 부른다 - 짝 없는 표식을 **반드시** 걷어내야 한다.
        #    남겨 두면 `<anchor:1>` 이 그대로 모델에 그려 달라고 나간다.
        anchor_groups = options.get("anchor_groups") or {}
        prefix_tags = expand_anchor_tags(prefix_tags, anchor_groups)
        postfix_tags = expand_anchor_tags(postfix_tags, anchor_groups)
        main_tags = context.main_tags
        removed_tags = context.removed_tags
        source_row = context.source_row
        checkbox_options = {} if skip_preprocessing else dict(options.get("preprocessing_options") or {})

        # 이벤트 스트림(Storyteller) 중에는 Tag Implication 압축을 소비 지점에서 강제
        # OFF — 'bikini pull' 같은 새 행 태그가 carry로 유지해야 할 'bikini' 등 의상
        # 태그를 소거해 의상 전이를 깨뜨린다(사용자 결정). frozen 캡처의 fallback
        # 분기만 믿으면 모듈/세션 override 등 다른 options 경로가 빠져나간다 —
        # 캐릭터 freeze와 같은 교훈: 강제는 실제 적용되는 단일 소비 지점에서.
        event_stream = getattr(self.app_context, "event_stream_runtime", None)
        if checkbox_options and event_stream is not None and getattr(event_stream, "is_active", False):
            checkbox_options["tag_implication_compression"] = False

        if not skip_preprocessing:
            api_mode = context.settings.get("api_mode")
            sampling_mode = context.settings.get("comfyui_sampling_mode")
            from core.anima_engine.integration import managed_anima
            is_anima_mode = api_mode == "COMFYUI" and (managed_anima(self.app_context) or sampling_mode == "anima")

            if not checkbox_options.get("remove_work_title"):
                copyright = source_row.get("copyright")
                if isinstance(copyright, str) and copyright:
                    if is_anima_mode:
                        context.metadata["anima_copyright"] = copyright
                    else:
                        prefix_tags.insert(0, copyright)

            if not checkbox_options.get("remove_author"):
                artist = source_row.get("artist")
                if isinstance(artist, str) and artist:
                    if is_anima_mode:
                        context.metadata["anima_artist"] = artist
                    else:
                        prefix_tags.insert(0, artist)

            if not checkbox_options.get("remove_character_name"):
                character = source_row.get("character")
                if isinstance(character, str) and character:
                    if is_anima_mode:
                        context.metadata["anima_character"] = character
                    else:
                        prefix_tags.insert(0, character)

            # ⚠️ 주석은 **본문(랜덤 프롬프트)에만** 단다. 작품·캐릭터·아티스트에는
            #    안 단다(사용자 회수 2026-08-31: "칸만 차지하네요"). 값이 짧은데
            #    주석이 두 줄을 먹었고, 특히 `#아티스트:` 는 바로 뒤 선행고정
            #    와일드카드와 붙어 그것들이 아티스트인 것처럼 읽혔다.
            #    이 셋은 예전 그대로 prefix 머리에 꽂는다.
            if checkbox_options.get("category_annotation") and not is_anima_mode:
                context.metadata["category_annotation"] = True

        auto_hide = [] if skip_preprocessing else list(options.get("auto_hide") or [])
        context.metadata["_closed_eyes_sync_enabled"] = (
            not skip_preprocessing and checkbox_options.get("closed_eyes_sync", False)
        )
        if context.metadata["_closed_eyes_sync_enabled"]:
            # 눈 구도 동기화의 '원본 랜덤 프롬프트' - 가변 프롬프트 · Auto Hide · remove_* 전(사용자 지정 12-07)
            context.metadata["_eye_sync_original_tags"] = list(main_tags)

        # 가변 프롬프트가 추가한 태그는 e621 추천의 근거로 쓰지 않는다.
        boost_enabled = not skip_preprocessing and checkbox_options.get("e621_auto_boost")
        original_tags = set(main_tags) if boost_enabled else None

        if not skip_preprocessing and checkbox_options.get("danbooru_auto_weight"):
            # 가변 프롬프트(사용자 요청 2026-12-07) - 태그 필터 **앞**(넣은 태그도 필터 · 숨김을 거친다) ·
            # 가중치 **전**(넣은 태그도 보통 태그처럼 가중치 · 기록 · [생성] 재배정을 탄다).
            self._vary_main_tags(main_tags, context, source_row, auto_hide)

        original_count = len(main_tags)
        filter_result = apply_tag_filters(
            main_tags,
            removed_tags,
            checkbox_options,
            auto_hide,
            filter_manager,
            track_clothing_regions=True,
            # ⚠️ 전처리를 건너뛰는 경로에서는 오버라이드도 넘기지 않는다. 예전에는
            #    라운드 본문이 전부 `if enabled:` 안이라 빈 checkbox_options 만으로
            #    막혔지만, 개별 숨김(hide)은 스위치를 안 보므로 여기서 막아야 한다.
            #    '전처리 건너뛰기' 인데 태그가 사라지면 사용자는 원인을 못 찾는다.
            category_overrides=None if skip_preprocessing else self._category_filter_overrides(),
        )
        if filter_result.get("removed_clothes_by_region"):
            context.metadata["removed_clothes_by_region"] = filter_result["removed_clothes_by_region"]
        self._filter_variable_plan(context, main_tags, checkbox_options, auto_hide, filter_manager,
                                   None if skip_preprocessing else self._category_filter_overrides())
        if filter_result.get("filter_log"):
            context.metadata["filter_log"] = filter_result["filter_log"]
            context.metadata["original_tag_count"] = original_count
            context.metadata["remaining_tag_count"] = len(main_tags)
        context.metadata["debug_source_info"] = {
            "character": _json_safe_debug_value(source_row.get("character", "")),
            "copyright": _json_safe_debug_value(source_row.get("copyright", "")),
            "artist": _json_safe_debug_value(source_row.get("artist", "")),
            "id": _json_safe_debug_value(source_row.get("id", "")),
        }

        if not skip_preprocessing and checkbox_options.get("tag_implication_compression"):
            compressed = _compress_implied_main_tags(main_tags)
            if compressed:
                context.metadata["implication_compressed_tags"] = compressed
            self._note_variable_compression(context, main_tags, compressed)

        # 숨김·특징 제거·함의 압축을 통과한 원본만 근거로 삼는다. 가변 추가분까지 포함한
        # 중복·충돌 검사도 Auto-Weight 가 본문에 가중치 문법을 붙이기 전에 끝낸다.
        if original_tags is not None:
            source_tags = [tag for tag in main_tags if tag in original_tags]
            if context.settings.get("wildcard_standalone", False):
                context.metadata["_e621_source_tags"] = source_tags
            else:
                module = self._advanced.module()
                if module and hasattr(module, "_run_e621_boost"):
                    module._run_e621_boost(context, list(prefix_tags) + source_tags, main_tags)

        if not skip_preprocessing and checkbox_options.get("danbooru_auto_weight"):
            module = self._advanced.module()
            if module and hasattr(module, "_apply_danbooru_auto_weight"):
                # Auto-Weight's person context includes the PE prefix assembled in this hook.
                context.prefix_tags = prefix_tags
                pre_weight_tags = {tag.strip() for tag in main_tags}
                module._apply_danbooru_auto_weight(main_tags, context)
                context.metadata["_danbooru_weight_applied_tags"] = pre_weight_tags
                if context.settings.get("wildcard_standalone", False):
                    context.metadata["_danbooru_weight_deferred"] = True

        context.prefix_tags = prefix_tags
        context.postfix_tags = postfix_tags
        context.main_tags = main_tags
        return context


class PromptEngineeringClosedEyesHeadlessHook:
    def __init__(self, app_context):
        self.app_context = app_context

    def get_title(self):
        return "Eye Composition Sync"

    def execute_pipeline_hook(self, context: PromptContext) -> PromptContext:
        """눈 구도 동기화(사용자 지정 12-07) - 원본 랜덤 프롬프트에 눈 색 · 눈동자가 없고 눈이 안 보이는 구도면
        Prefix · Postfix(모든 모드) · 원본에 없던 본문 태그 · NAI 캐릭터 칸의 눈 색 · 눈동자를 숨긴다.
        [생성] 때 정해지는 캐릭터는 런에 남긴 결정으로 그때 숨긴다(api_service · headless_generation_service)."""
        if not context.metadata.get("_closed_eyes_sync_enabled"):
            return context
        body = list(context.main_tags or []) + list(getattr(context, "global_append_tags", None) or [])
        original = context.metadata.get("_eye_sync_original_tags")
        decision = eye_sync.decide(body if original is None else original, body)
        if not decision:
            return context

        api_mode = str(context.settings.get("api_mode") or "").upper()
        sync_info = {"active": True, "triggers": decision["triggers"], "mode": api_mode, "prefix_removed": [],
                     "postfix_removed": [], "main_removed": [], "character_removed": []}
        # S · 조합 추가 프롬프트(사용자 글)는 어디에 있든 그대로 - 이미 Prefix 에 있던 같은 태그가 그 글을 대신한다
        staged = {eye_sync.normalize(tag) for tag in context.metadata.get("_staging_extra_tags") or []}

        def _not_staged(core):
            if context.metadata.get("_staging_extra_in_sides"):
                return False   # S · 조합 와일드카드가 앞뒤 칸의 같은 와일드카드로 펼쳐졌다 - 무엇이 사용자 것인지 모른다
            return eye_sync.is_hide_tag(core) and eye_sync.normalize(core) not in staged

        context.prefix_tags, sync_info["prefix_removed"] = _remove_eye_feature_tags(context.prefix_tags, _not_staged)
        context.postfix_tags, sync_info["postfix_removed"] = _remove_eye_feature_tags(context.postfix_tags, _not_staged)
        # 본문은 원본에 없던 것만(조건부 규칙이 넣은 것) - 원본 · S · 조합 추가 프롬프트는 그대로
        keep = {eye_sync.normalize(tag) for tag in (original or [])} | staged

        def _foreign(core):
            return eye_sync.is_hide_tag(core) and eye_sync.normalize(core) not in keep

        context.main_tags, main_removed = _remove_eye_feature_tags(context.main_tags, _foreign)
        if getattr(context, "global_append_tags", None):
            context.global_append_tags, appended = _remove_eye_feature_tags(context.global_append_tags, _foreign)
            main_removed += appended
        sync_info["main_removed"] = main_removed
        self._note_variable_plan(context, decision["triggers"], bool(main_removed))
        if api_mode == "NAI":
            characters = context.settings.get("characters")
            sync_info["character_removed"].extend(_sync_closed_eyes_character_list(characters))
            generation_request = context.settings.get("_generation_request")
            nai_characters = getattr(generation_request, "nai_characters", None) if generation_request else None
            request_characters = getattr(nai_characters, "characters", None)
            if request_characters is not None and request_characters is not characters:
                sync_info["character_removed"].extend(_sync_closed_eyes_character_list(request_characters))
            sync_info["character_removed"].extend(
                _sync_closed_eyes_loaded_character_module(
                    self.app_context,
                    already_synced=characters,
                    require_same_source=isinstance(characters, list),
                )
            )

        # 발동했으면 늘 남긴다 - [생성] 때 정해지는 캐릭터가 이 결정을 읽는다(런 metadata 로 이어진다)
        context.metadata["closed_eyes_sync"] = sync_info
        return context

    @staticmethod
    def _note_variable_plan(context, triggers, body_changed: bool) -> None:
        """가변 프롬프트(Danbooru Auto-Weight)와 맞물림 - 발동한 태그(blindfold)는 [생성] 이 빼지 못하게 하고
        (빼면 안대는 사라지고 눈 색은 숨겨진 채), 본문을 지웠으면 판 · 계획을 지금 본문에 맞춘다."""
        plan = context.metadata.get("_danbooru_variable_plan")
        fired = set(triggers)
        if isinstance(plan, dict) and plan.get("cut"):
            plan["cut"] = [tag for tag in plan["cut"] if eye_sync.normalize(tag) not in fired]
        if isinstance(plan, dict) and plan.get("added"):
            # 가변 프롬프트가 넣은 안대가 발동시켰으면 그것은 본문으로 남긴다 - [생성] 이 출발점에서 빼고 다른 것을 뽑으면
            # 안대는 사라지고 눈 색만 숨겨진 채였다(Codex 4차 리뷰 12-07)
            plan["added"] = [tag for tag in plan["added"] if eye_sync.normalize(tag) not in fired]
        if isinstance(plan, dict):
            for key in ("choices", "removed"):   # 넣을 후보 · 되살릴 태그에도 숨김 대상은 두지 않는다
                if plan.get(key):
                    plan[key] = [tag for tag in plan[key] if not eye_sync.is_hide_tag(tag)]
        if body_changed:
            PromptEngineeringHeadlessPostHook._reconcile_variable_report(
                context, list(context.main_tags or []) + list(getattr(context, "global_append_tags", None) or []))


class PromptEngineeringAdvancedAfterWildcardHook:
    def __init__(self, app_context, method_name: str, title: str, predicate):
        self.app_context = app_context
        self.method_name = method_name
        self.title = title
        self.predicate = predicate
        self._advanced = _PromptEngineeringAdvancedModuleBridge(app_context)

    def get_title(self):
        return self.title

    def execute_pipeline_hook(self, context: PromptContext) -> PromptContext:
        if not self.predicate(context):
            return context
        module = self._advanced.module()
        method = getattr(module, self.method_name, None) if module else None
        if callable(method):
            return method(context)
        return context


class PromptEngineeringOutfitContextHeadlessHook:
    def __init__(self, app_context):
        self.app_context = app_context

    def get_title(self):
        return "Outfit Context Resolver"

    def execute_pipeline_hook(self, context: PromptContext) -> PromptContext:
        filter_manager = getattr(self.app_context, "filter_data_manager", None)
        if filter_manager is None or not getattr(filter_manager, "_clothing_event_meta", None):
            return context
        get_meta = getattr(filter_manager, "get_clothing_event_meta", None)
        get_region = getattr(filter_manager, "get_garment_region", None)
        if get_meta is None or get_region is None:
            return context

        all_tags = list(getattr(context, "prefix_tags", []) or []) \
            + list(getattr(context, "main_tags", []) or []) \
            + list(getattr(context, "postfix_tags", []) or [])
        if not all_tags:
            return context

        bound_events = []
        for tag in all_tags:
            meta = get_meta(tag)
            if meta and meta.get("garment_bound"):
                bound_events.append((tag, meta))
        if not bound_events:
            return context

        clothes_set = set(getattr(filter_manager, "clothes_list", set()) or set())
        region_lookup = getattr(filter_manager, "_clothing_tag_to_region", {}) or {}
        final_tag_set = set(all_tags)
        final_clothing: Set[str] = final_tag_set & clothes_set

        source_alive_clothing: Set[str] = set()
        source_row = getattr(context, "source_row", None)
        if source_row is not None:
            try:
                general_raw = source_row.get("general", "") if hasattr(source_row, "get") else ""
                general_raw = str(general_raw) if general_raw else ""
            except Exception:
                general_raw = ""
            if general_raw:
                for raw in general_raw.split(","):
                    token = raw.strip()
                    if token and token in clothes_set and token in final_tag_set:
                        source_alive_clothing.add(token)

        user_garments = list(final_clothing - source_alive_clothing)
        if not user_garments:
            return context

        user_regions: Set[str] = set()
        user_garment_nouns: Set[str] = set()
        for garment in user_garments:
            region = get_region(garment)
            if region:
                user_regions.add(region)
                if region == "FULL_BODY":
                    user_regions.update({"UPPER_BODY", "WAIST_HIP"})
            padded = f" {garment.lower()} "
            for known in region_lookup:
                if known and f" {known} " in padded:
                    user_garment_nouns.add(known)

        to_remove: Set[str] = set()
        for tag, meta in bound_events:
            event_noun = meta.get("garment_noun")
            event_region = meta.get("region")
            if event_noun and event_noun in user_garment_nouns:
                continue
            if event_region == "FULL_BODY":
                if user_regions:
                    to_remove.add(tag)
                continue
            if event_region and event_region in user_regions:
                to_remove.add(tag)

        if not to_remove:
            return context

        for list_name in ("prefix_tags", "main_tags", "postfix_tags"):
            tags = getattr(context, list_name, None)
            if tags:
                setattr(context, list_name, [tag for tag in tags if tag not in to_remove])
        context.metadata.setdefault("outfit_context_removed", []).extend(sorted(to_remove))
        return context


class PromptEngineeringRandomizedSubscriber:
    def __init__(self, app_context):
        self.app_context = app_context

    def handle(self, _data=None):
        event_stream = getattr(self.app_context, "event_stream_runtime", None)
        if event_stream and event_stream.should_freeze_random_prompt_side_effects():
            return
        store = get_prompt_engineering_store(self.app_context)
        state = store.state()
        # 기본 칸이든 더한 칸이든 - 지금 고른 **그 칸의** 풀과 Inject 로 굴린다.
        current = str(state.get("current_preset") or "")
        if not is_randomized_preset_name(current):
            return
        view = store.randomized_view(current)
        pool = list(view["pool"])
        if not pool:
            state["randomized_picked"] = {"slot": current, "preset": ""}
            print("⚠️ 랜덤 프리셋 목록이 비어있습니다")
            return
        selected = random.choice(pool)
        # 무엇을 뽑았는지 적어 둔다 - 화면의 Prefix · Postfix 는 이 프리셋의 글이고(읽기 전용), 이름이 없으면
        # 사용자는 그 글이 어디서 왔는지 알 길이 없다(사용자 지적 2026-10-05). 세션 상태일 뿐 저장하지 않는다.
        state["randomized_picked"] = {"slot": current, "preset": selected}
        preset_data = store.read_preset_data(selected, store.mode())
        module_settings = dict(preset_data.get("module_settings") or {})
        updates = {}
        base_pre = str(module_settings.get("pre_prompt", ""))
        wc_front = str(view["wildcard_front"] or "").strip()
        wc_back = str(view["wildcard_back"] or "").strip()
        wc_on = bool(view["wildcard_enabled"])
        if wc_on and (wc_front or wc_back):
            # Rebuild the leading prompt as: <front wildcard>, <rolled preset Prefix>, <back wildcard>.
            # 1.5 컨벤션: artist 류는 앞(front), character 류는 뒤(back). 토큰(__character__ 등)은
            # 미전개 상태로 둬서 파이프라인 와일드카드 단계가 매 생성 새로 reroll한다. 매 롤마다
            # 완전히 재구성하므로 키 없는/비활성 프리셋에서도 stale 토큰이 남지 않는다.
            trimmed = base_pre.strip()
            if trimmed.endswith(","):
                trimmed = trimmed[:-1].rstrip()
            updates["pre_prompt"] = ", ".join(part for part in (wc_front, trimmed, wc_back) if part)
        elif "pre_prompt" in module_settings:
            updates["pre_prompt"] = base_pre
        if "post_prompt" in module_settings:
            updates["post_prompt"] = module_settings.get("post_prompt", "")
        if updates:
            store.apply_settings(updates)

        main_settings = normalize_preset_main_settings(preset_data.get("main_settings") or {})
        main_settings.pop("prompt", None)
        if main_settings and getattr(self.app_context, "main_window", None):
            module = _PromptEngineeringAdvancedModuleBridge(self.app_context).module()
            if module and hasattr(module, "apply_main_ui_settings"):
                module.apply_main_ui_settings(main_settings)
        print(f"Random preset applied: {selected}")


def register_prompt_engineering_headless_runtime(app_context) -> None:
    if getattr(app_context, "prompt_engineering_headless_runtime_registered", False):
        return
    app_context.prompt_engineering_headless_runtime_registered = True
    post_hook = PromptEngineeringHeadlessPostHook(app_context)
    app_context.register_pipeline_hook(post_hook.get_pipeline_hook_info(), post_hook)
    for priority, hook in (
        (5, PromptEngineeringClosedEyesHeadlessHook(app_context)),
        (
            10,
            PromptEngineeringAdvancedAfterWildcardHook(
                app_context,
                "_execute_e621_after_wildcard",
                "e621 Auto-Boost",
                lambda context: "_e621_source_tags" in context.metadata,
            ),
        ),
        (
            15,
            PromptEngineeringAdvancedAfterWildcardHook(
                app_context,
                "_execute_danbooru_weight_after_wildcard",
                "Danbooru Auto-Weight",
                lambda context: (
                    "_danbooru_weight_deferred" in context.metadata
                    or "_danbooru_weight_applied_tags" in context.metadata
                ),
            ),
        ),
        (20, PromptEngineeringOutfitContextHeadlessHook(app_context)),
    ):
        app_context.register_pipeline_hook(
            {"target_pipeline": "PromptProcessor", "hook_point": "after_wildcard", "priority": priority},
            hook,
        )
    subscriber = PromptEngineeringRandomizedSubscriber(app_context)
    app_context.subscribe("random_prompt_triggered", subscriber.handle)
