"""Headless Character module settings service."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from core.character_settings import max_enabled_characters
from core.comfyui_character_prompt import OPTION_KEYS, clean_weight

# 이 서버가 켜진 시각 - "이번 세션에 히스토리로 내려온 것" 의 잣대(사용자 지정 2026-09-24).
# 화면은 슬롯의 `used_at`(마지막으로 활성에서 내려온 시각)이 이보다 뒤면 옅은 녹색으로 칠한다.
SESSION_STARTED_AT = time.time()


# ⚠️ "활성 슬롯은 최소 하나" 는 **UI 규칙**이다(마지막 활성 슬롯의 ▼ 를 숨긴다).
# 백엔드에 강제하면 안 된다 - 활성 0 은 기존 계약상 정상 상태이고, 그걸 막으면
# 두 가지가 깨진다(실측):
#   · 유일한 슬롯을 Cold 로 보내 캐릭터 없이 생성
#     (test_no_active_frames_does_not_consume_snapshot)
#   · 슬롯 하나를 비활성으로 두고 조건부 규칙이 건너뛰는지 보는 경로
#     (test_inactive_slot_falls_back_to_the_frame)
# 여기서는 정렬 불변식만 세운다(core/character_settings.sort_character_frames).


# 배열 **인덱스**로 주소를 매긴 명령(`char_prompt_3` · `remove_character_3` …).
_INDEXED_KEY = re.compile(r"^(?P<head>.*_)(?P<index>\d+)$")


def _slot_is_untouched(frame: Any) -> bool:
    """사용자가 **아무것도 넣지 않은** 슬롯인가.

    기본 상태의 빈 C1 을 가리키기 위한 것이다. 프롬프트/UC 만 보면 안 된다 —
    이름만 붙였거나 좌표만 잡아 둔 자리표시자 슬롯이 실제로 만들어진다:

        · 슬롯 우클릭 -> 프롬프트가 없어도 이름을 붙인다(`characterPanel.renameSlot`)
        · 화면은 **이름 없는** 빈 슬롯만 `(empty)` 로 그린다(`inactiveLabel`)
        · 좌표는 프롬프트와 무관하게 설정된다(`char_pos_N`)

    `uuid` 는 기준이 될 수 없다 — 정규화가 모든 슬롯에 만들어 준다.
    """
    if not isinstance(frame, dict):
        return True
    if str(frame.get("prompt") or "").strip():
        return False
    if str(frame.get("uc") or "").strip():
        return False
    if str(frame.get("custom_name") or "").strip():
        return False
    return not isinstance(frame.get("position"), dict)


def _state_of(frame: Any) -> str:
    if not isinstance(frame, dict):
        return ""
    return str(frame.get("slot_state") or "").strip().lower()


def _has_content(frame: dict) -> bool:
    return bool(str(frame.get("prompt") or "").strip() or str(frame.get("uc") or "").strip())


def _is_plain_history(frame: Any) -> bool:
    """그냥 히스토리 - 내려와 쌓였을 뿐 사용자가 표시하지 않은 것. 즐겨찾기 · 그룹(Cold Storage
    포함 - 정규화가 옛 cold 를 그 그룹으로 읽어 준다)은 **사용자가 남긴 것**이라 아니다."""
    return (_state_of(frame) == "inactive" and not frame.get("favorite")
            and not str(frame.get("group") or "").strip())


def _drop_duplicate_history(frames: Any) -> int:
    """같은 캐릭터가 히스토리에 여러 번 쌓이면 **하나만** 남긴다(사용자 지정 2026-09-24).

    잣대는 `_content_fingerprint`(프롬프트 · UC · 이름 · 좌표) - 보관함 사본 소멸과 같은 자다.
    - 지우는 것은 **그냥 히스토리**뿐이다. 즐겨찾기 · 그룹 · Cold 는 사용자가 남긴 것이라
      둘이 같아도 건드리지 않는다.
    - 같은 것이 활성 슬롯이나 보관함에 있으면 그냥 히스토리 쪽은 전부 지운다(되부를 이유가 없다).
    - 그냥 히스토리끼리면 **가장 최근에 내려온 것** 하나를 남긴다(히스토리는 최근 순이다).
    - 빈 칸(프롬프트·UC 둘 다 없음)은 세지 않는다 - 자리표시자다.
    """
    if not isinstance(frames, list):
        return 0
    protected = {
        _content_fingerprint(frame) for frame in frames
        if isinstance(frame, dict) and _has_content(frame) and not _is_plain_history(frame)
    }
    plain = [frame for frame in frames
             if isinstance(frame, dict) and _has_content(frame) and _is_plain_history(frame)]
    plain.sort(key=lambda frame: float(frame.get("used_at") or 0), reverse=True)
    taken: set = set()
    drop: set[int] = set()
    for frame in plain:
        mark = _content_fingerprint(frame)
        if mark in protected or mark in taken:
            drop.add(id(frame))
        else:
            taken.add(mark)
    if drop:
        frames[:] = [frame for frame in frames if id(frame) not in drop]
    return len(drop)


def _seed_missing_positions(settings: dict) -> None:
    """POS: CUSTOM 일 때 좌표가 빈 활성 슬롯에 AUTO 배치의 **빈 자리**를 뿌린다.

    사용자가 보던 배치(AUTO)에서 이어서 옮기게 하려는 것이다.

    ⚠️ 켜는 순간만 뿌리면 **그 뒤에 추가·활성화된 슬롯이 좌표 없이 남는다.**
    그러면 `resolved_character_positions` 가 "부분 좌표" 로 보고 그 요청을 통째로
    AUTO 배치로 떨어뜨려, 켜 둔 CUSTOM 이 조용히 무효가 된다. 그래서 쓰기가
    지나가는 `save_settings` 한 곳에서 매번 채운다 - 호출부마다 부르면
    **언젠가 한 곳이 빠진다**(Codex 지적: 캐릭터 에셋의 add_slot 이 그랬다).

    ⚠️ 이미 있는 좌표는 절대 덮지 않는다 - 슬롯은 삭제되기 전까지 사용자가 정한
    자리를 기억해야 한다(사용자 지정). 자리 고르기는 생성 경로와 **같은 함수**
    (`fill_missing_positions`)를 쓴다 - 둘로 나누면 화면과 요청이 갈린다.

    ⚠️ 게이트는 `active_character_frames` 의 **상위집합**이어야 한다 - 여기서
    채운 좌표가 저쪽 셈에 안 들어가면 부분 좌표가 된다. 반대로 여기가 더 넓은
    것은 안전하다(저쪽이 쓰는 슬롯은 전부 채워져 있다).

    지금은 실제로 더 넓다: 여기는 `slot_state == "active"` 로 보고 저쪽은
    `is_enabled`(= active and not muted)로 본다. **일부러 그렇다** - 꺼 둔 슬롯도
    좌표를 받아 둬야 다시 켰을 때 자리가 살아 있다. 슬롯은 삭제되기 전까지 자기
    자리를 기억한다(사용자 지정).
    """
    from core.character_settings import fill_missing_positions, normalize_position

    if not settings.get("is_active"):
        return
    frames = settings.get("character_frames") or []
    active = [f for f in frames
              if isinstance(f, dict) and _state_of(f) == "active"
              and str(f.get("prompt") or "").strip()]
    known = [normalize_position(f.get("position")) for f in active]
    if all(position is not None for position in known):
        return
    filled = fill_missing_positions(known)
    for frame, position, was in zip(active, filled, known):
        if was is None:
            frame["position"] = position


# NAI V5 에서 캐릭터 개수 상한이 풀렸다(사용자 지정 2026-09-01: 최대 25개).
# ⚠️ `core/generation_request.py` 의 NAICharacterData 와 **같은 값이어야 한다** -
#    거기가 넘치면 생성이 막힌다.
MAX_CHARACTER_SLOTS = 25


def _slots_full(frames: list) -> bool:
    """활성 슬롯이 상한에 닿았나 - 슬롯을 늘리는 문은 모두 이것으로 막는다. 로컬 모드의 '6명' 은 슬롯 수가 아니라
    **켜 둔 수**의 상한이다(사용자 지정 2026-12-29) - 그쪽은 `_limit_enabled` 가 저장할 때 지킨다."""
    return _active_slot_count(frames) >= MAX_CHARACTER_SLOTS


def _is_stored_keepsake(frame: Any) -> bool:
    """보관함 항목인가 - 즐겨찾기이거나 그룹에 든 **비활성** 프레임. 이것을 꺼내면 옮기지
    않고 **복사**한다(사용자 결정 2026-09-13). 그냥 히스토리(둘 다 아님)는 전처럼 옮긴다 -
    "히스토리 = 슬롯에서 내려온 것" 이라 사본을 남길 이유가 없다."""
    if not isinstance(frame, dict) or _state_of(frame) == "active":
        return False
    return bool(frame.get("favorite")) or bool(str(frame.get("group") or "").strip())


def _content_fingerprint(frame: Any) -> tuple:
    """사본이 원본과 '같은가' 의 잣대 - 프롬프트·UC·이름·좌표. 슬롯 상태(켜짐·mute·
    used_at·즐겨찾기·그룹)는 **내용이 아니다**."""
    from core.character_settings import normalize_position

    if not isinstance(frame, dict):
        return ()
    pos = normalize_position(frame.get("position"))
    return (
        str(frame.get("prompt") or "").strip(),
        str(frame.get("uc") or "").strip(),
        str(frame.get("custom_name") or "").strip(),
        (pos["x"], pos["y"]) if pos else None,
    )


def _clone_for_restore(source: dict[str, Any]) -> dict[str, Any]:
    """보관함 항목의 사본을 만든다. `char_copy_to_group_` 의 복제 규칙과 같다(새 uuid ·
    링크 끊음) - 거기에 원본 uuid 를 적고, 즐겨찾기·그룹은 **떼어 낸다**: 사본이 내려올
    때 '다르면 일반 저장' 이어야 하므로 보관함 표식을 물려받으면 안 된다."""
    import copy as _copy

    from core.character_settings import _frame_uuid, _new_character_uuid

    clone = _copy.deepcopy(source)
    clone.pop("slot_uuid", None)
    clone.pop("id", None)
    clone.pop("return_slot_state", None)
    clone["uuid"] = _new_character_uuid()
    clone["origin_uuid"] = str(_frame_uuid(source) or "")
    clone["favorite"] = False
    clone["group"] = ""
    clone["connect_to"] = ""
    clone["used_at"] = 0
    return clone


def _find_by_uuid(frames: Any, uuid: str) -> dict[str, Any] | None:
    from core.character_settings import _frame_uuid

    if not uuid:
        return None
    for frame in frames or []:
        if isinstance(frame, dict) and str(_frame_uuid(frame) or "") == uuid:
            return frame
    return None


def _active_slot_count(frames: Any) -> int:
    """NAI 로 실제 나가는 슬롯 수. 히스토리(비활성/cold)는 세지 않는다."""
    return sum(1 for frame in (frames or [])
               if isinstance(frame, dict)
               and str(frame.get("slot_state") or "").strip().lower() == "active")


def _set_mark(prompt: Any, uc: Any) -> tuple[str, str] | None:
    """'같은 캐릭터인가' 의 잣대 - 프롬프트 + 네거티브(사용자 지정 2026-10-15). 이름 · 좌표는 안 본다 -
    같은 캐릭터를 다른 이름으로 담아도 같은 것이다. 쉼표 앞뒤 공백 차이는 무시한다. 둘 다 비면 None
    (빈 칸은 자리표시자라 무엇과도 같지 않다).

    ⚠️ `_content_fingerprint` 와 다르다 - 그쪽은 '사본이 원본과 같아 소멸해도 되는가' 라 이름 · 좌표까지 본다.
    """
    def norm(text: Any) -> str:
        return ", ".join(part.strip() for part in str(text or "").split(",") if part.strip())

    def norm_prompt(text: Any) -> str:
        # 머리말(girl / boy / other)은 잣대에서 뺀다 - 사전 성별 머리말(2026-10-21) 전에 넣은 `girl, link, ...` 슬롯과
        # 새 `boy, link, ...` 가 같은 캐릭터다(Codex 리뷰). 화면 `characterPanel.hasActiveDuplicate` 와 같은 잣대.
        parts = [part.strip() for part in str(text or "").split(",") if part.strip()]
        if parts and parts[0].lower() in ("girl", "boy", "other"):
            parts = parts[1:]
        return ", ".join(parts)

    mark = (norm_prompt(prompt), norm(uc))
    return mark if any(mark) else None


def _adopt_new_head(frame: dict[str, Any], prompt: Any) -> None:
    """새 줄(`boy, link, ...`)로 머리말만 다른 예전 슬롯(`girl, link, ...`)을 다시 켤 때 그 슬롯 글을 새 줄로 바꾼다
    (2026-10-21 사전 성별 머리말 · Codex 재리뷰). `_set_mark` 가 같을 때만 부른다 - 머리말 밖은 같으니 사용자 편집을 잃지 않는다."""
    new = str(prompt or "")
    if new and str(frame.get("prompt") or "") != new and _set_mark(frame.get("prompt"), "") == _set_mark(new, ""):
        frame["prompt"] = new


def _active_duplicate(frames: Any, prompt: Any, uc: Any) -> tuple[int, dict[str, Any]] | None:
    """이 글을 이미 가진 **활성 슬롯**(켜졌든 꺼졌든)과 그 표시 번호(C{n}). 없으면 None.

    ⚠️ 표시 번호는 활성 무리 안의 차례다 - 정규화가 활성을 앞에 모으고 무리 안 순서를 지키므로 배열 차례와 같다.
    """
    mark = _set_mark(prompt, uc)
    if mark is None:
        return None
    ordinal = 0
    for frame in frames or []:
        if not isinstance(frame, dict) or _state_of(frame) != "active":
            continue
        ordinal += 1
        if _set_mark(frame.get("prompt"), frame.get("uc")) == mark:
            return ordinal, frame
    return None


_INVALID_CONDITION = object()


def _remove_if_match(value: Any) -> Any:
    """`remove_character_N` 의 조건 값 `{"if_match": {"prompt", "uc"}}` - 그 슬롯이 **지금도** 이 캐릭터일 때만 지운다.

    REF & VIBE [REF+프롬프트 해제](사용자 지시 2026-10-23)가 보낸다. 화면이 맞춰 본 뒤 번호로 지우면, 그사이 고친
    슬롯(`alice` -> `alice, new outfit`)까지 지워진다(Codex 리뷰) - 그래서 서버가 지금의 내용으로 다시 본다.

    반환: None = 조건 없음(옛 값 `true` · `if_empty` · 안쪽 호출의 True - 예전 그대로) · dict = 맞춰 볼 내용 ·
    `_INVALID_CONDITION` = 조건처럼 생겼는데 깨졌다(`{"if_match": null}` · 잘린 JSON · 글자 아닌 prompt) - **지우지 않는다**.
    깨진 조건을 '조건 없음' 으로 읽으면 무조건 삭제가 된다(Codex 리뷰 2026-10-23 HIGH).
    """
    if isinstance(value, str):
        if not value.strip().startswith("{"):
            return None
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return _INVALID_CONDITION
    if not isinstance(value, dict):
        return None
    expected = value.get("if_match")
    if not isinstance(expected, dict):
        return _INVALID_CONDITION
    prompt, uc = expected.get("prompt", ""), expected.get("uc", "")
    if not isinstance(prompt, str) or not isinstance(uc, str):
        return _INVALID_CONDITION
    return {"prompt": prompt, "uc": uc}


def _same_active_character(frame: Any, expected: dict[str, Any]) -> bool:
    if not isinstance(frame, dict) or _state_of(frame) != "active":
        return False
    mark = _set_mark(frame.get("prompt"), frame.get("uc"))
    return mark is not None and mark == _set_mark(expected.get("prompt"), expected.get("uc"))


_SESSION_TOKEN = re.compile(r"__\d{8}_\d{6}_cw__")


def keep_session_prefix(old: str, new: str) -> str:
    """랜덤 슬롯(세션 와일드카드)의 `__키__` 는 사용자가 못 고친다(사용자 지시 2026-10-19) - 그 밖은 자유롭게 고친다.

    새 글에 키가 **그대로** 있으면 받고(앞 · 뒤에 쓰기 · Connect 로 감싸기 · 통째로 붙여 넣기 모두), 없으면(지움 · 글자 바꿈)
    그 편집을 받지 않는다(옛 글). 키를 '고쳐 주는' 규칙들은 Connect 구간 · 글자 바꿔치기에서 번번이 엉뚱한 글을 만들었다
    (Codex 리뷰 8 · 9차) - 고치지 않고 거절한다.
    """
    before = str(old or "")
    after = str(new or "")
    match = _SESSION_TOKEN.search(before)
    if not match:
        return after
    return after if match.group(0) in after else before


class HeadlessCharacterService:
    def __init__(self, context: Any):
        self.context = context
        # Serializes every read-modify-save commit on the shared settings dict
        # and CharacterModule_{MODE}.json - WS set_param runs on the event loop
        # while REST bulk applies run on worker threads.
        self._commit_lock = threading.RLock()

    def settings_by_mode(self) -> dict[str, dict[str, Any]]:
        cache = getattr(self.context, "_character_settings_state", None)
        if not isinstance(cache, dict):
            cache = {}
            self.context._character_settings_state = cache
        return cache

    def settings_cache(self) -> dict[str, Any]:
        return self.settings_for(self.context.get_api_mode())

    def settings_for(self, mode: str) -> dict[str, Any]:
        """**그 모드**의 지금 설정 - 지금 API 모드가 무엇이든. 캐시에 없으면 그 모드의 파일에서 읽는다.

        ⚠️ 한 모드의 설정을 고쳐 쓰는 일(씬 · 스냅샷 불러오기)은 이것으로 읽는다. `settings_cache` 는 '지금 모드'
           를 읽으므로, 일이 도는 사이에 사용자가 모드를 바꾸면 남의 모드 설정을 집는다(Codex 리뷰 2026-10-05).
        """
        from core.character_settings import load_character_settings

        mode_key = str(mode or "NAI").upper()
        cache = self.settings_by_mode()
        if mode_key not in cache:
            cache[mode_key] = load_character_settings(
                mode_key,
                path=self.context._existing_save_path(f"CharacterModule_{mode_key}.json"),
            )
        # 고치기 **전** 의 슬롯 상태를 한 번 적어 둔다 - 저장 때 "활성에서 내려온 것" 을 가르는 기준.
        self._slot_states().setdefault(mode_key, self._state_map(cache[mode_key]))
        self._enabled_slots().setdefault(mode_key, self._enabled_set(cache[mode_key]))
        return cache[mode_key]

    def _enabled_slots(self) -> dict[str, set[str]]:
        slots = getattr(self.context, "_character_enabled_slots", None)
        if not isinstance(slots, dict):
            slots = {}
            self.context._character_enabled_slots = slots
        return slots

    @staticmethod
    def _enabled_set(settings: Any) -> set[str]:
        """켜 둔 슬롯의 uuid."""
        from core.character_settings import _frame_uuid

        frames = settings.get("character_frames") if isinstance(settings, dict) else None
        return {str(_frame_uuid(frame) or "") for frame in (frames or [])
                if isinstance(frame, dict) and _state_of(frame) == "active" and not frame.get("is_muted")}

    def _limit_enabled(self, mode_key: str, normalized: dict[str, Any]) -> int:
        """저장 직전, 정규화 뒤: 켜 둔 슬롯이 그 모드의 상한(ComfyUI · WEBUI 6명)을 넘으면 넘친 만큼 **끈다**. 끈 수를 돌려준다.

        슬롯을 켜는 길이 여럿이라(추가 · ✔ · 보관함 · 끌어 놓기 · 에셋 · 일괄 적용) 한 곳에서 지킨다. 방금 켠 것부터
        끈다 - 이미 쓰던 여섯은 그대로다. 슬롯과 글은 남는다.
        """
        from core.character_settings import _frame_uuid

        limit = max_enabled_characters(mode_key)
        live = [frame for frame in normalized.get("character_frames") or []
                if isinstance(frame, dict) and frame.get("is_enabled")]
        over = len(live) - limit if limit else 0
        if over <= 0:
            return 0
        before = self._enabled_slots().get(mode_key, set())
        live.sort(key=lambda frame: str(_frame_uuid(frame) or "") not in before)    # 안정 정렬 - 방금 켠 것이 뒤로 간다
        for frame in live[-over:]:
            frame["is_muted"], frame["is_enabled"] = True, False
        return over

    @staticmethod
    def _limit_notice(mode: str) -> str:
        return f"캐릭터는 {max_enabled_characters(mode)}명까지 켤 수 있어 꺼 둔 채로 두었습니다. 다른 캐릭터를 끄고 켜 주세요."

    def _slot_states(self) -> dict[str, dict[str, str]]:
        states = getattr(self.context, "_character_slot_states", None)
        if not isinstance(states, dict):
            states = {}
            self.context._character_slot_states = states
        return states

    @staticmethod
    def _state_map(settings: Any) -> dict[str, str]:
        from core.character_settings import _frame_uuid

        frames = settings.get("character_frames") if isinstance(settings, dict) else None
        return {str(_frame_uuid(frame) or ""): _state_of(frame)
                for frame in (frames or []) if isinstance(frame, dict) and _frame_uuid(frame)}

    def _stamp_demoted(self, mode_key: str, settings: dict[str, Any]) -> int:
        """저장 직전, **정규화 앞**: 활성에서 내려온 슬롯에 시각을 찍는다. 내려온 수를 돌려준다.

        ⚠️ **시각은 여기서 찍는다.** 내려보내는 길이 여럿이다(슬롯 상태 · 일괄 적용 · 에셋 적용 ·
           옛 활성 체크) - 그중 한 곳만 `used_at` 을 찍고 있어서, 일괄 적용(Assist · 메타데이터)으로
           내려온 것은 최근 순에서도 밀리고 '이번 세션' 표시도 못 받았다.
        ⚠️ **정규화보다 먼저**다. 정규화가 히스토리를 500개로 끊는데(`trim_history`), 시각 없이 들어가면
           방금 내린 슬롯이 '가장 오래된 것' 으로 잘린다 - 히스토리가 꽉 찬 사람에게는 [비활성으로 보내기] 가
           곧 삭제였다(Codex 리뷰 2026-10-05).
        """
        from core.character_settings import _as_used_at, _frame_uuid

        before = self._slot_states().get(mode_key)
        frames = settings.get("character_frames") if isinstance(settings, dict) else None
        if not isinstance(before, dict) or not isinstance(frames, list):
            return 0
        now = time.time()
        demoted = 0
        for frame in frames:
            if not isinstance(frame, dict):
                continue
            if before.get(str(_frame_uuid(frame) or "")) == "active" and _state_of(frame) != "active":
                if _as_used_at(frame.get("used_at")) < now - 5:   # 그 길이 이미 찍었으면 둔다
                    frame["used_at"] = now
                demoted += 1
        return demoted

    def _settle_history(self, mode_key: str, normalized: dict[str, Any], demoted: int) -> None:
        """저장 직전, 정규화 뒤: 내려온 것이 있을 때만 히스토리 중복을 걷고, 지금 슬롯 상태를 적어 둔다.

        ⚠️ **중복 정리는 내려온 게 있을 때만** 한다. 목록에서 줄이 빠지면 뒤 슬롯 번호가 당겨지는데,
           글자를 치는 중(밀린 편집이 옛 번호로 날아가는 중)에 그러면 엉뚱한 슬롯에 쓴다. 내려보내는
           일은 원래 번호를 다시 짜는 일이라 화면이 새 번호로 다시 그린다.
        """
        if demoted:
            dropped = _drop_duplicate_history(normalized.get("character_frames") or [])
            if dropped:
                print(f"[Character] history duplicates removed: {dropped}", flush=True)
        self._slot_states()[mode_key] = self._state_map(normalized)

    def save_settings(self, mode: str, settings: dict[str, Any]) -> int:
        """저장한다. 켜 둔 수의 상한 때문에 끈 슬롯 수를 돌려준다(`_limit_enabled`)."""
        from core.character_settings import normalize_character_settings, write_character_settings_file

        mode_key = str(mode or "NAI").upper()
        demoted = self._stamp_demoted(mode_key, settings)
        normalized = normalize_character_settings(settings)
        limited = self._limit_enabled(mode_key, normalized)
        self._enabled_slots()[mode_key] = self._enabled_set(normalized)
        # POS 씨앗은 **여기서만** 뿌린다. 프레임을 바꾸는 길이 여럿이라
        # (set_param · 캐릭터 에셋 적용 · 앞으로 생길 것들) 호출부마다 걸면
        # 언젠가 한 곳이 빠지고, 빠진 그 길이 CUSTOM 을 통째로 무효로 만든다.
        # 정렬이 끝난 뒤여야 씨앗이 최종 순서를 보고 놓인다.
        if normalized.get("use_custom_positions"):
            _seed_missing_positions(normalized)
        self._settle_history(mode_key, normalized, demoted)
        self.settings_by_mode()[mode_key] = normalized
        self._sync_session_wildcard()
        # ⚠️ 파일은 **한 길로만** 쓴다 - 통째로 바꿔 끼우고, 덮기 전에 사본을 남긴다
        #    (`write_character_settings_file`). 여기서 `write_text` 로 직접 쓰면 그 방어선을 건너뛴다.
        # 세션 와일드카드 슬롯도 그대로 쓴다 - 생성이 이 파일을 읽는다(Codex 리뷰). 재시작하면 와일드카드가 없어
        # 읽는 순간 정규화가 버린다(`LIVE_SESSION_WILDCARDS`).
        path = self.context._save_path(f"CharacterModule_{mode_key}.json")
        write_character_settings_file(path, mode_key, normalized)
        return limited

    def _sync_session_wildcard(self) -> None:
        """세션 와일드카드는 그것을 쓰는 슬롯이 있는 동안만 산다 - 어느 모드에도 세션 슬롯이 없으면 비운다."""
        manager = getattr(self.context, "wildcard_manager", None)
        if manager is None or not getattr(manager, "session_wildcards", None):
            return
        # 지금 키를 가리키는 활성 세션 슬롯이 있는가 - 다른 모드에 남은 옛 키의 슬롯은 세지 않는다(Codex 리뷰).
        live = [f"__{key}__" for key in manager.session_wildcards]
        alive = any(isinstance(frame, dict) and frame.get("session_wildcard")
                    and str(frame.get("slot_state") or "") == "active"
                    and any(token in str(frame.get("prompt") or "") for token in live)
                    for settings in self.settings_by_mode().values() if isinstance(settings, dict)
                    for frame in settings.get("character_frames") or [])
        if not alive and hasattr(manager, "clear_session_wildcard"):
            manager.clear_session_wildcard()

    def update_session_pool_slot(self, wildcard: str, mode: str, *, label: str = "", remove: bool = False) -> None:
        """풀의 라벨/삭제도 정규화와 기존 삭제 경로를 통한다. 호출자는 HIDE -> commit -> snapshot 순서를 지킨다."""
        with self._commit_lock:
            settings = self.settings_for(mode)
            frames = settings.get("character_frames") or []
            index = next((i for i, frame in enumerate(frames)
                          if isinstance(frame, dict) and frame.get("session_wildcard")
                          and f"__{wildcard}__" in str(frame.get("prompt") or "")), None)
            if index is None:
                return
            if remove:
                self._set_param_locked(f"remove_character_{index}", True, mode=mode)
            else:
                frames[index]["custom_name"] = label
                self.save_settings(mode, settings)

    def set_session_wildcard_slot(self, wildcard: str, label: str, lines: list[str],
                                  expected_mode: str | None = None) -> tuple[dict[str, Any] | None, bool]:
        """세션 와일드카드를 걸고 그 슬롯을 (바꿔) 넣는다. (상태, 넣었나) - 활성 슬롯이 꽉 찼으면 못 넣고 와일드카드도 푼다.

        ⚠️ 와일드카드 등록과 슬롯 넣기를 **한 잠금 안에서** 한다 - 사이에 다른 저장이 끼면 그 저장의 수명 확인이
           '슬롯 없음' 으로 방금 건 와일드카드를 지웠다(Codex 리뷰).
        """
        from core.wildcard_runtime import ensure_wildcard_manager

        from core.character_settings import clear_character_roll_snapshot

        with self._commit_lock:
            # 모드는 **한 번만** 읽는다 - 그 모드의 설정에 넣고 그 모드로 저장한다. `_set_param_locked` 는 모드와 설정을 따로
            # 읽어, 사이에 모드를 바꾸면 다른 모드의 목록을 이 모드 파일에 쓸 수 있었다(Codex 리뷰).
            mode = self.context.get_api_mode()
            # 줄은 요청한 모드의 꼴로 만들어졌다(NAI `0.5::작품 ::` · 로컬은 작품명만) - 그사이 모드가 바뀌었으면 넣지 않는다
            # (상태 None = 모드가 바뀜 · Codex 리뷰 29차).
            if expected_mode is not None and str(mode) != str(expected_mode):
                return None, False
            settings = self.settings_for(mode)
            frames = settings.setdefault("character_frames", [])
            manager = ensure_wildcard_manager(self.context)
            manager.set_session_wildcard(wildcard, lines)
            # 세션 슬롯은 **하나만**(초기판) - 앞의 것은 히스토리로 보내지 않고 뺀다.
            frames[:] = [frame for frame in frames
                         if not (isinstance(frame, dict) and frame.get("session_wildcard"))]
            if not _slots_full(frames):
                frames.append({
                    "prompt": f"__{wildcard}__",
                    "uc": "",
                    "is_enabled": True,
                    "is_muted": False,
                    "slot_state": "active",
                    "custom_name": str(label or "랜덤 와일드카드"),
                    "session_wildcard": True,
                })
            # 다른 슬롯 넣기와 같이, 이번 회의 조건부 캐릭터(프롬프트 맥락의 override)를 버린다 - 안 버리면 생성이 새 슬롯보다
            # 그것을 먼저 쓴다(Codex 리뷰).
            prompt_context = getattr(self.context, "current_prompt_context", None)
            metadata = getattr(prompt_context, "metadata", None)
            if isinstance(metadata, dict):
                metadata.pop("conditional_character_overrides", None)
                metadata.pop("_conditional_character_slots", None)
                metadata.pop("conditional_character_skips", None)
            self.save_settings(mode, settings)
            # 모든 모드의 스냅샷을 버리고 판을 올린다 - 다른 모드에 남은 옛 랜덤 슬롯의 굴린 값이 그 모드의 Generate 에 실렸고
            # (Codex 리뷰 30차), 그 전에 시작한 굴림이 저장되면 옛 풀의 줄이 되살아났다(32 · 33차).
            from core.character_settings import bump_session_generation

            bump_session_generation(self.context)
            made = any(isinstance(frame, dict) and frame.get("session_wildcard")
                       and str(frame.get("prompt") or "").strip() == f"__{wildcard}__"
                       for frame in self.settings_for(mode).get("character_frames") or [])
            if not made:
                manager.clear_session_wildcard()
            return self.state(), made

    @staticmethod
    def _connected_children(frames: list[dict[str, Any]], source: dict[str, Any]) -> list[dict[str, Any]]:
        """`source` 를 물려받는 슬롯들. 사슬은 금지돼 있으므로 한 겹만 보면 된다
        (`core/character_settings._prune_character_links`)."""
        from core.character_settings import _frame_uuid

        uuid = str(_frame_uuid(source) or "")
        if not uuid:
            return []
        return [
            frame for frame in frames
            if isinstance(frame, dict) and frame is not source
            and str(frame.get("connect_to") or "") == uuid
        ]

    @staticmethod
    def _sync_connect_markers(frames: list[dict[str, Any]], previous: str, current: str) -> None:
        """Connect 를 걸면 **원본** 프롬프트를 `&connect: … &end` 로 감싸고, 풀면 걷어낸다.

        감싸는 것은 의미를 바꾸지 않는다(마커 없음 = 전체 공유). 목적은 가르치는 것이다 —
        연결하는 순간 문법이 눈앞에 나타나고, 사용자는 `&end` 를 앞으로 당겨 구간을
        줄이기만 하면 된다(사용자 지정).

        ⚠️ 풀 때는 **다른 슬롯이 아직 그 원본을 물고 있는지** 먼저 본다. C2·C3 가 같은
           C1 을 보는데 C2 만 끊었다고 C1 의 구간을 지우면, 살아 있는 C3 의 상속 범위가
           조용히 넓어진다.
        ⚠️ 네거티브는 건드리지 않는다. 감싸 두면 UC 전체가 공유로 보이는데, 네거티브는
           슬롯마다 다르게 두는 쪽이 흔하다. 필요하면 사용자가 직접 적는다.
        """
        from core.character_settings import (
            _frame_uuid,
            strip_connect_markers,
            wrap_connect_region,
        )

        def find(uuid: str) -> dict[str, Any] | None:
            if not uuid:
                return None
            for item in frames:
                if isinstance(item, dict) and str(_frame_uuid(item) or "") == uuid:
                    return item
            return None

        if current and current != previous:
            source = find(current)
            if source is not None:
                source["prompt"] = wrap_connect_region(source.get("prompt", ""))
        if previous and previous != current:
            still_used = any(
                isinstance(item, dict) and str(item.get("connect_to") or "") == previous
                for item in frames
            )
            source = find(previous)
            if source is not None and not still_used:
                source["prompt"] = strip_connect_markers(source.get("prompt", ""))

    def _wake_duplicate(self, frames: list[dict[str, Any]], hit: tuple[int, dict[str, Any]],
                        *, solo: bool = False) -> tuple[str, bool]:
        """같은 캐릭터가 들어왔다 - 새로 넣지 않고 **이미 있는 슬롯을 켠다**(사용자 지정 2026-10-15).
        `(알림 문구, 무엇이 바뀌었나)` 를 돌려준다.

        - 보통: 그 슬롯과 그 Connect 자식을 켠다(화면의 ✔ 와 같다 - `char_muted_`).
        - `solo`(Assets 의 [C1 로 적용]): 그 슬롯만 켜고 나머지 활성 슬롯은 끈다. 'C1 적용 = 이것만 쓴다' 는
          뜻을 지키되 자리는 옮기지 않는다(사용자 결정).
        """
        ordinal, frame = hit
        changed = False
        # ⚠️ 사용자가 이 캐릭터를 골라 넣은 것이다 - 씬이 만든 칸이었어도 이제 사용자의 칸이다(`char_prompt_` ·
        #    C1 적용과 같다). 표식이 남으면 다음 씬을 불러올 때 '이전 씬이 남긴 칸' 으로 보고 버린다 - 중복 처리가
        #    없었다면 새 칸(표식 없음)이 생겨 살아남았을 입력이다(Codex 리뷰 2026-10-15).
        if frame.get("from_scene"):
            frame["from_scene"] = False
            changed = True

        def set_muted(target: dict[str, Any], muted: bool) -> None:
            nonlocal changed
            if bool(target.get("is_muted")) != muted:
                changed = True
            target["is_muted"] = muted
            target["is_enabled"] = _state_of(target) == "active" and not muted

        if solo:
            for other in frames:
                if isinstance(other, dict) and _state_of(other) == "active":
                    set_muted(other, other is not frame)
            return f"이미 C{ordinal} 에 있는 캐릭터라 C{ordinal} 만 켰습니다.", changed
        for target in [frame, *self._connected_children(frames, frame)]:
            set_muted(target, False)
        return f"이미 C{ordinal} 에 있는 캐릭터라 C{ordinal} 을 켰습니다.", changed

    @staticmethod
    def ensure_frame(frames: list[dict[str, Any]], index: int) -> dict[str, Any]:
        while len(frames) <= index:
            frames.append({"prompt": "", "uc": "", "is_enabled": False, "slot_state": "inactive", "custom_name": ""})
        frame = frames[index]
        if not isinstance(frame, dict):
            frame = {"prompt": "", "uc": "", "is_enabled": False, "slot_state": "inactive", "custom_name": ""}
            frames[index] = frame
        return frame

    def state(self) -> dict[str, Any]:
        from core.character_settings import character_state_from_settings

        mode = self.context.get_api_mode()
        settings = self.settings_cache()
        state = character_state_from_settings(settings, app_context=self.context, mode=mode)
        # 히스토리의 '이번 세션에 내려온 것' 표시 기준(`used_at` 이 이보다 뒤).
        state["session_started_at"] = SESSION_STARTED_AT
        state["available"] = True
        state["runtime"] = "web"
        return state

    def apply_asset(self, prompt: str, uc: str, mode: str = "c1") -> dict[str, Any]:
        with self._commit_lock:
            return self._apply_asset_locked(prompt, uc, mode)

    def apply_bulk_characters(self, characters: list[str], characters_uc: list[str],
                              existing: str = "inactive") -> dict[str, Any]:
        with self._commit_lock:
            return self._apply_bulk_characters_locked(characters, characters_uc, existing)

    def _apply_bulk_characters_locked(self, characters: list[str], characters_uc: list[str],
                                      existing: str = "inactive") -> dict[str, Any]:
        """메타데이터의 캐릭터 프롬프트를 슬롯에 통째로 얹는다.

        ⚠️ 이 키(`bulk_characters`)는 프런트가 **오래 전부터 보내고 있었는데 받는 곳이
           없었다.** `set_param` 이 `else: return None` 으로 떨어져 백엔드가
           "Module parameter is not supported in this runtime" 토스트를 보냈고,
           프런트는 그 전에 이미 "Applied N character prompts" 를 띄운 뒤였다 —
           **성공 토스트와 실패 토스트가 나란히 뜨고 캐릭터는 안 들어갔다.**

        `existing` 은 **지금 슬롯(활성)을 어떻게 할지**다(사용자에게 묻는다):

            "inactive"   지금 슬롯을 히스토리로 내리고 새 것을 활성으로 덧붙인다.
                         아무것도 잃지 않는다 - 되돌리려면 다시 올리면 된다.
            "overwrite"  지금 슬롯을 버리고 새 것으로 갈아치운다.

        어느 쪽이든 **보관함(히스토리 · 즐겨찾기 · 그룹)은 건드리지 않는다.** 사용자가 남겨 둔 것이라
        "기존 캐릭터" 로 쓸어 담으면 안 된다 - 화면의 안내문도 그렇게 약속한다(`applyMetadataCharacters`).

        ## 좌표 정책 (의도적 선택, Codex 리뷰 2026-08-24)

        새 슬롯은 좌표 없이 만든다. POS 가 CUSTOM 이면 `_seed_missing_positions` 가
        저장 중에 AUTO 링의 **빈 자리**를 뿌린다. 그 함수는 **활성 슬롯만** 자리를
        차지한 것으로 세므로:

            inactive 로 밀려난 기존 슬롯의 좌표는 링 자리를 잡아 두지 않는다
            -> 새 활성 슬롯이 같은 점을 받을 수 있고,
               나중에 그 슬롯을 다시 켜면 두 슬롯이 같은 자리에 선다

        **그대로 둔다.** 비활성 슬롯은 생성에 안 나가므로 링 자리를 예약하면 안 된다
        (치워 둔 슬롯이 많을수록 아홉 자리가 금세 마른다). 재활성화 시의 겹침은
        사용자가 옮기면 되고, 좌표 시스템 전체를 바꿀 만한 이득이 아니다.
        ⚠️ 이건 이 함수가 만든 성질이 아니라 **선재 동작**이다 - 슬롯을 하나 끄고
           새로 추가해도 똑같다.
        """
        context = self.context
        api_mode = context.get_api_mode()
        settings = self.settings_cache()
        frames = settings.setdefault("character_frames", [])
        mode = str(existing or "inactive").strip().lower()
        if mode not in {"inactive", "overwrite"}:
            raise ValueError(f"unknown existing mode: {existing}")

        prompts = [str(p or "") for p in (characters or [])]
        ucs = [str(u or "") for u in (characters_uc or [])]
        # 길이가 다를 수 있다 - 네거티브만 짧게 온 메타데이터가 실제로 있다.
        fresh = [{
            "prompt": prompts[i],
            "uc": ucs[i] if i < len(ucs) else "",
            "is_enabled": True,
            "slot_state": "active",
            "is_muted": False,
            "custom_name": "",
        } for i in range(len(prompts)) if prompts[i].strip()]
        if not fresh:
            raise ValueError("no character prompts to apply")
        # 로컬 모드에 여섯 명 넘게 얹으면 넘친 것은 꺼진 슬롯으로 남는다(`_limit_enabled`).

        # ⚠️ **버릴 것을 고른다.** 덮어씌우기가 버리는 것은 **지금 슬롯(활성)** 뿐이고, 보관함은 어느 쪽이든
        #    그대로 지나간다.
        #    예전에는 남길 것을 `slot_state == "cold"` 로 골랐다. cold 는 2026-09-02 에 폐기돼 읽는 순간
        #    inactive + 그룹 "Cold Storage" 로 눕는다 - 조건이 영영 참이 안 되어 히스토리 · 즐겨찾기 · 그룹이
        #    통째로 지워졌다(2026-10-05 제보: 손으로 모은 캐릭터 120개. 그룹 이름은 `groups` 에 따로 있어
        #    그것만 남았다). 남길 것을 고르는 조건은 죽는 날 나머지를 전부 지운다.
        kept = []
        for frame in frames:
            if not isinstance(frame, dict):
                continue
            if _state_of(frame) != "active":
                kept.append(frame)              # 보관함 - 어느 쪽이든 손대지 않는다
                continue
            if mode == "overwrite":
                continue                        # 지금 슬롯을 버린다
            # 기본 상태의 **빈 C1** 까지 비활성으로 남기면 무리가 쓰레기로 찬다.
            # ⚠️ 다만 "비었다" 의 기준을 프롬프트/UC 로만 잡으면 안 된다 -
            #    사용자가 이름을 붙이거나 좌표만 잡아 둔 자리표시자 슬롯이
            #    소리 없이 사라진다. 그건 도달 가능한 상태다:
            #    슬롯을 우클릭하면 프롬프트가 없어도 이름을 붙일 수 있고
            #    (`characterPanel.renameSlot`), 화면은 이름 없는 빈 슬롯만
            #    `(empty)` 로 그린다(`inactiveLabel`). 좌표도 프롬프트와 무관하게
            #    설정된다(`char_pos_N`).
            #    "아무것도 잃지 않는다" 는 약속을 지키려면 넷 다 비어야 버린다.
            if _slot_is_untouched(frame):
                continue
            frame["slot_state"] = "inactive"
            frame["is_enabled"] = False
            kept.append(frame)
        frames[:] = fresh + kept

        settings["is_active"] = True
        prompt_context = getattr(context, "current_prompt_context", None)
        metadata = getattr(prompt_context, "metadata", None)
        if isinstance(metadata, dict):
            metadata.pop("conditional_character_overrides", None)
            metadata.pop("_conditional_character_slots", None)
            metadata.pop("conditional_character_skips", None)
        self.save_settings(api_mode, settings)
        from core.character_settings import clear_character_roll_snapshot

        clear_character_roll_snapshot(context, api_mode)
        return self.state()

    def _apply_asset_locked(self, prompt: str, uc: str, mode: str = "c1") -> dict[str, Any]:
        """Bulk slot apply for the Character Asset library.

        Shares set_param's commit invariants (conditional metadata cleanup,
        save_settings, snapshot invalidation) instead of letting callers poke
        the settings cache directly.

        - "c1": **끼워 넣는다**(사용자 지시 2026-10-11). 에셋이 새 C1 이 되고, 있던 슬롯은 한 칸씩 밀려
          **꺼진다**(mute - 슬롯에 그대로 남아 다시 켜면 된다). 예전(Dev0714 assign_c1)에는 C1 의 글을
          덮어쓰고 나머지를 히스토리로 내려서, 쓰던 C1 프롬프트가 사라졌다.
          밀 것이 없으면 그 칸에 쓴다: C1 이 비어 있거나, 이미 같은 글이다(같은 에셋을 다시 누른 것).
          Stored frames (history/favorites/groups) are never touched.
        - "add_slot": append a fresh active frame.
        Either way the module itself is activated.
        """
        context = self.context
        api_mode = context.get_api_mode()
        settings = self.settings_cache()
        frames = settings.setdefault("character_frames", [])
        apply_mode = str(mode or "c1").strip().lower()
        if apply_mode not in {"add_slot", "c1"}:
            raise ValueError(f"unknown apply mode: {apply_mode}")
        # 같은 캐릭터가 이미 슬롯에 있으면 새로 넣지 않고 그 슬롯을 켠다(사용자 지정 2026-10-15). 상한 검사보다
        # 먼저 본다 - 슬롯이 가득해도 이미 있는 것을 켜는 일은 자리를 안 먹는다.
        duplicate = _active_duplicate(frames, prompt, uc)
        dedupe_notice = ""
        if duplicate is not None:
            _adopt_new_head(duplicate[1], prompt)
            dedupe_notice, _changed = self._wake_duplicate(frames, duplicate, solo=apply_mode == "c1")
        elif apply_mode == "add_slot":
            # ⚠️ **여기도 상한을 본다**(Codex BLOCK 1). `add_character` 만 막고 있어서
            #    에셋 [새 슬롯으로 추가] 로 26번째가 들어갔다. 조용히 넘기지 말고
            #    말하고 멈춘다 - 라우트가 400 으로 되돌린다.
            if _slots_full(frames):
                raise ValueError(f"활성 캐릭터 슬롯은 최대 {MAX_CHARACTER_SLOTS}개입니다.")
            frames.append({
                "prompt": str(prompt or ""),
                "uc": str(uc or ""),
                "is_enabled": True,
                "slot_state": "active",
                "custom_name": "",
            })
        elif apply_mode == "c1":
            # ⚠️ C1 은 **활성 슬롯의 첫 칸**이다. 정규화가 [활성][보관] 순으로 세우므로 활성이 하나도 없으면
            #    frames[0] 은 보관함의 첫 줄이고, 거기에 쓰면 사용자가 보관한 캐릭터가 에셋으로 덮인다.
            #    그때는 새 칸을 만든다.
            new_prompt, new_uc = str(prompt or ""), str(uc or "")
            first = frames[0] if frames and isinstance(frames[0], dict) and _state_of(frames[0]) == "active" else None
            # 밀 것이 없는 C1 = 빈 칸이거나, 이미 이 에셋의 글이다. 이때도 밀면 같은 에셋을 누를 때마다
            # 꺼진 사본이 한 칸씩 쌓인다.
            reuse = first is not None and (
                (not str(first.get("prompt") or "").strip() and not str(first.get("uc") or "").strip())
                or (str(first.get("prompt") or "") == new_prompt and str(first.get("uc") or "") == new_uc)
            )
            if not reuse:
                if _slots_full(frames):
                    # 슬롯이 가득이면 맨 끝 칸이 히스토리로 내려간다(지워지지 않는다). 적용을 거절하면
                    # 사용자는 슬롯을 하나 비우고 다시 눌러야 한다 - 같은 일을 손으로 시키는 것이다.
                    last = [item for item in frames if isinstance(item, dict) and _state_of(item) == "active"][-1]
                    last["is_enabled"] = False
                    last["slot_state"] = "inactive"
                frames.insert(0, {"prompt": "", "uc": "", "custom_name": ""})
            frame = self.ensure_frame(frames, 0)
            frame["prompt"] = new_prompt
            frame["uc"] = new_uc
            # ⚠️ 씬이 만든 칸이었어도 이제 사용자가 넣은 글이다(`char_prompt_` 와 같다). 표식이 남으면
            #    다음 씬이 '이전 씬이 남긴 칸' 으로 보고 히스토리로 내리지 않고 버린다(Codex 리뷰 2026-10-05).
            frame["from_scene"] = False
            frame["is_enabled"] = True
            frame["slot_state"] = "active"
            # ⚠️ mute 도 함께 푼다. `is_enabled` 는 이제 **파생값**이라
            #    (`active and not muted`), 꺼 둔 C1 에 에셋을 얹으면 여기서 True 로
            #    써도 다음 정규화가 다시 False 로 만든다 - 적용은 됐는데 슬롯이
            #    조용히 꺼져 있게 된다. 사용자가 "이걸 C1 으로 쓴다" 고 한 것이므로
            #    켜 주는 것이 맞다.
            frame["is_muted"] = False
            for other in frames[1:]:
                if not isinstance(other, dict):
                    continue
                if _state_of(other) != "active":
                    continue            # 보관함은 손대지 않는다 - 끄는 것은 지금 슬롯뿐이다
                # **제자리에서 끈다**(화면의 ✔/✘ 와 같은 것 - `char_muted_`). 슬롯에 남으므로 번호만 하나씩 밀린다.
                other["is_muted"] = True
                other["is_enabled"] = False
        settings["is_active"] = True
        prompt_context = getattr(context, "current_prompt_context", None)
        metadata = getattr(prompt_context, "metadata", None)
        if isinstance(metadata, dict):
            metadata.pop("conditional_character_overrides", None)
            metadata.pop("_conditional_character_slots", None)
            metadata.pop("conditional_character_skips", None)
        limited = self.save_settings(api_mode, settings)
        from core.character_settings import clear_character_roll_snapshot

        clear_character_roll_snapshot(context, api_mode)
        state = self.state()
        # 라우트가 이 둘을 응답에 옮겨 화면이 '적용됨' 대신 이 문구를 띄운다(상태는 모두에게 가는 것이 아니다 -
        # REST 응답이라 부른 창만 본다).
        if duplicate is not None:
            state["deduped_into"] = duplicate[0]
            state["dedupe_notice"] = dedupe_notice
        if limited:
            state["dedupe_notice"] = self._limit_notice(api_mode)
        return state

    def set_param(self, key: str, value: Any, *, slot_uuid: str = "") -> dict[str, Any] | None:
        """`slot_uuid` = 화면이 그 명령을 **어느 칸에 대고** 보냈는가(그 칸을 그릴 때의 uuid).

        ⚠️ 명령은 배열 인덱스로 주소를 매기는데, 글 편집은 0.5초 묵혔다 온다. 그 사이에 배열이 바뀌면
           (다른 창 · 씬 불러오기 · 일괄 적용) 낡은 번호에는 다른 칸이 있다 - 보관해 둔 캐릭터일 수도 있고,
           프롬프트에는 되돌리기가 없다(Codex 리뷰 2026-10-05). uuid 가 오면 **그 칸이 지금 있는 자리**로
           고쳐 쓰고, 칸이 사라졌으면 아무것도 고치지 않는다. uuid 를 안 보내는 옛 화면은 전처럼 번호로 간다.
        """
        with self._commit_lock:
            if slot_uuid:
                key = self._key_for_slot(key, slot_uuid)
                if key is None:
                    return self.state()     # 그 칸이 더는 없다 - 지금 상태를 돌려줘 화면이 다시 그리게 한다
            return self._set_param_locked(key, value)

    def pin_session_character(self, prompt: str, custom_name: str,
                              expected_mode: str | None = None) -> tuple[dict[str, Any] | None, bool]:
        """[📌 고정](사용자 결정 2026-10-19) - 그 캐릭터 줄을 켠 슬롯으로 두고 랜덤 슬롯을 끈다. (상태, 넣었나).

        ⚠️ **한 잠금 · 한 모드 · 한 설정** 안에서 직접 고친다(`set_session_wildcard_slot` 과 같다). `_set_param_locked` 를 두 번
           부르면 그 사이 모드가 바뀌어 다른 모드의 슬롯을 껐다(Codex 리뷰 24차). 넣기가 막히면 끄지 않는다(23차).
        ⚠️ 같은 글의 슬롯이 이미 있어도 **따로 선 슬롯일 때만** 다시 쓴다 - Connect 자식이면 부모의 글이 앞에 붙고(랜덤 슬롯의
           자식이면 함께 꺼진다 - 24 · 26차), 📌 로 얼린 슬롯이면 얼린 옛 결과가 나간다(26차). 그때는 새 슬롯을 만든다.
        """
        from core.character_settings import _frame_uuid, clear_character_roll_snapshot, read_frozen_character_slots

        with self._commit_lock:
            mode = self.context.get_api_mode()
            # 줄은 풀을 만든 모드의 꼴이다 - 그사이 모드가 바뀌었으면 넣지 않는다(상태 None · Codex 리뷰 30차).
            if expected_mode is not None and str(mode) != str(expected_mode):
                return None, False
            settings = self.settings_for(mode)
            frames = settings.setdefault("character_frames", [])
            sessions = [frame for frame in frames
                        if isinstance(frame, dict) and frame.get("session_wildcard") and _state_of(frame) == "active"]
            # 랜덤 슬롯이 꺼지면서 자리가 난다. 그래도 켤 자리가 없으면 고정하지 않는다 - 꺼진 채 고정되면 뜻이 없다.
            limit = max_enabled_characters(mode)
            others = self._enabled_set({"character_frames": [
                frame for frame in frames if not any(frame is session for session in sessions)]})
            # 같은 글의 활성 슬롯 가운데 **따로 서고 얼지 않은** 첫 슬롯을 다시 쓴다 - 첫 중복만 보면 그것이 자식 · 얼린 슬롯일 때
            # 뒤의 쓸 수 있는 슬롯을 놓쳐 누를 때마다 같은 캐릭터가 늘었다(Codex 리뷰 27차).
            mark = _set_mark(prompt, "")
            frozen = read_frozen_character_slots(self.context) or {}
            reusable = next((frame for frame in frames
                             if isinstance(frame, dict) and _state_of(frame) == "active" and mark is not None
                             and _set_mark(frame.get("prompt"), frame.get("uc")) == mark
                             and not str(frame.get("connect_to") or "").strip()
                             and str(_frame_uuid(frame) or "") not in frozen), None)
            if limit and len(others - {str(_frame_uuid(reusable) or "") if reusable is not None else ""}) >= limit:
                return self._state_with_notice(self._limit_notice(mode)), False
            if reusable is not None:
                target = reusable
                _adopt_new_head(target, prompt)
            elif not _slots_full(frames):
                target = {"prompt": str(prompt or ""), "uc": "", "is_enabled": True, "is_muted": False,
                          "slot_state": "active", "custom_name": str(custom_name or "")}
                frames.append(target)
            else:
                return self._state_with_notice(
                    f"활성 캐릭터 슬롯이 꽉 차 고정하지 못했습니다(최대 {MAX_CHARACTER_SLOTS}개)."), False
            target["is_muted"] = False
            target["is_enabled"] = True
            target["from_scene"] = False
            for frame in sessions:
                frame["is_muted"] = True
                frame["is_enabled"] = False
                # 랜덤 슬롯의 Connect 자식도 함께 끈다(화면의 ✘ 와 같다) - 고정 대상은 자식이 아니다(위).
                for child in self._connected_children(frames, frame):
                    if child is not target:
                        child["is_muted"] = True
                        child["is_enabled"] = False
            # 슬롯 넣기와 같이 이번 회의 조건부 캐릭터(프롬프트 맥락의 override)를 버린다 - 안 버리면 생성이 고정한 캐릭터보다
            # 옛 Random 의 조건부 결과를 먼저 쓴다(Codex 리뷰 25차 · `set_session_wildcard_slot` 과 같은 처리).
            prompt_context = getattr(self.context, "current_prompt_context", None)
            metadata = getattr(prompt_context, "metadata", None)
            if isinstance(metadata, dict):
                metadata.pop("conditional_character_overrides", None)
                metadata.pop("_conditional_character_slots", None)
                metadata.pop("conditional_character_skips", None)
            self.save_settings(mode, settings)
            clear_character_roll_snapshot(self.context, mode)
            return self.state(), True

    def _state_with_notice(self, message: str) -> dict[str, Any]:
        """아무것도 고치지 않고 지금 상태를 돌려주되, **명령을 보낸 창에만** 까닭을 알린다
        (`module_commands` 가 `_headless_extra_messages` 를 떼어 그 소켓에만 보낸다 - 상태는 모두에게 간다)."""
        from core.headless_payload_utils import toast

        state = self.state()
        state["_headless_extra_messages"] = [toast(message, level="error")]
        return state

    def _key_for_slot(self, key: str, slot_uuid: str) -> str | None:
        """인덱스 주소의 번호를 그 uuid 가 **지금 있는 자리**로 고친다. 그 칸이 없으면 None."""
        from core.character_settings import _frame_uuid

        match = _INDEXED_KEY.match(str(key or ""))
        if not match:
            return key
        frames = self.settings_cache().get("character_frames") or []
        for index, frame in enumerate(frames):
            if isinstance(frame, dict) and str(_frame_uuid(frame) or "") == slot_uuid:
                return f"{match.group('head')}{index}"
        return None

    def _set_param_locked(self, key: str, value: Any, *, mode: str | None = None) -> dict[str, Any] | None:
        context = self.context
        # 모드를 주면 그 모드의 설정(세션 풀 슬롯 삭제 - 풀을 만든 모드), 아니면 예전대로 지금 모드(`settings_cache`).
        explicit = mode is not None
        mode = mode if explicit else context.get_api_mode()
        settings = self.settings_for(mode) if explicit else self.settings_cache()
        frames = settings.setdefault("character_frames", [])
        # SSOT snapshot bookkeeping:
        #   - content edits invalidate the snapshot (next authoritative roll reflects
        #     the new content),
        #   - "preview_refresh" performs ONE fresh roll and stores it (manual seed),
        #   - "activated" / "reroll_on_generate" toggles do NOT touch the snapshot.
        invalidate_snapshot = False
        refresh_snapshot = False
        refresh_slot = ""
        # 이번 회에 조건부 규칙이 정해 둔 캐릭터(프롬프트 컨텍스트의 override)를 그대로 둘 것인가. 보관함의 글만
        # 고친 명령은 다음 생성에 닿지 않으므로 둔다 - 기본은 예전처럼 버린다.
        keep_round = False
        # 같은 캐릭터가 들어와 이미 있는 슬롯을 켰을 때 명령을 보낸 창에 알릴 말(사용자 지정 2026-10-15).
        dedupe_notice = ""
        if key == "activated":
            settings["is_active"] = context._coerce_bool(value)
        elif key == "reroll_on_generate":
            from core.character_settings import reroll_key

            settings[reroll_key(mode)] = context._coerce_bool(value)
        elif key in OPTION_KEYS:
            # ComfyUI [붙여쓰기] · 삽입 옵션 - 끼우는 모양만 바꾼다. 굴려 둔 값 · 이번 회의 조건부 캐릭터는 그대로다.
            settings[key] = context._coerce_bool(value)
            keep_round = True
        elif key.startswith(("name_weight_", "rest_weight_", "char_weight_")):
            weight, _, _number = key.rpartition("_")
            index = context._index_from_key(key, f"{weight}_")
            # 가중치는 이미 있는 칸에만 - 번호가 어긋나도 빈 칸을 새로 만들지 않는다
            if index is None or not 0 <= index < len(frames) or not isinstance(frames[index], dict):
                return None
            frames[index][weight] = clean_weight(value, clean_weight(frames[index].get(weight)))
            keep_round = True
        elif key == "position_mode":
            # POS: AUTO -> CUSTOM -> RAND -> AUTO (사용자 지정).
            # 스냅샷은 건드리지 않는다 - 좌표는 굴림의 일부가 아니다.
            # CUSTOM 으로 들어오는 순간 빈 좌표에 AUTO 자리를 뿌린다(save_settings).
            # 사용자가 보던 배치에서 이어 옮기게 하려는 것이고, 배치 규칙을 파이썬
            # 한 곳에만 두려는 것이다 - 프런트가 같은 표를 또 들면 언젠가 갈린다.
            from core.character_settings import normalize_position_mode

            settings["position_mode"] = normalize_position_mode(value)
            settings["use_custom_positions"] = settings["position_mode"] == "custom"
        elif key == "use_custom_positions":
            # 옛 이름. 정규화가 `position_mode` 를 우선하므로 **둘 다** 써야 먹는다
            # - 미러만 바꾸면 다음 정규화에서 옛 모드로 조용히 되돌아간다.
            settings["use_custom_positions"] = context._coerce_bool(value)
            settings["position_mode"] = "custom" if settings["use_custom_positions"] else "auto"
        elif key.startswith("char_pos_"):
            index = context._index_from_key(key, "char_pos_")
            if index is not None:
                from core.character_settings import normalize_position

                frame = self.ensure_frame(frames, index)
                raw = value
                if isinstance(raw, str):
                    parts = [part.strip() for part in raw.split(",")]
                    raw = {"x": parts[0], "y": parts[1]} if len(parts) == 2 else None
                frame["position"] = normalize_position(raw)
        elif key == "bulk_characters":
            # 메타데이터 뷰어의 캐릭터 일괄 적용. 값은 JSON 문자열이다
            # (`{characters, characters_uc, existing}`). 커밋 규약은
            # `_apply_bulk_characters_locked` 가 스스로 지키므로 여기서 끝낸다.
            payload = value
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except (TypeError, ValueError):
                    payload = None
            if not isinstance(payload, dict):
                return None
            return self._apply_bulk_characters_locked(
                payload.get("characters") or [],
                payload.get("characters_uc") or [],
                str(payload.get("existing") or "inactive"),
            )
        elif key == "add_character":
            # ⚠️ 상한을 **만들 때** 막는다. 넘겨서 보내면 `NAICharacterData` 가 거부하고,
            #    그러면 생성 자체가 막힌다(예전에는 캐릭터가 통째로 빠진 채 나갔다).
            #    화면도 상한에서 [+ Add] 를 잠그지만, 여기가 마지막 문이다.
            #
            # ⚠️ **활성만 센다.** 처음엔 `len(frames)` 로 셌는데, 그러면 히스토리가
            #    슬롯 자리를 먹는다 - 사용자 화면에서 `1 active · 39 stored` 인데
            #    `+ Add Character (40/25)` 로 잠겨 캐릭터를 못 늘렸다(제보).
            #    상한은 **NAI 로 나가는 개수**의 상한이고, 히스토리는 나가지 않는다.
            #
            # ⚠️ **값을 읽는다**(사용자 지정 2026-09-02, Fable 조사). 예전에는 값을
            #    통째로 무시해서, 채워진 슬롯을 만들려면 두 번 왕복해야 했다
            #    (`add_character` -> 에코를 기다려 N 을 찾고 -> `char_prompt_N`).
            #    그 사이 다른 클라이언트의 에코가 끼면 **남의 슬롯을 덮는다.**
            #    이제 JSON 하나로 끝난다 - 에셋·도감·끌어 놓기가 같은 목을 쓴다.
            #    `'true'` 같은 옛 값은 그대로 빈 슬롯을 만든다(하위 호환).
            seed = {}
            if isinstance(value, dict):
                seed = value
            elif isinstance(value, str) and value.strip().startswith("{"):
                try:
                    parsed = json.loads(value)
                except (TypeError, ValueError):
                    parsed = None
                if isinstance(parsed, dict):
                    seed = parsed
            duplicate = _active_duplicate(frames, seed.get("prompt"), seed.get("uc"))
            if duplicate is not None:
                # 같은 캐릭터가 이미 슬롯에 있다 - 넣지 않고 그 슬롯을 켠다. 상한보다 먼저 본다(자리를 안 먹는다).
                dedupe_notice, invalidate_snapshot = self._wake_duplicate(frames, duplicate)
            elif not _slots_full(frames):
                muted = bool(seed.get("muted"))
                made = {
                    "prompt": str(seed.get("prompt") or ""),
                    "uc": str(seed.get("uc") or ""),
                    "is_enabled": not muted,
                    "is_muted": muted,
                    "slot_state": "active",
                    "custom_name": str(seed.get("custom_name") or ""),
                }
                # 자리를 지정했으면 그 번째 활성 자리에 꽂는다(끌어 놓기가 쓴다).
                # ⚠️ `char_reorder_` 와 **같은 셈법**이다 - 갈라 두면 하나가 어긋난다.
                try:
                    at = int(str(seed.get("at")).strip())
                except (TypeError, ValueError):
                    at = -1
                if at >= 0:
                    spots = [i for i, other in enumerate(frames)
                             if isinstance(other, dict) and _state_of(other) == "active"]
                    frames.insert(spots[at] if at < len(spots) else len(frames), made)
                else:
                    frames.append(made)
                invalidate_snapshot = True
        elif key == "preview_refresh":
            refresh_snapshot = True
        elif key == "preview_refresh_slot":
            # 퀵 패널 [Refresh] - 이 슬롯(과 그 Connect 자식)만 다시 굴린다(사용자 지정 2026-09-24).
            refresh_slot = str(value or "").strip()
        elif key.startswith("remove_character_"):
            index = context._index_from_key(key, "remove_character_")
            # ⚠️ `len(frames) > 1` 은 **슬롯 칸을 비우지 않으려는** 규칙인데, 히스토리의
            #    ✕(영구 삭제)까지 같은 문을 지나서 마지막 하나가 남으면 눌러도 아무
            #    일이 없었다(Codex CONCERN 5 · 실측 1 -> 1).
            #    **저장된 것은 언제나 지운다** - 슬롯 칸의 개수와 무관하다.
            _target = frames[index] if index is not None and 0 <= index < len(frames) else None
            _stored = isinstance(_target, dict) and _state_of(_target) != "active"
            # ⚠️ 워크스페이스의 ✕ 는 **빈 슬롯이면** 지우고 아니면 히스토리로 보낸다 - 그 판단을 화면이 한다.
            #    화면이 낡았으면(누르는 동안 · 명령이 오는 동안 다른 창이 그 슬롯에 글을 넣었다) 글이 든 슬롯이
            #    영구 삭제된다(Codex 리뷰 2026-10-05). 화면은 '비었으면' 이라는 뜻을 함께 보내고(`if_empty`),
            #    여기서 **지금의 내용**으로 확인한다 - 비어 있지 않으면 아무것도 안 하고 지금 상태를 돌려준다.
            #    조건 없는 삭제(퀵 패널의 − · 히스토리의 ✕ · 옛 화면의 `true`)는 그대로다.
            if str(value or "").strip().lower() == "if_empty" and not _slot_is_untouched(_target):
                return self.state()
            # `{"if_match": {prompt, uc}}` = 지금도 그 캐릭터인 활성 슬롯일 때만 지운다. 사용자가 '이 캐릭터를 걷어라' 고
            # 짚은 것이라 마지막 하나여도 지운다(캐릭터 0 은 유효한 상태 - 아래 주석).
            expected = _remove_if_match(value)
            if expected is _INVALID_CONDITION or (expected is not None and not _same_active_character(_target, expected)):
                return self.state()
            # 세션 와일드카드 슬롯은 마지막 하나여도 뺀다 - 이 세션에만 있는 임시 칸이다(사용자 지시 2026-10-19).
            if _target is not None and (len(frames) > 1 or _stored or bool(_target.get("session_wildcard"))
                                        or expected is not None):
                # 삭제로 활성이 0이 될 수 있다. 승격시키지 않는다 - 캐릭터 0은
                # 유효한 상태이고(모듈을 끄거나 Cold 로 비우는 경로가 이미 그렇다)
                # 사용자가 지우려던 것을 되살리는 쪽이 더 놀랍다.
                frames.pop(index)
                invalidate_snapshot = True
        elif key.startswith("char_prompt_"):
            index = context._index_from_key(key, "char_prompt_")
            if index is not None:
                frame = self.ensure_frame(frames, index)
                # 랜덤 슬롯은 앞머리 `__키__` 를 지킨다 - 고치면 와일드카드가 끊겨 키 글자가 그대로 나간다(사용자 제보 2026-10-19).
                frame["prompt"] = (keep_session_prefix(frame.get("prompt"), value) if frame.get("session_wildcard")
                                   else str(value or ""))
                # ⚠️ 사용자가 손댄 칸은 **더 이상 씬의 것이 아니다.** 이 표식을 안 지우면
                #    다음 씬을 불러올 때 "이전 씬이 남긴 칸" 으로 보고 통째로 버린다 -
                #    공들여 고친 내용이 사라진다(Codex 리뷰 CONCERN).
                frame["from_scene"] = False
                invalidate_snapshot = True
        elif key.startswith("char_uc_"):
            index = context._index_from_key(key, "char_uc_")
            if index is not None:
                frame = self.ensure_frame(frames, index)
                frame["uc"] = str(value or "")
                frame["from_scene"] = False
                invalidate_snapshot = True
        elif key.startswith("char_active_"):
            index = context._index_from_key(key, "char_active_")
            if index is not None:
                frame = self.ensure_frame(frames, index)
                active = context._coerce_bool(value)
                frame["is_enabled"] = active
                frame["slot_state"] = "active" if active else "inactive"
                invalidate_snapshot = True
        elif key.startswith("char_muted_"):
            # ✔/✘ - **제자리에서** 끈다. 무리는 그대로라 번호도 그대로다.
            # `char_active_N`(옛 체크박스)과 다르다 - 그건 무리를 옮긴다.
            index = context._index_from_key(key, "char_muted_")
            if index is not None:
                frame = self.ensure_frame(frames, index)
                muted = context._coerce_bool(value)
                frame["is_muted"] = muted
                # 파생값도 함께 세운다 - 정규화가 다시 세우지만, 이 사이에
                # 프레임을 읽는 경로(스냅샷 무효화 판정 등)가 옛 값을 본다.
                frame["is_enabled"] = (
                    str(frame.get("slot_state") or "") == "active" and not muted
                )
                # Connect 자식은 **원본과 함께 움직인다**(사용자 지정). 원본이 꺼지면
                # 자식은 물려받을 것이 없어져 자기 추가분만 남는다 - 그 상태를 화면에
                # 남겨 두느니 같이 끈다.
                for child in self._connected_children(frames, frame):
                    child["is_muted"] = muted
                    child["is_enabled"] = (
                        str(child.get("slot_state") or "") == "active" and not muted
                    )
                invalidate_snapshot = True
        elif key.startswith("char_reorder_"):
            # 활성 무리의 **몇 번째 자리**로 옮긴다(사용자 지정 2026-09-02: 슬롯 사이에
            # 끼워 넣기). 비활성이면 활성으로 올리면서 그 자리에 꽂는다.
            #
            # ⚠️ 화면 순서 = 배열 순서다(`sort_character_frames` 는 무리별로만 모으고
            #    무리 안 상대 순서는 보존한다). 그래서 배열에서 옮기는 것으로 충분하다.
            index = context._index_from_key(key, "char_reorder_")
            if index is not None and 0 <= index < len(frames):
                try:
                    target = int(str(value).strip())
                except (TypeError, ValueError):
                    target = -1
                duplicate = (_active_duplicate(frames, frames[index].get("prompt"), frames[index].get("uc"))
                             if target >= 0 and isinstance(frames[index], dict)
                             and _state_of(frames[index]) != "active" else None)
                if duplicate is not None:
                    # 보관함에서 끌어 넣었는데 같은 캐릭터가 이미 슬롯에 있다 - 옮기지(사본을 만들지) 않고 그 슬롯을
                    # 켠다(사용자 지정 2026-10-15). 끌어 온 것은 보관함에 그대로 남는다.
                    dedupe_notice, invalidate_snapshot = self._wake_duplicate(frames, duplicate)
                    target = -1
                if target >= 0:
                    # ⚠️ target 은 **지금 보이는 목록**의 자리다. 자기보다 아래로 옮기면
                    #    자기가 빠지면서 뒤가 한 칸 당겨지므로 그만큼 빼 준다. 안 그러면
                    #    '바로 아래로' 가 늘 한 칸씩 더 내려간다.
                    before = [i for i, other in enumerate(frames)
                              if isinstance(other, dict) and _state_of(other) == "active"]
                    if index in before and before.index(index) < target:
                        target -= 1
                    # ⚠️ **자식을 데리고 간다.** Connect 는 '앞 슬롯을 물려받는다' 는
                    #    관계라, 원본만 아래로 옮기면 자식보다 뒤로 가면서
                    #    `_prune_character_links` 가 자식의 링크를 **조용히 지운다.**
                    #    `char_slot_state_` 도 같은 이유로 함께 옮긴다.
                    frame = frames[index]
                    if _is_stored_keepsake(frame):
                        # 보관함(즐겨찾기·그룹)에서 끌어왔다 - 원본은 두고 **사본**을 꽂는다
                        # (사용자 결정 2026-09-13, ↩ 와 같은 규칙). 사본은 링크가 없으니
                        # 자식도 없다. 상한은 ↩ 와 같은 잣대로 막는다.
                        if _slots_full(frames):
                            return None
                        frame = _clone_for_restore(frame)
                        party = [frame]
                        travelling = set()
                    else:
                        party = [frame, *self._connected_children(frames, frame)]
                        # ⚠️ `list.remove` 는 == 로 찾는다. 프레임은 같은 모양이 될 수
                        #    있으니 **정체**로 빼낸다.
                        travelling = {id(member) for member in party}
                    frames[:] = [f for f in frames if id(f) not in travelling]
                    frame["slot_state"] = "active"
                    # ⚠️ `is_enabled` 는 손대지 않는다 - **파생값**이라 정규화가
                    #    `slot_state`+`is_muted` 로 다시 만든다
                    #    (character_settings: "is_enabled": slot_state == active and not is_muted).
                    #    여기서 또 쓰면 두 곳이 같은 값을 정하게 되어, 한쪽만 고치는 날
                    #    조용히 어긋난다. 실측: 이 줄을 True 로 부러뜨려도 결과가 같았다.
                    # 남은 것들 중 활성의 자리를 세어 target 번째 앞에 꽂는다.
                    # 범위를 넘기면 맨 뒤에 둔다 - 정렬이 활성 무리로 끌어올린다.
                    spots = [i for i, other in enumerate(frames)
                             if isinstance(other, dict) and _state_of(other) == "active"]
                    at = spots[target] if target < len(spots) else len(frames)
                    frames[at:at] = party
                    invalidate_snapshot = True
        elif key.startswith("char_slot_state_"):
            index = context._index_from_key(key, "char_slot_state_")
            if index is not None:
                frame = self.ensure_frame(frames, index)
                requested = str(value or "").strip().lower()
                if requested == "restore":
                    requested = str(frame.get("return_slot_state") or "inactive")
                if requested == "active" and _state_of(frame) != "active":
                    duplicate = _active_duplicate(frames, frame.get("prompt"), frame.get("uc"))
                    if duplicate is not None:
                        # 보관함에서 ↩ 했는데 같은 캐릭터가 이미 슬롯에 있다 - 올리지 않고 그 슬롯을 켠다(사용자 지정
                        # 2026-10-15). 상한보다 먼저 본다 - 가득 차 있어도 이미 있는 것을 켜는 일은 자리를 안 먹는다.
                        # 보관함 쪽은 그대로 남는다(그냥 히스토리면 다음 내림 때 중복 정리가 걷는다). 아래 블록은 건너뛴다.
                        dedupe_notice, invalidate_snapshot = self._wake_duplicate(frames, duplicate)
                        requested = ""
                if requested in {"active", "inactive", "cold"}:
                    # ⚠️ **복원도 상한을 넘을 수 없다**(Codex BLOCK 1 · 실측 25 -> 26).
                    #    `add_character` 만 막고 있었는데 히스토리의 ↩ 는 이 길로
                    #    들어와 26번째를 만들었다 - 그러면 다음 Generate 가 통째로
                    #    막힌다(NAICharacterData: Maximum 25 characters allowed).
                    #    ⚠️ 이미 활성인 것을 다시 활성으로 쓰는 것은 개수가 안 느니
                    #       막지 않는다(자리 이동·자식 동반 이동이 그 길을 쓴다).
                    _was = str(frame.get("slot_state") or "") == "active"
                    if (requested == "active" and not _was
                            and _slots_full(frames)):
                        return None
                    # ⚠️ 자식도 같은 무리로 옮긴다. 원본만 비활성으로 내리면 정렬이
                    #    원본을 자식 **뒤로** 보내고, 그러면 "앞만 가리킨다" 규칙에
                    #    걸려 `_prune_character_links` 가 자식의 링크를 지운다.
                    #    함께 옮기면 무리 안 상대 순서가 보존돼(안정 정렬) 링크가 산다.
                    # ⏰ 활성에서 **내려올 때** 시각을 찍는다 - 히스토리 정렬과
                    #    500개 잘라내기의 잣대다. ⚠️ 상태를 바꾸는 **이 자리에서**
                    #    찍는다 - 프론트가 따로 보내게 하면 한쪽만 도착해 순서가 엉킨다.
                    was_active = str(frame.get("slot_state") or "") == "active"
                    targets = [frame, *self._connected_children(frames, frame)]
                    vanish = False
                    if requested == "active" and _is_stored_keepsake(frame):
                        # 보관함(즐겨찾기·그룹)에서 ↩ - 원본은 목록에 남기고 **사본**을
                        # 활성으로(사용자 결정 2026-09-13, 버그 리포트 #3). 전에는 같은
                        # 레코드를 옮겨서 즐겨찾기 탭에서 사라졌고, 슬롯에서 고치면
                        # 원본이 바뀌었다. 사본은 링크가 없으니 자식도 없다.
                        clone = _clone_for_restore(frame)
                        frames.append(clone)          # 정렬이 활성 무리 맨 뒤로 올린다
                        targets = [clone]
                    elif (requested != "active" and was_active
                            and str(frame.get("origin_uuid") or "")):
                        # 사본을 내린다. 원본과 **같으면 소멸**(같은 것을 두 번 보관하지
                        # 않는다), 다르면 표식을 떼고 일반 히스토리로 간다.
                        origin = _find_by_uuid(frames, str(frame.get("origin_uuid") or ""))
                        if origin is not None and _content_fingerprint(origin) == _content_fingerprint(frame):
                            vanish = True
                        else:
                            frame["origin_uuid"] = ""
                    if vanish:
                        # ⚠️ 사라지는 것은 **사본 하나**다. 그것을 물고 있던 자식은 자기 글이 있는 다른 칸이라,
                        #    함께 지우면 사용자가 쓴 것이 사라진다(Codex 리뷰 2026-10-05). 자식은 아래에서 여느
                        #    내림과 똑같이 히스토리로 내린다 - 물 곳이 없어진 링크는 정규화가 지운다.
                        frames[:] = [f for f in frames if f is not frame]
                        targets = targets[1:]
                    if was_active and requested != "active":
                        import time

                        stamp = time.time()
                        for target in targets:
                            target["used_at"] = stamp
                    for target in targets:
                        if requested == "cold":
                            target["return_slot_state"] = str(target.get("slot_state") or "inactive")
                        target["slot_state"] = requested
                        target["is_enabled"] = (
                            requested == "active" and not bool(target.get("is_muted"))
                        )
                    invalidate_snapshot = True
        elif key.startswith("char_slot_name_"):
            index = context._index_from_key(key, "char_slot_name_")
            if index is not None:
                self.ensure_frame(frames, index)["custom_name"] = str(value or "")
                invalidate_snapshot = True
        elif key == "char_update":
            # 보관함 카드의 [편집] - 히스토리 · 즐겨찾기 · 그룹의 캐릭터를 **그 자리에서** 고친다(사용자 지정
            # 2026-10-05: 이름 붙이기 + 원본 편집). 값은 `{uuid, custom_name?, prompt?, uc?}` - 보낸 칸만 고친다.
            #
            # ⚠️ **uuid 로 찾는다.** 다른 명령처럼 번호로 받으면, 편집 칸을 열어 둔 사이 배열이 바뀌었을 때
            #    (슬롯을 내렸다 · 다른 창 · 일괄 적용) [저장] 이 남의 캐릭터를 덮는다 - 프롬프트에는 되돌리기가 없다.
            # ⚠️ 화면은 [저장] 을 눌렀을 때만 이것을 보낸다(칠 때마다 보내지 않는다). 2026-09-02 에 이 카드를
            #    읽기 전용으로 둔 까닭 - 손이 미끄러져 고쳐지면 되돌릴 길이 없다 - 은 그대로다.
            payload = value
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except (TypeError, ValueError):
                    payload = None
            if not isinstance(payload, dict):
                return None
            frame = _find_by_uuid(frames, str(payload.get("uuid") or "").strip())
            if frame is None:
                # 편집하던 사이 다른 곳에서 지워졌다. 번호로 받았다면 여기서 빈 칸을 새로 만들었을 것이다.
                return self._state_with_notice("편집하던 캐릭터가 목록에 없어 저장하지 못했습니다.")
            edited = {field: str(payload.get(field) or "")
                      for field in ("custom_name", "prompt", "uc") if field in payload}
            if "custom_name" in edited:
                edited["custom_name"] = edited["custom_name"].strip()
            if _state_of(frame) != "active" and _slot_is_untouched({**frame, **edited}):
                # ⚠️ 셋을 다 비운 보관함 칸은 정규화가 '빈 히스토리' 로 걷어 간다(`drop_empty_history`) -
                #    그대로 받으면 [저장] 이 곧 **영구 삭제**다. 지우는 길은 ✕ 하나여야 한다.
                return self._state_with_notice("이름 · 프롬프트 · 네거티브를 모두 비우면 저장할 수 없습니다.")
            frame.update(edited)
            frame["from_scene"] = False     # 사용자가 손댄 칸은 씬의 것이 아니다(`char_prompt_` 와 같다)
            # 보관함의 글은 다음 생성에 안 나간다 - 굴려 둔 값도, 조건부 규칙이 이번 회에 정해 둔 캐릭터도 버릴
            # 까닭이 없다(버리면 이름 하나 바꿨다고 다음 Generate 가 다른 캐릭터로 나간다 - Codex 리뷰 2026-10-05).
            # 그 사이 슬롯으로 올라간 캐릭터였다면 슬롯 글 편집과 똑같이 둘 다 버린다.
            invalidate_snapshot = _state_of(frame) == "active"
            keep_round = not invalidate_snapshot
        elif key.startswith("char_favorite_"):
            index = context._index_from_key(key, "char_favorite_")
            if index is not None:
                frame = self.ensure_frame(frames, index)
                frame["favorite"] = context._coerce_bool(value)
                if frame["favorite"]:
                    # ⚠️ 사용자가 남기겠다고 표시한 칸은 **더 이상 씬의 것이 아니다**(프롬프트를 고친 칸과
                    #    같다). 표식을 안 지우면 별을 뗀 뒤 다음 씬이 '이전 씬이 남긴 칸' 으로 보고 버린다.
                    frame["from_scene"] = False
                # ⚠️ 스냅샷을 무효화하지 **않는다** - 즐겨찾기는 프롬프트를 안 바꾼다.
                #    무효화하면 별 하나 눌렀다고 굴린 캐릭터가 다시 굴러 버린다.
        elif key == "add_group":
            from core.character_settings import normalize_groups

            name = str(value or "").strip()
            if name:
                settings["groups"] = normalize_groups([*(settings.get("groups") or []), name], frames)
        elif key == "remove_group":
            from core.character_settings import normalize_groups

            name = str(value or "").strip()
            # 그룹을 지우면 안에 든 캐릭터는 **그룹 없음**으로 남는다 - 캐릭터를 지우지 않는다.
            for frame in frames:
                if isinstance(frame, dict) and str(frame.get("group") or "").strip() == name:
                    frame["group"] = ""
            settings["groups"] = normalize_groups(
                [g for g in (settings.get("groups") or []) if str(g).strip() != name], frames)
        elif key.startswith("char_copy_to_group_"):
            # 활성 슬롯을 그룹에 **복제본으로** 넣는다(사용자 지정 2026-09-02:
            # "그룹에서는 복제본을 삽입합니다"). 원본은 슬롯에 그대로 남는다 -
            # 슬롯을 비우지 않고 지금 조합만 챙겨 두는 동작이다.
            #
            # ⚠️ 스냅샷은 건드리지 않는다 - 활성 내용이 하나도 안 바뀐다.
            from core.character_settings import _new_character_uuid

            index = context._index_from_key(key, "char_copy_to_group_")
            if index is not None and 0 <= index < len(frames):
                source = frames[index]
                if isinstance(source, dict):
                    import copy as _copy
                    import time

                    clone = _copy.deepcopy(source)
                    # ⚠️ 새 정체를 준다. uuid 를 물려받으면 좌표·Connect·스냅샷이
                    #    원본과 같은 것을 가리켜 둘이 서로를 덮어쓴다.
                    clone.pop("slot_uuid", None)
                    clone.pop("id", None)
                    clone.pop("return_slot_state", None)
                    clone["uuid"] = _new_character_uuid()
                    clone["slot_state"] = "inactive"
                    clone["group"] = str(value or "").strip()
                    # ⚠️ 씬 표식은 물려받지 않는다. 그룹에 넣은 것은 **사용자가 남긴 것**이다 - 표식이
                    #    따라오면 다음 씬을 불러올 때 찌꺼기로 보고 지운다(2026-10-05 재현).
                    clone["from_scene"] = False
                    # ⚠️ 링크는 지운다. 복제본은 **글의 사본**이지 관계의 사본이
                    #    아니다 - 물고 있는 채로 두면 순서에 따라 조용히 잘리거나
                    #    (`_prune_character_links`) 사슬 금지에 걸린다.
                    clone["connect_to"] = ""
                    # 히스토리는 최근 순이다 - 방금 넣은 것이 위로 온다.
                    clone["used_at"] = time.time()
                    frames.append(clone)
        elif key.startswith("char_group_"):
            index = context._index_from_key(key, "char_group_")
            if index is not None:
                frame = self.ensure_frame(frames, index)
                frame["group"] = str(value or "").strip()
                if frame["group"]:
                    frame["from_scene"] = False     # 그룹에 넣은 칸은 사용자의 것이다(`char_favorite_` 와 같다)
                # 그룹도 프롬프트와 무관하다 - 스냅샷을 건드리지 않는다.
        elif key.startswith("char_connect_"):
            # Connect - 앞선 활성 슬롯의 전개 결과를 물려받는다. 값은 원본 슬롯의
            # **uuid**(빈 문자열이면 연결 해제).
            #
            # 여기서는 넘어온 값을 그대로 적기만 한다. 유효성(자기 참조 · 없는 uuid ·
            # 뒤를 가리킴)은 `normalize_character_settings` 안의
            # `_prune_character_links` 가 저장·로드 양쪽에서 판정한다 — 순서가 걸린
            # 판정이라 프레임을 정렬한 뒤에 해야 옳고, 그 자리가 거기다.
            index = context._index_from_key(key, "char_connect_")
            if index is not None:
                frame = self.ensure_frame(frames, index)
                previous = str(frame.get("connect_to") or "")
                frame["connect_to"] = str(value or "").strip()
                self._sync_connect_markers(frames, previous, frame["connect_to"])
                invalidate_snapshot = True
        else:
            return None
        prompt_context = getattr(context, "current_prompt_context", None)
        metadata = getattr(prompt_context, "metadata", None)
        if isinstance(metadata, dict) and not keep_round:
            metadata.pop("conditional_character_overrides", None)
            metadata.pop("_conditional_character_slots", None)
            metadata.pop("conditional_character_skips", None)
        if self.save_settings(mode, settings):
            dedupe_notice = self._limit_notice(mode)        # 켰다는 말보다 켜지 못했다는 말이 먼저다
        # SSOT snapshot maintenance (after save so the roll sees the latest frames).
        if refresh_slot:
            from core.character_settings import roll_character_slot

            roll_character_slot(context, refresh_slot, mode=mode, settings=settings)
        elif refresh_snapshot:
            from core.character_settings import roll_character_params

            roll_character_params(
                context,
                mode=mode,
                settings=settings,
                reuse_current_context=False,
            )
        elif invalidate_snapshot:
            from core.character_settings import clear_character_roll_snapshot

            # The panel edits the active mode's frames — invalidate only that mode's
            # snapshot so an unrelated mode's valid roll is preserved.
            clear_character_roll_snapshot(context, mode)
        if dedupe_notice:
            from core.headless_payload_utils import toast

            state = self.state()
            # 명령을 보낸 창에만 간다(`module_commands` 가 떼어 그 소켓에만 보낸다 - 상태는 모두에게 간다).
            state["_headless_extra_messages"] = [toast(dedupe_notice, level="info")]
            return state
        return self.state()
