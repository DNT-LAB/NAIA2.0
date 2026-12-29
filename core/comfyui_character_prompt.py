"""ComfyUI(ANIMA 포함) · WEBUI - 캐릭터 슬롯을 메인 프롬프트에 끼운다(사용자 지정 2026-12-29).

NAI 는 캐릭터 프롬프트를 따로 보내지만 로컬 모델은 글 하나만 받는다. 그래서 [생성] 때만 끼운다 - 입력창의 글은 그대로다.

  1명           작가 태그 뒤에 (이름:가중치) · 프리픽스가 끝난 자리에 (main character: 성별, 나머지 태그:가중치)
  1명 + 붙여쓰기   작가 태그 뒤에 (main character: 성별, 이름, 나머지 태그:가중치)
  2명 이상        작가 태그 뒤에 (first character: 성별, 이름, 나머지:가중치), (second character: …) … - 최대 6명

- 성별 = female / male / other(사용자 지정 2026-12-29). "main character: 이름" 을 한 이름으로 읽는 모델이 있어 사이를 띄운다.
  슬롯에 적은 girl / boy / other 가 먼저(그 태그를 대신한다), 없으면 캐릭터 색인, 색인에 없으면 female.
- 자리: 마지막 작가 태그 뒤 -> 없으면 마지막 인원수 태그(1girl) 뒤 -> 없으면 프리픽스 끝. 직접 쓴 글처럼 프리픽스 끝을 모르면
  (main character: …) 는 이름 바로 뒤, 작가 · 인원수도 없으면 맨 앞.
- ⚠️ 가중치는 1.0 이어도 적는다. 둘 다 숫자 없는 괄호를 x1.1 로 읽는다.
- ⚠️ 안쪽 괄호의 숫자를 ComfyUI 는 바깥 숫자 **대신** 쓰고(comfy/sd1_clip.py token_weights) WEBUI 는 바깥 숫자와 **곱한다**
  (modules/prompt_parser.py parse_prompt_attention). 그래서 ComfyUI 에만 안쪽 숫자에 슬롯 가중치를 곱해 적는다 - WEBUI 에도 하면 두 번 먹는다.
- 옵션 둘(사용자 지정 2026-12-29): PLAIN_KEY 는 괄호 · 숫자를, UNLABELED_KEY 는 `main character:` 류의 머리말과 성별을 뺀다.
- 네거티브는 한 명 것만(사용자 지정) - 결국 전체 네거티브 뒤에 붙는 글이라 캐릭터별로 나눌 수 없다. 켜진 맨 앞 캐릭터가 맡는다.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from core.anima_artist_tags import _key, _split

MODES = ("COMFYUI", "WEBUI")                                    # 캐릭터를 프롬프트 글에 끼우는 모드
NESTED_MODES = ("WEBUI",)                                       # 겹친 괄호의 가중치를 엔진이 곱하는 모드
MAX_CHARACTERS = 6
ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth")
WEIGHT_RANGE = (0.0, 2.0)
WEIGHT_KEYS = ("name_weight", "rest_weight", "char_weight")     # 슬롯에 저장하는 세 값(기본 1.0)
JOIN_KEY = "join_character"                                     # 설정의 [붙여쓰기]
PLAIN_KEY = "plain_character"                                   # 괄호/가중치 미사용 - 태그만 넣는다
UNLABELED_KEY = "unlabeled_character"                           # 자동 female/male 미사용 - `main character:` 머리말도 함께 뺀다
SIGNATURE_KEY = "signature_character"                           # 주요 특징만 넣기 - 사전에서 **새로 담는 줄**에만(끼우기는 안 본다)
OPTION_KEYS = (JOIN_KEY, PLAIN_KEY, UNLABELED_KEY, SIGNATURE_KEY)   # 켜고 끄기 넷(기본 꺼짐 · 모드별 저장)

# 결과에 남기는 기록 - 끼우기 전 글 · 보낸 글 · 끼운 캐릭터. 다시 생성할 때 두 번 끼우지 않으려고 쓴다.
RECORD_KEY = "_inserted_characters"
# 이 그림 그대로 다시([그대로 다시] · 랜덤 풀 그림) - 이미 끼운 글을 그대로 보낸다.
KEEP_KEY = "_keep_inserted_characters"

_PREFIX_END = "naiaprefixendmark"
_PERSON = re.compile(r"^(?:\d+\+?(?:girl|boy|other)s?|multiple (?:girls|boys|others))$")
_HEAD = re.compile(r"^1?(?:girl|boy|other)$")
GENDER_WORDS = {"girl": "female", "boy": "male", "other": "other", "female": "female", "male": "male"}
_GROUP_WEIGHT = re.compile(r":\s*([-+]?(?:\d+(?:\.\d+)?|\.\d+))\s*(?<!\\)\)")


def inserts_into_prompt(mode: Any) -> bool:
    return str(mode or "").upper() in MODES


def clean_weight(value: Any, default: float = 1.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:        # NaN
        return default
    return round(min(WEIGHT_RANGE[1], max(WEIGHT_RANGE[0], number)), 2)


def _number(value: float) -> str:
    text = f"{value:.2f}".rstrip("0")
    return text + "0" if text.endswith(".") else text


# ── 글 다루기 ────────────────────────────────────────────────────────────────────────────────────────────

def _paren_pairs(text: str) -> tuple[list[tuple[int, int]], list[int]]:
    """이스케이프하지 않은 괄호 - (짝이 맞는 구간들, 짝 없는 자리들). `:)` 같은 이모티콘은 짝 없는 자리다."""
    stack: list[int] = []
    pairs: list[tuple[int, int]] = []
    alone: list[int] = []
    for index, char in enumerate(text):
        if char not in "()" or (index and text[index - 1] == "\\"):
            continue
        if char == "(":
            stack.append(index)
        elif stack:
            pairs.append((stack.pop(), index))
        else:
            alone.append(index)
    return pairs, alone + stack


def _pieces(text: str) -> list[str]:
    """괄호 밖의 쉼표 · 줄바꿈에서 나눈 조각."""
    pairs, _alone = _paren_pairs(text)
    out, start = [], 0
    for index, char in enumerate(text):
        if char in ",\n" and not any(left < index < right for left, right in pairs):
            out.append(text[start:index])
            start = index + 1
    out.append(text[start:])
    return [" ".join(piece.split()) for piece in out if piece.strip()]


def _escape(text: str, spots: Iterable[int]) -> str:
    spots = set(spots)
    return "".join("\\" + char if index in spots else char for index, char in enumerate(text))


def _scaled(text: str, factor: float) -> str:
    if factor == 1.0:
        return text
    return _GROUP_WEIGHT.sub(lambda match: f":{_number(float(match[1]) * factor)})", text)


def _boxed(text: str, weight: float, nested: bool = False) -> str:
    """(글:가중치). nested = 겹친 괄호를 엔진이 곱한다(WEBUI). 짝 없는 괄호는 이스케이프한다 - 두면 바깥 괄호가 어긋나 뒤의 글까지 이 가중치를 받는다."""
    text = _escape(text, _paren_pairs(text)[1])
    pairs, _alone = _paren_pairs(text)
    scaled = text if nested else _scaled(text, weight)
    if (0, len(text) - 1) in pairs and _GROUP_WEIGHT.search(text, text.rfind(":")) and not (nested and weight != 1.0):
        return scaled                       # 이미 (이름:0.75) 하나다 - 껍질을 또 씌우지 않는다
    return f"({scaled}:{_number(weight)})"


def _is_character(piece: str, names) -> bool:
    for key in (_key(piece), _key(_split(piece)[1])):
        if key in names and not key.endswith("(cosplay)"):
            return True
    return False


def split_name(prompt: str, names=frozenset()) -> tuple[str, list[str]]:
    """슬롯 글 -> (이름, 나머지). 이름 = 태그 사전의 캐릭터, 없으면 첫 태그(girl · 1boy 같은 머리말은 이름이 아니다)."""
    pieces = _pieces(prompt)
    spots = [index for index, piece in enumerate(pieces) if not _HEAD.match(piece.lower()) and not _PERSON.match(piece.lower())]
    if not spots:
        return "", pieces
    at = next((index for index in spots if _is_character(pieces[index], names)), spots[0])
    name = pieces[at]
    if _key(name) in names:                 # 괄호까지 이름이다 - usami taiga (fu-ta) -> usami taiga \(fu-ta\)
        pairs, alone = _paren_pairs(name)
        name = _escape(name, [spot for pair in pairs for spot in pair] + alone)
    return name, pieces[:at] + pieces[at + 1:]


def split_gender(name: str, rest: list[str], genders=None) -> tuple[str, list[str], bool]:
    """(성별, 성별 태그를 뺀 나머지, 슬롯에 적혀 있었나)."""
    for index, piece in enumerate(rest):
        word = GENDER_WORDS.get(piece.lower().removeprefix("1"))
        if word:
            return word, rest[:index] + rest[index + 1:], True
    genders = genders or {}
    return next((genders[key] for key in (_key(name), _key(_split(name)[1])) if key in genders), "female"), rest, False


def character_blocks(characters: list[dict[str, Any]], *, joined: bool = False, names=frozenset(), genders=None,
                     plain: bool = False, unlabeled: bool = False, nested: bool = False) -> tuple[list[str], str]:
    """(작가 태그 뒤에 넣을 덩어리들, 프리픽스 끝에 넣을 덩어리). plain = 괄호 · 숫자 없이, unlabeled = 머리말 · 성별 없이."""
    def boxed(text: str, weight: Any) -> str:
        return text if plain else _boxed(text, clean_weight(weight), nested)

    def labeled(label: str, name: str, rest: list[str]) -> str:
        if unlabeled:                       # 슬롯에 적은 girl · boy 도 적은 그대로 둔다
            return ", ".join(filter(None, [name, *rest]))
        return f"{label} character: " + ", ".join(filter(None, [gender, name, *rest]))

    rows = [row for row in characters if _pieces(str(row.get("prompt") or ""))][:MAX_CHARACTERS]
    if not rows:
        return [], ""
    if len(rows) == 1 and not joined:
        name, rest = split_name(str(rows[0]["prompt"]), names)
        after_artist = [boxed(name, rows[0].get("name_weight"))] if name else []
        if not rest:
            return after_artist, ""
        if not unlabeled:
            gender, rest, _written = split_gender(name, rest, genders)
        return after_artist, boxed(labeled("main", "", rest), rows[0].get("rest_weight"))
    labels = ("main",) if len(rows) == 1 else ORDINALS
    blocks = []
    for label, row in zip(labels, rows):
        name, rest = split_name(str(row["prompt"]), names)
        if not unlabeled:
            gender, rest, _written = split_gender(name, rest, genders)
        blocks.append(boxed(labeled(label, name, rest), row.get("char_weight")))
    return blocks, ""


# ── 넣을 자리 ────────────────────────────────────────────────────────────────────────────────────────────

def _spots(text: str) -> list[tuple[str, int, int]]:
    """(태그, 조각의 시작, 넣을 수 있는 끝). 끝은 그 조각을 감싼 괄호 **밖**이다. 주석은 뺀다."""
    pairs, _alone = _paren_pairs(text)
    out, start = [], 0
    for piece in text.split(","):
        if not piece.lstrip().startswith("#"):
            at = start
            for line in piece.split("\n"):
                if line.strip() and not line.lstrip().startswith("#"):
                    end = at + len(line.rstrip())
                    around = [right + 1 for left, right in pairs if left < end <= right]
                    if around:
                        end = max(around)
                        while end < len(text) and text[end] not in ",\n":
                            end += 1
                    out.append((_split(line)[1], at, end))
                at += len(line) + 1
        start += len(piece) + 1
    return out


def _is_artist(tag: str, artists) -> bool:
    if tag.lower().startswith("artist:"):
        return True
    key = _key(tag.lstrip("@"))
    # '@_@'(눈 태그)는 작가가 아니다 - 글자가 있어야 한다
    return key in artists or (tag.startswith("@") and any(char.isalnum() for char in key))


def _anchor(text: str, boundary: int | None, artists) -> int:
    spots = _spots(text)
    inside = [spot for spot in spots if boundary is None or spot[1] < boundary]
    for rows, wanted in ((inside, lambda tag: _is_artist(tag, artists)), (spots, lambda tag: _is_artist(tag, artists)),
                         (inside, lambda tag: bool(_PERSON.match(_key(tag))))):
        found = [end for tag, _start, end in rows if wanted(tag)]
        if found:
            return found[-1]
    return len(text[:boundary].rstrip(" ,\n")) if boundary is not None else 0


def _put(text: str, at: int, block: str) -> str:
    before, after = text[:at].rstrip(), text[at:]
    if not before:
        return f"{block}, {after.lstrip(' ,')}" if after.strip(" ,\n") else block
    joint = "" if not after.strip() or after.lstrip().startswith(",") else ","
    return f"{before}{'' if before.endswith(',') else ','} {block}{joint}{after}"


def _present(block: str, text: str) -> bool:
    """덩어리가 이미 있나 - 태그 경계까지 본다(괄호를 안 쓰면 `cat` 이 `cathedral` 에 걸린다)."""
    return re.search(r"(?:^|[,\n])\s*" + re.escape(block) + r"\s*(?:$|[,\n])", text) is not None


def insert_characters(text: str, characters: list[dict[str, Any]], *, joined: bool = False, boundary: int | None = None,
                      artists=frozenset(), names=frozenset(), genders=None,
                      plain: bool = False, unlabeled: bool = False, nested: bool = False) -> str:
    """끼운 프롬프트. boundary = 프리픽스가 끝나는 자리(모르면 None). 글자까지 같은 덩어리가 이미 있으면 또 넣지 않는다
    (그림에서 불러온 프롬프트로 다시 만들 때)."""
    text = str(text or "")
    blocks, tail = character_blocks(characters, joined=joined, names=names, genders=genders, plain=plain,
                                    unlabeled=unlabeled, nested=nested)
    blocks = [block for block in blocks if not _present(block, text)]
    tail = "" if tail and _present(tail, text) else tail
    if not blocks and not tail:
        return text
    at = _anchor(text, boundary, artists)
    if boundary is None:
        return _put(text, at, ", ".join(filter(None, [*blocks, tail])))
    end = len(text[:boundary].rstrip(" ,\n"))
    if tail and blocks and at == end:
        return _put(text, at, ", ".join([*blocks, tail]))
    # 뒤에 있는 자리부터 - 앞에 먼저 넣으면 뒤 자리가 밀린다
    for spot, block in sorted(((at, ", ".join(blocks)), (end, tail)), reverse=True):
        if block:
            text = _put(text, spot, block)
    return text


# ── 요청에 끼우기 ────────────────────────────────────────────────────────────────────────────────────────

def mark_prefix_end(params: dict[str, Any]) -> tuple[str, str] | None:
    """와일드카드 전개는 `#랜덤프롬프트` 표식을 지운다 - 전개 **앞에서** 프리픽스 끝에 표를 넣어 두고 `take_prefix_end` 가 뺀다."""
    from core.prompt_category_annotation import find_main_block_start

    text = params.get("input")
    if not isinstance(text, str) or (at := find_main_block_start(text)) < 0:
        return None
    head = text[:at]
    joint = "" if not head.strip() or head.rstrip().endswith(",") else ", "
    marked = f"{head}{joint}{_PREFIX_END}, {text[at:]}"
    params["input"] = marked
    return text, marked


def take_prefix_end(params: dict[str, Any], mark: tuple[str, str] | None) -> int | None:
    """표를 빼고 프리픽스가 끝나는 자리를 돌려준다. 전개가 아무것도 안 바꿨으면 글도 원래대로다."""
    from core.prompt_category_annotation import find_main_block_start

    if mark is None:
        return None
    original, marked = mark
    text = str(params.get("input") or "")
    if text == marked:
        params["input"] = original
        return find_main_block_start(original)
    at = text.find(_PREFIX_END)
    if at < 0:
        return None
    head, tail = text[:at], text[at + len(_PREFIX_END):].lstrip(" ,")
    if not tail:
        head = head.rstrip(" ,")
    params["input"] = head + tail
    return len(head)


@lru_cache(maxsize=1)
def _dictionary_characters() -> frozenset:
    """태그 사전을 아직 안 읽었을 때 - 같은 원천(저장소 루트의 캐릭터 사전)을 직접 읽는다."""
    import importlib

    from core.kr_tag_loader import DICT_SOURCES, _normalize_tag_text

    names: set[str] = set()
    for module_name, variable, _source, category in DICT_SOURCES:
        if category != "character":
            continue
        try:
            names.update(_normalize_tag_text(str(name)).lower() for name in getattr(importlib.import_module(module_name), variable))
        except Exception:          # 사전이 없는 판 - 첫 태그를 이름으로 본다
            continue
    return frozenset(names)


def character_names(context=None) -> frozenset:
    """캐릭터로 분류된 태그 이름(사전 열쇠 모양). `anima_artist_tags.artist_names` 와 같은 방식."""
    raw = getattr(context, "kr_tags_raw", None) if context is not None else None
    if not isinstance(raw, dict) or not raw:
        return _dictionary_characters()
    cached = getattr(context, "_comfyui_character_names", None)
    if cached and cached[0] is raw:
        return cached[1]
    names = frozenset(key for key, info in raw.items() if isinstance(info, dict) and info.get("_cat") == "character")
    try:
        context._comfyui_character_names = (raw, names)
    except Exception:          # 속성을 못 다는 대상 - 매번 모은다
        pass
    return names


@lru_cache(maxsize=1)
def character_genders() -> dict[str, str]:
    """캐릭터 이름(사전 열쇠 모양) -> male / other. 나머지는 모두 female 이라 담지 않는다. Find 의 여 · 남 · 외와 같은 색인."""
    try:
        works = json.loads((Path(__file__).resolve().parents[1] / "data" / "character_analysis.json").read_text(encoding="utf-8"))
        return {_key(str(name)): GENDER_WORDS[info["gender"]] for people in works.values() for name, info in people.items()
                if info.get("gender") in ("boy", "other")}
    except (OSError, ValueError, AttributeError):          # 색인이 없는 판 - 모두 female
        return {}


def negative_slot(frames: list[dict[str, Any]]) -> int | None:
    """네거티브를 맡는 슬롯의 번호 - 켜진 것 중 맨 앞(글이 있는 것 먼저). 화면과 생성이 같은 규칙을 쓴다."""
    from core.character_settings import character_text_is_blank

    enabled = [index for index, frame in enumerate(frames) if isinstance(frame, dict) and frame.get("is_enabled")]
    return next((index for index in enabled if not character_text_is_blank(frames[index].get("prompt"))),
                enabled[0] if enabled else None)


def rewind(params: dict[str, Any]) -> None:
    """그림의 생성 정보로 다시 보내는 요청 - 보낸 글 그대로면 끼우기 전 글로 되돌린다(지금 캐릭터를 다시 끼운다)."""
    record = params.pop(RECORD_KEY, None)
    if not isinstance(record, dict):
        return
    for key in ("input", "negative_prompt"):
        sent, base = record.get(f"sent_{key}"), record.get(key)
        if isinstance(base, str) and isinstance(sent, str) and params.get(key) == sent:
            params[key] = base


def insert_into_request(context, params: dict[str, Any], resolved: dict[str, Any] | None, boundary: int | None) -> None:
    """풀린 캐릭터(characters · uc · character_ids · settings)를 요청의 글에 끼우고 실행 기록을 남긴다."""
    from core.anima_artist_tags import artist_names
    from core.character_settings import (_save_root_from_context, load_character_settings, normalize_character_settings,
                                         strip_character_comment_tags)
    from core.ref_prompt_resolver import split_ref_tokens

    if not resolved or not resolved.get("characters"):
        return
    characters, ucs, _positions, ids = strip_character_comment_tags(
        list(resolved["characters"]), list(resolved.get("uc") or []), [], list(resolved.get("character_ids") or []))
    # `ref:` 는 로컬 모드에서 쓰지 않는다. 괄호 안에 남기면 뒤의 걷기가 닫는 괄호까지 가져간다.
    characters = [str(split_ref_tokens(str(text or ""))[0]) for text in characters]
    mode = str(params.get("api_mode") or MODES[0]).upper()
    settings = resolved.get("settings")
    settings = (normalize_character_settings(settings) if isinstance(settings, dict)
                else load_character_settings(mode, save_root=_save_root_from_context(context)))
    frames = {str(frame.get("uuid") or ""): frame for frame in settings.get("character_frames") or []}
    rows, kept_ids, kept_ucs = [], [], []
    for index, text in enumerate(characters):
        if not _pieces(text) or len(rows) >= MAX_CHARACTERS:
            continue
        slot = str(ids[index]) if index < len(ids) else ""
        frame = frames.get(slot) or {}
        rows.append({"prompt": text, **{key: frame.get(key, 1.0) for key in WEIGHT_KEYS}})
        kept_ids.append(slot or str(index + 1))
        kept_ucs.append(str(ucs[index] or "").strip(" ,") if index < len(ucs) and not rows[:-1] else "")
    if not rows:
        return
    # 눈 구도 동기화(사용자 지정 12-07) - NAI 는 api_service 가 같은 판정으로 슬롯에서 숨긴다
    from core.eye_composition_sync import request_decision, strip_caption
    if request_decision(context, params):
        for row in rows:
            row["prompt"] = strip_caption(row["prompt"])[0]
    base, negative = str(params.get("input") or ""), str(params.get("negative_prompt") or "")
    params["input"] = insert_characters(base, rows, joined=bool(settings.get(JOIN_KEY)), boundary=boundary,
                                        artists=artist_names(context), names=character_names(context),
                                        genders=character_genders(),
                                        plain=bool(settings.get(PLAIN_KEY)), unlabeled=bool(settings.get(UNLABELED_KEY)),
                                        nested=mode in NESTED_MODES)
    if kept_ucs[0] and kept_ucs[0] not in negative:
        params["negative_prompt"] = ", ".join(filter(None, [negative.rstrip(" ,"), kept_ucs[0]]))
    params["_executed_characters"] = [row["prompt"] for row in rows]
    params["_executed_character_ids"] = kept_ids
    params["_executed_characters_uc"] = kept_ucs
    params[RECORD_KEY] = {"input": base, "negative_prompt": negative, "characters": [row["prompt"] for row in rows],
                          "uc": kept_ucs, "character_ids": kept_ids}


def finish_record(params: dict[str, Any]) -> None:
    """보낸 뒤 - 주석 정리 · '@작가' 까지 끝난 글을 적어 둔다(`rewind` 가 이것과 견준다)."""
    record = params.get(RECORD_KEY)
    if isinstance(record, dict):
        params[RECORD_KEY] = {**record, "sent_input": params.get("input"), "sent_negative_prompt": params.get("negative_prompt")}


def keep_record(params: dict[str, Any]) -> bool:
    """[그대로 다시] - 이미 끼운 글을 그대로 보낸다. 실행 기록만 다시 채운다."""
    if not params.pop(KEEP_KEY, None):
        return False
    record = params.get(RECORD_KEY)
    if isinstance(record, dict):
        params["_executed_characters"] = list(record.get("characters") or [])
        params["_executed_characters_uc"] = list(record.get("uc") or [])
        params["_executed_character_ids"] = list(record.get("character_ids") or [])
    return True
