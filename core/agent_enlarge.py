"""A past NovelAI picture twice as large (upscale), or lightly drawn anew (enhance), from the page of core.agent_album_page.

Both start only with the user's press there. The upscaler has two addresses: the old one costs about seven times as much for the same
picture, so it is never used by itself - the page asks again.
"""
from __future__ import annotations

import base64
import io
import json
import math
from pathlib import Path
import re
from typing import Any
import zipfile

from core.agent_album import AlbumError, content, price, recipe

MOST = 2048 * 1536          # pixels of the largest picture that is sent or asked for
MEASURED = 1024 * 1024      # up to here the prices below were measured (2026-08-27)
NEW, OLD = 1, 7             # Anlas for one upscaling at the new and at the old address
STRENGTHS = (.1, .5)
TITLES = {"big": "크게", "fine": "다듬기"}


def fit(size: tuple[int, int], scale: float) -> tuple[int, int]:
    """What enhance asks for: NovelAI takes only sides of 64 pixels; 1.5 times as in the app."""
    return tuple(max(64, (round(side / 64) if scale == 1 else math.ceil(side * scale / 64)) * 64) for side in size)


def _values(source: Any, embedded: dict[str, Any], size: tuple[int, int]) -> dict[str, Any]:
    found = recipe(source, embedded, base=True)
    found["values"].pop("seed", None)
    found["values"].update(width=size[0], height=size[1])
    return found


def possible(source: Any, row: Any, embedded: dict[str, Any]) -> dict[str, Any]:
    """For the page: {"big": ..., "fine": ...}, each with `ok`, `why` and what it makes and costs."""
    size = row.width, row.height
    if row.engine != "NovelAI" or not all(size):
        why = "는 지금 NovelAI 그림만 됩니다."
        return {"big": {"ok": False, "why": "크게 하기" + why}, "fine": {"ok": False, "why": "다듬기" + why}}
    pixels = size[0] * size[1]
    big = ({"ok": False, "why": "이미 큰 그림이라 더 키울 수 없습니다."} if pixels > MOST else
           {"ok": True, "size": [side * 2 for side in size], "anlas": NEW, "old": OLD, "measured": pixels <= MEASURED,
            "why": "" if pixels <= MEASURED else "1메가픽셀보다 큰 그림은 비용을 재 보지 않아 더 들 수 있습니다."})
    try:
        ways = {}
        references = False
        for scale in (1, 1.5):
            wide, high = fit(size, scale)
            if wide * high <= MOST:
                found = _values(source, embedded, (wide, high))
                references = found["references"]
                ways[str(scale)] = {"size": [wide, high], **price(source, found["values"])}
        fine = {"ok": bool(ways), "ways": ways, "why": "이미 큰 그림이라 다듬을 수 없습니다." if not ways else
                "레퍼런스 그림은 파일에 남지 않아 빼고 다듬습니다." if references else ""}
    except AlbumError as exc:
        fine = {"ok": False, "why": str(exc).replace("다시 만들", "다듬을")}
    return {"big": big, "fine": fine}


def wish(given: dict[str, Any]) -> dict[str, Any]:
    kind, scale, strength = given.get("kind"), given.get("scale"), given.get("strength")
    if kind == "big":
        return {"kind": "big", "old": given.get("old") is True}
    if kind != "fine" or isinstance(scale, bool) or scale not in (1, 1.5):
        raise AlbumError("invalid_arguments", "크기를 다시 골라 주세요.")
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not STRENGTHS[0] <= strength <= STRENGTHS[1]:
        raise AlbumError("invalid_arguments", "바꾸는 정도를 다시 골라 주세요.")
    return {"kind": "fine", "scale": scale, "strength": round(float(strength), 2)}


def check(source: Any, row: Any, asked: dict[str, Any]) -> None:
    can = possible(source, row, content(row)["embedded"])[asked["kind"]]
    if not can["ok"] or asked["kind"] == "fine" and str(asked["scale"]) not in can["ways"]:
        raise AlbumError("not_available", can["why"] or "이 크기로는 다듬을 수 없습니다.")


def _opaque(data: bytes) -> Any:
    from PIL import Image
    with Image.open(io.BytesIO(data)) as opened:
        opened.load()
        if opened.mode in {"RGBA", "LA", "PA"} and opened.getchannel("A").getextrema()[0] < 250:   # NovelAI hides text in 254 and 255
            raise AlbumError("not_available", "투명한 부분이 있는 그림은 여기서 키우거나 다듬을 수 없습니다. NAIA 앱에서 해 주세요.")
        return opened.convert("RGB")


def _png(picture: Any) -> bytes:
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def prepare(source: Any, args: Any, given: dict[str, Any]) -> None:
    """generate --like FILE --fix, inside the server. Enhance becomes a request like that of --like; upscaling is done by `upscale`."""
    from PIL import Image
    row, data = given["row"], Path(args.like).read_bytes()
    picture = _opaque(data)
    if picture.size != (row.width, row.height):
        raise AlbumError("not_available", "그림 파일이 바뀌었습니다.")
    embedded = content(row)["embedded"]
    args.mode = "NAI"
    if given["kind"] == "big":
        args.enlarging = {"png": _png(picture), "data": data, "embedded": embedded, "old": given["old"], "size": picture.size, "from": row.path}
        return
    size = fit(picture.size, given["scale"])
    found = _values(source, embedded, size)
    if picture.size != size:
        picture = picture.resize(size, Image.Resampling.LANCZOS)
    values = {**found["values"], "image_bytes": _png(picture), "strength": given["strength"], "noise": 0.0}
    args.model, args.prompt, args.negative = values["model"], found["prompt"], values["negative_prompt"]
    args.like_values = values
    args.refined = {"from": Path(args.like).name, "strength": given["strength"], "scale": given["scale"]}


def _texts(data: bytes, embedded: dict[str, Any]) -> dict[str, str]:
    """What the picture says about itself: the large one is the same picture. Not this CLI's own record, which is written anew."""
    from PIL import Image
    from core.agent_image import KEY
    with Image.open(io.BytesIO(data)) as opened:
        texts = {key: value for key, value in opened.info.items() if isinstance(value, str) and key != KEY and not re.search(r"(?i)exif|xmp", key)}
    for key in ("Title", "Description", "Software", "Source", "Comment"):   # from the hidden text, or of a file that is no PNG
        if key not in texts and (value := embedded.get(key)):
            texts[key] = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return texts


def _model(source: Any, embedded: dict[str, Any]) -> str:
    """Which upscaler: only V5 has any, and it takes pictures of every model."""
    from core.agent_album import _registry
    from core.api_service import APIService
    try:
        name = _registry(source).resolve(recipe(source, embedded, base=True)["values"]["model"]).api_model
    except AlbumError:
        name = ""
    return name if name in APIService.NAI_UPSCALE_MODELS else APIService.NAI_UPSCALE_MODELS[0]


def upscale(context: Any, source: Any, args: Any) -> dict[str, Any]:
    """Make the picture larger and save it. One request, never repeated: it is paid."""
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo
    import requests
    from app.backend.server.result_commands import _upscale_token
    from core.agent_album import _json
    from core.agent_cli import CliError, missing_credential, output_paths
    from core.agent_image import KEY, stamp
    from core.api_service import APIService
    asked = args.enlarging
    if not context.headless_generation_execute_enabled:
        raise CliError("generation_disabled", "Generation execution is disabled by the environment")
    token = _upscale_token(context) or context.secure_token_manager.get_token("nai_token")
    if not token:
        raise CliError("generation_blocked", "NAI credential is not configured.", missing_credential(context, "NAI"))
    url, body = ((APIService.NAI_UPSCALE_LEGACY_URL, {"width": asked["size"][0], "height": asked["size"][1], "scale": 2}) if asked["old"]
                 else (APIService.NAI_UPSCALE_URL, {"model": _model(source, asked["embedded"])}))
    target = output_paths(args)[0]
    target.parent.mkdir(parents=True, exist_ok=True)
    output = target.open("xb")   # the place is taken before anything is paid
    done = False
    try:
        with output:
            with requests.Session() as session:
                answer = session.post(url, json={"image": base64.b64encode(asked["png"]).decode("ascii"), **body}, headers={"Authorization": f"Bearer {token}"}, timeout=120)
            if answer.status_code not in (200, 201):
                try:
                    said = str(answer.json().get("message") or "")[:200]
                except (ValueError, AttributeError):
                    said = ""
                if not asked["old"] and answer.status_code in (400, 404, 405, 410, 422):
                    raise CliError("old_way_only", f"{answer.status_code} {said}".strip())
                raise CliError("upscale_failed", f"{answer.status_code} {said}".strip())
            raw = answer.content
            if zipfile.is_zipfile(io.BytesIO(raw)):
                with zipfile.ZipFile(io.BytesIO(raw)) as pack:
                    raw = pack.read(pack.infolist()[0])
            output.write(raw)        # paid for: kept even if the rest fails
            done = True
            with Image.open(io.BytesIO(raw)) as opened:
                large = opened.convert("RGB")
            info = PngInfo()
            for key, value in _texts(asked["data"], asked["embedded"]).items():
                info.add_text(key, value) if value.isascii() else info.add_itxt(key, value)
            data = io.BytesIO()
            large.save(data, "PNG", pnginfo=info)
            old = asked["embedded"].get(KEY)
            old = old if isinstance(old, dict) else _json(old)
            png = stamp(data.getvalue(), {"schema": 1, "mode": "NAI", **old, "width": large.width, "height": large.height,
                                          "enlarged": {"from": Path(asked["from"]).name, "size": list(asked["size"])}})
            output.seek(0)
            output.truncate()
            output.write(png)
    except BaseException:
        if not done:
            target.unlink(missing_ok=True)
        raise
    return {"output": str(target), "width": large.width, "height": large.height, "executed": True}
