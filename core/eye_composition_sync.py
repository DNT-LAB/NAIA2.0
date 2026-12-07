"""눈 구도 동기화(PE '다듬기' - 설정 키는 예전 그대로 `closed_eyes_sync`).

사용자 지정(2026-12-07): 원본 랜덤 프롬프트에 눈 색 · 눈동자 태그가 없고 안대 · 감은 눈 · 얼굴이 화면 밖 같은
구도일 때, Prefix · Postfix · 와일드카드 · 캐릭터 프롬프트에서 나온 **눈 색 · 눈동자 태그만** 숨긴다.

- 숨김 대상 = 눈 색 · 눈동자 · 홍채(Danbooru 위키 `tag_group:eyes_tags` 2026-10-14 스냅숏에서 뽑음 + 패턴).
  `hair between eyes` · `eye mask` · `one eye closed` 같은 머리 모양 · 소품 · 표정은 눈 태그가 아니다.
- '원본' = PE 후처리에 들어온 순간의 본문(가변 프롬프트 · Auto Hide · remove_* 전).
- 강한 발동 태그(blindfold · closed eyes …)는 '원본에 눈 색 · 눈동자 없음' 만 본다.
  약한 발동 태그(sleeping · from behind …)는 원본에 다른 눈 프롬프트(eye 단어 · 시선 태그)가 있으면 무효다.
  실측(tag_pool_120_139 140만 행, P(원본에 눈 색), 기준선 0.742): from behind 0.635 -> eye 단어만 0.580 ->
  시선 포함 0.244 · facing away 0.250 -> 0.067 · sleeping 0.349 -> 0.214. faceless male(0.549)은 상대의 눈이
  보이는 그림이라 발동 태그가 아니다.
"""
from __future__ import annotations

import re
from typing import Any, Callable

_COLORS = ("aqua black blue brown green grey gray orange purple pink red white yellow amber golden gold silver "
           "violet crimson scarlet lavender hazel teal cyan multicolored gradient rainbow two-tone").split()
_COLOR_EYES = re.compile(r"^(?:(?:light|dark|pale|bright|deep) )?(?:%s) (?:eyes|eye|iris|irises|pupils|pupil)$"
                         % "|".join(re.escape(c) for c in _COLORS))
_PUPILS = re.compile(r"\bpupils?$")
HIDE_EXACT = frozenset({
    "heterochromia", "alternate eye color", "ringed eyes", "mismatched irises", "clock eyes",
})

STRONG_TRIGGERS = frozenset({
    "blind", "blindfold", "closed eyes", "covered eyes", "covering eyes", "eyes covered", "covering own eyes",
    "no eyes", "head out of frame", "eyes out of frame", "hair over eyes", "hat over eyes", "lower body",
})
WEAK_TRIGGERS = frozenset({"sleeping", "faceless female", "from behind", "facing away"})
TRIGGERS = STRONG_TRIGGERS | WEAK_TRIGGERS

_EYE_WORD = re.compile(r"\b(?:eyes?|pupils?|iris(?:es)?)\b")
_GAZE = frozenset({
    "eye contact", "wink", "one eye closed", "half-closed eyes", "sideways glance", "staring", "glaring",
})


def normalize(tag: Any) -> str:
    """가중치 · 괄호를 벗긴 소문자 태그(`1.2::Blue_Eyes::` -> `blue eyes`, `(blue eyes:0.8)` -> `blue eyes`)."""
    text = str(tag or "").strip().lower().replace("_", " ")
    text = re.sub(r"^-?[\d.]+::\s*", "", text)
    text = re.sub(r"\s*::$", "", text)
    text = text.strip("{}[]() ")
    text = re.sub(r":-?[\d.]+$", "", text)
    return re.sub(r"\s+", " ", text).strip("{}[]() ")


def is_hide_tag(tag: Any) -> bool:
    name = normalize(tag)
    return bool(name) and (name in HIDE_EXACT or bool(_COLOR_EYES.match(name)) or bool(_PUPILS.search(name)))


def _is_other_eye_prompt(name: str) -> bool:
    """약한 발동 태그를 무효로 만드는 '다른 눈 프롬프트' - eye 단어가 든 태그 또는 시선 태그."""
    if not name or name in TRIGGERS:
        return False
    return bool(_EYE_WORD.search(name)) or name in _GAZE or name.startswith("looking ")


def decide(original_tags, body_tags) -> dict | None:
    """숨길지. 발동 태그는 지금 본문(필터 뒤)에서 - 사용자가 지운 closed eyes 는 그림에 없다. 눈 태그는 원본에서."""
    names = [normalize(tag) for tag in body_tags or []]
    triggers = sorted({name for name in names if name in TRIGGERS})
    if not triggers:
        return None
    original = [normalize(tag) for tag in original_tags or []]
    if any(is_hide_tag(name) for name in original):
        return None
    if not any(name in STRONG_TRIGGERS for name in triggers):
        if any(_is_other_eye_prompt(name) for name in original):
            return None
    return {"triggers": triggers}


# ---- 괄호 · 가중치 묶음을 깨지 않고 지우기 ----------------------------------------------
# split_tags_smart 는 괄호를 안 따라가서 `(blue eyes, blonde hair:0.8)` · `1.2::blue eyes, long hair::` ·
# `{blue eyes, x}` 가 조각으로 온다. 지운 조각의 여는 표식은 다음 생존 조각에, 닫는 표식은 앞 생존 조각에 옮긴다.
# 지운 조각 사이에서 열리고 닫힌 묶음(`{blue eyes}` · `1.2::red eyes::`)은 통째로 사라진다.
_NUM = r"-?(?:\d+(?:\.\d*)?|\.\d+)"   # 1 · 1.2 · .8 (Codex 리뷰 12-07 - `.8` 을 못 읽어 남은 묶음 가중치가 바뀌었다)
_LEAD = re.compile(r"^\s*(\(|\{|\[|" + _NUM + r"::)")
_TRAIL = re.compile(r"(:" + _NUM + r"\)|\)|\}|\]|::)\s*$")


def _split_marks(piece: str) -> tuple[list, str, list]:
    lead, trail, rest = [], [], piece
    while (m := _LEAD.match(rest)):
        lead.append(m.group(1))
        rest = rest[m.end():]
    while rest.strip() and (m := _TRAIL.search(rest)):
        trail.insert(0, m.group(1))
        rest = rest[:m.start()]
    return lead, rest.strip(), trail


def strip_tags(tags, should_hide: Callable[[str], bool] = is_hide_tag) -> tuple[list, list]:
    """`should_hide` 에 걸리는 조각만 뺀다. 토큰(콤마로 이은 와일드카드 줄 포함)은 토큰 단위로 다시 잇는다."""
    out: list[list[str]] = []          # 토큰마다 살아남은 조각
    removed: list[str] = []
    pending: list[str] = []           # 지운 조각에서 넘어온 여는 표식
    last = None                       # (토큰 번호, 조각 번호) - 마지막 생존 조각
    for index, token in enumerate(tags or []):
        text = str(token)
        pieces = text.split(",")
        if not any(should_hide(_split_marks(p)[1]) for p in pieces if p.strip()):
            out.append([text])        # 지울 것이 없으면 원문 그대로(공백 · 모양 보존)
            if pending:
                out[-1][0] = "".join(pending) + out[-1][0].lstrip()
                pending = []
            last = (index, 0)
            continue
        out.append([])
        for piece in pieces:
            if not piece.strip():
                continue
            lead, core, trail = _split_marks(piece)
            if core and should_hide(core):
                removed.append(piece.strip())
                pending.extend(lead)
                for mark in trail:     # 지운 조각 사이에서 열린 것은 함께 닫혀 사라진다
                    if pending:
                        pending.pop()
                    elif last is not None:
                        slot = out[last[0]]
                        slot[last[1]] = slot[last[1]].rstrip() + mark
                    else:
                        out[-1].append(mark)   # 앞에 붙일 곳이 없으면 홀로 둔다(괄호 수 보존)
                continue
            out[-1].append("".join(pending) + piece.strip())
            pending = []
            last = (index, len(out[-1]) - 1)
    if pending:
        if last is not None:
            slot = out[last[0]]
            slot[last[1]] = slot[last[1]] + "".join(pending)
        else:
            out.append(["".join(pending)])
    kept = [", ".join(parts) for parts in out if parts]
    return kept, removed


def strip_caption(text: str) -> tuple[str, list]:
    """캐릭터 프롬프트 한 칸(콤마로 이은 글)에서 숨김 대상을 뺀다."""
    from core.wildcard_processor import split_tags_smart

    if not isinstance(text, str) or not text.strip():
        return text, []
    kept, removed = strip_tags(split_tags_smart(text))
    return (", ".join(kept) if removed else text), removed


def request_decision(app_context, params: dict) -> dict | None:
    """이 생성 요청이 따를 결정. [생성] 가중치 재배정이 상자를 바꾼 뒤의 [생성] 은 '직접' 런을 받지만, 재배정이
    그 Random 의 단락을 찾았으면(가중치만 다르다) 그 Random 의 결정을 따른다(Codex 리뷰 12-07)."""
    return run_decision(app_context, params.get("_reroll_source_run") or params.get("prompt_run_id"))


def run_decision(app_context, prompt_run_id) -> dict | None:
    """[생성] 때 정해지는 캐릭터(스냅샷 · 세션 풀 · 임시 캐릭터 · `ref:`)용 - 그 프롬프트 런의 Random 이 내린 결정.
    직접 쓴 메인으로 만든 런에는 결정이 없다(원본 랜덤 프롬프트가 없다)."""
    run_id = str(prompt_run_id or "")
    if not run_id:
        return None
    registry = getattr(app_context, "pipeline_run_registry", None)
    try:
        run = registry.get_prompt_run(run_id) if registry is not None else None
    except Exception:
        return None
    decision = (getattr(run, "metadata", None) or {}).get("closed_eyes_sync")
    return decision if isinstance(decision, dict) and decision.get("active") else None
