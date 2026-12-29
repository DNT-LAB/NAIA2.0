"""Settings > 생성 > [AI's Choice에서도 캐릭터 좌표 전송] (사용자 지시 2026-12-29 · NAI 전용 · 기본 꺼짐).

공홈은 AI's Choice(`use_coords:false`)에서도 캐릭터 칸의 좌표를 `centers` 에 실어 보낸다. NAIA 는 전원 0.5/0.5 를 보냈다.
V5 는 `use_coords` 가 꺼져 있어도 이 값에 따라 그림이 달라진다(실측 2026-12-29 - 0.5/0.5 와 0.3/0.1 이 다른 그림이고,
좌표와 줄바꿈까지 맞추면 공홈 모양 요청과 픽셀까지 같다).

켜면 POS 가 AUTO 일 때 슬롯이 기억하는 좌표를 `centers` 에만 싣는다. `use_coords` 는 계속 false 다.
좌표를 정한 적 없는 슬롯은 예전처럼 0.5/0.5 다.

⚠️ `character_positions` 로 보내지 않는다 - 그 길은 '사용자가 자리를 정했다' 는 뜻이라 `use_coords` 가 켜지고,
   `_executed_character_positions` 가 남아 인페인트가 이 그림을 CUSTOM 으로 연다.
"""

from __future__ import annotations

from typing import Any

OPTION_KEY = "nai_send_auto_centers"
# 이 그림이 실제로 보낸 centers(기록) -> 이 그림을 다시 만들 때 싣는 값(`restore_executed_character_params`).
EXECUTED_KEY = "_executed_character_centers"
REPLAY_KEY = "_replay_character_centers"
# 메인 캐릭터 칸에서 온 캐릭터만. 얼려 보낸 요청(Sequence · 확장 · 다시 생성)에 지금 칸의 좌표를 붙이지 않는다.
_SLOT_SOURCES = {"Snapshot", "HeadlessSettings", "EventStreamFreeze", "SessionPoolRequest"}


def sends_centers(params: dict[str, Any], context: Any = None) -> bool:
    """이 요청이 좌표를 함께 보내는가. 요청에 실린 값이 먼저고(다시 생성 = 그때 그대로), 없으면 지금 옵션이다."""
    value = params.get(OPTION_KEY)
    if value is None:
        options = getattr(context, "remote_options", None)
        value = options.get(OPTION_KEY, False) if isinstance(options, dict) else False
    return value.strip().lower() in ("true", "1", "yes", "on") if isinstance(value, str) else bool(value)


def request_centers(context: Any, params: dict[str, Any], source: str | None, count: int,
                    character_ids: list, settings: dict | None = None) -> list[dict | None]:
    """AUTO 요청의 `centers`(캐릭터 순서 · 정한 적 없으면 None). 실을 것이 없으면 빈 목록 = 예전 그대로."""
    if not count or not sends_centers(params, context):
        return []
    if source not in _SLOT_SOURCES:
        recorded = params.get(REPLAY_KEY)
        return list(recorded) if isinstance(recorded, list) and len(recorded) == count else []
    try:
        from core import character_settings as store

        if source == "SessionPoolRequest":
            selected = params.get("_session_pool_character")
            settings = selected.get("settings") if isinstance(selected, dict) else None
            if settings is None:        # 임시 캐릭터 - 메인 칸의 것이 아니다
                return []
        if settings is None:
            settings = store.load_character_settings("NAI", save_root=store._save_root_from_context(context))
        mask = store._conditional_slot_mask(context) if source in ("Snapshot", "HeadlessSettings") else None
        return saved_centers(settings, count, character_ids, mask)
    except Exception as exc:
        print(f"Auto centers skipped: {ascii(str(exc))}", flush=True)
        return []


def saved_centers(settings: dict, count: int, character_ids: list,
                  slot_mask: list[bool] | None = None) -> list[dict | None]:
    """AUTO 일 때 나갈 캐릭터들의 저장 좌표. 누구 것인지 알 수 없으면 빈 목록(짐작하지 않는다)."""
    from core.character_settings import (
        _frame_uuid, active_character_frames, normalize_character_settings, normalize_position)

    normalized = normalize_character_settings(settings)
    if normalized.get("position_mode") != "auto":
        return []
    frames = normalized.get("character_frames") or []
    ids = [str(value) for value in character_ids]
    if ids:
        by_id = {_frame_uuid(frame): frame for frame in frames}
        chosen = [by_id.get(sid) for sid in ids]
    elif slot_mask is not None and len(slot_mask) == len(frames):
        chosen = [frame for frame, keep in zip(frames, slot_mask) if keep]      # 조건부 결과엔 id 가 없다
    else:
        chosen = active_character_frames(normalized)
    if len(chosen) != count:
        return []
    centers = [normalize_position(frame.get("position")) if frame else None for frame in chosen]
    return centers if any(centers) else []
