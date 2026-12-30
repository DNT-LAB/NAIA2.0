from __future__ import annotations

import re
from typing import Any

from core.conditional.expr_utils import (
    CHAR_IN_RE as _EXPR_CHAR_IN_RE,
    CHAR_ON_RE as _EXPR_CHAR_ON_RE,
    RATING_FUNC_RE as _EXPR_RATING_FUNC_RE,
    has_operator_shape_defect,
    matching_paren as _expr_matching_paren,
    split_by_operator as _expr_split_by_operator,
    split_rules as _expr_split_rules,
    strip_redundant_outer_parens,
)
from core.conditional_prompt_settings import (
    get_conditional_prompt_store,
    normalize_conditional_engine_options,
)
from core.conditional_tag_split import split_tags_bracket_aware


_WEIGHT_NAI_RE = re.compile(r"^\s*[+-]?\d+(?:\.\d+)?::(.*?)\s*::\s*$")
_WEIGHT_WEBUI_RE = re.compile(r"^\((.*):[+-]?\d+(?:\.\d+)?\)$")
# 조건 함수 정규식은 expr_utils 의 단일 정의를 쓴다(편집기 파서와 같은 것). 예전엔 여기만
# 함수명 뒤 공백을 막아서 `rating (g)` 가 편집기에선 함수, 실행에선 일반 태그로 갈렸다.
_RATING_FUNC_RE = _EXPR_RATING_FUNC_RE
_CHAR_IN_RE = _EXPR_CHAR_IN_RE
_CHAR_ON_RE = _EXPR_CHAR_ON_RE
_CHAR_UC_TARGET_RE = re.compile(r"^(char|uc):(\d+|\*)$", re.IGNORECASE)
_FUNC_ACTION_RE = re.compile(r"^([A-Za-z_]\w*)\((.*)\)$")


def _strip_weight_format(text: str) -> str:
    value = str(text or "").strip()
    match = _WEIGHT_NAI_RE.match(value)
    if match:
        return match.group(1).strip()
    match = _WEIGHT_WEBUI_RE.match(value)
    if match:
        return match.group(1).strip()
    return value


_WEIGHT_GROUP_HEAD_RE = re.compile(r"^\s*[+-]?\d+(?:\.\d+)?::")
_WEIGHT_GROUP_TAIL_RE = re.compile(r"\s*::\s*$")


def _strip_group_fragment_weight(text: str) -> str:
    """가중치 묶음 `1.5::a, b::` 을 쉼표로 쪼갠 조각의 앞 `1.5::` · 뒤 `::` 를 뗀다(비교용).

    사용자 제보 2026-09-25: `1.5::from behind, butt crack::` 에서 조건이 `from behind` 를 못 찾았다.
    묶음은 쉼표로 쪼개지면 `1.5::from behind` / `butt crack::` 가 된다 - 온전한 `N::…::` 가 아니라서
    `_strip_weight_format` 이 둘 다 못 벗겼고, **정확히**(`*`·`!`·`~!`) 조건이 묶음 안 태그를 하나도 못 찾았다.
    프롬프트 글은 건드리지 않는다 - 조건이 볼 후보만 늘린다.
    """
    value = str(text or "").strip()
    value = _WEIGHT_GROUP_HEAD_RE.sub("", value, count=1)
    value = _WEIGHT_GROUP_TAIL_RE.sub("", value)
    return value.strip()


def _remove_outer_quotes(text: str) -> str:
    value = str(text or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1].strip()
    return value


def _append_unique(out: list[str], value: str) -> None:
    value = str(value or "").strip()
    if value and value not in out:
        out.append(value)


class HeadlessConditionalRuleEngine:
    """Small PyQt-free evaluator for the legacy conditional prompt DSL."""

    def __init__(self, app_context):
        self.app_context = app_context

    @staticmethod
    def _condition_tag_variants(value: Any) -> list[str]:
        variants: list[str] = []

        def add_variants(candidate: str) -> None:
            candidate = str(candidate or "").strip()
            if not candidate:
                return
            for base in (candidate, candidate.replace(r"\(", "(").replace(r"\)", ")")):
                _append_unique(variants, base)
                raw = _strip_weight_format(base)
                _append_unique(variants, raw)
                if raw.startswith("(") and raw.endswith(")"):
                    _append_unique(variants, raw[1:-1])
                # 가중치 묶음의 맨 앞·맨 뒤 조각(`1.5::a` / `b::`)도 태그 이름으로 본다.
                _append_unique(variants, _strip_group_fragment_weight(base))

        if value is None:
            return variants
        if isinstance(value, (list, tuple, set)):
            for item in value:
                for candidate in HeadlessConditionalRuleEngine._condition_tag_variants(item):
                    _append_unique(variants, candidate)
            return variants
        if not isinstance(value, str):
            return variants
        add_variants(value)
        for tag in split_tags_bracket_aware(value):
            add_variants(tag)
        return variants

    @classmethod
    def _append_condition_tag_value(cls, out: list[str], value: Any) -> None:
        for candidate in cls._condition_tag_variants(value):
            _append_unique(out, candidate)

    @classmethod
    def _append_condition_tag_group_value(cls, out: list[str], value: Any, group: str) -> None:
        cls._append_condition_tag_value(out, value)
        for tag in cls._condition_tag_variants(value):
            lower = tag.lower()
            if group == "artist":
                normalized = tag[1:].strip() if tag.startswith("@") else tag
                if lower.startswith("artist:"):
                    normalized = tag[len("artist:"):].strip()
                elif lower.startswith("@artist:"):
                    normalized = tag[len("@artist:"):].strip()
                for candidate in (
                    normalized,
                    f"artist:{normalized}",
                    f"@{normalized}",
                    f"@artist:{normalized}",
                ):
                    _append_unique(out, candidate)
            elif group == "copyright":
                normalized = tag
                for prefix in ("copyright:", "work_title:", "worktitle:"):
                    if lower.startswith(prefix):
                        normalized = tag[len(prefix):].strip()
                        break
                for candidate in (
                    normalized,
                    f"copyright:{normalized}",
                    f"work_title:{normalized}",
                    f"worktitle:{normalized}",
                ):
                    _append_unique(out, candidate)
            elif group == "character":
                normalized = tag[len("character:"):].strip() if lower.startswith("character:") else tag
                for candidate in (normalized, f"character:{normalized}"):
                    _append_unique(out, candidate)

    def _condition_tag_scope(self, context) -> list[str]:
        tags: list[str] = []
        for item in list(context.prefix_tags) + list(context.main_tags) + list(context.postfix_tags):
            self._append_condition_tag_value(tags, item)
        metadata = getattr(context, "metadata", None) or {}
        for key, group in (
            ("anima_character", "character"),
            ("anima_copyright", "copyright"),
            ("anima_artist", "artist"),
        ):
            self._append_condition_tag_group_value(tags, metadata.get(key), group)
        return tags

    def _rating_from_context(self, context, source: str = "auto") -> str:
        """rating 조회 — future01 `_lookup_rating` 패리티 (source ∈ auto/row/override/bayes).

        auto: override → row 순. bayes: future01에서도 미구현 → 빈 값(조건 실패).
        `rating(x, source=...)` 문법은 기존에 source를 무시하고 항상 auto로 동작했다.
        """
        source = str(source or "auto").strip().lower()
        override_raw = getattr(self.app_context, "rating_override", None)
        override = str(override_raw).strip().lower()[:1] if override_raw else ""
        row = getattr(context, "source_row", None)
        try:
            row_rating = str(row.get("rating", "")).strip().lower()[:1]
        except Exception:
            row_rating = ""
        if source == "override":
            return override
        if source == "row":
            return row_rating
        if source == "bayes":
            return ""
        return override or row_rating

    def _character_frames(self) -> list[dict[str, Any]]:
        try:
            settings = self.app_context._character_settings_cache()
        except Exception:
            return []
        frames = settings.get("character_frames") if isinstance(settings, dict) else []
        return frames if isinstance(frames, list) else []

    def _character_scope(self, index: int, context=None) -> list[str]:
        """`char_in(N, ...)` 이 볼 캐릭터 프롬프트 태그들.

        ⚠️ **전개 후 값을 봐야 한다.** 예전에는 `_character_frames()`(= 사용자가
        타이핑한 원문)만 읽어서, 캐릭터 칸에 `__charname__` 을 넣으면 조건이 토큰
        문자열을 보고 절대 안 맞았다. 정작 동작(`char_replace`)은 전개본을 보므로
        **조건만 원문을 보는 비대칭**이 생겼다(실측: 직접 입력 `B` 는 발화,
        `__wc__`->`B` 는 미발화).

        `_character_active(index, context)` 가 이미 쓰는 것과 같은 방식이다 -
        context 의 조건부 슬롯을 우선하고, 없으면 pristine 프레임으로 폴백.

        ⚠️ **여기서 와일드카드를 새로 전개하지 마라.** 이 함수는 순수 읽기다.
        전개 책임은 `_store_character_overrides` 의 `_expand_slot_field` 에 있고,
        조건 평가 시점에 또 전개하면 순차(`__*wc__`)·옵저버(`$m:s`) 카운터를
        헛소비한다(트랩 문서 불변식 3).

        비활성 슬롯은 `_character_slots` 가 프레임 원문 그대로 두므로 폴백 경로와
        결과가 같다 - 비활성은 페이로드에 안 나가니 전개하면 안 되는 게 맞다.
        """
        tags: list[str] = []
        if context is not None:
            try:
                slots = self._character_slots(context)
            except Exception:
                slots = []
            if 0 <= index < len(slots) and isinstance(slots[index], dict):
                self._append_condition_tag_value(tags, slots[index].get("prompt"))
                return tags
        frames = self._character_frames()
        if index < 0 or index >= len(frames) or not isinstance(frames[index], dict):
            return []
        self._append_condition_tag_value(tags, frames[index].get("prompt"))
        return tags

    def _character_active(self, index: int, context=None) -> bool:
        # 같은 런에서 앞선 룰의 char_set이 남긴 조건부 슬롯 상태를 우선한다 — desktop은
        # char_set이 위젯 체크박스를 즉시 토글해 이후 char_on이 그 효과를 봤다(패리티).
        # context가 없거나(슬롯 빌드 시점) 조건부 슬롯이 없으면 pristine 프레임 기준.
        if context is not None:
            metadata = getattr(context, "metadata", None)
            if isinstance(metadata, dict):
                slots = metadata.get("_conditional_character_slots")
                if isinstance(slots, list) and 0 <= index < len(slots) and isinstance(slots[index], dict):
                    return bool(slots[index].get("active"))
        frames = self._character_frames()
        if index < 0 or index >= len(frames) or not isinstance(frames[index], dict):
            return False
        frame = frames[index]
        # ⚠️ 끈 슬롯(`is_muted`)은 활성 무리에 남아 있어도 **꺼진 것**이다.
        #    예전에는 `is_enabled or slot_state == active` 였는데, 이제
        #    `is_enabled` 가 mute 까지 접은 파생값이라 그 OR 이 mute 를 되살린다.
        #    옛 저장본(정규화 전 프레임)에는 `is_enabled` 가 없을 수 있어
        #    slot_state 폴백은 남기되, mute 는 어느 쪽이든 이긴다.
        if bool(frame.get("is_muted")):
            return False
        if "is_enabled" in frame:
            return bool(frame.get("is_enabled"))
        return str(frame.get("slot_state") or "").lower() == "active"

    @staticmethod
    def _parse_char_uc_target(target: str) -> tuple[str, int | str] | None:
        match = _CHAR_UC_TARGET_RE.match(str(target or "").strip())
        if not match:
            return None
        kind = match.group(1).lower()
        raw_index = match.group(2)
        if raw_index == "*":
            return kind, "*"
        index = int(raw_index)
        if index < 1:
            return None
        return kind, index - 1

    @classmethod
    def _is_char_uc_target(cls, target: str) -> bool:
        return cls._parse_char_uc_target(target) is not None

    def _character_slots(self, context) -> list[dict[str, Any]]:
        metadata = getattr(context, "metadata", None)
        if isinstance(metadata, dict):
            existing = metadata.get("_conditional_character_slots")
            if isinstance(existing, list):
                return [dict(slot) for slot in existing if isinstance(slot, dict)]

        frames = self._character_frames()
        settings = getattr(context, "settings", None) or {}
        settings_chars = list(settings.get("characters") or []) if isinstance(settings, dict) else []
        settings_ucs = list(settings.get("uc") or []) if isinstance(settings, dict) else []
        settings_character_ids = (
            [str(cid) for cid in settings.get("character_ids") or []]
            if isinstance(settings, dict)
            else []
        )
        # Ground active slots by STABLE UUID only when the id vector is trustworthy:
        # aligned 1:1 with the character values, all non-empty, and unique. A partial,
        # duplicate, or empty id list would silently mis-bind slots (Codex review), so
        # fall back to the legacy all-positional grounding (empty map) in that case.
        _ids_valid = (
            len(settings_character_ids) == len(settings_chars)
            and all(settings_character_ids)
            and len(set(settings_character_ids)) == len(settings_character_ids)
        )
        id_to_index = (
            {cid: index for index, cid in enumerate(settings_character_ids)}
            if _ids_valid
            else {}
        )
        slots: list[dict[str, Any]] = []

        if frames:
            active_position = 0
            for index, frame in enumerate(frames):
                frame = frame if isinstance(frame, dict) else {}
                active = self._character_active(index)
                prompt = str(frame.get("prompt") or "")
                uc = str(frame.get("uc") or "")
                if active:
                    frame_uuid = str(frame.get("uuid") or "")
                    grounded_position = id_to_index.get(frame_uuid, active_position)
                    if grounded_position < len(settings_chars):
                        prompt = str(settings_chars[grounded_position] or "")
                    if grounded_position < len(settings_ucs):
                        uc = str(settings_ucs[grounded_position] or "")
                    active_position += 1
                slots.append({"prompt": prompt, "uc": uc, "active": active})
            return slots

        total = max(len(settings_chars), len(settings_ucs))
        for index in range(total):
            prompt = str(settings_chars[index] or "") if index < len(settings_chars) else ""
            uc = str(settings_ucs[index] or "") if index < len(settings_ucs) else ""
            slots.append({"prompt": prompt, "uc": uc, "active": bool(prompt.strip())})
        return slots

    @staticmethod
    def _record_negative_op(context, tags: list[str], *, op: str) -> None:
        """neg 타겟 조작을 per-run 메타데이터에 기록한다.

        desktop(future01)은 네거티브 위젯을 직접 수정/스냅샷 복원했지만 헤드리스에는
        위젯이 없다. 대신 PromptContext.metadata에 순서 보존 op 리스트로 기록하면
        complete_prompt_run이 런 레코드로 승계하고, HeadlessGenerationService가 생성
        시점에 prompt_run 바인딩으로 병합한다(모든 생성 경로의 단일 합류점).

        동일 (op, tags) 재기록은 무시 — max_passes 반복에서 같은 룰이 다시 매칭돼도
        중복 op가 쌓이지 않는다(apply()의 오실레이션 스냅샷은 prefix/main/postfix만
        보므로 종료 판정을 바꾸지 않고 여기서 멱등 처리한다).
        """
        cleaned = [str(tag).strip() for tag in (tags or []) if str(tag).strip()]
        if not cleaned:
            # future01 `_write_negative_target` 패리티: 빈 태그 리스트는 op 무관 no-op
            # (`neg=`가 네거티브를 통째로 지우는 사고 방지).
            return
        metadata = getattr(context, "metadata", None)
        if not isinstance(metadata, dict):
            context.metadata = {}
            metadata = context.metadata
        ops = metadata.setdefault("conditional_negative_ops", [])
        if not isinstance(ops, list):
            return
        entry = {"op": str(op), "tags": cleaned}
        if entry not in ops:
            ops.append(entry)

    @staticmethod
    def _record_unsupported_target(context, target: str) -> None:
        """future01 패리티: global_uc는 런타임 저장소 미확정 스텁 — 문법은 수용하되
        조용한 오파싱(insert no-op) 대신 메타데이터에 미지원 기록만 남긴다."""
        metadata = getattr(context, "metadata", None)
        if not isinstance(metadata, dict):
            return
        skips = metadata.setdefault("conditional_unsupported_targets", [])
        if isinstance(skips, list) and target not in skips:
            skips.append(target)

    @staticmethod
    def _record_character_skip(context, target: str, reason: str) -> None:
        metadata = getattr(context, "metadata", None)
        if not isinstance(metadata, dict):
            return
        skips = metadata.setdefault("conditional_character_skips", [])
        if isinstance(skips, list):
            skips.append({"target": target, "reason": reason})

    def _store_character_overrides(self, context, slots: list[dict[str, Any]]) -> None:
        settings = getattr(context, "settings", None)
        if not isinstance(settings, dict):
            context.settings = {}
            settings = context.settings
        metadata = getattr(context, "metadata", None)
        if not isinstance(metadata, dict):
            context.metadata = {}
            metadata = context.metadata

        # 슬롯 베이스에 직접 입력된 와일드카드(__wc__/<a|b>/$wc) 확장. 조건부 훅은
        # after_wildcard(유일한 확장 패스 이후)에 실행되므로, 여기서 확장하지 않으면 이
        # override가 그대로 페이로드로 나가 직접 입력 토큰이 리터럴로 남는다(조건부가 *주입*한
        # 태그는 _expand_action_tags로 이미 확장됨 — 직접 입력 베이스만 누락되던 회귀:
        # "조건부는 개봉, 직접 입력은 미개봉").
        # ★정상 캐릭터 경로의 SSOT 전개기 `_expand_character_text`를 *그대로 재사용*한다 —
        # 과거 override가 정상 경로의 전개를 표면별로 *재구현*하다 발산해 회귀한 클래스라,
        # 같은 함수를 호출해 동치를 구조적으로 보장한다. 와일드카드가 빈 옵션을 고르면(`<keep|>`
        # 빈 가지 등) 정상 경로처럼 빈 결과를 그대로 써(원문 토큰 미잔존) 리터럴 누출 + 후속
        # store의 시퀀스 카운터 재전진을 막는다. 매니저 없음/예외 → 원문 보존(전개 미실행=불변).
        from core.character_settings import character_text_is_blank, expand_whole_character_text
        processor = None
        _manager = getattr(self.app_context, "wildcard_manager", None)
        if _manager is not None:
            try:
                from core.wildcard_processor import WildcardProcessor
                processor = WildcardProcessor(_manager)
            except Exception:
                processor = None

        def _expand_slot_field(slot, field):
            raw = str(slot.get(field) or "").strip()
            if not raw or not (("__" in raw) or ("<" in raw) or ("$" in raw)):
                return raw
            if processor is None:
                return raw
            try:
                # 슬롯 전개와 같은 순서로(Connect 마커가 두 쌍이어도 같은 토막이 나오게 - Codex 2026-10-11 3차).
                value = expand_whole_character_text(raw, processor, context)
            except Exception:
                return raw  # 전개 실패 → 콘텐츠 손실 방지(원문 보존, 카운터는 이미 진행분만)
            slot[field] = value  # write-back(빈 결과 포함): 반복 store 시 같은 토큰 재확장 방지
            return value

        characters: list[str] = []
        ucs: list[str] = []
        for slot in slots:
            # 확장은 *실제 페이로드에 나갈 슬롯*(active + 비어있지 않은 prompt)에 한해 수행한다.
            # 비활성/빈 프롬프트 슬롯까지 확장하면 __*wc__(순차)·$m:s(옵저버)가 메인 프롬프트와
            # 공유하는 카운터를 헛소비해 시퀀스가 어긋난다(Codex 리뷰 지적). 정상 캐릭터 경로
            # (active_character_frames → _expand_character_text)의 필터-후-확장 순서와 일치.
            # ⚠️ `character_settings._conditional_slot_mask` 와 **같은 필터**다(주석뿐인 프롬프트 = 빈 프롬프트).
            if not slot.get("active") or character_text_is_blank(slot.get("prompt")):
                continue
            prompt = _expand_slot_field(slot, "prompt")
            if not prompt:
                continue
            characters.append(prompt)
            ucs.append(_expand_slot_field(slot, "uc"))

        settings["characters"] = characters
        settings["uc"] = ucs
        metadata["_conditional_character_slots"] = [dict(slot) for slot in slots]
        metadata["conditional_character_overrides"] = {
            "characters": characters,
            "uc": ucs,
        }

    def _write_char_uc_target(
        self,
        context,
        target: str,
        tags: list[str],
        *,
        op: str,
    ) -> None:
        parsed = self._parse_char_uc_target(target)
        if parsed is None:
            return
        slots = self._character_slots(context)
        if not slots:
            self._record_character_skip(context, target, "no character slots")
            return
        kind, index = parsed
        if index == "*":
            indices = [slot_index for slot_index, slot in enumerate(slots) if slot.get("active")]
            if not indices:
                self._record_character_skip(context, target, "no active character slots")
                return
        elif isinstance(index, int) and 0 <= index < len(slots):
            if not slots[index].get("active"):
                # In-range but inactive/cold: _store_character_overrides only emits
                # active slots, so the write would be silently dropped — record a skip
                # so the bug [2] hardening toast surfaces it.
                self._record_character_skip(context, target, f"slot {int(index) + 1} inactive")
                return
            indices = [index]
        else:
            self._record_character_skip(context, target, f"index {int(index) + 1} missing")
            return

        text = ", ".join(str(tag).strip() for tag in tags if str(tag).strip())
        if op == "append" and not text:
            return
        field = "prompt" if kind == "char" else "uc"
        for slot_index in indices:
            current = str(slots[slot_index].get(field) or "").strip()
            if op == "append" and current and text:
                slots[slot_index][field] = f"{current}, {text}"
            elif op in {"append", "set"}:
                slots[slot_index][field] = text
        self._store_character_overrides(context, slots)

    def _execute_char_set(self, context, char_index: int, state: str) -> None:
        slots = self._character_slots(context)
        if char_index < 0 or char_index >= len(slots):
            self._record_character_skip(context, f"char_set({char_index + 1})", "index missing")
            return
        slots[char_index]["active"] = state == "enabled"
        self._store_character_overrides(context, slots)

    def _execute_char_replace(self, context, char_index: int, old_tag: str, new_tag: str) -> None:
        slots = self._character_slots(context)
        if char_index < 0 or char_index >= len(slots):
            self._record_character_skip(context, f"char_replace({char_index + 1})", "index missing")
            return
        tags = [tag.strip() for tag in split_tags_bracket_aware(str(slots[char_index].get("prompt") or "")) if tag.strip()]
        old_value = str(old_tag or "").strip()
        # Expand wildcard tokens in the replacement, mirroring _execute_action's other
        # branches: the conditional hook runs at 'after_wildcard' (after the only expansion
        # pass), so char_replace(N, old, __wc__) would otherwise emit the literal token.
        # Guarded/exception-safe; plain tags pass through unchanged.
        expanded = self._expand_action_tags(context, [new_tag])
        new_value = ", ".join(str(tag).strip() for tag in expanded if str(tag).strip()) or str(new_tag or "").strip()
        replaced = False
        for index, tag in enumerate(tags):
            if tag == old_value or _strip_weight_format(tag) == old_value:
                tags[index] = new_value
                replaced = True
        if not replaced:
            self._record_character_skip(context, f"char_replace({char_index + 1})", "tag missing")
            return
        slots[char_index]["prompt"] = ", ".join(tag for tag in tags if tag)
        self._store_character_overrides(context, slots)

    # 괄호 스캐너는 core/conditional/expr_utils 의 단일 구현에 위임한다. 린터·마이그레이션이
    # 같은 함수를 쓰게 해서 "조건 파서가 둘"인 상태가 다시 생기지 않게 한다.
    _matching_paren = staticmethod(_expr_matching_paren)
    _split_by_operator = staticmethod(_expr_split_by_operator)

    def _evaluate_logical_expression(self, expression: str, tags: list[str], context,
                                     legacy_order: bool | None = None) -> bool:
        """논리식 평가. 기본은 표준 우선순위(`&` 가 `|` 보다 강함).

        이전 구현은 `&` 를 먼저 최상위 분할해 `a|b&c` 를 `(a|b)&c` 로 계산했다(표준과 반대).
        New Editor 의 v2 파서는 표준대로 그려서 화면과 실행이 갈렸다. 잘 형성된 식은 저장
        스키마 마이그레이션(`migrate_rules_text`)이 명시적 괄호를 넣어 구 의미를 보존한다.

        ``legacy_order`` — **모양이 깨진 식**(`a|&b`)은 구 순서로 평가한다. 구 런타임은 그런
        식에서 `a|` 같은 *연산자를 품은 리터럴 잎*을 남겼는데, 표준 순서는 최상위 `|` 를 반드시
        쪼개므로 그 잎을 표현할 문법이 없다 → 괄호 삽입으로는 의미를 보존할 수 없다. 그래서
        텍스트가 아니라 여기서 옛 순서로 되돌려 기존 출력을 지킨다. 린터가 `cond.operator_shape`
        경고로 사용자에게 고치라고 알린다.
        """
        expression = strip_redundant_outer_parens(expression)
        if not expression:
            return True
        if legacy_order is None:
            legacy_order = has_operator_shape_defect(expression)

        if legacy_order:
            and_parts = self._split_by_operator(expression, "&")
            if len(and_parts) > 1:
                return all(self._evaluate_logical_expression(part, tags, context, True)
                           for part in and_parts)
            or_parts = self._split_by_operator(expression, "|")
            if len(or_parts) > 1:
                return any(self._evaluate_logical_expression(part, tags, context, True)
                           for part in or_parts)
            return self._evaluate_single_condition(expression, tags, context)

        or_parts = self._split_by_operator(expression, "|")
        if len(or_parts) > 1:
            return any(self._evaluate_logical_expression(part, tags, context, False)
                       for part in or_parts)
        and_parts = self._split_by_operator(expression, "&")
        if len(and_parts) > 1:
            return all(self._evaluate_logical_expression(part, tags, context, False)
                       for part in and_parts)
        return self._evaluate_single_condition(expression, tags, context)

    def _evaluate_single_condition(self, condition: str, tags: list[str], context) -> bool:
        condition = _remove_outer_quotes(condition)
        rating_match = _RATING_FUNC_RE.match(condition)
        if rating_match:
            negated = rating_match.group(1) == "~"
            expected = rating_match.group(2).lower()
            source = str(rating_match.group(3) or "auto").strip()
            matched = self._rating_from_context(context, source) == expected
            return not matched if negated else matched
        char_in_match = _CHAR_IN_RE.match(condition)
        if char_in_match:
            negated = char_in_match.group(1) == "~"
            index = int(char_in_match.group(2)) - 1
            matched = self._evaluate_logical_expression(
                char_in_match.group(3), self._character_scope(index, context), context)
            return not matched if negated else matched
        char_on_match = _CHAR_ON_RE.match(condition)
        if char_on_match:
            negated = char_on_match.group(1) == "~"
            index = int(char_on_match.group(2)) - 1
            matched = self._character_active(index, context)
            return not matched if negated else matched

        if condition in {"e", "q", "s", "g"}:
            return self._rating_from_context(context) == condition
        if condition in {"~e", "~q", "~s", "~g"}:
            return self._rating_from_context(context) != condition[1:]

        if condition.startswith("~!"):
            needles = self._condition_tag_variants(condition[2:].strip())
            return not any(needle in tags for needle in needles)
        if condition.startswith("~"):
            needles = self._condition_tag_variants(condition[1:].strip())
            return not any(needle in tag for needle in needles for tag in tags)
        if condition.startswith("!"):
            needles = self._condition_tag_variants(condition[1:].strip())
            return any(needle in tags for needle in needles)
        if condition.startswith("*"):
            # `*tag` = exact: 태그 리스트의 한 원소와 정확히 일치해야 한다. 이는 부정형
            # `~!`(not exact, `needle in tags`)의 양의 짝이어야 하므로 동일한 원소 멤버십을
            # 쓴다. (이전엔 substring을 써서 `*`/`~!`가 서로 역이 아니었다 — 사용자 버그.)
            needles = self._condition_tag_variants(condition[1:].strip())
            return any(needle in tags for needle in needles)
        # 접두사 없는 `tag` = contains(부분 문자열): 부정형 `~`(not contains, substring)의 양의
        # 짝. 이전엔 exact(`needle in tags`)였어서 `tag`와 `~tag`가 서로 역이 아니었다 →
        # `(a & ~b)`류에서 양/음 조건이 비대칭으로 동작(사용자 버그 리포트).
        needles = self._condition_tag_variants(condition)
        return any(needle in tag for needle in needles for tag in tags)

    def _parse_tag_list(self, tag_text: str) -> list[str]:
        tag_text = _remove_outer_quotes(tag_text)
        if "^" in tag_text:
            tags = [tag.strip() for tag in tag_text.split("^") if tag.strip()]
        else:
            tags = [tag.strip() for tag in split_tags_bracket_aware(tag_text) if tag.strip()]
        return [_remove_outer_quotes(tag) for tag in tags]

    @staticmethod
    def _flatten_tag_elements(tags: list[str]) -> list[str]:
        flattened: list[str] = []
        for tag in tags or []:
            for part in split_tags_bracket_aware(str(tag)):
                part = part.strip()
                if part:
                    flattened.append(part)
        return flattened

    def _split_rules_with_quotes(self, rules_text: str) -> list[str]:
        """규칙 분할. 구현은 `core.conditional.expr_utils.split_rules` 하나뿐이다.

        Rules are separated by a top-level comma OR newline, and only where the next
        non-whitespace char starts a new rule. 실행은 `#` 규칙을 버리므로
        `keep_disabled=False`. New Editor 파서는 같은 함수를 `True` 로 부른다 — 예전엔
        그쪽이 쉼표만 보고 잘라 같은 텍스트를 다르게 읽었다.
        """
        return _expr_split_rules(rules_text, keep_disabled=False)

    def _parse_rule(self, rule_text: str) -> dict[str, Any] | None:
        rule_text = str(rule_text or "").strip()
        if not rule_text.startswith("("):
            return None
        end = self._matching_paren(rule_text, 0)
        if end < 0 or end + 1 >= len(rule_text) or rule_text[end + 1] != ":":
            return None
        action = self._parse_action(rule_text[end + 2:].strip())
        if not action:
            return None
        return {"condition": rule_text[1:end].strip(), "action": action, "original": rule_text}

    def _parse_rules(self, rules_text: str) -> list[dict[str, Any]]:
        rules: list[dict[str, Any]] = []
        for part in self._split_rules_with_quotes(rules_text):
            rule = self._parse_rule(part)
            if rule is not None:
                rules.append(rule)
        return rules

    def _try_parse_func_action(self, action_text: str) -> dict[str, Any] | None:
        match = _FUNC_ACTION_RE.match(action_text)
        if not match:
            return None
        func_name = match.group(1)
        args_text = match.group(2).strip()
        args = [arg.strip() for arg in split_tags_bracket_aware(args_text)] if args_text else []
        if func_name == "char_set" and len(args) == 2:
            try:
                char_index = int(args[0]) - 1
            except ValueError:
                return None
            state = args[1].lower()
            if state not in {"enabled", "disabled"}:
                return None
            return {"type": "func_char_set", "char_index": char_index, "state": state}
        if func_name == "char_replace" and len(args) == 3:
            try:
                char_index = int(args[0]) - 1
            except ValueError:
                return None
            return {
                "type": "func_char_replace",
                "char_index": char_index,
                "old_tag": args[1],
                "new_tag": args[2],
            }
        return None

    # future01 패리티: prefix/main/postfix 외에 neg(메인 네거티브)·global_uc(스텁)도
    # 고정 타겟이다. 누락 시 `neg+=x`가 "태그 'neg' 뒤 삽입"(insert)으로 오파싱되어
    # silent no-op — 사용자 버그 "조건부 네거티브 작동 안 함"의 근본 원인.
    _FIXED_LIST_TARGETS = frozenset({"prefix", "main", "postfix", "neg", "global_uc"})

    def _parse_action(self, action_text: str) -> dict[str, Any] | None:
        action_text = _remove_outer_quotes(action_text)
        func_action = self._try_parse_func_action(action_text)
        if func_action is not None:
            return func_action
        if "+=" in action_text:
            target, value = action_text.split("+=", 1)
            tags = self._parse_tag_list(value)
            target = target.strip()
            return {
                "type": "append_to_list" if target in self._FIXED_LIST_TARGETS or self._is_char_uc_target(target) else "insert",
                "target": target,
                "tags": tags,
            }
        if "+:" in action_text:
            target, _sep, value = action_text.partition("+:")
            target = target.strip()
            if target not in self._FIXED_LIST_TARGETS and not self._is_char_uc_target(target):
                value = action_text.replace("+:", "", 1)
                target = "main"
            return {"type": "append_to_list", "target": target, "tags": self._parse_tag_list(value)}
        if "=" in action_text:
            old, value = action_text.split("=", 1)
            target = old.strip()
            if target == "neg":
                # future01 `_execute_replace_action`: old_tag == 'neg' → 네거티브 전체 교체.
                return {"type": "set_negative", "tags": self._parse_tag_list(value)}
            if target == "global_uc":
                return {"type": "skip_global_uc"}
            if self._is_char_uc_target(target):
                return {"type": "set_character_target", "target": target, "tags": self._parse_tag_list(value)}
            return {"type": "replace", "old": old.strip(), "tags": self._parse_tag_list(value)}
        return None

    @staticmethod
    def _target_list(prefix_tags: list[str], main_tags: list[str], postfix_tags: list[str], target: str) -> list[str]:
        if target == "prefix":
            return prefix_tags
        if target == "postfix":
            return postfix_tags
        return main_tags

    @staticmethod
    def _tag_matches_action_target(tag: str, target: str) -> bool:
        """조건부 액션의 대상 태그를 찾는다. **가중치는 벗겨 놓고 본다.**

        사용자 제보 2026-08-30: "Danbooru Auto-Weight 로 가중치가 씌워지면 조건부의
        `old=new` 가 작동을 안 한다."

        ⚠️ 원인은 **파이프라인 순서**다. Auto-Weight 는 `post_processing`(3단계)에서
           태그를 `0.8::solo ::` 로 바꿔 놓고, 조건부는 `after_wildcard`(5단계)에서
           돈다 - 그때는 이미 원래 글자가 아니다. 완전일치가 영영 안 맞았다
           (실측: `'0.8::solo ::' == 'solo'` -> False).

        ⚠️ **양쪽 다 벗긴다.** 사용자가 규칙에 `0.8::solo ::` 처럼 가중치째 적어
           둘 수도 있는데, 한쪽만 벗기면 그 경우가 거꾸로 안 맞는다.
        ⚠️ 부분일치(`*solo`)는 원래도 우연히 맞았지만(가중치 문자열 안에 이름이
           들어 있어서), 벗긴 뒤에 보면 `*0.8` 같은 것이 엉뚱한 태그를 집지 않는다.
        """
        from core.reference_inset_service import strip_nai_weight_for_match

        bare_tag = strip_nai_weight_for_match(str(tag))
        if target.startswith("*"):
            needle = strip_nai_weight_for_match(target[1:].strip())
            return bool(needle) and needle in bare_tag
        return bare_tag == strip_nai_weight_for_match(target)

    def _expand_action_tags(self, context, raw_tags) -> list[str]:
        """Expand wildcard tokens (__wc__/<a|b>/$wc) in tags an action injects.

        Only the action's freshly-authored tags are expanded — pre-existing prefix/
        main/postfix tags are never re-expanded (that would re-roll random wildcards
        and advance sequential/dependent counters). Plain tags pass through unchanged.
        """
        tags = [str(tag) for tag in (raw_tags or []) if str(tag).strip()]
        if not tags:
            return tags
        if not any(("__" in tag) or ("<" in tag) or tag.lstrip().startswith("$") for tag in tags):
            return tags
        manager = getattr(self.app_context, "wildcard_manager", None)
        if manager is None:
            return tags
        try:
            from core.wildcard_processor import WildcardProcessor

            expanded = WildcardProcessor(manager).expand_tags(list(tags), context)
            cleaned = [str(tag) for tag in expanded if str(tag).strip()]
            return cleaned or tags
        except Exception:
            return tags

    def _execute_action(
        self,
        context,
        action: dict[str, Any],
        prefix_tags: list[str],
        main_tags: list[str],
        postfix_tags: list[str],
    ) -> tuple[list[str], list[str], list[str]]:
        action_type = action.get("type")
        # neg 타겟은 한 apply() 안에서 룰(파싱된 액션 객체)당 1회만 기록한다.
        # max_passes>1에서 같은 룰이 재매칭되면 와일드카드가 pass마다 다른 값으로
        # 재전개되어 (op, tags) 멱등화를 비껴가 hidden negative가 과잉 적용되고
        # 순차 카운터도 추가 소비된다(Codex 리뷰 High) — 전개 전에 끊는다.
        # 액션 객체는 apply()마다 새로 파싱되므로 런 간 누출은 없다.
        if action_type == "set_negative" or (
            action_type == "append_to_list" and str(action.get("target") or "") == "neg"
        ):
            if action.get("_neg_recorded"):
                return prefix_tags, main_tags, postfix_tags
            action["_neg_recorded"] = True
        # Expand wildcard tokens (__wc__/<a|b>/$wc) in the tags this action injects.
        # The conditional hook runs at 'after_wildcard' (after the only expansion step),
        # so action-authored wildcards would otherwise survive raw into the prompt.
        # Scoped to the action's NEW tags only — never re-expands pre-existing list tags.
        action_tags = self._expand_action_tags(context, action.get("tags"))
        if action_type == "append_to_list":
            target = str(action.get("target") or "main")
            if target == "neg":
                self._record_negative_op(context, list(action_tags), op="append")
            elif target == "global_uc":
                self._record_unsupported_target(context, "global_uc")
            elif self._is_char_uc_target(target):
                self._write_char_uc_target(context, target, list(action_tags), op="append")
            else:
                self._target_list(prefix_tags, main_tags, postfix_tags, target).extend(list(action_tags))
        elif action_type == "insert":
            target = str(action.get("target") or "")
            tags = list(action_tags)
            for tag_list in (prefix_tags, main_tags, postfix_tags):
                for index, tag in enumerate(tag_list):
                    if self._tag_matches_action_target(str(tag), target):
                        tag_list[index + 1:index + 1] = tags
                        return prefix_tags, main_tags, postfix_tags
        elif action_type == "replace":
            target = str(action.get("old") or "")
            replacements = list(action_tags)
            for tag_list in (prefix_tags, main_tags, postfix_tags):
                index = 0
                while index < len(tag_list):
                    if self._tag_matches_action_target(str(tag_list[index]), target):
                        tag_list[index:index + 1] = replacements
                        index += len(replacements)
                    else:
                        index += 1
        elif action_type == "set_negative":
            self._record_negative_op(context, list(action_tags), op="set")
        elif action_type == "skip_global_uc":
            self._record_unsupported_target(context, "global_uc")
        elif action_type == "set_character_target":
            self._write_char_uc_target(
                context,
                str(action.get("target") or ""),
                list(action_tags),
                op="set",
            )
        elif action_type == "func_char_set":
            self._execute_char_set(
                context,
                int(action.get("char_index") or 0),
                str(action.get("state") or "enabled"),
            )
        elif action_type == "func_char_replace":
            self._execute_char_replace(
                context,
                int(action.get("char_index") or 0),
                str(action.get("old_tag") or ""),
                str(action.get("new_tag") or ""),
            )
        return prefix_tags, main_tags, postfix_tags

    # ── Test Rules / Simulation: 규칙 하나가 바꾼 것 ─────────────────────────────
    def _simulation_snapshot(self, context, prefix_tags, main_tags, postfix_tags) -> dict[str, Any]:
        metadata = getattr(context, "metadata", None) or {}
        try:
            slots = self._character_slots(context)   # 읽기만 한다(캐시가 없으면 새로 셈)
        except Exception:
            slots = []
        return {
            "prefix": list(prefix_tags),
            "main": list(main_tags),
            "postfix": list(postfix_tags),
            "neg_ops": [dict(op) for op in (metadata.get("conditional_negative_ops") or []) if isinstance(op, dict)],
            "slots": [dict(slot) for slot in slots],
        }

    @staticmethod
    def _ordered_delta(before: list[str], after: list[str]) -> tuple[list[str], list[str]]:
        """순서를 지킨 다중집합 차이 - (더해진 것, 빠진 것)."""
        from collections import Counter

        def _minus(left: list[str], right: list[str]) -> list[str]:
            remaining = Counter(right)
            out = []
            for tag in left:
                if remaining[tag] > 0:
                    remaining[tag] -= 1
                else:
                    out.append(tag)
            return out

        return _minus(after, before), _minus(before, after)

    @classmethod
    def _simulation_changes(cls, before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
        changes: list[dict[str, Any]] = []
        for where in ("prefix", "main", "postfix"):
            added, removed = cls._ordered_delta(before[where], after[where])
            if added or removed:
                changes.append({"where": where, "added": added, "removed": removed})
        for op in after["neg_ops"][len(before["neg_ops"]):]:
            changes.append({"where": "neg", "op": str(op.get("op") or "append"),
                            "added": list(op.get("tags") or []), "removed": []})
        for index in range(max(len(before["slots"]), len(after["slots"]))):
            old = before["slots"][index] if index < len(before["slots"]) else {}
            new = after["slots"][index] if index < len(after["slots"]) else {}
            for field, where in (("prompt", f"char:{index + 1}"), ("uc", f"uc:{index + 1}")):
                added, removed = cls._ordered_delta(split_tags_bracket_aware(str(old.get(field) or "")),
                                                    split_tags_bracket_aware(str(new.get(field) or "")))
                if added or removed:
                    changes.append({"where": where, "added": added, "removed": removed})
            if bool(old.get("active")) != bool(new.get("active")):
                changes.append({"where": f"char:{index + 1}", "active": bool(new.get("active")),
                                "added": [], "removed": []})
        return changes

    def apply(
        self,
        context,
        rules_text: str,
        *,
        max_passes: int = 1,
        stop_on_match: bool = False,
        negative_only: bool = False,
    ):
        rules = self._parse_rules(rules_text)
        if not rules:
            return context
        prefix_tags = self._flatten_tag_elements(context.prefix_tags)
        main_tags = self._flatten_tag_elements(context.main_tags)
        postfix_tags = self._flatten_tag_elements(context.postfix_tags)
        seen: set[tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = set()

        for _pass_index in range(max(1, int(max_passes or 1))):
            matched = False
            scope_context = context
            scope_context.prefix_tags = prefix_tags
            scope_context.main_tags = main_tags
            scope_context.postfix_tags = postfix_tags
            scope = self._condition_tag_scope(scope_context)
            for rule in rules:
                if self._evaluate_logical_expression(str(rule["condition"]), scope, scope_context):
                    recorder = getattr(self.app_context, "session_cond_simulate", None)
                    if isinstance(recorder, list):
                        recorder.append(str(rule.get("original") or ""))
                    # Test Rules / Simulation 창이 '규칙마다 무엇을 바꿨나' 를 그린다 - **테스트 때만** 기록한다
                    # (실제 생성 경로는 이 목록이 없어 스냅숏을 뜨지 않는다).
                    steps = getattr(self.app_context, "session_cond_simulate_steps", None)
                    before = (self._simulation_snapshot(scope_context, prefix_tags, main_tags, postfix_tags)
                              if isinstance(steps, list) else None)
                    action = rule["action"]
                    is_negative = action.get("type") == "set_negative" or (
                        action.get("type") == "append_to_list" and action.get("target") == "neg"
                    )
                    if not negative_only or is_negative:
                        prefix_tags, main_tags, postfix_tags = self._execute_action(
                            scope_context, action, prefix_tags, main_tags, postfix_tags,
                        )
                    if before is not None:
                        after = self._simulation_snapshot(scope_context, prefix_tags, main_tags, postfix_tags)
                        steps.append({
                            "pass": _pass_index + 1,
                            "rule": str(rule.get("original") or ""),
                            "condition": str(rule.get("condition") or ""),
                            "changes": self._simulation_changes(before, after),
                        })
                    matched = True
                    if stop_on_match:
                        break
                    scope_context.prefix_tags = prefix_tags
                    scope_context.main_tags = main_tags
                    scope_context.postfix_tags = postfix_tags
                    scope = self._condition_tag_scope(scope_context)
            snapshot = (tuple(prefix_tags), tuple(main_tags), tuple(postfix_tags))
            if not matched or snapshot in seen:
                break
            seen.add(snapshot)

        context.prefix_tags = prefix_tags
        context.main_tags = main_tags
        context.postfix_tags = postfix_tags
        return context


class ConditionalPromptHeadlessHook:
    """Deferred WebSession hook for the conditional prompt module."""

    def __init__(self, app_context):
        self.app_context = app_context
        self._store = get_conditional_prompt_store(app_context)

    def get_title(self) -> str:
        return "Conditional Prompt"

    def get_pipeline_hook_info(self) -> dict[str, Any]:
        return {
            "target_pipeline": "PromptProcessor",
            "hook_point": "after_wildcard",
            "priority": 2,
        }

    def _session_override(self) -> dict[str, Any] | None:
        override = getattr(self.app_context, "session_cond_override", None)
        return override if isinstance(override, dict) else None

    def _active_settings(self, mode: str | None = None) -> dict[str, Any] | None:
        override = self._session_override()
        if override is not None:
            if not override.get("enabled"):
                return None
            rules = str(override.get("rules") or "").strip()
            if not rules:
                return None
            return {
                "enabled": True,
                "rules": rules,
                "rules_v2": rules,
                "editor_mode": "v2",
                "engine_options": normalize_conditional_engine_options(
                    override.get("engine_options") or {}
                ),
                "active_preset": None,
            }

        settings = self._store.collect_settings(mode)
        if not settings.get("enabled"):
            return None
        editor_mode = str(settings.get("editor_mode") or "legacy")
        rules_key = "rules_v2" if editor_mode == "v2" else "rules"
        rules = str(settings.get(rules_key) or "").strip()
        if not rules:
            return None
        settings = dict(settings)
        settings["rules"] = str(settings.get("rules") or "")
        settings["rules_v2"] = str(settings.get("rules_v2") or "")
        settings["engine_options"] = normalize_conditional_engine_options(
            settings.get("engine_options") or {}
        )
        return settings

    @staticmethod
    def _rules_text(active_settings: dict[str, Any]) -> str:
        rules_key = "rules_v2" if str(active_settings.get("editor_mode") or "legacy") == "v2" else "rules"
        rules_text = str(active_settings.get(rules_key) or "")
        return rules_text if rules_text.strip() else str(
            active_settings.get("rules") or active_settings.get("rules_v2") or "")

    def writes_characters(self) -> bool:
        """켜진 규칙 가운데 캐릭터 칸을 고치는 것(`char:N` · `uc:N` · char_set · char_replace)이 있는가."""
        active_settings = self._active_settings()
        if active_settings is None:
            return False
        engine = HeadlessConditionalRuleEngine(self.app_context)
        actions = [rule["action"] for rule in engine._parse_rules(self._rules_text(active_settings))]
        return any(action["type"] in ("func_char_set", "func_char_replace")
                   or engine._is_char_uc_target(action.get("target", "")) for action in actions)

    def _load_module(self):
        middle_controller = getattr(self.app_context, "middle_section_controller", None)
        if middle_controller is None or not hasattr(middle_controller, "get_module_instance"):
            return None
        return middle_controller.get_module_instance("PromptListModifierModule")

    def direct_negative_ops(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Evaluate current request text only, with no stale Random/character context.

        Non-negative matches still honor stop_on_match, but cannot rewrite the
        prompt or introduce new conditions. Source-row/rating predicates have no
        inherited sample. Wildcards expand only inside matched negative actions.
        """
        from types import SimpleNamespace
        import pandas as pd
        from core.auto_generation_flags import is_special_request
        from core.prompt_context import PromptContext

        # Enhance, previews, and composed/special requests own their payloads.
        if is_special_request(params):
            return []
        settings = self._active_settings(params.get("api_mode"))
        if settings is None:
            return []
        rules_key = "rules_v2" if settings.get("editor_mode") == "v2" else "rules"
        rules = str(settings.get(rules_key) or "")
        if getattr(self.app_context, "wildcard_manager", None) is None and any(token in rules for token in ("__", "<", "$")):
            from core.headless_random_prompt_service import HeadlessRandomPromptService
            HeadlessRandomPromptService(self.app_context)._ensure_wildcard_manager()
        # This facade deliberately has no live character frames or simulation recorder.
        scope_app = SimpleNamespace(wildcard_manager=getattr(self.app_context, "wildcard_manager", None))
        engine = HeadlessConditionalRuleEngine(scope_app)
        characters = (params.get("characters") or []) if params.get("api_mode") == "NAI" else []
        if not isinstance(characters, list):
            characters = []
        context = PromptContext(
            source_row=pd.Series(dtype=object), settings={},
            main_tags=engine._flatten_tag_elements([str(params.get("input") or "")]),
            metadata={"_conditional_character_slots": [
                {"prompt": str(prompt or ""), "uc": "", "active": bool(str(prompt or "").strip())}
                for prompt in characters if isinstance(prompt, str)
            ]},
        )
        options = settings.get("engine_options") or {}
        engine.apply(context, rules, negative_only=True, **options)
        return context.metadata.get("conditional_negative_ops", [])

    def execute_pipeline_hook(self, context):
        active_settings = self._active_settings()
        if active_settings is None:
            return context

        module = self._load_module()
        if module is not None and hasattr(module, "execute_pipeline_hook"):
            if self._session_override() is None and hasattr(module, "apply_settings"):
                module.apply_settings(active_settings)
            return module.execute_pipeline_hook(context)

        rules_text = self._rules_text(active_settings)
        options = normalize_conditional_engine_options(active_settings.get("engine_options") or {})
        return HeadlessConditionalRuleEngine(self.app_context).apply(
            context,
            rules_text,
            max_passes=options.get("max_passes", 1),
            stop_on_match=bool(options.get("stop_on_match", False)),
        )


def register_conditional_prompt_headless_runtime(app_context) -> ConditionalPromptHeadlessHook:
    hook = getattr(app_context, "conditional_prompt_headless_hook", None)
    if isinstance(hook, ConditionalPromptHeadlessHook):
        return hook
    hook = ConditionalPromptHeadlessHook(app_context)
    app_context.register_pipeline_hook(hook.get_pipeline_hook_info(), hook)
    setattr(app_context, "conditional_prompt_headless_hook", hook)
    return hook
