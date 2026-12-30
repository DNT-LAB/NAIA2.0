"""`look`: a small picture for an agent that can see. Nothing is made, nothing is paid.

`look g1` is a small copy of an image, for checking it. `look --character "rumia @ left" --rows "1 2 1"` draws where everybody would stand
before anything is made.
"""
from __future__ import annotations

import io
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any

from core.agent_places import GRID, PlaceError

LETTERS = "ABCDE"
SIDE = 768        # longest side of the picture: enough to see a hand, small in the model's context
_LINE, _MARK, _ON_MARK, _PAPER, _PANEL, _INK = "#ffffff", "#5b9dff", "#0b1a33", "#16181c", "#2a2e35", "#e6e8eb"


def add_command(commands: Any) -> None:
    look = commands.add_parser("look", help="A small picture for an agent that can see: an image, or where characters would stand. Makes no image")
    look.add_argument("image", nargs="?", default="", help="g1 (an image of this session) or a file")
    look.add_argument("--character", action="append", default=[], help="As for generate: \"rumia @ left\"")
    look.add_argument("--rows", help="As for generate: panels per row, \"1 2 1\"")
    look.add_argument("--width", type=int)
    look.add_argument("--height", type=int)


def _fine_grid(size: tuple[int, int], people: list[dict[str, Any]], bold: Any, plain: Any) -> bytes:
    """Keep labels off the grid, so adjacent cells and edge positions remain visible."""
    from PIL import Image, ImageDraw
    from core.agent_sheet import _fitting
    wide, high = size
    pad, n = 26, len(GRID)
    columns = 2 if wide >= 400 else 1
    sheet = Image.new("RGB", (max(210, wide + 2 * pad), high + 2 * pad + 26 * ((len(people) + columns - 1) // columns)), _PAPER)
    pen = ImageDraw.Draw(sheet)
    small = plain.font_variant(size=12)
    for at in range(n + 1):
        x, y = pad + wide * at // n, pad + high * at // n
        color = "#778599" if at % 5 == 0 else "#323944"
        pen.line((x, pad, x, pad + high), fill=color)
        pen.line((pad, y, pad + wide, y), fill=color)
        if at < n:
            if wide >= 300 or at % 5 == 2:
                pen.text((x + wide / (2 * n), pad // 2), GRID[at], font=small, fill=_INK, anchor="mm")
            if high >= 360 or at % 5 == 2:
                pen.text((pad // 2, y + high / (2 * n)), str(at + 1), font=small, fill=_INK, anchor="mm")
    step = sheet.width // columns
    radius = max(7, min(12, min(size) // (n * 2) - 1))
    for at, who in enumerate(people):
        x, y = pad + round(who["x"] * wide), pad + round(who["y"] * high)
        number = str(who["number"])
        pen.ellipse((x - radius, y - radius, x + radius, y + radius), fill=_MARK)
        pen.text((x, y), number, font=small, fill=_ON_MARK, anchor="mm")
        x, y = pad + at % columns * step, high + 2 * pad + at // columns * 26
        pen.text((x, y), f"{number}   {who['grid']}", font=bold, fill=_MARK, anchor="lm")
        pen.text((x + 67, y), _fitting(pen, who["name"], plain, step - 100), font=plain, fill=_INK, anchor="lm")
    return _jpeg(sheet)


def _grid(pen: Any, size: tuple[int, int], font: Any) -> None:
    wide, high = size
    for at in range(1, 5):
        for line in (((wide * at // 5, 0), (wide * at // 5, high)), ((0, high * at // 5), (wide, high * at // 5))):
            pen.line(line, fill="#000000", width=3)
            pen.line(line, fill=_LINE, width=1)
    for column in range(5):
        for row in range(5):
            x, y, name = wide * column // 5 + 4, high * row // 5 + 4, f"{LETTERS[column]}{row + 1}"
            pen.rectangle((x, y, x + pen.textlength(name, font=font) + 6, y + 18), fill="#000000")
            pen.text((x + 3, y + 9), name, font=font, fill=_LINE, anchor="lm")


def small(data: bytes) -> bytes:
    from PIL import Image
    with Image.open(io.BytesIO(data)) as opened:
        picture = opened.convert("RGB")
    picture.thumbnail((SIDE, SIDE))
    return _jpeg(picture)


def _jpeg(picture: Any) -> bytes:
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=85)
    return out.getvalue()


def plan(texts: list[str], rows: str | None, family: str) -> tuple[list[dict[str, Any]], list[int]]:
    """Where `generate` would put these entries: [{number, name, x, y, at}], and the panels per row of a comic."""
    from core import agent_comic, agent_places
    people, persons = [], []
    for text in texts:
        row = agent_places.read(text)
        if (row.get("place") or {}).get("by"):
            raise PlaceError("invalid_arguments", "\"more left\" changes the last image and has nothing to show before. Look at that image instead: look g1")
        words = re.split(r"\s*,\s*", row["prompt"], maxsplit=1)[0]
        if (again := re.fullmatch(r"(?i)c(\d+)", words)) and 0 < int(again[1]) <= len(persons):
            words = persons[int(again[1]) - 1] + " again"   # "C1" is also a cell
        elif words.lower() != "object" and not row.get("alone"):
            persons.append(words)
        people.append({**row, "name": f"\"{row['says']}\"" if row.get("alone") else words, "gender": "object" if words.lower() == "object" or row.get("alone") else ""})
    if rows and not any((row.get("place") or {}).get("panel") for row in people):
        raise PlaceError("invalid_arguments", "With rows every entry needs its panel: \"rumia @ panel 1\"")
    told = [str(row["prompt"]) for row in people]
    placed = [row for row in people if (row.get("place") or {}).get("panel")]
    columns = agent_comic._columns(SimpleNamespace(rows=rows), placed, 0, "") if placed else []
    agent_comic.lay_out(SimpleNamespace(scene=None, prompt="", rows=rows), people)
    points = agent_places.coordinates([row.get("place") for row in people], family, [row["gender"] == "object" for row in people])
    return [{"number": number, "name": row["name"] if row["name"].lower() != "object" else told[number - 1].split(",", 1)[-1].strip()[:40] or "object",
             **point, "grid": agent_places.grid_cell(point), "cell": LETTERS[min(4, int(point["x"] * 5))] + str(min(4, int(point["y"] * 5)) + 1),
             **({"panel": row["place"]["named"]} if (row.get("place") or {}).get("named") else {}), **({} if row.get("place") else {"free_place": True})}
            for number, (row, point) in enumerate(zip(people, points), 1)], columns


def paper(people: list[dict[str, Any]], columns: list[int], width: int, height: int, *, fine: bool = True) -> bytes:
    from PIL import Image, ImageDraw
    from core.agent_sheet import _fitting, _fonts
    scale = SIDE / max(width, height)
    size = max(64, round(width * scale)), max(64, round(height * scale))
    bold, plain = _fonts()
    if fine and not columns:
        return _fine_grid(size, people, bold, plain)
    sheet = Image.new("RGB", size, _PAPER)
    pen = ImageDraw.Draw(sheet)
    if columns:
        for row, count in enumerate(columns):
            for column in range(count):
                pen.rectangle((size[0] * column // count + 5, size[1] * row // len(columns) + 5, size[0] * (column + 1) // count - 6,
                               size[1] * (row + 1) // len(columns) - 6), fill=_PANEL, outline=_INK, width=3)
    else:
        _grid(pen, size, plain)
    for who in people:
        x, y = round(who["x"] * size[0]), round(who["y"] * size[1])
        pen.ellipse((x - 17, y - 17, x + 17, y + 17), fill=_MARK)
        pen.text((x, y), str(who["number"]), font=bold, fill=_ON_MARK, anchor="mm")
        name = _fitting(pen, who["name"], plain, size[0] // 3)
        half = pen.textlength(name, font=plain) / 2
        middle = min(max(x, half + 6), size[0] - half - 6)
        label = y + 29 if y + 39 < size[1] else y - 29
        pen.rectangle((middle - half - 4, label - 9, middle + half + 4, label + 10), fill=_PAPER)
        pen.text((middle, label), name, font=plain, fill=_INK, anchor="mm")
    return _jpeg(sheet)


def keep(cache: Path, name: str, data: bytes) -> Path:
    """The same picture is the same file, beside the thumbnail sheets."""
    from core.agent_sheet import keep_file
    return keep_file(cache, name, data)


def look(source: Any, session: Any, args: Any) -> dict[str, Any]:
    if bool(args.image) == bool(args.character):
        raise PlaceError("invalid_arguments", "Either an image (g1 or a file), or characters with places")
    if args.image:
        from core.agent_references import _find
        found = _find(source, session, args.image)
        try:
            data = found["path"].read_bytes()
            sheet = found["path"].parent == Path(source.cache_dir) / "agent_pictures"   # numbered thumbnails, small already
            picture = data if sheet else small(data)
        except (OSError, ValueError, SyntaxError) as exc:
            raise PlaceError("missing_data", f"This image cannot be read: {found['name']}") from exc
        out = {"image": found["name"], **({"file": found["path"].as_posix()} if found.get("kept") else {}), "note": "Numbered pictures" if sheet else
               "Say what you see only as far as the user asked. To change a part of it: the image tool with picture and change; the user paints the place"}
    else:
        from core.agent_profile import app_settings
        from core import agent_connections, agent_presets
        preset, model = agent_connections.picked(session, "NAI") if session is not None else (None, None)
        if preset and not model and preset in {row["name"] for row in agent_presets.names(source, "NAI")}:
            model = agent_presets._part(agent_presets._read(source.save_dir / "presets" / "NAI" / f"{preset}.json"), "main_settings").get("model")
        model = str(model or app_settings(source, "NAI")["parameters"].get("model") or "")
        family = "v5" if not re.search(r"NAID4|4[.\-]5|diffusion-4", model) else "v4"
        people, columns = plan(args.character, args.rows, family)
        picture = paper(people, columns, args.width or 832, args.height or 1216, fine=family == "v5")
        out = {"places": people, "grid_size": 25 if family == "v5" else 5, **({"rows": " ".join(map(str, columns))} if columns else {}),
               "note": "Nothing was made. This is only where NAIA would put them; if it is not what the user said, change the words after @. "
                       "`generate` takes the same characters" + (" and rows" if columns else "")}
    path = keep(Path(source.cache_dir), "look", picture)
    from core.agent_sheet import shown
    return {"picture": shown(path, "places", "describe it"), **out}
