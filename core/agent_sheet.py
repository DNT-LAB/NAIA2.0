"""One picture file of numbered thumbnails, which any agent can show in its chat.

There is no common way to put pictures into a chat: some apps have a tool that presents a file, some draw a Markdown image,
and pictures inside a tool's answer often reach only the model. A file on disk is what all of them can use, so the CLI
makes one and the agent decides whether the user should see it.
"""
from __future__ import annotations

from contextlib import suppress
import hashlib
import io
import os
from pathlib import Path
from typing import Any, Callable

FOLDER = "agent_pictures"
MOST = 12        # thumbnails on one sheet
KEEP = 200       # files; a chat shows them from here, so older ones go late
_ACROSS, _WIDE, _HIGH, _TEXT, _GAP = 4, 220, 250, 52, 10
_BACK, _CARD, _NAME, _DIM, _MARK, _ON_MARK = "#16181c", "#1f2227", "#e6e8eb", "#9aa1ab", "#5b9dff", "#0b1a33"


def _fonts() -> tuple[Any, Any]:
    from PIL import ImageFont
    folder = Path(__file__).resolve().parents[1] / "app" / "web" / "remote" / "fonts"   # the app's own; it has Korean letters
    return ImageFont.truetype(str(folder / "Pretendard-Bold.otf"), 16), ImageFont.truetype(str(folder / "Pretendard-Regular.otf"), 14)


def _fitting(draw: Any, text: str, font: Any, width: int) -> str:
    if draw.textlength(text, font=font) <= width:
        return text
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def draw(rows: list[dict[str, Any]], large: bool = False) -> bytes:
    """rows: {picture: bytes | None, number, name, line}. large: whole pictures, to compare how they are drawn."""
    from PIL import Image, ImageDraw, ImageOps
    bold, plain = _fonts()
    across = min((2 if len(rows) == 4 else 3) if large else _ACROSS, len(rows))
    down = -(-len(rows) // across)
    wide, high = (400, 560) if large else (384, 384) if len(rows) == 1 else (_WIDE, _HIGH)   # one character: the thumbnail as it is
    sheet = Image.new("RGB", (across * (wide + _GAP) + _GAP, down * (high + _TEXT + _GAP) + _GAP), _BACK)
    pen = ImageDraw.Draw(sheet)
    for place, row in enumerate(rows):
        x, y = _GAP + place % across * (wide + _GAP), _GAP + place // across * (high + _TEXT + _GAP)
        pen.rectangle((x, y, x + wide - 1, y + high + _TEXT - 1), fill=_CARD)
        try:
            with Image.open(io.BytesIO(row["picture"] or b"")) as picture:
                picture = picture.convert("RGB")
                if large:
                    picture = ImageOps.contain(picture, (wide, high))
                    sheet.paste(picture, (x + (wide - picture.width) // 2, y + (high - picture.height) // 2))
                else:
                    sheet.paste(ImageOps.fit(picture, (wide, high), centering=(0.5, 0)), (x, y))
        except (OSError, ValueError):
            pen.text((x + wide // 2, y + high // 2), "그림 없음", font=plain, fill=_DIM, anchor="mm")
        if len(rows) > 1:
            number = str(row["number"])
            half = max(14, int(pen.textlength(number, font=bold)) // 2 + 7)
            pen.rounded_rectangle((x + 8, y + 8, x + 8 + 2 * half, y + 36), 14, fill=_MARK)
            pen.text((x + 8 + half, y + 22), number, font=bold, fill=_ON_MARK, anchor="mm")
        pen.text((x + 8, y + high + 7), _fitting(pen, row["name"], bold, wide - 16), font=bold, fill=_NAME)
        pen.text((x + 8, y + high + 29), _fitting(pen, row["line"], plain, wide - 16), font=plain, fill=_DIM)
    data = io.BytesIO()
    sheet.save(data, "JPEG", quality=88)
    return data.getvalue()


def make(cache: Path, name: str, rows: list[dict[str, Any]], large: bool = False) -> Path | None:
    """The file with these rows, or None when there is no picture to show. The same rows are the same file."""
    rows = rows[:MOST]
    if not any(row["picture"] for row in rows):
        return None
    content = hashlib.sha256()
    for row in rows:
        content.update(repr((row["number"], row["name"], row["line"], hashlib.sha256(row["picture"] or b"").digest())).encode("utf-8"))
    return _keep(cache, f"{name}-{content.hexdigest()[:16]}.jpg", lambda: draw(rows, large))


def keep_file(cache: Path, name: str, data: bytes) -> Path:
    return _keep(cache, f"{name}-{hashlib.sha256(data).hexdigest()[:16]}.jpg", lambda: data)


def _keep(cache: Path, name: str, made: Callable[[], bytes]) -> Path:
    folder = cache / FOLDER
    path = folder / name
    if path.is_file():
        with suppress(OSError):
            os.utime(path)   # used now: kept longer
        return path
    folder.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(f".{os.getpid()}.part")
    try:
        part.write_bytes(made())
        os.replace(part, path)
    finally:
        with suppress(OSError):
            part.unlink(missing_ok=True)
    with suppress(OSError):
        for old in sorted(folder.glob("*.jpg"), key=lambda file: file.stat().st_mtime, reverse=True)[KEEP:]:
            old.unlink()
    return path


def shown(path: Path, what: str, otherwise: str) -> dict[str, str]:
    """How an agent passes the file on. Forward slashes and <> keep a Windows path with spaces whole in Markdown."""
    return {"file": path.as_posix(), "markdown": f"![{what}](<{path.as_posix()}>)",
            "note": f"One image with {what}. If the user would like to see it, show it IN THE CHAT: with your tool that sends or presents files, "
                    f"or by putting `markdown` into your answer. If you cannot show pictures there, {otherwise}. Leave it out when only you needed this look-up."}
