from __future__ import annotations

import json
import math
import os
import random
import re
import threading
from contextlib import contextmanager
import time
import uuid
from pathlib import Path
from typing import Any

import pandas as pd

from core.prompt_context import PromptContext
from core.wildcard_processor import WildcardProcessor, split_tags_smart

# Pool routes and request pick accounting share HIDE -> commit -> snapshot order.
SESSION_POOL_LOCK = threading.Lock()


def _default_save_root() -> Path:
    user_data_dir = os.environ.get("NAIA_USER_DATA_DIR")
    if user_data_dir:
        return Path(user_data_dir).expanduser().resolve() / "save"
    return Path("save")


def _coerce_save_root(save_root: Path | str | None = None) -> Path:
    return Path(save_root).expanduser().resolve() if save_root is not None else _default_save_root()


def _legacy_save_fallback_enabled() -> bool:
    if os.environ.get("NAIA_DISABLE_LEGACY_SAVE_FALLBACK") == "1":
        return False
    if os.environ.get("NAIA_ELECTRON") == "1":
        return False
    return True


def _existing_character_settings_path(mode: str = "NAI", *, save_root: Path | str | None = None) -> Path:
    primary = character_settings_path(mode, save_root=save_root)
    if primary.exists():
        return primary
    legacy = Path("save").resolve() / primary.name
    if _legacy_save_fallback_enabled() and legacy != primary.resolve() and legacy.exists():
        return legacy
    return primary


def _save_root_from_context(app_context: Any) -> Path | None:
    runtime_paths = getattr(app_context, "runtime_paths", None)
    save_dir = getattr(runtime_paths, "save_dir", None)
    return Path(save_dir) if save_dir is not None else None


def character_settings_path(mode: str = "NAI", *, save_root: Path | str | None = None) -> Path:
    return _coerce_save_root(save_root) / f"CharacterModule_{str(mode or 'NAI').upper()}.json"


def default_character_settings() -> dict:
    return {
        "is_active": False,
        "reroll_on_generate": False,
        # 캐릭터를 프롬프트에 끼우는 모드(ANIMA · ComfyUI · WEBUI)의 같은 선택. 기본값이 달라 따로 든다 - `reroll_key`.
        "reroll_on_generate_local": True,
        "group_colors": {},
        "character_frames": [],
        # 사용자가 만든 그룹 이름들. 프레임에 붙은 그룹과 **합집합**으로 읽는다 -
        # 빈 그룹(아직 아무도 안 넣은)을 만들 수 있어야 하므로 따로 든다.
        "groups": [],
    }


# Cold 는 **폐기된 상태**다(사용자 결정 2026-09-02). 남은 것은 그룹 이름 하나.
# ⚠️ 옛 저장본의 `group: "Cold"` 도 이 이름으로 읽는다(`_default_group`).
COLD_STORAGE_GROUP = "Cold Storage"
LEGACY_COLD_GROUP = COLD_STORAGE_GROUP
_OLD_COLD_NAME = "Cold"

# 히스토리 상한 (사용자 지정 2026-09-01: "최대 500개까지 사용했던 캐릭터 슬롯을 누적").
#
# ⚠️ 예전 비활성 무리는 **상한이 없었다** - 슬롯을 만들수록 목록이 끝없이 길어져
#    스크롤이 늘어졌다(주요 제보). 히스토리가 그 역할을 대신하되 여기서 끊는다.
HISTORY_LIMIT = 500

# 화면에 알려 줄 슬롯 상한. 실제 차단은 `HeadlessCharacterService` 가 한다.
MAX_CHARACTER_SLOTS_HINT = 25


def reroll_key(mode: str) -> str:
    """[생성 때 재굴림] 을 담는 설정 이름. 끼우는 모드는 기본이 **켬**이다(제보 2026-12-30).

    그 모드의 캐릭터는 보내기 직전에야 프롬프트에 붙는데, NAI 처럼 Random 때 뽑은 값을 다시 쓰면 와일드카드가 매 장
    같은 글로 나갔다. 옛 저장본의 `reroll_on_generate: false` 는 고른 값인지 기본값인지 알 수 없어 이름을 나눴다."""
    from core.comfyui_character_prompt import inserts_into_prompt

    return "reroll_on_generate_local" if inserts_into_prompt(mode) else "reroll_on_generate"


def rerolls_on_generate(settings: Any, mode: str) -> bool:
    """그 모드에서 Generate 때마다 캐릭터 와일드카드를 새로 뽑는가."""
    key = reroll_key(mode)
    return bool((settings if isinstance(settings, dict) else {}).get(key, default_character_settings()[key]))


def max_enabled_characters(mode: str) -> int:
    """그 모드에서 **켜 둘 수 있는** 캐릭터 수(0 = 따로 없음 - 슬롯 상한만). ComfyUI · WEBUI 는 캐릭터를 프롬프트 글
    하나에 끼우므로 6명까지다. 슬롯은 더 만들어 두고 골라 켤 수 있다(사용자 지정 2026-12-29)."""
    from core.comfyui_character_prompt import MAX_CHARACTERS, inserts_into_prompt

    return MAX_CHARACTERS if inserts_into_prompt(mode) else 0


def _as_used_at(value: Any) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def drop_empty_history(frames: list[dict]) -> list[dict]:
    """히스토리에 남은 **빈** 슬롯을 걷는다.

    사용자 지정 2026-09-02: "저런 (비어 있음) 같은 경우 그냥 즉시 삭제되면 좋겠어요."
    되살려도 할 일이 없는데 목록에서 자리는 그대로 차지한다.

    ⚠️ **활성은 건드리지 않는다.** 기본 상태의 빈 C1 이 활성이고, 그것까지 지우면
       사용자가 지금 채우려던 칸이 발밑에서 사라진다.
    ⚠️ 잣대는 `headless_character_service._slot_is_untouched` 와 같아야 한다 -
       이름만 붙였거나 좌표만 잡아 둔 자리표시자는 **빈 것이 아니다**(사용자가
       만든 것이다).
    """
    def empty(frame: dict) -> bool:
        if str(frame.get("slot_state") or "") == "active":
            return False
        if any(str(frame.get(key) or "").strip()
               for key in ("prompt", "uc", "custom_name")):
            return False
        return not isinstance(frame.get("position"), dict)

    kept = [frame for frame in frames if not empty(frame)]
    dropped = len(frames) - len(kept)
    if dropped > 0:
        print(f"[Character] dropped {dropped} empty history slot(s)", flush=True)
    return kept


def kept_by_user(frame: Any) -> bool:
    """사용자가 **남기겠다고 표시한** 칸인가 - 즐겨찾기이거나 그룹에 들었다.

    자동으로 걷는 길(히스토리 상한 · 씬 찌꺼기 걷기)은 이것을 건드리지 않는다. 손으로 모은 것을 조용히
    지우는 일이 없어야 한다(2026-10-05 유실 사고).
    """
    if not isinstance(frame, dict):
        return False
    return bool(frame.get("favorite")) or bool(str(frame.get("group") or "").strip())


def trim_history(frames: list[dict]) -> list[dict]:
    """**그냥 히스토리**를 500개로 끊는다. 활성 슬롯 · 즐겨찾기 · 그룹은 세지도 자르지도 않는다.

    상한은 '자동으로 쌓인 것' 을 끊으려는 장치다. 사용자가 남긴 것(`kept_by_user`)은 몇 개든 그대로 둔다 -
    세지도 않는다. 세면 많이 모은 사람은 히스토리가 쌓일 자리가 없다.

    ⚠️ 예전에는 보관함 전체를 세고 즐겨찾기만 앞세웠다. 그래서 그룹에 든 것이 그냥 히스토리보다 **먼저**
       잘렸다 - 옛 Cold 슬롯은 내려온 시각이 0 이라 맨 앞이었다(실측: 보관 570개에서 Cold Storage 그룹
       60개가 전부 잘리고 그냥 히스토리 450개는 다 남았다).
    ⚠️ **버릴 것을 고른다.** 남길 것을 고르는 식으로 쓰면, 조건이 어긋나는 날 나머지가 전부 지워진다.
    """
    plain = [frame for frame in frames
             if str(frame.get("slot_state") or "") != "active" and not kept_by_user(frame)]
    if len(plain) <= HISTORY_LIMIT:
        return frames
    # 최근에 쓴 것부터 세어 상한을 넘는 것 - 가장 오래된 것들이다.
    ranked = sorted(plain, key=lambda frame: _as_used_at(frame.get("used_at")), reverse=True)
    drop = {id(frame) for frame in ranked[HISTORY_LIMIT:]}
    print(f"[Character] history trimmed: dropped {len(drop)} slot(s)", flush=True)
    return [frame for frame in frames if id(frame) not in drop]


def normalize_group_colors(stored: Any, groups: list[str]) -> dict[str, int]:
    """그룹마다 배경 색조(0-359). 사용자 지정 2026-09-02: 만들 때 **무작위로** 준다.

    ⚠️ 이름에서 해시로 뽑지 않는다 - 그러면 이름을 고칠 때 색이 따라 바뀌어, 눈으로
       기억해 둔 색이 어긋난다. 한 번 준 색은 그 그룹이 사라질 때까지 그대로 둔다.
    ⚠️ 사라진 그룹의 색은 버린다 - 안 버리면 저장본이 끝없이 는다.
    """
    import random

    previous = stored if isinstance(stored, dict) else {}
    colors: dict[str, int] = {}
    for name in groups:
        raw = previous.get(name)
        try:
            hue = int(raw) % 360
        except (TypeError, ValueError):
            hue = random.randint(0, 359)
        colors[name] = hue
    return colors


def normalize_groups(stored: Any, frames: list[dict]) -> list[str]:
    """그룹 목록 = 저장된 이름 ∪ 프레임에 붙은 이름.

    순서는 저장된 순서를 지키고(사용자가 만든 차례), 프레임에서만 발견된 것은 뒤에
    붙인다. 옛 이름 "Cold" 는 Cold Storage 로 접는다.

    ⚠️ Cold Storage 를 **강제로 넣지 않는다**(사용자 지적 2026-09-02). Cold 로 보내는
       길이 이제 없으므로 이 그룹은 옛 저장본을 옮겨 담는 **일회성 버킷**이다 - 옛
       cold 슬롯이 있을 때 한 번 생기고, 사용자가 지우면 다른 그룹처럼 사라진다.
    """
    seen: list[str] = []
    def add(name: Any) -> None:
        text = str(name or "").strip()
        if text == _OLD_COLD_NAME:
            text = COLD_STORAGE_GROUP
        if text and text not in seen:
            seen.append(text)
    for name in (stored if isinstance(stored, list) else []):
        add(name)
    for frame in frames:
        if isinstance(frame, dict):
            add(frame.get("group"))
    return seen


def _default_group(frame: Any, slot_state: str) -> str:
    """그룹 이름. 비어 있는 옛 `cold` 슬롯만 "Cold" 로 읽어 준다(저장은 안 바꾼다)."""
    group = str(frame.get("group") or "").strip()
    if group == _OLD_COLD_NAME:
        return COLD_STORAGE_GROUP     # 어제 하루치 저장본의 옛 이름
    if group:
        return group
    return COLD_STORAGE_GROUP if slot_state == "cold" else ""


def normalize_slot_state(value: Any, is_enabled: bool = False) -> str:
    state = str(value or "").strip().lower()
    if state in {"active", "inactive", "cold"}:
        return state
    return "active" if is_enabled else "inactive"


def _new_character_uuid() -> str:
    return uuid.uuid4().hex


def _frame_uuid(frame: dict[str, Any], *, create: bool = False) -> str:
    for key in ("uuid", "slot_uuid"):
        value = str(frame.get(key) or "").strip()
        if value:
            return value
    legacy = frame.get("id")
    if isinstance(legacy, str):
        value = legacy.strip()
        if value and not value.isdigit():
            return value
    return _new_character_uuid() if create else ""


def _prune_character_links(frames: list[dict]) -> list[dict]:
    """끊어진 Connect 링크를 지운다. **정렬 뒤에 부른다** — 유효성이 순서에 달렸다.

    지우는 경우 넷:
      · 자기 자신을 가리킴
      · 없는 uuid 를 가리킴 (슬롯이 지워졌다)
      · **자기보다 뒤에 있는 슬롯을 가리킴** (▲▼ 로 순서가 뒤집혔다)
      · **이미 남을 물고 있는 슬롯을 가리킴** (사슬 금지, 사용자 지정)

    셋째가 순서 안전장치다. 참조 대상이 항상 앞에 있어야 전개 루프가 한 번 훑는 동안
    값이 확정돼 있고, 순환이 원천적으로 생기지 않는다.

    넷째는 **사슬 자체를 막는다**(사용자 지정: "Connect 앵커를 건 슬롯은 다른
    슬롯에서 다시 못 걸게"). C3→C2→C1 이 되면 C3 가 무엇을 물려받는지가 C2 의 구간
    설정에까지 달려 있어, 화면만 보고는 결과를 예측할 수 없다. 원본은 언제나 남을
    물지 않은 슬롯이다.

    ⚠️ 앞에서부터 훑는다. 원본은 늘 앞에 있으므로 그 슬롯의 링크는 이미 이 루프에서
       정리가 끝나 있다 — 그래서 한 번만 훑어도 "정리된 뒤의 값" 을 보게 된다.

    끊어진 링크는 **조용히 무시하지 않고 지운다** — 남겨 두면 화면에는 연결로 보이는데
    생성물에는 안 실린다.
    """
    order = {}
    for index, frame in enumerate(frames):
        uuid = str(_frame_uuid(frame) or "")
        if uuid:
            order[uuid] = index
    for index, frame in enumerate(frames):
        link = str(frame.get("connect_to") or "")
        if not link:
            continue
        source_index = order.get(link)
        if source_index is None or source_index >= index:
            frame["connect_to"] = ""
            continue
        if str(frames[source_index].get("connect_to") or ""):
            frame["connect_to"] = ""
    return frames


def _normalize_character_settings_with_migration(raw: dict | None) -> tuple[dict, bool]:
    data = raw if isinstance(raw, dict) else {}
    settings = default_character_settings()
    settings["is_active"] = bool(data.get("is_active", settings["is_active"]))
    for key in ("reroll_on_generate", "reroll_on_generate_local"):
        settings[key] = bool(data.get(key, settings[key]))
    # ComfyUI 삽입(core/comfyui_character_prompt.py) - [붙여쓰기] 와 설정 메뉴의 둘. 슬롯 가중치 셋은 아래 프레임에 있다.
    from core.comfyui_character_prompt import OPTION_KEYS, WEIGHT_KEYS, clean_weight

    settings.update({key: bool(data.get(key, False)) for key in OPTION_KEYS})
    stored_groups = data.get("groups")
    frames = data.get("character_frames", [])
    normalized_frames = []
    migrated = False
    if isinstance(frames, list):
        for frame in frames:
            if not isinstance(frame, dict):
                continue
            is_enabled = bool(frame.get("is_enabled", False))
            slot_state = normalize_slot_state(frame.get("slot_state"), is_enabled)
            # ⚠️ cold 는 **폐기된 상태**다(2026-09-02). 읽을 때 inactive 로 눕히고 그룹만
            #    Cold Storage 로 남긴다(`_default_group` 이 원래 상태를 본다). 상태를 남겨
            #    두면 사용자가 그 그룹을 지운 뒤 다음 정규화에서 그룹이 **되살아난다**
            #    (group 이 비고 state 가 cold 라 다시 붙는다).
            group_source_state = slot_state
            if slot_state == "cold":
                slot_state = "inactive"
                migrated = True
            # ⚠️ 슬롯은 **두 축**이다(NAI 공식 구현과 같다).
            #   · slot_state - 목록의 어느 무리에 있나 (▲/▼ · Cold)
            #   · is_muted   - 활성 무리 안에서 이번 생성에 나가나 (✔/✘)
            # 끈 슬롯은 **제자리에 남는다.** C3 을 꺼도 화면에서는 C3 이고 C4 는
            # C4 다 - 페이로드에서만 C4 가 2번지로 당겨진다.
            #
            # 예전에는 축이 하나뿐이라 "끄기" 가 곧 비활성 무리로 보내기였고
            # (`char_active_N`), 무리를 나누면서 그 조작이 사라져 제자리에서 끌
            # 방법이 없어졌다(사용자 제보).
            is_muted = bool(frame.get("is_muted", False))
            frame_uuid = _frame_uuid(frame, create=True)
            if frame.get("uuid") != frame_uuid:
                migrated = True
            normalized_frames.append({
                "uuid": frame_uuid,
                "prompt": str(frame.get("prompt") or ""),
                "uc": str(frame.get("uc") or ""),
                # `is_enabled` 는 **파생값**이다 - "이 슬롯이 실제로 나가는가".
                # 읽는 곳이 많은데(조건부·에셋·프리뷰·배지) 뜻이 그대로라서,
                # 새 축을 여기에 접어 넣으면 기존 독자가 자동으로 옳아진다.
                "is_enabled": slot_state == "active" and not is_muted,
                "is_muted": is_muted,
                "slot_state": slot_state,
                "return_slot_state": str(frame.get("return_slot_state") or ""),
                "custom_name": str(frame.get("custom_name") or frame.get("slot_name") or ""),
                "position": normalize_position(frame.get("position")),
                # Connect - 앞선 활성 슬롯의 **전개 결과**를 물려받는다. 값은 그 슬롯의
                # uuid 다(표시 번호가 아니다).
                #
                # ⚠️ 번호로 저장하면 안 된다. `sort_character_frames` 가 무리별로 다시
                #    묶고 ▲▼·비활성화가 번호를 밀기 때문에, C1 을 가리키던 링크가 어느
                #    날 조용히 다른 캐릭터를 가리킨다. "자기보다 낮은 번호만" 은 화면에서
                #    거는 제약이고, 저장은 안정 uuid 로 한다.
                "connect_to": str(frame.get("connect_to") or ""),
                # ComfyUI 삽입 가중치 - 이름 · 나머지(1명) · 전체(붙여쓰기 · 2명 이상)
                **{weight: clean_weight(frame.get(weight)) for weight in WEIGHT_KEYS},
                # 즐겨찾기 · 그룹 (사용자 지정 2026-09-01, 캐릭터 워크스페이스).
                #
                # ⚠️ `cold` 는 **동작이 없는 세 번째 상태**였다 - `is_enabled` 는
                #    `active and not muted` 뿐이라 inactive 와 하는 일이 같았고,
                #    따로 보는 곳은 정렬과 개수 표시뿐이었다. 서랍을 하나 더 파는
                #    대신 **그룹**으로 접는다(사용자: "기존 Cold는 이제 그룹으로").
                # ⚠️ 마이그레이션을 하지 않는다. 옛 `cold` 슬롯은 그룹이 비어 있으면
                #    읽을 때만 "Cold" 로 보여 준다 - 저장을 건드리지 않으므로
                #    구버전으로 되돌아가도 그대로 열린다.
                "favorite": bool(frame.get("favorite")),
                "group": _default_group(frame, group_source_state),
                # 마지막으로 활성에서 내려온 시각. 히스토리 정렬과 500개 잘라내기의 잣대다.
                # 0 이면 아직 한 번도 안 내려왔다는 뜻이라 **가장 오래된 것으로 친다**.
                "used_at": _as_used_at(frame.get("used_at")),
                # V5 Scene 이 만든 슬롯인가. 씬을 잇달아 불러올 때 **이전 씬이 남긴
                # 칸만** 골라 버리려고 둔다 - 사용자가 손으로 만든 칸은 그대로 남는다.
                # 이게 없으면 비활성 무리에 씬 찌꺼기가 끝없이 쌓인다(사용자 제보).
                "from_scene": bool(frame.get("from_scene", False)),
                # 보관함(즐겨찾기·그룹)에서 **복원한 사본**이면 원본의 uuid. 내릴 때
                # 원본과 같으면 소멸시키는 근거다(사용자 결정 2026-09-13: 복원 = 복사).
                # ⚠️ 여기 안 넣으면 정규화가 조용히 떨어뜨려 사본이 그냥 히스토리가 된다.
                "origin_uuid": str(frame.get("origin_uuid") or ""),
                # 세션 와일드카드 슬롯(Find [현재 결과 -> 랜덤 와일드카드] · 사용자 지시 2026-10-19). 파일에 쓰지 않고
                # (`HeadlessCharacterService.save_settings`), 활성에서 내려오면 히스토리로 가지 않고 사라진다(아래).
                "session_wildcard": bool(frame.get("session_wildcard")),
            })
    # ⚠️ 500개 잘라내기는 **읽기·쓰기가 함께 지나는 이 자리**에서 한 번만 한다.
    #    호출부마다 걸면 하나가 빠지고, 빠진 경로로 들어온 저장본이 상한을 넘긴다.
    #    자르기는 정렬 **앞**이다 - 자르면서 없어진 프레임의 링크를 그 다음
    #    `_prune_character_links` 가 정리해야 하기 때문이다.
    # 세션 와일드카드 슬롯은 활성일 때만 산다 - 내려오면(끄기 · 보관) 히스토리에 남기지 않고 버린다(사용자 지시 2026-10-19:
    # 일회성 캐릭터가 사용자 히스토리에 남지 않게). 제자리 끄기(✘ · is_muted)는 활성 그대로라 남는다.
    # 와일드카드가 이 프로세스에 없으면(재시작 · 새 세션으로 바뀜) 가리킬 것이 없다 - 파일에 남았어도 버린다(Codex 리뷰:
    # 파일에서 빼면 생성이 파일을 읽어 세션 슬롯을 못 본다).
    from core.wildcard_manager import LIVE_SESSION_WILDCARDS

    def _session_alive(frame: dict) -> bool:
        # 글 **안에** 살아 있는 키가 있는가 - `__키__, smile` 처럼 덧붙여도 산다(Codex 리뷰: 통째 비교면 지워졌다).
        prompt = str(frame.get("prompt") or "")
        return frame.get("slot_state") == "active" and any(f"__{key}__" in prompt for key in LIVE_SESSION_WILDCARDS)

    normalized_frames = [frame for frame in normalized_frames
                         if not frame.get("session_wildcard") or _session_alive(frame)]
    settings["character_frames"] = _prune_character_links(
        # ⚠️ 빈 것 걷기가 **먼저**다. 그래야 500 상한이 빈 껍데기 대신 진짜 내용을
        #    센다 - 빈 것이 자리를 차지해 쓸 만한 것이 밀려나면 안 된다.
        sort_character_frames(trim_history(drop_empty_history(normalized_frames)))
    )
    settings["groups"] = normalize_groups(stored_groups, settings["character_frames"])
    settings["group_colors"] = normalize_group_colors(
        data.get("group_colors"), settings["groups"])
    # POS 는 세 상태다(사용자 지정 2026-08-23): AUTO -> CUSTOM -> RAND -> AUTO.
    #   · AUTO   - **AI's Choice**. 좌표를 안 보낸다(`use_coords:false`) - NAI 가
    #              캡션과 등장 순서(`use_order`)로 알아서 놓는다.
    #   · CUSTOM - 슬롯이 기억하고 있는 사용자 좌표
    #   · RAND   - 생성 요청마다 새로 굽는 무작위 배치
    #
    # ⚠️ **AUTO/RAND 로 옮겨가도 슬롯의 position 은 지우지 않는다**(사용자 지정:
    #    "각 슬롯은 삭제되기 전까지 사용자가 설정한 POS 를 기억해야 한다").
    #    CUSTOM 으로 되돌아오면 그대로 살아난다.
    settings["position_mode"] = normalize_position_mode(
        data.get("position_mode"), data.get("use_custom_positions")
    )
    # ⚠️ Connect 가 하나라도 걸려 있으면 POS 는 **강제로 CUSTOM** 이다(사용자 지정).
    #    이 기능은 2koma 처럼 같은 캐릭터를 칸마다 손으로 앉히려고 쓰는 것이라,
    #    AUTO/RAND 가 자리를 대신 정해 버리면 쓰는 목적 자체가 사라진다.
    #    여기서 세우면 `save_settings` 의 `_seed_missing_positions` 도 따라 돌아
    #    좌표 없는 슬롯이 씨앗을 받는다(정규화 뒤에 도는 순서라 이 순서가 맞다).
    #    ⚠️ **실제로 나가는 슬롯만 본다.** 모든 프레임을 보면 비활성/Cold 로 치워 둔
    #       슬롯에 남아 있는 옛 링크가 POS 를 계속 CUSTOM 에 묶는다 — 화면에는 자물쇠가
    #       없는데 AUTO 를 고르면 곧바로 되돌아온다(Codex 리뷰 2026-08-24 #5, 실측).
    if any(
        str(frame.get("connect_to") or "") and frame.get("is_enabled")
        for frame in settings["character_frames"]
    ):
        settings["position_mode"] = "custom"
    # 옛 불리언 키는 **파생값**으로만 남긴다 - 읽는 곳이 여럿이라 지우면 흩어져
    # 깨지고, 권위를 주면 새 값과 싸운다. 언제나 `position_mode` 가 이긴다.
    settings["use_custom_positions"] = settings["position_mode"] == "custom"
    return settings, migrated


def normalize_position(value: Any) -> dict[str, float] | None:
    """`{'x','y'}` 를 0.0~1.0 소수 3자리로. 좌표가 아니면 None.

    3자리는 NAI 웹이 보내는 형식이다(실측 2026-08-22). 좌상단이 원점이고
    x 는 왼->오, y 는 위->아래로 증가한다.
    """
    if not isinstance(value, dict):
        return None
    try:
        x = float(value.get("x"))
        y = float(value.get("y"))
    except (TypeError, ValueError):
        return None
    return {"x": round(min(1.0, max(0.0, x)), 3), "y": round(min(1.0, max(0.0, y)), 3)}


POSITION_MODES = ("auto", "custom", "random")


def normalize_position_mode(value: Any, legacy_flag: Any = None) -> str:
    """POS 모드 하나를 고른다. 모르는 값이면 AUTO.

    ⚠️ 옛 저장본에는 `position_mode` 가 없고 불리언 `use_custom_positions` 뿐이다.
    그때만 그 값을 본다 - `position_mode` 가 유효하면 **언제나 그쪽이 이긴다.**
    둘 다 권위를 가지면 한쪽만 담아 보내는 호출자가 상대를 조용히 되돌린다.
    """
    text = str(value or "").strip().lower()
    if text in POSITION_MODES:
        return text
    return "custom" if bool(legacy_flag) else "auto"


# POS: RAND 의 규약 (사용자 지정 2026-08-23).
#
#   0.1~0.9 안에서 뽑고, 이미 놓인 자리와 유클리드 거리 0.2 이상을 지킨다.
#   한 슬롯당 5회까지 다시 뽑고, 다 실패하면 **마지막에 뽑은 값을 그대로 쓴다.**
#
# ⚠️ 판정은 **반올림한 뒤** 한다. 보내는 값과 재는 값이 달라지면 "0.2 이상" 이
#    보장되지 않는다(소수 3자리로 나가므로 그 값으로 재야 한다).
_RAND_LO, _RAND_HI = 0.1, 0.9
_RAND_MIN_DIST = 0.2
_RAND_TRIES = 5


def random_character_positions(count: int, rng: Any = None) -> list[dict[str, float]]:
    """POS: RAND 의 자리. **생성 요청마다 새로 굽는다** - 저장하지 않는다.

    한 슬롯씩 물리는 방식이다(전체를 통째로 다시 뽑지 않는다). 통째로 뽑으면
    인원이 늘수록 다섯 번 안에 성공할 확률이 급격히 떨어져 "마지막 값" 폴백이
    사실상 기본값이 되고, 그 값은 겹침을 전혀 안 본 배치다.
    """
    if count <= 0:
        return []
    source = rng if rng is not None else random
    placed: list[dict[str, float]] = []
    for _ in range(count):
        spot = {"x": 0.5, "y": 0.5}
        for _attempt in range(_RAND_TRIES):
            spot = {
                "x": round(source.uniform(_RAND_LO, _RAND_HI), 3),
                "y": round(source.uniform(_RAND_LO, _RAND_HI), 3),
            }
            if all(math.hypot(spot["x"] - other["x"], spot["y"] - other["y"]) >= _RAND_MIN_DIST
                   for other in placed):
                break
        placed.append(spot)     # 5회 다 실패하면 마지막 값 그대로 (사용자 지정)
    return placed


# POS: AUTO 의 배치 순서 (사용자 지정 2026-08-23).
#
#   중앙 -> 왼쪽 -> 오른쪽 -> 위 -> 아래 -> 왼쪽위 -> 오른쪽위 -> 왼쪽아래 -> 오른쪽아래
#   -> (중앙을 빼고) 왼쪽 -> 오른쪽 -> 위 -> ... 되풀이
#
# ⚠️ **NAI 에 맡기지 않고 우리가 정한다**(사용자 지정). NAI 의 AI's Choice 는
#    좌표를 안 보내야 도는데, 그러면 화면의 원과 실제 배치가 갈리고 1인일 때는
#    좌표가 조용히 무시되기까지 한다. AUTO 도 좌표를 보내되 값을 여기서 굽는다.
#
# 벌림폭 0.2 는 사용자 실측 페이로드에서 온다 - 3인 AI's Choice 가
# (0.5,0.5) (0.3,0.5) (0.7,0.5) 였다. 좌상단 원점이라 "위"는 y 가 작은 쪽이다.
_AUTO_C, _AUTO_LO, _AUTO_HI = 0.5, 0.3, 0.7
_AUTO_RING = (
    {"x": _AUTO_C, "y": _AUTO_C},      # 중앙
    {"x": _AUTO_LO, "y": _AUTO_C},     # 왼쪽
    {"x": _AUTO_HI, "y": _AUTO_C},     # 오른쪽
    {"x": _AUTO_C, "y": _AUTO_LO},     # 위
    {"x": _AUTO_C, "y": _AUTO_HI},     # 아래
    {"x": _AUTO_LO, "y": _AUTO_LO},    # 왼쪽위
    {"x": _AUTO_HI, "y": _AUTO_LO},    # 오른쪽위
    {"x": _AUTO_LO, "y": _AUTO_HI},    # 왼쪽아래
    {"x": _AUTO_HI, "y": _AUTO_HI},    # 오른쪽아래
)


def fill_missing_positions(positions: list[dict | None]) -> list[dict[str, float]]:
    """빈 자리에 **아직 아무도 안 선** AUTO 자리를 채운다. 순서는 그대로.

    ⚠️ 순번대로 주면 자리가 겹친다(Codex 지적, 실측): 중앙/왼쪽/오른쪽에 셋을 놓고
    가운데를 지운 뒤 하나 더하면 새 슬롯이 index 2 라서 오른쪽을 받아, 이미 오른쪽에
    선 슬롯과 같은 점에 놓였다. 그래서 **비어 있는 자리부터** 준다.

    사용자가 링 위가 아닌 곳에 놓은 좌표는 링 자리를 소모하지 않는다 - 그 좌표는
    그대로 두고, 빈 슬롯은 링의 아홉 자리 중 아무도 안 쓰는 곳을 받는다.
    아홉이 다 차면 겹침을 피할 수 없으므로 그때만 순번으로 돌아간다.
    """
    taken = {(p["x"], p["y"]) for p in positions if p is not None}
    free = [spot for spot in auto_character_positions(len(_AUTO_RING))
            if (spot["x"], spot["y"]) not in taken]
    ordinal = auto_character_positions(len(positions))
    filled: list[dict[str, float]] = []
    for index, position in enumerate(positions):
        if position is not None:
            filled.append(dict(position))
        elif free:
            filled.append(free.pop(0))
        else:
            filled.append(dict(ordinal[index]))
    return filled


def auto_character_positions(count: int) -> list[dict[str, float]]:
    """AUTO 의 자리. 순서는 `_AUTO_RING`, 아홉을 넘으면 중앙만 빼고 되풀이한다.

    두 곳에서 같은 값을 쓴다 - 그래야 화면의 원과 실제로 나가는 좌표가 같다:
      · 생성 요청 단계(`character_positions_for_mode`)
      · CUSTOM 을 처음 켤 때 원의 출발 자리(빈 좌표 씨앗)

    ⚠️ 아홉을 넘으면 **자리가 겹친다.** 사용자 지정이다 - NAI 도 A1~E5 안에서만
    놓으므로 인원이 늘면 어차피 붙는다.
    """
    if count <= 0:
        return []
    out: list[dict[str, float]] = []
    for i in range(count):
        # 되풀이 구간은 중앙(0번)을 건너뛴다: 왼쪽 -> 오른쪽 -> 위 -> ...
        slot = i if i < len(_AUTO_RING) else 1 + (i - len(_AUTO_RING)) % (len(_AUTO_RING) - 1)
        out.append(dict(_AUTO_RING[slot]))
    return out


def character_positions_for_mode(app_context, mode: str = "NAI",
                                 count: int | None = None,
                                 *, use_conditional_mask: bool = True,
                                 settings: dict | None = None) -> list[dict[str, float]]:
    """이 모드의 활성 캐릭터 좌표. 페이로드 빌드가 부르는 입구다.

    좌표는 **굴림의 일부가 아니다**(와일드카드로 변하지 않는다) - 그래서 캐릭터
    스냅샷을 거치지 않고 설정에서 곧장 읽는다. 스냅샷에 얹으면 굴림마다 좌표가
    따라다녀야 하고, 재굴림 시 좌표가 옛 값에 묶인다.

    `count` 는 **실제로 나갈 캐릭터 수**다(조건부 규칙이 더하거나 뺀 뒤의 수).

    ⚠️ `use_conditional_mask` 는 **캐릭터를 조건부와 같은 눈으로 고른 호출자만**
    켜야 한다. 마스크는 "조건부가 본 슬롯 중 무엇이 나가나" 인데, 캐릭터 목록을
    다른 출처에서 확정한 경로(이벤트 스트림 freeze 는 얼린 리터럴을 쓴다)에
    그대로 씌우면 **남의 슬롯 좌표가 붙는다.** 개수가 같으면 아무도 못 알아챈다
    (Codex 지적, 실측: 얼린 C1,C2,C3 에 마스크가 고른 C1,C3,C4 의 좌표가 붙었다).
    """
    try:
        if settings is None:
            settings = load_character_settings(mode, save_root=_save_root_from_context(app_context))
        mask = _conditional_slot_mask(app_context) if use_conditional_mask else None
        return resolved_character_positions(settings, count=count, slot_mask=mask)
    except Exception:
        return []


def _conditional_slot_mask(app_context) -> list[bool] | None:
    """조건부가 이번 런에 끈 슬롯까지 반영한 마스크. 없으면 None.

    ⚠️ 이것이 좌표 문제의 열쇠다. 조건부 `char_set(N, disabled)` 은 캐릭터 목록을
    **짧게** 만들어서, 개수만 보면 어느 좌표가 누구 것인지 알 수 없었다 - 그래서
    사용자가 찍은 자리를 통째로 버리고 AUTO 로 떨어뜨렸다(실측: 3인 중 2번을 끄면
    1·3번이 자기 자리 대신 중앙·왼쪽으로 갔다).

    런타임이 남기는 `_conditional_character_slots` 는 **프레임과 위치가 1:1** 이고
    `active` 를 담는다(`conditional_prompt_runtime._character_slots`). 그러니
    버릴 필요가 없다 - 살아남은 슬롯이 자기 좌표를 그대로 들고 가면 된다.
    """
    context = getattr(app_context, "current_prompt_context", None)
    metadata = getattr(context, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    slots = metadata.get("_conditional_character_slots")
    if not isinstance(slots, list) or not slots:
        return None
    # `_store_character_overrides` 와 **같은 필터**여야 한다 - 그쪽은 active 이고
    # 프롬프트가 빈칸이 아닌 슬롯만 내보낸다. 어긋나면 좌표가 한 칸씩 밀린다.
    return [
        bool(slot.get("active")) and not character_text_is_blank(slot.get("prompt"))
        for slot in slots
        if isinstance(slot, dict)
    ]


def resolved_character_positions(settings: dict | None,
                                 count: int | None = None,
                                 slot_mask: list[bool] | None = None) -> list[dict[str, float]]:
    """생성 요청이 실제로 보낼 좌표. **AUTO 는 빈 목록이다.**

      · AUTO   - **AI's Choice**: 좌표를 안 보낸다 -> `api_service` 의 `coords_given`
                 이 거짓이 되어 `v4_prompt.use_coords=false` 로 나간다.
      · CUSTOM - 슬롯이 기억하고 있는 사용자 좌표
      · RAND   - 부를 때마다 다시 굽는 `random_character_positions`

    ⚠️ **사양이 두 번 뒤집혔다. 지금은 공홈과 같다(2026-08-28).**
       2026-08-23 에 "AUTO 도 우리가 구워 보낸다" 로 바꿨었다 - 화면의 원과 실제
       배치가 갈리는 것이 싫어서였다. 그런데 그 배치는 `use_coords=true` 로 나가서
       **AI's Choice 가 아니었다.** NAI 웹 실측(2026-08-28, 같은 시드로 스위치 하나만
       뒤집어 대조):

           AI's Choice : v4_prompt.use_coords = false  (centers 는 실려 가나 무시됨)
           Custom      : v4_prompt.use_coords = true

       좌표가 boy 를 x=0.3(왼쪽)에 두라고 했는데 AI's Choice 결과에서는 오른쪽에
       나왔다 - 그 자리에 놓이지는 않는다. 공홈에 맞추기로 결정(사용자 지시 2026-08-28).
       ⚠️ 다만 V5 는 이때도 centers 값에 따라 **그림이 달라진다**(실측 2026-12-29). 공홈처럼 저장 좌표를
          함께 보내는 옵션은 `core/nai_auto_centers_option.py` 가 따로 싣는다 - 여기서는 계속 빈 목록이다.

    ⚠️ 2026-08-23 의 걱정("화면의 원과 실제 배치가 갈린다")은 지금 구조에서는 안
       일어난다 - POS 무대(엿보기·편집)를 여는 `[data-cq-posedit]` 버튼이
       **CUSTOM 일 때만** 렌더되고(`characterQuickPanel.mjs`), 모드를 벗어나면
       편집기가 닫힌다. AUTO 에서는 원을 볼 길이 아예 없다(사용자 확인 2026-08-28).
       ⚠️ **그 게이트가 풀리면 이야기가 달라진다.** AUTO 에서 무대가 열리게 만들
          거면, 슬롯에 남은 옛 CUSTOM 좌표를 그리면 안 된다 - 여기서는 그 좌표를
          안 보내므로 화면이 거짓말을 하게 된다.

    ⚠️ RAND 는 **이 함수를 부를 때마다 값이 달라진다.** 그래서 화면 표시처럼
    여러 번 부르는 자리에서 쓰면 원이 흔들린다 - 이 함수는 생성 요청 빌드
    (`character_positions_for_mode`) 한 곳에서만 부른다.

    ⚠️ 빈 좌표가 섞여 있으면 **버리지 않고 채운다**(`fill_missing_positions`).
    예전에는 통째로 AUTO 로 떨어뜨렸는데, 그러면 **저장 파일이 이미 반쪽인 채로
    올라온 사용자가 자기 좌표를 영영 못 쓴다**(Codex 지적: 옛 빌드가 남긴 반쪽
    파일은 쓰기가 한 번 더 일어나기 전까지 안 고쳐진다). 채워 보내면 사용자가 정한
    자리는 지켜지고, 빈 슬롯만 자동 자리를 받는다.

    `slot_mask` 는 **전체 프레임과 위치가 1:1** 인 불리언 목록이다(조건부가 이번
    런에 끈 슬롯까지 반영). 주면 그것으로 나갈 슬롯을 고르므로, 살아남은 슬롯이
    **자기 좌표를 그대로** 들고 간다 - C3 을 끄면 C1·C4 는 원래 찍어 둔 자리를
    지키고 C4 만 페이로드 2번지로 당겨진다(NAI 공식 구현과 같다).

    ⚠️ 마스크가 없고 `count` 도 슬롯 수와 어긋나면 그때만 AUTO 배치로 떨어진다 -
    어느 좌표가 누구 것인지 알 길이 없는 경우다. 순서로 짐작해 어긋난 좌표를
    보내느니 개수가 맞는 자동 배치가 낫다.
    """
    normalized = normalize_character_settings(settings)
    all_frames = normalized.get("character_frames", []) or []
    if slot_mask is not None and len(slot_mask) == len(all_frames):
        # 마스크가 프레임과 자릿수까지 맞을 때만 믿는다. 어긋난 마스크를 쓰면
        # 좌표가 한 칸씩 밀려 **틀린 자리**로 나간다 - 차라리 옛 길로 간다.
        frames = [frame for frame, keep in zip(all_frames, slot_mask) if keep]
    else:
        frames = active_character_frames(normalized)
    total = len(frames) if count is None else max(0, int(count))
    if not total:
        return []
    # RAND 는 개수만 알면 된다 - 슬롯과 좌표를 짝지을 일이 없어 조건부로
    # 인원이 달라져도 그대로 굽는다(CUSTOM 과 달리 어긋날 좌표가 없다).
    if normalized.get("position_mode") == "random":
        return random_character_positions(total)
    if normalized.get("use_custom_positions") and total == len(frames):
        return fill_missing_positions(
            [normalize_position(frame.get("position")) for frame in frames]
        )
    # 여기까지 오면 AUTO 이거나, CUSTOM 인데 개수가 어긋나 어느 좌표가 누구 것인지
    # 알 수 없는 경우다. 둘 다 **좌표를 안 보낸다**(AI's Choice) - 순서로 짐작한
    # 어긋난 좌표를 보내느니 NAI 에 맡기는 편이 낫다.
    return []


def custom_character_positions(settings: dict | None) -> list[dict[str, float]]:
    """CUSTOM 일 때 슬롯이 기억하고 있는 좌표만. AUTO 이거나 하나라도 비면 빈 목록.

    "사용자가 정한 좌표가 온전한가" 를 묻는 자리다 - 생성이 실제로 보낼 좌표는
    `resolved_character_positions` 다(AUTO 배치까지 포함한다).
    """
    normalized = normalize_character_settings(settings)
    if not normalized.get("use_custom_positions"):
        return []
    frames = active_character_frames(normalized)
    positions = [normalize_position(frame.get("position")) for frame in frames]
    if not positions or any(position is None for position in positions):
        return []
    return [dict(position) for position in positions]


# 슬롯 정렬 불변식: [active...] [inactive...] [cold...]
#
# 화면이 활성/비활성 두 무리로 나뉘고 활성 무리 안에서 C1,C2.. 번호를 매기므로
# 배열 순서가 곧 화면 순서다. ⚠️ 프런트는 슬롯을 **인덱스로 주소 지정**한다
# (`remove_character_3` 등) - 저장 순서와 표시 순서가 어긋나면 명령이 엉뚱한
# 슬롯에 꽂힌다. 그래서 읽기·쓰기가 함께 지나는 이 정규화 지점 한 곳에서만 세운다.
#
# Cold 는 저장소로 격리한다(사용자 결정) - 맨 뒤로 몰아두고 Cold 패널만 본다.
_SLOT_ORDER = {"active": 0, "inactive": 1, "cold": 2}


def sort_character_frames(frames: list[dict]) -> list[dict]:
    """무리별로만 모은다. **무리 안의 상대 순서는 보존**한다(안정 정렬).

    사용자가 ▲/▼ 로 정한 순서가 다음 정규화에서 흐트러지면 안 된다.
    """
    return sorted(
        frames,
        key=lambda frame: _SLOT_ORDER.get(
            str(frame.get("slot_state") or "inactive").strip().lower(), 1
        ),
    )


def normalize_character_settings(raw: dict | None) -> dict:
    settings, _migrated = _normalize_character_settings_with_migration(raw)
    return settings


# ── 저장 방어선 (2026-10-05) ────────────────────────────────────────────────
#
# 슬롯의 내용은 `CharacterModule_{MODE}.json` **하나에만** 있다. 2026-10-05 에 [덮어씌우기] 가 보관함을
# 통째로 지웠을 때 되돌릴 사본이 어디에도 없었다(제보: 손으로 모은 캐릭터 120개). 그래서 쓰는 길을
# `write_character_settings_file` 하나로 모으고 세 가지를 지킨다.
#
#   1. **통째로 바꿔 끼운다.** 임시 파일에 다 쓴 뒤 `os.replace` - 쓰다 끊겨도 옛 파일이 남는다.
#   2. **덮기 전에 사본을 남긴다.** `save/character_backup/` 에 종류마다 최근 10벌:
#        session  NAIA 를 켠 뒤(날이 바뀐 뒤) 첫 저장 직전의 파일 - '켰을 때' 로 돌아갈 수 있다
#        shrink   보관한 캐릭터가 한 번에 5개 이상 줄어드는 저장 직전의 파일 - 사고 직전 그대로다
#        corrupt  읽을 수 없게 깨진 파일 - 덮기 전에 치워 둔다
#      ⚠️ 종류를 나눠 돌린다. 한 줄로 세우면 자잘한 session 사본이 사고 직전의 shrink 사본을 밀어낸다.
#   3. **읽지 못한 파일은 덮지 않는다.** 무엇이 들었는지 모르면 사본도 못 남긴다.
#
# 되살리기는 손으로 한다: NAIA 를 끄고, 사본을 `CharacterModule_{MODE}.json` 이름으로 `save/` 에 덮어 넣는다.
CHARACTER_BACKUP_DIRNAME = "character_backup"
CHARACTER_BACKUP_KEEP = 10
CHARACTER_SHRINK_BACKUP_AT = 5

_STORE_LOCK = threading.Lock()
# 경로별 기억: 내가 마지막으로 쓴 파일의 (크기, mtime_ns) · 그 안의 보관 수 · session 사본을 남긴 날.
# 파일이 그 모습 그대로면 다시 읽지 않는다 - 저장은 글자를 칠 때마다 온다.
_STORE_STATE: dict[str, dict[str, Any]] = {}
# Windows 에서는 백신 · 색인기가 파일을 잠깐 쥔다. 한 번 막혔다고 포기하지 않는다.
_BUSY_RETRY_DELAYS = (0.0, 0.05, 0.1, 0.2)


def forget_character_store_state() -> None:
    """경로별 기억을 지운다 - NAIA 를 새로 켠 것과 같다(시험용)."""
    with _STORE_LOCK:
        _STORE_STATE.clear()


def _read_settings_bytes(path: Path) -> bytes:
    """잠깐 잠긴 파일은 몇 번 다시 읽는다. 끝내 못 읽으면 그 오류를 그대로 던진다."""
    last: OSError | None = None
    for delay in _BUSY_RETRY_DELAYS:
        if delay:
            time.sleep(delay)
        try:
            return path.read_bytes()
        except PermissionError as exc:
            last = exc
    raise last


def _settings_from_bytes(data: bytes, mode_key: str) -> dict | None:
    """저장본 바이트 -> 그 모드의 설정. 깨졌으면(JSON 이 아니거나 dict 가 아니면) None."""
    try:
        # `utf-8-sig`: 메모장으로 고쳐 저장하면 BOM 이 붙는다. 그것을 깨진 파일로 보면 손으로 고친 목록이
        # 빈 상태로 뜬다(예전에는 그렇게 뜬 뒤 다음 저장이 그 파일을 덮었다).
        parsed = json.loads(data.decode("utf-8-sig"))
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    scoped = parsed.get(mode_key)
    return scoped if isinstance(scoped, dict) else parsed


def _stored_frame_count(settings: Any) -> int:
    """보관함(활성이 아닌 칸)에 든 것의 수. 빈 자리표시자는 세지 않는다 - 정규화가 걷는 것이라, 그것이
    사라졌다고 '줄었다' 고 보면 헛사본이 쌓인다.

    ⚠️ '비었다' 의 잣대는 `drop_empty_history` 와 **같아야 한다** - 좌표만 잡아 둔 칸도 정규화가 남기는
       사용자의 칸이다. 여기서 안 세면 그런 칸이 통째로 사라져도 shrink 사본이 안 남는다(Codex 리뷰 2026-10-05).
    """
    frames = settings.get("character_frames") if isinstance(settings, dict) else None
    count = 0
    for frame in frames if isinstance(frames, list) else []:
        if not isinstance(frame, dict):
            continue
        if normalize_slot_state(frame.get("slot_state"), bool(frame.get("is_enabled", False))) == "active":
            continue
        if (any(str(frame.get(key) or "").strip() for key in ("prompt", "uc", "custom_name"))
                or isinstance(frame.get("position"), dict)):
            count += 1
    return count


def _backup_series(folder: Path, stem: str, kind: str) -> list[Path]:
    """그 종류의 사본들, 오래된 것부터. 이름의 시각은 사람이 읽으라고 붙인 것이고 차례는 mtime 으로 센다."""
    return sorted(folder.glob(f"{stem}.{kind}-*.json"), key=lambda path: (path.stat().st_mtime_ns, path.name))


def _keep_backup_copy(target: Path, kind: str) -> bool:
    """`target` 을 지금 모습 그대로 사본 폴더에 남긴다. 그 종류의 가장 최근 사본과 같으면 또 남기지 않는다.
    사본이 **있게 됐으면** 참(새로 썼거나 같은 것이 이미 있다), 못 썼으면 거짓.

    ⚠️ **읽지 못하면 던진다** - 호출자가 저장을 멈춘다. 사본 폴더에 **쓰지 못하면** 알리기만 한다. 사본을
       못 남긴다고 저장까지 막으면, 폴더 하나가 잘못됐다는 이유로 캐릭터를 아예 못 고친다.
    """
    data = _read_settings_bytes(target)
    folder = target.parent / CHARACTER_BACKUP_DIRNAME
    try:
        folder.mkdir(parents=True, exist_ok=True)
        series = _backup_series(folder, target.stem, kind)
        try:
            if series and series[-1].read_bytes() == data:
                return True
        except OSError:
            pass                                    # 최근 사본을 못 읽으면 다르다고 보고 남긴다
        now = time.time()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        serial = int(now * 1000) % 1000
        copy = folder / f"{target.stem}.{kind}-{stamp}-{serial:03d}.json"
        while copy.exists():
            serial += 1
            copy = folder / f"{target.stem}.{kind}-{stamp}-{serial:03d}.json"
        copy.write_bytes(data)
    except OSError as exc:
        print(f"[WARN] Character backup ({kind}) was not written: {exc}", flush=True)
        return False
    try:
        for old in _backup_series(folder, target.stem, kind)[:-CHARACTER_BACKUP_KEEP]:
            old.unlink()
    except OSError:
        pass                                        # 못 지운 옛 사본은 다음에 지운다
    return True


def _back_up_before_write(target: Path, mode_key: str, new_stored: int) -> None:
    """덮어쓰기 직전 - 지금 디스크에 있는 파일을 남길지 정하고 남긴다."""
    try:
        stat = target.stat()
    except FileNotFoundError:
        return                                      # 처음 만드는 파일 - 지킬 것이 없다
    state = _STORE_STATE.setdefault(str(target), {})
    today = time.strftime("%Y%m%d")
    if state.get("signature") == (stat.st_size, stat.st_mtime_ns):
        previous_stored = int(state.get("stored") or 0)     # 내가 쓴 그대로다 - 다시 읽지 않는다
    else:
        # 내가 쓴 적이 없는 모습이다(이번 실행의 첫 저장 · 밖에서 바뀜 · 읽지 못했던 파일).
        previous = _settings_from_bytes(_read_settings_bytes(target), mode_key)
        if previous is None:
            if _keep_backup_copy(target, "corrupt"):
                state["session_day"] = today        # 깨진 파일의 사본이 이 실행의 '켰을 때' 다
            return
        previous_stored = _stored_frame_count(previous)
    # ⚠️ **남겼을 때만** 오늘 남겼다고 적는다. 사본 폴더가 잠깐 막힌 것을 '남겼다' 고 적으면 풀린 뒤에도
    #    그날은 다시 남기지 않는다(Codex 리뷰 2026-10-05).
    if state.get("session_day") != today and _keep_backup_copy(target, "session"):
        state["session_day"] = today
    if previous_stored - new_stored >= CHARACTER_SHRINK_BACKUP_AT:
        _keep_backup_copy(target, "shrink")


def _swap_in(target: Path, text: str) -> None:
    """임시 파일에 다 쓴 뒤 바꿔 끼운다. 끝내 못 바꾸면 예전처럼 제자리에 쓴다(사본은 이미 남겼다)."""
    # 임시 파일은 프로세스마다 이름이 다르다 - 같은 user-data 를 두 서버가 쓰면(소스 실행 둘) 한 이름에 섞어 쓴다.
    temp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        # ⚠️ 글자 모드로 쓴다 - `Path.write_text` 가 쓰던 바이트와 같아야 한다(Windows 에서는 CRLF).
        with open(temp, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        last: OSError | None = None
        for delay in _BUSY_RETRY_DELAYS:
            if delay:
                time.sleep(delay)
            try:
                os.replace(temp, target)
                return
            except PermissionError as exc:
                last = exc
        # 누가 파일을 연 채로 쥐고 있다(읽기만 해도 Windows 는 바꿔 끼우기를 막는다). 저장을 잃느니 제자리에 쓴다.
        print(f"[WARN] Character settings swap is blocked ({last}); writing in place", flush=True)
        target.write_text(text, encoding="utf-8")
    finally:
        try:
            temp.unlink()
        except OSError:
            pass


def write_character_settings_file(path: Path | str, mode_key: str, settings: dict) -> None:
    """캐릭터 저장본을 쓰는 **하나뿐인 길**. 위의 '저장 방어선' 을 지킨다 - 다른 곳에서 `write_text` 로
    직접 쓰면 사본도 없이 제자리에서 덮는다."""
    target = Path(os.path.abspath(str(path)))
    text = json.dumps({mode_key: settings}, ensure_ascii=False, indent=4)
    stored = _stored_frame_count(settings)
    with _STORE_LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        _back_up_before_write(target, mode_key, stored)
        _swap_in(target, text)
        stat = target.stat()
        _STORE_STATE.setdefault(str(target), {}).update(
            signature=(stat.st_size, stat.st_mtime_ns), stored=stored)


def _save_migrated_character_settings(path: Path, mode_key: str, settings: dict) -> None:
    try:
        write_character_settings_file(path, mode_key, settings)
    except Exception as exc:
        print(f"[WARN] Character settings migration save failed: {exc}")


def _checked(widget: Any) -> bool:
    try:
        return bool(widget is not None and widget.isChecked())
    except Exception:
        return False


def loaded_character_module_has_widget_state(module: Any) -> bool:
    return getattr(module, "activate_checkbox", None) is not None


def loaded_character_module_is_active(module: Any) -> bool:
    return _checked(getattr(module, "activate_checkbox", None))


def loaded_character_module_reroll_on_generate(module: Any) -> bool:
    return (
        loaded_character_module_is_active(module)
        and _checked(getattr(module, "reroll_on_generate_checkbox", None))
    )


def load_character_settings(
    mode: str = "NAI",
    path: Path | str | None = None,
    *,
    save_root: Path | str | None = None,
) -> dict:
    mode_key = str(mode or "NAI").upper()
    target = Path(path) if path is not None else _existing_character_settings_path(mode_key, save_root=save_root)
    try:
        if target.exists():
            raw_settings = _settings_from_bytes(_read_settings_bytes(target), mode_key)
            if raw_settings is None:
                # ⚠️ 깨진 파일은 **치워 두고** 빈 상태로 뜬다. 예전에는 조용히 빈 상태로 떠서 다음 조작 하나가
                #    그 위를 덮었다 - 쓰다 끊긴 파일에 남아 있던 절반도 그때 사라졌다.
                with _STORE_LOCK:
                    _keep_backup_copy(target, "corrupt")
                print(f"[ERROR] Character settings file is broken: {target.name} "
                      f"(a copy is kept in {CHARACTER_BACKUP_DIRNAME})", flush=True)
                return default_character_settings()
            normalized, migrated = _normalize_character_settings_with_migration(raw_settings)
            if migrated:
                _save_migrated_character_settings(target, mode_key, normalized)
            return normalized
    except Exception as exc:
        print(f"[ERROR] Character settings load failed: {exc}")
    return default_character_settings()


def active_character_frames(settings: dict | None) -> list[dict]:
    normalized = normalize_character_settings(settings)
    if not normalized.get("is_active"):
        return []
    # ⚠️ 끈 슬롯(`is_muted`)은 활성 무리에 **남아 있지만 나가지 않는다.**
    #    `is_enabled` 가 그 둘을 이미 접어 둔 파생값이라 그것만 보면 된다.
    #
    # ⚠️ 빈 프롬프트는 원래 여기서 탈락한다. 그런데 Connect 를 쓰면 프롬프트 칸이
    #    "추가할" 칸이 되어 **비워 두는 것이 정상**이다(앞 슬롯을 그대로 물려받는
    #    경우). 링크가 있으면 통과시키지 않으면 그 슬롯은 화면에는 있는데 생성물에는
    #    없다. 링크 유효성은 `_prune_character_links` 가 이미 정리해 두었다.
    return [
        frame
        for frame in normalized.get("character_frames", [])
        if frame.get("is_enabled")
        # 주석뿐인 프롬프트는 빈 프롬프트다(`character_text_is_blank`) - 나갈 것이 없는 슬롯을 세면 좌표가 어긋난다.
        and (not character_text_is_blank(frame.get("prompt")) or str(frame.get("connect_to") or "").strip())
    ]


def _get_prompt_context(app_context, *, reuse_current_context: bool = True) -> PromptContext:
    existing = getattr(app_context, "current_prompt_context", None)
    if reuse_current_context and existing is not None:
        return existing
    source_row = getattr(app_context, "current_source_row", None)
    if source_row is None:
        source_row = pd.Series({}, name="character_headless")
    return PromptContext(source_row=source_row, settings={})


def _character_wildcard_processor(app_context) -> WildcardProcessor | None:
    """캐릭터 글을 펼칠 처리기 - 새 굴림과 결과 창의 캐릭터 고정 재굴림이 함께 쓴다.

    ⚠️ 관리자가 아직 없으면(기동 직후 워밍업 전) 와일드카드가 글자 그대로 나갔다(재현 2026-09-30: 재시작 직후
       [Refresh Preview] 가 '1girl, __hair__'). 청크(인스턴트 와일드카드)도 그 창을 열어야 실렸다(사용자 제보:
       Chunk 창을 한 번 열어야 캐릭터가 제대로 나갔다). 실제 실행 맥락(runtime_paths 가 있다 - 사용자 와일드카드
       자리를 안다)이거나 관리자가 이미 있으면 core/wildcard_runtime 이 세우고 청크를 싣는다(관리자마다 한 번).
    """
    wildcard_manager = getattr(app_context, "wildcard_manager", None)
    if app_context is not None and (wildcard_manager is not None
                                    or getattr(app_context, "runtime_paths", None) is not None):
        from core.wildcard_runtime import ensure_wildcard_manager

        wildcard_manager = ensure_wildcard_manager(app_context)
    return WildcardProcessor(wildcard_manager) if wildcard_manager is not None else None


def _conditional_character_override(app_context, *, reuse_current_context: bool) -> dict | None:
    if not reuse_current_context:
        return None
    context = getattr(app_context, "current_prompt_context", None)
    metadata = getattr(context, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    override = metadata.get("conditional_character_overrides")
    if not isinstance(override, dict):
        return None
    if "characters" not in override:
        return None
    characters = [str(value) for value in override.get("characters") or [] if str(value).strip()]
    if not characters:
        return {"characters": None}
    raw_ucs = [str(value) for value in override.get("uc") or []]
    ucs = [raw_ucs[index] if index < len(raw_ucs) else "" for index in range(len(characters))]
    return {
        "characters": characters,
        "uc": ucs,
    }


def conditional_character_override_active(app_context) -> bool:
    """True if an active per-run conditional character override is present on the
    current prompt context (e.g. produced by `char:1+=__wc__` at after_wildcard).
    Such an override outranks the SSOT snapshot for the actual payload."""
    return _conditional_character_override(app_context, reuse_current_context=True) is not None


CHARACTER_FREEZE_STORE_ATTR = "_character_freeze_store"


def _character_freeze_store(app_context, *, create: bool = False) -> dict[str, dict[str, str]] | None:
    if app_context is None:
        return None
    store = getattr(app_context, CHARACTER_FREEZE_STORE_ATTR, None)
    if isinstance(store, dict):
        return store
    if not create:
        return None
    store = {}
    setattr(app_context, CHARACTER_FREEZE_STORE_ATTR, store)
    return store


def read_frozen_character_slots(app_context) -> dict[str, dict[str, str]]:
    store = _character_freeze_store(app_context)
    if not isinstance(store, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for slot, payload in store.items():
        if not isinstance(payload, dict):
            continue
        prompt = str(payload.get("prompt") or "")
        if not prompt.strip():
            continue
        out[str(slot)] = {"prompt": prompt, "uc": str(payload.get("uc") or "")}
    return out


def frozen_character_slots_payload(app_context) -> list[dict[str, Any]]:
    store = _character_freeze_store(app_context)
    if not isinstance(store, dict):
        return []
    out: list[dict[str, Any]] = []
    for slot, payload in sorted(store.items()):
        if not isinstance(payload, dict):
            continue
        prompt = str(payload.get("prompt") or "")
        if not prompt.strip():
            continue
        entry: dict[str, Any] = {"slot": str(slot), "prompt": prompt, "uc": str(payload.get("uc") or "")}
        # slot_label = the 1-based character number, so the bar can tell multiple
        # frozen characters apart ("캐릭터 1" vs "캐릭터 2") instead of a bare "캐릭터".
        if payload.get("slot_label") is not None:
            entry["slot_label"] = payload.get("slot_label")
        # Per-wildcard components let the front-end bar reroll one wildcard inside a
        # frozen character (e.g. just __의상__) — only surfaced when the character
        # actually decomposed into wildcards.
        components = payload.get("components")
        if isinstance(components, list) and components:
            comp = [
                {"name": str(c.get("name") or ""), "value": str(c.get("value") or "")}
                for c in components
                if isinstance(c, dict) and str(c.get("name") or "")
            ]
            if comp:
                entry["components"] = comp
        out.append(entry)
    return out


# ── Per-wildcard character freeze (slot-scoped overrides) ────────────────────
# A frozen character stays generation-side a single expanded blob (the snapshot
# overlay path is unchanged), but we ALSO capture its per-wildcard rolls so the
# bar can reroll one wildcard at a time. The captured rolls live slot-scoped in
# app_context.wildcard_override_character[slot] = {resolved_key: value}; on a
# per-component reroll we drop the target key, re-expand the frame (the others
# pinned via _consume_override, the target re-rolling fresh), and rewrite the blob.
CHARACTER_WC_OVERRIDE_ATTR = "wildcard_override_character"


def _character_wc_override_store(app_context, *, create: bool = False) -> dict[str, dict[str, str]] | None:
    if app_context is None:
        return None
    store = getattr(app_context, CHARACTER_WC_OVERRIDE_ATTR, None)
    if isinstance(store, dict):
        return store
    if not create:
        return None
    store = {}
    setattr(app_context, CHARACTER_WC_OVERRIDE_ATTR, store)
    return store


def _character_rolls_map(context, slot_key: str) -> dict[str, str]:
    """Newest-wins {resolved_key: value} of the character-block wildcard rolls the
    context recorded for this slot. Skips the synthetic '(frozen)' marker roll."""
    rolls = getattr(context, "wildcard_rolls", None)
    out: dict[str, str] = {}
    if not isinstance(rolls, list):
        return out
    for roll in rolls:
        if not isinstance(roll, dict):
            continue
        if str(roll.get("location") or "") != "character":
            continue
        if str(roll.get("slot") or "") != slot_key:
            continue
        key = str(roll.get("key") or "")
        if not key or key == "(frozen)":
            continue
        out[key] = str(roll.get("value") or "")
    return out


def _character_slot_label(context, slot_key: str) -> Any:
    """The 1-based character number recorded on this slot's rolls (all rolls for a
    slot share it), for a human-readable multi-character label. None if unknown."""
    rolls = getattr(context, "wildcard_rolls", None)
    if not isinstance(rolls, list):
        return None
    for roll in rolls:
        if not isinstance(roll, dict):
            continue
        if str(roll.get("location") or "") != "character":
            continue
        if str(roll.get("slot") or "") != slot_key:
            continue
        if roll.get("slot_label") is not None:
            return roll.get("slot_label")
    return None


def _write_character_freeze(
    app_context,
    slot_key: str,
    prompt: str,
    uc: str,
    components_map: dict[str, str],
    slot_label: Any = None,
) -> bool:
    store = _character_freeze_store(app_context, create=True)
    if store is None:
        return False
    payload: dict[str, Any] = {"prompt": prompt, "uc": str(uc or "")}
    if slot_label is not None:
        payload["slot_label"] = slot_label
    if components_map:
        payload["components"] = [{"name": k, "value": v} for k, v in components_map.items()]
    store[slot_key] = payload
    override_store = _character_wc_override_store(app_context, create=True)
    if override_store is not None:
        if components_map:
            override_store[slot_key] = dict(components_map)
        else:
            override_store.pop(slot_key, None)
    return True


def _explicit_character_components(components: Any) -> dict[str, str]:
    # 그림 메타가 잘라 적은 값(예전 판 200자 + …)은 원문이 아니다 - 고정값으로 넣으면 다시 펼칠 때 그 토막이 들어간다.
    # 빼면 그 와일드카드만 고정에서 빠지고, 캐릭터 프롬프트(실행된 원문)는 그대로 고정된다(사용자 제보 2026-12-14).
    from core.headless_wildcard_service import is_truncated_wildcard_text

    if isinstance(components, dict):
        return {
            str(name): str(value or "")
            for name, value in components.items()
            if str(name or "").strip() and str(name) != "(frozen)"
            and not is_truncated_wildcard_text(value) and not is_truncated_wildcard_text(name)
        }
    if not isinstance(components, list):
        return {}
    out: dict[str, str] = {}
    for item in components:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("key") or "").strip()
        if not name or name == "(frozen)":
            continue
        value = str(item.get("value") or "")
        if (item.get("value_truncated") or item.get("name_truncated")
                or is_truncated_wildcard_text(value) or is_truncated_wildcard_text(name)):
            continue
        out[name] = value
    return out


def set_frozen_character_slot(
    app_context,
    slot: Any,
    prompt: Any,
    uc: Any = "",
    components: Any = None,
    slot_label: Any = None,
) -> bool:
    slot_key = str(slot or "").strip()
    prompt_text = str(prompt or "").strip()
    if not slot_key or not prompt_text:
        return False
    if components is not None:
        # Result-history callers provide the selected image's exact provenance.
        # An explicit empty list is meaningful: do not leak components from the
        # latest generation's current_prompt_context into an older image.
        components_map = _explicit_character_components(components)
        resolved_slot_label = slot_label
    else:
        # Backward-compatible live freeze: capture the current generation's
        # per-wildcard breakdown and display label.
        context = getattr(app_context, "current_prompt_context", None)
        components_map = _character_rolls_map(context, slot_key)
        resolved_slot_label = _character_slot_label(context, slot_key)
    return _write_character_freeze(
        app_context,
        slot_key,
        prompt_text,
        str(uc or ""),
        components_map,
        resolved_slot_label,
    )


def clear_frozen_character_slot(app_context, slot: Any | None = None) -> bool:
    store = _character_freeze_store(app_context)
    override_store = _character_wc_override_store(app_context)
    if slot is None:
        changed = bool(store) if isinstance(store, dict) else False
        if isinstance(store, dict):
            store.clear()
        if isinstance(override_store, dict):
            override_store.clear()
        return changed
    slot_key = str(slot or "").strip()
    if isinstance(override_store, dict):
        override_store.pop(slot_key, None)
    if not isinstance(store, dict):
        return False
    return store.pop(slot_key, None) is not None


def _find_character_frame(app_context, slot_key: str, mode: str, save_root) -> dict | None:
    # Character frames are a NAI concept; try the live mode first, then fall back
    # to NAI so a lingering freeze still resolves after a mode switch.
    for candidate_mode in _dedupe_modes(mode):
        normalized = load_character_settings(candidate_mode, save_root=save_root)
        frames = normalized.get("character_frames") if isinstance(normalized, dict) else []
        for candidate in frames or []:
            if isinstance(candidate, dict) and str(_frame_uuid(candidate)) == slot_key:
                return candidate
    return None


def reroll_frozen_character_slot(
    app_context,
    slot: Any,
    mode: str = "NAI",
    *,
    component_key: Any | None = None,
    save_root: Path | str | None = None,
) -> bool:
    """Re-roll a *frozen* character slot — whole, or one wildcard component.

    The source template (with wildcard tokens) still lives on the character frame,
    keyed by the same uuid we froze under. We re-expand it in a throwaway context
    (so live generation state is untouched). For a per-component reroll, the OTHER
    components are pinned via ``wildcard_override_character`` (consumed by
    ``_consume_override``) while the target key is dropped so it alone re-rolls;
    for a whole reroll everything re-rolls. The reassembled prompt becomes the new
    frozen blob (the generation path stays blob-based), and the fresh per-wildcard
    rolls become the new components.

    Returns False when the slot isn't frozen, its frame is gone, or the expansion
    is empty — the caller keeps the existing freeze and toasts.
    """
    slot_key = str(slot or "").strip()
    if not slot_key:
        return False
    store = _character_freeze_store(app_context)
    if not isinstance(store, dict) or slot_key not in store:
        return False
    if save_root is None:
        save_root = _save_root_from_context(app_context)
    frame = _find_character_frame(app_context, slot_key, mode, save_root)
    if frame is None:
        return False

    override_store = _character_wc_override_store(app_context, create=True)
    working = dict((override_store or {}).get(slot_key) or {})
    comp_key = str(component_key or "").strip()
    if comp_key:
        # Single component: drop just this pin so ONLY it re-rolls; keep the rest.
        # Tolerate a short token vs. the resolved (subfolder) key on either side.
        for existing in list(working.keys()):
            if existing == comp_key or existing.endswith("/" + comp_key) or existing.endswith("\\" + comp_key) \
                    or comp_key.endswith("/" + existing) or comp_key.endswith("\\" + existing):
                working.pop(existing, None)
    else:
        working = {}  # whole character: everything re-rolls
    if override_store is not None:
        override_store[slot_key] = working  # pin the fixed set for this re-expansion

    processor = _character_wildcard_processor(app_context)
    context = _get_prompt_context(app_context, reuse_current_context=False)
    prompt = expand_whole_character_text(frame.get("prompt", ""), processor, context, slot=slot_key)
    if not str(prompt).strip():
        # restore the prior override map so a failed reroll doesn't strip the pin
        if override_store is not None and isinstance(store.get(slot_key), dict):
            prior = {c.get("name"): c.get("value") for c in store[slot_key].get("components") or [] if isinstance(c, dict)}
            override_store[slot_key] = {k: v for k, v in prior.items() if k}
        return False
    uc = expand_whole_character_text(frame.get("uc", ""), processor, context, slot=slot_key)
    # New components = fixed (pinned) + freshly re-rolled, straight from the rolls.
    new_map = _character_rolls_map(context, slot_key)
    prior_label = store[slot_key].get("slot_label") if isinstance(store.get(slot_key), dict) else None
    return _write_character_freeze(app_context, slot_key, prompt, uc, new_map, prior_label)


def _dedupe_modes(mode: Any) -> list[str]:
    ordered = [str(mode or "NAI").upper(), "NAI"]
    seen: list[str] = []
    for item in ordered:
        if item and item not in seen:
            seen.append(item)
    return seen


def _all_frame_slot_ids(settings: dict | None) -> list[str]:
    frames = settings.get("character_frames") if isinstance(settings, dict) else []
    if not isinstance(frames, list):
        return []
    return [str(_frame_uuid(frame) or index) for index, frame in enumerate(frames, 1) if isinstance(frame, dict)]


def _prune_frozen_character_slots(app_context, settings: dict | None) -> bool:
    store = _character_freeze_store(app_context)
    override_store = _character_wc_override_store(app_context)
    valid_slots = set(_all_frame_slot_ids(settings))
    # keep the per-wildcard override map in lockstep with the freeze store
    if isinstance(override_store, dict):
        for slot in list(override_store.keys()):
            if str(slot) not in valid_slots:
                override_store.pop(slot, None)
    if not isinstance(store, dict) or not store:
        return False
    removed = False
    for slot in list(store.keys()):
        if str(slot) not in valid_slots:
            store.pop(slot, None)
            removed = True
    return removed


def _active_frame_slot_ids(frames: list[dict]) -> list[str]:
    return [str(_frame_uuid(frame) or index) for index, frame in enumerate(frames, 1)]


def _frozen_character_roll(slot: Any, prompt: Any, slot_label: Any = None) -> dict[str, Any]:
    roll: dict[str, Any] = {
        "key": "(frozen)",
        "value": str(prompt or ""),
        "location": "character",
        "slot": str(slot or ""),
    }
    if slot_label is not None:
        roll["slot_label"] = slot_label
    return roll


def _append_frozen_character_roll(rolls: list, slot: Any, prompt: Any, slot_label: Any = None) -> None:
    rolls.append(_frozen_character_roll(slot, prompt, slot_label))


def _replace_frozen_character_roll(rolls: list[dict[str, Any]], slot: Any, prompt: Any, slot_label: Any = None) -> list[dict[str, Any]]:
    slot_key = str(slot or "")
    kept = [
        dict(roll)
        for roll in rolls
        if not (
            isinstance(roll, dict)
            and roll.get("location") == "character"
            and str(roll.get("slot") or "") == slot_key
        )
    ]
    kept.append(_frozen_character_roll(slot_key, prompt, slot_label))
    return kept


def _snapshot_result(snapshot: dict, frame_slot_ids: list[str]) -> dict:
    characters = [str(value) for value in snapshot.get("characters") or []]
    ucs = [str(value) for value in snapshot.get("uc") or []]
    ids = [str(value) for value in snapshot.get("character_ids") or [] if str(value).strip()]
    if not ids:
        ids = frame_slot_ids[:len(characters)]
    while len(ucs) < len(characters):
        ucs.append("")
    result = {"characters": characters, "uc": ucs, "character_ids": ids}
    rolls = snapshot.get("wildcard_rolls")
    if isinstance(rolls, list) and rolls:
        result["wildcard_rolls"] = [dict(roll) for roll in rolls if isinstance(roll, dict)]
    shares = snapshot.get("shares")
    if isinstance(shares, dict) and shares:
        result["shares"] = {str(slot): str(text) for slot, text in shares.items()}
    return result


def _overlay_frozen_character_slots(app_context, result: dict, frame_slot_ids: list[str],
                                    frozen: dict[str, dict[str, str]] | None = None) -> dict:
    if frozen is None:
        frozen = read_frozen_character_slots(app_context)
    if not frozen:
        return result
    characters = list(result.get("characters") or [])
    ucs = list(result.get("uc") or [])
    ids = [str(value) for value in result.get("character_ids") or []]
    if not ids:
        ids = frame_slot_ids[:len(characters)]
    id_to_index = {slot_id: index for index, slot_id in enumerate(ids) if slot_id}
    rolls = [dict(roll) for roll in result.get("wildcard_rolls") or [] if isinstance(roll, dict)]
    shares = {str(slot): str(text) for slot, text in (result.get("shares") or {}).items()}
    for frame_index, slot_id in enumerate(frame_slot_ids):
        payload = frozen.get(slot_id)
        if not payload:
            continue
        index = id_to_index.get(slot_id, frame_index if frame_index < len(characters) else None)
        if index is None:
            continue
        while len(characters) <= index:
            characters.append("")
        while len(ucs) <= index:
            ucs.append("")
        while len(ids) <= index:
            ids.append(frame_slot_ids[len(ids)] if len(ids) < len(frame_slot_ids) else slot_id)
        characters[index] = payload["prompt"]
        ucs[index] = payload.get("uc", "")
        ids[index] = slot_id
        rolls = _replace_frozen_character_roll(rolls, slot_id, payload["prompt"], frame_index + 1)
        # 고정된 슬롯이 아래로 물려주는 것은 고정값 자체다(전개 루프의 frozen 분기와 같다).
        shares[slot_id] = payload["prompt"]
    merged = {"characters": characters, "uc": ucs, "character_ids": ids}
    if rolls:
        merged["wildcard_rolls"] = rolls
    if shares:
        merged["shares"] = shares
    return merged


def _character_rolls_from_context(context: PromptContext, start_index: int) -> list[dict[str, Any]]:
    rolls = getattr(context, "wildcard_rolls", None)
    if not isinstance(rolls, list) or len(rolls) <= start_index:
        return []
    return [
        dict(roll)
        for roll in rolls[start_index:]
        if isinstance(roll, dict) and roll.get("location") == "character"
    ]


def _replay_character_snapshot_rolls(app_context, snapshot: dict, *, reuse_current_context: bool) -> None:
    if not reuse_current_context:
        return
    rolls = snapshot.get("wildcard_rolls")
    if not isinstance(rolls, list) or not rolls:
        return
    context = getattr(app_context, "current_prompt_context", None)
    if context is None:
        return
    target_rolls = getattr(context, "wildcard_rolls", None)
    if isinstance(target_rolls, list):
        target_rolls.extend(dict(roll) for roll in rolls if isinstance(roll, dict))
    history = getattr(context, "wildcard_history", None)
    if isinstance(history, dict):
        for roll in rolls:
            if not isinstance(roll, dict):
                continue
            key = str(roll.get("key") or "")
            if key:
                history.setdefault(key, []).append(str(roll.get("value") or ""))


# Connect 공유 구간 마커. NAI 체계가 바뀌며 캐릭터 슬롯이 메인 프롬프트 역할까지
# 겸하게 되어, 슬롯 전체가 아니라 **일부만** 물려주고 싶은 경우가 생겼다(사용자 지정).
#
#   &connect: girl, original, black hair &end, extra prompts: 123, 456
#   └──────────── 물려주는 구간 ────────────┘  └─── 이 슬롯에만 남는다 ───┘
#
# 마커가 없으면 예전처럼 전체를 물려준다(하위 호환).
#
# ⚠️ 닫는 기호가 맨 `&` 가 아니라 `&end` 인 이유: `&` 하나로 닫으면 태그 안쪽의 `&`
#    (예: `preset:clothes/a&b&`)와 구분하려고 "태그를 끝내는 & 만 인정" 같은 추론을
#    해야 하고, 그 추론은 앞으로 들어올 문법마다 다시 틀린다. 낱말로 닫으면 그 문제가
#    통째로 사라진다(사용자 지정).
_CONNECT_OPEN_RE = re.compile(r"&connect\s*:?", re.IGNORECASE)
_CONNECT_CLOSE_RE = re.compile(r"&end", re.IGNORECASE)


def _split_connect_region(text: str) -> tuple[str, str, str]:
    """`(앞, 공유구간, 뒤)`. 마커가 없으면 `("", 전체, "")` — 전체가 공유다.

    `&end` 가 없으면 `&connect` 부터 끝까지가 공유 구간이다(뒤를 안 쓴 경우).
    """
    source = str(text or "")
    opened = _CONNECT_OPEN_RE.search(source)
    if not opened:
        return "", source, ""
    head = source[:opened.start()]
    rest = source[opened.end():]
    closed = _CONNECT_CLOSE_RE.search(rest)
    if not closed:
        return head, rest, ""
    return head, rest[:closed.start()], rest[closed.end():]


def has_connect_region(text: str) -> bool:
    return bool(_CONNECT_OPEN_RE.search(str(text or "")))


def wrap_connect_region(text: str) -> str:
    """전체를 `&connect: … &end` 로 감싼다. 이미 마커가 있거나 빈 칸이면 그대로.

    감싸는 것 자체는 **의미를 바꾸지 않는다**(마커 없음 = 전체 공유). 목적은 가르치는
    것이다 — 연결하는 순간 문법이 눈앞에 나타나고, 사용자는 `&end` 를 앞으로 당겨
    구간을 줄이기만 하면 된다(사용자 지정).
    """
    source = str(text or "").strip()
    if not source or has_connect_region(source):
        return str(text or "")
    return f"&connect: {source} &end"


def strip_connect_markers(text: str) -> str:
    """마커만 걷어내고 내용은 남긴다. 마커가 없으면 손대지 않는다.

    쉼표/공백 정리는 `_join_character_text` 에 맡긴다 — 이음매에서 생기는 `, ,` 나
    앞뒤에 남는 쉼표를 이미 처리하는 함수라, 여기서 정규식으로 다시 짜면 규칙이 둘로
    갈린다.
    """
    if not has_connect_region(text):
        return str(text or "")
    head, shared, tail = _split_connect_region(text)
    return _join_character_text(_join_character_text(head, shared), tail)


# 연결된 슬롯에서 `-태그` 는 **빼기**다(사용자 지정). 메인 프롬프트 입력창의 `-태그` 는
# 네거티브로 옮기는 뜻이지만(headless_generation_service._expand_input_wildcards), 여기서는
# 물려받은 것 중 그 태그를 지운다 — 같은 캐릭터인데 한 가지만 빼고 싶은 경우가 이 기능의
# 본래 용도다.
#
# ⚠️ `::` 가 있으면 건드리지 않는다. `-1.0::tag ::` 는 NAI 음수 가중치라 빼기가 아니다
#    (메인 입력창 쪽과 같은 판정).
_NAI_WEIGHT_HEAD = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)::\s*")
_NAI_WEIGHT_TAIL = re.compile(r"\s*::\s*$")


def _tag_match_key(tag: str) -> str:
    """비교용 키. NAI 가중치를 벗기고, 밑줄/공백/대소문자 차이를 없앤다.

    `-blonde hair` 로 `1.2::blonde_hair ::` 도 지울 수 있어야 한다 — 물려받은 쪽에
    가중치가 붙어 있다는 이유로 안 지워지면 사용자는 왜 안 되는지 알 수 없다.
    """
    text = _NAI_WEIGHT_TAIL.sub("", _NAI_WEIGHT_HEAD.sub("", str(tag or "").strip()))
    return " ".join(text.replace("_", " ").lower().split())


def _apply_minus_tags(text: str) -> str:
    """`-태그` 를 걷어내고, 그 태그가 있으면 함께 지운다. 없으면 조용히 버린다.

    ⚠️ 빼기는 **앞뒤를 가리지 않는다.** 물려받은 것이든 이 슬롯이 직접 쓴 것이든 같은
       이름이면 지운다 - "내 결과에서 이 태그를 빼라" 가 가장 단순한 뜻이고, 어느 쪽을
       지웠는지 사용자가 추적해야 하는 규칙은 쓸 수 없다.
    """
    tags = [piece.strip() for piece in split_tags_smart(str(text or ""))]
    tags = [piece for piece in tags if piece]
    drop: set[str] = set()
    kept: list[str] = []
    for tag in tags:
        if tag.startswith("-") and "::" not in tag:
            key = _tag_match_key(tag[1:])
            if key:
                drop.add(key)
            continue
        kept.append(tag)
    if not drop:
        return ", ".join(kept)
    return ", ".join(tag for tag in kept if _tag_match_key(tag) not in drop)


def _expand_connect_field(
    raw: str,
    inherited: str,
    processor: WildcardProcessor | None,
    context: PromptContext,
    slot,
    slot_label,
    *,
    linked: bool = False,
) -> tuple[str, str]:
    """한 칸(프롬프트 또는 UC)을 전개해 `(이 슬롯의 최종값, 아래로 물려줄 값)` 을 낸다.

    ⚠️ 세 토막을 **원문 순서대로** 전개한다. 공유 구간만 따로 전개하면 순차
       와일드카드(`__*wc__`)·종속(`__$m:s__`)의 카운터가 원문과 다른 순서로 돌아
       화면에 보이는 것과 다른 값이 나온다.

    물려주는 값 = **물려받은 것 + 공유 구간**. 물려받은 것은 언제나 흘려보낸다 —
    그게 이 사슬이 나르는 "캐릭터" 자체이고, 마커는 *내가 더한 것 중 무엇을 공유할지*
    만 정한다(마커가 없으면 더한 것 전부).

    ⚠️ **연결된 슬롯에서만** `-태그` 가 빼기로 동작한다(사용자 지정). 뺄 대상이 없는
       슬롯에서는 뜻이 없고, 그런 슬롯의 `-태그` 는 지금까지처럼 그대로 둔다 — 조용히
       사라지면 사용자가 오타를 눈치챌 수 없다.
       판정은 **링크 유무**로 한다. 물려받은 텍스트가 비었는지로 보면 원본 프롬프트가
       빈 경우에 빼기가 조용히 꺼진다.
    """
    head, shared, tail = _split_connect_region(raw)
    expand = lambda text: _expand_character_text(  # noqa: E731
        text, processor, context, slot=slot, slot_label=slot_label)
    expanded_head = expand(head)
    expanded_shared = expand(shared)
    expanded_tail = expand(tail)
    own = _join_character_text(_join_character_text(expanded_head, expanded_shared), expanded_tail)
    final = _join_character_text(inherited, own)
    share = _join_character_text(inherited, expanded_shared)
    if linked:
        # 지금 규약상 연결된 슬롯은 사슬이 금지되어 아래로 물려주지 않지만
        # (`_prune_character_links`), 두 값이 갈라져 있으면 언젠가 한쪽만 고친다.
        final = _apply_minus_tags(final)
        share = _apply_minus_tags(share)
    return (final, share)


def expand_whole_character_text(
    text: str,
    processor: WildcardProcessor | None,
    context: PromptContext,
    slot=None,
    slot_label=None,
) -> str:
    """원문 한 칸을 **슬롯 전개와 같은 순서**로 전개한다(물려받는 것 없이).

    슬롯 밖에서 원문을 통째로 전개하는 자리(캐릭터 Freeze 재굴림 · 조건부 override 생산자)가 쓴다.
    `_expand_character_text` 를 원문에 바로 부르면 Connect 마커를 **한 번만** 걷어, 마커가 두 쌍인 글에서 슬롯 전개와
    다른 토막이 나온다 - `girl, &connect: #memo &connect: hat &end` 가 슬롯에서는 `girl, hat` 인데 거기서는 뒤의
    `hat` 까지 주석 토막(`#memo &connect: hat`)에 딸려 사라졌다(Codex 리뷰 2026-10-11 3차).

    ⚠️ **주석이 없는 글은 예전 그대로** 한 번에 전개한다. 슬롯 순서는 첫 마커에서 구간을 나눠 따로 전개하므로,
       마커를 품은 블록(`<red &connect: hair|blue hair &end>`)이 경계에서 잘려 미전개 문자열로 남는다 - 이 자리들이
       주석과 무관하게 해 오던 전개가 바뀐다(Codex 4차 리뷰: 바로 앞 수정이 만든 회귀). 주석을 가리는 데 필요한
       때에만 슬롯 순서를 탄다.
    """
    source = str(text or "")
    if "#" not in source or not any(piece.startswith("#") for piece in _comment_pieces(source)):
        return _expand_character_text(text, processor, context, slot=slot, slot_label=slot_label)
    return _expand_connect_field(text, "", processor, context, slot, slot_label)[0]


def _join_character_text(base: str, own: str) -> str:
    """물려받은 텍스트 뒤에 이 슬롯이 직접 쓴 것을 잇는다. 한쪽이 비면 다른 쪽 그대로."""
    left = str(base or "").strip().strip(",").strip()
    right = str(own or "").strip().strip(",").strip()
    if not left:
        return right
    if not right:
        return left
    return f"{left}, {right}"


def strip_comment_tags(text: Any) -> str:
    """`#` 로 시작하는 토막(주석)을 걷는다. 주석이 없으면 **원문 그대로** 돌려준다.

    메인 프롬프트의 규칙과 같다(`api_service.call_generation_api`): 쉼표로 가른 토막의 앞뒤 공백 · 개행을 떼고
    `#` 로 시작하면 주석이다. 주석이 없는 글은 다시 조립하지 않는다 - 조립하면 공백 · 개행이 바뀌어 모든 생성의
    기록이 달라진다.
    """
    source = str(text or "")
    if "#" not in source:
        return source
    pieces = _comment_pieces(source)
    if not any(piece.startswith("#") for piece in pieces):
        return source
    return ", ".join(piece for piece in pieces if piece and not piece.startswith("#"))


def _comment_pieces(text: str) -> list[str]:
    """주석을 가릴 때의 토막 - **슬롯 전개가 실제로 가르는 그대로** 가른다.

    슬롯 전개의 순서(`_expand_connect_field` -> `_expand_character_text`)를 한 줄도 다르지 않게 밟는다:
      1. 첫 Connect 마커 한 쌍으로 세 구간을 나눈다 - 구간은 **따로** 전개된다(꺾쇠 깊이가 넘어가지 않는다).
      2. 구간 안에 마커가 또 있으면 `strip_connect_markers` 가 그 앞뒤를 `, ` 로 **이어 붙인다** - 두 번째 마커는
         쉼표와 같고, 꺾쇠 깊이는 그 너머로 이어진다(`<a &connect: #memo, b>` 는 블록 하나다).
      3. 그 글을 `split_tags_smart` 로 가른다.
    따로 짠 판정은 이 순서와 갈렸다(Codex 리뷰 2026-10-11 두 번: 마커를 경계로 안 봤고, 그다음엔 2 를 구간 나누기로
    잘못 옮겼다). 화면(`promptCommentLayer.mjs` 의 `promptPieces`)도 같은 순서다.
    """
    source = str(text or "")
    parts = _split_connect_region(source) if has_connect_region(source) else (source,)
    return [piece.strip() for part in parts for piece in split_tags_smart(strip_connect_markers(part))]


def character_text_is_blank(text: Any) -> bool:
    """나갈 태그가 하나도 없는 글인가 - 비었거나 주석뿐이다.

    '빈 프롬프트의 슬롯은 나가지 않는다' 를 가르는 자리들이 함께 쓴다(`active_character_frames` · 조건부의 슬롯
    마스크 · 조건부 override 생산자). 주석뿐인 슬롯을 활성으로 세면 전개 결과는 한 명이 적은데 좌표는 그대로라,
    CUSTOM 좌표가 통째로 버려진다(Codex 리뷰 2026-10-11). 주석이 없는 글의 판정은 예전 그대로다.
    """
    source = str(text or "")
    if not source.strip():
        return True
    if "#" not in source:
        return False
    return not any(piece and not piece.startswith("#") for piece in _comment_pieces(source))


def strip_character_comment_tags(
    characters: list, ucs: list, positions: list, ids: list,
) -> tuple[list, list, list, list]:
    """char_captions 를 조립하기 직전의 네 목록에서 주석을 걷는다. 주석뿐이던 캐릭터는 뺀다.

    슬롯 전개(`_expand_character_text`)를 거치지 않는 소스(인페인트 세션 · Interactive · 즉시 생성 · 저장된 요청)를
    위한 목이다. 슬롯 전개가 주석뿐인 슬롯을 내지 않는 것과 같은 결과가 되게, 걷고 나서 빈 캐릭터는 같은 번호의
    네거티브 · 좌표 · id 와 함께 뺀다(원래 비어 있던 것은 건드리지 않는다). 주석이 하나도 없으면 받은 목록 그대로다.
    """
    if not any("#" in str(text or "") for text in list(characters) + list(ucs)):
        return characters, ucs, positions, ids
    count = len(characters)
    cleaned = [strip_comment_tags(text) for text in characters]
    keep = [index for index, text in enumerate(cleaned)
            if text.strip() or not str(characters[index] or "").strip()]
    if len(keep) == count:
        # 아무도 빠지지 않았다 - 좌표 · id 는 받은 그대로 둔다(길이가 모자라도 뒤에서 예전 규칙으로 채운다).
        return cleaned, [strip_comment_tags(text) for text in ucs], positions, ids
    # ⚠️ 누가 빠지면 좌표 · id 를 **원래 번호로** 채운 뒤 같이 거른다. 모자란 채로 두면 남은 캐릭터에 빠진
    #    캐릭터의 것이 붙고, 개수가 우연히 맞아 use_coords 까지 켜진다(Codex 리뷰 2026-10-11).
    #    모자란 좌표는 None(= 좌표 없음)이다. 모자란 id 는 **원래 번호**(index + 1)로 채운다 - 조립하는 쪽이
    #    거르기 전에 채웠을 값이다. 거른 뒤에 채우게 두면 앞의 id 와 겹친다(`["1","2"]` 에서 첫째가 빠지면
    #    `["2","2"]` - Codex 2차 리뷰). id 를 아예 안 받았으면 빈 목록 그대로 둔다(뒤에서 새 번호로 매긴다).
    padded_positions = list(positions) + [None] * (count - len(positions))
    padded_ids = list(ids) + [str(index + 1) for index in range(len(ids), count)]
    return (
        [cleaned[index] for index in keep],
        [strip_comment_tags(ucs[index]) if index < len(ucs) else "" for index in keep],
        [padded_positions[index] for index in keep] if positions else [],
        [padded_ids[index] for index in keep] if ids else [],
    )


def _expand_character_text(
    text: str,
    processor: WildcardProcessor | None,
    context: PromptContext,
    slot=None,
    slot_label=None,
) -> str:
    # ⚠️ 구간 마커는 **여기서** 걷어낸다. 마커는 지시어이지 태그가 아니라 어느 경로로
    #    전개되든 프롬프트에 남으면 안 된다. `_expand_connect_field` 는 이미 세 토막으로
    #    잘라 넘기므로 무해하고, 그 밖의 경로(캐릭터 Freeze 리롤 · 조건부 override 생산자
    #    등)가 원문을 그대로 전개할 때 마커가 문자열로 NAI 까지 나가던 것을 막는다
    #    (Codex 리뷰 2026-08-24 #4, 실측: `&connect: girl &end, extra` 가 그대로 나왔다).
    #    이 함수가 캐릭터 텍스트 전개의 SSOT 라 여기 한 곳이면 모든 표면이 옳아진다.
    pieces = [piece.strip() for piece in split_tags_smart(strip_connect_markers(text))]
    # `#` 로 시작하는 토막은 주석이다(사용자 지정 2026-10-11 - 메인 프롬프트와 같은 규칙). 전개 **전에** 걷는다 -
    # 주석 안의 와일드카드는 굴리지 않는다(`#__hair__` 로 한 줄을 꺼 둘 수 있다).
    pieces = [piece for piece in pieces if piece and not piece.startswith("#")]
    if not pieces:
        return ""
    if processor is None:
        return ", ".join(pieces)
    # location='character'(+slot)으로 캐릭터 블록 와일드카드 롤을 위치 인식 기록한다(Wildcard
    # Watch 블록별 뷰). slot은 안정 uuid, slot_label은 표시용 1-based 번호다.
    expanded = ", ".join(
        processor.expand_tags(pieces, context, location='character', slot=slot, slot_label=slot_label))
    # 와일드카드가 낸 글에 주석이 들어 있을 수 있다(`<girl,#note|...>` · 와일드카드 파일의 줄). 여기서 안 걸으면
    # 스냅샷 · 아래로 물려주는 몫에는 남고 NAI 로는 안 나가, 화면의 굴림 결과와 실제가 갈린다(Codex 리뷰 2026-10-11).
    return strip_comment_tags(expanded)


def _session_pool_pinned_frames(app_context, settings: dict, mode: str) -> list[dict]:
    roster = getattr(app_context, "character_session_roster", None)
    if not isinstance(roster, dict) or roster.get("mode") != mode:
        return []
    pin = tuple(roster.get("pin") or ())
    if not pin or pin not in (roster.get("present") or set()):
        return []
    token = f'__{roster["key"]}__'
    return [frame for frame in active_character_frames(settings)
            if frame.get("session_wildcard") and token in str(frame.get("prompt") or "")]


def _overlay_session_pool_pin(app_context, settings, result, pinned_frames, *, reuse_current_context, conditional=False):
    """Replace only the pool slot; keep unrelated conditional/frozen results intact."""
    if not pinned_frames:
        return result
    all_frames = settings.get("character_frames") or []
    active_ids = _active_frame_slot_ids(active_character_frames(settings))
    mask = _conditional_slot_mask(app_context) if conditional else None
    base_ids = ([_frame_uuid(frame) for frame, keep in zip(all_frames, mask) if keep]
                if mask is not None and len(mask) == len(all_frames) else active_ids)
    ids = list(result.get("character_ids") or base_ids)
    chars, ucs = result.get("characters") or [], result.get("uc") or []
    values = {sid: (prompt, ucs[index] if index < len(ucs) else "")
              for index, (sid, prompt) in enumerate(zip(ids, chars))}
    processor = _character_wildcard_processor(app_context)
    context = _get_prompt_context(app_context, reuse_current_context=reuse_current_context)
    shares = dict(result.get("shares") or {})
    for frame in pinned_frames:
        sid = _frame_uuid(frame)
        index = active_ids.index(sid) + 1
        prompt, share = _expand_connect_field(frame.get("prompt", ""), "", processor, context, sid, index)
        uc, _ = _expand_connect_field(frame.get("uc", ""), "", processor, context, sid, index)
        values[sid] = (prompt, uc)
        shares[sid] = share
    ordered = [_frame_uuid(frame) for frame in all_frames if _frame_uuid(frame) in values]
    ordered.extend(sid for sid in values if sid not in ordered)
    updated = dict(result, characters=[values[sid][0] for sid in ordered],
                   uc=[values[sid][1] for sid in ordered], character_ids=ordered)
    pool_ids = {_frame_uuid(frame) for frame in pinned_frames}
    updated["shares"] = shares
    updated["wildcard_rolls"] = [roll for roll in result.get("wildcard_rolls") or []
                                 if str(roll.get("slot") or "") not in pool_ids]
    updated["character_positions"] = resolved_character_positions(
        settings, count=len(ordered), slot_mask=[_frame_uuid(frame) in values for frame in all_frames])
    return updated


_LIVE_SNAPSHOT = object()


def character_params_from_settings(
    app_context,
    mode: str = "NAI",
    settings: dict | None = None,
    *,
    reuse_current_context: bool = True,
    save_root: Path | str | None = None,
    prefer_snapshot: bool = False,
    pinned: dict[str, dict[str, str]] | None = None,
    frozen_override: dict[str, dict[str, str]] | None = None,
    snapshot_override: Any = _LIVE_SNAPSHOT,
) -> dict:
    """Resolve the character params for this call, with the SSOT precedence:

      1. An active conditional character override (per-run, e.g. ``char:1+=__wc__``)
         wins except for the actively pinned session-pool slot. The snapshot
         must never bypass unrelated conditional results.
      2. No active frames (module disabled / all slots inactive/empty) → no
         characters. A stale snapshot is NOT consumed while inactive (it may still
         persist so re-enabling restores the roll).
      3. ``prefer_snapshot`` and a stored (mode-keyed) snapshot exists → reuse it
         without re-rolling unrelated slots (the pool pin still wins). This is how Generate (reroll OFF) and the
         random prompt grounding stay identical to what was rolled.
      4. Otherwise perform ONE fresh wildcard expansion and return it.

    ``pinned`` = {slot uuid: {"prompt", "uc", "share"}}: step 4 does NOT re-expand these
    slots - it reuses the given result (and hands ``share`` down to Connect children).
    Used by ``roll_character_slot`` so one slot's [Refresh] leaves the others alone.
    ``frozen_override`` supplies a private freeze snapshot for a queued one-shot
    request. It also suppresses pruning of the shared freeze store.
    ``snapshot_override`` replaces the live roll snapshot for step 3 (None = no
    snapshot) - a queued Generate reuses the roll it saw when it was clicked.

    This function does NOT persist the snapshot — storage is explicit at the
    authoritative roll sites (Random / Generate / Refresh) via
    ``store_character_roll_snapshot``, so one-off callers (Seed Fan-out,
    event-stream freeze) can expand without clobbering the session snapshot.
    The pool pin replaces only its active session slot; other conditional and
    frozen results retain their precedence and their stored values.
    """
    if save_root is None:
        save_root = _save_root_from_context(app_context)
    # (1) Conditional override is per-run and outranks the snapshot.
    # ⚠️ 불변식(재발 버그 영역 — "피곤한 버그"): 이 분기는 아래 step 4의
    # _expand_character_text(와일드카드 전개)를 *우회*한다. 조건부 훅은 after_wildcard
    # (파이프라인의 유일한 전개 패스 이후)에 돌기 때문에, override 생산자
    # (conditional_prompt_runtime._store_character_overrides)가 emit하는 모든 캐릭터
    # 텍스트의 와일드카드를 *스스로* 전개해 둬야 한다. 표면별로 하나씩 누락돼 5회 재발했다:
    #   S1 액션 주입(char:N+=__wc__) 5c72e6e6 · S2 char_replace 8dd8bb9e ·
    #   S3 슬롯 베이스(캐릭터 칸 직접 입력) 97572409.
    # override에는 raw 토큰을 절대 넣지 말 것. (로컬 상세: CONDITIONAL_CHAR_WILDCARD_TRAP.md)
    override = _conditional_character_override(app_context, reuse_current_context=reuse_current_context)
    normalized = (
        normalize_character_settings(settings)
        if settings is not None
        else load_character_settings(mode, save_root=save_root)
    )
    pool_frames = _session_pool_pinned_frames(app_context, normalized, mode)
    pool_ids = {_frame_uuid(frame) for frame in pool_frames}
    if override is not None:
        return _overlay_session_pool_pin(app_context, normalized, override, pool_frames,
                                         reuse_current_context=reuse_current_context, conditional=True)
    if frozen_override is None:
        _prune_frozen_character_slots(app_context, normalized)
    # (2) Inactive / no active frames → never consume a stale snapshot.
    frames = active_character_frames(normalized)
    if not frames:
        return {"characters": None}

    frame_slot_ids = _active_frame_slot_ids(frames)

    # (3) Reuse the stored roll without re-rolling. Frozen slots overlay the
    # snapshot so a user pin wins without forcing unrelated slots to reroll.
    if prefer_snapshot:
        snapshot = (read_character_roll_snapshot(app_context, mode)
                    if snapshot_override is _LIVE_SNAPSHOT else snapshot_override)
        if snapshot is not None:
            result = _snapshot_result(snapshot, frame_slot_ids)
            result = _overlay_frozen_character_slots(app_context, result, frame_slot_ids, frozen_override)
            result = _overlay_session_pool_pin(app_context, normalized, result, pool_frames,
                                               reuse_current_context=reuse_current_context)
            _replay_character_snapshot_rolls(app_context, result, reuse_current_context=reuse_current_context)
            return result

    # (4) Fresh expansion (not stored here — see docstring).
    # 세션 풀의 판을 굴리기 **전에** 적는다 - 굴리는 사이 풀이 바뀌면 저장하지 않는다(`store_character_roll_snapshot`).
    session_generation = getattr(getattr(app_context, "wildcard_manager", None), "session_generation", None)
    processor = _character_wildcard_processor(app_context)
    context = _get_prompt_context(app_context, reuse_current_context=reuse_current_context)
    roll_start = len(context.wildcard_rolls) if isinstance(getattr(context, "wildcard_rolls", None), list) else 0
    frozen = (read_frozen_character_slots(app_context) if frozen_override is None else frozen_override)

    characters = []
    ucs = []
    character_ids = []
    # Connect: 앞선 슬롯의 **전개 결과**를 물려받는다. 이 루프가 활성 프레임을 화면
    # 순서대로 한 번 훑고, 링크는 항상 앞을 가리키므로(`_prune_character_links`)
    # 참조 시점에 값이 이미 확정돼 있다. 별도의 패스도, 순서 뒤집기도 필요 없다.
    expanded_by_uuid: dict[str, tuple[str, str]] = {}
    for slot_index, frame in enumerate(frames, 1):
        slot = frame_slot_ids[slot_index - 1] if slot_index - 1 < len(frame_slot_ids) else str(slot_index)
        frozen_payload = frozen.get(slot) if slot not in pool_ids else None
        if frozen_payload:
            prompt = frozen_payload["prompt"]
            uc = frozen_payload.get("uc", "")
            rolls = getattr(context, "wildcard_rolls", None)
            if isinstance(rolls, list):
                _append_frozen_character_roll(rolls, slot, prompt, slot_index)
        elif pinned and slot in pinned and slot not in pool_ids:
            # [Refresh] 가 건드리지 않는 슬롯 - 지난 결과를 그대로 쓴다. 아래로 물려줄 몫도
            # 지난 것이다(Connect 자식이 이 슬롯의 **같은** 값을 이어받게).
            pin = pinned[slot]
            prompt = str(pin.get("prompt") or "")
            uc = str(pin.get("uc") or "")
            expanded_by_uuid[slot] = (str(pin.get("share") or prompt), uc)
            if prompt:
                characters.append(prompt)
                ucs.append(uc)
                character_ids.append(slot)
            continue
        else:
            # 물려받은 것이 앞, 이 슬롯이 직접 쓴 것이 뒤 (사용자 지정: 연결 중에는
            # 두 칸이 "추가할" 칸이 된다). 고정된 원본을 물려받으면 그 고정값이 온다 —
            # 원본이 어느 분기로 확정됐든 `expanded_by_uuid` 에는 결과만 담기기 때문.
            link = str(frame.get("connect_to") or "")
            base_prompt, base_uc = expanded_by_uuid.get(link, ("", ""))
            prompt, share_prompt = _expand_connect_field(
                frame.get("prompt", ""), base_prompt, processor, context, slot, slot_index,
                linked=bool(link))
            uc, share_uc = _expand_connect_field(
                frame.get("uc", ""), base_uc, processor, context, slot, slot_index,
                linked=bool(link))
            expanded_by_uuid[slot] = (share_prompt, share_uc)
            if prompt:
                characters.append(prompt)
                ucs.append(uc)
                character_ids.append(slot)
            continue
        expanded_by_uuid[slot] = (prompt, uc)
        if prompt:
            characters.append(prompt)
            ucs.append(uc)
            character_ids.append(slot)

    if not characters:
        return {"characters": None}
    return {
        "characters": characters,
        "uc": ucs,
        "character_ids": character_ids,
        "wildcard_rolls": _character_rolls_from_context(context, roll_start),
        # 슬롯이 아래로 물려주는 **전개된** 몫. 이미 위에서 계산해 둔 값이라 공짜다.
        # V5 Scene 이 같은 이벤트 안에서 컷을 넘길 때 배역을 이어가는 데 쓴다 — 배역이
        # 와일드카드면 **뽑힌 결과**를 이어야 하고(사용자 지정), 그 값이 여기 있다.
        # ⚠️ 마커가 없는 슬롯은 "전체 공유"라 프롬프트 전체가 담긴다(`_split_connect_region`).
        #    쓰는 쪽이 `has_connect_region()` 으로 걸러야 한다.
        "shares": {slot: pair[0] for slot, pair in expanded_by_uuid.items() if pair[0]},
        "session_generation": session_generation,
    }



# ─────────────────────────────────────────────────────────────────────────────
# SSOT character roll snapshot
#
# The character-prompt wildcard roll has exactly ONE source of truth at runtime:
# ``app_context._character_roll_snapshot`` = {MODE: {"characters": [...], "uc": [...]}}.
# It is the only roll — preview, Random box, and the NAI
# Generate payload all read the SAME snapshot. It is RUNTIME ONLY and must never
# be written to CharacterModule_*.json.
#
# Mode-keyed: a NAI roll is stored under "NAI" and only read back under "NAI", so
# switching API mode (or a stray request carrying a different api_mode) can never
# apply another mode's characters. (NAI v4/v4.5 is the only consumer of char
# captions anyway — see api_service _call_nai_api — but mode-keying is a cheap
# extra guard and keeps per-mode previews independent.)
#
# Who rolls (authoritative writers): Random (when reroll_on_generate is False),
# the "Refresh Preview" button, and Generate (when reroll_on_generate is True or
# no snapshot exists yet). State reads (panel open / get_module_state / set_param
# echo / preview render) NEVER re-roll — they only read the snapshot.
# ─────────────────────────────────────────────────────────────────────────────

CHARACTER_ROLL_SNAPSHOT_ATTR = "_character_roll_snapshot"


def _snapshot_mode_key(mode: str | None) -> str:
    return str(mode or "NAI").upper()


def _snapshot_store(app_context) -> dict | None:
    store = getattr(app_context, CHARACTER_ROLL_SNAPSHOT_ATTR, None)
    return store if isinstance(store, dict) else None


# 세션 풀의 판(`WildcardManager.session_generation`)과 굴림 스냅샷을 함께 지키는 잠금 - '판 비교 + 저장' 과 '판 올리기 + 스냅샷
# 버리기' 가 서로 끼어들지 않게 한다(Codex 리뷰 33차: 비교를 통과한 뒤 옵션이 바뀌고 그다음 저장이 옛 줄을 되살렸다).
_SESSION_SNAPSHOT_LOCK = threading.RLock()


def current_session_generation(app_context) -> int | None:
    return getattr(getattr(app_context, "wildcard_manager", None), "session_generation", None)


def bump_session_generation(app_context, mode: str | None = None) -> None:
    """세션 풀이 바뀌었다(갈아 끼우기 · 옵션 · 비우기) - 판을 올리고 굴림 스냅샷을 버린다(mode=None 이면 모든 모드). 한 잠금 안에서."""
    with _SESSION_SNAPSHOT_LOCK:
        manager = getattr(app_context, "wildcard_manager", None)
        if manager is not None:
            manager.session_generation = getattr(manager, "session_generation", 0) + 1
        clear_character_roll_snapshot(app_context, mode)


def read_character_roll_snapshot(app_context, mode: str = "NAI") -> dict | None:
    """Return the stored SSOT roll snapshot for ``mode`` ({"characters", "uc"}) or None.

    ⚠️ 세션 풀의 판이 다른 스냅샷(옛 풀로 굴린 것)은 없는 것으로 친다 - Generate(재굴림 끔)도 Refresh 의 보존분도 그것을 쓰면
       옛 줄이 나간다(Codex 리뷰 33차)."""
    store = _snapshot_store(app_context)
    if store is None:
        return None
    snapshot = store.get(_snapshot_mode_key(mode))
    if isinstance(snapshot, dict) and snapshot.get("characters"):
        rolled_at = snapshot.get("session_generation")
        now = current_session_generation(app_context)
        if rolled_at is not None and now is not None and rolled_at != now:
            return None
        return snapshot
    return None


def read_character_shares(app_context, mode: str = "NAI") -> dict[str, str]:
    """슬롯이 아래로 물려주는 **전개된** 몫을 slot uuid 로 찾는다. 없으면 빈 dict.

    배역이 `&connect:__wildcard__&end` 처럼 굴려진 것일 때, **뽑힌 결과**를 집는 유일한
    입구다. 조건부 override 경로는 전개를 우회하므로 여기에 안 담긴다(사용자 결정으로
    조건부는 Connect 계열에서 제외).

    ⚠️ 마커가 없는 슬롯은 "전체 공유"라 프롬프트 전체가 담긴다 - 쓰는 쪽이
       `has_connect_region()` 으로 먼저 걸러야 한다.
    """
    snapshot = read_character_roll_snapshot(app_context, mode)
    shares = (snapshot or {}).get("shares")
    if not isinstance(shares, dict):
        return {}
    return {str(slot): str(text) for slot, text in shares.items() if str(text)}


def store_character_roll_snapshot(app_context, params: dict | None, mode: str = "NAI") -> dict | None:
    """Store ``params`` (an expanded character roll) as the SSOT snapshot for ``mode``.

    Returns the stored snapshot. If ``params`` carries no characters this is a
    NO-OP — it does NOT clear an existing snapshot. (An empty result usually means
    the module went inactive or a conditional override produced nothing for this
    run; the persisted roll must survive so re-enabling restores it. Explicit
    invalidation on content edits goes through ``clear_character_roll_snapshot``.)
    """
    if app_context is None:
        return None
    if not (isinstance(params, dict) and params.get("characters")):
        return None
    with _SESSION_SNAPSHOT_LOCK:
        return _store_character_roll_snapshot_locked(app_context, params, mode)


def _store_character_roll_snapshot_locked(app_context, params: dict, mode: str) -> dict | None:
    # 굴리는 사이 세션 풀이 바뀌었다(옵션 · 갈아 끼우기) - 이 굴림은 옛 풀의 줄을 든다. 저장하지 않는다(Codex 리뷰 32차).
    # 비교와 저장은 `_SESSION_SNAPSHOT_LOCK` 안에서 한 번에 - 판 올리기(`bump_session_generation`)가 그 사이에 못 낀다(33차).
    rolled_at = params.get("session_generation")
    now = current_session_generation(app_context)
    if rolled_at is not None and now is not None and rolled_at != now:
        return None
    store = _snapshot_store(app_context)
    if store is None:
        store = {}
        setattr(app_context, CHARACTER_ROLL_SNAPSHOT_ATTR, store)
    snapshot = {
        "characters": [str(value) for value in params.get("characters") or []],
        "uc": [str(value) for value in params.get("uc") or []],
    }
    character_ids = [str(value) for value in params.get("character_ids") or [] if str(value).strip()]
    if character_ids:
        snapshot["character_ids"] = character_ids
    rolls = params.get("wildcard_rolls")
    if isinstance(rolls, list) and rolls:
        snapshot["wildcard_rolls"] = [dict(roll) for roll in rolls if isinstance(roll, dict)]
    shares = params.get("shares")
    if isinstance(shares, dict) and shares:
        snapshot["shares"] = {str(slot): str(text) for slot, text in shares.items() if str(text)}
    # 이 굴림이 쓴 세션 풀의 판 - 읽을 때 판이 다르면 없는 것으로 친다(`read_character_roll_snapshot`).
    generation = rolled_at if rolled_at is not None else now
    if generation is not None:
        snapshot["session_generation"] = generation
    store[_snapshot_mode_key(mode)] = snapshot
    return snapshot


def clear_character_roll_snapshot(app_context, mode: str | None = None) -> None:
    """Invalidate the SSOT snapshot. With ``mode`` clears just that mode; otherwise
    clears every mode (used on character content edits — the active mode is what
    the panel edits, and clearing all is the safe superset)."""
    if app_context is None:
        return
    store = _snapshot_store(app_context)
    if store is None:
        return
    if mode is None:
        store.clear()
    else:
        store.pop(_snapshot_mode_key(mode), None)


def roll_character_params(
    app_context,
    mode: str = "NAI",
    settings: dict | None = None,
    *,
    reuse_current_context: bool = False,
    save_root: Path | str | None = None,
) -> dict:
    """Perform ONE fresh character-prompt wildcard expansion and store it as the
    SSOT snapshot for ``mode``. Used by Random (reroll OFF) and Refresh Preview.
    Returns the expanded params ({"characters", "uc"} or {"characters": None}).

    Honors the same precedence as ``character_params_from_settings``: an active
    conditional override or an inactive module short-circuits before any roll.
    A conditional override (reuse_current_context=True) is per-run and is NOT
    persisted as the snapshot.
    """
    params = character_params_from_settings(
        app_context,
        mode=mode,
        settings=settings,
        reuse_current_context=reuse_current_context,
        save_root=save_root,
        prefer_snapshot=False,
    )
    # Only persist a genuine fresh expansion. A conditional override (returned via
    # reuse_current_context=True) must not become the persistent snapshot.
    override_active = (
        reuse_current_context
        and _conditional_character_override(app_context, reuse_current_context=True) is not None
    )
    if not override_active:
        store_character_roll_snapshot(app_context, params, mode)
    return params


def session_pool_request_characters(app_context, request: dict) -> dict:
    """Resolve a single request from its captured settings; never store its forced roll.

    The selected wildcard is replaced only in this private settings copy. Other
    slots reuse the captured roll when reroll-on-generate was off; Connect children
    are expanded again so they inherit the selected character. No app-wide override,
    freeze, or roll snapshot is written, including on exceptions and API retries.
    """
    from copy import deepcopy

    mode = str(request["mode"])
    settings = deepcopy(request["settings"])
    slot = str(request["slot"])
    token = f'__{request["wildcard"]}__'
    target = next((frame for frame in settings["character_frames"] if _frame_uuid(frame) == slot), None)
    if target is None or token not in str(target.get("prompt") or ""):
        raise ValueError("생성 요청의 랜덤 슬롯을 찾을 수 없습니다.")
    target["prompt"] = target["prompt"].replace(token, str(request["line"]))
    # This literal copy must survive normalization even if the live pool was cleared.
    target["session_wildcard"] = False
    frames = active_character_frames(settings)
    ids = _active_frame_slot_ids(frames)
    targets = {slot}
    for frame, sid in zip(frames, ids):
        if str(frame.get("connect_to") or "") in targets:
            targets.add(sid)
    conditional = request.get("conditional") or {}
    # Preserve the current run's changes to unrelated slots. The selected slot and
    # its Connect children intentionally resolve from their captured templates.
    for frame in settings["character_frames"]:
        sid = _frame_uuid(frame)
        value = conditional.get(sid)
        if sid not in targets and isinstance(value, dict) and (not value.get("active") or character_text_is_blank(value.get("prompt"))):
            frame["is_muted"] = True
    frames = active_character_frames(settings)
    ids = _active_frame_slot_ids(frames)
    snapshot = request.get("snapshot") or {}
    prior = _snapshot_result(snapshot, ids)
    shares = prior.get("shares") or {}
    pinned = {sid: {"prompt": prompt, "uc": uc, "share": shares.get(sid, prompt)}
              for sid, prompt, uc in zip(prior["character_ids"], prior["characters"], prior["uc"])
              if sid not in targets}
    frozen = deepcopy(request.get("frozen") or {})
    frozen.pop(slot, None)
    for sid, value in conditional.items():
        if sid in ids and sid not in targets:
            pinned[sid] = {"prompt": str(value.get("prompt") or ""), "uc": str(value.get("uc") or "")}
            frozen.pop(sid, None)  # Conditional results outrank ordinary slot freeze.
    result = character_params_from_settings(
        app_context, mode=mode, settings=settings, reuse_current_context=False,
        pinned=pinned, frozen_override=frozen,
    )
    if slot not in (result.get("character_ids") or []):
        raise ValueError("선택한 캐릭터의 출력 줄이 비어 있습니다.")
    result["character_positions"] = resolved_character_positions(settings, count=len(result["characters"]))
    return result


# 큐에 넣는 순간의 캐릭터 상태(사용자 제보 2026-11-02).
#
# ⚠️ 일반 Generate 는 캐릭터를 요청에 싣지 않고 **실행 직전**에 설정에서 풀었다(api_service 5-1).
#    그래서 생성 중에 캐릭터 프롬프트를 고치면 이미 쌓아 둔 장까지 고친 값으로 나갔다 - 메인
#    프롬프트는 누른 순간의 글이 나가는데 캐릭터만 어긋났다. 이제 누른 순간의 설정 · 굴림 스냅숏 ·
#    📌 고정을 사본으로 떠 두고, 실행 때 그 사본으로 푼다.
#    와일드카드 전개(재굴림 켬)와 굴림 기록은 그대로 **실행 때** 한다 - 기록이 그 장의 프롬프트
#    맥락에 붙어야 하기 때문이다(누를 때 풀면 앞 장의 맥락에 붙는다).
QUEUED_CHARACTER_CAPTURE_KEY = "_queued_character_capture"


def capture_queued_characters(app_context, mode: str = "NAI") -> dict | None:
    """누른 순간의 캐릭터 설정 사본. 캐릭터 서비스가 없는 맥락(옛 시험 · 데스크톱)이면 None - 예전처럼 실행 때 읽는다."""
    from copy import deepcopy

    getter = getattr(app_context, "_character_service", None)
    if not callable(getter):
        return None
    service = getter()
    settings_for = getattr(service, "settings_for", None)
    if not callable(settings_for):
        return None
    mode_key = _snapshot_mode_key(mode)
    with getattr(service, "_commit_lock", _SESSION_SNAPSHOT_LOCK), _SESSION_SNAPSHOT_LOCK:
        settings = settings_for(mode_key)
        if not isinstance(settings, dict):
            return None
        snapshot = read_character_roll_snapshot(app_context, mode_key)
        # 누를 때 풀 📌 고정이 덮던 슬롯 - 풀이 사라져도 그 슬롯은 일반 Freeze 가 아니라 누를 때의 풀 값으로 나간다.
        pool_pinned = [_frame_uuid(frame) for frame in
                       _session_pool_pinned_frames(app_context, normalize_character_settings(settings), mode_key)]
        capture = {
            "mode": mode_key,
            "settings": deepcopy(settings),
            "snapshot": deepcopy(snapshot) if snapshot is not None else None,
            "frozen": deepcopy(read_frozen_character_slots(app_context)),
            # Freeze 의 와일드카드 구성요소 - 이 요청의 전개만 이것을 쓴다(`request_character_overrides`).
            "components": deepcopy(dict(_character_wc_override_store(app_context) or {})),
            "pool_pinned": pool_pinned,
        }
        capture["origin"] = _queued_state_fingerprint(capture)
        return capture


# 쌓인 장이 굴려 남긴 스냅숏에 다는 표 - 어느 상태(설정 · Freeze · 구성요소)에서 굴렸나.
_QUEUED_ORIGIN_KEY = "_queued_origin"


def _queued_state_fingerprint(capture: dict) -> str:
    import hashlib

    state = [capture.get("mode"), capture.get("settings"), capture.get("frozen") or {}, capture.get("components") or {}]
    return hashlib.sha1(json.dumps(state, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


@contextmanager
def queued_resolution_lock(app_context):
    """사본을 푸는 동안 세션 풀 · 캐릭터 편집 · 굴림 스냅숏이 바뀌지 않게 잡는다(Codex 리뷰 3차).
    풀을 세우고 · 비우고 · 옵션을 바꾸는 라우트는 모두 캐릭터 `_commit_lock` 이나 `_SESSION_SNAPSHOT_LOCK` 안에서 한다 -
    풀 확인(`queued_resolve_settings`)과 정규화 사이에 풀이 비면 누를 때의 슬롯이 빠졌다. 둘 다 RLock 이고
    순서는 편집 · 풀 라우트와 같다(commit -> snapshot). 잡는 동안은 와일드카드 전개뿐이다(네트워크 없음)."""
    getter = getattr(app_context, "_character_service", None)
    service = getter() if callable(getter) else None
    with getattr(service, "_commit_lock", _SESSION_SNAPSHOT_LOCK), _SESSION_SNAPSHOT_LOCK:
        yield


def queued_resolve_settings(capture: dict, snapshot: dict | None) -> tuple[dict, dict[str, dict[str, str]]]:
    """사본을 풀 때 쓸 (설정, 고정 슬롯). 누른 뒤 세션 풀이 비워지거나 바뀌었으면, 그 풀을 가리키던 슬롯은 정규화가
    버린다 - 누를 때 굴려 둔 값(snapshot)이 그 슬롯을 들고 있으면 그 값으로 나가도록 슬롯을 남기고(Codex 리뷰 2026-11-02),
    그 값을 고정 슬롯(`pinned`)으로도 준다. 재굴림 켬은 새로 굴리는데 풀이 없어 굴릴 줄이 없다 - 누를 때의 값을 쓴다.
    풀이 살아 있으면 손대지 않는다(📌 풀 고정이 그대로 이긴다). 굴린 값이 없으면 남길 글이 없다 - 예전처럼 빠진다."""
    from copy import deepcopy
    from core.wildcard_manager import LIVE_SESSION_WILDCARDS

    settings = capture["settings"]
    ids = [str(value) for value in (snapshot or {}).get("character_ids") or []]
    rolled = set(ids)
    if not rolled:
        return settings, {}

    def gone(frame) -> bool:
        prompt = str(frame.get("prompt") or "")
        return (isinstance(frame, dict) and bool(frame.get("session_wildcard")) and _frame_uuid(frame) in rolled
                and not any(f"__{key}__" in prompt for key in LIVE_SESSION_WILDCARDS))

    if not any(gone(frame) for frame in settings.get("character_frames") or []):
        return settings, {}
    copy = deepcopy(settings)
    kept: set[str] = set()
    for frame in copy.get("character_frames") or []:
        if gone(frame):
            frame["session_wildcard"] = False
            kept.add(_frame_uuid(frame))
    prompts = list(snapshot.get("characters") or [])
    ucs = list(snapshot.get("uc") or [])
    shares = snapshot.get("shares") if isinstance(snapshot.get("shares"), dict) else {}
    pinned = {}
    for index, sid in enumerate(ids):
        if sid in kept and index < len(prompts):
            prompt = str(prompts[index])
            pinned[sid] = {"prompt": prompt, "uc": str(ucs[index]) if index < len(ucs) else "",
                           "share": str(shares.get(sid, prompt))}
    return copy, pinned


def live_snapshot_if_capture_current(app_context, capture: dict, mode: str = "NAI") -> dict | None:
    """사본을 뜬 뒤 설정이 그대로면 **지금** 굴림 스냅숏(앞 장이 그사이 굴려 둔 것)의 사본, 아니면 None.
    ⚠️ 비교와 읽기를 편집과 같은 잠금 안에서 한다 - 사이에 편집 + Refresh 가 끼면 앞 요청이 새 캐릭터를 집는다(Codex 리뷰 2차)."""
    from copy import deepcopy

    getter = getattr(app_context, "_character_service", None)
    if app_context is None or not callable(getter):
        return None
    service = getter()
    with getattr(service, "_commit_lock", _SESSION_SNAPSHOT_LOCK), _SESSION_SNAPSHOT_LOCK:
        if not queued_capture_is_current(app_context, capture):
            return None
        snapshot = read_character_roll_snapshot(app_context, mode)
        # 같은 상태에서 누른 앞 장이 굴려 둔 것만 잇는다. 지금 상태가 같아 보여도 그사이 Freeze -> Refresh -> 해제처럼
        # 다른 상태에서 만든 스냅숏일 수 있다(Codex 리뷰 6차: ABA). Refresh · Random 이 만든 것에는 표가 없다.
        if snapshot is None or snapshot.get(_QUEUED_ORIGIN_KEY) != capture.get("origin"):
            return None
        return deepcopy(snapshot)


def store_roll_if_capture_current(app_context, capture: dict, params: dict, mode: str = "NAI") -> dict | None:
    """사본으로 새로 굴린 값을 미리보기 스냅숏으로 남긴다 - 그 사이 설정이 그대로일 때만.
    ⚠️ 비교와 저장을 **편집과 같은 잠금**(캐릭터 서비스 `_commit_lock` -> `_SESSION_SNAPSHOT_LOCK`) 안에서 한다.
       비교를 따로 해 두면 굴리는 사이 들어온 편집이 스냅숏을 지운 뒤 옛 글의 굴림이 되살아난다(Codex 리뷰 2026-11-02)."""
    if app_context is None or not (isinstance(params, dict) and params.get("characters")):
        return None
    getter = getattr(app_context, "_character_service", None)
    if not callable(getter):
        return None
    service = getter()
    with getattr(service, "_commit_lock", _SESSION_SNAPSHOT_LOCK), _SESSION_SNAPSHOT_LOCK:
        if not queued_capture_is_current(app_context, capture):
            return None
        stored = _store_character_roll_snapshot_locked(app_context, params, mode)
        if stored is not None and capture.get("origin"):
            stored[_QUEUED_ORIGIN_KEY] = capture["origin"]
        return stored


def queued_capture_is_current(app_context, capture: dict) -> bool:
    """사본을 뜬 뒤 캐릭터 설정 · 📌 Freeze(그 구성요소까지)가 그대로인가. 바뀌었으면 사본으로 굴린 값을 미리보기
    스냅숏으로 남기지 않고, 지금 스냅숏도 이어 쓰지 않는다 - 남기면 사용자가 고친 슬롯에 옛 글의 굴림이 붙고, 이어 쓰면
    누른 뒤의 Freeze 가 만든 굴림이 쌓인 장에 들어간다(Codex 리뷰 5차: 재굴림 끔 · Freeze BLUE · Refresh -> BLUE)."""
    getter = getattr(app_context, "_character_service", None)
    if not callable(getter):
        return False
    try:
        live = getter().settings_for(capture.get("mode") or "NAI")
    except Exception:
        return False
    if not isinstance(live, dict) or live != capture.get("settings"):
        return False
    if (read_frozen_character_slots(app_context) or {}) != (capture.get("frozen") or {}):
        return False
    return dict(_character_wc_override_store(app_context) or {}) == (capture.get("components") or {})


def record_session_pool_request_pick(app_context, request: dict) -> None:
    """Count the draw only in its original live pool, under the routes' HIDE lock."""
    with SESSION_POOL_LOCK:
        roster = getattr(app_context, "character_session_roster", None)
        manager = getattr(app_context, "wildcard_manager", None)
        if (not isinstance(roster, dict) or roster.get("pool_id") != request.get("pool_id")
                or request.get("wildcard") not in (getattr(manager, "session_wildcards", None) or {})):
            return
        manager.session_picks.append(str(request["line"]))
        del manager.session_picks[:-500]


def roll_character_slot(
    app_context,
    slot: Any,
    mode: str = "NAI",
    settings: dict | None = None,
    *,
    save_root: Path | str | None = None,
) -> dict:
    """슬롯 **하나만** 다시 굴린다 - 캐릭터 퀵 패널의 [Refresh](사용자 지정 2026-09-24).

    [Refresh Preview] 는 전부를 새로 굴린다. 여기서는 그 슬롯과, 그 슬롯을 **물려받는**
    아래쪽 슬롯(Connect)만 다시 펼치고 나머지는 지난 스냅샷을 그대로 둔다.

    ⚠️ Connect 자식도 함께 굴린다 - 자식의 글에는 부모의 **뽑힌 값**이 들어 있어서,
       부모만 바꾸면 자식은 옛 값을 든 채 남는다.
    ⚠️ 스냅샷이 아직 없으면(한 번도 안 굴렸다) 전체를 한 번 굴린다 - 고정할 지난 결과가 없다.
    ⚠️ 📌(결과창의 캐릭터 고정)이 걸린 슬롯은 그 값이 이긴다 - 여기서도 안 바뀐다.
    """
    slot_key = str(slot or "").strip()
    if save_root is None:
        save_root = _save_root_from_context(app_context)
    snapshot = read_character_roll_snapshot(app_context, mode)
    if not slot_key or snapshot is None:
        return roll_character_params(app_context, mode=mode, settings=settings, save_root=save_root)
    normalized = (
        normalize_character_settings(settings)
        if settings is not None
        else load_character_settings(mode, save_root=save_root)
    )
    frames = active_character_frames(normalized)
    ids = _active_frame_slot_ids(frames)
    targets = {slot_key}
    grown = True
    while grown:          # 링크는 늘 앞을 가리키지만, 순서를 믿지 않고 닫힐 때까지 넓힌다
        grown = False
        for index, frame in enumerate(frames):
            child = ids[index]
            if child not in targets and str(frame.get("connect_to") or "") in targets:
                targets.add(child)
                grown = True
    prior = _snapshot_result(snapshot, ids)
    shares = prior.get("shares") or {}
    pinned = {
        sid: {"prompt": prompt, "uc": uc, "share": shares.get(sid, prompt)}
        for sid, prompt, uc in zip(prior["character_ids"], prior["characters"], prior["uc"])
        if sid not in targets
    }
    params = character_params_from_settings(
        app_context, mode=mode, settings=settings, reuse_current_context=False,
        save_root=save_root, pinned=pinned,
    )
    if params.get("characters"):
        # 굴림 기록도 슬롯 단위로 갈아 끼운다 - 고정한 슬롯은 새 기록이 없으니 옛 것을 남긴다.
        kept = [roll for roll in prior.get("wildcard_rolls") or []
                if str(roll.get("slot") or "") not in targets]
        params["wildcard_rolls"] = kept + list(params.get("wildcard_rolls") or [])
        store_character_roll_snapshot(app_context, params, mode)
    return params


def character_slot_rolls(app_context, mode: str = "NAI") -> dict[str, dict[str, Any]]:
    """슬롯별 **지금 스냅샷**의 결과 - {uuid: {"prompt", "rolls": [{"key", "value"}]}}.
    퀵 패널 [Refresh] 의 툴팁이 "무엇이 뽑혔나" 를 보여 주는 데 쓴다. 굴리지 않는다."""
    snapshot = read_character_roll_snapshot(app_context, mode) if app_context is not None else None
    if snapshot is None:
        return {}
    ids = [str(value) for value in snapshot.get("character_ids") or []]
    out: dict[str, dict[str, Any]] = {}
    for sid, prompt in zip(ids, snapshot.get("characters") or []):
        out[sid] = {"prompt": str(prompt), "rolls": []}
    for roll in snapshot.get("wildcard_rolls") or []:
        if not isinstance(roll, dict):
            continue
        sid = str(roll.get("slot") or "")
        if sid in out:
            out[sid]["rolls"].append({"key": str(roll.get("key") or ""), "value": str(roll.get("value") or "")})
    return out


def read_reroll_on_generate(app_context, mode: str = "NAI") -> bool:
    """Read the "Process wildcards on Generate" flag from the HEADLESS character
    settings (settings cache → disk fallback). Not the desktop module helper.
    """
    if app_context is not None:
        getter = getattr(app_context, "_character_settings_cache", None)
        if callable(getter):
            try:
                cached = getter()
            except Exception:
                cached = None
            if isinstance(cached, dict):
                return rerolls_on_generate(cached, mode)
    try:
        save_root = _save_root_from_context(app_context) if app_context is not None else None
        loaded = load_character_settings(mode, save_root=save_root)
        return rerolls_on_generate(loaded, mode)
    except Exception:
        return False


def _format_processed_preview(characters: list[str], ucs: list[str]) -> str:
    display_text = []
    for i, (prompt, uc) in enumerate(zip(characters, ucs)):
        display_text.append(f"C{i + 1}: {prompt}")
        display_text.append(f"UC{i + 1}: {uc}\n")
    return "\n".join(display_text)


def applied_character_view(app_context, normalized: dict, mode: str = "NAI") -> dict:
    """[적용 상태](모듈 창 머리 · 토큰 칸) - 다음 Generate 에 **실제로 나가는** 캐릭터. 굴리지 않고 계산만 한다.

    우선순위는 character_params_from_settings(= api_service 5-1)와 같다(Codex 09-30: 화면이 규칙을 따로 짜면 어긋난다):
      조건부 override(Random 의 조건부 규칙이 정한 이번 회 캐릭터) > 모듈 꺼짐 · 켠 슬롯 없음(= 없음) >
      재굴림 끔 + 굴려 둔 값(📌 고정 슬롯이 덮는다) > 새로 굴림(Generate 가 슬롯을 펼친다 - 📌 고정 슬롯은 그 값).
    source = override | none | rolled | fresh. pinned = 📌 고정이 덮는 슬롯 uuid -> {prompt, uc}(새로 굴림에서 쓴다 -
    Generate 는 고정한 UC 도 그대로 쓴다, Codex 09-30 2차).
    """
    override = _conditional_character_override(app_context, reuse_current_context=True) if app_context is not None else None
    if override is not None:
        characters = [str(value) for value in override.get("characters") or []]
        ucs = [str(value) for value in override.get("uc") or []]
        return {"source": "override", "characters": characters,
                "uc": [ucs[i] if i < len(ucs) else "" for i in range(len(characters))], "pinned": {}}
    frames = active_character_frames(normalized)
    if not frames:
        return {"source": "none", "characters": [], "uc": [], "pinned": {}}
    slot_ids = _active_frame_slot_ids(frames)
    frozen = read_frozen_character_slots(app_context) if app_context is not None else {}
    pinned = {slot: {"prompt": payload["prompt"], "uc": payload.get("uc", "")}
              for slot, payload in frozen.items() if slot in slot_ids}
    snapshot = None if rerolls_on_generate(normalized, mode) else read_character_roll_snapshot(app_context, mode)
    if snapshot is not None:
        result = _overlay_frozen_character_slots(app_context, _snapshot_result(snapshot, slot_ids), slot_ids)
        return {"source": "rolled", "characters": [str(value) for value in result.get("characters") or []],
                "uc": [str(value) for value in result.get("uc") or []], "pinned": pinned}
    return {"source": "fresh", "characters": [], "uc": [], "pinned": pinned}


def character_state_from_settings(
    settings: dict | None,
    app_context=None,
    mode: str = "NAI",
    *,
    save_root: Path | str | None = None,
) -> dict:
    if save_root is None and app_context is not None:
        save_root = _save_root_from_context(app_context)
    normalized = (
        normalize_character_settings(settings)
        if settings is not None
        else load_character_settings(mode, save_root=save_root)
    )
    from core.comfyui_character_prompt import OPTION_KEYS, WEIGHT_KEYS, inserts_into_prompt, negative_slot

    frames = normalized.get("character_frames", [])
    characters = []
    for idx, frame in enumerate(frames):
        slot_state = normalize_slot_state(frame.get("slot_state"), bool(frame.get("is_enabled")))
        characters.append({
            "id": idx + 1,
            "slot_uuid": str(_frame_uuid(frame) or ""),
            # 셋을 다 보낸다 - 화면이 구분해 그려야 한다.
            #   active  = 활성 무리에 있나 (자리)
            #   muted   = 그 안에서 꺼져 있나 (✘)
            #   enabled = 실제로 나가나 (active and not muted)
            # 끈 슬롯을 비활성 슬롯과 같게 그리면 "제자리에 남는다" 는 사실이
            # 화면에서 사라진다 - 그게 이 기능의 요점이다.
            "active": slot_state == "active",
            "muted": bool(frame.get("is_muted")),
            "enabled": bool(frame.get("is_enabled")),
            "slot_state": slot_state,
            "return_slot_state": str(frame.get("return_slot_state") or ""),
            "custom_name": str(frame.get("custom_name") or ""),
            "prompt": str(frame.get("prompt") or ""),
            "uc": str(frame.get("uc") or ""),
            "position": normalize_position(frame.get("position")),
            # Connect 원본의 uuid(빈 문자열이면 연결 없음). 끊어진 링크는
            # `_prune_character_links` 가 정규화에서 이미 지웠으므로 여기 오는 값은
            # **항상 앞선 슬롯**을 가리킨다.
            "connect_to": str(frame.get("connect_to") or ""),
            "favorite": bool(frame.get("favorite")),
            "group": _default_group(frame, slot_state),
            # 보관함에서 꺼낸 사본인가(화면이 '사본' 표시를 단다).
            "origin_uuid": str(frame.get("origin_uuid") or ""),
            # ⚠️ 화면이 히스토리를 **최근 순**으로 세운다. 이걸 안 보내면 전부 0 이
            #    되어 정렬이 통째로 무효가 된다 - 방금 내린 것이 맨 아래에 남았다
            #    (Codex NIT 8 · 실측).
            "used_at": _as_used_at(frame.get("used_at")),
            # 세션 와일드카드 슬롯(Find 랜덤 와일드카드) - 화면이 랜덤 캐릭터 디버그 줄을 붙인다.
            "session_wildcard": bool(frame.get("session_wildcard")),
            **{weight: frame.get(weight, 1.0) for weight in WEIGHT_KEYS},
        })

    # ComfyUI · WEBUI - 캐릭터를 프롬프트에 끼우는 모드(화면이 가중치 줄 · [붙여쓰기] 를 보인다). 네거티브는 한 슬롯만 맡는다.
    inserts = inserts_into_prompt(mode)
    carrier = negative_slot(frames) if inserts else None

    # SSOT: the preview reads the stored roll snapshot for this mode — it NEVER
    # re-rolls. Opening the panel / any get_module_state / any set_param echo must
    # show the SAME roll that Random/Refresh/Generate produced. If no snapshot
    # exists yet (or the module has no active frames) the preview is empty (the
    # frontend shows the "Use Refresh Preview" placeholder). Gating on active
    # frames keeps the preview consistent with what Generate would actually send.
    processed_characters: list[str] = []
    processed_ucs: list[str] = []
    if app_context is not None and active_character_frames(normalized):
        snapshot = read_character_roll_snapshot(app_context, mode)
        if snapshot is not None:
            processed_characters = [str(value) for value in snapshot.get("characters") or []]
            processed_ucs = [str(value) for value in snapshot.get("uc") or []]

    return {
        "type": "module_state",
        "module_id": "character",
        "activated": bool(normalized.get("is_active")),
        "reroll_on_generate": rerolls_on_generate(normalized, mode),
        "position_mode": str(normalized.get("position_mode") or "auto"),
        # 파생 미러. 옛 프런트/외부 소비자가 아직 이 이름을 읽는다.
        "use_custom_positions": bool(normalized.get("use_custom_positions")),
        "characters": characters,
        "character_count": len(characters),
        "active_count": sum(1 for item in characters if item.get("active")),
        # ⚠️ **실제로 나가는 수**. `active_count` 는 활성 무리의 크기라 꺼 둔
        #    슬롯까지 센다 - 배지가 그걸 쓰면 셋을 다 꺼 페이로드가 비어도
        #    "3 Characters" 라고 말한다(Codex 지적).
        "enabled_count": sum(1 for item in characters if item.get("enabled")),
        "cold_count": sum(1 for item in characters if item.get("slot_state") == "cold"),
        # 화면이 [+ Add] 를 잠그는 잣대. 백엔드가 SSOT 다 - 프런트가 자기 숫자를
        # 들고 있으면 둘이 어긋나 "눌리는데 안 늘어나는" 버튼이 된다.
        "max_slots": MAX_CHARACTER_SLOTS_HINT,
        "max_enabled": max_enabled_characters(mode),
        "prompt_insert": inserts,
        **{key: bool(normalized.get(key)) for key in OPTION_KEYS},
        "negative_slot_uuid": characters[carrier]["slot_uuid"] if carrier is not None else "",
        # 사용자가 만든 그룹(빈 것 포함). 화면의 그룹 탭·필터 칩·"그룹에 전달" 이 읽는다.
        "groups": list(normalized.get("groups") or []),
        # 그룹마다 배경 색조(0-359). 만들 때 무작위로 배정하고 그대로 지킨다.
        "group_colors": dict(normalized.get("group_colors") or {}),
        "processed_characters": processed_characters,
        "processed_ucs": processed_ucs,
        "character_token_count": 0,
        "processed_preview_text": _format_processed_preview(processed_characters, processed_ucs),
        # 다음 Generate 에 실제로 나가는 것(굴리지 않고 계산) - 모듈 창 [적용 상태] · 토큰 칸이 읽는다(2026-09-30).
        "applied": applied_character_view(app_context, normalized, mode),
        # 슬롯별 결과와 뽑힌 와일드카드 - 퀵 패널 [Refresh] 툴팁이 읽는다(사용자 지정 2026-09-24).
        "processed_slots": (character_slot_rolls(app_context, mode)
                            if processed_characters else {}),
    }
