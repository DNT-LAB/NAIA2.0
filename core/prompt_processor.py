import math
import re
import pandas as pd
import weakref
from collections import Counter
from typing import Dict, Any
from core.anima_artist_tags import add_anima_artist_at, artist_names, bypass_anima_enabled, comfyui_bypass_active
from core.prompt_category_annotation import build_annotated_main_tags
from core.prompt_context import PromptContext
from core.webui_prompt_tokens import WEBUI_NETWORK_TOKEN, protect_webui_tokens
from core.safe_console import safe_print
from core.seam_observer import seam_observer  # 관측 전용(기본 OFF) 파이프라인 seam 계측
from core.wildcard_processor import WildcardProcessor, split_tags_smart # 이전 단계에서 생성
from core.resolution_utils import (
    MAX_1MP_PIXELS,
    nearest_anima_preset_resolution,
    nearest_standard_1mp_resolution,
)

# 인물 수 태그. 최종 포맷에서 main -> prefix 맨 앞으로 **옮겨진다**(아래 `_step_final_format`).
# ⚠️ 그래서 조립된 프롬프트만 보면 `1girl` 이 프롬프트 엔지니어링이 붙인 것처럼 보인다.
#    실제로는 사용자의 장면 태그다 - 되짚어야 하는 쪽(V5 Scene 저장)이 여기를 함께 봐야
#    해서 모듈 상수로 올렸다. 같은 목록을 두 벌 두면 한쪽만 늘어난다.
PERSON_TAG_SETS = {
    "boys": {"1boy", "2boys", "3boys", "4boys", "5boys", "6+boys"},
    "girls": {"1girl", "2girls", "3girls", "4girls", "5girls", "6+girls"},
    "others": {"1other", "2others", "3others", "4others", "5others", "6+others"},
}
ALL_PERSON_TAGS = PERSON_TAG_SETS["boys"] | PERSON_TAG_SETS["girls"] | PERSON_TAG_SETS["others"]

# 가중치 구문 감지 정규식 (C-2: \d+\.?\d* 로 정밀화)
_WEIGHT_WEBUI_RE = re.compile(r'^\(.*:\d+\.?\d*\)$')   # (tag:1.2) — A1111 개별 가중치
_WEIGHT_NAI_RE = re.compile(r'^\d+\.?\d*::.*\s*::$')    # 0.85::tag :: — NAI 개별 가중치
_E621_GROUP_CLOSE_RE = re.compile(r':\d+\.?\d*\)$')     # tag:1.05) — e621 그룹 종료


def _escape_parens_in_content(s: str) -> str:
    """이미 이스케이프된 \\( \\) 보호하면서 리터럴 괄호를 이스케이프."""
    result = s.replace('\\(', '\x00').replace('\\)', '\x01')
    result = result.replace('(', '\\(').replace(')', '\\)')
    result = result.replace('\x00', '\\(').replace('\x01', '\\)')
    return result


# =====================================================================================
# 파이프라인 트레이스 (읽기 전용 관측)
# -------------------------------------------------------------------------------------
# 제거된 Dev0714 "Hooker"(코드 실행)를 대체한다. 코드를 실행하는 대신, 각 파이프라인 단계가
# 프롬프트 태그에 무엇을 했는지(추가/제거 + 노트)만 단계별로 기록해 context.metadata['pipeline_trace']
# 에 누적한다. add_api_result 단계에서 이미지 항목에 영속되어, 히스토리에서 이미지별로 조회된다.
#
# 설계 불변식(seam_observer와 동일 철학):
#   - 절대 raise 하지 않는다 / context 를 변형하지 않는다 / 제어 흐름을 바꾸지 않는다.
#   - JSON-safe(문자열/리스트/딕트)만 저장한다(매 PNG·메타데이터에 임베드되므로 raw bytes 금지).
#   - 매 단계 출력 목록은 상한으로 캡한다(긴 프롬프트에서도 메모리/페이로드 바운드).
# =====================================================================================

# 트레이스 비교 대상 = 프롬프트 태그 버스(전개/포맷 결과가 보이는 곳).
_TRACE_PROMPT_FIELDS = ("prefix_tags", "main_tags", "postfix_tags")
_TRACE_MAX_ITEMS = 60          # added/removed 각 목록 상한
_TRACE_MAX_TAG_LEN = 200       # 개별 태그 문자열 상한
_TRACE_STAGE_LABELS = {
    "pre_processing": "전처리 (pre)",
    "resolution_fit": "해상도 맞춤",
    "post_processing": "후처리 (post)",
    "wildcard_expand": "와일드카드 전개",
    "after_wildcard": "와일드카드 후",
    "final_hookpoint": "최종 훅",
    "final_format": "최종 포맷",
}


def _trace_norm_tag(tag: Any):
    """트레이스 비교용 태그 정규화. get_all_tags()의 '\\n\\n' 부작용·'#마커'·빈값은 제외."""
    try:
        s = str(tag).strip()
    except Exception:
        return None
    if not s or s.startswith('#') or '\n' in s:
        return None
    return s


def _trace_prompt_snapshot(context: PromptContext) -> list:
    """현재 prefix+main+postfix의 정규화된 태그 목록(순서 보존, 얕은 복사)."""
    out: list = []
    for field_name in _TRACE_PROMPT_FIELDS:
        value = getattr(context, field_name, None)
        if isinstance(value, list):
            for tag in value:
                norm = _trace_norm_tag(tag)
                if norm is not None:
                    out.append(norm)
    return out


def _trace_delta(before: list, after: list):
    """multiset 델타. (added, removed) — 중복/순서 노이즈를 줄이되 순서는 대체로 보존."""
    bc = Counter(before)
    ac = Counter(after)
    added = list((ac - bc).elements())
    removed = list((bc - ac).elements())
    return added, removed


def _trace_cap_list(items: list):
    """목록을 상한으로 자르고 각 항목 길이도 캡. (capped_list, overflow_count) 반환."""
    capped = [
        (s[:_TRACE_MAX_TAG_LEN] + '…') if len(s) > _TRACE_MAX_TAG_LEN else s
        for s in items[:_TRACE_MAX_ITEMS]
    ]
    overflow = max(0, len(items) - _TRACE_MAX_ITEMS)
    return capped, overflow


def _trace_resolution_note(context: PromptContext) -> str:
    try:
        res = context.metadata.get('detected_resolution')
        if isinstance(res, (tuple, list)) and len(res) == 2:
            return f"{res[0]}x{res[1]}"
    except Exception:
        pass
    return ""


def _trace_wildcard_rolls(context: PromptContext) -> list:
    """이번 생성에서 전개된 와일드카드 {from: 키, to: 마지막 선택값} 목록(JSON-safe)."""
    rolls: list = []
    try:
        history = getattr(context, 'wildcard_history', None)
        if isinstance(history, dict):
            for key, values in history.items():
                if values:
                    rolls.append({
                        "from": str(key)[:_TRACE_MAX_TAG_LEN],
                        "to": str(values[-1])[:_TRACE_MAX_TAG_LEN],
                    })
                if len(rolls) >= _TRACE_MAX_ITEMS:
                    break
    except Exception:
        pass
    return rolls


def _trace_final_note(context: PromptContext) -> str:
    try:
        fp = context.final_prompt or ""
        parts = [
            p.strip() for p in str(fp).split(',')
            if p.strip() and not p.strip().startswith('#')
        ]
        return f"최종 {len(parts)}개 태그"
    except Exception:
        return ""


class _PipelineTracer:
    """파이프라인 단계별 태그 델타를 모으는 읽기 전용 관측기. 절대 예외를 밖으로 던지지 않는다."""

    def __init__(self, context: PromptContext) -> None:
        self.records: list = []
        try:
            self.prev = _trace_prompt_snapshot(context)
        except Exception:
            self.prev = []

    def record(self, stage: str, context: PromptContext, note: str = "", rolls=None) -> None:
        try:
            after = _trace_prompt_snapshot(context)
            added, removed = _trace_delta(self.prev, after)
            self.prev = after
            added_c, added_more = _trace_cap_list(added)
            removed_c, removed_more = _trace_cap_list(removed)
            rec = {
                "stage": stage,
                "label": _TRACE_STAGE_LABELS.get(stage, stage),
                "added": added_c,
                "removed": removed_c,
                "changed": bool(added or removed or rolls or note),
            }
            if added_more:
                rec["added_more"] = added_more
            if removed_more:
                rec["removed_more"] = removed_more
            if note:
                rec["note"] = str(note)[:_TRACE_MAX_TAG_LEN]
            if rolls:
                rec["rolls"] = rolls
            self.records.append(rec)
        except Exception:
            pass

    def record_note_only(self, stage: str, context: PromptContext, note: str = "") -> None:
        """포맷 단계처럼 문자열 변형(이스케이프/가중치)이 델타를 오염시키는 단계용 — 노트만 기록."""
        try:
            # prev 스냅샷은 갱신해 두되(이후 단계 없음) added/removed는 노이즈라 생략.
            self.prev = _trace_prompt_snapshot(context)
            self.records.append({
                "stage": stage,
                "label": _TRACE_STAGE_LABELS.get(stage, stage),
                "added": [],
                "removed": [],
                "note": str(note)[:_TRACE_MAX_TAG_LEN],
                "changed": True,
            })
        except Exception:
            pass

    def finalize(self, context: PromptContext) -> None:
        try:
            if isinstance(getattr(context, "metadata", None), dict):
                context.metadata["pipeline_trace"] = self.records
        except Exception:
            pass


def _find_weighted_indices(tags: list, start: int) -> set:
    """main_tags[start:] 중 이미 가중치가 적용된 태그의 인덱스 집합을 반환.
    반환값에는 개별 가중치(individual) 및 e621 그룹(group_start~group_end)이 포함."""
    weighted = set()

    # 1) 개별 가중치 (Danbooru, NAI) 감지
    for i in range(start, len(tags)):
        tag = tags[i].strip()
        if _WEIGHT_WEBUI_RE.match(tag) or _WEIGHT_NAI_RE.match(tag):
            weighted.add(i)

    # 2) e621 / Danbooru groups: collect every group, not just the final one.
    group_end = None
    for i in range(len(tags) - 1, start - 1, -1):
        tag = tags[i].strip()
        if i in weighted:
            group_end = None
            continue
        if _E621_GROUP_CLOSE_RE.search(tag) and not _WEIGHT_WEBUI_RE.match(tag):
            group_end = i
        if group_end is not None and tag.startswith('('):
            weighted.update(range(i, group_end + 1))
            group_end = None

    return weighted


def _parse_anima_weight(raw) -> tuple[bool, float]:
    """ANIMA 가중치 입력값 파싱.

    Returns:
        (skip_block, weight):
            - skip_block=True → 괄호 래핑 자체를 생략 (가중치 없음)
            - skip_block=False → weight 를 `:{weight})` 로 적용
    규칙:
        - None / 공란 → 기본값 1 사용 (래핑 생략)
        - 0 또는 1 → skip_block=True (래핑 생략)
        - 잘못된 값 → 기본값 1 로 복원 (입력 무시)
    """
    DEFAULT = 1.0
    if raw is None:
        return (True, DEFAULT)
    try:
        value = float(str(raw).strip())
    except (ValueError, TypeError):
        return (True, DEFAULT)
    if not math.isfinite(value):
        # nan / inf / -inf → 잘못된 값으로 취급, 기본값 복원
        return (True, DEFAULT)
    if value == 0.0 or value == 1.0:
        return (True, value)
    return (False, value)


def _is_comfyui_anima_mode(app_context, settings: Dict[str, Any]) -> bool:
    """Return whether the active prompt formatting target is ComfyUI ANIMA."""
    api_mode = str(
        settings.get('api_mode')
        or getattr(app_context, 'current_api_mode', '')
        or ''
    ).strip().upper()
    if api_mode != 'COMFYUI':
        return False

    from core.anima_engine.integration import managed_anima
    if managed_anima(app_context):
        return True

    sampling_mode = str(
        settings.get('comfyui_sampling_mode')
        or settings.get('sampling_mode')
        or ''
    ).strip().lower()
    workflow_type = str(settings.get('workflow_type') or '').strip().lower()
    if sampling_mode == 'anima' or workflow_type == 'unet':
        return True
    if sampling_mode or workflow_type:
        return False

    main_window = getattr(app_context, 'main_window', None)
    anima_radio = getattr(main_window, 'anima_radio', None)
    return bool(anima_radio is not None and anima_radio.isChecked())


def _wants_anima_artist_at(app_context, settings: Dict[str, Any], is_anima_mode: bool) -> bool:
    """작가 태그에 '@' 를 붙이는가 - 생성 단계(core.anima_artist_tags.wants_anima_artist_at)와 같은 규칙.
    관리형 엔진 = 늘 · Bypass = [바이패스 - 아니마] 토글 · 그 밖 = ANIMA 샘플링."""
    from core.anima_engine.integration import managed_anima
    if managed_anima(app_context):
        return True
    if comfyui_bypass_active(app_context, settings):
        return bypass_anima_enabled(app_context)
    return bool(is_anima_mode)


def _is_webui_weight_mode(app_context, settings: Dict[str, Any]) -> bool:
    api_mode = str(
        settings.get('api_mode')
        or getattr(app_context, 'current_api_mode', '')
        or ''
    ).strip().upper()
    return api_mode == 'WEBUI'


def _get_random_prompt_weight_raw(app_context, settings: Dict[str, Any], *, allow_window_fallback: bool):
    raw = settings.get('random_prompt_weight')
    if raw is None:
        raw = settings.get('anima_weight')
    if raw is None and allow_window_fallback:
        # Headless: PARAMS 패널 값은 remote_params 에 산다 — 데스크톱 main_window.anima_weight_edit
        # 의 등가물. 이게 없으면 ANIMA 모델 기본 가중치(예: 0.8)가 settings 로 전파되지 않아 랜덤
        # 프롬프트/캐릭터 가중치 래핑이 통째로 생략되던 버그(ComfyUI/ANIMA 사용자 리포트).
        remote_params = getattr(app_context, 'remote_params', None)
        if isinstance(remote_params, dict):
            candidate = remote_params.get('anima_weight') or remote_params.get('random_prompt_weight')
            if candidate not in (None, ''):
                raw = candidate
        if raw is None and hasattr(app_context, 'main_window'):
            mw = app_context.main_window
            if hasattr(mw, 'anima_weight_edit'):
                raw = mw.anima_weight_edit.text().strip() or None
    return raw


def _keeps_network_tokens(app_context, settings: Dict[str, Any]) -> bool:
    """`<lora:이름:강도>` 를 글자 그대로 지키는 모드 - WEBUI 와 COMFYUI(12-27 · core/anima_engine/prompt_loras.py 가 읽는다).
    이름의 괄호를 이스케이프하거나 랜덤 프롬프트 가중치로 감싸면 그 이름의 파일을 못 찾는다."""
    return (_is_webui_weight_mode(app_context, settings)
            or getattr(app_context, 'current_api_mode', '') == 'COMFYUI')


def _source_sentence(context: PromptContext, *, webui=False) -> str:
    """source_row['sentence'] — 태그 뒤의 자연어 문장(Assist 결과의 '태그들, 문장'). 없으면 ''."""
    row = getattr(context, 'source_row', None)
    try:
        value = row.get('sentence') if row is not None else None
    except Exception:
        return ''
    if not isinstance(value, str):
        return ''
    if webui:
        text, restore = protect_webui_tokens(value)
        return restore(_escape_parens_in_content(' '.join(text.split())))
    return ' '.join(value.split())


def _source_rating_tags(context: PromptContext) -> list[str]:
    """source_row['rating_tags'] — Assist [생성] 이 붙이는 등급 태그(safe · rating:general …). 목록 또는 쉼표 글. 없으면 []."""
    row = getattr(context, 'source_row', None)
    try:
        value = row.get('rating_tags') if row is not None else None
    except Exception:
        return []
    if isinstance(value, str):
        value = value.split(',')
    if not isinstance(value, (list, tuple)):
        return []
    return [t.strip() for t in value if isinstance(t, str) and t.strip()]


def _protected_key(tag: str) -> str:
    """Compare protected tags without changing their weighted representation."""
    value = str(tag).strip().lower()
    previous = None
    while value != previous:
        previous = value
        value = re.sub(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)::(.*?)\s*::$", r"\1", value).strip()
        if value.startswith("(") and value.endswith(")"):
            value = re.sub(r":[+-]?(?:\d+(?:\.\d*)?|\.\d+)$", "", value[1:-1]).strip()
        elif (value.startswith("{") and value.endswith("}")) or (value.startswith("[") and value.endswith("]")):
            value = value[1:-1].strip()
    return value.replace("_", " ")


def _protect_draft(context, *, webui=False):
    row = context.source_row
    protected = row.get("draft_protected") if row is not None else None
    if protected is None:
        return
    keys = {_protected_key(t) for t in protected}
    seen = set()
    kept = []
    for tag in context.main_tags:
        key = _protected_key(tag)
        if key in keys:
            if key in seen and not (webui and WEBUI_NETWORK_TOKEN.search(tag)):
                continue
            seen.add(key)
        kept.append(tag)
    at = next((i for i, t in enumerate(kept) if _protected_key(t) not in ALL_PERSON_TAGS), len(kept))
    for tag in protected:
        key = _protected_key(tag)
        if key in seen:
            at = max(at, next(i for i, t in enumerate(kept) if _protected_key(t) == key) + 1)
        else:
            kept.insert(at, tag)
            seen.add(key)
            at += 1
    context.main_tags = kept


def _staging_extra_key(tag: str) -> str:
    """core/event_map/extra_prompt.tag_key 와 같은 규칙 - 와일드카드 구문은 글 그대로(`__sweat__` != sweat)."""
    text = tag.strip().lower()
    return text if any(m in text for m in ('__', '<', '$', '{')) else ' '.join(text.replace('_', ' ').split())


def _apply_staging_extra(context: PromptContext, expand, *, webui=False) -> PromptContext:
    """source_row['staging_extra'] — S · 조합 창의 추가 프롬프트(core/event_map/extra_prompt.py · 사용자 지시 2026-10-19).

    PE(post_processing) **뒤**에 메인 끝으로 붙인다: 사용자가 쓴 글이라 Auto Hide · remove_* 에 지워지지 않는다.
    ⚠️ 메인 태그는 Random 단계의 와일드카드 전개(_step_3)를 **안 탄다**(prefix/postfix 만 - 메인 칸의 와일드카드는 Generate 때
    펼친다). 그래서 붙이는 태그만 `expand`(= wildcard_processor.expand_tags, location main)로 여기서 펼친다 - PE 앞뒤 칸처럼
    Random 결과에 실제 태그가 보인다(Codex 5차). 앞뒤 칸 · 메인에 이미 있는 태그는 다시 붙이지 않는다(집합 - 펼치기 전 · 후 둘 다).
    """
    row = getattr(context, 'source_row', None)
    try:
        value = row.get('staging_extra') if row is not None else None
    except Exception:
        return context
    if not isinstance(value, (list, tuple)) or not value:
        return context
    # 사용자가 쓴 태그 - 눈 구도 동기화가 지우지 않는다(core/eye_composition_sync.py). 이미 앞뒤 칸에 있어 다시 붙이지
    # 않는 태그도 적는다 - 그 자리의 같은 태그가 사용자 글을 대신한다(Codex 리뷰 12-07)
    context.metadata.setdefault("_staging_extra_tags", []).extend(
        tag.strip() for tag in value if isinstance(tag, str) and tag.strip())
    present = {_staging_extra_key(t) for t in list(context.prefix_tags) + list(context.main_tags)
               + list(context.postfix_tags) if isinstance(t, str)}
    sides = {_staging_extra_key(t) for t in list(context.prefix_tags) + list(context.postfix_tags) if isinstance(t, str)}
    fresh = []
    for tag in value:
        if isinstance(tag, str) and tag.strip() and (_staging_extra_key(tag) not in present or (webui and WEBUI_NETWORK_TOKEN.search(tag))):
            present.add(_staging_extra_key(tag))
            fresh.append(tag.strip())
        elif isinstance(tag, str) and _staging_extra_key(tag) in sides and any(m in tag for m in ('__', '<', '$', '{')):
            # 앞뒤 칸에 같은 와일드카드가 있어 붙이지 않았다 - 그 칸이 펼친 것이 사용자 글이다. 무엇으로 펼칠지 여기서는
            # 모르므로 눈 구도 동기화는 앞뒤 칸을 건드리지 않는다(Codex 3차 리뷰 12-07)
            context.metadata["_staging_extra_in_sides"] = True
    if not fresh:
        return context
    expanded = []
    appended = getattr(context, 'global_append_tags', None)
    appended_before = len(appended) if isinstance(appended, list) else 0
    for item in expand(fresh):
        # `__wc__` 는 한 줄(쉼표로 이은 글)로 돌아온다 - 태그로 다시 나눈다
        expanded.extend(split_tags_smart(item) if isinstance(item, str) and ',' in item else [item])
    seen = {_staging_extra_key(t) for t in list(context.prefix_tags) + list(context.main_tags)
            + list(context.postfix_tags) if isinstance(t, str)}
    for tag in expanded:
        if isinstance(tag, str) and tag.strip():
            context.metadata["_staging_extra_tags"].append(tag.strip())   # 와일드카드로 펼친 것도 - 겹쳐 안 붙여도(2차 리뷰)
        if isinstance(tag, str) and tag.strip() and (_staging_extra_key(tag) not in seen or (webui and WEBUI_NETWORK_TOKEN.search(tag))):
            seen.add(_staging_extra_key(tag))
            context.main_tags.append(tag.strip())
    appended = getattr(context, 'global_append_tags', None)
    if isinstance(appended, list):   # `<wc>` 는 꼬리를 본문 끝(global_append_tags)으로 미룬다 - 그것도 사용자 글(3차 리뷰)
        context.metadata["_staging_extra_tags"].extend(
            piece.strip() for tag in appended[appended_before:] if isinstance(tag, str)
            for piece in tag.split(',') if piece.strip())
    return context


# LoRA 예약어 조각(lora:KW:강도, 관리형 ANIMA - core/anima_engine/prompt_loras.py)은 태그가 아니라 지시어다.
_LORA_CONTROL_RE = re.compile(r"\s*lora:", re.IGNORECASE)


def _wrap_unweighted_main_tag_runs(tags: list, first_non_hash: int, weighted_indices: set, weight: float,
                                   wrapped_out: list | None = None) -> int:
    """wrapped_out: receives each wrapped run as its element list (Danbooru Auto-Weight reroll provenance)."""
    if not tags or first_non_hash >= len(tags):
        return 0

    runs = []
    run_start = None
    for i in range(first_non_hash, len(tags)):
        if i not in weighted_indices:
            if run_start is None:
                run_start = i
        else:
            if run_start is not None:
                runs.append((run_start, i - 1))
                run_start = None
    if run_start is not None:
        runs.append((run_start, len(tags) - 1))

    for start, end in runs:
        tags[start] = f"({tags[start]}"
        tags[end] = f"{tags[end]}:{weight})"
        if wrapped_out is not None:
            wrapped_out.append(list(tags[start:end + 1]))

    return len(runs)


def _escape_main_tags_parens(tags: list, weighted: set, network_indices=()):
    """main_tags 리터럴 괄호를 in-place 이스케이프. weighted 인덱스의 가중치 구문은 보존."""
    for i, tag in enumerate(tags):
        if tag.startswith('#') or i in network_indices:
            continue

        if i in weighted:
            # 가중치 태그: 가중치 구문 괄호는 보존, 콘텐츠 내 괄호만 이스케이프
            if _WEIGHT_WEBUI_RE.match(tag):
                # (content:weight) → 내부만 이스케이프
                inner = tag[1:]
                colon_idx = inner.rfind(':')
                content = inner[:colon_idx]
                suffix = inner[colon_idx:]
                tags[i] = '(' + _escape_parens_in_content(content) + suffix
            elif tag.startswith('('):
                # e621 그룹 시작: 선행 ( 보존 + 내부 이스케이프
                tags[i] = '(' + _escape_parens_in_content(tag[1:])
            elif _E621_GROUP_CLOSE_RE.search(tag):
                # e621 그룹 종료: :weight) 보존 + 내부 이스케이프
                close_m = _E621_GROUP_CLOSE_RE.search(tag)
                tags[i] = _escape_parens_in_content(tag[:close_m.start()]) + close_m.group()
            else:
                # e621 그룹 중간: 전체 이스케이프
                tags[i] = _escape_parens_in_content(tag)
        else:
            # 비가중치 태그: 전체 이스케이프
            tags[i] = _escape_parens_in_content(tag)

class PromptProcessor:
    PIPELINE_NAME = "PromptProcessor"

    def __init__(self, app_context: Any):
        self.app_context = app_context
        wildcard_manager = getattr(app_context, 'wildcard_manager', None)
        if wildcard_manager is None:
            main_window = getattr(app_context, 'main_window', None)
            wildcard_manager = getattr(main_window, 'wildcard_manager', None) if main_window else None
        if wildcard_manager is None:
            # 없으면 세우고 청크(인스턴트 와일드카드)까지 싣는다 - 규칙은 한 곳(core/wildcard_runtime)
            from core.wildcard_runtime import ensure_wildcard_manager

            wildcard_manager = ensure_wildcard_manager(app_context)
        if getattr(wildcard_manager, '_app_context_ref', None) is None:
            try:
                wildcard_manager._app_context_ref = weakref.ref(app_context)
            except TypeError:
                pass
        self.wildcard_processor = WildcardProcessor(wildcard_manager)

    def process(self) -> PromptContext:
        """
        [수정] AppContext에 저장된 current_prompt_context를 가져와 파이프라인을 실행합니다.
        이제 이 메소드는 인자를 받지 않습니다.
        """
        context = self.app_context.current_prompt_context
        if not context:
            raise ValueError("PromptProcessor.process: AppContext에 current_prompt_context가 설정되지 않았습니다.")

        # [수정] _step_1_initialize를 여기에서 호출하지 않고, 컨트롤러가 context 생성 시 초기화하도록 변경

        # 읽기 전용 파이프라인 트레이스 — 각 단계가 프롬프트에 무엇을 했는지 관측만 한다(Hooker 대체).
        tracer = _PipelineTracer(context)

        context = self._run_hooks('pre_processing', context)
        tracer.record('pre_processing', context)

        context = self._step_2_fit_resolution(context)
        tracer.record('resolution_fit', context, note=_trace_resolution_note(context))

        context = self._run_hooks('post_processing', context)
        tracer.record('post_processing', context)
        if context.source_row is not None and context.source_row.get('draft_protected') is not None:
            context.metadata['draft_after_pe'] = {_protected_key(t) for t in context.main_tags}


        _main_before = len(context.main_tags or [])
        webui = _keeps_network_tokens(self.app_context, context.settings)
        context = _apply_staging_extra(
            context, lambda tags: self.wildcard_processor.expand_tags(tags, context, location='main'), webui=webui)
        if len(context.main_tags or []) != _main_before:   # 붙인 것이 있을 때만 - 없으면 트레이스 단계를 늘리지 않는다
            tracer.record('staging_extra', context)

        context = self._step_3_expand_wildcards(context)
        _wc_rolls = _trace_wildcard_rolls(context)
        tracer.record(
            'wildcard_expand', context,
            note=(f"{len(_wc_rolls)}개 전개" if _wc_rolls else ""),
            rolls=_wc_rolls,
        )

        context = self._run_hooks('after_wildcard', context)
        tracer.record('after_wildcard', context)

        context = self._run_hooks('final_hookpoint', context)
        _protect_draft(context, webui=webui)
        tracer.record('final_hookpoint', context)

        # Boost v2 접지 스냅샷: 모든 훅(조건부 after_wildcard 포함) 이후, 최종 포맷(인물수→prefix 이동)
        # 전의 main. 위 boost_main_tags(와일드카드 직후)는 조건부 *이전*이라 조건부가 지운 태그를
        # 부스트가 되살린다 — v2 는 이 값만 쓴다.
        try:
            if isinstance(getattr(context, "metadata", None), dict):
                context.metadata["boost_v2_main_tags"] = list(context.main_tags or [])
        except Exception:
            pass

        context.final_prompt = self._step_final_format(context)
        tracer.record_note_only('final_format', context, note=_trace_final_note(context))

        tracer.finalize(context)

        return context
    
    def _run_hooks(self, hook_point: str, context: PromptContext) -> PromptContext:
        """등록된 훅들을 순서대로 실행합니다."""
        hooks_to_run = self.app_context.get_pipeline_hooks(self.PIPELINE_NAME, hook_point)
        prompt_run_id = str(getattr(context, "metadata", {}).get("prompt_run_id") or "")
        hook_recorder = getattr(self.app_context, "record_prompt_run_hook", None)

        for module_hook in hooks_to_run:
            module_title = self._hook_title(module_hook)
            _seam_before = seam_observer.snapshot(context) if seam_observer.enabled else None
            try:
                # 각 훅은 context를 받아 수정 후 다시 반환
                context = module_hook.execute_pipeline_hook(context)
                if _seam_before is not None:
                    seam_observer.observe(self.PIPELINE_NAME, hook_point, module_title, _seam_before, context)
                if prompt_run_id and callable(hook_recorder):
                    hook_recorder(
                        prompt_run_id,
                        hook_point=hook_point,
                        module=module_title,
                        status="completed",
                    )
            except Exception as e:
                if prompt_run_id and callable(hook_recorder):
                    hook_recorder(
                        prompt_run_id,
                        hook_point=hook_point,
                        module=module_title,
                        status="failed",
                        error=str(e),
                    )
                print(f"파이프라인 훅 실행 중 오류 ({module_title}): {e}")

        return context

    @staticmethod
    def _hook_title(module_hook: Any) -> str:
        getter = getattr(module_hook, "get_title", None)
        if callable(getter):
            try:
                title = str(getter() or "")
                if title:
                    return title
            except Exception:
                pass
        return module_hook.__class__.__name__

    def _apply_remote_auto_resolution_preset_defaults(self, settings: dict, api_mode: str) -> None:
        """Remote Web Auto Gen also needs the server-owned resolution preset state."""
        normalized_mode = str(api_mode or '').strip().upper()
        if normalized_mode not in {'WEBUI', 'COMFYUI'}:
            return
        if 'resolution_preset_enabled' in settings or 'resolution_preset' in settings:
            return
        if not settings.get('auto_generate', False):
            return
        bridge = getattr(self.app_context, 'remote_bridge', None)
        enabled_getter = getattr(bridge, 'is_remote_auto_generate_enabled', None)
        if not callable(enabled_getter):
            return
        try:
            if not bool(enabled_getter()):
                return
        except Exception:
            return
        preset_getter = getattr(bridge, 'get_resolution_preset_params', None)
        if not callable(preset_getter):
            return
        try:
            defaults = preset_getter(normalized_mode)
        except Exception:
            return
        if not isinstance(defaults, dict) or not defaults.get('resolution_preset_enabled'):
            return
        settings.setdefault('resolution_preset_enabled', True)
        if 'resolution_preset' in defaults:
            settings.setdefault('resolution_preset', defaults['resolution_preset'])

    def _step_2_fit_resolution(self, context: PromptContext) -> PromptContext:
        """[신규] 해상도 자동 맞춤 로직을 파이프라인의 한 단계로 추가합니다."""
        settings = context.settings
        source_row = context.source_row

        if not settings.get('auto_fit_resolution', False) or settings.get('wildcard_standalone', False):
            return context

        if 'image_width' in source_row and 'image_height' in source_row:
            try:
                width = int(source_row['image_width'])
                height = int(source_row['image_height'])
                if width > 0 and height > 0:
                    api_mode = (
                        settings.get('api_mode')
                        or getattr(getattr(self, 'app_context', None), 'current_api_mode', '')
                    )
                    self._apply_remote_auto_resolution_preset_defaults(settings, api_mode)
                    normalized_mode = str(api_mode or '').strip().upper()
                    if (
                        normalized_mode in {'WEBUI', 'COMFYUI'}
                        and settings.get('resolution_preset_enabled')
                    ):
                        width, height = nearest_anima_preset_resolution(
                            width,
                            height,
                            settings.get('resolution_preset'),
                        )
                    elif (
                        normalized_mode == 'NAI'
                        and settings.get('nai_resolution_preset_enabled')
                    ):
                        # 밴드를 켰으면 **그 밴드 안**에서 비율이 가장 가까운 것으로.
                        # 안 그러면 Auto Res 가 항상 1MP 로 끌어내려 밴드가 무의미해진다.
                        from core.resolution_utils import nearest_nai_preset_resolution

                        width, height = nearest_nai_preset_resolution(
                            width, height, settings.get('nai_resolution_preset'))
                    elif normalized_mode == 'NAI':
                        # NAI only accepts dimensions that are multiples of 64.
                        # Always fit to the nearest standard ~1MP resolution so a
                        # low-res source (e.g. 350x600) scales UP instead of
                        # passing a tiny snapped size (320x576) to generation,
                        # and an oversized source scales down. Every standard
                        # combo is a 64-multiple, so requests are never rejected
                        # with a 500.
                        width, height = nearest_standard_1mp_resolution(width, height)
                    elif width * height > MAX_1MP_PIXELS:
                        width, height = nearest_standard_1mp_resolution(width, height)
                    context.metadata['detected_resolution'] = (width, height)
            except (ValueError, TypeError):
                pass

        return context

    def _step_3_expand_wildcards(self, context: PromptContext) -> PromptContext:
        """와일드카드를 실제 태그로 치환하는 단계"""
        context.prefix_tags = self.wildcard_processor.expand_tags(
            context.prefix_tags, context, location='prefix')
        context.prefix_tags = self._expand_preset_tokens(context.prefix_tags, context)
        context.main_tags = self._expand_preset_tokens(context.main_tags, context)
        context.postfix_tags = self.wildcard_processor.expand_tags(
            context.postfix_tags, context, location='postfix')
        context.postfix_tags = self._expand_preset_tokens(context.postfix_tags, context)
        try:
            if isinstance(getattr(context, "metadata", None), dict):
                # 후처리(remove_color/object/features 등) + 와일드카드 전개 후, 최종 포맷(인물수→prefix 이동)
                # 전의 main 스냅샷 — V5 Scene 이 인물 수를 읽는다(core/headless_v5_scene_service). 이름은 옛 Ollama
                # Boost 접지용이던 시절 것이다(Ollama 회수 2026-09-26).
                context.metadata["boost_main_tags"] = list(context.main_tags or [])
        except Exception:
            pass
        return context

    def expand_preset_tokens(self, tags: list[str], context: PromptContext) -> list[str]:
        """`preset:...` 토큰을 실제 태그로 푼다. **파이프라인 밖에서 쓰는 공개 입구.**

        ⚠️ 메인 프롬프트 입력창의 Generate 경로는 이 파이프라인을 안 탄다
        (`HeadlessGenerationService._expand_input_wildcards`). 그래서 입력창에 친
        `preset:` 토큰이 전개되지 않은 채 NAI 로 나가 메타데이터에 문자열 그대로
        박혔다(사용자 제보 2026-08-21). 그쪽이 이 메서드를 부른다.

        **로직을 복제하지 마라.** 두 경로가 갈라지면 같은 토큰이 화면에 따라 다르게
        풀린다.
        """
        return self._expand_preset_tokens(tags, context)

    def _expand_preset_tokens(self, tags: list[str], context: PromptContext) -> list[str]:
        expanded: list[str] = []
        for tag in tags:
            token = str(tag or "").strip()
            if not token.lower().startswith("preset:"):
                expanded.append(tag)
                continue
            resolver = self._preset_input_bridge(context, tags=tags)
            result = resolver.resolve_prompt_token(token)
            context.metadata.setdefault("preset_prompt_resolutions", []).append(result)
            if result.get("applied"):
                expanded.extend(result.get("tags") or [])
            else:
                expanded.append(tag)
        return expanded

    def _preset_input_bridge(self, context: PromptContext | None = None, tags: list[str] | None = None):
        bridge = getattr(self, "_preset_bridge", None)
        app_context = getattr(self, "app_context", None)
        service_key = None
        service_kwargs = {}
        preset_context = None
        if app_context is not None:
            from core.preset_input_bridge import preset_context_from_prompt, preset_service_kwargs

            service_kwargs = preset_service_kwargs(app_context)
            service_key = tuple(id(service_kwargs.get(key)) for key in ("event_service", "clothes_service", "expression_service"))
            preset_context = preset_context_from_prompt(app_context, context, tags=tags)
        if bridge is None or (
            service_key is not None
            and getattr(self, "_preset_bridge_service_key", service_key) != service_key
        ):
            from pathlib import Path
            from core.preset_input_bridge import PresetInputBridge

            bridge = PresetInputBridge(
                Path(__file__).resolve().parent.parent,
                **service_kwargs,
                context=preset_context,
            )
            self._preset_bridge = bridge
            self._preset_bridge_service_key = service_key
        elif preset_context is not None and hasattr(bridge, "set_context"):
            bridge.set_context(preset_context)
        return bridge

    def _step_final_format(self, context: PromptContext) -> str:
        """모든 태그를 조합하여 최종 문자열로 포맷팅하는 단계"""
        
        # [추가] Step 3에서 처리된 global_append_tags를 main_tags의 끝에 추가합니다.
        # 이 작업은 다른 모든 처리보다 먼저 수행되어야 합니다.
        if context.global_append_tags:
            context.main_tags.extend(context.global_append_tags)
        is_webui_weight_mode = _is_webui_weight_mode(self.app_context, context.settings)
        keeps_network = _keeps_network_tokens(self.app_context, context.settings)
        _protect_draft(context, webui=keeps_network)  # Final append tags must not reintroduce protected duplicates.

        # 인물 태그 세트 — 모듈 상수(PERSON_TAG_SETS/ALL_PERSON_TAGS)를 쓴다.
        person_sets = PERSON_TAG_SETS
        all_person_tags = ALL_PERSON_TAGS
        
        draft = context.source_row is not None and context.source_row.get('draft_protected') is not None
        person_key = _protected_key if draft else lambda tag: tag
        person_tags_found = []
        new_main_tags = []

        # 1. main_tags에서 인물 관련 태그와 나머지 태그 분리
        for tag in context.main_tags:
            if person_key(tag) in all_person_tags:
                person_tags_found.append(tag)
            else:
                new_main_tags.append(tag)

        # 2. 찾은 인물 태그들을 boys -> girls -> others 순서로 정렬
        sorted_person_tags = sorted(person_tags_found, key=lambda tag: 
                                    0 if person_key(tag) in person_sets["boys"] else
                                    1 if person_key(tag) in person_sets["girls"] else 2)

        # 3. 태그 자동 변환 적용
        tag_conversion_map = {
            'v': 'peace sign', 'double v': 'double peace', '|_|': 'bar eyes',
            '\\||/': 'open \\m/', ':|': 'neutral face', ';|': 'neutral face',
            'eyepatch bikini': 'square bikini', 'tachi-e': 'character image'
        }

        converted_main_tags = [tag_conversion_map.get(tag, tag) for tag in new_main_tags]

        # Category Annotation: `#랜덤프롬프트` 한 줄 대신 카테고리 주석으로 펼친다.
        # filter_manager 가 없으면(데이터 미적재) 분류가 전부 `#추가:` 로 쏟아지므로
        # 켜져 있어도 **예전 동작으로 되돌린다** - 주석만 있고 분류가 없는 화면이
        # 더 나쁘다.
        annotate = bool(context.metadata.get('category_annotation'))
        annotation_filter_manager = getattr(self.app_context, 'filter_data_manager', None)
        if annotate and not annotation_filter_manager:
            annotate = False
            context.metadata['category_annotation_degraded'] = True

        if annotate:
            converted_main_tags = build_annotated_main_tags(
                converted_main_tags, annotation_filter_manager)
        elif converted_main_tags:
            converted_main_tags.insert(0, '#랜덤프롬프트')  # Ensure 'main tags' is always the first tag

        # 4. context 최종 업데이트
        context.main_tags = converted_main_tags

        # 4-0. 가중치 인덱스 계산 (이스케이프 + ANIMA 래핑에서 공유)
        is_nai = self.app_context.current_api_mode == 'NAI'
        first_non_hash = next(
            (i for i, t in enumerate(context.main_tags) if not t.startswith('#')),
            len(context.main_tags)
        )
        weighted_indices = (
            _find_weighted_indices(context.main_tags, first_non_hash)
            if not is_nai and first_non_hash < len(context.main_tags)
            else set()
        )
        # ⚠️ 주석을 켜면 표식이 **본문 중간에도** 온다. 가중치 래핑은 비가중치 구간을
        #    통째로 `(...:1.2)` 로 감싸는데, 표식이 그 구간에 끼면 `(#의상:` 이 나온다.
        #    예전에는 표식이 맨 앞 하나뿐이라 `first_non_hash` 로 충분했다.
        #    표식 자리를 제외 집합에 넣어 구간이 거기서 끊기게 한다.
        if not is_nai:
            weighted_indices = set(weighted_indices) | {
                index for index, tag in enumerate(context.main_tags)
                if isinstance(tag, str) and tag.startswith('#')
            }
            # LoRA 예약어 조각도 구간을 끊는다 - 묶음 `(... :1.2)` 에 끼면 강도가 둘이 되어(lora:wc:0.8:1.2) 생성이
            # 멈추거나, 강도를 뺀 조각(lora:wc)은 묶음의 강도를 제 강도로 읽혔다(Codex 09-30).
            weighted_indices |= {
                index for index, tag in enumerate(context.main_tags)
                if isinstance(tag, str) and _LORA_CONTROL_RE.match(tag)
            }

        # 4-0b. non-NAI 모드: main_tags 리터럴 괄호 이스케이프 (인덱스 기반)
        if not is_nai:
            network_indices = {
                i for i, tag in enumerate(context.main_tags) if WEBUI_NETWORK_TOKEN.search(tag)
            } if keeps_network else set()
            weighted_indices.update(network_indices)
            _escape_main_tags_parens(context.main_tags, weighted_indices, network_indices)

        # 4-1. 인원수 태그 배치 (ANIMA 모드 고려)
        is_anima_mode = _is_comfyui_anima_mode(self.app_context, context.settings)
        is_comfyui = self.app_context.current_api_mode == 'COMFYUI'
        apply_prompt_weight = is_webui_weight_mode or is_comfyui
        raw_prompt_weight = _get_random_prompt_weight_raw(
            self.app_context,
            context.settings,
            allow_window_fallback=(is_webui_weight_mode or is_comfyui),
        )
        prompt_weight_skip, prompt_weight = _parse_anima_weight(raw_prompt_weight)

        if is_comfyui and is_anima_mode:
            # ANIMA 모드: @ 태그 앞에 삽입
            at_index = None
            for i, tag in enumerate(context.prefix_tags):
                if '@' in tag:
                    at_index = i
                    break

            if at_index is not None:
                # ANIMA 모드: 순서대로 삽입 (인원수 → 캐릭터 → copyright → @artist)
                anima_tags = []

                # 1. 인원수 태그
                anima_tags.extend(sorted_person_tags)

                # 2. 캐릭터 태그 (metadata에서, 괄호 이스케이프 + 가중치 적용)
                if 'anima_character' in context.metadata:
                    character_str = context.metadata['anima_character']
                    # 쉼표로 분리하여 리스트로 만들기
                    char_list = [c.strip() for c in character_str.split(',')]

                    if char_list:
                        # 괄호 이스케이프 처리
                        char_list = [c.replace("(", r"\(").replace(")", r"\)") for c in char_list]

                        # 가중치 래핑 (anima_weight — 0/1 또는 잘못된 입력은 _parse_anima_weight 에서 처리)
                        if not prompt_weight_skip:
                            char_list[0] = f"({char_list[0]}"
                            char_list[-1] = f"{char_list[-1]}:{prompt_weight})"

                        # 다시 쉼표로 조인
                        character = ', '.join(char_list)
                        anima_tags.append(character)

                # 3. copyright 태그 (metadata에서, 괄호 이스케이프)
                if 'anima_copyright' in context.metadata:
                    copyright_tag = context.metadata['anima_copyright'].replace("(", r"\(").replace(")", r"\)")
                    anima_tags.append(copyright_tag)

                # 4. @artist 태그 (metadata에서, @ 붙이고 괄호 이스케이프)
                if 'anima_artist' in context.metadata:
                    artist = context.metadata['anima_artist'].replace("(", r"\(").replace(")", r"\)")
                    anima_tags.append(f"@{artist}")

                # @ 태그 앞에 삽입
                context.prefix_tags = (
                    context.prefix_tags[:at_index] +
                    anima_tags +
                    context.prefix_tags[at_index:]
                )
                safe_print(f"🎨 ANIMA 모드: 태그 삽입 완료 (인덱스 {at_index}): {', '.join(anima_tags)}")
            else:
                # @ 태그가 없으면 맨 뒤에 삽입
                anima_tags = []

                # 1. 인원수 태그
                anima_tags.extend(sorted_person_tags)

                # 2. 캐릭터 태그 (괄호 이스케이프 + 가중치 적용)
                if 'anima_character' in context.metadata:
                    character_str = context.metadata['anima_character']
                    # 쉼표로 분리하여 리스트로 만들기
                    char_list = [c.strip() for c in character_str.split(',')]

                    if char_list:
                        # 괄호 이스케이프 처리
                        char_list = [c.replace("(", r"\(").replace(")", r"\)") for c in char_list]

                        # 가중치 래핑 (anima_weight — 0/1 또는 잘못된 입력은 _parse_anima_weight 에서 처리)
                        if not prompt_weight_skip:
                            char_list[0] = f"({char_list[0]}"
                            char_list[-1] = f"{char_list[-1]}:{prompt_weight})"

                        # 다시 쉼표로 조인
                        character = ', '.join(char_list)
                        anima_tags.append(character)

                # 3. copyright 태그 (괄호 이스케이프)
                if 'anima_copyright' in context.metadata:
                    copyright_tag = context.metadata['anima_copyright'].replace("(", r"\(").replace(")", r"\)")
                    anima_tags.append(copyright_tag)

                # 4. @artist 태그 (@ 붙이고 괄호 이스케이프)
                if 'anima_artist' in context.metadata:
                    artist = context.metadata['anima_artist'].replace("(", r"\(").replace(")", r"\)")
                    anima_tags.append(f"@{artist}")

                context.prefix_tags = context.prefix_tags + anima_tags
                safe_print(f"🎨 ANIMA 모드: @ 태그 없음, 태그를 맨 뒤에 삽입: {', '.join(anima_tags)}")

        else:
            # 기존 방식: 맨 앞에 삽입
            context.prefix_tags = sorted_person_tags + context.prefix_tags

        # ANIMA/WEBUI 랜덤 프롬프트 가중치: 이미 가중치가 적용된 태그는 제외하고
        # 비가중치 연속 구간만 A1111 형식으로 래핑한다.
        if apply_prompt_weight and context.main_tags and first_non_hash < len(context.main_tags):
            label = "WEBUI" if is_webui_weight_mode else "COMFYUI"
            if not prompt_weight_skip:
                wrapped_runs = []
                run_count = _wrap_unweighted_main_tag_runs(
                    context.main_tags,
                    first_non_hash,
                    weighted_indices,
                    prompt_weight,
                    wrapped_runs,
                )
                # Danbooru Auto-Weight [생성] 재배정이 이 구간 표식을 벗겨 맞추고 다시 감싼다. 감쌀 맨 태그가
                # 하나도 없던 Random 도 남긴다 - 재배정에서 1.00 이 된 태그는 같은 가중치로 감싸야 한다.
                # 감싼 구간도 남긴다 - 사용자가 같은 가중치로 쓴 묶음 (a, b:1.2) 은 래핑이 아니다.
                context.metadata["_random_prompt_weight_wrap"] = f":{prompt_weight})"
                context.metadata["_random_prompt_weight_runs"] = wrapped_runs
                safe_print(f"🎨 {label} 모드: main_tags 가중치 {prompt_weight} 적용 — {run_count}개 구간, 가중치 태그 {len(weighted_indices)}개 제외")
            else:
                safe_print(f"🎨 {label} 모드: main_tags 가중치 입력 {raw_prompt_weight} → 래핑 생략")

        # 자연어 문장(source_row['sentence'] — Assist 의 '태그들, 문장')은 태그가 아니다. 태그 필터(저빈도 · 자동 숨김 · 사물 …) ·
        # 가중치 래핑을 거치지 않고 여기서 메인 끝에 둔다 — 문장 조각이 '사전에 없는 태그' 로 지워졌다(사용자 제보 09-30,
        # Remove Low-freq Tags). 비-NAI 는 리터럴 괄호만 이스케이프한다(태그와 같다 — 괄호가 가중치 문법이다).
        # Boost v2 는 그 뒤에 붙는다(inject_block = 메인 끝 · 접지는 위의 boost_v2_main_tags = 태그만).
        # 등급 태그(source_row['rating_tags'] — Assist [생성])도 같은 까닭으로 필터 밖에서 문장 앞에 — Remove Low-freq Tags 가
        # rating:sensitive 를 지웠다(사용자 결정 09-30). 앞뒤 칸에 이미 있으면(PE pre/post · 적힌 태그) 다시 붙이지 않는다
        present = {t.strip().lower() for t in context.prefix_tags + context.main_tags + context.postfix_tags
                   if isinstance(t, str)}
        for tag in _source_rating_tags(context):
            network = keeps_network and WEBUI_NETWORK_TOKEN.search(tag)
            if network or tag.lower() not in present:
                context.main_tags.append(tag if is_nai or network else _escape_parens_in_content(tag))
                present.add(tag.lower())
        sentence = _source_sentence(context, webui=keeps_network)
        if sentence:
            context.main_tags.append(sentence if is_nai or keeps_network else _escape_parens_in_content(sentence))

        draft_extra = context.source_row.get('draft_extra', '') if draft else ''
        extra_marker = "\x00NAIA_DRAFT_EXTRA\x00"
        if draft_extra:
            context.main_tags.append(extra_marker)
        # --- 이하 기존 로직 ---
        all_tags = context.get_all_tags()
        seen_person = set()
        final_tags = []

        for tag in all_tags:
            if not isinstance(tag, str):
                continue
            if '\n\n' in tag:
                final_tags.append(tag)
            elif tag in all_person_tags and tag in seen_person:
                pass  # 인물 태그 중복만 제거
            else:
                final_tags.append(tag)
                if tag in all_person_tags:
                    seen_person.add(tag)
        
        formatted_prompt = []
        for tag in final_tags:
            if tag.startswith('#'):
                formatted_prompt.append(f"\n{tag.strip()}\n")
            elif tag == "\n\n":
                formatted_prompt.append("\n\n")
            else:
                formatted_tag = tag
                formatted_prompt.append(formatted_tag)

        # 와일드카드 단독 모드 + NAI + 사용자 활성화: 프롬프트 squeeze 적용
        if (context.settings.get('wildcard_standalone', False) and
                self.app_context.current_api_mode == 'NAI' and
                getattr(self.app_context, 'prompt_squeeze_enabled', False)):
            formatted_prompt = self._apply_prompt_squeeze(formatted_prompt)

        final_string = ', '.join(formatted_prompt)
        # ANIMA 는 작가를 '@이름' 으로 알아본다 - @ 없이 들어온 작가 태그(손으로 친 프리픽스 · 와일드카드가 뱉은 이름 등)에
        # 조용히 붙인다. 가중치로 감싼 것도(사용자 지정 09-29, core/anima_artist_tags.py). 생성 단계도 같은 함수로 한 번 더
        # (api_service._call_comfyui_api - 손으로 친 프롬프트로 바로 Generate 하는 길).
        # Bypass 워크플로는 모델을 모른다 - 결과 화면 작가 패널 [추가 ▴] 의 '바이패스 - 아니마' 가 정한다(사용자 지정 12-06).
        if is_comfyui and _wants_anima_artist_at(self.app_context, context.settings, is_anima_mode):
            final_string = add_anima_artist_at(final_string, artist_names(self.app_context))

        if draft_extra:
            context.main_tags = [draft_extra if t == extra_marker else t for t in context.main_tags]
            final_string = final_string.replace(extra_marker, draft_extra)
        return final_string

    def _apply_prompt_squeeze(self, formatted_prompt: list) -> list:
        """와일드카드 단독 모드에서 동일 프롬프트 해시 검출을 회피하기 위한 미세 변형.
        기존 태그에서 조각을 추출하여 극저 가중치로 무작위 삽입."""
        import re
        import random

        # 1. 태그에서 pure text 조각 수집
        fragments = []
        for tag in formatted_prompt:
            stripped = tag.strip()
            if not stripped or stripped.startswith('#') or stripped.startswith('\n'):
                continue

            # 가중치/구문 제거 → pure text
            pure = stripped
            pure = re.sub(r'^\d+\.?\d*::', '', pure)   # 선행 "0.85::"
            pure = re.sub(r'\s*::$', '', pure)          # 후행 " ::"
            pure = re.sub(r'[{}\[\]()]', '', pure)      # 괄호류
            pure = re.sub(r':\d+\.?\d*', '', pure)      # ":1.2" 등
            pure = pure.strip()

            if not pure:
                continue
            if 'artist' in pure.lower():
                continue
            if re.search(r'\d', pure):
                continue

            # 공백/_로 분해, 2글자 이상만
            parts = re.split(r'[\s_]+', pure)
            fragments.extend(p for p in parts if len(p) >= 2)

        if not fragments:
            return formatted_prompt

        # 2. 무작위 조각을 극저 가중치로 삽입
        result = formatted_prompt.copy()
        num_insert = random.randint(1, min(3, len(fragments)))
        selected = random.sample(fragments, k=min(num_insert, len(fragments)))

        for frag in selected:
            weight = random.randint(1, 9) / 100
            dummy = f"{weight}::{frag} ::"
            start = max(1, len(result) // 2)
            pos = random.randint(start, max(start, len(result) - 1))
            result.insert(pos, dummy)

        return result
