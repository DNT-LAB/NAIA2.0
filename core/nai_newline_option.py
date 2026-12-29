"""Settings > 생성 > [줄바꿈시 생성 요청에 \\n 포함] (사용자 지시 2026-12-29 · NAI 전용 · 기본 꺼짐).

공홈은 프롬프트의 줄바꿈을 그대로 보내는데 NAIA 는 지우고 보냈다. 쉼표 뒤의 줄바꿈은 결과에 영향이 없지만,
쉼표 없이 줄바꿈으로만 가른 가중치(`A ::⏎0.9::B`)는 `A ::0.9::B` 로 붙어 같은 시드에서도 그림이 달라진다
(V5 실측 2026-12-29 - 줄바꿈을 공백으로 바꿔도 공홈과 같아지지 않는다).

켜면:
  - 줄바꿈을 그대로 둔다. 쉼표 사이의 빈칸 정리와 빈 토막 버리기는 예전과 같다.
  - `#` 로 시작하는 주석 토막은 지우는 대신 **통째로 줄바꿈 하나**가 된다. 무엇이 주석인가는 예전 규칙 그대로다
    (쉼표로 가른 토막이 `#` 로 시작하면 다음 쉼표까지).

프롬프트를 정리하는 두 곳(생성 직전 `api_service` · 입력창 와일드카드 전개 `headless_generation_service`)이 같이 쓴다.
한쪽만 고치면 와일드카드가 든 프롬프트에서만 줄바꿈이 사라진다.
"""

from __future__ import annotations

from typing import Any, Iterable

from core.wildcard_processor import _angle_ends_tag, _angle_starts_emoticon

OPTION_KEY = "nai_keep_newlines"


def keeps_newlines(params: dict[str, Any], context: Any = None) -> bool:
    """이 요청이 줄바꿈을 살려 보내는가. 요청에 실린 값이 먼저고(다시 생성 = 그때 그대로), 없으면 지금 옵션이다."""
    mode = params.get("api_mode") or getattr(context, "current_api_mode", "") or "NAI"
    if str(mode).strip().upper() != "NAI":
        return False
    value = params.get(OPTION_KEY)
    if value is None:
        options = getattr(context, "remote_options", None)
        value = options.get(OPTION_KEY, False) if isinstance(options, dict) else False
    return value.strip().lower() in ("true", "1", "yes", "on") if isinstance(value, str) else bool(value)


def marked_pieces(raw_pieces: Iterable[str]) -> list[tuple[str, str, str]]:
    """쉼표로 가른 원문 토막들 -> `(앞 줄바꿈, 태그, 뒤 줄바꿈)`. 주석과 빈 토막은 다음 태그의 앞 줄바꿈으로 남는다."""
    out: list[tuple[str, str, str]] = []
    pending = ""
    for raw in raw_pieces:
        core = raw.strip()
        if not core:
            pending += "\n" * raw.count("\n")
            continue
        if core.startswith("#"):
            pending += "\n"
            continue
        at = raw.index(core)
        lead, trail = "\n" * raw.count("\n", 0, at), "\n" * raw.count("\n", at + len(core))
        out.append((pending + lead, core, trail))
        pending = ""
    if pending and out:
        lead, core, trail = out[-1]
        out[-1] = (lead, core, trail + pending)
    return out


def clean_prompt(text: str) -> str:
    """생성 직전 정리(줄바꿈 유지판). 두 번 불러도 같다."""
    return ", ".join(lead + core + trail for lead, core, trail in marked_pieces(_unify(text).split(",")))


def input_pieces(text: str) -> list[tuple[str, str, str]]:
    """와일드카드 전개용 토막. `<...>` 안의 쉼표는 경계가 아니다(`split_tags_smart` 와 같은 규칙).
    블록 안의 줄바꿈도 그대로 둔다 - 후보 앞뒤의 것은 전개기가 떼고, 후보 안의 `A ::⏎0.9::B` 는 살아야 한다."""
    pieces, current, depth = [], [], 0
    text = _unify(text)
    for index, char in enumerate(text):
        if char == "<" and not _angle_ends_tag(text, index):
            depth += 1
        elif char == ">" and not _angle_starts_emoticon(text, index):
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            pieces.append("".join(current))
            current = []
            continue
        current.append(char)
    pieces.append("".join(current))
    return marked_pieces(pieces)


def _unify(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")
