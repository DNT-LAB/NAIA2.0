"""Qt-free e621 Auto-Boost and Danbooru Auto-Weight service.

The existing post_processing / after_wildcard hooks call this service through
the advanced-module bridge. e621 defaults to the static engine and offers a v2 pack.
Danbooru uses the rating/person stats loader with a legacy JSON fallback.
Vibration, discretization and grouping run once at the end of after_wildcard.
"""

from __future__ import annotations

import importlib.util
import math
import random
import re
import sys
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from core.prompt_context import PromptContext
from core.e621_boost_pack_format import ATTIRE_SCORE_FACTOR
from core.event_map.attire import attire_classifier
from core.event_map.policy import is_color_only, normalize
from core.tag_combo.noise import is_color_tag
from core import danbooru_weight_stats as weight_stats
from core.danbooru_weight_post import (
    DEFAULTS, effective_settings, finalize, format_weight, group_indices, is_new_design, main_body_end, split_prompt,
)
from core.prompt_engineering_settings import (
    load_danbooru_weight_settings,
    load_e621_settings,
)

# 인원 수 태그 — 가중치/부스트 대상에서 제외 (prompt_engineering_runtime._PERSON_TAGS 와 동일 집합).
_PERSON_TAGS = frozenset({
    "1boy", "2boys", "3boys", "4boys", "5boys", "6+boys",
    "1girl", "2girls", "3girls", "4girls", "5girls", "6+girls",
    "1other", "2others", "3others", "4others", "5others", "6+others",
})

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


# The combo matcher carries the feature-removal color.txt vocabulary, including
# prints and stripes. E621 also spells two-tone as two_tone and uses its own
# names for markings, shading and patterns. Match words so "covered" survives.
_E621_COLOR_OR_PATTERN = re.compile(
    r"\b(?:gray|blond|amber|tan|rgb|colou?rs?|colou?red|multicoloured|monotone|monochrome|"
    r"(?:two|three|multi)[ -]toned?|iridescent|countershade|countershading|"
    r"patterns?|patterned|camo|floral|polka[ -]dot(?:s|ted)?|stripes?|spotted|speckled|mottled|"
    r"markings?|pawprint|checkerboard|gingham|tartan|pinstriped)\b"
    r"|^(?:light|lighter|darker|pale)[ -]"
    r"(?:skin|skinned|body|hair|fur|ears|tail|face|nose|belly|breasts|balls|areolae)\b"
)
# Reviewed E621 names that imply a specific color or design without a color word.
# Keep these exact: a heart gesture and a flag held in the hand are still useful.
_E621_DESIGNS = frozenset({
    "highlights (coloring)", "dipstick antennae", "dipstick ears", "dipstick horn", "dipstick tail",
    "ringed tail", "tighty whities", "flag clothing", "flag design", "flag swimwear", "pokeball clothing",
    "heart boxers", "heart clothing", "heart diaper", "heart shirt", "heart topwear", "heart underwear",
    "star clothing", "starry diaper", "pentagram harness", "childish panties", "childish underwear",
    "geometric background", "psychedelic background", "dotted background",
})
_NON_COLOR_NAMES = frozenset({
    "black eye (injury)", "black hole", "red panda", "red fox", "dark elf", "dark room",
    "gold (metal)", "silver (metal)", "orange (fruit)", "strawberry", "tan line", "tan lines",
    "hand print on butt", "mole (marking)", "colored pencil", "color wheel", "game boy color",
})


@lru_cache(maxsize=16384)
def is_color_or_pattern(name: str) -> bool:
    """Only for proposed additions, before either engine spends a selection slot."""
    tag = normalize(name)
    if tag in _NON_COLOR_NAMES:
        return False
    return (tag in _E621_DESIGNS or is_color_tag(tag) or is_color_only(tag)
            or bool(_E621_COLOR_OR_PATTERN.search(tag)))


# A hair ornament, collar or teapot alone is not a ribbon. Match complete
# terms so "rainbow" and "elbow" cannot enable decorative bows either.
_RIBBON_TERM = re.compile(r"(?:^|[ -])(?:bows?|bowties?|ribbons?)(?:$|[ -])")
_GROUP_SYNTAX = re.compile(r"[:,({\[]")
_OTHER_BOW = frozenset({
    "bow (weapon)", "bow (music)", "bow (stringed instrument)", "bow (instrument)", "bow (archery)",
    "compound bow", "drawing bow", "recurve bow", "holding bow", "bow and arrow", "archery bow",
    "violin bow", "taking a bow", "amos' bow (genshin impact)", "red ribbon army",
})
# The static table puts these targets in Actions/Expressions, while the
# bundled E621 taxonomy marks them NSFW. Keep the small intersection here
# so legacy and missing-pack runs do not parse the entire tag dictionary.
_LEGACY_ATTIRE_NSFW = frozenset({
    "ball_slap", "ballbusting", "chair_position", "chicken-wing_tied", "crouching_cowgirl",
    "dildo_sitting", "exposed_butt", "from_front_position", "keyholding", "knot_sitting",
    "looking_pleasured", "missionary_position", "plushophilia", "public_exposure", "rope_bondage",
    "same_size_vore", "seductive", "self_fondle", "shorts_down", "soft_vore", "standing_on_balls",
})


@lru_cache(maxsize=8192)
def _ribbon_tag(name: str) -> bool:
    tag = normalize(name).replace(r"\(", "(").replace(r"\)", ")")
    return (bool(_RIBBON_TERM.search(tag))
            and not tag.startswith(("no ", "not ", "without "))
            and not any(tag == other or tag.endswith(" " + other) for other in _OTHER_BOW))


def _has_ribbon_source(items: list[str]) -> bool:
    # Most random rows are already separate, unweighted tags.
    if not any(_GROUP_SYNTAX.search(item) for item in items):
        return any(map(_ribbon_tag, items))

    from core.e621_boost_v2 import split_prompt_tags

    return any(weight > 0 and _ribbon_tag(tag) for tag, weight in split_prompt_tags(items))


class _E621CandidateFilter:
    """Use v2's pre-selection hook without modifying the shared ban list."""

    def __init__(self, banned, items):
        self.banned = banned
        self.allow_ribbons = _has_ribbon_source(items)

    def match(self, tag: str, **ancestors) -> str | None:
        if is_color_or_pattern(tag):
            return "color_or_pattern"
        if not self.allow_ribbons and _ribbon_tag(tag):
            return "missing_ribbon_source"
        return self.banned.match(tag, **ancestors)


def _e621_debug_summary(engine):
    # Some colors are already ineligible before match() runs. Omit them from
    # every reason, keeping the same top 30 diagnostics for other candidates.
    limit = 30
    while True:
        summary = engine.debug_summary(limit)
        dropped = summary["dropped"]
        visible = [row for row in dropped if not is_color_or_pattern(row["tag"])]
        if len(visible) >= 30 or len(dropped) < limit:
            for row in visible[:30]:
                if row["reason"] == "banned:missing_ribbon_source":
                    row["reason"] = "missing_ribbon_source"
            return {**summary, "dropped": visible[:30]}
        limit *= 2


class HeadlessPromptBoostService:
    """Qt-free port of the desktop PromptEngineeringModule's e621/danbooru logic.

    The shared app context keeps the lazy Danbooru tables and the selected
    e621 engines available across generations.
    """

    # ── 클래스 상수 (데스크톱 PromptEngineeringModule 과 동일 값) ──
    _RATING_INDEX = {"g": 0, "s": 1, "q": 2, "e": 3}
    _danbooru_norm_low_default = 1.0
    _danbooru_norm_high_default = 10.0
    _RATING_BLEND = 0.3  # Rating 보정 블렌드 비율 (0=전역만, 1=rating만)
    _DANBOORU_MAGNITUDE_TABLE = {
        1:  {"min_weight": 0.88, "max_weight": 1.15, "scale": 0.15, "label": "약한"},
        2:  {"min_weight": 0.84, "max_weight": 1.25, "scale": 0.25, "label": "중간"},
        3:  {"min_weight": 0.80, "max_weight": 1.35, "scale": 0.35, "label": "추천"},
        4:  {"min_weight": 0.75, "max_weight": 1.42, "scale": 0.42, "label": "강한"},
        5:  {"min_weight": 0.70, "max_weight": 1.50, "scale": 0.50, "label": "최대"},
        6:  {"min_weight": 0.62, "max_weight": 1.60, "scale": 0.60, "label": "최대+"},
        7:  {"min_weight": 0.55, "max_weight": 1.70, "scale": 0.70, "label": "최대++"},
        8:  {"min_weight": 0.50, "max_weight": 1.80, "scale": 0.80, "label": "극한"},
        9:  {"min_weight": 0.45, "max_weight": 1.90, "scale": 0.90, "label": "극한+"},
        10: {"min_weight": 0.40, "max_weight": 2.00, "scale": 1.00, "label": "극한++"},
    }
    # 2026-12-07 사용자: "가중치 변동성 상한을 3까지 - 기존 단계에도 고루, 최저 가중치는 유지".
    # 새 디자인은 1.00 위로 올리는 폭(max - 1)만 단계마다 두 배로 늘린다(10단계 = 3.00). 1.00 아래로 내리는 곡선
    # (scale · min_weight)은 위 표와 같다 - 흔한 태그가 받던 가중치는 그대로다. 기존 디자인은 위 표 그대로(예전 방식).
    _DANBOORU_MAGNITUDE_MAX_V2 = {1: 1.30, 2: 1.50, 3: 1.70, 4: 1.84, 5: 2.00, 6: 2.20, 7: 2.40, 8: 2.60, 9: 2.80,
                                  10: 3.00}

    def __init__(self, app_context: Any):
        self.app_context = app_context
        # danbooru 데이터 lazy-load 캐시 (인스턴스 1회 로드 후 재사용)
        self._danbooru_tag_counts = None
        self._danbooru_rating_totals = [1, 1, 1, 1]
        self._danbooru_global_idfs = {}
        self._danbooru_norm_low = self._danbooru_norm_low_default
        self._danbooru_norm_high = self._danbooru_norm_high_default
        # 설정 (각 호출 진입 시 JSON 스토어에서 새로 로드)
        self._e621_settings = {"weight": 0.0, "hidden_tags": [], "mode": "stable"}
        self._danbooru_weight_settings = {"magnitude": 3}
        # v2 caches decoded rows and the most recent call's diagnostics on the shared engine.
        self._e621_lock = threading.Lock()

    # ── 설정 로딩 (데스크톱의 apply_settings(collect_settings()) 대체) ──
    def _settings_save_root(self):
        runtime_paths = getattr(self.app_context, "runtime_paths", None)
        return getattr(runtime_paths, "save_dir", None)

    def _refresh_e621_settings(self) -> None:
        self._e621_settings = load_e621_settings(save_root=self._settings_save_root())

    def _refresh_danbooru_settings(self) -> None:
        self._danbooru_weight_settings = load_danbooru_weight_settings(
            save_root=self._settings_save_root()
        )

    def _get_danbooru_tag_counts(self) -> dict:
        """Compatibility view for rating inference and existing callers."""
        if self._danbooru_tag_counts is None:
            table = weight_stats.get_stats()
            self._danbooru_tag_counts = dict(zip(table.tags, table.rating_counts.tolist()))
            self._danbooru_rating_totals = table.rating_totals.tolist()
            self._danbooru_global_idfs = dict(zip(table.tags, table.global_idfs.tolist()))
        return self._danbooru_tag_counts

    _strip_weight_syntax = staticmethod(weight_stats.strip_weight_syntax)

    def _infer_rating_from_tags(self, tags: list) -> str:
        table = weight_stats.get_stats()
        scores, matched = [0.0] * 4, 0
        for tag in tags:
            if table.reason(tag) != "ok":
                continue
            counts = table.rating_counts[table.index[table.normalize_tag(tag)]]
            matched += 1
            for ri in range(4):
                scores[ri] += math.log((int(counts[ri]) + 1) / (int(table.rating_totals[ri]) + len(table.tags)))
        return weight_stats.RATINGS[scores.index(max(scores))] if matched >= 3 else "s"

    def _weight_context(self, context: PromptContext, settings: dict, extra_tags=()) -> dict:
        """The rating / person context weights are read in - shared by the engine and the post-wildcard recheck."""
        table = weight_stats.get_stats()
        mode = settings.get("context_mode", DEFAULTS["context_mode"])
        if mode not in ("off", "rating", "rating_person"):
            mode = DEFAULTS["context_mode"]
        effective_mode = "rating" if mode == "rating_person" and not table.persons else mode
        alpha = settings.get("rating_blend", DEFAULTS["rating_blend"][effective_mode])
        whole_tags = (list(context.prefix_tags) + context.main_tags[:main_body_end(context)] + list(extra_tags)
                      + list(getattr(context, "postfix_tags", []) or [])
                      + list(getattr(context, "global_append_tags", []) or []))
        whole_tags = [tag for chunk in whole_tags for tag in split_prompt(chunk)]
        for prompt in context.settings.get("characters", []) or []:
            if isinstance(prompt, str):
                whole_tags.extend(split_prompt(prompt))
            elif isinstance(prompt, dict):
                whole_tags.extend(split_prompt(str(prompt.get("prompt", prompt.get("positive", "")))))
        person = weight_stats.person_group(whole_tags)
        rating = None
        if settings.get("rating_override_on", DEFAULTS["rating_override_on"]):
            rating = settings.get("rating_override", DEFAULTS["rating_override"])
        if rating not in self._RATING_INDEX:
            raw = context.source_row.get("rating") if context.source_row is not None else None
            rating = str(raw).strip().lower()
        if rating not in self._RATING_INDEX:
            rating = (self._infer_rating_from_tags(whole_tags)
                      if context.settings.get("wildcard_standalone", False) else "s")
        return {"mode": mode, "effective_mode": effective_mode, "alpha": alpha, "rating": rating,
                "ri": self._RATING_INDEX[rating], "person": person}

    def _weight_params(self, settings: dict) -> tuple:
        """(scale, min, max, up) - scale = 1.00 아래로 내리는 기울기, up = 위로 올리는 기울기."""
        mag = settings.get("magnitude", DEFAULTS["magnitude"])
        if mag not in self._DANBOORU_MAGNITUDE_TABLE:
            mag = 3
        params = self._DANBOORU_MAGNITUDE_TABLE[mag]
        scale, min_w, max_w = params["scale"], params["min_weight"], params["max_weight"]
        if is_new_design(settings):     # 상한 3.00 은 새 디자인(v2 · 테스트 중)만 - 기본은 기존 디자인
            max_w = self._DANBOORU_MAGNITUDE_MAX_V2[mag]
        up = max_w - 1.0
        if settings.get("override_on", DEFAULTS["override_on"]):
            scale = settings.get("override_scale", DEFAULTS["override_scale"])
            min_w = settings.get("override_min", DEFAULTS["override_min"])
            max_w = settings.get("override_max", DEFAULTS["override_max"])
            scale = params["scale"] if scale is None else scale
            min_w = params["min_weight"] if min_w is None else min_w
            max_w = params["max_weight"] if max_w is None else max_w
            up = scale   # 직접 곡선은 예전 식 그대로(위아래 같은 기울기)
        return scale, min_w, max_w, up

    def _rarity_weight(self, table, key: str, wctx: dict, params: tuple, settings: dict) -> float:
        """Weight before jitter (1.0 when it rounds to no change)."""
        scale, min_w, max_w, up = params
        blended = table.idf(key, wctx["ri"], wctx["person"], wctx["effective_mode"], wctx["alpha"])
        norm = max(0.0, min(1.0, (blended - 1.0) / 9.0))
        if settings.get("invert_weight", DEFAULTS["invert_weight"]):
            norm = 1.0 - norm
        offset = 2 * norm - 1
        weight = max(min_w, min(max_w, 1.0 + (up if offset > 0 else scale) * offset))
        return 1.0 if abs(weight - 1.0) < 0.01 else weight

    @staticmethod
    def _report_context(wctx: dict) -> dict:
        return {"rating": wctx["rating"], "person": weight_stats.PERSONS[wctx["person"]], "mode": wctx["mode"]}

    def _apply_danbooru_auto_weight(
        self, main_tags: list, context: PromptContext, *, min_valid_count: int = 3,
        settings: dict | None = None, rng=None, target_list: str | None = None, target_indices=None,
    ):
        """Shared generation/preview engine. Only this generation's emitted tokens are tracked."""
        if settings is None:
            self._refresh_danbooru_settings()
            settings = self._danbooru_weight_settings
        # 저장 파일의 잘못된 값(예: "step": "0.1")은 기본값으로 - 생성을 깨뜨리지 않는다.
        # 기존 디자인으로 저장했으면 예전 방식(등급만 · Vibration · 단위 꺼짐)으로 돈다.
        settings = effective_settings(settings)
        context.metadata["_danbooru_weight_settings"] = dict(settings)
        rng = rng or random
        table = weight_stats.get_stats()
        extra = (main_tags if main_tags is not context.main_tags and main_tags is not context.prefix_tags
                 and target_indices is None else ())
        wctx = self._weight_context(context, settings, extra)
        report = context.metadata.setdefault("danbooru_weight_report", {
            "context": {}, "tags": [], "vibration": [], "step": 0, "grouped": False,
        })
        report["context"] = self._report_context(wctx)
        report["step"] = settings.get("step", DEFAULTS["step"])
        report["grouped"] = bool(report["step"] and settings.get("group_equal", DEFAULTS["group_equal"]))
        params = self._weight_params(settings)
        min_w, max_w = params[1], params[2]
        context.metadata["_danbooru_weight_range"] = [min_w, max_w]
        # e621 has already selected against the unweighted PE body. Keep its
        # appended group out of both the weight statistics and their report.
        body = main_tags
        if main_tags is context.main_tags and context.metadata.get("_e621_appended_tags"):
            body = main_tags[:main_body_end(context)]
        protected = group_indices(body)
        e621 = {table.normalize_tag(item["tag"]) for item in context.metadata.get("e621_boost_tags", [])}
        # 사용자가 직접 단 가중치(`1.2::x ::` · `(x:1.2)` · `{x}` · `[x]`)는 그대로 둔다 - 예전부터의 약속이다
        # (그때는 표에 안 맞아 건너뛰었다). 찾기만 정규화하고 덮어쓰지 않는다.
        # 여러 태그를 감싼 사용자 묶음(`0.4::a, b ::`)의 조각도 직접 붙인 가중치다 - 조각만 보면 색인 밖처럼 보인다.
        reasons = ["user" if i in protected or (weight_stats.strip_weight_syntax(tag) != tag.strip()
                                                and table.reason(tag) in ("ok", "missing"))
                   else table.reason(tag) for i, tag in enumerate(body)]
        valid_count = sum(reason == "ok" and i not in protected and table.normalize_tag(main_tags[i]) not in e621
                          for i, reason in enumerate(reasons))
        target_list = target_list or ("prefix_tags" if main_tags is context.prefix_tags else "main_tags")
        tracked = context.metadata.setdefault("_danbooru_weighted", [])
        for i, raw in enumerate(body):
            key, reason = table.normalize_tag(raw), reasons[i]
            entry = {"tag": raw, "key": key if key in table.index else None, "reason": reason,
                     "base": None, "final": None, "spike": False}
            report_index = len(report["tags"])
            report["tags"].append(entry)
            if reason != "ok" or i in protected or key in e621 or not table.tags:
                continue
            tag = self._strip_weight_syntax(raw)
            weight, raw_weight = 1.0, None
            if valid_count >= min_valid_count:
                weight = raw_weight = self._rarity_weight(table, key, wctx, params, settings)
                if weight != 1.0 and not report["step"] and not settings.get("chaos_on", False):
                    roll = rng.random()
                    low, span = ((0, .02) if roll < .85 else (.02, .03) if roll < .95
                                 else (.05, .03) if roll < .99 else (.08, .02))
                    jitter = (low + rng.betavariate(1, 3) * span) * rng.choice((-1, 1))
                    weight = max(min_w, min(max_w, weight * (1.0 + jitter)))
            # Preserve user weights if the minimum-count gate left the token untouched.
            if valid_count < min_valid_count and tag != raw.strip():
                continue
            main_tags[i] = format_weight(tag, weight, context.settings.get("api_mode", "NAI"))
            entry.update(base=float(weight), final=round(float(weight), 2))
            # raw = 지터 전 값(문턱에 걸려 손대지 않은 토큰은 None - 다시 읽지 않는다) · ctx = 읽은 문맥.
            tracked.append({"list": target_list, "index": i if target_indices is None else target_indices[i],
                            "tag": tag, "key": key, "base": float(weight), "rendered": main_tags[i],
                            "report_index": report_index, "raw": raw_weight, "ctx": [wctx["ri"], wctx["person"]]})

    def _recontext_tracked(self, context) -> None:
        """메인 태그는 와일드카드 전개 **전에** 가중치를 받는다. 전개가 인원 · 등급을 바꿨으면(prefix 의
        `__wc__` 가 1boy 로 펼쳐지는 등) 이번에 붙인 토큰을 최종 문맥으로 다시 읽는다. 지터 비율은 지킨다."""
        records = context.metadata.get("_danbooru_weighted") or []
        report = context.metadata.get("danbooru_weight_report")
        if not records or not isinstance(report, dict):
            return
        settings = effective_settings(context.metadata.get("_danbooru_weight_settings") or {})
        wctx = self._weight_context(context, settings)
        report["context"] = self._report_context(wctx)
        now = [wctx["ri"], wctx["person"]]
        table = weight_stats.get_stats()
        params = self._weight_params(settings)
        api_mode = context.settings.get("api_mode", "NAI")
        occupied = set()
        for record in records:
            if record.get("raw") is None or record.get("ctx") == now or record.get("key") not in table.index:
                continue
            tags = getattr(context, record["list"], None)
            if tags is None:
                continue
            index = record["index"]
            if index >= len(tags) or tags[index] != record["rendered"] or (record["list"], index) in occupied:
                index = next((i for i, t in enumerate(tags) if t == record["rendered"]
                              and (record["list"], i) not in occupied), -1)
            if index < 0:
                continue
            occupied.add((record["list"], index))
            raw_weight = self._rarity_weight(table, record["key"], wctx, params, settings)
            factor = record["base"] / record["raw"] if record["raw"] else 1.0
            base = 1.0 if raw_weight == 1.0 else max(params[1], min(params[2], raw_weight * factor))
            tags[index] = format_weight(record["tag"], base, api_mode)
            record.update(index=index, base=base, raw=raw_weight, ctx=now, rendered=tags[index])
            report["tags"][record["report_index"]].update(base=base, final=round(base, 2))

    def _price_variable_plan(self, context) -> None:
        """가변 프롬프트 [생성] 다시 바꾸기(사용자 요청 12-07) - 넣을 후보 · 되살릴 태그의 가중치 기록을 최종 문맥
        (와일드카드 전개 뒤 등급 · 인원)으로 미리 만든다. [생성] 때는 색인도 표도 다시 묻지 않는다.
        지터 전 값을 시작값으로 쓴다(raw 도 함께 - Chaos 가 건너뛰지 않게). 표 밖 태그는 [Random] 때처럼 기록이 없다."""
        plan = context.metadata.get("_danbooru_variable_plan")
        if not isinstance(plan, dict) or plan.get("records") is not None:
            return
        from core.danbooru_weight_variable import _bare

        # [생성] 의 함의 검사가 볼 '있는 태그' - 와일드카드가 펼친 본문까지(Codex 리뷰 12-07: `{desk}` 옆에 school desk).
        # [Random] 이 넣은 태그는 뺀다 - 그것은 [생성] 마다 다시 뽑는 자리다. 필터 앞의 본문(vary 의 present)은 버린다 -
        # Auto Hide 가 지운 school desk 가 되살린 desk 를 압축으로 지우면 안 된다(Codex 7차 리뷰 12-07).
        body = [*context.main_tags, *(getattr(context, "global_append_tags", None) or [])]   # 최종 포맷이 본문 끝에 붙인다
        final = {_bare(piece) for tag in body for piece in str(tag).split(",")}
        final |= {_bare(tag) for tag in plan.get("removed") or []}   # 뺀 태그 = 되살릴 본문
        added = {_bare(tag) for tag in plan.get("added") or []}
        plan["present"] = sorted(final - added - {""})
        settings = effective_settings(context.metadata.get("_danbooru_weight_settings") or {})
        table = weight_stats.get_stats()
        wctx = self._weight_context(context, settings)
        params = self._weight_params(settings)
        mode = context.settings.get("api_mode", "NAI")
        groupable = not context.metadata.get("category_annotation")
        records = {}
        for tag in dict.fromkeys([*plan.get("removed", []), *plan.get("choices", [])]):
            key = table.normalize_tag(tag)
            if not table.tags or key not in table.index:
                continue
            raw = self._rarity_weight(table, key, wctx, params, settings)
            # finalize 와 같은 표시: NAI 가 아니면 괄호를 escape 한다(`star \(sky\)`)
            display = tag if mode == "NAI" else re.sub(r"(?<!\\)([()])", r"\\\1", tag)
            records[tag] = {"list": "main_tags", "tag": tag, "key": key, "base": float(raw), "raw": raw,
                            "display": display, "groupable": groupable, "ctx": [wctx["ri"], wctx["person"]]}
        plan["records"] = records

    def _boost_source_rating(self, context, tags: list) -> str | None:
        row = getattr(context, "source_row", None)
        # Pandas missing values (including pd.NA) cannot be tested as booleans.
        rating = str(row.get("rating", "")).strip().lower()[:1] if hasattr(row, "get") else ""
        if rating in self._RATING_INDEX:
            return rating
        if context.settings.get("wildcard_standalone"):
            return self._infer_rating_from_tags(tags)
        return None

    def _legacy_e621_results(self, input_tags, mode):
        if not hasattr(self, "_e621_recommend"):
            path = _DATA_DIR / "e621_boost_static.py"
            spec = importlib.util.spec_from_file_location("e621_boost_static", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self._e621_recommend = module.recommend_detailed

        # Apply the same priority before the native category and total limits.
        # Stable sorting preserves the static engine's tie and synonym choices.
        rows = self._e621_recommend(", ".join(input_tags), top_n=sys.maxsize, diversity_cap=0, mode=mode)
        allow_ribbons = _has_ribbon_source(input_tags)
        ranked = []
        for tag, score, cat, src in rows:
            if is_color_or_pattern(tag) or (not allow_ribbons and _ribbon_tag(tag)):
                continue
            if (cat in ("Actions", "Expressions", "Effects") and tag not in _LEGACY_ATTIRE_NSFW
                    and attire_classifier().is_attire(src)):
                score *= ATTIRE_SCORE_FACTOR
            ranked.append((tag, score, cat, src))
        counts, results = {}, []
        for tag, score, cat, src in sorted(ranked, key=lambda row: -row[1]):
            if counts.get(cat, 0) >= 3:
                continue
            counts[cat] = counts.get(cat, 0) + 1
            results.append({"tag": tag, "score": score, "cat": cat, "src": src})
            if len(results) == 15:
                break
        return results

    def _run_e621_boost(self, context, input_tags: list, target_tags: list):
        """Use v2 only on explicit selection. Never mix settings or debug state between requests."""
        from core.e621_boost_banned import load_banned_tags

        results = []
        debug = {"input_tags": list(input_tags), "results": results, "engine": "legacy", "dropped": []}
        context.metadata["e621_boost_tags"] = results
        context.metadata["e621_debug_info"] = debug
        context.metadata.pop("_e621_appended_tags", None)
        with self._e621_lock:
            banned = load_banned_tags(_DATA_DIR)
            if banned is None:
                debug["engine"] = "banned_list_unavailable"
                return
            try:
                self._refresh_e621_settings()
                settings = self._e621_settings
                mode = settings.get("mode", "stable")
                hidden = settings.get("hidden_tags", [])
                hidden = [tag for tag in hidden if isinstance(tag, str)] if isinstance(hidden, list) else []
                if settings.get("engine") == "v2":
                    from core.e621_boost_v2 import E621BoostV2

                    if not hasattr(self, "_e621_v2"):
                        self._e621_v2 = E621BoostV2(_DATA_DIR)
                    value = settings.get("max_e621")
                    cap = max(0, min(6, value)) if type(value) is int else 3
                    rating = self._boost_source_rating(context, input_tags)
                    # Shared tags link the vocabularies. Only E621 additions reach the prompt.
                    # target_tags = 지금 프롬프트(가변이 넣은 태그 포함) - 근거는 아니고 '이미 있음' · 충돌 검사에만 든다
                    candidates = self._e621_v2.recommend(
                        input_tags, banned=_E621CandidateFilter(banned, input_tags), max_shared=0, max_e621=cap,
                        mode=mode, hidden=hidden, rating=rating, present=list(target_tags),
                    )
                    if self._e621_v2.status in ("missing", "invalid"):
                        debug["engine"] = "legacy_fallback"
                        print("[e621] V2 pack unavailable; using legacy with ban filter")
                        candidates = self._legacy_e621_results(input_tags, mode) if cap else []
                    else:
                        summary = _e621_debug_summary(self._e621_v2)
                        debug.update(engine="v2", context=summary["context"], rating=rating,
                                     adult_gate=summary.get("adult_gate"), dropped=summary["dropped"])
                else:
                    candidates = self._legacy_e621_results(input_tags, mode)
                boost_tags = []
                hidden_names = {name.replace("_", " ").casefold().strip() for name in hidden}
                for item in candidates:
                    tag = item["tag"] if debug["engine"] == "v2" else item["tag"].replace("_", " ")
                    reason = banned.match(tag)
                    if reason is not None:
                        debug["dropped"].append({"tag": tag, "score": item["score"], "cat": item["cat"],
                                                 "reason": "banned:" + reason})
                        continue
                    # Legacy diagnostics include hidden/person candidates. v2 filtered these before selection.
                    results.append(item)
                    if debug["engine"] == "v2" or (tag not in _PERSON_TAGS and tag.casefold() not in hidden_names):
                        boost_tags.append(tag)
                debug["dropped"] = sorted(debug["dropped"], key=lambda row: (-row["score"], row["tag"]))[:30]
                if debug["engine"] == "legacy_fallback":
                    boost_tags = boost_tags[:cap]
                weight = settings.get("weight", 0.0)
                if type(weight) not in (int, float) or not -5 <= weight <= 5:
                    weight = 0.0
                if boost_tags and weight:
                    if context.settings.get("api_mode") == "NAI":
                        boost_tags[0] = f"{weight}::" + boost_tags[0]
                        boost_tags[-1] += " ::"
                    else:
                        boost_tags[0] = "(" + boost_tags[0]
                        boost_tags[-1] += f":{weight})"
                target_tags.extend(boost_tags)
                if boost_tags:
                    # The legacy result list can include hidden tags and exceed
                    # the fallback cap. Record only the tokens actually appended.
                    context.metadata["_e621_appended_tags"] = boost_tags
                window = getattr(self.app_context, "main_window", None)
                if window and hasattr(window, "main_prompt_highlighter"):
                    window.main_prompt_highlighter.set_e621_tags(set(boost_tags))
            except Exception as exc:
                debug["error"] = type(exc).__name__
                print(f"[e621] Auto-Boost skipped ({type(exc).__name__})")

    # ── after_wildcard 실행 진입점 (verbatim; _update_debug_window 호출만 제거) ──
    def _execute_e621_after_wildcard(self, context) -> 'PromptContext':
        """after_wildcard hook: 와일드카드 단독 + e621 동시 사용 시에만 작동."""
        if '_e621_source_tags' not in context.metadata:
            return context
        _e621_source = context.metadata.pop('_e621_source_tags')
        _e621_input = list(context.prefix_tags) + _e621_source
        self._run_e621_boost(context, _e621_input, context.main_tags)
        # headless: Qt debug window 없음 — debug 는 context.metadata['e621_debug_info'] 로 렌더됨
        return context

    def _execute_danbooru_weight_after_wildcard(self, context) -> 'PromptContext':
        """after_wildcard hook (priority 15): 와일드카드 단독 + Danbooru Auto-Weight 동시 사용 시
        전개된 prefix_tags에 가중치를 in-place 적용. e621(priority 10) 이후에 실행.
        또한, 조건부 프롬프트 등이 main_tags에 추가한 미처리 태그에도 가중치 적용."""
        if context.metadata.get("_danbooru_weight_finalized"):
            return context
        if '_danbooru_weight_deferred' not in context.metadata:
            # deferred가 아니어도 main_tags 미처리 태그 처리는 수행
            applied = context.metadata.get('_danbooru_weight_applied_tags')
            if applied is not None and context.main_tags:
                self._apply_weight_to_new_main_tags(context, applied)
            self._recontext_tracked(context)
            self._price_variable_plan(context)
            finalize(context, context.metadata.get("_danbooru_weight_settings", {}))
            return context
        context.metadata.pop('_danbooru_weight_deferred')
        if context.prefix_tags:
            # __wildcard__ 전개 결과가 'tag1, tag2, tag3' 형태의 단일 문자열일 수 있음
            # 개별 태그로 분리하여 in-place 교체
            flat_tags = []
            for tag in context.prefix_tags:
                if ',' in tag:
                    flat_tags.extend(split_prompt(tag))
                else:
                    flat_tags.append(tag)
            context.prefix_tags[:] = flat_tags
            print(f"[Danbooru Auto-Weight] after_wildcard: applying to {len(context.prefix_tags)} prefix_tags")
            self._apply_danbooru_auto_weight(
                context.prefix_tags, context, settings=context.metadata.get("_danbooru_weight_settings"),
            )
        # main_tags 미처리 태그에도 가중치 적용
        applied = context.metadata.get('_danbooru_weight_applied_tags')
        if applied is not None and context.main_tags:
            self._apply_weight_to_new_main_tags(context, applied)
        self._recontext_tracked(context)
        self._price_variable_plan(context)
        finalize(context, context.metadata.get("_danbooru_weight_settings", {}))
        return context

    def _apply_weight_to_new_main_tags(self, context, applied_tags: set):
        """main_tags에서 Auto-Weight 미적용 raw 태그를 찾아 가중치 적용.
        이번 생성에서 처리한 태그와 e621 그룹은 스킵."""
        # e621 부스트 태그 수집 — 그룹 래핑 간섭 방지
        e621_tags = set()
        for item in context.metadata.get('e621_boost_tags', []):
            e621_tags.add(item['tag'].replace('_', ' '))

        protected = group_indices(context.main_tags)
        tracked_tokens = {item["rendered"] for item in context.metadata.get("_danbooru_weighted", [])}
        new_tags = []
        for i, tag in enumerate(context.main_tags):
            clean = tag.strip()
            if i in protected or clean in tracked_tokens or clean in e621_tags or clean in applied_tags:
                continue
            new_tags.append(i)
        if not new_tags:
            return
        # 미처리 태그만 추출하여 가중치 적용
        temp_tags = [context.main_tags[i] for i in new_tags]
        print(f"[Danbooru Auto-Weight] after_wildcard: applying to {len(temp_tags)} new main_tags")
        self._apply_danbooru_auto_weight(
            temp_tags, context, min_valid_count=1, target_list="main_tags", target_indices=new_tags,
            settings=context.metadata.get("_danbooru_weight_settings"),
        )
        # 결과를 원래 위치에 반영
        for j, idx in enumerate(new_tags):
            context.main_tags[idx] = temp_tags[j]


def get_headless_prompt_boost_service(app_context: Any) -> "HeadlessPromptBoostService":
    """Return the app-context-cached boost service (created once)."""
    service = getattr(app_context, "headless_prompt_boost_service", None)
    if not isinstance(service, HeadlessPromptBoostService):
        service = HeadlessPromptBoostService(app_context)
        setattr(app_context, "headless_prompt_boost_service", service)
    return service
