"""generate/random --scene: the agent says what the user wants, this makes the prompt.

Agents, small ones above all, write a tag list from memory when they are asked for an image. So the work is done here:
a real post with the wished tags is drawn (event map, as in the app's Draft Mode, or the tag archive), the looks of the
person on that post are taken out when the user named a character, the named characters get their own prompts from the
character data, and the preset's pipeline does the rest. The user's standing choices are kept in the session (`options`).
"""
from __future__ import annotations

import difflib
import random
import re
from types import SimpleNamespace
from typing import Any

from core import agent_explore
from core.agent_pictures import CharacterThumbs, PictureError
SHOWN = 6         # characters to choose from, for one name

# name -> (what it decides, {value: meaning}); the first value is the default
OPTIONS: dict[str, tuple[str, dict[str, str]]] = {
    "prompt_from": ("Where the prompt of a scene comes from", {
        "auto": "a real post with the wished tags: the event map, or the tag archive when there is no event map",
        "event-map": "only the event map (Draft Mode's data)", "archive": "only the tag archive (the app's search)",
        "written": "only the wished tags, with the preset's own parts"}),
    "characters_in": ("Where a named character goes", {
        "auto": "a character prompt of its own where the model has them (NovelAI V4 and later), else the main prompt",
        "main": "always the main prompt"}),
    "strip_looks": ("Taking the looks of the person on the source post out (hair, eyes, body, species, headwear)", {
        "auto": "when a character was named", "always": "for every scene", "preset": "never here; only what the preset removes"}),
}
ENOUGH = 12       # posts a condition has to leave, so that repeated calls do not give the same picture
_HEADS = {"girl": "girl", "1girl": "girl", "boy": "boy", "1boy": "boy", "other": "other", "1other": "other", "woman": "girl", "man": "boy",
          "소녀": "girl", "여자": "girl", "여자아이": "girl", "여성": "girl", "소년": "boy", "남자": "boy", "남자아이": "boy", "남성": "boy"}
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
        keep_options(session, {args.name: args.value})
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

    def person(self, text: str) -> dict[str, Any]:
        """{prompt, gender, name?} for one entry: a name, a number of the last list, a name with wishes, or a description."""
        terms = [term for term in _split(text) if _plain(term)]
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
        tags = _split(self.store._prompt(work, name))
        changed = []
        for wish in dict.fromkeys(wishes):
            if wish in {_plain(tag) for tag in tags}:
                continue
            if (part := _part(wish)) in _ONE_OF:   # black hair instead of the usual grey hair, not both
                gone = [tag for tag in tags if _part(_plain(tag)) == part]
                changed += [f"{_plain(tag)} -> {wish}" for tag in gone]
                tags = [tag for tag in tags if tag not in gone]
            tags.append(wish)
        row = {"prompt": ", ".join(tags), "gender": service.prompt_head(service._get_character(work, name)), "name": name, "work": work,
               "from": "character data"}
        return {**row, "changed": changed} if changed else row


def cast(context: Any, source: Any, args: Any, session: Any) -> list[dict[str, Any]]:
    """The people of this request; `asset:` ones are ready already (agent_pictures.prompt_characters)."""
    rows = list(getattr(args, "characters", None) or [])
    wanted = [] if getattr(args, "scene", None) is None else [term for term in _split(args.scene) if not _COUNTED.match(_plain(term))]
    if not rows and not wanted:
        return []
    if args.scene is not None and rows and all(_plain(term) in _HEADS or _plain(term) == "solo" for row in rows for term in _split(row["prompt"])):
        # "girl" names nobody: the post may bring its own person
        args.scene = ", ".join([*head_count([{"gender": _HEADS.get(_plain(_split(row["prompt"])[0]), "girl")} for row in rows]), args.scene])
        return []
    who = Cast(context, source, args.mode, session)
    out, unclear, again = [], [], []
    for row in rows:
        try:
            out.append({**row, "gender": _HEADS.get(_plain(_split(row["prompt"])[0]), "girl")} if row.get("asset")
                       else {**who.person(row["prompt"]), "negative": row["negative"]})
            changed = [] if row.get("asset") else [term for term in _split(row["prompt"])[1:]]
            again.append(f"asset:{row['asset']}" if row.get("asset") else ", ".join([out[-1]["name"], *changed]) if out[-1].get("name") else row["prompt"])
        except Unclear as exc:
            unclear.append(exc.args)
            again.append(", ".join(["NUMBER", *(term for term in _split(row["prompt"]) if term != exc.args[0])]))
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
        out = [{**who.known(*found, []), "negative": ""} for _, found in named]
        if out:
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


# -- the post --

def _wishes(context: Any, source: Any, args: Any, knows: Any) -> tuple[list[str], list[str], list[str]]:
    """(tags to look for, wishes to write as they are, words not understood) from the scene."""
    from core.agent_characters import _korean, _usual
    search, parts, write, lost = [], [], [], []
    for term in _split(args.scene):
        word = _plain(term)
        if word in _HEADS:
            word = "1" + _HEADS[word]
        if not word:
            continue
        if not word.isascii():
            rows = next((rows for rows in ([row for row in rows if knows(row[0])] for rows in _korean(context, source, word)) if rows), [])
            if not rows:
                lost.append(term)
                continue
            word = _usual(rows)[0].replace("_", " ")
        if knows(word):
            search.append(word)
            continue
        write.append(word)   # "reading book": the words themselves may be tags
        words, at = word.split(), 0
        while at < len(words):
            end = next((end for end in range(len(words), at, -1) if (part := " ".join(words[at:end])) != word
                        and part not in _LITTLE_WORDS and part not in _HEADS and knows(part)), at)
            if end > at:
                parts.append(" ".join(words[at:end]))
            at = max(end, at + 1)
    # What was said comes before what was only read out of a phrase.
    return list(dict.fromkeys([*search, *parts])), list(dict.fromkeys(write)), lost


def _from_event_map(context: Any, source: Any, args: Any, people: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    from core.event_map.draft import EventMapDraft
    service, _, standing = agent_explore.event_map_service(context, source, args)
    index = service.index()
    search, write, lost = _wishes(context, source, args, lambda tag: index.resolve(tag) is not None)
    engine, state = agent_explore._conditions(service, SimpleNamespace(include="", exclude=args.exclude, ratings=args.ratings, persons=args.persons))
    assert isinstance(engine, EventMapDraft)
    used, missing = [], []
    for tag in dict.fromkeys([*head_count(people), *search]):
        found = engine.check("include", "*" + tag, state=state)
        if found["kind"] == "chip" and found["count_after"] >= max(ENOUGH, args.count):
            state["include"].append({"id": f"c{len(state['include']) + len(state['exclude']) + 1}", "text": found["text"], "exact": True})
            used.append(tag)
        elif found.get("reason") != "duplicate":
            missing.append(tag)
    rows, total = agent_explore.rows_of(engine, state, args.count), engine.count(state)
    missing = _said(missing, write)
    record = _record("event map", total, used, missing, standing)
    rare = [tag for tag in missing if (counts := service.rating_counts(tag)) and sum(counts.values())
            and sum(counts.get(letter, 0) for letter in args.ratings) * 5 < sum(counts.values())]
    if rare and not args.ratings_given:
        record["ratings_note"] = f"{', '.join(rare)}: rare on posts rated {args.ratings}. If the user wants another rating, pass it as ratings"
    return rows, record, _extra(missing, write, lost, used)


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
    first = head_count(people)
    fixed = [_plain(row["name"]) for row in people] if named else []
    trying = [tag for tag in dict.fromkeys([*first, *search])][:16]
    while True:
        query = ", ".join("*" + tag for tag in [*fixed, *trying])
        matches, dataset, _ = agent_explore.match_archive(source, SimpleNamespace(**{**vars(args), "query": query}))
        if matches.total >= max(ENOUGH, args.count) or not trying or named:
            break
        trying = trying[:-1] if len(trying) <= 3 else trying[:len(trying) * 2 // 3]   # what was said first matters most
    if not matches.total:
        raise ComposeError("no_matches", "No post fits", {"query": query, "ratings": args.ratings})
    rows = []
    posts = [agent_explore._post(matches.row(position)) for position in matches.pick(random.Random(random.getrandbits(64)), min(matches.total, args.count + 5))]
    posts.sort(key=lambda post: len(_split(post.get("general", ""))) < 12)   # a post with hardly any tags says nothing about a scene
    posts = (posts * args.count)[:args.count]
    for post in posts:
        rows.append({"general": post.get("general", ""), "event_map_combo": True, "draft_protected": list(trying), "draft_extra": "",
                     "rating": post.get("rating", "g")[:1]})
    missing = _said([tag for tag in dict.fromkeys([*first, *search]) if tag not in trying], write)
    return (rows, _record("posts of these characters" if named else "tag archive", matches.total, trying, missing, dataset.get("permanent_exclude", "")),
            _extra(missing, write, lost, trying))


def _record(source: str, total: int, used: list[str], missing: list[str], standing: str) -> dict[str, Any]:
    return {"source": source, "posts": total, "posts_have": used, **({"added_without_a_post": missing} if missing else {}),
            **({"permanent_exclude": standing} if standing else {})}


def _extra(missing: list[str], write: list[str], lost: list[str], used: list[str]) -> list[str]:
    if lost:
        raise ComposeError("words_not_understood", "No tag was found for: " + ", ".join(lost),
                           {"words": lost, "note": "Write these as English tags, one thing per tag, and call this again"})
    return [tag for tag in [*missing, *write] if tag not in used]


def rows(context: Any, source: Any, args: Any, people: list[dict[str, Any]], chosen: dict[str, str], *, apart: bool
         ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(source rows for the prompt pipeline, what the answer says about them). `apart`: characters have prompts of their own."""
    from core.agent_setup import SetupRequired
    way, asked = chosen["prompt_from"], args.scene
    names = [row for row in people if row.get("name") and not row.get("asset")]
    drawn = None
    if way == "written":
        tags = list(dict.fromkeys([*head_count(people), *(_plain(term) for term in _split(asked))]))
        drawn = ([{"general": ", ".join(tags), "event_map_combo": True, "draft_protected": tags, "draft_extra": "", "rating": args.ratings[0]}
                  for _ in range(args.count)], {"source": "as written"}, [])
    elif way in {"auto", "archive"} and names and len(names) == len(people) and not _split(asked) and not args.persons:
        try:   # nothing but a name: posts of that character have the fitting clothes
            drawn = _from_archive(context, source, args, people, named=True)
            if drawn[1]["posts"] < ENOUGH:
                drawn = None
        except (ComposeError, SetupRequired, OSError):
            drawn = None
    if drawn is None and way in {"auto", "event-map"}:
        try:
            drawn = _from_event_map(context, source, args, people)
        except SetupRequired:
            if way == "event-map":
                raise
    if drawn is None:
        drawn = _from_archive(context, source, args, people)
    posts, record, extra = drawn
    own = record["source"] == "posts of these characters"
    dressed = any(is_garment(tag) for tag in extra)   # a swimsuit was wished for, and the post shows a dress
    clean = chosen["strip_looks"] == "always" or (chosen["strip_looks"] == "auto" and bool(people))
    flat = any({"flat chest", "small breasts"} & {_plain(tag) for tag in _split(row["prompt"])} for row in people)
    gone: dict[str, None] = {}
    if not apart:
        extra = [*(in_main(row) for row in people), *extra]
    for post in posts:
        if (clean or dressed) and way != "written":
            wanted = {_plain(tag) for tag in post["draft_protected"]}
            tags = [tag for tag in _split(post["general"])]
            looks = [tag for tag in tags if clean and _plain(tag) not in wanted and is_look(tag, flat=flat, own=own)]
            clothes = [tag for tag in tags if dressed and _plain(tag) not in wanted and tag not in looks and is_garment(tag)]
            gone.update(dict.fromkeys(looks))
            post["general"] = ", ".join(tag for tag in tags if tag not in looks and tag not in clothes)
        post["draft_extra"] = ", ".join(extra)
    if gone:
        record["looks_taken_out"] = list(gone)[:30]
    return posts, {"made_from": record, "matched_rows": record.get("posts")}
