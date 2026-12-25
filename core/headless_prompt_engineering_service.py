"""Headless Prompt Engineering module state service."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from core.nai_model_contract import NAI_PRESET_FILTER_GROUPS, nai_model_badge

HIRES_OVERLAY_DISALLOWED_NAMES = {"", "*randomized", "*snapshot", "(프리셋 없음)"}


QUICK_CATEGORIES = ("NAI5F", "NAI5M", "NAI5C", "NAI4.5F", "NAI4.5C", "ETC")
_QUICK_CATEGORY_BY_BADGE = {
    ("v5", "full"): "NAI5F",
    ("v5", "medium"): "NAI5M",
    ("v5", "curated"): "NAI5C",
    ("v4.5", "full"): "NAI4.5F",
    ("v4.5", "curated"): "NAI4.5C",
}

# 어느 프리셋을 보고 친 글인지 표식을 함께 받는 키들(위 `_text_and_preset_stamp`).
_STAMPED_TEXT_KEYS = frozenset({"pre_prompt", "post_prompt", "auto_hide"})
# 랜덤 프리셋(`*randomized` · `*randomized:이름`)을 고른 동안 받지 않는 글 - 굴림이 채우는 칸이다.
_RANDOMIZED_READONLY_KEYS = frozenset({"pre_prompt", "post_prompt"})


# ANIMA 기본 추천(사용자 지정 2026-09-27) — COMFYUI(외부 ComfyUI · 관리형 ANIMA 엔진 공통)와 WEBUI 가 같이 쓴다.
# Prefix 는 모드마다 그대로 두고 Postfix · Negative · Steps 27 · CFG 4.8 만 맞춘다(관리형 엔진 기본값과 같다).
ANIMA_RECOMMENDED_POST_PROMPT = (
    "(sketch, thin jaggy lines:0.42), (3d background, depth of field, blurry background, detailed background, "
    "film grain, specular highlights, hyper-detailed skin textures, cinematic atmospheric depth, "
    "shimmering highlights on the wet skin, rim lighting, moody chiaroscuro:0.53)"
)
ANIMA_RECOMMENDED_NEGATIVE = (
    "worst quality, low quality, score_1, score_2, score_3, artist name, blurry, jpeg artifacts, "
    "chromatic aberration, muted color, shadow, thick outlines"
)
ANIMA_RECOMMENDED_STEPS = 27
ANIMA_RECOMMENDED_CFG = 4.8
# ANIMA 모드(관리형 엔진) 기본 프리셋(사용자 지정 2026-09-30) - 프리셋 색인이 ANIMA 로 따로 선 뒤 첫 진입에 프리셋이
# 없으면 'default' 를 이것으로 만든다. Prefix · Postfix 만 다르고 나머지는 COMFYUI ANIMA 추천(@myowa)과 같다.
ANIMA_MODE_DEFAULT_PRE_PROMPT = "newest, year2024, (best quality), highres, absurdres"
ANIMA_MODE_DEFAULT_POST_PROMPT = "(sketch, thin jaggy lines:0.42)"


def wildcard_trace_from_context(ctx: Any) -> dict[str, Any]:
    """프롬프트 컨텍스트에서 이번에 펼쳐진 와일드카드 - `{history: [{name, value, location?, slot?, slot_label?}],
    state: [{name, current, total, dependent?, master?}]}`. 없으면 `{}`.

    생성 추적(`HeadlessGenerationService._build_generation_trace` - 그림 메타의 `prompt_context.wildcards`)과
    Random 응답의 PE 디버그 1차(`debug_snapshot.wildcards`)가 **함께 쓴다**. `<와일드카드>` 는 Random 의 파이프라인에서도
    펼쳐지는데, 1차가 이것을 안 실어 디버그 창은 생성한 뒤에야 와일드카드를 보였다(사용자 제보 2026-10-17).

    JSON-safe 만 담고 항목 수를 자른다(매 PNG 청크에 실린다). 실패해도 raise 하지 않는다.
    history 의 name · value 는 📌 고정이 그대로 쓰므로 **원문 그대로** 싣는다 - 안전 상한을 넘을 때만 자르고
    `name_truncated` / `value_truncated` 표식을 단다(예전 판은 200자에서 잘라 고정값이 토막났다 · 사용자 제보 2026-12-14).
    """
    from core.headless_wildcard_service import WILDCARD_TRACE_MAX_LEN as _MAX_LEN

    _MAX_ITEMS = 60
    _cap = lambda s: (s[:_MAX_LEN] + "…") if len(s) > _MAX_LEN else s

    def _history_entry(name: str, value: str) -> dict[str, Any]:
        entry: dict[str, Any] = {"name": _cap(name), "value": _cap(value)}
        if len(name) > _MAX_LEN:
            entry["name_truncated"] = True
        if len(value) > _MAX_LEN:
            entry["value_truncated"] = True
        return entry
    if ctx is None:
        return {}
    try:
        history: list[dict[str, Any]] = []
        rolls = getattr(ctx, "wildcard_rolls", None)
        if isinstance(rolls, list) and rolls:
            # 위치 인식 롤(블록별 뷰/위치 스코핑 freeze). (location, key, slot) 단위로 마지막
            # 값을 유지해 같은 키가 prefix·postfix 등 다른 블록에 있어도 따로 표시된다.
            seen: dict = {}
            for roll in rolls:
                if not isinstance(roll, dict):
                    continue
                key = str(roll.get("key", ""))
                if not key:
                    continue
                seen[(roll.get("location"), key, roll.get("slot"))] = roll
            for (loc, key, slot), roll in seen.items():
                entry = _history_entry(key, str(roll.get("value", "")))
                if loc is not None:
                    entry["location"] = str(loc)
                if slot is not None:
                    entry["slot"] = slot
                slot_label = roll.get("slot_label")
                if slot_label is not None:
                    entry["slot_label"] = slot_label
                history.append(entry)
                if len(history) >= _MAX_ITEMS:
                    break
        else:
            # 폴백: 위치 인식 롤이 없으면(구 경로/캐릭터 스냅샷 재사용) 키-only 히스토리.
            wc_history = getattr(ctx, "wildcard_history", None)
            if isinstance(wc_history, dict):
                for name, values in wc_history.items():
                    if not values:
                        continue
                    chosen = values[-1] if isinstance(values, (list, tuple)) else values
                    history.append(_history_entry(str(name), str(chosen)))
                    if len(history) >= _MAX_ITEMS:
                        break

        state: list[dict[str, Any]] = []
        wc_state = getattr(ctx, "wildcard_state", None)
        if isinstance(wc_state, dict):
            for name, info in wc_state.items():
                if not isinstance(info, dict):
                    continue
                entry: dict[str, Any] = {
                    "name": _cap(str(name)),
                    "current": int(info.get("current", 0) or 0),
                    "total": int(info.get("total", 0) or 0),
                }
                if "master_name" in info:
                    entry["dependent"] = True
                master = info.get("master_name")
                if master and str(master) not in {"", "unknown"}:
                    entry["master"] = _cap(str(master))
                state.append(entry)
                if len(state) >= _MAX_ITEMS:
                    break

        return {"history": history, "state": state} if (history or state) else {}
    except Exception:
        return {}


class HeadlessPromptEngineeringService:
    def __init__(self, context: Any):
        self.context = context

    @staticmethod
    def _empty_debug_snapshot() -> dict[str, Any]:
        return {
            "source_info": {},
            "filter_log": [],
            "original_count": 0,
            "remaining_count": 0,
            "e621_info": None,
            "implication_info": [],
            "variable_info": None,
        }

    @staticmethod
    def _debug_snapshot_from_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
        if not isinstance(metadata, dict):
            return HeadlessPromptEngineeringService._empty_debug_snapshot()

        def int_value(value: Any) -> int:
            try:
                return int(value or 0)
            except (TypeError, ValueError):
                return 0

        return {
            "source_info": copy.deepcopy(metadata.get("debug_source_info") or {}),
            "filter_log": copy.deepcopy(metadata.get("filter_log") or []),
            "original_count": int_value(metadata.get("original_tag_count")),
            "remaining_count": int_value(metadata.get("remaining_tag_count")),
            "e621_info": copy.deepcopy(metadata.get("e621_debug_info")),
            "implication_info": copy.deepcopy(metadata.get("implication_compressed_tags") or []),
            # 가변 프롬프트(12-07) - 무엇을 빼고 넣었나(핀 · 교집합 · 빈도 구간 · 상태)
            "variable_info": copy.deepcopy(metadata.get("danbooru_variable_report")),
        }

    # ── 우클릭 '자동 숨김' ───────────────────────────────────────────────
    #
    # 사용자 지정 2026-08-31: 프롬프트에서 태그를 우클릭해 두 곳 중 하나로 숨긴다.
    #   auto_hide_add     -> Auto-Hide 목록(모드 전체에 걸리는 한 칸)
    #   category_hide_add -> 그 태그가 속한 카테고리의 개별 숨김 목록
    #
    # ⚠️ 붙이기를 **백엔드에서** 한다. 화면이 현재 값을 읽어 이어 붙여 보내면,
    #    창이 둘이거나 디바운스가 겹칠 때 뒤에 도착한 쪽이 앞의 추가를 지운다.
    #    여기서는 언제나 살아 있는 값에 얹는다.

    @staticmethod
    def _clean_hidden_tag(value: Any) -> str:
        """태그 하나만 받는다. 쉼표·개행이 들어오면 거절한다.

        ⚠️ Auto-Hide 항목이 색인 여부를 안 보게 되면서(사양 변경 2026-08-31) 이 문이
           다시 열렸다. 여러 태그를 한꺼번에 끌어 놓으면 `a, b` 가 **한 항목으로**
           박혀 어떤 태그와도 안 맞는 죽은 줄이 남는다. 미수록 태그는 통과시키되
           태그가 아닌 것은 막는다 - 이 둘은 다른 이야기다.
        """
        text = str(value or '').strip().strip(',').strip()
        if not text or ',' in text or chr(10) in text:
            return ''
        return text

    def _classify_hidden_tag(self, tag: str) -> tuple[str, str]:
        """(option_key, 카테고리 이름). 어느 사전에도 없으면 ("", "").

        ⚠️ 실존하지 않는 태그(부분 선택 등)는 랜덤 프롬프트의 어떤 카테고리로도
           나오지 않으므로 숨길 자리가 없다(사용자 지정). 화면에서도 그 항목을
           막지만, 규칙은 **여기서도** 지킨다 - 한쪽만 막으면 안 막은 것이다.
        """
        from core.headless_random_prompt_service import ensure_filter_data_manager
        from core.prompt_category_annotation import (
            CATEGORY_REMOVAL_OPTION,
            _category_sets,
            category_label,
            classify,
        )

        manager = ensure_filter_data_manager(self.context)
        if manager is None:
            return '', ''
        key = classify(tag, _category_sets(manager))
        option_key = CATEGORY_REMOVAL_OPTION.get(key, '')
        return (option_key, category_label(key)) if option_key else ('', '')

    def _add_hidden_tag(self, key: str, value: Any):
        from core.prompt_engineering_settings import get_prompt_engineering_store

        context = self.context
        tag = self._clean_hidden_tag(value)
        if not tag:
            return context._toast('숨길 태그를 고르세요.', level='error')

        if key == 'auto_hide_add':
            store = get_prompt_engineering_store(context)
            settings = store.state(self._preset_mode())['settings']
            current = str(settings.get('auto_hide_prompt') or '')
            existing = {part.strip().lower() for part in current.replace(chr(10), ',').split(',')}
            if tag.lower() in existing:
                return [
                    context._toast(f'이미 Auto-Hide 에 있습니다: {tag}', level='info'),
                    self.state(),
                ]
            merged = f'{current.rstrip().rstrip(chr(44))}, {tag}' if current.strip() else tag
            store.apply_settings({'auto_hide_prompt': merged})
            return [
                context._toast(f'Auto-Hide 에 추가: {tag}', level='success'),
                self.state(),
            ]

        option_key, label = self._classify_hidden_tag(tag)
        if not option_key:
            return context._toast(
                f'사전에 없는 태그라 카테고리로 숨길 수 없습니다: {tag}', level='error')

        from core.prompt_engineering_settings import (
            load_category_filter_overrides,
            sanitize_tag_list,
            save_category_filter_overrides,
        )

        save_root = getattr(getattr(context, 'runtime_paths', None), 'save_dir', None)
        overrides = load_category_filter_overrides(save_root=save_root)
        entry = overrides.get(option_key) if isinstance(overrides.get(option_key), dict) else {}
        hide = list(entry.get('hide') or [])
        if tag.lower() in {item.strip().lower() for item in hide}:
            return [
                context._toast(f'이미 [{label}] 숨김 목록에 있습니다: {tag}', level='info'),
                self.state(),
            ]
        hide.append(tag)
        overrides[option_key] = {
            'exclude': list(entry.get('exclude') or []),
            'include': list(entry.get('include') or []),
            'hide': sanitize_tag_list(hide),
        }
        save_category_filter_overrides(overrides, save_root=save_root)
        context._pp_category_filter_cache = load_category_filter_overrides(save_root=save_root)
        return [
            context._toast(
                '숨김 처리를 되돌릴려면 [ 프롬프트 엔지니어링 > Setting & Preview >'
                ' 개별 제외 태그 ] 에서 수정합니다.', level='info'),
            self.state(),
        ]
    def _boost_v2_save_root(self) -> Any:
        # boost_v2_service._save_root 와 같은 해석: runtime save_dir, 없으면 repo_root/save.
        from pathlib import Path

        save_dir = getattr(getattr(self.context, "runtime_paths", None), "save_dir", None)
        return save_dir if save_dir else Path(getattr(self.context, "repo_root", ".")) / "save"

    def _boost_v2_settings(self) -> dict[str, Any]:
        from core.boost_v2 import load_boost_v2_settings, normalize_boost_v2_settings

        try:
            return load_boost_v2_settings(save_root=self._boost_v2_save_root())
        except Exception:
            return normalize_boost_v2_settings(None)

    def debug_snapshot(self) -> dict[str, Any]:
        current_context = getattr(self.context, "current_prompt_context", None)
        current_metadata = getattr(current_context, "metadata", None)
        snapshot = self._debug_snapshot_from_metadata(current_metadata)
        if snapshot != self._empty_debug_snapshot():
            return snapshot

        latest_run = getattr(getattr(self.context, "pipeline_run_registry", None), "latest_prompt_run", None)
        if not callable(latest_run):
            return snapshot
        run = latest_run()
        return self._debug_snapshot_from_metadata(getattr(run, "metadata", None))

    def state(self) -> dict[str, Any]:
        from core.prompt_engineering_settings import (
            RANDOMIZED_PRESET,
            get_prompt_engineering_store,
            is_randomized_preset_name,
            is_snapshot_preset_name,
            load_category_filter_overrides,
            randomized_slot_label,
        )

        context = self.context
        store = get_prompt_engineering_store(context)
        self.ensure_first_run_recommended_preset()
        preset_mode = self._preset_mode()   # 프리셋 색인 - 관리형 ANIMA 는 "ANIMA"(api_mode 는 COMFYUI)
        if store.state().pop("randomized_needs_roll", False):
            # 랜덤 칸으로 열렸다(다시 켰거나 목록을 다시 읽었다). 살아 있는 Prefix · Postfix 는 직전 프리셋의 것이라
            # 그 칸의 풀에서 한 번 굴려 채운다 - 고를 때 굴리는 것과 같은 이유다.
            self._roll_randomized_preset()
        settings = store.collect_settings()
        _runtime_paths = getattr(context, "runtime_paths", None)
        # 카테고리 필터 오버라이드도 전역 디스크 SSOT — 모드 캐시가 아니라 fresh 읽는다.
        category_filters = load_category_filter_overrides(save_root=getattr(_runtime_paths, "save_dir", None))
        state = store.state()
        preset_options = store.preset_options()

        def preset_summary(
            name: str,
            mode: str | None = None,
            thumbnails: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            if is_randomized_preset_name(name):
                # 랜덤 칸. 기본 칸은 모델을 기억하지 않아 배지가 없고(화면이 어느 갈래에서든 보여 준다),
                # 더한 칸은 기억하는 모델로 배지와 갈래가 정해진다 - 프리셋과 같은 필터에 실린다.
                view = store.randomized_view(name)
                summary = {
                    "name": name,
                    "api_mode": preset_mode,
                    "randomized": True,
                    "randomized_pool": list(view["pool"]),
                    "description": "Randomized preset pool",
                    "pre_prompt_preview": "",
                    "post_prompt_preview": "",
                    "thumbnail_url": "",
                }
                if preset_mode.upper() == "NAI" and randomized_slot_label(name):
                    badge = nai_model_badge((view.get("main_settings") or {}).get("model"), context)
                    summary.update({
                        "model_key": badge["key"],
                        "model_label": badge["label"],
                        "model_family": badge["family"],
                        "model_group": badge["group"],
                        "model_variant": badge.get("variant", ""),
                    })
                return summary
            data = store.read_preset_data(name, mode or preset_mode)
            module_settings = data.get("module_settings") if isinstance(data, dict) else {}
            module_settings = module_settings if isinstance(module_settings, dict) else {}
            api_mode = str(data.get("api_mode") or mode or preset_mode)
            # 프리셋이 어느 모델로 저장됐는지. Quick Preset 목록의 `[NAI4.5C]` 배지와
            # 그 위 필터 바(ALL/NAI5/NAI4.5/ETC)가 이 값을 쓴다. NAI 프리셋만 의미가
            # 있고(다른 모드는 모델 개념이 다르다), 모델을 안 적고 저장된 옛 프리셋은
            # 라벨 없이 ETC 로 간다 - 숨기면 다른 갈래에서 사라져 버린다.
            badge = {"key": "", "label": "", "family": "", "group": "etc", "variant": ""}
            if api_mode.upper() == "NAI":
                main_settings = data.get("main_settings") if isinstance(data, dict) else {}
                main_settings = main_settings if isinstance(main_settings, dict) else {}
                badge = nai_model_badge(main_settings.get("model"), context)
            summary = {
                "name": name,
                "api_mode": api_mode,
                "model_key": badge["key"],
                "model_label": badge["label"],
                "model_family": badge["family"],
                "model_group": badge["group"],
                "model_variant": badge.get("variant", ""),
                "description": str(data.get("description") or ""),
                "pre_prompt_preview": str(module_settings.get("pre_prompt") or ""),
                # 프리셋 검색이 볼 나머지 본문. prefix 만 실으면 postfix 에만 있는
                # 태그로 찾을 수 없어 "포함하는 프리셋 검색"이 반만 맞는다.
                # read_preset_data 는 이미 읽어 둔 것이라 추가 IO 는 없다.
                # auto_hide 는 **싣지 않는다** — 대개 프리셋끼리 공유하는 값이라
                # 검색에 넣으면 전부가 걸려 필터가 무뎌진다(사용자 지적).
                "post_prompt_preview": str(module_settings.get("post_prompt") or ""),
                # 썸네일 SSOT는 previews 디렉터리의 파일 — 프리셋 JSON에는
                # thumbnail_url이 기록된 적이 없어 항상 "No image"가 나오던 버그.
                # 목록 단위 벌크 맵으로 조회(프리셋별 stat 프로브 방지).
                "thumbnail_url": str((thumbnails or {}).get(name) or data.get("thumbnail_url") or ""),
            }
            if is_snapshot_preset_name(name):
                source = str(data.get("source") or "")
                summary.update(snapshot=True, snapshot_source=source, description="Snapshot",
                               thumbnail_url=store.snapshot_store(mode or preset_mode).image_url(source))
            return summary

        webui_presets = store.list_preset_names("WEBUI")
        from core.prompt_engineering_settings import preset_thumbnail_url_map

        current_mode_key = preset_mode
        # WEBUI이면 같은 썸네일 디렉터리를 두 번 읽지 않는다. fresh 목록과 캐시된 옵션의 차이는 보존한다.
        thumb_names = (list(dict.fromkeys([*preset_options, *webui_presets]))
                       if current_mode_key == "WEBUI" else list(preset_options))
        current_thumbs = preset_thumbnail_url_map(context, thumb_names, current_mode_key)
        webui_thumbs = (current_thumbs if current_mode_key == "WEBUI"
                        else preset_thumbnail_url_map(context, list(webui_presets), "WEBUI"))
        # 랜덤 칸이 여럿이다(사용자 지정 2026-10-04). 풀 · Inject 는 **지금 보는 칸**의 것을 싣는다 - 랜덤 칸을
        # 고른 채로만 관리 화면이 열리므로 화면이 본 칸과 같다(고르지 않았으면 기본 칸).
        randomized = store.randomized_view()
        summaries = [preset_summary(name, thumbnails=current_thumbs) for name in preset_options]
        quick_favorites = []
        if current_mode_key == "NAI":
            by_name = {summary["name"]: summary for summary in summaries}
            for name in store.quick_favorite_names():
                summary = by_name.get(name)
                if summary is None:
                    continue
                quick_favorites.append({
                    "name": name,
                    "category": _QUICK_CATEGORY_BY_BADGE.get(
                        (summary.get("model_family"), summary.get("model_variant")), "ETC"
                    ),
                    "model_label": summary["model_label"],
                    "thumbnail_url": summary["thumbnail_url"],
                })
        payload = {
            "api_mode": current_mode_key,
            "preset": state["current_preset"],
            "preset_options": preset_options,
            "preset_summaries": summaries,
            "quick_favorites": quick_favorites,
            "quick_categories": list(QUICK_CATEGORIES),
            # Quick Preset 위 필터 바의 갈래. 프론트가 이름을 박지 않도록 계약에서 준다.
            # NAI 모드에서만 의미가 있으므로 다른 모드에서는 빈 목록을 보낸다.
            "preset_filter_groups": (
                [{"key": k, "label": lbl} for k, lbl in NAI_PRESET_FILTER_GROUPS]
                if current_mode_key == "NAI" else []
            ),
            "webui_preset_options": webui_presets,
            "webui_preset_summaries": [
                preset_summary(name, "WEBUI", thumbnails=webui_thumbs) for name in webui_presets
            ],
            "randomized_active": is_randomized_preset_name(state["current_preset"]),
            "randomized_name": randomized["name"],
            "randomized_names": store.randomized_names(),
            "randomized_can_delete": randomized["name"] != RANDOMIZED_PRESET,
            # 이번에 뽑힌 프리셋 - 지금 고른 랜덤 프리셋에서 굴린 것일 때만(다른 칸에서 굴린 이름을 싣지 않는다).
            "randomized_picked": self._randomized_picked(state),
            "randomized_preset_list": list(randomized["pool"]),
            "randomized_available_presets": store.randomized_available_presets(),
            "randomized_wildcard_front": randomized["wildcard_front"],
            "randomized_wildcard_back": randomized["wildcard_back"],
            "randomized_wildcard_enabled": randomized["wildcard_enabled"],
            "pre_prompt": settings.get("pre_prompt", ""),
            "post_prompt": settings.get("post_prompt", ""),
            "auto_hide": settings.get("auto_hide_prompt", ""),
            "preprocessing": dict(settings.get("preprocessing_options") or {}),
            # 세션 전용 토글 — store가 아니라 context 세션 플래그에서 직접 읽는다(비영속).
            "ollama_auto_boost": bool(getattr(context, "ollama_auto_boost", False)),
            # Both engines read global files. A mode or preset may still hold an older snapshot.
            "e621_settings": store.boost_window_settings("e621_boost_user.json"),
            "danbooru_settings": store.boost_window_settings("danbooru_auto_weight_user.json"),
            "boost_v2_settings": self._boost_v2_settings(),
            "category_filters": category_filters,
            "debug_snapshot": self.debug_snapshot(),
            "preset_can_save_current": state["current_preset"] not in ("", "(프리셋 없음)", "*randomized"),
            "preset_can_delete": state["current_preset"] not in ("", "(프리셋 없음)", "*randomized", "*snapshot", "default"),
        }
        return context._module_state_payload("prompt_engineering", payload)

    def ensure_first_run_recommended_preset(self) -> tuple[bool, str]:
        from core.prompt_engineering_settings import get_prompt_engineering_store, is_snapshot_preset_name

        context = self.context
        store = get_prompt_engineering_store(context)
        mode = self._preset_mode()
        if is_snapshot_preset_name(store.state(mode).get("current_preset")):
            return False, ""
        if mode == "ANIMA":
            # ANIMA 색인에 프리셋 파일이 하나도 없으면 **무조건** default(ANIMA 기본값) - 사용자 지정 09-30. 마지막 프리셋
            # 기록은 보지 않는다(지운 프리셋을 가리키는 기록이 남아 있으면 빈 색인이 빈 default 로 시작했다).
            if store.list_preset_names(mode):
                return False, ""
            ok, message = self._create_anima_mode_default(store)
        else:
            if mode == "COMFYUI" and not self._is_comfyui_anima_mode():
                return False, ""
            if mode not in {"NAI", "WEBUI", "COMFYUI"}:
                return False, ""
            if store.load_last_used_preset(mode):
                return False, ""
            user_presets = [
                name
                for name in store.list_preset_names(mode)
                if name not in {"", "default", "*randomized"}
            ]
            if user_presets:
                return False, ""
            ok, message = self.create_and_apply_recommended_preset(save_current=False)
        if ok:
            print(f"Remote Web: first-run recommended preset applied: {message}", flush=True)
        return ok, message

    def ensure_first_run_recommended_preset_payloads(self) -> list[dict[str, Any]]:
        ok, _message = self.ensure_first_run_recommended_preset()
        if not ok:
            return []
        context = self.context
        return [
            self.state(),
            context.generation_param_schema_payload(),
            {
                "type": "prompt_sync",
                "prompt": context.prompt_text,
                "negative": context.negative_prompt_text,
                "negative_prompt": context.negative_prompt_text,
            },
        ]

    def persist_active_settings(self) -> tuple[bool, str]:
        from core.prompt_engineering_settings import get_prompt_engineering_store

        # 떠나온 모드의 편집까지 쓴다 - COMFYUI <-> ANIMA 는 엔진만 바꿔도 프리셋 색인이 바뀐다(09-30)
        return get_prompt_engineering_store(self.context).persist_all_dirty()

    def set_param(self, key: str, value: Any) -> dict[str, Any] | list[dict[str, Any]] | None:
        from core.headless_random_prompt_service import pipeline_swap_lock
        with pipeline_swap_lock(self.context):
            return self._draft_locked_set_param(key, value)

    def _draft_locked_set_param(self, key: str, value: Any) -> dict[str, Any] | list[dict[str, Any]] | None:
        from core.prompt_engineering_settings import get_prompt_engineering_store, is_randomized_preset_name

        context = self.context
        store = get_prompt_engineering_store(context)
        text_value, stamp = self._text_and_preset_stamp(value)
        if key in _STAMPED_TEXT_KEYS and stamp:
            # ⚠️ **어느 프리셋을 보고 친 글인가.** 화면은 프리셋을 바꾼 뒤에도 잠깐
            #    앞 프리셋의 글을 들고 있다(디바운스 500ms · 창이 둘일 때의 에코).
            #    그 글이 스왑 뒤에 도착하면 살아 있는 설정이 오염되고, 이어지는
            #    저장이 그것을 파일에 박는다(사용자 제보 2026-08-25).
            #    보고 친 프리셋과 지금 프리셋이 다르면 **버린다** - 사용자는 그 글을
            #    이 프리셋에 쓰려고 친 적이 없다.
            current = str(store.state(self._preset_mode()).get("current_preset") or "")
            if current and current != stamp:
                print(
                    f"[info] dropped stale prompt-engineering edit ({key}):"
                    f" typed for {ascii(stamp)}, current is {ascii(current)}",
                    flush=True,
                )
                return self.state()
        if key in _RANDOMIZED_READONLY_KEYS and is_randomized_preset_name(
            store.state(self._preset_mode()).get("current_preset")
        ):
            # 랜덤 프리셋의 Prefix · Postfix 는 **뽑힌 프리셋의 글**이다 - 읽기 전용(사용자 지정 2026-10-05).
            # 고친 글은 어디에도 저장되지 않고 다음 Random 의 굴림이 덮으므로, 받으면 '고쳐졌다' 고 보일 뿐이다.
            # 입구가 여럿이라(PE 창 · 빠른 수정 창 · /prefix · Artist Thumbnail · 에이전트) 여기 한 곳에서 막는다.
            print(f"[info] dropped prompt-engineering edit ({key}): randomized preset is read-only", flush=True)
            return self.state()
        if key == "pre_prompt":
            store.apply_settings({"pre_prompt": text_value})
        elif key == "post_prompt":
            store.apply_settings({"post_prompt": text_value})
        elif key == "auto_hide":
            store.apply_settings({"auto_hide_prompt": text_value})
        elif key == "preset":
            # The client flushes stamped edits before this explicit user switch.
            # Persist only the departing module draft; generated Main is not a save.
            if text_value not in store.preset_options():
                return context._toast(f"프리셋을 찾을 수 없습니다: {text_value}", level="error")
            if text_value == "*snapshot":
                working = store.read_preset_data(text_value)
                saved_model = (working.get("main_settings") or {}).get("model")
                if (context._snapshot_service()._support_blocker()
                        or nai_model_badge(saved_model, context)["family"] not in {"v4.5", "v5"}):
                    return context._toast("Snapshot은 NAI V4.5 / V5에서 지원됩니다", level="error")
            try:
                store.persist_active_settings()
            except OSError as exc:
                return [
                    context._toast(f"현재 프리셋 저장 실패 — 전환을 취소했습니다: {exc}", level="error"),
                    self.state(),
                ]
            if not store.set_preset(text_value):
                return context._toast(f"프리셋을 찾을 수 없습니다: {text_value}", level="error")
            if is_randomized_preset_name(text_value):
                # 랜덤 칸을 고른 순간 그 칸의 풀에서 **한 번 굴려 둔다.** 안 굴리면 다음 Random 까지 앞 프리셋의
                # Prefix · Postfix 가 그대로 남는다 - NAI5 칸을 골랐는데 4.5 프리셋의 글이 보이고 쓰인다(실측 10-04).
                self._roll_randomized_preset()
            return self._apply_preset_main_settings_response(store, text_value)
        elif key == "preset_save_current":
            ok, message = store.save_current_preset(main_settings=self._capture_main_settings())
            if not ok:
                return context._toast(message, level="error")
        elif key == "preset_create":
            ok, message = store.create_preset(text_value, main_settings=self._capture_main_settings())
            if not ok:
                return context._toast(message, level="error")
        elif key in ("preset_apply_recommended", "preset_apply_artist_bench"):
            # ⚠️ 영점은 **제 키로** 온다. 값으로 갈랐다가는 `"artist_bench"` 가 모델
            #    키 자리에 들어가, 판정에 걸리지 않아 조용히 V4.5 추천이 적용된다.
            if key == "preset_apply_artist_bench":
                ok, message = self.create_and_apply_recommended_preset(flavor="artist_bench")
                label = "V5 영점 프리셋 적용"
            else:
                # 값은 고른 모델 키(`NAID5F` / `NAID4.5F`). 예전 클라이언트는 `"true"` 를
                # 보내는데, 그건 모델 키가 아니라 아래 판정에서 자연히 V4.5 로 떨어진다.
                ok, message = self.create_and_apply_recommended_preset(model_key=text_value)
                label = "추천 프리셋 적용"
            if not ok:
                return context._toast(message, level="error")
            return [
                context._toast(f"{label}: {message}", level="success"),
                self.state(),
                context.generation_param_schema_payload(),
                {
                    "type": "prompt_sync",
                    "prompt": context.prompt_text,
                    "negative": context.negative_prompt_text,
                    "negative_prompt": context.negative_prompt_text,
                },
            ]
        elif key in {"preset_delete", "preset_delete_in_mode"}:
            delete_mode = self._preset_mode()
            target = text_value or store.state()["current_preset"]
            if key == "preset_delete_in_mode":
                # Manage Preset 카드 [삭제] - 값 = {"name", "mode"}. 확인 창을 띄운 사이 다른 탭이 모드를 바꿨으면
                # 지금 모드의 같은 이름이 지워진다 - 확인한 모드와 다르면 거절한다(Codex 재리뷰 12-02).
                try:
                    payload = json.loads(text_value or "{}")
                except Exception:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                if str(payload.get("mode") or "") != delete_mode:
                    return [context._toast("모드가 바뀌어 프리셋을 지우지 않았습니다. 다시 고르세요.", level="error"),
                            self.state()]
                target = str(payload.get("name") or "")   # 빈 이름은 delete_preset 이 거절한다(현재 프리셋으로 번지지 않는다)
            ok, message = store.delete_preset(target)
            if not ok:
                return context._toast(message, level="error")
            # 지운 프리셋의 Manage Preset 일괄 결과도 휴지통으로 - 같은 이름으로 새로 만들면 옛 그림이 되살아난다.
            from core.preset_batch_thumbs import forget_result
            forget_result(context, delete_mode, message)
        elif key in {"preset_quick_toggle", "preset_quick_remove"}:
            if key == "preset_quick_toggle" and self._preset_mode() != "NAI":
                return [context._toast("Quick 은 NAI 모드에서만 씁니다", level="error"), self.state()]
            try:
                if key == "preset_quick_toggle":
                    ok, message = store.toggle_quick_favorite(text_value)
                    if not ok:
                        return [context._toast(message, level="error"), self.state()]
                else:
                    store.remove_quick_favorite(text_value)
            except OSError:
                return [context._toast("Quick 목록을 저장하지 못했습니다.", level="error"), self.state()]
            return self.state()
        elif key == "preset_rename":
            # 값 = {"from": 옛 이름, "to": 새 이름}(사용자 요청 2026-10-17 - Manage Preset 의 [이름 바꾸기]).
            try:
                payload = json.loads(text_value or "{}")
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            old_name = str(payload.get("from") or store.state()["current_preset"])
            rename_mode = self._preset_mode()
            ok, message = store.rename_preset(old_name, str(payload.get("to") or ""))
            if not ok:
                return [context._toast(message, level="error"), self.state()]
            # Manage Preset 일괄 결과도 새 이름으로 따라간다(옛 이름에 남으면 같은 이름의 새 프리셋에 붙는다).
            from core.preset_batch_thumbs import rename_result
            from core.prompt_engineering_settings import sanitize_preset_name
            rename_result(context, rename_mode, sanitize_preset_name(old_name), message)
            return [context._toast(f"이름을 바꿨습니다: {old_name} → {message}", level="success"), self.state()]
        elif key == "randomized_add":
            ok, message = store.add_randomized_preset(text_value)
            if not ok:
                return context._toast(message, level="error")
        elif key == "randomized_remove":
            ok, message = store.remove_randomized_preset(text_value)
            if not ok:
                return context._toast(message, level="error")
        elif key == "randomized_clear":
            store.clear_randomized_presets()
        elif key == "randomized_wildcard":
            try:
                payload = json.loads(text_value or "{}")
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            store.set_randomized_wildcard(
                str(payload.get("front") or ""),
                str(payload.get("back") or ""),
                bool(payload.get("enabled")),
            )
        elif key == "randomized_slot_create":
            # 랜덤 칸을 하나 더한다(값 = 이름). 지금의 생성 설정을 그 칸이 기억하고 그 칸으로 넘어간다 -
            # 프리셋 만들기(`preset_create`)와 같은 손놀림이다. 지우기는 `preset_delete` 가 그 이름으로 받는다.
            # 떠나는 프리셋의 편집은 먼저 적어 둔다(프리셋을 바꿀 때와 같다).
            try:
                store.persist_active_settings()
            except OSError as exc:
                return [
                    context._toast(f"현재 프리셋 저장 실패 — 랜덤 칸을 만들지 않았습니다: {exc}", level="error"),
                    self.state(),
                ]
            ok, message = store.create_randomized_slot(text_value, main_settings=self._capture_main_settings())
            if not ok:
                return context._toast(message, level="error")
        elif key == "e621_settings":
            settings = json.loads(text_value or "{}")
            if not isinstance(settings, dict):
                return context._toast("Invalid e621 settings", level="error")
            from core.prompt_engineering_settings import load_e621_settings

            # Older clients send just mode, weight and hidden_tags. Keep the user's engine and cap.
            previous = load_e621_settings(save_root=store._save_root)
            settings = {**previous, **settings}
            if settings.get("engine") not in ("legacy", "v2"):
                settings["engine"] = "legacy"
            limit = settings.get("max_e621")
            settings["max_e621"] = max(0, min(limit, 6)) if type(limit) is int else 3
            store.save_e621_settings(settings)
            store.apply_settings({"e621_settings": settings})
        elif key == "danbooru_settings":
            settings = json.loads(text_value or "{}")
            if not isinstance(settings, dict):
                return context._toast("Invalid Danbooru settings", level="error")
            from core.danbooru_weight_post import sanitize_settings

            settings = sanitize_settings(settings)   # 잘못된 값은 기본값으로 - 저장 파일이 생성을 깨뜨리지 않게
            store.save_danbooru_weight_settings(settings)
            store.apply_settings({"danbooru_weight_settings": settings})
        elif key == "boost_v2_settings":
            # Boost v2(llama.cpp) 전역 설정 — 디스크 SSOT(boost_v2_user.json)만. PE 프리셋/모드 캐시에 안 싣는다.
            from core.boost_v2 import save_boost_v2_settings

            settings = json.loads(text_value or "{}")
            if not isinstance(settings, dict):
                return context._toast("Invalid Boost v2 settings", level="error")
            current = self._boost_v2_settings()
            saved = save_boost_v2_settings({**current, **settings}, save_root=self._boost_v2_save_root())
            # 할당 장치나 모델이 바뀌면 곧바로 옮긴다(도는 요청은 끝낸 뒤) — boost_v2_routes 가 구독.
            # 엔진은 Assist 도 쓰므로 Boost 백엔드와 무관하게 알린다(엔진이 놀고 있으면 내리고, Auto Boost 가 켜져 있으면 다시 올린다).
            if saved.get("model") != current.get("model") or saved.get("device") != current.get("device"):
                try:
                    context.publish("boost_v2_device_changed", {"device": saved.get("device"), "model": saved.get("model")})
                except Exception:
                    pass
        elif key == "category_filters":
            # 단일 카테고리 부분 업데이트:
            #   {"category": <option_key>, "exclude": [...], "include": [...], "hide": [...]}
            # 전체 맵에 머지 후 전역 디스크 SSOT(pp_category_filters.json)에 영속화하고
            # 런타임 캐시를 write-through 갱신한다. 셋 다 비면 해당 카테고리 삭제.
            #
            # ⚠️ **없는 키는 지우지 않고 그대로 둔다.** 이 한 줄이 없으면 좁은 동기화가
            #    레코드 전체를 덮는다 - ⚙ 편집기는 exclude/include 만 보내므로, 우클릭이
            #    넣어 둔 hide 가 저장 한 번에 통째로 날아간다(옛 클라이언트도 마찬가지).
            from core.prompt_engineering_settings import (
                CATEGORY_FILTER_OPTION_KEYS,
                load_category_filter_overrides,
                sanitize_tag_list,
                save_category_filter_overrides,
            )

            try:
                payload = json.loads(text_value or "{}")
            except Exception:
                payload = None
            if not isinstance(payload, dict):
                return context._toast("Invalid category filter settings", level="error")
            category = str(payload.get("category") or "").strip()
            if category not in CATEGORY_FILTER_OPTION_KEYS:
                return context._toast(f"Unknown filter category: {category}", level="error")
            save_root = getattr(getattr(context, "runtime_paths", None), "save_dir", None)
            overrides = load_category_filter_overrides(save_root=save_root)
            current = overrides.get(category) if isinstance(overrides.get(category), dict) else {}
            lists: dict[str, list[str]] = {}
            for field in ("exclude", "include", "hide"):
                if field not in payload:
                    lists[field] = list(current.get(field) or [])
                    continue
                raw = payload.get(field)
                if not isinstance(raw, list):
                    return context._toast("Invalid category filter tags", level="error")
                lists[field] = sanitize_tag_list(raw)
            if any(lists.values()):
                overrides[category] = lists
            else:
                overrides.pop(category, None)
            save_category_filter_overrides(overrides, save_root=save_root)
            # 다음 생성이 디스크 재읽기 없이 반영하도록 런타임 캐시를 갱신(정규화된 SSOT 재적재).
            context._pp_category_filter_cache = load_category_filter_overrides(save_root=save_root)
        elif key in ("auto_hide_add", "category_hide_add"):
            return self._add_hidden_tag(key, text_value)
        elif key == "debug_refresh":
            pass
        elif key == "ollama_auto_boost":
            # ⚠️ 세션 전용 토글(비영속). store/preset/save 어디에도 기록하지 않는다 —
            # 항상 OFF로 시작하고 사용자가 직접 켜야만 ON. (pp_* 영속 경로와 분리)
            enabled = context._coerce_bool(value)
            context.ollama_auto_boost = enabled
            # 엔진 관리: ON이면 앱 내장 엔진을 미리 올리고, OFF면 Boost 의 임대를 놓는다(boost_v2_routes 가 구독 —
            # 뒤에서 처리해 이벤트 루프/응답을 막지 않는다).
            try:
                context.publish("ollama_auto_boost_changed", {"enabled": enabled})
            except Exception:
                pass
        elif key.startswith("pp_"):
            option_key = key[3:]
            settings = store.collect_settings()
            preprocessing = dict(settings.get("preprocessing_options") or {})
            preprocessing[option_key] = context._coerce_bool(value)
            store.apply_settings({"preprocessing_options": preprocessing})
        else:
            return None
        return self.state()

    def create_and_apply_recommended_preset(
        self, *, save_current: bool = True, model_key: str = "", flavor: str = "",
    ) -> tuple[bool, str]:
        """추천 프리셋을 만들어 즉시 적용한다.

        NAI 모드에서는 `model_key` 로 **어느 세대의 추천인지** 고른다(사용자 지시
        2026-08-21). V5 와 V4.5 는 같은 프롬프트에 다르게 반응해서 추천 묶음 자체가
        다르다 - 하나로 뭉뚱그리면 어느 쪽에서도 추천이 아니게 된다.
        빈 값이면 지금까지처럼 V4.5 추천을 쓴다(기존 동작 유지).

        `flavor="artist_bench"` 는 **V5 영점 프리셋**이다(사용자 지정 2026-09-19).
        추천과 목적이 다르다 - 추천은 '예쁘게', 영점은 '작가 말고는 전부 같게' 다.
        ⚠️ 그래서 모드를 **묻지 않고 NAI 로 못 박는다**. 영점의 근거인 `bench_0914`
           가 NAID5F 로 뽑은 설정이라, 다른 백엔드에 얹으면 영점이 아니다.
        """
        from core.prompt_engineering_settings import get_prompt_engineering_store

        context = self.context
        store = get_prompt_engineering_store(context)
        mode = self._preset_mode()
        if str(flavor or "").strip() == "artist_bench":
            if mode != "NAI":
                return False, "V5 영점 프리셋은 NAI 모드에서만 적용할 수 있습니다."
            # 이름은 사용자가 지정했다 - 이미 있으면 숫자가 붙는다(덮어쓰지 않는다).
            preset_name = self._unique_preset_name(store, "artist_bench_recommend", mode)
            # 추천과 같은 틀: 지금 설정 위에 **영점만** 얹는다. 통째로 갈면 프리셋이
            # 담지 않는 다른 모듈 설정이 조용히 사라진다.
            module_settings = store.collect_settings(mode)
            module_settings.update(self._artist_bench_recommended_module_settings())
            main_settings = self._artist_bench_recommended_main_settings()
        elif mode == "ANIMA":
            # 관리형 ANIMA 엔진 - 자기 색인에 ANIMA 모드 기본값으로(첫 진입의 'default' 와 같은 값)
            preset_name = self._unique_preset_name(store, "recommend_anima", mode)
            module_settings = self._anima_mode_default_module_settings()
            main_settings = self._anima_mode_main_settings()
        elif mode == "COMFYUI":
            if not self._is_comfyui_anima_mode():
                return False, "추천 설정 적용은 COMFYUI ANIMA 모드에서만 지원됩니다."
            preset_name = self._unique_preset_name(store, "recommend_anima", mode)
            module_settings = self._comfyui_anima_recommended_module_settings()
            main_settings = self._comfyui_anima_recommended_main_settings()
        elif mode == "WEBUI":
            preset_name = self._unique_preset_name(store, "recommend", mode)
            module_settings = self._webui_recommended_module_settings()
            main_settings = self._webui_recommended_main_settings()
        elif mode == "NAI":
            from core.nai_model_contract import resolve_nai_model_for_context

            # V5 냐 아니냐로만 가른다 - 키 문자열을 잘라 판정하지 않는다(`NAID4.5`
            # 처럼 접미사 없는 키가 있어 규칙이 한 줄로 안 떨어진다).
            wants_v5 = False
            if str(model_key or "").strip():
                try:
                    wants_v5 = bool(
                        resolve_nai_model_for_context(context, model_key).uses_opus_usage_limit)
                except Exception:
                    wants_v5 = False
            preset_name = self._unique_preset_name(store, "recommend", mode)
            module_settings = store.collect_settings(mode)
            module_settings.update(
                self._nai_v5_recommended_module_settings() if wants_v5
                else self._nai_recommended_module_settings())
            main_settings = (
                self._nai_v5_recommended_main_settings() if wants_v5
                else self._nai_recommended_main_settings())
        else:
            return False, "추천 설정 적용은 현재 NAI, WEBUI 또는 COMFYUI ANIMA 모드에서만 지원됩니다."

        if save_current:
            current = store.state(mode).get("current_preset")
            if current and current not in {"", "(프리셋 없음)", "*randomized"}:
                store.save_current_preset(mode, main_settings=self._capture_main_settings())

        preset_data = {
            "api_mode": mode,
            "module_settings": module_settings,
            "main_settings": main_settings,
        }
        store.write_preset_data(preset_name, mode, preset_data)
        store.refresh(mode)
        if not store.set_preset(preset_name, mode):
            return False, f"프리셋을 적용할 수 없습니다: {preset_name}"
        self._apply_main_settings(main_settings)
        # ⚠️ **프리셋을 적용한 뒤**다. 프리셋 적용이 세션 플래그를 안 건드리므로
        #    순서는 사실 상관없지만, 나중에 그 계약이 바뀌어도 영점이 이기게 둔다.
        if str(flavor or "").strip() == "artist_bench":
            self._zero_session_resolution_flags()
        return True, preset_name

    def _preset_mode(self) -> str:
        """프리셋 색인(PE 모드) - api_mode 그대로이되 관리형 ANIMA 는 "ANIMA"(prompt_engineering_mode_of)."""
        from core.prompt_engineering_settings import prompt_engineering_mode_of

        return prompt_engineering_mode_of(self.context)

    def _create_anima_mode_default(self, store: Any) -> tuple[bool, str]:
        """ANIMA 색인이 비었다(첫 진입) - 'default' 를 ANIMA 모드 기본값으로 만들어 적용한다(사용자 지정 09-30).

        이미 'default' 파일이 있으면 두지 않는다(사용자가 고친 것일 수 있다). 적용하면 마지막 프리셋이 'default' 로
        남아 다음 진입부터는 여기 오지 않는다.
        """
        mode = "ANIMA"
        if "default" in store.list_preset_names(mode):
            return False, ""
        main_settings = self._anima_mode_main_settings()
        store.write_preset_data("default", mode, {
            "api_mode": mode,
            "module_settings": self._anima_mode_default_module_settings(),
            "main_settings": main_settings,
        })
        store.refresh(mode)
        if not store.set_preset("default", mode):
            return False, "프리셋을 적용할 수 없습니다: default"
        self._apply_main_settings(main_settings)
        return True, "default"

    def _is_comfyui_anima_mode(self) -> bool:
        context = self.context
        if context.get_api_mode() != "COMFYUI":
            return False
        from core.anima_engine.integration import managed_anima
        if managed_anima(context):
            return True
        sampling_mode = str(context.remote_params.get("sampling_mode") or "").strip().lower()
        comfyui_sampling_mode = str(context.remote_params.get("comfyui_sampling_mode") or "").strip().lower()
        workflow_type = str(
            context.remote_params.get("workflow_type")
            or context.remote_params.get("comfyui_workflow_type")
            or ""
        ).strip().lower()
        if sampling_mode:
            return sampling_mode == "anima"
        if comfyui_sampling_mode:
            return comfyui_sampling_mode == "anima"
        if workflow_type:
            return workflow_type == "unet"
        # Nothing configured yet: ANIMA is the mainstream COMFYUI model, so an
        # unconfigured COMFYUI session defaults to ANIMA — the recommended preset
        # and preprocessing apply on first entry instead of leaving the user
        # empty-handed. A loaded custom workflow sets ``workflow_type`` (handled
        # above) and an explicit eps/v_prediction choice sets ``sampling_mode``
        # (handled above), so both are still respected over this default.
        return True

    @staticmethod
    def _unique_preset_name(store: Any, base_name: str, mode: str) -> str:
        from core.prompt_engineering_settings import sanitize_preset_name

        base = sanitize_preset_name(base_name) or "preset"
        existing = set(store.list_preset_names(mode))
        candidate = base
        suffix = 1
        while candidate in existing:
            candidate = f"{base}_{suffix}"
            suffix += 1
        return candidate

    @staticmethod
    def _text_and_preset_stamp(value: Any) -> tuple[str, str]:
        """텍스트 편집 값에서 `(글, 어느 프리셋을 보고 친 것인가)` 를 뽑는다.

        옛 클라이언트는 문자열만 보낸다 - 그때는 표식이 없으니 그대로 받는다.
        새 클라이언트는 `{"text": ..., "preset": ...}` 로 보낸다.
        """
        if isinstance(value, dict):
            return str(value.get("text") or ""), str(value.get("preset") or "").strip()
        return str(value or ""), ""

    def _capture_main_settings(self) -> dict[str, Any]:
        """Snapshot the active mode's generation params (+ prompt/negative) for
        persisting with a preset. Internal (``_*``) and process-runtime keys are
        excluded; runtime-state keys are stripped later on apply/save."""
        from core.headless_remote_state_service import RUNTIME_REMOTE_PARAM_KEYS

        context = self.context
        captured: dict[str, Any] = {
            "prompt": str(context.prompt_text or ""),
            "negative": str(context.negative_prompt_text or ""),
        }
        for key, value in dict(context.remote_params or {}).items():
            if key.startswith("_") or key in RUNTIME_REMOTE_PARAM_KEYS:
                continue
            captured[key] = value
        if self._preset_mode() == "COMFYUI":
            # 비어 있어도 담는다 - 안 담으면 LoRA 없는 프리셋으로 바꿔도 앞 프리셋의 LoRA 가 남는다.
            captured.setdefault("comfyui_loras", [])
        else:
            captured.pop("comfyui_loras", None)      # 관리형 ANIMA 의 프리셋 - 외부 ComfyUI 의 목록은 남의 것이다
        return captured

    def sync_param_into_current_preset(self, key: str) -> str:
        """방금 바꾼 생성 파라미터를 **선택된 프리셋에 즉시 반영**한다.

        사용자 지정(2026-08-21): "원래 수정할 때마다 바로 반영되어야 합니다."
        프리셋을 열어 둔 채 모델을 바꾸면 그 프리셋이 곧 새 모델의 프리셋이 된다.

        ⚠️ **스냅샷이 아니라 병합이다.** `_capture_main_settings()` 를 그대로 쓰면
        지금 프롬프트 상자에 있는 글까지 같이 저장된다 - 프리셋을 고르고 Random 을
        몇 번 돌린 뒤 steps 를 만지면, 그 프리셋의 프롬프트가 마지막 랜덤 결과로
        덮어써진다. 바꾼 키 하나만 얹어 나머지(프롬프트 포함)는 건드리지 않는다.
        프롬프트까지 통째로 넣고 싶으면 명시적 저장을 쓴다.

        ⚠️ 디스크 쓰기지 네트워크가 아니다. 예전 프리셋 사고(밀린 쓰기가 앞 프리셋
        값을 덮어씀)는 이 경로에 **구독 조회를 await** 해서 생긴 것이지 저장 자체가
        원인이 아니었다(사용자 확인). 그 조회는 이미 비차단으로 바뀌었다.

        반환: 반영한 프리셋 이름. 반영할 게 없으면 빈 문자열.
        """
        key = str(key or "").strip()
        if not key or key.startswith("_"):
            return ""
        from core.headless_remote_state_service import RUNTIME_REMOTE_PARAM_KEYS
        from core.prompt_engineering_settings import (
            PRESET_RUNTIME_STATE_KEYS,
            get_prompt_engineering_store,
            is_snapshot_preset_name,
        )

        # 세션 전역으로 두는 값은 프리셋에 싣지 않는다. ⚠️ 목록이 **둘**이다 -
        # 저장 시 `normalize_preset_main_settings` 가 `PRESET_RUNTIME_STATE_KEYS`
        # (랜덤 해상도 등)를 어차피 벗겨 내므로, 그 키로 여기까지 오면 파일은 안
        # 바뀌는데 "반영했다" 고 답하고 쓸데없이 쓰기까지 한다.
        if key in RUNTIME_REMOTE_PARAM_KEYS:
            return ""
        try:
            context = self.context
            store = get_prompt_engineering_store(context)
            mode_key = self._preset_mode()
            state = store.state(mode_key)
            name = str(state.get("current_preset") or "")
            if key in PRESET_RUNTIME_STATE_KEYS and not is_snapshot_preset_name(name):
                return ""
            # Custom Payload 는 Snapshot 에도 싣지 않는다(적용 때 벗겨지는 죽은 사본 · 리뷰 11-21).
            if key.startswith("webui_custom_payload"):
                return ""
            if is_snapshot_preset_name(name) and key.startswith("web_session_"):
                return ""
            # 고른 프리셋이 없거나 '랜덤' 자리면 반영할 대상이 없다.
            if name in {"", "(프리셋 없음)", "*randomized"}:
                return ""
            if key not in dict(context.remote_params or {}):
                return ""

            data = store.read_preset_data(name, mode_key)
            if not data:
                return ""
            main_settings = data.get("main_settings")
            main_settings = dict(main_settings) if isinstance(main_settings, dict) else {}
            new_value = dict(context.remote_params)[key]
            if main_settings.get(key) == new_value:
                return ""                       # 값이 그대로면 쓰지 않는다
            main_settings[key] = new_value
            # ⚠️ **module_settings 는 건드리지 않는다.** 파라미터 하나를 반영하러 온
            #    길이 프리셋의 Prefix/Postfix 까지 살아 있는 값으로 갈아치우면, 스왑
            #    직후 늦게 도착한 앞 프리셋의 편집이 이 프리셋 파일에 영구히 박힌다.
            ok, _message = store.save_current_preset(
                mode_key, main_settings=main_settings, write_module_settings=False)
            return name if ok else ""
        except Exception as exc:  # noqa: BLE001 - 프리셋 반영 실패가 파라미터 변경을 막으면 안 된다
            print(f"[warn] preset param sync failed for {key}: {exc}", flush=True)
            return ""

    def sync_negative_into_current_preset(self) -> str:
        """네거티브 프롬프트를 **선택된 프리셋에 즉시 반영**한다.

        ⚠️ 사용자 지적(2026-08-21): "네거티브 프롬프트가 프리셋 이동 과정에서 자꾸
        유실되는 것 같습니다". `set_prompt` 커맨드가 컨텍스트에만 쓰고 프리셋은 안
        건드려서, 편집분이 세션에만 남아 있다가 프리셋을 옮기는 순간 사라졌다
        (돌아와도 저장된 옛 값이 다시 실린다). 생성 파라미터는 즉시 반영되는데
        네거티브만 아니었다.

        ⚠️ **메인 프롬프트는 여기서 저장하지 않는다.** Random 이 매번 덮어쓰므로
        아무 `set_prompt` 에서나 반영하면 프리셋의 프롬프트가 마지막 랜덤 결과로 굳어
        버린다(`sync_param_into_current_preset` 주석의 사고와 같은 뿌리). 메인 프롬프트는
        `sync_prompt_into_current_preset` 이 **사용자가 직접 친 경로에서만**(2026-08-27)
        따로 맡는다.

        ⚠️ 호출은 **사용자가 직접 편집한 경로에서만** 한다(`origin="edit"`).
        서버가 밀어 준 값을 클라이언트가 되돌려 보내는 에코 경로가 여럿이라, 아무
        `set_prompt` 에서나 반영하면 파이프라인이 만든 네거티브가 프리셋에 굳는다.

        반환: 반영한 프리셋 이름. 반영할 게 없으면 빈 문자열.
        """
        from core.prompt_engineering_settings import get_prompt_engineering_store

        try:
            context = self.context
            store = get_prompt_engineering_store(context)
            mode_key = self._preset_mode()
            state = store.state(mode_key)
            name = str(state.get("current_preset") or "")
            if name in {"", "(프리셋 없음)", "*randomized"}:
                return ""

            data = store.read_preset_data(name, mode_key)
            if not data:
                return ""
            main_settings = data.get("main_settings")
            main_settings = dict(main_settings) if isinstance(main_settings, dict) else {}
            new_value = str(context.negative_prompt_text or "")
            # 저장 키는 `negative` 다(`_capture_main_settings` 와 같은 이름). 옛 파일에
            # `negative_prompt` 가 함께 있으면 그쪽도 맞춰 둔다 - 한쪽만 고치면
            # `_apply_main_settings` 가 어느 것을 나중에 읽느냐에 따라 값이 갈린다.
            if main_settings.get("negative") == new_value and (
                "negative_prompt" not in main_settings
                or main_settings.get("negative_prompt") == new_value
            ):
                return ""                       # 값이 그대로면 쓰지 않는다
            main_settings["negative"] = new_value
            if "negative_prompt" in main_settings:
                main_settings["negative_prompt"] = new_value
            # 네거티브만 반영한다 - module_settings 는 위 파라미터 동기화와 같은 이유로 둔다.
            ok, _message = store.save_current_preset(
                mode_key, main_settings=main_settings, write_module_settings=False)
            return name if ok else ""
        except Exception as exc:  # noqa: BLE001 - 반영 실패가 프롬프트 편집을 막으면 안 된다
            print(f"[warn] preset negative sync failed: {ascii(exc)}", flush=True)
            return ""

    def stale_prompt_edit(self, origin: str, stamp: str) -> bool:
        """이 메인 프롬프트 편집이 **앞 프리셋을 보고 친 것**인가.

        표식이 없으면(옛 클라이언트 · 사람이 친 게 아닌 에코) 판정하지 않는다 -
        기존 동작 유지. 참이면 부르는 쪽이 그 프롬프트를 통째로 무시해야 한다.
        """
        if str(origin or "") != "edit":
            return False
        stamp_text = str(stamp or "")
        if not stamp_text:
            return False
        try:
            from core.prompt_engineering_settings import get_prompt_engineering_store

            context = self.context
            store = get_prompt_engineering_store(context)
            name = str(store.state(self._preset_mode()).get("current_preset") or "")
        except Exception:   # noqa: BLE001 - 판정 실패가 편집을 막으면 안 된다
            return False
        if not name or name == stamp_text:
            return False
        # 콘솔이 cp949 다 - 프리셋 이름은 한글/이모지일 수 있으므로 ascii() 로 이스케이프.
        print(
            "[info] dropped stale prompt edit:"
            f" typed for {ascii(stamp_text)}, current is {ascii(name)}",
            flush=True,
        )
        return True

    def sync_prompt_into_current_preset(self, stamp: str = "") -> str:
        """메인 프롬프트를 **선택된 프리셋에 즉시 반영**한다.

        ⚠️ 사용자 지적(2026-08-27): "프리셋 A -> B -> 다시 A 로 오면 의문의 메인
        프롬프트가 나타난다". 실측 재현: A 에서 `1girl, artist:h.yasai, ...` 로
        작업하다 B 를 거쳐 A 로 돌아오면 A 파일에 옛날에 저장된 전혀 다른 프롬프트가
        실린다. 프리셋 전환은 프롬프트를 **덮어쓰기만** 하고 나가는 프리셋에는
        아무것도 저장하지 않아, 그 사이의 작업이 통째로 사라진 것이다.
        파라미터와 네거티브는 이미 즉시 반영되는데(`sync_param_into_current_preset`
        / `sync_negative_into_current_preset`) 메인 프롬프트만 빠져 있었다.

        ⚠️ 호출은 **사용자가 직접 편집한 경로에서만** 한다(`prompt_origin="edit"`).
        Random 은 `context.prompt_text` 를 서버에서 직접 덮어쓰고(예:
        `headless_random_prompt_service.py`) 그 값은 `prompt_sync` 로 내려갈 뿐
        `set_prompt` 로 되돌아오지 않는다. 이 빗장이 없으면 프리셋의 프롬프트가
        마지막 랜덤 결과로 굳는다 - 위 두 함수가 같은 이유로 같은 빗장을 쓴다.

        빈 문자열도 그대로 저장한다. 사용자가 칸을 비운 것 역시 편집이고,
        네거티브도 같게 다룬다.

        `stamp` = **어느 프리셋을 보고 친 글인가**(클라이언트가 알려 준다).
        화면은 프리셋을 바꾼 뒤에도 잠깐 앞 프리셋의 글을 들고 있고(디바운스 500ms ·
        창이 둘일 때의 에코), 그 글이 스왑 뒤에 도착하면 **새 프리셋에 박힌다**.
        Prefix/Postfix 는 이미 같은 표식으로 막혀 있다(`_text_and_preset_stamp`).
        표식이 없으면(옛 클라이언트) 검사하지 않는다 - 기존 동작 유지.

        반환: 반영한 프리셋 이름. 반영할 게 없으면 빈 문자열.
        """
        from core.prompt_engineering_settings import get_prompt_engineering_store

        try:
            context = self.context
            store = get_prompt_engineering_store(context)
            mode_key = self._preset_mode()
            state = store.state(mode_key)
            name = str(state.get("current_preset") or "")
            if name in {"", "(프리셋 없음)", "*randomized"}:
                return ""
            if str(stamp or "") and str(stamp) != name:
                return ""      # 판정과 로그는 `stale_prompt_edit` 가 이미 했다

            data = store.read_preset_data(name, mode_key)
            if not data:
                return ""
            main_settings = data.get("main_settings")
            main_settings = dict(main_settings) if isinstance(main_settings, dict) else {}
            new_value = str(context.prompt_text or "")
            if main_settings.get("prompt") == new_value:
                return ""                       # 값이 그대로면 쓰지 않는다
            main_settings["prompt"] = new_value
            # 프롬프트만 반영한다 - module_settings 는 위 두 동기화와 같은 이유로 둔다
            # (스왑 직후 늦게 도착한 앞 프리셋의 Prefix 가 이 파일에 박히는 사고).
            ok, _message = store.save_current_preset(
                mode_key, main_settings=main_settings, write_module_settings=False)
            return name if ok else ""
        except Exception as exc:  # noqa: BLE001 - 반영 실패가 프롬프트 편집을 막으면 안 된다
            print(f"[warn] preset prompt sync failed: {ascii(exc)}", flush=True)
            return ""

    @staticmethod
    def _randomized_picked(state: dict[str, Any]) -> str:
        """지금 고른 랜덤 프리셋이 이번에 뽑은 프리셋의 이름. 굴린 적이 없거나 풀이 비었으면 빈 글."""
        picked = state.get("randomized_picked")
        if not isinstance(picked, dict) or picked.get("slot") != state.get("current_preset"):
            return ""
        return str(picked.get("preset") or "")

    def _roll_randomized_preset(self) -> None:
        """지금 고른 랜덤 칸의 풀에서 한 번 뽑아 Prefix · Postfix 에 놓는다 - Random 이 하는 것과 같은 굴림이다
        (풀이 비었으면 아무 일도 없다). 굴림은 장식이라, 실패가 프리셋 전환을 막지 않는다."""
        try:
            from core.prompt_engineering_runtime import PromptEngineeringRandomizedSubscriber

            PromptEngineeringRandomizedSubscriber(self.context).handle()
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] randomized preset roll failed: {ascii(exc)}", flush=True)

    def _apply_preset_main_settings_response(self, store: Any, preset_name: str):
        """On a preset swap, restore the preset's generation params + prompt and
        surface params/prompt_sync so the client UI updates."""
        context = self.context
        try:
            # Read the preset from the ACTIVE mode's directory. Omitting the mode
            # makes read_preset_data default to "NAI", so in COMFYUI/WEBUI this
            # read the wrong (NAI) preset — applying NAI main_settings (sampler/
            # scheduler/steps/cfg + negative) on top of a COMFYUI/WEBUI session
            # (reset to NAI values when a same-named NAI preset existed) or
            # returning {} for COMFYUI/WEBUI-only names (no params/negative applied
            # at all). set_preset() above already reads module_settings with the
            # active mode, so this must match it.
            preset_data = store.read_preset_data(preset_name, self._preset_mode())
        except Exception:
            preset_data = None
        main_settings = preset_data.get("main_settings") if isinstance(preset_data, dict) else None
        if not isinstance(main_settings, dict) or not main_settings:
            from core.event_map.draft import active
            if active(context):
                context.event_map_draft.rebuild()
            return self.state()
        from core.prompt_engineering_settings import is_snapshot_preset_name

        snapshot = is_snapshot_preset_name(preset_name)
        if snapshot:
            self.apply_snapshot_main_settings(main_settings)
            context.save_remote_ui_state()
            context.publish("remote_params_changed", context.generation_param_schema_payload())
        else:
            self._apply_main_settings(main_settings)
        return [
            self.state(),
            context.generation_param_schema_payload(),
            {
                "type": "prompt_sync",
                "prompt": context.prompt_text,
                "negative": context.negative_prompt_text,
                "negative_prompt": context.negative_prompt_text,
                **({"force": True} if snapshot else {}),
            },
        ]

    def apply_snapshot_main_settings(self, main_settings):
        from core.headless_random_prompt_service import pipeline_swap_lock
        with pipeline_swap_lock(self.context):
            return self._draft_locked_apply_snapshot_main_settings(main_settings)

    def _draft_locked_apply_snapshot_main_settings(self, main_settings: dict[str, Any]) -> list[dict[str, str]]:
        """Apply each Snapshot parameter independently, keeping session A4 keys."""
        from core.snapshot_store import main_setting_section, snapshot_defaults
        from core.headless_remote_state_service import (
            REMOTE_BOOLEAN_PARAMS, REMOTE_INT_PARAMS, REMOTE_FLOAT_PARAMS,
            REMOTE_OPTION_DEFAULTS, RUNTIME_REMOTE_PARAM_KEYS,
        )

        context = self.context
        extra_keys = snapshot_defaults()["extra_main_keys"]
        # 아직 세션에 등장하지 않은 선언된 키도 유효하다. 현재 값 유무로 복원을 막지 않는다.
        known = (set(context.remote_params or {}) | REMOTE_BOOLEAN_PARAMS | REMOTE_INT_PARAMS
                 | REMOTE_FLOAT_PARAMS | set(REMOTE_OPTION_DEFAULTS) | RUNTIME_REMOTE_PARAM_KEYS
                 | {"prompt", "negative", "negative_prompt", *extra_keys}
                 # 해상도 프리셋의 **이름**. 켜짐 여부(`nai_resolution_preset_enabled`)만 선언돼 있어, 한 번도 고른 적
                 # 없는 세션에서는 '모르는 파라미터' 로 건너뛰고 오류를 띄웠다(실측 2026-10-05 - 빈 사용자 폴더에서
                 # 기본 스냅샷을 불러오면 매번 "되돌리지 못한 항목 1개"). 담을 때는 늘 함께 담긴다.
                 | {"nai_resolution_preset", "comfyui_loras"})
        from core.event_map.draft import active
        draft_saved = None
        skipped = []
        for key, value in main_settings.items():
            try:
                if not isinstance(key, str) or key.startswith(("_", "web_session_")):
                    raise ValueError("Internal/session parameter is not restorable")
                if key not in known:
                    raise ValueError("Unknown generation parameter")
                if key == "model" and nai_model_badge(value, context)["family"] not in {"v4.5", "v5"}:
                    raise ValueError("Unsupported Snapshot model")
                if key == "prompt" and active(context):
                    draft_saved = str(value or "")
                elif key in extra_keys:
                    context.set_param(key, value)
                else:
                    self._apply_main_settings({key: value}, persist=False)
            except Exception as exc:
                skipped.append({"section": main_setting_section(key), "key": key, "reason": str(exc)})
        if active(context):
            context.event_map_draft.rebuild(saved=draft_saved)
        return skipped

    def _apply_main_settings(self, main_settings: dict[str, Any], *, persist: bool = True) -> None:
        from core.headless_random_prompt_service import pipeline_swap_lock
        with pipeline_swap_lock(self.context):
            from core.prompt_engineering_settings import normalize_preset_main_settings

            context = self.context
            prompt_dirty = False
            draft_saved = None
            # 프리셋이 ComfyUI 워크플로를 바꾸면 지금 것을 그 모드(Custom · Bypass) 칸에 먼저 넣는다 -
            # 안 그러면 기본 · 다른 모드로 갔다 돌아올 때 되살릴 것이 없다(core/comfyui_workflow_slots.py).
            from core import comfyui_workflow_slots
            if comfyui_workflow_slots.touches_active(main_settings):
                try:
                    comfyui_workflow_slots.remember(context, strict=True)
                except comfyui_workflow_slots.SlotSaveError as exc:
                    # 칸에 못 넣은 채 바꾸면 지금 워크플로가 어디에도 안 남는다(Codex 재리뷰) - 워크플로만 그대로 두고
                    # 프리셋의 나머지는 적용한다.
                    print(f"[warn] preset kept the current ComfyUI workflow: {exc}", flush=True)
                    main_settings = {
                        key: value for key, value in dict(main_settings).items()
                        if key not in comfyui_workflow_slots.ACTIVE_KEYS
                    }
            # Strip per-preset runtime-state keys (random_resolution/auto_fit_resolution)
            # so preset application never clobbers those session flags (future01 parity).
            for key, value in normalize_preset_main_settings(dict(main_settings or {})).items():
                if key == "comfyui_loras" and self._preset_mode() != "COMFYUI":
                    continue
                if key == "prompt":
                    from core.event_map.draft import active
                    if active(context):
                        draft_saved = str(value or "")
                        if not persist:  # Snapshot applies individual fields before its final rebuild.
                            context.event_map_draft.state["saved_prompt"] = draft_saved
                    else:
                        context.prompt_text = str(value or "")
                    prompt_dirty = True
                elif key in {"negative", "negative_prompt"}:
                    context.negative_prompt_text = str(value or "")
                    prompt_dirty = True
                elif key == "webui_hiresfix_assist":
                    enabled = context._coerce_bool(value)
                    state = context._normalized_webui_hiresfix_assist_state(
                        context.webui_hiresfix_assist_state
                    )
                    state["enabled"] = enabled
                    state["webui_hiresfix_assist"] = enabled
                    context.webui_hiresfix_assist_state = state
                    context.set_param(str(key), enabled)
                elif key == "webui_hiresfix_assist_target":
                    target = 768 if str(value).strip() == "768" else 512
                    state = context._normalized_webui_hiresfix_assist_state(
                        context.webui_hiresfix_assist_state
                    )
                    state["target"] = target
                    state["webui_hiresfix_assist_target"] = target
                    context.webui_hiresfix_assist_state = state
                    context.set_param(str(key), target)
                else:
                    context.set_param(str(key), value)
            # 예전에 Bypass 에서 저장한 프리셋은 워크플로 없이 'bypass' 글자만 들고 있을 수 있다.
            comfyui_workflow_slots.drop_stale_bypass_kind(context.remote_params)
            from core.event_map.draft import active
            if persist and active(context):
                context.event_map_draft.rebuild(saved=draft_saved)
            if persist and (main_settings or prompt_dirty):
                context.save_remote_ui_state()
                context.publish("remote_params_changed", context.generation_param_schema_payload())

    def restore_main_prompt_from_preset(self):
        from core.headless_random_prompt_service import pipeline_swap_lock
        with pipeline_swap_lock(self.context):
            return self._draft_locked_restore_main_prompt_from_preset()

    def _draft_locked_restore_main_prompt_from_preset(self) -> bool:
        """Bug 2b — lazy empty-prompt restore. When the active mode's main prompt
        box is empty, pull the matched (last-used, else resolved current) preset's
        ``main_settings.prompt`` into it and persist that into the mode's prompt
        plane. Returns True iff a non-empty prompt was restored.

        No-op (returns False) when the box already has content, no preset matches,
        or the preset's stored prompt is empty — the caller then falls back to a
        single Random. Only the main prompt is restored; the negative prompt has
        its own plane and is intentionally left untouched (the user's request was
        specifically about the *main* prompt)."""
        from core.prompt_engineering_settings import get_prompt_engineering_store

        context = self.context
        from core.event_map.draft import saved_prompt
        if saved_prompt(context).strip():
            return False
        store = get_prompt_engineering_store(context)
        mode = self._preset_mode()
        # Resolve to the *validated* current preset, not the raw last-used name:
        # store.state() already resolves a stale/nonexistent last-used preset down
        # to "default", so this also covers the "matched (last-used) preset" the
        # request means without us re-implementing that fallback (Codex finding).
        try:
            preset_name = str(store.state(mode).get("current_preset") or "")
        except Exception:
            preset_name = ""
        if not preset_name or preset_name in {"*randomized", "(프리셋 없음)"}:
            return False
        try:
            preset_data = store.read_preset_data(preset_name, mode)
        except Exception:
            preset_data = None
        main_settings = preset_data.get("main_settings") if isinstance(preset_data, dict) else None
        prompt = (
            str((main_settings or {}).get("prompt") or "").strip()
            if isinstance(main_settings, dict)
            else ""
        )
        if not prompt:
            return False
        from core.event_map.draft import active
        if active(context):
            context.event_map_draft.state["saved_prompt"] = prompt
        else:
            context.prompt_text = prompt
        context.save_remote_ui_state()
        return True

    def _webui_remote_options(self, option_key: str) -> list[str]:
        context = self.context
        option_cache = getattr(context, "remote_option_cache", {}) or {}
        cached_options = option_cache.get("WEBUI", {}) if isinstance(option_cache, dict) else {}
        values = cached_options.get(option_key) if isinstance(cached_options, dict) else None
        if isinstance(values, list):
            return [str(value) for value in values if str(value or "").strip()]
        return []

    @staticmethod
    def _option_key(value: str) -> str:
        return "".join(ch for ch in str(value or "").lower() if ch.isalnum())

    def _preferred_webui_option(self, option_key: str, preferred: list[str], fallback: str) -> str:
        options = self._webui_remote_options(option_key)
        if not options:
            return fallback
        option_by_key = {self._option_key(option): option for option in options}
        for candidate in preferred:
            matched = option_by_key.get(self._option_key(candidate))
            if matched:
                return matched
        return options[0]

    @staticmethod
    def _comfyui_anima_recommended_module_settings() -> dict[str, Any]:
        cls = HeadlessPromptEngineeringService
        return {
            "pre_prompt": "(@myowa), newest, year2024, (best quality), highres, absurdres",
            "post_prompt": ANIMA_RECOMMENDED_POST_PROMPT,
            # Parity with the NAI/WEBUI recommended presets. COMFYUI ANIMA used to
            # ship an empty auto-hide list and no preprocessing options, so its
            # recommended preset silently skipped closed-eyes sync, auto-hide, and
            # the remove_* normalization the other modes apply on first connect /
            # "추천 설정 적용". Reuse the shared auto-hide list and WEBUI's
            # preprocessing options (which include closed_eyes_sync).
            "auto_hide_prompt": cls._nai_recommended_module_settings()["auto_hide_prompt"],
            "preprocessing_options": dict(
                cls._webui_recommended_module_settings()["preprocessing_options"]
            ),
        }

    @staticmethod
    def _anima_mode_default_module_settings() -> dict[str, Any]:
        """ANIMA 모드 기본(사용자 지정 09-30) - Prefix · Postfix 만 ANIMA 모드 값, 나머지는 @myowa 추천 그대로."""
        settings = HeadlessPromptEngineeringService._comfyui_anima_recommended_module_settings()
        settings["pre_prompt"] = ANIMA_MODE_DEFAULT_PRE_PROMPT
        settings["post_prompt"] = ANIMA_MODE_DEFAULT_POST_PROMPT
        return settings

    @staticmethod
    def _anima_mode_main_settings() -> dict[str, Any]:
        """관리형 ANIMA 모드의 기본 · 추천(10-01) - 외부 ComfyUI ANIMA 추천과 같되 샘플러는 euler.

        처음(10-01) 까닭은 SPD 가속이 Euler 전용이라서였다 - 11-05 부터 SPD 를 쓰지 않는다(Spectrum 만,
        core/anima_engine/profile.py). 기본 Euler 는 그대로 둔다: 그동안 관리형은 Euler 로 돌았고 Spectrum 기준선도 Euler 다.
        사용자 결정(10-01): 기본은 Euler, 이미 er_sde 가 적힌 기존 프리셋은 그대로 둔다.
        """
        settings = HeadlessPromptEngineeringService._comfyui_anima_recommended_main_settings()
        settings["sampler"] = "euler"
        return settings

    @staticmethod
    def _comfyui_anima_recommended_main_settings() -> dict[str, Any]:
        return {
            "negative": ANIMA_RECOMMENDED_NEGATIVE,
            "sampling_mode": "anima",
            "comfyui_sampling_mode": "anima",
            "workflow_type": "unet",
            "sampler": "er_sde",
            "scheduler": "simple",
            "steps": ANIMA_RECOMMENDED_STEPS,
            "cfg_scale": ANIMA_RECOMMENDED_CFG,
            "rescale_cfg": 0.5,
            "anima_weight": "1",
        }

    @staticmethod
    def _webui_recommended_module_settings() -> dict[str, Any]:
        return {
            "pre_prompt": "newest, year 2024, (best quality), score_8, highres, absurdres",
            "post_prompt": ANIMA_RECOMMENDED_POST_PROMPT,
            "auto_hide_prompt": (
                "monochrome, doujin cover, bad source, __censor__, uncensored, female pubic hair, "
                "bad id, _logo, bad twitter id, comic, __background__, ~blurry background, "
                "~sky background, character doll, stuffed animal, stuffed toy, speech bubble, cyclops, "
                "pov, 3d, glasses, mole, text focus, thought bubble, watermark, web address, "
                "body writing, fake screenshot, facing away, |_|, __piercing__, tattoo, _tattoo, "
                "_text, sound effects, greyscale, multiple views, __pubic hair__, peeing, rabbit, "
                "__censor__, pregnant, __chess__, trading card, __(medium)__, __theme__, child on child, "
                "covered clitoris, _gag, sketch, poke_, __pokemon__, recording, viewfinder, multiple boys, "
                "__measuring__, multiple views, big belly, curvy, doll joints, looking at viewer, timestamp, "
                "battery indicator, tan, fake phone screenshot, stomach bulge, __beach__, __shower__, "
                "on table, huge penis, __bug__, giant insect, belly, eye mask, circle cut, dark nipples, "
                "signature, alternate race, alternate species, dark nipples, livestream, slap mark, x-ray, "
                "armpit hair, health bar, snapchat, facial mark, emoji, command spell, dark areolae, "
                "__piercing__, __bed__, __pillow__, __sheet__, body markings, obese, __long tongue__, "
                "toddlercon, __name__, handprint, __pasties__, mini person, __butt plug__, __eyepatch__, "
                "oppai loli, sex toy, loli, chibi, chibi inset, makeup, mascara, large breasts, "
                "runny makeup, third eye, anal hair, __halo__, __(style)__, __(cosplay)__, __freckles__, "
                "braces, gag, __joint__"
            ),
            "preprocessing_options": {
                "remove_author": True,
                "remove_work_title": True,
                "remove_character_name": True,
                "remove_character_features": False,
                "remove_clothes": False,
                "remove_clothing_event": False,
                "remove_color": False,
                "remove_location_and_background_color": False,
                "remove_expression": False,
                "remove_pose_action": False,
                "remove_meta_tags": True,
                "remove_object_tags": True,
                "remove_noise_tags": True,
                "closed_eyes_sync": True,
                "e621_auto_boost": False,
                "danbooru_auto_weight": False,
                "tag_implication_compression": True,
            },
        }

    def _webui_recommended_main_settings(self) -> dict[str, Any]:
        return {
            "sampler": self._preferred_webui_option(
                "options_sampler",
                ["ER SDE", "Euler a", "Euler A", "Euler Ancestral"],
                "Euler a",
            ),
            "scheduler": self._preferred_webui_option(
                "options_scheduler",
                ["Simple", "SGM Uniform"],
                "SGM Uniform",
            ),
            "resolution": "1024 x 1024",
            "steps": ANIMA_RECOMMENDED_STEPS,
            "cfg_scale": ANIMA_RECOMMENDED_CFG,
            "negative": ANIMA_RECOMMENDED_NEGATIVE,
            "seed": "-1",
            "seed_fixed": False,
            "enable_hr": False,
            "hr_scale": 2.0,
            "hr_upscaler": "Latent (nearest-exact)",
            "denoising_strength": 0.5,
            "hires_steps": 0,
            "hr_cfg": 7.0,
            "webui_hiresfix_assist": False,
            "webui_hiresfix_assist_target": 512,
            "anima_weight": "1",
            "random_prompt_weight": "1",
            "resolution_preset_enabled": False,
            "resolution_preset": "standard",
        }

    @staticmethod
    def _nai_recommended_module_settings() -> dict[str, Any]:
        return {
            "pre_prompt": (
                "1.2::artist:kim eb ::, 0.7::artist:torino aqua ::, 0.6::artist:mikozin ::, "
                "0.4::tianliang duohe fangdongye, ixy ::, 0.5::kedama milk ::, "
                "0.7::artist:quasarcake ::, 0.7::artist:channel (caststation) ::, "
                "0.6::artist:tab head ::, 0.5::artist:qiandaiyiyu ::, "
                "0.5::artist:mika pikazo ::, 0.3::artist:wanke ::, 0.4::artist:freng ::, "
                "0.25::artist:cutesexyrobutts ::"
            ),
            "post_prompt": (
                "year 2025, year 2024, 1.2::3d ::, 1.2::blender (medium) ::, detailed eyes, "
                "silky skin, detailed skin texture, masterpiece, best quality, very aesthetic, highres, "
                "best illustration, novel illustration, -1.2::simple illustration ::, "
                "-1::artist collaboration ::, -1::multiple views ::, -1::duplicate ::, -0.8::censored ::"
            ),
            "auto_hide_prompt": (
                "monochrome, doujin cover, bad source, __censor__, uncensored, female pubic hair, "
                "bad id, _logo, bad twitter id, comic, __background__, ~blurry background, "
                "~sky background, character doll, stuffed animal, stuffed toy, speech bubble, cyclops, "
                "pov, 3d, glasses, mole, text focus, thought bubble, watermark, web address, "
                "body writing, fake screenshot, facing away, |_|, __piercing__, tattoo, _tattoo, "
                "_text, sound effects, greyscale, multiple views, __pubic hair__, peeing, rabbit, "
                "__censor__, pregnant, __chess__, trading card, __(medium)__, __theme__, child on child, "
                "covered clitoris, _gag, sketch, poke_, __pokemon__, recording, viewfinder, multiple boys, "
                "__measuring__, multiple views, big belly, curvy, doll joints, looking at viewer, timestamp, "
                "battery indicator, tan, fake phone screenshot, stomach bulge, __beach__, __shower__, "
                "on table, huge penis, __bug__, giant insect, belly, eye mask, circle cut, dark nipples, "
                "signature, alternate race, alternate species, dark nipples, livestream, slap mark, x-ray, "
                "armpit hair, health bar, snapchat, facial mark, emoji, command spell, dark areolae, "
                "__piercing__, __bed__, __pillow__, __sheet__, body markings, obese, __long tongue__, "
                "toddlercon, __name__, handprint, __pasties__, mini person, __butt plug__, __eyepatch__, "
                "oppai loli, sex toy, loli, chibi, chibi inset, makeup, mascara, large breasts, "
                "runny makeup, third eye, anal hair, __halo__, __(style)__, __(cosplay)__, __freckles__, "
                "braces, gag, __joint__"
            ),
            "preprocessing_options": {
                "remove_author": True,
                "remove_work_title": True,
                "remove_character_name": True,
                "remove_character_features": False,
                "remove_clothes": False,
                "remove_clothing_event": False,
                "remove_color": False,
                "remove_location_and_background_color": False,
                "remove_expression": False,
                "remove_pose_action": False,
                "remove_meta_tags": True,
                "remove_object_tags": True,
                "remove_noise_tags": True,
                "e621_auto_boost": False,
                "danbooru_auto_weight": False,
                "tag_implication_compression": True,
            },
        }

    @staticmethod
    def _nai_v5_recommended_module_settings() -> dict[str, Any]:
        """NAI Diffusion V5 용 추천 프롬프트 묶음(사용자 프리셋 `rec_파생` 기준).

        사용자 지시 2026-11-30: "NAID5F의 추천 프롬프트 설정을 사용자 세션의 rec_파생 으로 업데이트".
        (그 전 = 2026-08-31 `recommend_6`.) V4.5 추천과 **작가 구성부터 다르다** - V5 는 같은
        프롬프트에 다르게 반응해서, 4.5 것을 그대로 쓰면 추천이라 부를 수 없다.

        ⚠️ 이 블록은 프리셋 파일에서 **생성**했다. 다시 동기화할 때도 손으로
        옮기지 말 것 - 프롬프트가 길어 반드시 틀린다.

        ⚠️ 단, `preprocessing_options.category_annotation` 만 **일부러 rec_파생
        과 다르다**(프리셋은 False, 여기는 True - 사용자 지시 2026-08-31). 재생성하면 이 한
        줄은 다시 손으로 켜야 한다.
        """
        return {
            "pre_prompt": (
                "0.78::artist:utatanecocoa, moromoro 0p0 ::,0.74::artist:longcloud, "
                "tianliang duohe fangdongye ::, 0.888::artist:nasuuni, futapi ::, 0.65::epi zero, "
                "artist:e-note ::, 0.5::artist:sushispin ::, -1::artist collaboration ::"
            ),
            "post_prompt": (
                "detailed skin texture, 0.45::film grain, chiaroscuro, emotional ::, 0.35::pale color, "
                "crosshatching, front lighting, ::, 0.8::perspective, low-angle view ::, "
                "0.21::graphite (medium) ::, 0.15::light particles ::, 0.33::oekaki, cel shading, "
                "hatching (texture), thin jaggy lines ::, 0.34::hong (white spider), kanzarin ::, "
                "0.45::dino (dinoartforame) ::, 0.51::depth of field, location, foreshortening ::, "
                "best quality, very aesthetic, amazing quality, incredibly absurdres, year 2024, "
                "highly aesthetic Pixiv style illustration, clean composition, very thin lineart, "
                "high contrast, beautiful background, high-quality digital art, "
                "-0.25::low complexity ::"
            ),
            "auto_hide_prompt": (
                "monochrome, doujin cover, bad source, __censor__, uncensored, female pubic hair, "
                "bad id, _logo, bad twitter id, comic, __background__, ~blurry background, "
                "~sky background, character doll, stuffed animal, stuffed toy, speech bubble, cyclops, "
                "pov, 3d, glasses, mole, text focus, thought bubble, watermark, web address, "
                "body writing, fake screenshot, facing away, |_|, __piercing__, tattoo, _tattoo, "
                "_text, sound effects, greyscale, multiple views, __pubic hair__, peeing, rabbit, "
                "__censor__, pregnant, __chess__, trading card, __(medium)__, __theme__, "
                "child on child, covered clitoris, _gag, sketch, poke_, __pokemon__, recording, "
                "viewfinder, multiple boys, __measuring__, multiple views, big belly, curvy, "
                "doll joints, dark-skinned male, looking at viewer, timestamp, battery indicator, tan, "
                "fake phone screenshot, stomach bulge, __beach__, __shower__, on table, huge penis, "
                "__bug__, giant insect, belly, eye mask, circle cut, dark nipples, signature, "
                "alternate race, alternate species, dark nipples, livestream, slap mark, x-ray, "
                "armpit hair, health bar, snapchat, facial mark, emoji, command spell, dark areolae, "
                "__piercing__, __bed__, __pillow__, __sheet__, body markings, obese, __long tongue__, "
                "toddlercon, __name__, handprint, __pasties__, mini person, __butt plug__, "
                "__eyepatch__, oppai loli, sex toy, loli, chibi, chibi inset, makeup, mascara, "
                "large breasts, runny makeup, third eye, anal hair, __halo__, __(style)__, "
                "__(cosplay)__"
            ),
            "preprocessing_options": {
                "remove_author": True,
                "remove_work_title": True,
                "remove_character_name": True,
                "remove_character_features": True,
                "remove_clothes": False,
                "remove_clothing_event": False,
                "remove_color": True,
                "remove_location_and_background_color": False,
                "remove_expression": False,
                "remove_pose_action": False,
                "remove_meta_tags": True,
                "remove_object_tags": True,
                "remove_noise_tags": False,
                "closed_eyes_sync": True,
                "e621_auto_boost": False,
                "danbooru_auto_weight": False,
                "tag_implication_compression": False,
                # ⚠️ **rec_파생 과 일부러 다르다**(그쪽은 False). 사용자 지시
                # 2026-08-31: "category_annotation(True) 좋아보이네요. 그거 켜주세요".
                # 재동기화할 때 **이 줄이 조용히 False 로 되돌아가지 않게** 할 것 -
                # 생성 스크립트는 프리셋 값을 그대로 쓴다.
                "category_annotation": True,
            },
            # rec_파생 이 함께 담고 있는 보조 설정. **프리셋 파일을 그것과
            # 같게 만들기 위해** 넣는다.
            #
            # ⚠️ 이것들은 **저장만 되고 안 먹는다**(Codex CONCERN · 2026-08-31).
            #    e621/Danbooru/Ollama 부스트는 프리셋이 아니라 **전역 파일**
            #    (`e621_boost_user.json` 등)에서 읽는다 - 프리셋 적용은 그 파일을 쓰지
            #    않는다. 사용자의 rec_파생 도 똑같이 저장만 된다 - 그래서 '동기화' 라는
            #    목적에는 맞다. 실제로 먹게 하려면 전역 파일까지 써야 하는데,
            #    그것은 사용자가 손수 맞춰 둔 값을 추천이 덮는다는 뜻이라 별건이다.
            "e621_settings": {
                "weight": 1.05,
                "hidden_tags": [],
                "mode": "confused",
            },
            "danbooru_weight_settings": {
                "magnitude": 3,
                "rating_blend": 0.3,
                "override_on": False,
                "override_scale": 0.42,
                "override_min": 0.65,
                "override_max": 1.47,
                "rating_override_on": True,
                "rating_override": "s",
                "invert_weight": False,
            },
            "ollama_boost_settings": {
                "nl_weight": 1.5,
                "effort": "rich",
                "include_prefix": False,
                "include_postfix": False,
                "include_e621": False,
                "allow_scent_style": True,
                "allow_material_style": True,
                "allow_light_style": False,
                "emphasize_framing": False,
            },
        }
    @staticmethod
    def _nai_v5_recommended_main_settings() -> dict[str, Any]:
        """V5 추천 생성 파라미터(사용자 프리셋 `rec_파생` 기준 · 2026-11-30 · 그 전 = `recommend_6`).

        이 블록은 그 프리셋 파일에서 **생성**했다 - 긴 프롬프트를 손으로 옮기면 반드시 틀린다.

        ⚠️ `prompt` · `web_session_bind_host` 는 **싣지 않는다** - 프리셋에 그때 세션의 프롬프트(랜덤 프롬프트 결과)와
           서버 주소가 같이 저장돼 있을 뿐 추천이 아니다(V5 추천 · 영점 모두 prompt 를 안 담는다).
        ⚠️ `random_resolution` / `auto_fit_resolution` 은 **프리셋에 저장되지 않는
        세션 전역 키**라(`PRESET_RUNTIME_STATE_KEYS`) rec_파생 에도 없다.
        그래서 동기화 대상이 아니고 예전 값을 그대로 둔다.
        """
        return {
            "model": "NAID5F",
            "sampler": "k_euler_ancestral",
            "scheduler": "karras",
            # ⚠️ 프리셋의 resolution · width · height 는 따르지 않는다 - Rnd Res 가 고른 해상도가 현재 프리셋에
            #    자동 저장된다(11-30 재동기화 때 832 x 1216). V5 표준 960 x 1088 고정.
            "resolution": "960 x 1088",
            "width": 960,
            "height": 1088,
            "steps": 23,
            "cfg_scale": 7.0,
            "cfg_rescale": 0.0,
            "negative": (
                "lowres, bad quality, normal quality, very displeasing, abstract, blurry, mutated, "
                "monochrome, bleed through, gif artifacts, jpeg artifacts, scan artifacts, bad hands, "
                "artistic error, bad anatomy, extra digits, glitch, chromatic aberration abuse, "
                "distortion, haze, anaglyph, faded, 1.5::moire ::, 0.55::anime coloring ::, "
                "muted color, flipnote studio (medium), ink (medium), cubism, saturated, outline, "
                "retro artstyle, partially colored, flat color, blending, ukiyo-e, sumi-e, minimalism, "
                "ai-generated, 1980s (style), bkub (style), yasuhiko yoshikazu (style), "
                "blender (medium), 1.15::multiple views ::, ring light reflection, 0.65::sepia, "
                "chiaroscuro, wide shot ::, 0.75::skinny ::"
            ),
            "seed": "3533931499",
            "seed_fixed": False,
            "prompt_fixed": False,
            "wildcard_standalone": False,
            "SMEA": False,
            "DYN": False,
            "VAR+": False,
            "DECRISP": True,
            "enable_hr": True,
            "nai_resolution_preset_enabled": True,
            "nai_resolution_preset": "normal",
            "transparent_background": False,
            # 프리셋이 담지 못하는 세션 전역 키 - 예전 값 유지.
            "random_resolution": True,
            "auto_fit_resolution": False,
        }
    @staticmethod
    def _artist_bench_recommended_module_settings() -> dict[str, Any]:
        """V5 영점(zero-point) 프롬프트 묶음 — `bench_0914` 기준.

        사용자 지정 2026-09-19. 작가 썸네일을 뽑을 때 쓴 **기준 설정**이다 -
        작가를 비교하려면 작가 말고는 전부 같아야 하고, 그 '같음' 의 정의가 이것이다.

        ⚠️ `pre_prompt` 가 `0.75::` 로 **열린 채 끝나고** `post_prompt` 가
           `countershade ::` 로 **닫는다**. 둘 사이에 ARTIST PROMPT 가 들어와
           하나의 가중치 구문이 된다 - 한쪽만 고치면 구문이 깨진다.

        ⚠️ 이 블록은 프리셋 파일에서 **생성**했다. 다시 동기화할 때도 손으로
           옮기지 말 것 - `auto_hide_prompt` 만 1,448자다.
        """
        return {
            "pre_prompt": "-1::artist collaboration ::, 0.75::",
            "post_prompt": (
                "countershade ::, year 2024, masterpiece, very aesthetic, high-quality digital art, "
                "high complexity, -0.25::low complexity, detailed background ::, 0.15::ultra "
                "complexity ::, no text, depthness"
            ),
            "auto_hide_prompt": (
                "monochrome, doujin cover, bad source, __censor__, uncensored, female pubic hair, bad"
                " id, _logo, bad twitter id, comic, __background__, ~blurry background, ~sky "
                "background, character doll, stuffed animal, stuffed toy, speech bubble, cyclops, "
                "pov, 3d, glasses, mole, text focus, thought bubble, watermark, web address, body "
                "writing, fake screenshot, facing away, |_|, __piercing__, tattoo, _tattoo, _text, "
                "sound effects, greyscale, multiple views, __pubic hair__, peeing, rabbit, "
                "__censor__, pregnant, __chess__, trading card, __(medium)__, __theme__, child on "
                "child, covered clitoris, _gag, sketch, poke_, __pokemon__, recording, viewfinder, "
                "multiple boys, __measuring__, multiple views, big belly, curvy, doll joints, "
                "dark-skinned male, looking at viewer, timestamp, battery indicator, tan, fake phone "
                "screenshot, stomach bulge, __beach__, __shower__, on table, huge penis, __bug__, "
                "giant insect, belly, eye mask, circle cut, dark nipples, signature, alternate race, "
                "alternate species, dark nipples, livestream, slap mark, x-ray, armpit hair, health "
                "bar, snapchat, facial mark, emoji, command spell, dark areolae, __piercing__, "
                "__bed__, __pillow__, __sheet__, body markings, obese, __long tongue__, toddlercon, "
                "__name__, handprint, __pasties__, mini person, __butt plug__, __eyepatch__, oppai "
                "loli, sex toy, loli, chibi, chibi inset, makeup, mascara, large breasts, runny "
                "makeup, third eye, anal hair, __halo__, __(style)__, __(cosplay)__, shikishi"
            ),
            "preprocessing_options": {
                "remove_author": True,
                "remove_work_title": True,
                "remove_character_name": True,
                "remove_character_features": True,
                "remove_clothes": False,
                "remove_clothing_event": False,
                "remove_color": True,
                "remove_location_and_background_color": True,
                "remove_expression": False,
                "remove_pose_action": False,
                "remove_meta_tags": True,
                "remove_object_tags": False,
                "remove_noise_tags": False,
                "closed_eyes_sync": True,
                "e621_auto_boost": False,
                "danbooru_auto_weight": False,
                "tag_implication_compression": False,
                "category_annotation": True
            },
            "e621_settings": {
                "weight": 1.05,
                "hidden_tags": [],
                "mode": "confused"
            },
            "danbooru_weight_settings": {
                "magnitude": 3,
                "rating_blend": 0.3,
                "override_on": True,
                "override_scale": 0.9,
                "override_min": 0.55,
                "override_max": 1.25,
                "rating_override_on": True,
                "rating_override": "s",
                "invert_weight": False
            },
            "ollama_boost_settings": {
                "nl_weight": 1.0,
                "effort": "rich",
                "include_prefix": False,
                "include_postfix": False,
                "include_e621": False,
                "allow_scent_style": True,
                "allow_material_style": True,
                "allow_light_style": False,
                "emphasize_framing": False
            },
        }

    @staticmethod
    def _artist_bench_recommended_main_settings() -> dict[str, Any]:
        """V5 영점 생성 파라미터 — `bench_0914` 기준.

        ⚠️ `prompt` 는 **담지 않는다.** 벤치를 돌릴 때 쓴 작가 둘이 박혀 있어,
           담으면 리모컨에서 고른 작가와 싸운다(V5 추천도 같은 이유로 안 담는다).
        ⚠️ `random_resolution`/`auto_fit_resolution` 은 **여기 적지 않는다.** 적어도
           `normalize_preset_main_settings` 가 걷어내서 아무 일도 안 일어난다
           (프리셋이 세션 플래그를 덮지 않게 하는 계약). 그래서 영점은 그 둘을
           `_zero_session_resolution_flags()` 로 **따로** 끈다 - 죽은 값을 적어 두면
           시험은 "꺼진다" 를 지키는데 화면은 켜져 있다(실측에서 그랬다).
        """
        return {
            "DECRISP": False,
            "DYN": False,
            "SMEA": False,
            "VAR+": False,
            "cfg_rescale": 0.0,
            "cfg_scale": 6.7,
            "enable_hr": True,
            "height": 896,
            "model": "NAID5F",
            "nai_resolution_preset": "normal",
            "nai_resolution_preset_enabled": True,
            "negative": (
                "lowres, artistic error, film grain, scan artifacts, worst quality, bad quality, jpeg"
                " artifacts, very displeasing, chromatic aberration, dithering, halftone, screentone,"
                " multiple views, logo, too many watermarks, negative space, blank page, @_@, "
                "mismatched pupils, glowing eyes, bad anatomy, no human, head out of frame, "
                "perspective, closed eyes, monochrome, comic"
            ),
            "prompt_fixed": False,
            "resolution": "1152 x 896",
            "sampler": "k_euler_ancestral",
            "scheduler": "karras",
            "seed": "787421061",
            "seed_fixed": False,
            "steps": 23,
            "transparent_background": False,
            "width": 1152,
            "wildcard_standalone": False,
        }

    def _zero_session_resolution_flags(self) -> None:
        """Rnd Res / Auto Res 를 끈다 - **영점 전용**이다.

        작가를 비교하려면 작가 말고는 전부 같아야 하는데, Rnd Res 가 켜져 있으면
        1152x896 이 매 생성마다 딴 값으로 덮인다. 프리셋으로는 못 끄므로(위 주석)
        세션 파라미터를 직접 민다.

        ⚠️ 추천 설정에는 하지 않는다. 그쪽은 '예쁘게' 가 목적이라 사용자가 켜 둔
           Rnd Res 를 빼앗을 이유가 없다(그 문제는 사용자가 미결정으로 남겨 뒀다).
        """
        for key in ("random_resolution", "auto_fit_resolution"):
            try:
                self.context.set_param(key, False)
            except Exception:
                pass

    @staticmethod
    def _nai_recommended_main_settings() -> dict[str, Any]:
        return {
            "model": "NAID4.5F",
            "sampler": "k_euler_ancestral",
            "scheduler": "karras",
            "resolution": "1024 x 1024",
            "steps": 28,
            "cfg_scale": 5.8,
            "cfg_rescale": 0.28,
            "negative": (
                "text, logo, signature, watermark, too many watermarks, chibi inset, "
                "0.4::artist:nameo (judgemasterkou), artist:matsunaga kouyou::, artist collaboration, "
                "chibi, 1990s (style), bad anatomy, distorted anatomy, disfigured, bad hands, "
                "missing finger, extra digits, mutation, extra arms, extra legs, long neck, bad feet, "
                "very displeasing, undetailed eyes, multiple views, negative space, blank page, variant set, "
                "large variant set, 4koma, 2koma, oekaki, halftone, screentone, artistic error, "
                "film grain, scan artifacts, jpeg artifacts, chromatic aberration, dithering, "
                "disorganized colors, lowres, worst quality, bad quality, cheesy, sloppiness, "
                "unfinished, Incomplete, ai-generated"
            ),
            "seed": "8097879955",
            "seed_fixed": False,
            "random_resolution": True,
            "auto_fit_resolution": True,
            "SMEA": False,
            "DYN": False,
            "VAR+": True,
            "DECRISP": False,
        }

    def hires_overlay_response(self, preset_name: str) -> dict[str, Any]:
        name = str(preset_name or "").strip()
        response = {
            "type": "hires_preset_overlay",
            "preset_name": name,
            "original": {"prefix_prompt": "", "postfix_prompt": "", "negative_prompt": ""},
            "overlay": None,
            "editable": False,
            "available": False,
            "runtime": "web",
        }
        path = self.hires_overlay_path(name)
        if path is None:
            return response
        response["editable"] = True
        response["available"] = True
        preset_path = self.context._existing_save_path("presets", "WEBUI", f"{name}.json")
        if preset_path.exists():
            try:
                preset_data = json.loads(preset_path.read_text(encoding="utf-8"))
                module_settings = preset_data.get("module_settings", {}) if isinstance(preset_data, dict) else {}
                main_settings = preset_data.get("main_settings", {}) if isinstance(preset_data, dict) else {}
                module_settings = module_settings if isinstance(module_settings, dict) else {}
                main_settings = main_settings if isinstance(main_settings, dict) else {}
                response["original"] = {
                    "prefix_prompt": str(module_settings.get("pre_prompt", "") or ""),
                    "postfix_prompt": str(module_settings.get("post_prompt", "") or ""),
                    "negative_prompt": str(
                        main_settings.get("negative") or main_settings.get("negative_prompt") or ""
                    ),
                }
            except Exception:
                pass
        overlay_path = self.context._existing_save_path("presets", "WEBUI", f"{name}.hires.json")
        if overlay_path.exists():
            try:
                overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
                if isinstance(overlay, dict):
                    response["overlay"] = {
                        "prefix_prompt": str(overlay.get("prefix_prompt", "") or ""),
                        "postfix_prompt": str(overlay.get("postfix_prompt", "") or ""),
                        "negative_prompt": str(overlay.get("negative_prompt", "") or ""),
                    }
            except Exception:
                pass
        return response

    def write_hires_overlay(self, preset_name: str, body: dict[str, Any] | None) -> tuple[bool, str]:
        path = self.hires_overlay_path(preset_name)
        if path is None:
            return False, "WEBUI 모드의 일반 프리셋만 편집할 수 있습니다."
        source = body if isinstance(body, dict) else {}
        payload = {
            "schema_version": 1,
            "prefix_prompt": str(source.get("prefix_prompt", "") or ""),
            "postfix_prompt": str(source.get("postfix_prompt", "") or ""),
            "negative_prompt": str(source.get("negative_prompt", "") or ""),
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            return True, f"Overlay saved: {path.name}"
        except Exception as exc:
            return False, f"저장 실패: {exc}"

    def reset_hires_overlay(self, preset_name: str) -> tuple[bool, str]:
        path = self.hires_overlay_path(preset_name)
        if path is None:
            return False, "WEBUI 모드의 일반 프리셋만 편집할 수 있습니다."
        try:
            if path.exists():
                path.unlink()
                return True, f"Overlay removed: {path.name}"
            return True, "Overlay already absent."
        except Exception as exc:
            return False, f"삭제 실패: {exc}"

    def hires_overlay_path(self, preset_name: str) -> Path | None:
        from core.prompt_engineering_settings import is_randomized_preset_name

        name = str(preset_name or "").strip()
        if name in HIRES_OVERLAY_DISALLOWED_NAMES or is_randomized_preset_name(name):
            return None
        safe_name = Path(name).name
        if safe_name != name:
            return None
        if self.context.get_api_mode() != "WEBUI":
            return None
        return self.context._save_path("presets", "WEBUI", f"{safe_name}.hires.json")
