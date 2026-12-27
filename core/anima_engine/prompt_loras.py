"""프롬프트의 LoRA 표기 - `<lora:이름:강도>` (12-27) 와 `lora:이름:강도` (사용자 지정 2026-09-30).

이름 = LoRA 창에서 정한 예약어, 또는 확장자를 뺀 파일 이름(겹치면 `폴더/이름`). 강도를 빼면 1. 와일드카드 · 랜덤
프롬프트가 다 풀린 뒤의 글(엔진에 보내기 직전)에서 찾는다. 두 표기는 같은 길로 간다.

- `<lora:..>` 는 `>` 로 끝이 분명하다 - 글 어디서나(문장 속 · 가중치 묶음 안) 읽고, 이름에 공백 · 쉼표 · 괄호가 있어도 된다.
  닫는 `>` 가 없으면 조용히 글로 보내지 않고 멈춘다.
- `lora:` 는 쉼표 · 줄로 나뉜 한 조각 **전체**다 - 조각이 `lora:` 로 시작할 때만 읽는다. 문장 속(`sign reading lora:wc`) ·
  앞이 글자(`flora:`)는 LoRA 표기가 아니다. 역슬래시는 다음 글자와 한 덩어리다(이스케이프한 괄호는 이름의 글자).
- 괄호 · 가중치 묶음 안의 `lora:` (`(blue sky, lora:wc:1.2)` · `(lora:wc)`)는 끝의 숫자가 LoRA 강도인지 묶음 강도인지 모른다 -
  추측하지 않고 '묶음 밖에 따로' 라는 이유와 함께 멈춘다(Codex 09-30).
- 창의 체인(적용 순서)에 이미 있으면 그 자리에서 강도만 이 값으로(꺼져 있어도 이 생성에서는 켠다), 없으면 체인 뒤에
  프롬프트 순서대로 붙는다. 같은 LoRA 가 프롬프트에 두 번이면 뒤의 것.
- 엔진에 가는 글에서는 토큰(과 이웃 쉼표)을 뺀다. 요청의 원문(`input`)은 그대로 둔다 - 기록 · 다시 쓰기 · 재시도가
  같은 LoRA 를 다시 켠다.
- 읽지 못한 표기 · 없는 예약어 · 범위 밖 강도(-2 ~ 2)는 조용히 넘기지 않고 이유를 들어 생성을 멈춘다.
"""
from __future__ import annotations

import re

from core.comfyui_lora_catalog import split_epoch

KEYWORD_PATTERN = r"[\w.\-]+"
_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_ANGLE_OPEN = re.compile(r"(?i)<\s*lora\s*:")
_ANGLE = re.compile(r"(?i)<\s*lora\s*:\s*(?P<kw>[^<>:\n]*[^<>:\s])\s*(?::\s*(?P<w>" + _NUMBER + r")\s*)?>")
_LORA_FILE = re.compile(r"\.(?:safetensors|ckpt|pt2?|bin|pth)$", re.IGNORECASE)
# 조각 = 쉼표 · 줄바꿈으로 나뉜 글. 역슬래시는 다음 글자와 한 덩어리 - 끝의 외톨이 역슬래시도 조각에 든다(그래야 lora:wc\
# 가 표기 검사에서 걸린다, Codex 09-30)
_PIECE = re.compile(r"(?:\\.?|[^,\n\\])+")
_OPENERS, _CLOSERS = "([{", ")]}"
# 조각 앞의 여는 괄호 · 공백 - 여러 겹 · 사이에 공백이 있어도(`( (lora:..`) 한 번에 벗긴다(Codex 2차 확인 09-30)
_LEAD = re.compile(r"[\s(\[{]*")
# LoRA 표기가 든 조각인가 - 프롬프트 정리(개행 지우기)에서 그 조각을 줄마다 나눈다(split_lora_lines). \ue000 = 정리하는 동안
# `<lora:..>` 를 가려 둔 자리(core/webui_prompt_tokens.py)
_LORA_LINE = re.compile(r"(?im)^[ \t]*lora:|<lora:|\ue000")
_TOKEN = re.compile(r"(?i)lora:(?P<kw>[\w.\-/]+)(?:\s*:\s*(?P<w>" + _NUMBER + r"))?")
STRENGTH_MIN, STRENGTH_MAX = -2.0, 2.0


class PromptLoraError(ValueError):
    def __init__(self, code: str, message: str, token: str):
        self.code, self.message, self.token = code, message, token
        super().__init__(message)


def extract_prompt_loras(text: str, keywords: dict[str, str], names=()) -> tuple[str, list[tuple[str, float, str]]]:
    """keywords = {예약어.casefold(): LoRA 이름} · names = 걸 수 있는 LoRA 파일 이름들.
    -> (표기를 뺀 글, [(LoRA 이름, 강도, 표기 원문)] 프롬프트 순서)."""
    text = str(text or "")
    found, spans = [], []
    for start, raw, token in _tokens(text):
        strength = float(token.group("w")) if token.group("w") is not None else 1.0
        name = resolve_name(token.group("kw"), keywords, names, raw)
        if not STRENGTH_MIN <= strength <= STRENGTH_MAX:
            raise PromptLoraError("PARAM_OUT_OF_RANGE", f"LoRA 강도는 -2 ~ 2 사이로 적어 주세요: {raw}", raw)
        found.append((name, strength, raw))
        spans.append((start, start + len(raw)))
    return _remove_spans(text, spans), found


def token_words(text: str) -> list[str]:
    """프롬프트에 적힌 LoRA 이름들(적힌 그대로). 읽지 못할 표기가 있으면 PromptLoraError."""
    return [token.group("kw") for _start, _raw, token in _tokens(str(text or ""))]


def _tokens(text: str):
    """[(시작 자리, 원문, 맞춘 결과)] 프롬프트 순서."""
    out = []
    masked = text
    for head in _ANGLE_OPEN.finditer(text):
        token = _ANGLE.match(text, head.start())
        if token is None:
            raw = re.match(r"[^>\n]{0,60}>?", text[head.start():]).group(0)
            raise PromptLoraError("LORA_TOKEN_INVALID",
                                  f"LoRA 표기를 읽지 못했습니다: {raw} - <lora:이름:강도> (예: <lora:watercolor:0.8>)", raw)
        out.append((head.start(), token.group(0), token))
        masked = masked[:token.start()] + " " * len(token.group(0)) + masked[token.end():]     # 자리는 그대로
    for start, raw, in_group in _lora_pieces(masked):
        if in_group:
            raise PromptLoraError("LORA_TOKEN_IN_GROUP",
                                  f"LoRA 표기는 괄호 · 가중치 묶음 밖에 따로 적어 주세요: {raw}", raw)
        token = _TOKEN.fullmatch(raw)
        if token is None:
            raise PromptLoraError("LORA_TOKEN_INVALID", f"LoRA 표기를 읽지 못했습니다: {raw} - <lora:이름:강도> 또는 "
                                  "lora:이름:강도 (예: lora:watercolor:0.8)", raw)
        out.append((start, raw, token))
    return sorted(out, key=lambda row: row[0])


def _norm(name: str) -> str:
    # 쉼표 둘레의 빈칸은 가리지 않는다 - 와일드카드 · ref: 정리가 글을 쉼표로 나눠 다시 잇는다(`a,b` -> `a, b` · Codex 12-27)
    return re.sub(r"\s*,\s*", ",", str(name).replace("\\", "/")).casefold()


def _stem_epoch(stem: str) -> tuple[str, int | None]:
    """확장자를 이미 뗀 이름 -> (학습, 에폭). split_epoch 은 확장자를 떼므로 하나 붙여 준다(`style.pt` 의 .pt 를 또 떼지 않게)."""
    return split_epoch(stem + ".safetensors")


def resolve_name(word: str, keywords: dict[str, str], names, raw: str) -> str:
    """적힌 이름 -> LoRA 파일 이름. 예약어 > 파일 이름(폴더까지 맞는 것 > 이름만 맞는 것).

    에폭을 뺀 이름은 그 학습의 마지막 파일이다(에폭 표시가 없는 최종 파일이 있으면 그것). 여럿이 맞으면 고르지 않고 멈춘다."""
    word = word.strip()
    if word.casefold() in keywords:
        return keywords[word.casefold()]
    names = list(names)
    typed = _norm(word)
    exact = [name for name in names if _norm(name) == typed]
    if len(exact) == 1:
        return exact[0]
    stems = {name: _LORA_FILE.sub("", _norm(name)) for name in names}
    for key in dict.fromkeys((typed, _LORA_FILE.sub("", typed))):
        explicit = _stem_epoch(key)[1] is not None
        cards: dict[str, list[str]] = {}
        for name, stem in stems.items():
            cards.setdefault(stem if explicit else _stem_epoch(stem)[0], []).append(name)
        hits = [key] if key in cards else [card for card in cards if card.rsplit("/", 1)[-1] == key]
        if hits:
            break
    if not hits:
        raise PromptLoraError("LORA_KEYWORD_NOT_FOUND", f"LoRA 를 찾지 못했습니다: {raw} - 예약어나 파일 이름(확장자 없이)을 "
                              "확인해 주세요.", raw)
    members = cards[hits[0]]
    if len(hits) == 1 and not explicit:
        epochs = [_stem_epoch(stems[name])[1] for name in members]
        last = None if None in epochs else max(epochs)
        members = [name for name, epoch in zip(members, epochs) if epoch == last]
    if len(hits) > 1 or len(members) > 1:
        shown = ", ".join((hits if len(hits) > 1 else members)[:4])
        raise PromptLoraError("LORA_NAME_AMBIGUOUS", f"같은 이름의 LoRA 가 여럿입니다: {raw} - 폴더까지 적어 주세요({shown}).", raw)
    return members[0]


def _lora_pieces(text: str):
    """(시작 자리, 조각, 묶음 안인가) - 앞뒤 공백을 뺀 조각이(여는 괄호를 벗기면) lora: 로 시작하는 것만."""
    for match in _PIECE.finditer(text):
        piece = match.group(0)
        body = piece.strip()
        lead = _LEAD.match(body).end()
        if body[lead:lead + 5].lower() != "lora:":
            continue
        start = match.start() + len(piece) - len(piece.lstrip())
        yield start, body, lead > 0 or _depth_at(text, start) > 0


def _depth_at(text: str, index: int) -> int:
    """그 자리 앞의 열린 괄호 수(이스케이프한 괄호는 세지 않는다)."""
    depth, at = 0, 0
    while at < index:
        char = text[at]
        if char == "\\":
            at += 2
            continue
        if char in _OPENERS:
            depth += 1
        elif char in _CLOSERS and depth:
            depth -= 1
        at += 1
    return depth


def split_lora_lines(piece: str) -> list[str]:
    """쉼표로 자른 조각 하나 -> 개행을 지우기 전의 조각들. LoRA 표기가 든 줄이 있으면 줄마다 나눈다 - 개행만 지우면 앞뒤
    태그에 붙었다(1girllora:wc:0.8 · 1girl<lora:wc:0.8>smile -> 1girlsmile). 없으면 그대로 하나(다른 조각의 옛 동작은 건드리지 않는다). 프롬프트 정리 두 곳
    (api_service 의 생성 직전 · 입력창 와일드카드 전개)이 같이 쓴다."""
    return piece.split("\n") if _LORA_LINE.search(piece) else [piece]


def _remove_spans(text: str, spans: list[tuple[int, int]]) -> str:
    # 뒤에서부터 - 앞 자리가 밀리지 않게. 뒤의 쉼표를 함께 빼고, 없으면(맨 끝 조각) 앞의 쉼표를.
    for start, end in reversed(spans):
        if text[start] == "<":
            text = _remove_angle(text, start, end)
            continue
        after = re.match(r"\s*,[ \t]*", text[end:])
        if after:
            end += after.end()
        else:
            before = re.search(r",[ \t]*$", text[:start])
            if before:
                start = before.start()
        text = text[:start] + text[end:]
    return text


def _remove_angle(text: str, start: int, end: int) -> str:
    """`<lora:..>` 하나를 뺀다. 이것만 감싼 괄호(`(<lora:a:1>:1.2)`)도 함께, 글 사이에 낀 것이면 빈칸 하나를 남긴다."""
    while True:
        before = re.search(r"(?<!\\)[(\[{]\s*$", text[:start])
        after = re.match(r"\s*(?::\s*" + _NUMBER + r"\s*)?[)\]}]", text[end:])
        if not before or not after:
            break
        start, end = before.start(), end + after.end()
    head, tail = text[:start], text[end:]
    opens = not head.strip() or bool(re.search(r"(?:,|\n|(?<!\\)[(\[{])[ \t]*$", head))        # 앞이 조각의 시작인가
    comma = re.match(r"\s*,[ \t]*", tail)
    if opens and comma:
        return head + tail[comma.end():]
    if re.match(r"\s*(?:$|[)\]}]|:\s*[+-]?[\d.]+\s*[)\]}])", tail):                        # 뒤가 조각의 끝인가
        head = head.rstrip()
        if head.endswith(",") and not head.endswith("\\,"):
            head = head[:-1].rstrip()
        return head + tail.lstrip()
    if comma or opens:
        return head.rstrip(" \t") + tail if comma else head + tail.lstrip(" \t")
    apart = head[-1:].isspace() or tail[:1].isspace() or (head[-1:].isalnum() and tail[:1].isalnum())
    return head.rstrip(" \t") + (" " if apart else "") + tail.lstrip(" \t")


def same_training(chain: list[dict], name: str) -> str:
    """창에서 그 학습의 다른 에폭을 골라 두었으면 그 에폭을 켠다."""
    if any(item["name"] == name for item in chain):
        return name
    key = split_epoch(name)[0]
    return next((item["name"] for item in chain if split_epoch(item["name"])[0] == key), name)


def place_prompt_loras(chain: list[dict], found: list, words: dict[str, str], fixed=()) -> tuple[list[dict], list]:
    """창의 목록과 맞춘다. 에폭을 적지 않았으면 창에서 고른 에폭을, 적었으면(`이름-000004`) 창의 그 학습 자리를 그 에폭으로
    바꿔 쓴다 - 같은 학습을 두 번 걸지 않는다. words = {적힌 이름: 파일} · fixed = 창의 에폭을 따르지 않고 적힌 파일 그대로 거는 이름(파일에 붙은 예약어)."""
    keep = {name for word, name in words.items() if word in fixed}
    named = {name for word, name in words.items() if split_epoch(word)[1] is not None and split_epoch(name)[1] is not None}
    chain, placed, taken = [dict(item) for item in chain], [], set()
    for name, strength, token in found:
        if name not in named and name not in keep:
            name = same_training(chain, name)
        elif not any(item["name"] == name for item in chain):
            key = split_epoch(name)[0]
            seat = next((item for item in chain if split_epoch(item["name"])[0] == key and item["name"] not in taken), None)
            if seat is not None:
                seat["name"] = name
                seat.pop("sha256", None)          # 앞 파일의 것이다
        taken.add(name)
        placed.append((name, strength, token))
    return chain, placed


def words_of(text: str, found: list) -> dict[str, str]:
    """extract_prompt_loras 의 결과 -> {적힌 이름: 파일}."""
    return {word.strip().casefold(): name for word, (name, _strength, _raw) in zip(token_words(text), found)}


def merge_prompt_loras(chain: list[dict], found: list[tuple[str, float, str]]) -> list[dict]:
    merged = [dict(item) for item in chain]
    for name, strength, _token in found:
        hit = next((item for item in merged if item.get("name") == name), None)
        if hit is None:
            merged.append({"name": name, "strength": strength, "enabled": True})
        else:
            hit.update(strength=strength, enabled=True)
    return merged
