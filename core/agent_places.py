"""Where somebody stands: `--character "rumia @ left"`.

The agent says a place in words and NAIA makes the coordinates (0 to 1 from the top left, whatever the size of the image): free ones for
NovelAI V5, one of 5x5 cells for V4 and V4.5. An entry is one appearance, not one person: the same character can stand in every panel of a
comic (`C1, smile @ panel 2` has the looks and clothes of the first entry), and a thing or a speech bubble has a place as well.
`@ more left` changes the last image: the same prompt and seed, only the place is new.
"""
from __future__ import annotations

import re
from typing import Any

from core.agent_pictures import PictureError

WORDS = "far left, left, center, right, far right, top, bottom, top left, top right, bottom left, bottom right, panel 1, panel 2 left"
CELLS = (.1, .3, .5, .7, .9)
STEP = .1
_SIDES = {"left": r"\bleft(most)?\b|왼|좌측", "right": r"\bright(most)?\b|오른|우측", "top": r"\b(top(most)?|upper|up)\b|위(?!치)|상단",
          "bottom": r"\b(bottom|lower|down)\b|아래|밑|하단", "center": r"\b(cent(er|re)|middle|mid)\b|가운데|중앙|중간"}
_FAR = r"\b(far|edge|corner|end|very|leftmost|rightmost|topmost)\b|끝|맨|구석|모서리|귀퉁이"
_MUCH = r"\b(much|lot|lots)\b|훨씬|많이"
_BY = r"\b(more|further|farther|slightly|little|bit)\b|조금|약간|살짝|더"
_MOVE = r"\b(move[ds]?|shift(ed)?)\b|옮\w*|이동\w*"
_PANEL = r"\b(?:panel|koma)\s*(\d)(?:\s*(?:of|/)\s*(\d))?|\b(\d)(?:st|nd|rd|th)\s*(?:panel|koma)|(\d)\s*번?째?\s*(?:컷|칸)|(첫|두|세|네)\s*번째\s*(?:컷|칸)"
_FILLERS = r"\b(of|the|at|in|on|to|a|and|side|hand|part|area|image|picture|canvas|screen|frame)\b|쪽|편|화면|으로|에서|에|로|[-_/.\s]"
_SPEECH = re.compile(r",?\s*(?:\b(?:says?|saying|speech|speech bubble)\b|대사|말풍선)?\s*:?\s*[\"“”「]([^\"“”「」]+)[\"“”」]", re.IGNORECASE)
_KOMA = re.compile(r"(\d)\s*-?(?:koma|컷|panels?)\b.*|comic|만화", re.IGNORECASE)


class PlaceError(PictureError):
    pass


def place(text: str) -> dict[str, Any]:
    """What a place means: {x, y} with None for a side that was not named, `panel`, or a change (`again`) of the last image."""
    said = " ".join(text.lower().split())
    if cell := re.fullmatch(r"([a-e])([1-5])", said):
        return {"said": said, "x": CELLS["abcde".index(cell[1])], "y": CELLS[int(cell[2]) - 1], "exact": True}
    if pair := re.fullmatch(r"\(?\s*([01]?\.\d+|[01])\s*[, ]\s*([01]?\.\d+|[01])\s*\)?", said):
        return {"said": said, "x": min(1., float(pair[1])), "y": min(1., float(pair[2])), "exact": True}
    panel = re.search(_PANEL, said)
    rest = re.sub(_PANEL, " ", said)
    has = {name: bool(re.search(pattern, rest)) for name, pattern in _SIDES.items()}
    far, much, by, move = (bool(re.search(pattern, rest)) for pattern in (_FAR, _MUCH, _BY, _MOVE))
    left = rest
    for pattern in (*_SIDES.values(), _FAR, _MUCH, _BY, _MOVE, _FILLERS):
        left = re.sub(pattern, " ", left)
    if left.strip() or not (panel or any(has.values())) or has["left"] and has["right"] or has["top"] and has["bottom"]:
        raise PlaceError("invalid_arguments", f"\"{text}\" is not a place in the image", {
            "places": WORDS, "note": "Or a cell from A1 (top left) to E5 (bottom right). To move somebody in the last image: \"more left\", \"more up\". "
                                     "Next to or behind somebody belongs into scene (standing side by side)"})
    across, down = has["right"] - has["left"], has["bottom"] - has["top"]
    if (by or much) and not panel:
        if not (across or down):
            raise PlaceError("invalid_arguments", "Say in which direction: more left, more right, more up or more down")
        size = STEP * (2 if much else 1)
        return {"said": said, "again": True, "by": (across * size, down * size)}
    reach = .4 if far else .2
    x = round(.5 + across * reach, 3) if across or has["center"] and not down else None
    y = round(.5 + down * (reach if far else .3), 3) if down else .5 if has["center"] and not across else None
    if panel:
        number = int(panel[1] or panel[3] or panel[4] or "첫두세네".index(panel[5]) + 1)
        total = int(panel[2] or 0)
        if not 0 < number <= (total or number):
            raise PlaceError("invalid_arguments", f"There is no panel {number}")
        return {"said": said, "panel": (number, total), "x": x, "y": None}
    return {"said": said, "x": x, "y": y, **({"again": True} if move else {})}


def read(text: str) -> dict[str, Any]:
    """An entry without its place and speech: {prompt, place?, says?, tail (both, as they were written)}."""
    says = None
    if found := _SPEECH.search(text):
        says, text = found[1].strip(), text[:found.start()] + text[found.end():]
    out: dict[str, Any] = {"prompt": text.strip().strip(",").strip(), "tail": f', "{says}"' if says else ""}
    if says:
        out["says"] = says
    if found := re.search(r"(?:^|\s)@\s*(.*)$", text, re.DOTALL):   # not in "producer (idolm@ster)"
        where, more = found[1].strip().strip(","), ""
        if "," in where and not re.fullmatch(r"\(?[\d.\s]+,[\d.\s]+\)?", where):   # "rumia @ left, smile"
            where, more = where.split(",", 1)
        out.update(prompt=", ".join(part for part in (text[:found.start()].strip().strip(",").strip(), more.strip()) if part), place=place(where))
        out["tail"] += f" @ {where.strip()}"
    if says and not out["prompt"]:   # a bubble with a place of its own, not that of the speaker
        out.update(prompt="object, speech bubble", tail=out["tail"].removeprefix(", "), alone=True)
    return out


def comic(args: Any, people: list[dict[str, Any]]) -> None:
    """Panels: how many there are, and `args.layout` for the prompt. The post that is drawn need not be a comic."""
    panels = [row["place"]["panel"] for row in people if (row.get("place") or {}).get("panel")]
    if not panels:
        return
    scene = getattr(args, "scene", None)
    terms = [term.strip() for term in (scene if scene is not None else args.prompt or "").split(",")]
    told = next((int(found[1]) for term in terms if (found := _KOMA.fullmatch(term)) and found[1]), 0)
    highest = max(max(pair) for pair in panels)
    # "4koma" with panels 1, 2 left, 2 right and 3: three rows, one of them with two panels. Without the number, left and right are two people in one panel.
    placed = [(row["place"]["panel"][0], row["place"]["x"], row.get("alone")) for row in people if (row.get("place") or {}).get("panel")]
    spots = {(row, side) for row, side, bubble in placed if not bubble or side and any(row == other and there and there != side for other, there, _ in placed)}
    total = highest if highest < told <= len(spots) else max(2, told, highest)
    for row in people:
        if panel := (row.get("place") or {}).get("panel"):
            side = row["place"]["x"]
            row["place"] = {**row["place"], "y": round((panel[0] - .5) / total, 3)}
            if side and side != .5 and any(at == panel[0] and other and (other > .5) != (side > .5) for at, other, _ in placed):
                row["place"]["half"] = [.6, .9] if side > .5 else [.1, .4]   # on the line between two panels it would be in the wrong one
    if scene is not None:
        args.scene = ", ".join(term for term in terms if term and not _KOMA.fullmatch(term))
        args.layout = f"{max(total, told)}koma, comic"


def _spread(points: list[dict[str, float] | None], loose: list[bool], halves: list[Any]) -> None:
    """Two people at "left" stand beside each other, not in each other."""
    done: set[int] = set()
    for index, point in enumerate(points):
        same = [other for other, that in enumerate(points) if other not in done and point and loose[index] and loose[other] and that == point]
        if len(same) < 2:
            continue
        done.update(same)
        low, high = halves[index] or (.1, .9)
        step = min(.2, (high - low) / (len(same) - 1))
        outward = .05 * ((point["x"] > .5) - (point["x"] < .5))   # the middle stays free for whoever is there
        first = min(max(point["x"] + outward - step * (len(same) - 1) / 2, low), high - step * (len(same) - 1))
        for number, other in enumerate(same):
            points[other] = {"x": round(first + step * number, 3), "y": point["y"]}


def _fill(points: list[dict[str, float] | None], things: list[bool]) -> list[dict[str, float]]:
    """NovelAI takes places only for everybody, so the others get the free ones: opposite first, then around.
    A bubble or a cup only keeps its own spot free: it does not push the one person of the image into a corner."""
    from core.character_settings import auto_character_positions
    out = list(points)
    for index, point in enumerate(out):
        if point is None:
            taken = [that for that in out if that]
            small = [things[at] and not things[index] for at, that in enumerate(out) if that]

            def free(spot: dict[str, float]) -> float:
                far = [((spot["x"] - that["x"]) ** 2 + (spot["y"] - that["y"]) ** 2) ** .5 for that in taken]
                near = min([min(way, .2) if thing else way for way, thing in zip(far, small)], default=1)
                return near - .5 * abs(spot["y"] - .5) - .3 * abs(spot["x"] - .5)
            spots = [[spot for spot in ring if spot not in taken] for ring in (auto_character_positions(9), [{"x": x, "y": y} for y in CELLS for x in CELLS])]
            out[index] = dict(max(spots[0] or spots[1] or auto_character_positions(9), key=free))
    return out


def _cells(points: list[dict[str, float]]) -> list[dict[str, float]]:
    """The nearest free cell for each; between two cells the one nearer to the middle."""
    every = [(x, y) for y in CELLS for x in CELLS]

    def off(point: dict[str, float], cell: tuple[float, float]) -> float:
        return round((cell[0] - point["x"]) ** 2 + 2 * (cell[1] - point["y"]) ** 2, 4)
    out: dict[int, tuple[float, float]] = {}
    for index in sorted(range(len(points)), key=lambda index: min(off(points[index], cell) for cell in every)):   # who fits exactly stays there
        out[index] = min([cell for cell in every if cell not in out.values()] or every,
                         key=lambda cell: (off(points[index], cell), abs(cell[0] - .5) + abs(cell[1] - .5)))
    return [{"x": out[index][0], "y": out[index][1]} for index in range(len(points))]


def coordinates(places: list[dict[str, Any] | None], family: str, things: list[bool] | None = None) -> list[dict[str, float]]:
    points = [None if where is None else {"x": .5 if where["x"] is None else where["x"], "y": .5 if where["y"] is None else where["y"]} for where in places]
    _spread(points, [bool(where) and not where.get("exact") for where in places], [(where or {}).get("half") for where in places])
    filled = _fill(points, things or [False] * len(points))
    return filled if family == "v5" else _cells(filled)


def _family(context: Any, model: Any) -> str:
    from core.nai_model_contract import resolve_nai_model_for_context
    return resolve_nai_model_for_context(context, model).family


def _language(text: str) -> list[str]:
    for name, letters in (("korean", r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]"), ("japanese", r"[\u3040-\u30ff]"), ("chinese", r"[\u4e00-\u9fff]")):
        if re.search(letters, text):
            return [name]
    return []


def arrange(context: Any, people: list[dict[str, Any]], model: Any, *, apart: bool) -> list[str]:
    """Writes the speech into the prompts and gives everybody a `position` when a place was said. Returns warnings."""
    warnings = []
    v5 = apart and _family(context, model) == "v5"
    for row in people:
        if says := row.get("says"):
            written = row.get("gender") == "object" and not row.get("alone")   # a sign, a letter
            bubble = [] if written or "speech bubble" in row["prompt"] else ["speech bubble"]
            # V5 writes a character prompt's `text:` where that character is; for the others the app moves quoted words to the main prompt
            # (api_service.extract_character_speech). With the language and "handwritten" in front Korean letters come out right (the user's finding).
            row["prompt"] = ", ".join([row["prompt"], *bubble, *([*_language(says), f"{'' if written else 'handwritten '}text: {says}"] if v5 else [f'"{says}"'])])
            if not v5 and not says.isascii():
                warnings.append("Only NovelAI V5 writes Korean or Japanese; with this model the words will probably be unreadable")
    if any(row.get("place") for row in people):
        if apart:
            for row, point in zip(people, coordinates([row.get("place") for row in people], _family(context, model),
                                                          [row.get("gender") == "object" for row in people])):
                row.update(position=point, at=f"x {point['x']:g}, y {point['y']:g}" + ("" if row.get("place") else " (free place, not said)"))
            if any((row.get("place") or {}).get("panel") for row in people):   # as one reads, so that the texts meet their panels
                people.sort(key=lambda row: (row["position"]["y"], row["position"]["x"]))
        else:
            warnings.append("Places (@) work only with NovelAI V4 and later and with characters_in auto: these were not used. Tell the user")
    return list(dict.fromkeys(warnings))


# -- the last image again, with somebody at another place --

def again(texts: list[str]) -> bool:
    return any((read(text).get("place") or {}).get("again") for text in texts)


def move(source: Any, args: Any, session: Any) -> None:
    """Turns the call into the last image of this session with its own prompt, settings and seed; `moved` then changes the places."""
    from core.agent_album import AlbumError, repeat
    images = session.data["images"] if session is not None else []
    if not images:
        raise PlaceError("nothing_to_move", "No image was made in this session yet: give scene and characters with places like @ left")
    args.moves = [row for text in args.character if (row := read(text)).get("place")]
    args.like, args.same_seed, args.count = images[-1]["file"], True, 1
    args.character, args.character_negative, args.scene, args.from_result, args.random = [], [], None, "", False
    try:
        found = repeat(source, args)
    except AlbumError as exc:
        raise PlaceError("nothing_to_move", "The last image cannot be made again with another place (it is not from NovelAI, or its data or file is gone). "
                         "Make a new one: scene and characters with places like @ left") from exc
    if found["references"]:
        raise PlaceError("nothing_to_move", "The last image was made after a reference picture, which is not in it. "
                         "Make it again with scene, characters with places like @ left, and references")


def moved(context: Any, source: Any, args: Any, session: Any) -> list[dict[str, Any]]:
    """The new places in the request; [{name, from, to}] for the answer."""
    from core.agent_compose import Cast, Unclear, _plain, _split
    values = args.like_values
    slots, who = values.get("characters") or [], None
    if not slots:
        raise PlaceError("nothing_to_move", "The last image has no characters with places of their own. Make it again with scene and characters like \"rumia @ left\"")
    tags = [{_plain(tag) for tag in _split(text)} for text in slots]
    family = _family(context, values["model"])
    old = coordinates([{**point, "exact": True} if point else None for point in values.get("character_positions") or [None] * len(slots)], "v5")
    new, told = [dict(point) for point in old], []
    for row in args.moves:
        words = [_plain(term) for term in _split(row["prompt"])][:1]
        if number := re.fullmatch(r"c(\d+)", words[0] if words else ""):
            fits = [int(number[1]) - 1] if 0 < int(number[1]) <= len(slots) else []
        else:
            fits = [index for index, given in enumerate(tags) if words and words[0] in given]
            if words and not fits:
                who = who or Cast(context, source, "NAI", session)
                try:
                    known = who.by_name(words[0])
                except Unclear as exc:
                    fits = [index for index, given in enumerate(tags) if any(name in given for _, name in exc.args[1])]
                else:
                    fits = [index for index, given in enumerate(tags) if known and _plain(known[1]) in given]
        if len(fits) != 1:
            raise PlaceError("character_not_found", f"\"{row['prompt']}\" is not exactly one of those in the last image", {
                "in_the_image": [f"C{index + 1}: {', '.join(_split(text)[:4])}" for index, text in enumerate(slots)],
                "note": "Use its number, for example \"C1 @ more left\""})
        index, where = fits[0], row["place"]
        if by := where.get("by"):
            by = by if family == "v5" else tuple(2 * part for part in by)   # one cell
            new[index] = {axis: round(min(.95, max(.05, old[index][axis] + part)), 3) for axis, part in zip("xy", by)}
        else:
            new[index] = {axis: old[index][axis] if where[axis] is None else where[axis] for axis in "xy"}
        told.append((index, row["prompt"]))
    new = new if family == "v5" else _cells(new)
    values["character_positions"] = new
    return [{"character": name, **{key: f"x {point[index]['x']:g}, y {point[index]['y']:g}" for key, point in (("from", old), ("to", new))},
             **({"note": "It already stands at the edge"} if new[index] == old[index] else {})} for index, name in told]
