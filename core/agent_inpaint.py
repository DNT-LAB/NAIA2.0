"""Changing a part of a past NovelAI picture: from the place that the user painted on the page to the request, and back into the picture.

A small place is drawn larger ("focus", as NovelAI's Focused Inpainting): only its surroundings are sent, at about one megapixel, and the
result is put back into the picture, whose other parts stay as they were to the pixel. Starts only with the user's press on the page
(core.agent_album_page); the picture is never shown to the agent.
"""
from __future__ import annotations

import io
from pathlib import Path
import re
from typing import Any, NamedTuple

from core.agent_album import AlbumError, content, recipe

CELL = 8                 # a mask has one point for 8 x 8 pixels
PIXELS = 1024 * 1024     # what Opus makes without Anlas
MOST = 4                 # pictures of one press
LEAST = 8                # painted points that NovelAI's mask needs (utils.inpaint_mask)
GAIN = 1.15              # focus is only used when the place really gets larger
_SIZES = [(wide, high) for wide in range(512, 2049, 64) for high in range(512, 2049, 64) if .85 * PIXELS <= wide * high <= PIXELS and .5 <= wide / high <= 2]

# What somebody says, as core.agent_places.arrange writes it: `text:` goes to the end of its prompt, other models have it in quotes.
_SAID = re.compile(r"(?is)(?:,?\s*(?:speech|thought) bubble)?(?:,?\s*(?:korean|japanese|chinese))?,?\s*(?:handwritten )?\btext:.*$"
                   r"|(?:,?\s*(?:speech|thought) bubble)?,?\s*[\"“][^\"“”]*[\"”]")


class Frame(NamedTuple):
    box: tuple[int, int, int, int]   # the part of the picture that is sent
    size: tuple[int, int]            # the size it is sent in
    focus: bool


def mask_of(given: Any, size: tuple[int, int]) -> Any:
    """The painted points as an image (L, one point per cell). AlbumError in Korean, for the page."""
    from PIL import Image
    wide, high = -(-size[0] // CELL), -(-size[1] // CELL)
    if not isinstance(given, str) or len(given) != wide * high or set(given) - {"0", "1"}:
        raise AlbumError("invalid_arguments", "칠한 자리를 읽지 못했습니다. 다시 칠해 주세요.")
    if "1" not in given:
        raise AlbumError("nothing_painted", "먼저 고칠 곳을 칠해 주세요.")
    return Image.frombytes("L", (wide, high), bytes(255 if point == "1" else 0 for point in given))


def _nearest(ratio: float) -> tuple[int, int]:
    return min(_SIZES, key=lambda size: (abs(size[0] / size[1] / ratio - 1), -size[0] * size[1]))


def frame(size: tuple[int, int], mask: Any, focus: bool) -> Frame:
    from core.resolution_utils import MAX_NAI_SOURCE_PIXELS
    wide, high = size
    whole = Frame((0, 0, wide, high), size if wide % 64 == high % 64 == 0 and wide * high <= MAX_NAI_SOURCE_PIXELS else _nearest(wide / high), False)
    if not focus:
        return whole
    left, top, right, bottom = (at * CELL for at in mask.getbbox())
    right, bottom = min(right, wide), min(bottom, high)
    around = max(64, round(max(right - left, bottom - top) * .5))   # what NovelAI has to see to fit in
    want = min(wide, right - left + 2 * around), min(high, bottom - top + 2 * around)
    ratio = min(2., max(.5, want[0] / want[1]))
    across, down = max(want[0], want[1] * ratio), max(want[1], want[0] / ratio)
    sent = _nearest(across / down)
    # The box gets the proportions of what is sent, as far as the picture reaches.
    across, down = max(across, down * sent[0] / sent[1]), max(down, across * sent[1] / sent[0])
    across, down = min(wide, round(across)), min(high, round(down))
    x = min(max(0, (left + right - across) // 2), wide - across)
    y = min(max(0, (top + bottom - down) // 2), high - down)
    if sent[0] * sent[1] < GAIN * GAIN * across * down and wide * high <= PIXELS:
        return whole
    return Frame((x, y, x + across, y + down), sent, True)


def small_mask(mask: Any, size: tuple[int, int], shot: Frame) -> bytes:
    """The mask of what is sent: one point for 8 x 8 of ITS pixels."""
    from PIL import Image
    points = shot.size[0] // CELL, shot.size[1] // CELL
    full = mask.resize((mask.width * CELL, mask.height * CELL), Image.Resampling.NEAREST).crop(shot.box)
    out = full.resize(points, Image.Resampling.BOX).point(lambda value: 255 if value >= 96 else 0)
    if sum(1 for value in out.getdata() if value) < LEAST:
        raise AlbumError("nothing_painted", "칠한 곳이 너무 작습니다. 조금 더 넓게 칠해 주세요.")
    data = io.BytesIO()
    out.save(data, "PNG")
    return data.getvalue()


def _people(rows: list[dict[str, Any]], size: tuple[int, int], shot: Frame, policy: str) -> list[dict[str, Any]]:
    """The characters of the picture; in a cut-out only those who can be in it, at their places there."""
    if policy == "none":
        return []
    left, top, right, bottom = shot.box
    out = []
    for row in rows:
        entry = {"prompt": silent(row["prompt"]), "uc": row["uc"]}
        if not silent(entry["prompt"].removeprefix("object").strip(" ,").removeprefix("speech bubble")):
            continue   # it was nothing but the words
        if where := row.get("position"):
            x = (where["x"] * size[0] - left) / (right - left)
            y = (where["y"] * size[1] - top) / (bottom - top)
            if len(rows) > 1 and not (-.35 <= x <= 1.35 and -.5 <= y <= 1.5):
                continue
            entry["position"] = {"x": round(min(.95, max(.05, x)), 3), "y": round(min(.95, max(.05, y)), 3)}
        out.append(entry)
    if policy == "grid5" and all("position" in row for row in out):
        from core.agent_places import _cells
        for row, cell in zip(out, _cells([row["position"] for row in out])):
            row["position"] = cell
    return out


def _base(source: Any, embedded: dict[str, Any]) -> dict[str, Any]:
    found = recipe(source, embedded, base=True)
    from core.agent_album import _registry
    if not _registry(source).resolve(found["values"]["model"]).inpainting_api_model:
        raise AlbumError("not_available", "이 모델은 그림의 일부만 고칠 수 없습니다.")
    return found


def possible(source: Any, row: Any, embedded: dict[str, Any]) -> dict[str, Any]:
    """For the page: whether this picture can be changed, and the prompt it starts from."""
    if row.engine != "NovelAI":
        return {"ok": False, "why": "일부 고치기는 지금 NovelAI 그림만 됩니다."}
    try:
        found = _base(source, embedded)
    except AlbumError as exc:
        return {"ok": False, "why": str(exc).replace("다시 만들", "고칠") if "다시" in str(exc) else str(exc)}
    return {"ok": True, "prompt": found["prompt"], "why": "레퍼런스 그림은 파일에 남지 않아 빼고 고칩니다. 캐릭터 태그와 주변 그림으로 모습을 맞춥니다." if found["references"] else ""}


def silent(prompt: str) -> str:
    """Without what is said in the picture: its bubble is there already, and NovelAI wrote the words a second time into the painted place."""
    return _SAID.sub("", prompt).strip(" ,") if _SAID.search(prompt) else prompt


def joined(change: str, prompt: str) -> str:
    """What is new comes first; new words to write (`text:`) come last, because all behind them would be written too."""
    parts = [" ".join(change.split()).strip(" ,"), prompt.strip()]
    return ", ".join(part for part in (reversed(parts) if re.search(r"(?i)\btext:", change) else parts) if part)


def wish(given: dict[str, Any]) -> dict[str, Any]:
    """The page's words, checked. AlbumError in Korean."""
    change, prompt, strength, count = given.get("change"), given.get("prompt"), given.get("strength"), given.get("count")
    if not isinstance(change, str) or len(change) > 2000 or prompt is not None and (not isinstance(prompt, str) or len(prompt) > 20000):
        raise AlbumError("invalid_arguments", "바꿀 내용이 너무 깁니다.")
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not .1 <= strength <= 1:
        raise AlbumError("invalid_arguments", "바꾸는 정도를 다시 골라 주세요.")
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MOST:
        raise AlbumError("invalid_arguments", f"한 번에 {MOST}장까지 만들 수 있습니다.")
    return {"change": change, "prompt": prompt, "strength": round(float(strength), 2), "count": count, "focus": given.get("focus") is not False, "mask": given.get("mask")}


def request(source: Any, row: Any, given: dict[str, Any]) -> dict[str, Any]:
    """{prompt, values, shot, mask, size, before}: everything of one press except the picture's bytes."""
    from core.nai_model_contract import inpaint_position_policy
    found = _base(source, content(row)["embedded"])
    size = row.width, row.height
    mask = mask_of(given["mask"], size)
    shot = frame(size, mask, given["focus"])
    before = found["prompt"] if given["prompt"] is None else given["prompt"]
    values = {key: value for key, value in found["values"].items() if key not in {"seed", "characters", "uc", "character_positions"}}
    people = [{"prompt": prompt, "uc": uc, "position": where} for prompt, uc, where in zip(
        *(found["values"].get(key) or [] for key in ("characters", "uc", "character_positions")))]
    everybody = people
    from core.agent_album import _registry
    family = _registry(source).resolve(values["model"])
    people = _people(people, size, shot, inpaint_position_policy(values["model"], {values["model"]: family}))
    values.update(width=shot.size[0], height=shot.size[1], type="inpaint", strength=given["strength"], noise=0.0, mask_bytes=small_mask(mask, size, shot),
                  _inpaint_session_characters=True, **({"sketchbook_character_prompts": people} if people else {}))
    # What the user typed into the page's own prompt field is sent as it is.
    return {"prompt": joined(given["change"], silent(before) if before == found["prompt"] else before), "values": values, "shot": shot, "mask": mask, "size": size, "before": before,
            "characters": everybody}


def cost(source: Any, asked: dict[str, Any]) -> dict[str, Any]:
    from core.agent_album import price
    return {**price(source, asked["values"]), "focus": asked["shot"].focus, "size": list(asked["shot"].size)}


def prepare(source: Any, args: Any, given: dict[str, Any]) -> None:
    """generate --like FILE --fix, inside the server: the request goes into `args` like that of --like."""
    from PIL import Image
    from core.agent_album import Album
    path = Path(args.like)
    row = given["row"]
    asked = request(source, row, given)
    data = path.read_bytes()
    with Image.open(io.BytesIO(data)) as opened:
        picture = opened.convert("RGB")
    if picture.size != asked["size"]:
        raise AlbumError("not_available", "그림 파일이 바뀌었습니다.")
    part = picture.crop(asked["shot"].box)
    if part.size != asked["shot"].size:
        part = part.resize(asked["shot"].size, Image.Resampling.LANCZOS)
    out = io.BytesIO()
    part.save(out, "PNG")
    values = {**asked["values"], "image_bytes": out.getvalue()}
    args.mode, args.model, args.prompt, args.negative = "NAI", values["model"], asked["prompt"], values["negative_prompt"]
    args.like_values = values
    args.fixing = {"record": {"change": given["change"], "strength": given["strength"], "before": asked["before"], "from": path.name,
                              "characters": asked["characters"]},
                   "finish": lambda png: put_back(png, picture, asked["mask"], asked["shot"])}


def put_back(png: bytes, picture: Any, mask: Any, shot: Frame) -> bytes:
    """The new part in the old picture. NovelAI's own text stays in the file; what was not painted (and a soft edge) is the old picture."""
    from PIL import Image, ImageFilter
    from PIL.PngImagePlugin import PngInfo
    with Image.open(io.BytesIO(png)) as opened:
        texts = {key: value for key, value in opened.info.items() if isinstance(value, str) and not re.search(r"(?i)exif|xmp", key)}
        new = opened.convert("RGB")
    left, top, right, bottom = shot.box
    if new.size != (right - left, bottom - top):
        new = new.resize((right - left, bottom - top), Image.Resampling.LANCZOS)
    alpha = mask.resize((mask.width * CELL, mask.height * CELL), Image.Resampling.NEAREST).crop(shot.box)
    alpha = alpha.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(4))
    out = picture.copy()
    out.paste(new, (left, top), alpha)
    info = PngInfo()
    for key, value in texts.items():
        info.add_text(key, value) if value.isascii() else info.add_itxt(key, value)
    data = io.BytesIO()
    out.save(data, "PNG", pnginfo=info)
    return data.getvalue()
