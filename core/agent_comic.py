"""A page with several panels in one image: `--character "rumia, smile @ panel 1" --rows "1 2 1"`.

What a small model gets wrong is done here: the rows are written into the prompt, everything of a panel stays inside it, a voice from
outside is worded so that nobody is drawn for it. What it has to decide itself is in GUIDES (`guide comic`, `guide places`). The rules rest
on 29 pictures of NovelAI V5 (2026-12-26); without the sentence about the rows only 1 of 5 pages with unlike rows had the right panels,
with it 11 of 11.
"""
from __future__ import annotations

import re
from typing import Any

from core.agent_places import PlaceError

KOMA = re.compile(r"(\d)\s*-?(?:koma|컷|panels?)\b.*|comic|만화", re.IGNORECASE)
_ROWS_SAID = re.compile(r"\brows?\b.*\b(panels?|split|wide)\b", re.IGNORECASE)
_NAMES = {2: ("top", "bottom"), 3: ("top", "middle", "bottom"), 4: ("top", "second", "third", "bottom")}
_ORDER = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth")
_SHAPES = {1: "is one wide panel", 2: "is split into two panels side by side", 3: "is split into three panels side by side"}
# Where the columns of a split row are: words -> (x, the part of the image that belongs to the panel)
_COLUMNS = {2: {"left": (.3, [.1, .4]), "right": (.7, [.6, .9])},
            3: {"left": (.18, [.08, .28]), "center": (.5, [.4, .6]), "right": (.82, [.72, .92])}}
OUTSIDE = "object, speech bubble at the edge of the panel, tail pointing out of the panel, nobody there"
READ_GUIDE = "How comics are written: more [\"guide\", \"comic\"] (CLI: guide comic)"

GUIDES = {
    "comic": """ONE generate call makes the whole page. NovelAI V5 only.

STEP 1. rows = how many panels each row has, from the top. "1 2 1" = one wide panel, then two beside each other, then one wide panel.
Places are then: panel 1 / panel 2 left / panel 2 right / panel 3. The number is the ROW, not the user's number for the panel.
With 3 rows or more also width 832, height 1216, unless the user named a size.
STEP 2. scene = the place, time and weather that ALL panels share, nothing else. A thing written there is drawn in every panel.
No explore and no from: a real post would bring its own things into every panel.
STEP 3. characters, panel by panel, from the top and from the left:
- A person for the first time: girl or boy, hair, eyes, clothes, then what they do. "girl, short black hair, white hoodie, sitting, reading @ panel 1"
- The same person again: C1 (first person), C2 (second person). NAIA repeats looks and clothes. You write what is NEW, all of it:
  camera, posture, face, where they look. "C1, upper body, from the front, standing, surprised, looking at viewer @ panel 3"
  Use another camera in every panel (upper body / full body / close-up of the face; from the front / from side / from above).
  Otherwise the same drawing comes again.
- One panel = ONE moment, and a mouth does one thing. "Drinks milk and says Haha": write the drinking and the line, not laughing too:
  "drinking from a mug, mug at the lips, closed eyes, happy, "Haha!"". With drinking AND laughing only the laughing is drawn.
- What they say goes into the entry of the person who says it, in the panel where it is said: "C1, laughing, \\"Hello!\\" @ panel 2 left"
  One pair of quotes per person and panel, short (up to about 20 letters). The user's own words and language, never translated.
- A voice of somebody who is NOT in that panel: only the quotes. "\\"Dinner!\\" @ panel 2 right"
- A thing or an animal: object, with all about it in ONE entry. "object, hand holding a smartphone, a photo of a cat fills the whole screen
  @ panel 2 right". Not one entry for the hand and one for the phone: that draws two.
  A panel with nothing but a thing: say so. "object, close-up of an empty plate on a table, nobody there @ panel 2 left"
- Writing on a thing: "object, paper note on a cup that reads \\"Sorry\\" @ panel 2 right"; a message on a phone: "object, close-up of a
  smartphone, one single chat bubble on a blank white screen that reads \\"On my way\\" @ panel 2 right"
- Two people in ONE wide panel: left and right work there too, as its sides. "C1, ... @ panel 3 left" and "C2, ... @ panel 3 right";
  rows still says 1 for that row.
- A background that only one panel has goes into the entry of that panel.
- Write what is seen, not what is missing: "holding an open umbrella", not "no bag".

EXAMPLE. The user: a woman reads, her brother asks what it is, she holds up the book.
{"rows": "1 2 1", "scene": "living room, evening", "characters": [
 "girl, long red hair, green sweater, full body, from side, sitting on a sofa, reading a book @ panel 1",
 "boy, short brown hair, blue shirt, upper body, from the front, curious, \\"What is it?\\" @ panel 2 left",
 "object, close-up of an open book with a drawing of a whale @ panel 2 right",
 "C1, upper body, from the front, holding up the book, big smile, looking at viewer, \\"Whales!\\" @ panel 3"]}

STEP 4. Read cast in the answer: does every line and every thing have the panel the user wanted?

WHAT NOVELAI CANNOT DO RELIABLY. Tell the user instead of trying again and again:
- whether a bubble is for speaking or for thinking; the exact place of a bubble inside its panel; small directions of a look
- two bubbles for one person in one panel (write one line); made-up sound words may appear
- a voice from outside may bring its speaker into the edge of the panel
- a very long line may slip into another panel: make it shorter
- untested: more than 4 rows, 3 panels in a row, more than 3 people in a panel
Pictures differ each time. If one panel is wrong, change the entry of that panel, not everything. Make only as many images as the user asked for.""",
    "places": """One picture, no comic. NAIA turns the words into coordinates; never work out numbers yourself.

- ONE person: a place only when the user says where.
- TWO OR MORE people: ALWAYS place each person. Use the 25 x 25 grid. Write "grid" before the cell, from grid A1 (top left)
  to grid Y25 (bottom right). grid M13 is the center. Each step is 4% of the picture width or height.
    hugging, holding hands, leaning on each other      5 cells apart    grid K13, grid P13
    talking, walking or sitting side by side           10 cells apart   grid H13, grid R13
    facing off, playing against each other, a chase    15 to 20 cells   grid C13, grid W13; or across the picture: grid C8, grid R18
    three people                                       grid C13, grid M13, grid W13; in a narrow picture grid H8, grid M18, grid R8
    four people                                        grid H8, grid R8, grid H18, grid R18
  "rumia @ grid H13" places her at x 0.30 and y 0.50. Bare A1-E5 still use the original 5 x 5 grid.
  Who is nearer stands lower, who is farther away higher. Never two in one cell. Where the user puts somebody comes first; the others keep
  their distance from there.
- Words work as well: "rumia @ left", far left, center, right, far right, top, bottom, top left ... "left" is the left side of the picture, as
  the user sees it.
- One entry per person, one place per entry. Whoever has no place gets a free one.
- What happens between people (hugging, back to back, holding hands, fighting) belongs into scene as well: a place alone does not say it.
- Near or small is no place either: "close-up", "full body, in the distance" go into the entry before the @.
- Speech: "rumia, \\"Hi!\\" @ left". A bubble somewhere else: "\\"Hi!\\" @ top right".
- To move somebody in the last picture, give only characters. "C1 @ nudge right" moves the first character one fine cell on V5.
  Left, right, up and down work. "C1 @ move to grid I13" chooses an exact cell. "rumia @ more left" keeps the larger step.
- Limits: a place is a wish, not a measure. V5 follows it roughly, V4 and V4.5 have 5x5 fields, V3 and other engines have none: the answer
  then has a warning. Tell the user.""",
}


def _asked(text: Any, highest: int) -> list[int]:
    given = [int(part) for part in re.findall(r"\d", str(text))]
    if not given or not all(part in _SHAPES for part in given):
        raise PlaceError("invalid_arguments", f"rows \"{text}\": the number of panels (1 to 3) in each row from the top, for example \"1 2 1\"")
    if highest > len(given):
        raise PlaceError("invalid_arguments", f"rows \"{text}\" has {len(given)} rows, but there is an entry @ panel {highest}. The number after panel is "
                         "the ROW, not the user's number for the panel", {"places": _places(given), "note": READ_GUIDE})
    return given


def _places(columns: list[int]) -> list[str]:
    return [f"panel {row}{' ' * bool(side)}{side}" for row, count in enumerate(columns, 1) for side in (_COLUMNS[count] if count > 1 else [""])]


def _columns(args: Any, placed: list[dict[str, Any]], told: int, scene: str) -> list[int]:
    """Panels in each row: as said, or what the entries and "4koma" leave no doubt about."""
    highest = max(max(row["place"]["panel"]) for row in placed)
    if getattr(args, "rows", None):
        return _asked(args.rows, highest)

    def both(bubbles: bool) -> set[int]:   # rows with something at the left and at the right
        at = {(row["place"]["panel"][0], row["place"]["x"] > .5) for row in placed if row["place"]["x"] not in (None, .5) and (bubbles or not row.get("alone"))}
        return {number for number, right in at if right and (number, False) in at}
    more = told - highest
    if _ROWS_SAID.search(scene):
        return [1] * max(highest, told if not both(True) else 0)
    if told == highest:
        return [1] * highest
    for rows in (both(False), both(True)):
        if len(rows) == max(more, 0):
            return [2 if number in rows else 1 for number in range(1, highest + 1)]
    if not both(True):
        return [1] * max(told, highest)
    unsure = sorted(both(True))
    raise PlaceError("rows_needed", f"Row {' and row '.join(map(str, unsure))} has entries at the left and at the right: is that one wide panel, or two panels beside "
                     "each other? Repeat the call with rows as well. Nothing was made", {
                         "rows": {"one wide panel": " ".join(["1"] * highest),
                                  "two panels": " ".join("2" if number in unsure else "1" for number in range(1, highest + 1))},
                         "note": READ_GUIDE})


def _sentence(columns: list[int]) -> str:
    names = _NAMES.get(len(columns)) or _ORDER
    return ", ".join(f"the {name} row {_SHAPES[count]}" for name, count in zip(names, columns)) if len(columns) > 1 else _SHAPES[columns[0]].replace("is ", "the page is ", 1)


def lay_out(args: Any, people: list[dict[str, Any]]) -> None:
    """Gives every entry its panel, and `args.layout` for the prompt. The post that is drawn need not be a comic."""
    placed = [row for row in people if (row.get("place") or {}).get("panel")]
    scene = getattr(args, "scene", None)
    text = scene if scene is not None else getattr(args, "prompt", None) or ""
    terms = [term.strip() for term in text.split(",")]
    told = next((int(found[1]) for term in terms if (found := KOMA.fullmatch(term)) and found[1]), 0)
    if not placed:
        if getattr(args, "rows", None):
            raise PlaceError("invalid_arguments", "With rows every entry needs its panel", {"places": _places(_asked(args.rows, 0)), "note": READ_GUIDE})
        if not (told and people and scene is not None and all(row.get("place") for row in people)):
            return
        columns = []   # numbers for places: the agent's own page
    else:
        columns = _columns(args, placed, told, text)
    for row in placed:
        _put(row, columns, placed)
    if scene is not None:
        args.scene = ", ".join(term for term in terms if term and not KOMA.fullmatch(term))
        unlike = any(count > 1 for count in columns) and not _ROWS_SAID.search(text)
        args.layout = ", ".join([f"{max(sum(columns), told)}koma, comic", *([_sentence(columns)] if unlike else [])])


def _put(row: dict[str, Any], columns: list[int], placed: list[dict[str, Any]]) -> None:
    where = row["place"]
    number, count = where["panel"][0], columns[where["panel"][0] - 1]
    new = {**where, "y": round((number - .5 + .25 * where.get("down", 0)) / len(columns), 3), "order": (number, 0), "named": f"panel {number}"}
    if count > 1:
        side = "left" if (where["x"] or .5) < .5 else "right" if (where["x"] or .5) > .5 else "center"
        if side not in _COLUMNS[count] or where["x"] is None:
            raise PlaceError("invalid_arguments", f"Row {number} has {count} panels: say which one for \"{row['prompt'][:60]}\"", {"places": _places(columns)})
        middle, half = _COLUMNS[count][side]
        far = abs(where["x"] - .5) > .3
        new.update(x=half[side == "right"] if far else middle, half=half, order=(number, list(_COLUMNS[count]).index(side)), named=f"panel {number} {side}")
    elif row.get("alone") and where["x"] is None:   # beside whoever is there, not in the middle
        others = [other["place"]["x"] or .5 for other in placed if other is not row and other["place"]["panel"][0] == number]
        new["x"] = .1 if any(x > .5 for x in others) else .9
    if row.get("alone"):
        row["prompt"] = OUTSIDE
    row["place"] = new
