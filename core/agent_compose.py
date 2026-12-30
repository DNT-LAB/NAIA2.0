"""generate/random --scene: the agent says what the user wants, this makes the prompt.

Agents, small ones above all, write a tag list from memory when they are asked for an image. So the work is done here:
a real post with the wished tags is drawn (event map, as in the app's Draft Mode, or the tag archive), the looks of the
person on that post are taken out when the user named a character, the named characters get their own prompts from the
character data, and the preset's pipeline does the rest. The user's standing choices are kept in the session (`options`).
"""
from __future__ import annotations

import difflib
from functools import lru_cache
import itertools
import random
import re
import unicodedata
from types import SimpleNamespace
from typing import Any

from core import agent_explore
from core.agent_characters import name_and_work
from core.agent_pictures import CharacterThumbs, PictureError
SHOWN = 6         # characters to choose from, for one name

# name -> (what it decides, {value: meaning}); the first value is the default
OPTIONS: dict[str, tuple[str, dict[str, str]]] = {
    "prompt_from": ("Where the prompt of a scene comes from", {
        "auto": "Draft with counted additions. A named character alone or a missing Draft index may use the archive",
        "event-map": "only Draft Mode, using the event map index", "archive": "only the tag archive (the app's search)",
        "written": "only the wished tags, with the preset's own parts"}),
    "characters_in": ("Where a named character goes", {
        "auto": "a character prompt of its own where the model has them (NovelAI V4 and later), else the main prompt",
        "main": "always the main prompt"}),
    "strip_looks": ("Taking the looks of the person on the source post out (hair, eyes, body, species, headwear, colours of the clothes)", {
        "auto": "when a character was named", "always": "for every scene", "preset": "never here; only what the preset removes"}),
}
ENOUGH = 12       # posts a condition has to leave, so that repeated calls do not give the same picture
_HEADS = {"girl": "girl", "1girl": "girl", "boy": "boy", "1boy": "boy", "other": "other", "1other": "other", "woman": "girl", "man": "boy",
          "소녀": "girl", "여자": "girl", "여자아이": "girl", "여성": "girl", "소년": "boy", "남자": "boy", "남자아이": "boy", "남성": "boy"}
_THINGS = {"object", "물건", "소품"}
# What somebody has or wears, in words that are no tag: "short black hair", "red hair in a bun", "navy suit"; not "holding a red tie" or "sleepy eyes".
_BODY = re.compile(r"(?!closed|half-closed|narrowed|rolling|wide|wet|messy hair|floating|sparkling|tired|sleepy|empty|teary|\w+ing (?!to )(?!.*\bhair\b)(?<!wearing )|hands? |no )"
                   r"(?:wearing )?.*\b(hair|eyes|skin|ears|tail|horns|wings|beard|mustache|freckles|ponytail|bun|bob|braids?|twintails|glasses|hat|cap|beanie|scarf|tie|necktie|"
                   r"suit|coat|jacket|hoodie|sweater|sweatshirt|cardigan|shirt|t-shirt|blouse|vest|dress|skirt|jeans|pants|trousers|shorts|pajamas|apron|uniform|kimono|"
                   r"shoes|boots|sneakers|gloves|backpack|bag|lanyard|earrings|necklace)( (in|with|over) .*)?$")
_DOING = re.compile(r"(hands?|arms?|holding|adjusting|removing|tying|fixing|covering|carrying|taking off|putting on) ")   # "hand on hat" is no hat
_ANIMAL = re.compile(r"(?:.*\s)?(cat|kitten|dog|puppy|rabbit|bunny|bird|parrot|hamster|fish|horse|cow|pig|fox|bear|duck|chicken|고양이|강아지|개|토끼|새)$")
_SOMEBODY = re.compile(r"(?:.*\s)?(?:(man|boy|guy|male|father|grandfather|dad|brother|할아버지|아저씨|아버지|아빠)|(woman|girl|lady|female|mother|grandmother|mom|sister|할머니|아주머니|어머니|엄마))$")
_COUNTED = re.compile(r"(solo|\d\+?(girls?|boys?|others?)|multiple (girls|boys|others))$")
_ONE_OF = {"hair_color", "eye_color", "hair_length", "breast_size", "skin_color"}   # a person has one of each
# In the looks dictionaries, but a matter of the moment, not of the person.
_MOMENT = {"floating hair", "v-shaped eyebrows", "raised eyebrows", "teeth", "tongue", "lips", "nose", "chibi", "belly", "knees", "ribs", "nipples"}
_OTHER_SELF = re.compile(r"(official )?alternate |cosplay|borrowed |\(cosplay\)$|aged (up|down)$")
_LITTLE_WORDS = {"a", "an", "the", "in", "on", "at", "of", "with", "and", "to", "her", "his", "their", "own", "is", "by"}


class ComposeError(PictureError):
    pass


class Unclear(Exception):
    """A name that fits several characters: (the word, [(work, name)])."""


# -- the user's standing choices --

def options(session: Any) -> dict[str, str]:
    kept = (session.data.get("options") or {}) if session is not None else {}
    return {name: kept[name] if kept.get(name) in values else next(iter(values)) for name, (_, values) in OPTIONS.items()}


def keep_options(session: Any, chosen: dict[str, str]) -> None:
    if any(name not in OPTIONS or not isinstance(value, str) or value not in OPTIONS[name][1] for name, value in chosen.items()):
        raise ComposeError("invalid_arguments", "options set needs a name and one of its values",
                           {"names": {name: list(values) for name, (_, values) in OPTIONS.items()}})
    session.update(lambda data: data.__setitem__("options", {**(data.get("options") or {}), **chosen}))


def options_command(session: Any, args: Any) -> dict[str, Any]:
    if args.action == "set":
        # Persist the same value the setup page and older clients understand.
        value = "event-map" if args.name == "prompt_from" and args.value == "draft" else args.value
        keep_options(session, {args.name: value})
    elif args.action == "reset":
        session.update(lambda data: data.pop("options", None))
    now = options(session)
    return {"session": session.name, "options": now,
            "meaning": {name: {"about": about, "now": values[now[name]], "values": values} for name, (about, values) in OPTIONS.items()},
            "note": "Used by generate --scene and random --scene in this session. Change one only when the user wants it: options set NAME VALUE"}


# -- characters --

def _plain(text: str) -> str:
    """A tag without weights and escapes: `0.5::vocaloid ::`, `(tag:1.2)`, `rumia_(touhou)`."""
    text = re.sub(r"-?\d+(\.\d+)?::|::", " ", text.replace("\\", "").replace("_", " "))
    text = re.sub(r"^\((.*?)(:\d+(\.\d+)?)?\)$", r"\1", text.strip().strip("{}[]").strip())
    return " ".join(text.lower().split())


def _split(text: str) -> list[str]:
    return [term for term in (part.strip() for part in re.split(r"[,\n]", text or "")) if term]


def _part(tag: str) -> str:
    from core import character_outfit_filter as outfit
    entry = outfit._vocabulary()["catalog"].get(tag)
    return entry[1] if entry else ""


class Cast:
    """Finds the characters an agent names, however it writes them."""

    def __init__(self, context: Any, source: Any, mode: str, session: Any):
        from core.agent_characters import _Words
        self.store = CharacterThumbs(source, mode)
        self.words = _Words(context, source, self.store.service)
        self.rows: dict[str, list[tuple[int, str, str]]] = {}
        for work, name, data in self.store.service._iter_all_chars():
            self.rows.setdefault(self.store.service._norm_feature(name), []).append((int(data.get("total_rows") or 0), work, name))
        self.listed = (session.data.get("listed") or []) if session is not None else []

    def by_name(self, term: str, works: set[str] = frozenset(), *, exact: bool = False, whole: bool = False) -> tuple[str, str] | None:
        """Whom a word means. Raises Unclear when that is for the user to say."""
        from core.agent_characters import WHOLE, ranked
        word, names, sure = _plain(term), {}, True
        if word in self.rows:
            names = {word: 1}
        elif exact or word in self.words.looks or word in self.words.works or not word:
            return None
        elif not word.isascii():
            meant = self.words.korean(word)
            names = self.words.called_in_korean(meant[1], meant[2]) if meant and meant[0] == "name" else {}
        else:
            names, sure = self.words.called(word)
        found = [(weight * count, work, name) for name, weight in names.items() if weight == WHOLE or not whole for count, work, name in self.rows.get(name, [])]
        norm = self.store.service._norm_feature
        found = [row for row in found if norm(row[1]) in works] or found
        if not found:
            return None
        rows, clear = ranked(found)
        if word not in self.rows and not (sure and clear):   # a full name is what the lists here call somebody: asking again would not end
            raise Unclear(term, [row[1:] for row in rows[:SHOWN]])
        return rows[0][1:]

    def english_work(self, term: str) -> str:
        """"블루 아카이브" -> blue archive; anything else stays."""
        return self.words.korean_works.get(self.store.service._norm_feature(term), term)

    def person(self, text: str) -> dict[str, Any]:
        """{prompt, gender, name?} for one entry: a name, a number of the last list, a name with wishes, or a description."""
        if _plain(text.split(",")[0]) in _THINGS:   # a thing with a place of its own
            return {"prompt": ", ".join(["object", *_split(text)[1:]]), "gender": "object", "from": "as written"}
        first = _plain(text.split(",")[0])
        if first not in self.rows and first not in _HEADS:   # "orange cat", "old man": no names
            if _ANIMAL.match(first):
                return {"prompt": ", ".join(["object", *_split(text)]), "gender": "object", "from": "as written"}
            if somebody := _SOMEBODY.match(first):
                text = f"{'boy' if somebody[1] else 'girl'}, {text}"
        terms = [self.english_work(term) for term in _split(name_and_work(text)) if _plain(term)]
        if number := re.fullmatch(r"#?(\d+)(번|\.)?", terms[0] if terms else ""):
            row = next((row for row in self.listed if row.get("number") == int(number[1])), None)
            if row is None:
                raise ComposeError("character_not_found", f"There is no character number {number[1]} in the last list of characters",
                                   {"listed": [f"{row['number']} {row['name']}" for row in self.listed[:12]]})
            return self.known(row["work"], row["name"], [_plain(term) for term in terms[1:] if _plain(term) not in {*_HEADS, "solo", _plain(row["name"])}])
        works = {_plain(term) for term in terms} & self.words.works.keys()
        rest = [term for term in terms if _plain(term) not in _HEADS and _plain(term) not in works and _plain(term) != "solo"]
        described = any(_plain(term) in _HEADS for term in terms)
        found = next(((term, who) for term in rest if (who := self.by_name(term, works, exact=True))), None)
        if not found and rest:   # "sera, girl, silver hair, green eyes" is somebody the user made up, not the nearest known name
            who = None if described else self.by_name(rest[0], works, whole=len(rest) > 1)
            if who:
                found = rest[0], who
        if found:
            row = self.known(*found[1], [_plain(term) for term in rest if term != found[0]])
            near = self.store.service._norm_feature(row["name"])
            return row if near == _plain(found[0]) or not _plain(found[0]).isascii() else {**row, "taken_for": f"{found[0]} -> {row['name']}"}
        if len(rest) == 1 and not described and _plain(rest[0]) not in self.words.looks:
            word, near = _plain(rest[0]), {}
            for name in self.rows:   # "shirokoo" is close to "shiroko", not to "shiroko (blue archive)"
                near.setdefault(re.sub(r" \(.*", "", name), []).append(name)
            close = [name for short in difflib.get_close_matches(re.sub(r" \(.*", "", word), near, 5, 0.6) for name in near[short][:3]]
            raise ComposeError("character_not_found", f"The character data has no \"{rest[0]}\"", {
                "similar": close[:8],
                "note": "If one of these is meant, use that name; when unsure ask the user. For a character of the user's own write the looks "
                        "in the same entry: \"girl, NAME, black hair, red eyes\""})
        gender = next((_HEADS[_plain(term)] for term in terms if _plain(term) in _HEADS), "girl")
        return {"prompt": ", ".join(dict.fromkeys([gender, *(term for term in terms if _plain(term) not in _HEADS and _plain(term) != "solo")])),
                "gender": gender, "from": "as written; not in the character data"}

    def known(self, work: str, name: str, wishes: list[str]) -> dict[str, Any]:
        service = self.store.service
        tags, changed = _with(_split(self.store._prompt(work, name)), wishes)
        row = {"prompt": ", ".join(tags), "gender": service.prompt_head(service._get_character(work, name)), "name": name, "work": work,
               "from": "character data"}
        return {**row, "changed": changed} if changed else row


def _with(tags: list[str], wishes: list[str]) -> tuple[list[str], list[str]]:
    changed = []
    for wish in dict.fromkeys(wishes):
        if wish in {_plain(tag) for tag in tags}:
            continue
        if (part := _part(wish)) in _ONE_OF:   # black hair instead of the usual grey hair, not both
            gone = [tag for tag in tags if _part(_plain(tag)) == part]
            changed += [f"{_plain(tag)} -> {wish}" for tag in gone]
            tags = [tag for tag in tags if tag not in gone]
        tags.append(wish)
    return tags, changed


def _lasting(tag: str) -> bool:
    """Whether words of a character prompt tell what somebody looks like or wears."""
    word = _plain(tag)
    return not _DOING.match(word) and bool(is_look(tag) or is_garment(tag) or _BODY.match(word))


def same_person(first: dict[str, Any], wishes: list[str], usual: str, number: int) -> dict[str, Any]:
    """The app's Connect: who the first one is and what it wears, not what it does there."""
    own = {_plain(tag) for tag in _split(usual)}
    tags = [tag for tag in _split(first["prompt"]) if (word := _plain(tag)) in own or word in _HEADS or word in _THINGS or _lasting(tag)]
    tags, changed = _with(tags, [_plain(term) for term in wishes])
    row = {**{key: first[key] for key in ("gender", "name", "work", "asset") if key in first}, "prompt": ", ".join(tags), "same_as": f"C{number}",
           "from": f"looks and clothes of C{number}"}
    return {**row, "changed": changed} if changed else row


def distinct(people: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per person: a comic of one girl is 1girl, and a cup is nobody."""
    seen, out, drawn = set(), [], {}
    for row in people:
        who = (row.get("work"), row["name"]) if row.get("name") else None
        if who is None and (panel := (row.get("place") or {}).get("panel")):   # the same girl written out again for the next panel
            looks = frozenset(word for tag in _split(row["prompt"]) if (word := _plain(tag)) and _lasting(tag))
            before = drawn.setdefault((row["gender"], looks), set())
            if looks and before and panel[0] not in before:
                before.add(panel[0])
                continue
            before.add(panel[0])
        if row["gender"] != "object" and "same_as" not in row and (who is None or who not in seen):
            seen.add(who)
            out.append(row)
    return out


def cast(context: Any, source: Any, args: Any, session: Any) -> list[dict[str, Any]]:
    """The people of this request; `asset:` ones are ready already (agent_pictures.prompt_characters)."""
    rows = list(getattr(args, "characters", None) or [])
    wanted = [] if getattr(args, "scene", None) is None else [term for term in _split(args.scene) if not _COUNTED.match(_plain(term))]
    picked = [] if rows else getattr(args, "picked_people", None) or []   # agent_remote: work and name, nothing to look up
    if not rows and not wanted and not picked:
        return []
    if args.scene is not None and rows and not any(row.get("place") or row.get("says") for row in rows) and all(_plain(term) in _HEADS or _plain(term) == "solo" for row in rows for term in _split(row["prompt"])):
        # "girl" names nobody: the post may bring its own person
        args.scene = ", ".join([*head_count([{"gender": _HEADS.get(_plain(_split(row["prompt"])[0]), "girl")} for row in rows]), args.scene])
        return []
    who = Cast(context, source, args.mode, session)
    out, unclear, again, made = [], [], [], {}
    for index, row in enumerate(rows):
        terms, tail = _split(row["prompt"]), row.get("tail", "")
        placed = {key: row[key] for key in ("place", "says", "alone") if key in row}
        if not row.get("asset") and (first := re.fullmatch(r"c(\d+)", _plain(terms[0]))):
            again.append(row["prompt"] + tail)
            number = int(first[1])
            if not 0 < number <= index:
                raise ComposeError("invalid_arguments", f"{terms[0]} means an earlier entry of the same call, and there is none")
            # The second person, not the second entry: bubbles, things and repeats lie between. Beyond the persons it is the entry.
            persons = [at for at in range(index) if at not in made or made[at]["gender"] != "object" and "same_as" not in made[at]]
            at = persons[number - 1] if number <= len(persons) else number - 1
            if at in made:   # else its name is asked for first
                source_row = made[at]
                usual = source_row["prompt"] if source_row.get("asset") else who.store._prompt(source_row["work"], source_row["name"]) if source_row.get("name") else ""
                made[index] = {**same_person(source_row, terms[1:], usual, number), "negative": row["negative"] or source_row["negative"], **placed}
                out.append(made[index])
            continue
        try:
            made[index] = {**row, "gender": _HEADS.get(_plain(terms[0]), "girl")} if row.get("asset") else {
                **who.person(row["prompt"]), "negative": row["negative"], **placed}
            out.append(made[index])
            again.append((f"asset:{row['asset']}" if row.get("asset") else ", ".join([out[-1]["name"], *terms[1:]]) if out[-1].get("name") else row["prompt"]) + tail if not row.get("alone") else tail)
        except Unclear as exc:
            unclear.append(exc.args)
            again.append(", ".join(["NUMBER", *(term for term in terms if term != exc.args[0])]) + tail)
    if unclear:   # one question for all of them; the numbers then mean this list
        from core.agent_characters import question
        asked = question(source, who.store, unclear)
        if session is not None and asked["characters"]:
            listed = [{key: row[key] for key in ("number", "name", "work")} for row in asked["characters"]]
            session.update(lambda data: data.__setitem__("listed", listed))
        raise ComposeError("character_unclear", "A name fits several characters. The user has to say which one; do not choose yourself.",
                           {**asked, "then": "Repeat the same command with these characters, the user's number in place of NUMBER", "characters_then": again})
    if not rows:   # an agent that puts the name into the scene
        named = [(term, found) for term in wanted if (found := who.by_name(term, exact=True))]
        out = [{**who.known(*found, []), "negative": ""} for found in dict.fromkeys([*map(tuple, picked), *(found for _, found in named)])]
        if named:
            args.scene = ", ".join(term for term in _split(args.scene) if term not in {name for name, _ in named})
    if out and getattr(args, "scene", None) is not None:   # what the character prompts say already
        said = {_plain(tag) for row in out for tag in _split(row["prompt"])} | set(_HEADS) | who.words.works.keys()
        args.scene = ", ".join(term for term in _split(args.scene) if _plain(term) not in said and not _COUNTED.match(_plain(term)))
    return out


def head_count(people: list[dict[str, Any]]) -> list[str]:
    tags = []
    for gender in ("girl", "boy", "other"):
        if number := sum(row["gender"] == gender for row in people):
            tags.append(f"{'6+' if number > 5 else number}{gender}{'s' if number > 1 else ''}")
    return [*tags, "solo"] if len(people) == 1 else tags


_GROUPS = {1: ["1girl_solo", "1boy_solo"], 2: ["2girls", "1girl_1boy", "2boys"]}


def _total(tags: list[str]) -> int:
    return sum(int(tag[0]) for tag in set(tags) if re.fullmatch(r"[1-5](girls?|boys?|others?)", tag))


def _people_groups(tags: list[str], wanted: int | None) -> list[str]:
    from core.tag_combo.person import person_group_of
    crowd = set(tags)
    number = _total(tags)
    if ("solo" in crowd and max(number, wanted or 0) > 1) or (wanted and number > wanted):
        raise ComposeError("people_conflict", "People per image and the count tags disagree", {"people": wanted, "tags": tags})
    if wanted and number < wanted and "solo" not in crowd:
        # "1boy" can narrow a search for three people without specifying the other two.
        return _GROUPS.get(wanted, [])
    if number == 1 and wanted == 1:
        crowd.add("solo")
    group = person_group_of(crowd)
    if group in _GROUPS[1] + _GROUPS[2] and number <= 2:
        return [group]
    if "solo" in crowd and not number:
        return _GROUPS[1]
    return _GROUPS.get(wanted, [])


def draft_people(args: Any, tags: list[str], status: dict[str, Any]) -> str:
    """Use the same person partitions as Draft. Intersect with a previous search, never widen it."""
    explicit = agent_explore.split_list(args.persons)
    if not getattr(args, "people", None):
        total = _total(tags)
        if 3 <= total <= 5:
            args.people = total
    choices = _people_groups(tags, getattr(args, "people", None))
    if not choices:
        return args.persons
    known = [row["id"] for row in status["persons"]]
    if any(name not in known for name in explicit):
        raise ComposeError("invalid_arguments", "Unknown person group", {"persons": known})
    left = [name for name in choices if name in known and (not explicit or name in explicit)]
    if not left:
        raise ComposeError("people_conflict" if explicit else "no_matches", "No Draft group fits the requested people",
                           {"wanted": choices, "from": explicit, "available": known})
    return ", ".join(left)


def in_main(row: dict[str, Any]) -> str:
    """A character's tags for the main prompt, which counts its people itself (1girl)."""
    tags = _split(row["prompt"])
    return ", ".join(tags[1:] if len(tags) > 1 and tags[0] in _HEADS else tags)


# -- looks of somebody else --

def is_look(tag: str, *, flat: bool = False, own: bool = False) -> bool:
    """Whether a tag of a post tells who is on it, rather than what happens. `flat`: the character has a small chest.
    `own`: the post shows the character itself, so the hat and the hair ornament are the right ones."""
    from core import character_outfit_filter as outfit
    text = _plain(tag)
    if text in _MOMENT or _COUNTED.match(text):
        return False
    vocabulary = outfit._vocabulary()
    if text in vocabulary["traits"] or _OTHER_SELF.search(text) or (flat and text in {"breasts", "cleavage", "sideboob", "underboob"}):
        return True
    entry = outfit._catalog_entry(text, vocabulary["catalog"])
    if entry is None:   # "holding hat": without the hat there is nothing to hold
        return not own and (bool(re.search(r"\b(head|eye)wear\b", text)) or
                            ("hair" not in text.split() and outfit.is_accessory_or_headwear(text)))
    block, part = entry
    if block in outfit._CATALOG_KEEP_BLOCKS:
        return part != "body_condition" and not part.startswith("nsfw")
    return not own and part in {"cloth_hairacc", "cloth_eyewear", "cloth_headwear"}


def is_garment(tag: str) -> bool:
    from core import character_outfit_filter as outfit
    text, vocabulary = _plain(tag), outfit._vocabulary()
    entry = outfit._catalog_entry(text, vocabulary["catalog"])
    return entry[0] == "outfit" if entry else text in vocabulary["clothes"]


@lru_cache(maxsize=1)
def _colours() -> re.Pattern[str]:
    from core import character_outfit_filter as outfit
    return re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(outfit._lines(outfit._data_dir() / "color.txt")))) + r")\b")


def is_worn_colour(tag: str) -> bool:
    """"red bow", "white gloves": the app's colour words, as whole words (not "collared shirt"), on something that is worn. The post nearly
    always has the plain word too, so the clothes stay. "blue sky" and "white background" belong to the scene."""
    from core import character_outfit_filter as outfit
    from core.tag_filter_helpers import _is_color_exception
    text = _plain(tag)
    if _is_color_exception(text) or not _colours().search(text):
        return False
    entry = outfit._catalog_entry(text, outfit._vocabulary()["catalog"])
    return is_garment(text) or bool(entry and entry[0] == "accessory")


_KIN = (r"(?:(?:step|half|adoptive|great|grand)[- ]?)*(?:husband|wife|wive|mother|father|parent|brother|sister|sibling|son|daughter|child|children|uncle|aunt|"
        r"niece|nephew|cousin|teacher|student|master|servant)s?(?:-in-law)?")
# What the people of the post are to each other, and how that picture was made: nobody asked for it, and it changes the whole image.
_RELATION = re.compile(rf"{_KIN} and {_KIN}|(?:step-?|half-|adoptive )?(?:siblings|brothers|sisters)|twins|triplets|(?:quadru|quintu|sextu)plets|cousins|family|"
                       r"couple|friends|incest|selfcest|hetero|yuri|yaoi|implied (?:yuri|yaoi)|(?:age|height|size) difference|dual persona|multiple persona|clone|"
                       r"if they mated|love triangle|rivalry")
_MADE_LIKE = re.compile(r"chibi(?: only| inset)?|mini ?(?:girl|boy|person)s?|(?:multiple |silent )?(?:\dkoma|comic)|(?:\w+ )*(?:borders?|inset|parody)|letterboxed|pillarboxed|"
                        r"framed|sketch|lineart|monochrome|greyscale|spot color|partially colored|limited palette|(?:photo)?realistic|3d|pixel art|"
                        r"(?:faux )?(?:retro artstyle|traditional media)|traditional media|.+ \((?:medium|meme|style)\)|meme|crossover|fourth wall|signature|watermark|"
                        r"(?:artist |copyright )?logo|(?:artist|character|copyright|twitter|instagram|weibo|pixiv) (?:name|username|id)|web address|dated|"
                        r"(?:fake |magazine |album |manga |doujin )?cover(?: page)?|collage|zoom layer|(?:column )?lineup|(?:reference|character) sheet|expression chart|"
                        r"multiple views|age (?:progression|comparison)|(?:speech|thought) bubble|spoken .+|sound effects|"
                        r"(?:\w+ )?(?:text|commentary)|translation request|virtual youtuber|animated|official art|game cg")
# A picture of one of them: two named characters became one person with these.
_ONE_SEEN = re.compile(r"(?:[\w-]+ )?focus|(?:\w+ )*pov(?: \w+)*|(?:head |face )?out of frame|selfie")
_SAYS_NOTHING = {"and", "only", "with", "text", "name", "style", "medium", "view", "views", "difference", "multiple", "focus", "out", "of", "frame"}
DESCRIBED = 5     # wishes in a scene from which on the user has described the picture, and a random post only disturbs it


def is_beside(tag: str, asked: set[str], *, together: bool = False) -> bool:
    """Whether a tag of a post is a relation or a manner of drawing that the words of the wish (`asked`) do not speak of.
    `together`: several characters were named, and all of them are to be seen."""
    text = _plain(tag)
    return bool(_RELATION.fullmatch(text) or _MADE_LIKE.fullmatch(text) or together and _ONE_SEEN.fullmatch(text)) and not (set(re.findall(r"\w+", text)) - _SAYS_NOTHING) & asked


# -- the post --

_PARTICLES = ("에서", "으로", "로", "을", "를", "이", "가", "은", "는", "에", "의", "과", "와", "도")
_PEOPLE = re.compile(r"(\S+?)\s*(한|두|세|네|다섯|[1-5])\s*명")   # "여자아이 두 명" -> 2girls
_NUMBERS = {"한": "1", "두": "2", "세": "3", "네": "4", "다섯": "5"}
_ENGLISH_NUMBERS = ("one", "two", "three", "four", "five")
_PAIR = re.compile(r"(?<!\w)남녀\s*(?:(?:두|2)\s*명|둘|한\s*쌍|한\s*명씩)[이가은는]?(?!\w)")
_TOGETHER = re.compile(r"(?<!\w)(둘|셋|넷|다섯)이서(?!\w)")
_PER_PICTURE = re.compile(r"(?<!\w)(?:(한|두|세|네|다섯|[1-5])\s*(?:사람|명)|([1-5])인(?:조)?|([1-5]|one|two|three|four|five)\s+(?:people|persons?))(?:이|가|은|는|을|를)?(?!\w)", re.I)


def read_people(args: Any, key: str) -> None:
    """Handle neutral counts before dictionary matching ('두 사람' otherwise looks like 'crowd')."""
    text = getattr(args, key, None)
    if not text:
        return

    specified = []

    def take(match: re.Match) -> str:
        count = (match[1] or match[2] or match[3]).lower()
        number = _ENGLISH_NUMBERS.index(count) + 1 if count in _ENGLISH_NUMBERS else int(_NUMBERS.get(count, count))
        # Keep '여자 두 명' together for the existing gender-specific parser.
        before = match.string[:match.start()].split()
        if before and before[-1] in _HEADS and "명" in match[0]:
            specified.append(number)
            return match[0]
        if args.people and args.people != number:
            raise ComposeError("people_conflict", "The number of people per image is inconsistent")
        args.people = number
        return " "

    if _PER_PICTURE.search(text) or _PAIR.search(text) or _TOGETHER.search(text) or " 장면" in text:
        parts = []
        for term in _terms(text):
            if not _WRITTEN_IN.match(term) and '"' not in term:
                term = _PAIR.sub(", 1girl, 1boy, ", term)
                term = _TOGETHER.sub(lambda m: str(("둘", "셋", "넷", "다섯").index(m[1]) + 2) + "명", term)
                term = re.sub(r"(명)(?:과|와)(?=\s+(?:여자|남자|여성|남성|소녀|소년))", r"\1, ", term)
                term = ", ".join(_PER_PICTURE.sub(take, part).strip() for part in term.removesuffix(" 장면").split(",")).strip(" ,")
            if term:
                parts.append(term)
        if specified and sum(specified) <= 5 and not args.people:
            args.people = sum(specified)
        setattr(args, key, ", ".join(parts))


RARE = 200         # posts below which a tag that is not called so is not what somebody means
_VAGUE = {"한", "두", "세", "양", "이", "그", "손", "팔", "다른", "위", "앞", "뒤", "옆", "속", "등"}   # "한 손으로 ...": no wish by themselves


_LIGHT = re.compile(r"(있|하|되|오|가|내리|나오|보이)(는|기)$")   # "비 오는", "혼자 있는": the verb adds nothing to look for


# "노는" is no oar (노) and "자는" no ruler (자): what these forms of a verb mean by themselves.
_VERBS = {tag: stems.split() for tag, stems in {
    "playing": "노 놀", "sleeping": "자", "crying": "우 울", "smile": "웃", "running": "뛰 달리", "eating": "먹", "sitting": "앉", "standing": "서",
    "lying": "눕", "walking": "걷", "reading": "읽 독서하", "dancing": "춤추", "drinking": "마시", "swimming": "헤엄치", "singing": "노래하"}.items()}
_STEMS = {stem for stems in _VERBS.values() for stem in stems} | set("나여파미드도부보쓰타쉬사하오가주지끼피치")


_OTHER_NOUN = set("사나도부가")   # 사기 is a scam, 도기 pottery
_OPINION = {"귀여운", "귀엽게", "예쁜", "예쁘게", "멋진", "멋있는"}   # nothing one could draw; 귀여운 is a keyword of thumb sucking
# "바다를 보지 않는": what is not done, with its object. Its words must not be read by themselves (보지, 자지; the hat of "모자를 쓰지 않은").
_NOT = re.compile(r"(?:(?<!\S)\S+(?:을|를|에|은|는|도|이|가)\s+)?(?<!\S)(\S*지)(?:는|도|를)?\s+((?:않|못\s?하|못\s?한)\S*|말고|말아\S*|말라\S*|마|마라|마세요)(?!\S)")


def _verb(word: str) -> tuple[bool, str]:
    """(whether this is a verb in the form of 노는 or 놀고, its tag if the word alone has one)."""
    stem = word[:-1] if len(word) > 1 and word[-1] in "는고" else ""
    if stem not in _STEMS or word[-1] == "고" and not any(stem in stems for stems in _VERBS.values()):   # "보고", "사고" are nouns too
        return False, ""
    return True, next((tag for tag, stems in _VERBS.items() if stem in stems), "")


def _own(phrase: str) -> str:
    """The tag of the verb that a phrase of several words ends with: "물 마시는", "물 마시기" -> drinking."""
    *before, last = phrase.split() or [""]
    return next((tag for tag, stems in _VERBS.items() if last[:-1] in stems), "") if before and last[-1:] in {"는", "고", "기"} else ""


def _bare(word: str) -> str:
    end = next((end for end in _PARTICLES if word.endswith(end) and len(word) > len(end)), "")
    return word[:-len(end)] if end else word


def _korean_tags(context: Any, source: Any, word: str, knows: Any, exact: bool = False) -> list[str]:
    """Tags that really mean this Korean wish, best first. The dictionary's search also answers with whatever comes near ("겨드랑이 벌리기":
    open mouth; "책 꺼내기": breasts out), so every word of the wish has to be in the tag's Korean names or description.
    `exact`: only a tag with exactly this name."""
    from core.agent_characters import _korean
    if word in _OPINION:
        return []
    parts = [_bare(part) for part in word.split()]
    denied = f"{found[1]} {found[2][0]}" if (found := _NOT.search(word)) else ""

    def said(part: str, about: str) -> bool:
        """A verb is there in another form (끼기: 팔짱을 낀). A noun of one syllable has to begin a short word: "비" is not in "이비스"."""
        if len(part) > 1 and part.endswith("기"):
            return unicodedata.normalize("NFD", part[:-1]) in unicodedata.normalize("NFD", about)
        return bool(re.search(rf"(?<!\w){part}(\w|{'|'.join(_PARTICLES)})?(?!\w)", about)) if len(part) == 1 else part in about
    for rows in _korean(context, source, word, 30):
        named, covering = [], []
        for tag, posts in rows:
            entry = (context.kr_tags_raw or {}).get(tag) or (context.kr_tags_raw or {}).get(tag.replace("_", " ")) or {}
            names = [re.sub(r"[<>\[\]\s]", "", name) for name in str(entry.get("_kw_lower") or entry.get("keywords_kr") or "").split(",")]
            if not knows(tag):
                continue
            if word.replace(" ", "") in names:
                named.append((names.count(word.replace(" ", "")) < 2, tag, posts))
            elif not exact and len(parts) > 1 and posts >= RARE and not _OPINION.intersection(parts):   # one word alone: only a tag of that name; "로시" is not russia (로시야)
                about = f"{' '.join(names)} {entry.get('_kw_lower') or ''} {entry.get('description') or ''}".replace("마시멜로", "")   # drinking (마시는) is no marshmallow
                if denied in about and all(said(part, about) for part in parts):
                    covering.append((tag, posts))
        if named or covering:   # a name given twice, as group and as name, is the tag's own: 숲 is forest before nature
            called = [(tag, posts) for _, tag, posts in sorted(named, key=lambda row: row[0])]
            found = [*called, *covering]
            posts = dict(found)

            def usual(rows: list[tuple[str, int]]) -> str:   # not a rare one while a usual one also says it
                return next((tag for tag, count in rows if count * 10 >= max(count for _, count in rows)), "")
            first, near = usual(called), usual(covering)
            if not first or near and posts[near] >= 50 * posts[first]:   # "한 팔 들기": arm up, not arm above head
                first = near
            if (own := _own(word)) and first != own and dict(rows).get(own, 0) >= 50 * posts[first]:   # "물 마시기" is not only at a fountain
                return []
            others = [tag for tag, _ in found if tag != first]
            return [tag.replace("_", " ") for tag in (first, *(tag for tag in others if posts[tag] * 50 >= posts[first]))]
    return []


def _people_tag(word: str) -> str:
    """"여자아이" -> 1girl, "여자아이 두 명" -> 2girls, anything else -> nothing."""
    if word in _HEADS:
        return "1" + _HEADS[word]
    if (people := _PEOPLE.fullmatch(word)) and people[1] in _HEADS:
        number = _NUMBERS.get(people[2], people[2])
        return number + _HEADS[people[1]] + ("s" if number != "1" else "")
    return ""


def _korean_parts(context: Any, source: Any, text: str, knows: Any, left: list[str] | None = None) -> list[str]:
    """Tags for the parts of a Korean wish that has no tag as a whole: "비 오는 거리" -> rain, street. `left` gets the words that none of them says."""
    words, at, found = text.split(), 0, []
    text, denied = " ".join(words), set()
    for match in _NOT.finditer(text):
        denied |= set(range(text[:match.start()].count(" "), text[:match.end()].count(" ") + 1))
    while at < len(words):
        for end in range(next((n for n in range(at, len(words)) if n in denied), len(words)), at, -1):
            part = " ".join([*words[at:end - 1], _bare(words[end - 1])])
            if set(map(_bare, part.split())) <= _VAGUE or part == text:
                continue
            plain = " ".join(words[at:end])
            is_verb, alone = _verb(plain)
            if alone and knows(alone):
                found.append(alone)
                at = end
                break
            verb = plain[:-1] + "기" if len(words[end - 1]) > 1 and plain.endswith("는") and words[end - 1][:-1] not in _OTHER_NOUN else ""   # "책 읽는" -> 책 읽기
            whole = "" if plain.endswith(("에서", "으로")) else plain   # 고양이, 사과, 파도 only look like a noun with a particle
            wishes = [wish for wish in dict.fromkeys((*(() if is_verb else (part, whole)), verb)) if wish and not _LIGHT.search(wish)]
            tags = [tag] if (tag := _people_tag(plain) or _people_tag(part)) else next(filter(None, (
                _korean_tags(context, source, wish, knows, exact=" " not in wish or not wish.endswith("기")) for wish in wishes)), [])
            if tags:
                found.append(tags[0])
                at = end
                break
        else:
            if left is not None and (at in denied or not (_bare(words[at]) in _VAGUE or words[at] in _OPINION or _LIGHT.fullmatch(words[at]))):
                left.append(words[at])
            at += 1
    return list(dict.fromkeys(found))


# English and then a colon or a quotation mark before the first Korean letter: what is written or said in the picture.
_WRITTEN_IN = re.compile(r"[^가-힣]*[A-Za-z][^가-힣]*[:\"“「『][^가-힣]*[가-힣]", re.DOTALL)


def _terms(text: str) -> list[str]:
    """Like _split, but Korean words in quotation marks stay together: `korean text: "안녕, 잘 지내?"`."""
    out, open_ = [], []
    for term in _split(text):
        open_.append(term)
        whole = ", ".join(open_)
        if whole.count('"') % 2 == 0 and whole.count("“") <= whole.count("”"):
            out += [whole] if _WRITTEN_IN.match(whole) else open_
            open_ = []
    return [*out, *open_]


def _scene_terms(text: str):
    for term in _terms(text):
        if not re.search("[가-힣]", term):
            yield term, (), False
            continue
        if _WRITTEN_IN.match(term):
            yield term, (term,), False
            continue
        from core.agent_korean import segments
        pieces = list(segments(term))
        for piece, meanings in pieces:
            yield piece, meanings, len(pieces) > 1


def read_words(context: Any, source: Any, text: str, knows: Any, ratings: str = "g") -> list[dict[str, Any]]:
    """What each entry of the user's words means: {said, tag, or: other tags it can mean, phrase: to be written as it is, parts: tags in it}.
    Neither a tag nor a phrase: a Korean entry the dictionary does not know."""
    out = []
    for term, meanings, beside_idiom in _scene_terms(text):
        if meanings:
            for meaning in meanings:
                tag = meaning if knows(meaning) else ""
                out.append({"said": term, "tag": tag, "phrase": "" if tag else meaning, "or": [], "parts": []})
            continue
        word = _plain(term)
        word = _people_tag(word) or word
        if not word:
            continue
        # Agents often collapse two filters into an English weather phrase.
        # Retain a real compound tag when present. Only split known outdoor places.
        weather = re.fullmatch(r"(rainy|snowy|windy) (street|city|alley|beach|park|forest|road|village)", word)
        if weather and not knows(word) and knows(weather[1][:-1]) and knows(weather[2]):
            for tag in (weather[1][:-1], weather[2]):
                out.append({"said": term, "tag": tag, "phrase": "", "or": [], "parts": []})
            continue
        row: dict[str, Any] = {"said": term, "tag": "", "or": [], "phrase": "", "parts": []}
        out.append(row)
        if not word.isascii():
            # A fragment of an idiom is not a name request (메이드 -> maid, not a named maid, 하루 -> not an artist).
            def general(tag: str) -> bool:
                raw = getattr(context, "kr_tags_raw", None) or {}
                info = raw.get(tag) or raw.get(tag.replace("_", " ")) or {}
                return info.get("_cat") not in {"artist", "character", "copyright"} and knows(tag)

            accepted = general if beside_idiom else knows
            if re.match(r"개\s+같이(?:\s|$)", word):
                word = word.replace("개 같이", "개같이", 1)
            tags = [alone] if (alone := _verb(word)[1]) and knows(alone) else _korean_tags(context, source, word, accepted)
            if not tags:
                if re.search("[가-힣]", word):
                    from core import agent_korean
                    if hints := agent_korean.hints(word, ratings):
                        row["hints"] = hints
                        literal = agent_korean.literal(word, hints)
                        if literal and knows(literal):
                            row["tag"] = literal
                            continue
                        if literal and word == "불멍":
                            row["phrase"] = literal
                            continue
                row["parts"] = _korean_parts(context, source, word, general if row.get("hints") else accepted, left := [])
                row["left"] = left
                continue
            word, *others = tags
            row["or"] = others[:3]
        elif not knows(word) and 1 < len(parts := word.split()) < 6:   # "back to back", "one piece swimsuit": tags with hyphens
            spelled = (parts[0] + "".join(map("".join, zip(gaps, parts[1:]))) for gaps in itertools.product(" -", repeat=len(parts) - 1))
            word = next(filter(knows, spelled), word)
        if knows(word):
            row["tag"] = word
            continue
        row["phrase"] = word   # "reading book": the words themselves may be tags
        words, at = word.split(), 0
        while at < len(words):
            end = next((end for end in range(len(words), at, -1) if (part := " ".join(words[at:end])) != word
                        and part not in _LITTLE_WORDS and part not in _HEADS and knows(part)), at)
            if end > at:
                row["parts"].append(" ".join(words[at:end]))
            at = max(end, at + 1)
    return out


def still_wished(phrases: list[str], exclude: str) -> list[str]:
    """Without the ones that say something the user has left out since."""
    out = [term.strip().lstrip("*").strip().lower() for term in exclude.split(",") if term.strip()]
    return [phrase for phrase in phrases if not any(f" {term} " in f" {phrase.lower()} " for term in out)]


def _wishes(context: Any, source: Any, args: Any, knows: Any) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    """(tags to look for, wishes to write as they are, words not understood) from the scene."""
    read = read_words(context, source, args.scene, knows, getattr(args, "ratings", "g"))
    search, parts = [row["tag"] for row in read if row["tag"]], [part for row in read for part in row["parts"]]
    write = [*still_wished(getattr(args, "phrases", None) or [], getattr(args, "exclude", "") or ""), *(row["phrase"] for row in read if row["phrase"])]
    lost = [row for row in read if not row["tag"] and not row["phrase"] and (not row["parts"] or row.get("left"))]
    # What was said comes before what was only read out of a phrase.
    return list(dict.fromkeys([*search, *parts])), list(dict.fromkeys(write)), lost


def _from_event_map(context: Any, source: Any, args: Any, people: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    from core.event_map.draft import EventMapDraft
    service, status, standing = agent_explore.event_map_service(context, source, args)
    index = service.index()
    search, write, lost = _wishes(context, source, args, lambda tag: index.resolve(tag) is not None)
    crowd = head_count(people) or [tag for tag in [*search, *write] if _COUNTED.fullmatch(tag)]
    persons = draft_people(args, crowd, status)
    engine, state = agent_explore._conditions(service, SimpleNamespace(include=args.include, exclude=args.exclude, ratings=args.ratings, persons=persons, people=getattr(args, "people", None)))
    assert isinstance(engine, EventMapDraft)
    given = [chip["text"] for chip in state["include"]]   # --from: what the user already narrowed down to, however few posts that are
    used, missing = list(given), []
    for tag in dict.fromkeys([*crowd, *search]):
        found = engine.check("include", "*" + tag, state=state)
        if found["kind"] == "chip" and (tag in crowd or found["count_after"] >= max(ENOUGH, args.count)
                                        or engine.count(state) < ENOUGH):
            state["include"].append({"id": f"c{len(state['include']) + len(state['exclude']) + 1}", "text": found["text"], "exact": True})
            used.append(tag)
        elif tag in crowd and tag not in used:
            raise ComposeError("no_matches", "No matching Draft post for the requested cast", {"tags": crowd, "persons": persons})
        elif found.get("reason") != "duplicate":
            missing.append(tag)
    missing = _said(missing, write)
    extra = _extra(missing, write, lost, used)
    from core import agent_draft
    total = engine.count(state)
    rows = agent_draft.draw(engine, state, args.count, [*extra, *used], getattr(args, "depth", None) or agent_draft.DEFAULT_DEPTH,
                            getattr(args, "draft_recent", ()))
    record = _record("event map", total, used, missing, standing)
    record.update(method="draft", persons=state["tags"]["persons"])
    if getattr(args, "people", None):
        record["people"] = args.people
    rare = [tag for tag in missing if (counts := service.rating_counts(tag)) and sum(counts.values())
            and sum(counts.get(letter, 0) for letter in args.ratings) * 5 < sum(counts.values())]
    if rare and not args.ratings_given:
        record["ratings_note"] = f"{', '.join(rare)}: rare on posts rated {args.ratings}. If the user wants another rating, pass it as ratings"
    return rows, record, extra


def _said(missing: list[str], write: list[str]) -> list[str]:
    """Without what a phrase that is written anyway already says."""
    return [tag for tag in missing if not any(f" {tag} " in f" {phrase} " for phrase in write)]


def _from_archive(context: Any, source: Any, args: Any, people: list[dict[str, Any]], *, named: bool = False
                  ) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    """The app's search. `named`: posts of the named characters themselves."""
    from core.agent_tags import prepare
    prepare(context, source)
    counts = agent_explore._tag_posts(source.project_root)
    search, write, lost = _wishes(context, source, args, lambda tag: tag in counts or tag.replace(" ", "_") in counts)
    first = head_count(people) or [tag for tag in search if _COUNTED.fullmatch(tag)]
    fixed = [_plain(row["name"]) for row in people] if named else []
    trying = [tag for tag in dict.fromkeys([*first, *search])][:16]
    while True:
        query = ", ".join("*" + tag for tag in [*fixed, *trying])
        matches, dataset, _ = agent_explore.match_archive(source, SimpleNamespace(**{**vars(args), "query": query}))
        if matches.total >= max(ENOUGH, args.count) or len(trying) <= len(first) or named:
            break
        trying = trying[:max(len(first), len(trying) - 1 if len(trying) <= 3 else len(trying) * 2 // 3)]
    if not matches.total:
        raise ComposeError("no_matches", "No post fits", {"query": query, "ratings": args.ratings})
    rows = []
    posts = [agent_explore._post(matches.row(position), "image_width", "image_height") for position in matches.pick(random.Random(random.getrandbits(64)), min(matches.total, args.count + 5))]
    posts.sort(key=lambda post: len(_split(post.get("general", ""))) < 12)   # a post with hardly any tags says nothing about a scene
    if getattr(args, "sized_posts", False):
        posts.sort(key=lambda post: int(float(post.get("image_width") or 0)) <= 0)   # a few posts of the archive have no size
    posts = (posts * args.count)[:args.count]
    for post in posts:
        rows.append({"general": post.get("general", ""), "event_map_combo": True, "draft_protected": list(trying), "draft_extra": "",
                     "rating": post.get("rating", "g")[:1], **{key: post[key] for key in ("image_width", "image_height") if key in post}})
    missing = _said([tag for tag in dict.fromkeys([*first, *search]) if tag not in trying], write)
    return (rows, _record("posts of these characters" if named else "tag archive", matches.total, trying, missing, dataset.get("permanent_exclude", "")),
            _extra(missing, write, lost, trying))


def _record(source: str, total: int, used: list[str], missing: list[str], standing: str) -> dict[str, Any]:
    return {"source": source, "posts": total, "posts_have": used, **({"added_without_a_post": missing} if missing else {}),
            **({"permanent_exclude": standing} if standing else {})}


def _extra(missing: list[str], write: list[str], lost: list[dict[str, Any]], used: list[str]) -> list[str]:
    if lost:
        words = [row["said"] for row in lost]
        hints = {row["said"]: row["hints"] for row in lost if row.get("hints")}
        raise ComposeError("words_not_understood", "No tag was found for: " + ", ".join(words),
                           {"words": words, **({"hints": hints} if hints else {}),
                            "note": "Check the original words with Draft first. Ask if ambiguous. For clear meanings use one English tag or "
                                    "short phrase per entry. If the user described the whole picture, add --no-post (no_post)"})
    return [tag for tag in [*missing, *write] if tag not in used]


def _same_posts(args: Any, posts: list[dict[str, Any]], record: dict[str, Any], extra: list[str]) -> list[dict[str, Any]]:
    """The posts of the preview once more when the scene was only touched up since: an agent has read their tags and chosen what to leave out.
    They stay when they have every tag that is asked for now, and no earlier wish was taken back."""
    before = getattr(args, "shown_posts", None)
    if not before or before["source"] != record["source"] or len(before["posts"]) != len(posts):
        return posts
    now, had = record["posts_have"], before["have"]
    said = [_plain(text) for text in (*now, *extra)]
    kept = all(any(f" {_plain(tag)} " in f" {text} " for text in said) for tag in had)
    new = {_plain(tag) for tag in now} - {_plain(tag) for tag in had}
    if not kept or any(new - {_plain(tag) for tag in _split(post["general"])} for post in before["posts"]):
        return posts
    record["same_post"] = "as in the preview"
    return [{**post, "draft_protected": list(dict.fromkeys([*post["draft_protected"], *now]))} for post in before["posts"]]


def rows(context: Any, source: Any, args: Any, people: list[dict[str, Any]], chosen: dict[str, str], *, apart: bool
         ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(source rows for the prompt pipeline, what the answer says about them). `apart`: characters have prompts of their own."""
    from core.agent_setup import SetupRequired
    way, asked = chosen["prompt_from"], args.scene
    if getattr(args, "depth", None):
        way = "event-map"
    everyone, people = people, distinct(people)
    requested = getattr(args, "people", None)
    if requested and people and requested != len(people):
        raise ComposeError("people_conflict", "People per image and the number of distinct characters disagree",
                           {"people": requested, "characters": len(people)})
    if requested and way == "archive":
        raise ComposeError("invalid_arguments", "--people needs Draft. Use count tags for an archive search")
    names = [row for row in people if row.get("name") and not row.get("asset")]
    if getattr(args, "layout", "") and way == "auto":   # what somebody does on a post ("eating", "looking to the side") would be in every panel
        way = "written"
    described = len([term for term in _split(asked) if not _COUNTED.match(_plain(term))]) >= DESCRIBED and way == "auto" and not (
        args.include or args.from_result or args.persons or requested or getattr(args, "leave_out", "") or getattr(args, "shown_posts", None))
    if no_post := bool(getattr(args, "no_post", False)) or described:   # this picture only: a post would only add what is not the user's
        way = "written"
        # _korean_tags prepares the full dictionary on demand. A direct idiom needs only the tag counts.
        counts = agent_explore._tag_posts(source.project_root)
        search, write, lost = _wishes(context, source, args, lambda tag: tag in counts or tag.replace(" ", "_") in counts)
        said = [_plain(term) for term in _terms(asked) if term.isascii()]   # in the user's order, and nothing read out of a phrase
        asked = ", ".join([*(_plain(term.lstrip("*")) for term in _split(args.include)), *said,
                           *(tag for tag in _extra([], [*search, *write], lost, said) if not any(f" {tag} " in f" {phrase} " for phrase in said))])
    drawn = None
    if post := getattr(args, "picked_post", None):   # the user saw it in the remote; only what they say besides is looked up
        from core.agent_tags import prepare
        prepare(context, source)
        counts = agent_explore._tag_posts(source.project_root)
        search, write, lost = _wishes(context, source, args, lambda tag: tag in counts or tag.replace(" ", "_") in counts)
        drawn = ([{"general": ", ".join(post["tags"]), "event_map_combo": True, "draft_protected": [], "draft_extra": "", "rating": post["rating"]}
                  for _ in range(args.count)], {"source": "the scene the user picked"}, _extra([], [*search, *write], lost, []))
    elif not no_post and (args.include or args.from_result):   # --from a narrowed result: these posts and no others
        drawn = _from_event_map(context, source, args, people)
    elif way == "written":
        if not no_post and (re.search("[가-힣]", asked or "") or getattr(args, "layout", "") and not (asked or "").isascii()):
            counts = agent_explore._tag_posts(source.project_root)
            search, write, lost = _wishes(context, source, args, lambda tag: tag in counts or tag.replace(" ", "_") in counts)
            asked = ", ".join([*search, *_extra([], write, lost, search)])
        tags = list(dict.fromkeys([*head_count(people), *(_plain(term) for term in _split(asked))]))
        counts = [tag for tag in tags if _COUNTED.fullmatch(tag)]
        groups = _people_groups(counts, requested)
        previous = set(agent_explore.split_list(args.persons))
        if previous and groups and previous.isdisjoint(groups):
            raise ComposeError("people_conflict", "The requested people do not match the previous search")
        if not requested and previous:
            requested = next((n for n, values in _GROUPS.items() if previous.issubset(values)), None)
        if not people and requested == 1 and "solo" not in tags:
            tags.insert(0, "solo")
        elif not people and requested and requested > 1 and _total(counts) < requested:
            tags.insert(0, _ENGLISH_NUMBERS[requested - 1] + " people")
        drawn = ([{"general": ", ".join(tags), "event_map_combo": True, "draft_protected": tags, "draft_extra": "", "rating": args.ratings[0]}
                  for _ in range(args.count)], {"source": "as written"}, [])
    elif way in {"auto", "archive"} and names and len(names) == len(people) and not _split(asked) and not (args.persons or requested):
        try:   # nothing but a name: posts of that character have the fitting clothes
            drawn = _from_archive(context, source, args, people, named=True)
            if drawn[1]["posts"] < ENOUGH:
                drawn = None
        except (ComposeError, SetupRequired, OSError):
            drawn = None
    if drawn is None and way == "auto" and getattr(args, "sized_posts", False) and not (args.persons or requested):
        try:   # Auto Res: only the posts of the archive have a size
            drawn = _from_archive(context, source, args, people)
        except (ComposeError, SetupRequired):
            pass
    if drawn is None and way in {"auto", "event-map"}:
        try:
            drawn = _from_event_map(context, source, args, people)
        except SetupRequired:
            if way == "event-map" or args.persons or requested:
                raise
        except (ComposeError, agent_explore.ExploreError) as exc:
            if exc.code != "no_matches" or not people or args.persons or requested or way != "auto":
                raise
            # Sparse or absent cast: use the stated scene instead of a post of the wrong people.
            args.no_post = True
            rows_out, info = rows(context, source, args, everyone, chosen, apart=apart)
            info["made_from"]["why"] = "No Draft post fits the cast. Used the requested scene and people alone"
            return rows_out, info
    if drawn is None:
        drawn = _from_archive(context, source, args, people)
    posts, record, extra = drawn
    if described and record["source"] == "as written":
        record["why"] = (f"The scene names {DESCRIBED} or more things, so nothing was taken from a random post. If the user wants a post all the same: "
                         "options set prompt_from draft")
    elif record.get("posts_have") is not None:
        posts = _same_posts(args, posts, record, extra)
        args.drawn_posts = {"source": record["source"], "have": list(record["posts_have"]), "posts": [dict(post) for post in posts]}
    extra = list(dict.fromkeys([*extra, *(getattr(args, "picked_tags", None) or [])]))
    own = record["source"] == "posts of these characters"
    shows = getattr(args, "shows", None)   # what the user's reference pictures decide (agent_references)
    dressed = any(is_garment(tag) for tag in extra) or bool(shows and shows.clothes)   # a swimsuit was wished for, and the post shows a dress
    clean = chosen["strip_looks"] == "always" or (chosen["strip_looks"] == "auto" and bool(people or shows and shows.person))
    flat = any({"flat chest", "small breasts"} & {_plain(tag) for tag in _split(row["prompt"])} for row in people)
    gone: dict[str, None] = {}
    together = sum(row["gender"] != "object" for row in people) > 1
    borrowed = way != "written" and not getattr(args, "picked_post", None)   # the user saw a picked one
    beside: dict[str, None] = {}
    unwanted = {_plain(tag) for tag in _split(getattr(args, "leave_out", "") or "")}
    if record.get("method") == "draft":
        from core.agent_draft import filter_boost
        omitted = unwanted | {_plain(tag.lstrip("*")) for tag in _split(args.exclude)}
        if omitted:
            filter_boost(context, sorted(omitted))
    if not apart:
        extra = [*(in_main(row) for row in everyone), *extra]
    if layout := getattr(args, "layout", ""):
        extra = [layout, *extra]
    for post in posts:
        if (clean or dressed) and way != "written":
            wanted = {_plain(tag) for tag in post["draft_protected"]}
            tags = [tag for tag in _split(post["general"])]
            looks = [tag for tag in tags if clean and _plain(tag) not in wanted and (
                is_look(tag, flat=flat, own=own) or not own and is_worn_colour(tag))]
            clothes = [tag for tag in tags if dressed and _plain(tag) not in wanted and tag not in looks and is_garment(tag)]
            gone.update(dict.fromkeys(looks))
            post["general"] = ", ".join(tag for tag in tags if tag not in looks and tag not in clothes)
        if borrowed:
            wanted = {_plain(tag) for tag in post["draft_protected"]}
            asked_words = {word for text in (*wanted, *extra, *(row["prompt"] for row in everyone)) for word in re.findall(r"\w+", _plain(text))}
            tags = _split(post["general"])
            out = [tag for tag in tags if _plain(tag) not in wanted and (_plain(tag) in unwanted or is_beside(tag, asked_words, together=together))]
            beside.update(dict.fromkeys(out))
            post["general"] = ", ".join(tag for tag in tags if tag not in out)
            if len(posts) == 1:
                record["from_the_post"] = [tag for tag in _split(post["general"]) if _plain(tag) not in wanted and not _COUNTED.match(_plain(tag))
                                           and not tag.startswith("rating:")][:60]
        post["draft_extra"] = ", ".join(extra)
    if beside:
        record["not_asked_taken_out"] = list(beside)[:30]
    if gone:
        record["looks_taken_out"] = list(gone)[:30]
    return posts, {"made_from": record, "matched_rows": record.get("posts")}
