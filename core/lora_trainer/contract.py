"""Positive prompts to Danbooru general-tag captions. No image, model or settings writes."""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import struct
import unicodedata
from zipfile import ZIP_DEFLATED, ZipFile

from core.output_index.head_reader import read_head_stream
from core.output_index.tags import _tokens, _unweight, normalize_tag
from core.prompt_category_annotation import PARAGRAPH_BREAK, find_main_block_start
from utils.image_info import parse_metadata_texts

# baton4ik/danbooru-tag-metadata-snapshot, 2026-04-08 (MIT).
# names with category == 0, is_deprecated == 0, post_count > 0. See docs/recovery_20261212/lora.md.
GENERAL_TAGS = Path(__file__).with_name("general_tags.txt")
GENERAL_SHA256 = "80853e91d30f9e643567ae2039abfe3b9b9ad56800aa9f9dcdedbd1d785b985e"
MAX_IMAGE = 32 * 1024 * 1024
MAX_TEXT = 65536
MAX_METADATA = 4 * 1024 * 1024
MAX_FILES = 500
MAX_ARCHIVE_REQUEST = 4 * 1024 * 1024


class CaptionError(ValueError):
    """The message contains only fixed, user-facing text."""


class VocabularyError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def vocabulary() -> frozenset[str]:
    try:
        data = GENERAL_TAGS.read_bytes().replace(b"\r\n", b"\n")
    except OSError as exc:
        raise VocabularyError from exc
    if sha256(data).hexdigest() != GENERAL_SHA256:
        raise VocabularyError
    return frozenset(data.decode("utf-8").splitlines())


# A negative NAI weight suppresses the entire group, including comma-separated members.
_NUMBER = r"[+-]?(?:\d{1,12}(?:\.\d{0,12})?|\.\d{1,12})"
_WEIGHT = re.compile(
    rf"(?P<open>(?<![\w.]){_NUMBER}\s*::)|(?P<close>::)|(?P<paren>\()|(?P<end>(?::\s*{_NUMBER})?\))"
)
_STOP = re.compile(r"(?im)(?:^|[,\n])\s*(?:negative(?: prompt)?|uc|steps)\s*:")
_SKIP = frozenset({"old", "quality", "negative"})


def _positive_groups(text: str) -> str:
    # Parse before comma splitting so (blue hair, smile:-1) cannot leak its first tag.
    opened = {"nai": [], "sd": []}
    hidden = bytearray(len(text))
    for match in _WEIGHT.finditer(text):
        if len(opened["nai"]) + len(opened["sd"]) > 64:
            raise CaptionError("가중치 묶음이 너무 깊습니다.")
        start, end = match.span()
        if start and text[start - 1] == "\\":
            continue
        kind = match.lastgroup
        if kind == "open":
            weight = float(match[0][:-2])
            opened["nai"].append((start, weight))
            hidden[start:end] = b"\1" * (end - start)
        elif kind == "close" and opened["nai"]:
            first, weight = opened["nai"].pop()
            first = first if weight <= 0 else start
            hidden[first:end] = b"\1" * (end - first)
        elif kind == "paren":
            opened["sd"].append(start)
        elif kind == "end" and opened["sd"]:
            first = opened["sd"].pop()
            if match[0].startswith(":") and float(match[0][1:-1]) <= 0:
                hidden[first:end] = b"\1" * (end - first)
    for first, weight in opened["nai"]:
        if weight <= 0:
            hidden[first:] = b"\1" * (len(text) - first)
            break
    return "".join(" " if hidden[i] else c for i, c in enumerate(text))


def caption(*prompts: str) -> dict:
    if sum(map(len, prompts)) > MAX_TEXT:
        raise CaptionError("긍정 프롬프트가 너무 깁니다. 65,536자까지 읽을 수 있습니다.")
    if not any(p.strip() for p in prompts):
        raise CaptionError("긍정 프롬프트를 찾지 못했습니다. 원본 생성물이나 텍스트를 넣어 주세요.")
    tags, rest = _scan(prompts)
    if not tags:
        raise CaptionError("학습에 쓸 general 태그가 없습니다.")
    return {"ok": True, "caption": ", ".join(tags.values()), "count": len(tags), "removed": list(rest), "basis": "final"}


def _scan(prompts) -> tuple[dict, dict]:
    """(general 태그, 그 밖의 말). 음수 가중치 · 주석 · 와일드카드는 어느 쪽에도 없다."""
    known = vocabulary()
    tags, rest = {}, {}
    for prompt in prompts:
        positive = _STOP.split(prompt, maxsplit=1)[0]
        lines = [line for line in positive.splitlines() if not line.lstrip().startswith("#")]
        for raw in _tokens(_positive_groups(",".join(lines))):
            if "__" in raw or "\0" in raw or len(raw) > 512:
                continue
            raw = raw.strip().lower().replace(r"\(", "(").replace(r"\)", ")")
            # Try the exact tag first. A suffix such as :3 can itself be a face.
            key = "_".join(raw.split())
            if key not in known:
                key = "_".join(_unweight(raw).split())
            if key in known and key not in _SKIP:
                tags[key] = normalize_tag(key)
            else:
                name = normalize_tag(_unweight(raw))
                if name and len(name) <= 200 and re.search(r"[^\W\d_]", name):
                    rest[name] = True
    return tags, rest


# 겉모습 · 배경을 가리키는 끝말. 이것으로 끝나는데 사전에 없으면(silver hair = 사전에는 grey hair) 그림을 설명하는 말이 조용히 빠진 것이다
_LOOKS = frozenset("hair eyes skin dress skirt shirt jacket coat sweater pants shorts uniform hat shoes boots gloves background sky".split())


def missed(removed) -> list[str]:
    """제거된 말 가운데 그림을 설명하는 것 같은 말 - 사람에게 되살릴지 묻는다. 작가 표기는 아니다."""
    return [tag for tag in removed if " " in tag and ":" not in tag and tag.rsplit(" ", 1)[1] in _LOOKS]


def _text(*values) -> str:
    return next((v for v in values if isinstance(v, str) and v.strip()), "")


def _mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def random_block(raw) -> str | None:
    """입력창 원문에서 랜덤 프롬프트 단락. 표식(#랜덤프롬프트 · 카테고리 주석)이 없으면 None."""
    if not isinstance(raw, str) or len(raw) > MAX_TEXT:
        return None
    raw = raw.replace("\r\n", "\n")
    start = find_main_block_start(raw)
    if start < 0:
        return None
    end = raw.find(PARAGRAPH_BREAK, start)
    # 프리픽스에서 연 음수 묶음이 여기까지 이어질 수 있다 - 전체에서 가린 뒤 자른다(글자 수는 그대로)
    shown = "".join(old if old == "\n" else new for old, new in zip(raw, _positive_groups(raw)))
    return shown[start:len(raw) if end < 0 else end]


def from_item(item) -> dict:
    """생성 기록의 캡션."""
    return from_metadata({"generation_params": _mapping(getattr(item, "generation_params", None)), "prompt_context": getattr(item, "prompt_context", None)})


def _random_only(params: dict, whole: dict) -> dict:
    """프리셋이 앞뒤에 붙인 태그는 빼고(removed) 랜덤 프롬프트에서 온 것만 남긴다(사용자 지정 2026-12-23)."""
    block = random_block(params.get("_raw_input"))
    if block is None:                                  # 직접 적은 프롬프트
        return whole
    from core.prompt_processor import ALL_PERSON_TAGS  # 파이프라인이 1girl 같은 인물 태그를 프리픽스 앞으로 옮긴다

    everything = whole["caption"].split(", ")
    # 원문에 있어도 실제로 쓴 프롬프트에 없는 태그는 그림에 쓰이지 않은 것이다. 쉼표를 빠뜨려 옆 태그와 붙은 것은 쓰인 것이다
    used = ", ".join(everything + whole["removed"])
    names = [tag for tag in _scan([block])[0].values() if tag in used]
    if not names and "__" in block:                    # 와일드카드만 쓴 생성 - 무엇이 나왔는지는 최종 프롬프트에만 있다
        return whole
    slots = _executed_characters(params)
    people = _scan(slots)[0].values() if slots else ()
    kept = list(dict.fromkeys([tag for tag in everything if tag in ALL_PERSON_TAGS] + names + list(people)))
    known = set(kept)                                  # 비어 있을 수 있다 - 프리셋 태그로 채우지 않고 '캡션 없음' 으로 둔다
    return {"ok": True, "caption": ", ".join(kept), "count": len(kept),
            "removed": [tag for tag in everything + whole["removed"] if tag not in known], "basis": "random"}


def _executed_characters(params: dict) -> list[str]:
    slots = params.get("_executed_characters")
    return [slot for slot in slots if isinstance(slot, str)] if isinstance(slots, list) else []


def from_metadata(meta: dict) -> dict:
    """Use the recorded positive fields only. A replay's original character list may be stale."""
    params = _mapping(meta.get("generation_params"))
    ctx = _mapping(meta.get("prompt_context"))
    v4 = _mapping(_mapping(meta.get("v4_prompt")).get("caption"))
    prompt = _text(ctx.get("final_prompt"), meta.get("prompt"), v4.get("base_caption"),
                   ctx.get("main_prompt"), params.get("input"), meta.get("Description"), meta.get("ImageDescription"))
    fields = [prompt]
    for slots in (params.get("_executed_characters"), v4.get("char_captions"), meta.get("characters"),
                  ctx.get("character_prompts"), params.get("character_prompts"), params.get("characters")):
        if not isinstance(slots, list):
            continue
        for slot in slots:
            obj = _mapping(slot)
            if obj.get("active") is not False:
                fields.append(_text(slot, obj.get("char_caption"), obj.get("prompt")))
        break
    return _random_only(params, caption(*fields))


def from_image(data: bytes) -> dict:
    try:
        head = read_head_stream(BytesIO(data), png_text_budget=MAX_METADATA)
        if sum(map(len, head.texts.values())) + len(head.exif_user_comment or "") > MAX_METADATA:
            raise CaptionError("그림 메타데이터가 너무 큽니다.")
        meta = parse_metadata_texts(head.texts, head.exif_user_comment, (head.width, head.height)) or {}
        # The shared parser retains the raw Comfy graph when no positive encoder can be found.
        # Its JSON must never be treated as a prompt.
        raw = meta.get("prompt")
        if (isinstance(raw, str) and raw.lstrip().startswith("{") and "prompt_api" in meta
                and raw == head.texts.get("prompt")):
            meta.pop("prompt")
    except CaptionError:
        raise
    except (ValueError, TypeError, AttributeError, IndexError, KeyError, OverflowError, RecursionError, struct.error) as exc:
        raise CaptionError("이미지 메타데이터를 읽지 못했습니다. PNG, WebP, JPEG 원본을 확인해 주세요.") from exc
    return from_metadata(meta)


_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]|^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)', re.I)


def _stem(name: str) -> str:
    if (not isinstance(name, str) or not name or name.startswith(".") or _BAD_NAME.search(name)
            or len(name.encode("utf-8", "replace")) > 240 or re.search(r"[\ud800-\udfff]", name)):
        raise CaptionError("캡션 파일 이름을 확인해 주세요. 폴더와 특수 문자는 사용할 수 없습니다.")
    stem = name.rsplit(".", 1)[0]
    if stem != stem.strip(" ."):
        raise CaptionError("캡션 파일 이름의 앞뒤 공백이나 점을 지워 주세요.")
    return stem


def archive(items: list) -> bytes:
    """Re-validate all rows. A ZIP can only contain flat UTF-8 captions or our duplicate folders."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_FILES:
        raise CaptionError("한 번에 캡션을 1~500개까지 묶을 수 있습니다.")
    out = BytesIO()
    seen = {}
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as bundle:
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("caption"), str):
                raise CaptionError("캡션 형식을 확인해 주세요.")
            stem = _stem(item.get("name"))
            key = unicodedata.normalize("NFC", stem).casefold()
            seen[key] = seen.get(key, 0) + 1
            folder = f"duplicate-{seen[key]}/" if seen[key] > 1 else ""
            if item.get("edited") is True:                 # 사람이 고친 캡션은 그대로 둔다
                clean = " ".join(item["caption"].split())
                if not clean or len(clean) > MAX_TEXT:
                    raise CaptionError("캡션이 비었거나 너무 깁니다.")
                bundle.writestr(f"{folder}{stem}.txt", clean.encode("utf-8"))
                continue
            clean = caption(item["caption"])["caption"]
            if clean != item["caption"]:
                raise CaptionError("정제 결과가 바뀌었습니다. 그림을 다시 선택해 주세요.")
            bundle.writestr(f"{folder}{stem}.txt", clean.encode("utf-8"))
    return out.getvalue()
