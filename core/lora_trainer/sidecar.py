"""저장한 그림 옆의 학습용 캡션(같은 이름의 .txt). LoRA 학습 창의 [자동 태깅 활성화] 가 켜져 있으면 저장할 때 함께 쓴다.

TXT 에는 랜덤 프롬프트에서 온 태그만 적는다. 공통 프롬프트와 핀은 학습 창에서 보낼 때 붙는다.
사용자의 파일일 수도 있으므로 이미 있는 TXT 는 덮어쓰지 않는다.
"""
from __future__ import annotations

import os
from pathlib import Path

from core.lora_trainer import contract

IMAGES = (".png", ".webp", ".jpg", ".jpeg")
SETTING = "lora_captions"                              # context.auto_save_state 의 칸


def enabled(context) -> bool:
    return (getattr(context, "auto_save_state", None) or {}).get(SETTING) is True


def find(image) -> Path | None:
    """이 그림의 캡션 파일. 여러 줄이거나(메모) 이름이 같은 다른 그림이 있으면(누구 것인지 모른다) 없는 것으로 본다."""
    image = Path(image)
    if image.suffix.lower() not in IMAGES:
        return None
    place = image.with_suffix(".txt")
    try:
        if place.is_symlink() or not place.is_file() or place.stat().st_size > contract.MAX_TEXT:
            return None
        if any(image.with_suffix(suffix).exists() for suffix in IMAGES if suffix != image.suffix.lower()):
            return None
        text = place.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return place if text and "\n" not in text else None


def owned(image, item=None) -> Path | None:
    """그림을 따라 옮기거나 버려도 되는 캡션 파일. 그림의 프롬프트와 겹치는 태그가 하나도 없으면 사용자의 다른 글로 보고 두고 간다."""
    place = find(image)
    if place is None:
        return None
    known = set()
    for source in (lambda: contract.from_item(item), lambda: _from_file(image)):
        try:
            made = source()
        except (contract.CaptionError, OSError):
            continue
        known.update(made["caption"].split(", "), made["removed"])
    known.discard("")
    return place if known & {" ".join(tag.split()).casefold() for tag in _text(place).split(",")} else None


def free(image) -> bool:
    """이 이름을 다른 그림이나 TXT 가 쓰고 있지 않은가. 캡션을 함께 쓸 때는 이름이 서로 겹치면 안 된다."""
    return not any(Path(image).with_suffix(suffix).exists() for suffix in (*IMAGES, ".txt"))


def _text(place) -> str:
    return place.read_text(encoding="utf-8-sig").strip()


def _from_file(image) -> dict:
    with open(image, "rb") as stream:
        return contract.from_image(stream.read(contract.MAX_IMAGE))


def write(image, caption: str) -> Path | None:
    place = Path(image).with_suffix(".txt")
    try:
        stream = place.open("x", encoding="utf-8", newline="\n")
    except FileExistsError:
        return None
    with stream:
        stream.write(caption)
    return place


def saved(context, item, image) -> None:
    """그림을 새로 저장했다."""
    if enabled(context):
        try:
            try:
                made = contract.from_item(item)
            except contract.CaptionError:              # 불러온 그림은 기록이 파일 안에만 있다
                made = _from_file(image)
        except contract.CaptionError:                  # 프롬프트가 없는 그림(업스케일 도구 등)
            return
        if made["caption"]:
            write(image, made["caption"])


def copied(context, item, source, image) -> None:
    """저장된 그림을 다른 곳에 복사했다. 사람이 고친 캡션이면 그것을 쓴다."""
    if enabled(context):
        mine = owned(source, item)
        write(image, _text(mine)) if mine else saved(context, item, image)


def moved(mine, image) -> bool:
    """그림을 옮겼다. mine = 옮기기 전에 찾아 둔 캡션 파일. 옮긴 곳에 TXT 가 이미 있으면 둘 다 그대로 둔다."""
    if mine is None or not write(image, _text(mine)):
        return False
    os.unlink(mine)
    return True


def read(image) -> dict | None:
    """캡션 파일이 있는 그림의 캡션. 최종 프롬프트에만 있는 태그는 removed 로 알려 준다."""
    mine = find(image)
    if mine is None:
        return None
    text = " ".join(_text(mine).split())
    kept = [tag.strip() for tag in text.split(",") if tag.strip()]
    try:
        whole = _from_file(image)
        rest = whole["caption"].split(", ") + whole["removed"]
    except contract.CaptionError:
        rest = []
    known = {tag.casefold() for tag in kept}
    return {"ok": True, "caption": text, "count": len(kept), "removed": [tag for tag in rest if tag and tag.casefold() not in known], "basis": "saved"}
