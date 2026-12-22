"""Known characters by looks, work or name for the Agent CLI: the trait search of the app's Characters window.

The app's bundled character data decides what a character looks like (tags on many of their posts), so an answer is a
list of characters with counts, not whoever happens to be on a few sample posts.
"""
from __future__ import annotations

import difflib
import re
from typing import Any

from core import agent_sheet
from core.agent_pictures import CharacterThumbs, PictureError

PACK = "character_pack"


class CharacterError(PictureError):
    pass


def add_command(commands: Any) -> None:
    sub = commands.add_parser("characters", help="What a character looks like, and which characters have these looks or are in "
                              "this work: use it for every question about characters")
    sub.add_argument("query", nargs="?", default="", help="Comma list, all must hold (English or Korean): looks such as 'blonde hair, small breasts', "
                     "works such as 'blue archive', or part of a name")
    sub.add_argument("--exclude", default="", help="Comma list of looks or works to leave out")
    sub.add_argument("--gender", choices=("girl", "boy", "other"))
    sub.add_argument("--page", action="store_true", help="Also open all of them as pictures in the user's browser, where they can choose some: when "
                                                         "they want to look through many. A few are in the answer's `picture` for the chat")
    sub.add_argument("--picked", action="store_true", help="What the user chose on that page (waits up to 90 seconds for it)")
    sub.add_argument("--no-open", action="store_true", help="--page: only give the address, open no browser")
    sub.add_argument("--limit", type=int, default=20)
    sub.add_argument("--offset", type=int, default=0)


# People write "분홍머리", the dictionary has "분홍 머리".
_ENDINGS = ("머리카락", "머리", "눈동자", "눈", "가슴", "귀", "꼬리", "피부", "뿔", "날개")
_NEAR = 15   # further down a dictionary answer only mentions the word somewhere in its description


def _korean(context: Any, source: Any, word: str) -> list[list[tuple[str, int]]]:
    """Dictionary answers (tag, posts), best first, for each way to write the word."""
    from app.backend.server.autocomplete_commands import search_kr_tags
    from core import agent_tags
    agent_tags.prepare(context, source)
    spelled = [word] + [f"{word[:-len(end)]} {end}" for end in _ENDINGS if " " not in word and word.endswith(end) and word != end]
    return [[(str(row.get("tag") or ""), int(row.get("count") or 0)) for row in search_kr_tags(context, text, limit=_NEAR)] for text in spelled]


def _usual(rows: list[tuple[str, int]]) -> list[str]:
    """The first one that is not rare beside the others: "금발" is `blonde hair` (3,372), not `gyaruo` (1), and `small breasts`
    stays before the more frequent `large breasts` whose description only compares with it."""
    rows = rows[:4]
    most = max((count for _, count in rows), default=0)
    first = next((index for index, (_, count) in enumerate(rows) if count * 10 >= most), 0)
    return [tag for tag, _ in rows[first:first + 1] + rows[:first] + rows[first + 1:]]


class _Words:
    """What each word of the query means in this data: a look, a work, or part of a name."""

    def __init__(self, context: Any, source: Any, service: Any):
        self.context, self.source, self.service = context, source, service
        self.looks = service.feature_index()[0]
        self.works = service._work_counts()
        self.korean_works = {" ".join(str(name).split()): service._norm_feature(work) for work, name in service.group_ko().items()}
        self.people = [(service._norm_feature(name), service._norm_feature(work), int(data.get("total_rows") or 0))
                       for work, name, data in service._iter_all_chars()]
        self.names = {name for name, _, _ in self.people}

    def loosely(self, word: str) -> list[str]:
        """Names for "maiden nikke" or "flandre touhou": every word stands in the name or the work. Most pictures first."""
        parts = set(re.findall(r"[a-z0-9]+", word))
        found = [(count, name) for name, work, count in self.people if parts and parts & (own := set(re.findall(r"[a-z0-9]+", name)))
                 and parts <= own | set(re.findall(r"[a-z0-9]+", work))]
        return [name for _, name in sorted(found, reverse=True)]

    def korean(self, word: str) -> tuple[str, str, list[str]] | None:
        answers = [[(self.service._norm_feature(tag), posts) for tag, posts in rows] for rows in _korean(self.context, self.source, word)]
        for rows in answers:
            if tags := _usual([(tag, self.looks[tag]["count"]) for tag, _ in rows if tag in self.looks]):
                return "look", tags[0], tags[1:]
        # "메이드" is above all the tag `maid`: that a few characters are described as maids does not make it their name.
        answers = [rows for rows in answers if rows and max(rows, key=lambda row: row[1])[0] in (self.names | self.works.keys())]
        for kind, known in (("work", self.works), ("name", self.names)):
            for rows in answers:
                if tags := _usual([row for row in rows if row[0] in known]):
                    return kind, tags[0], tags[1:]
        return None

    def read(self, text: str) -> tuple[str, str, list[str]]:
        word = self.service._norm_feature(text.replace("\\", ""))
        if word in self.looks:
            return "look", word, []
        if word in self.works:
            return "work", word, []
        if self.korean_works.get(word) in self.works:
            return "work", self.korean_works[word], []
        if not word.isascii():
            if meant := self.korean(word):
                return meant
        elif any(word in name for name in self.names):
            return "name", word, []
        elif found := self.loosely(word):
            return "name", found[0], found[1:5]
        near = difflib.get_close_matches(word, [*self.looks, *self.works], 5, 0.7) or [
            row["tag"] for row in self.service.feature_suggest(word.split()[-1], limit=5)["rows"]]
        raise CharacterError("tag_not_found", f"The character data has no look, work or name \"{text}\"",
                             {"word": text, "similar": near, "note": "Try the English tag. Tell the user when a wish cannot be searched; do not guess names."})


def find(context: Any, source: Any, args: Any) -> dict[str, Any]:
    if not 1 <= args.limit <= 200 or args.offset < 0:
        raise CharacterError("invalid_arguments", "--limit must be between 1 and 200 and --offset must not be negative")
    from core import agent_cli
    if args.page and agent_cli.JOB is None:
        raise CharacterError("server_unavailable", "The page needs the CLI server; run the command without --page to get the list only")
    asked, left_out = ([word.strip() for word in text.split(",") if word.strip()] for text in (args.query, args.exclude))
    from core.agent_compose import _HEADS
    heads = [word for word in asked if word.lower() in _HEADS or word.lower() == "solo"]   # "1girl" is a gender here, not a look
    asked = [word for word in asked if word not in heads]
    args.gender = args.gender or next((_HEADS[word.lower()] for word in heads if word.lower() in _HEADS), None)
    if not asked and not left_out and not args.gender:
        raise CharacterError("invalid_arguments", "characters needs looks, a work or a name")
    store = CharacterThumbs(source, args.mode)
    service = store.service
    words = _Words(context, source, service)
    read, without = [words.read(word) for word in asked], [words.read(word) for word in left_out]
    if any(kind == "name" for kind, _, _ in without):
        raise CharacterError("invalid_arguments", "--exclude takes looks and works, not names")

    def terms(rows: list[tuple[str, str, list[str]]]) -> list[str]:
        return [("work:" if kind == "work" else "") + tag for kind, tag, _ in rows if kind != "name"]

    names = [tag for kind, tag, _ in read if kind == "name"]
    plan = {"query": ", ".join(names), "include": terms(read), "exclude": terms(without), "genders": [args.gender] if args.gender else None}
    found = listed(service, plan, args.offset, args.limit)
    end = args.offset + args.limit
    people = [{"number": number, **row_of(store, row)} for number, row in enumerate(found["items"], args.offset + 1)]
    out = {**picture_of(source, store, people), "query": args.query, "read_as": [{"word": word, kind: tag, **({"or": others} if others else {})} for word, (kind, tag, others) in zip(asked, read)],
           **({"exclude": [tag for _, tag, _ in without]} if without else {}),
           "total": found["total"], "offset": args.offset, "next_offset": end if end < found["total"] else None,
           **({"about": about(store, best(service, names[0], found["items"]))} if len(names) == 1 and found["items"] and not args.offset else {}),
           "characters": people,
           "order": "most posts first",
           "note": "This is the full answer; no search of posts is needed. The user picks by `number` (it is on the picture too): keep these numbers "
                   "in your answer, also when you leave some out. Check read_as: if a word was taken for something else, ask again "
                   "with one of its \"or\" tags. A look counts when it is usual for the character (the most common breast size, tags on a "
                   "fifth or more of the pictures). posts = pictures this data was made from. prompt = the tags that draw the character. "
                   "Characters the user hid in the app are left out."}
    if args.page:   # taken out again by the server, which makes the page of it (core.agent_character_page)
        out["grid"] = {"folder": str(source.user_root), "mode": args.mode, "plan": plan, "total": found["total"],
                       "read_as": [{"word": word, "tag": tag} for word, (_, tag, _) in zip(asked, read)],
                       "exclude": [tag for _, tag, _ in without], "gender": args.gender}
    elif missing := missing_pack(source):
        out["pictures"] = missing
    return out


def listed(service: Any, plan: dict[str, Any], offset: int, limit: int) -> dict[str, Any]:
    return service.build_list(service.GROUP_ALL, plan["query"], thumb_first=False, include=plan["include"], exclude=plan["exclude"],
                              genders=plan["genders"], offset=offset, limit=limit)


def best(service: Any, name: str, rows: list[dict[str, Any]]) -> tuple[str, str]:
    """The character a name means: the one with exactly this name, or the one with the most pictures."""
    row = next((row for row in rows if service._norm_feature(row["character"]) == name), rows[0])
    return row["group"], row["character"]


def about(store: CharacterThumbs, who: tuple[str, str]) -> dict[str, Any]:
    """One character: looks, clothes and outfits, each with the share of pictures that show it."""
    work, name = who
    data = store.service._get_character(work, name)

    def share(rows: Any, most: int, least: float = 0) -> list[str]:
        rows = sorted(rows or [], key=lambda row: -float(row.get("pct") or 0))
        return [f"{row['tag']} {round(float(row.get('pct') or 0))}%" for row in rows if float(row.get("pct") or 0) >= least][:most]
    looks = share([*(data.get("personal_color") or []), *(data.get("characteristics") or [])], 12)
    outfits = [{"name": str(row.get("label") or "").replace("_", " "), "pictures": int(row.get("rows") or 0), "clothes": share(row.get("attire"), 6, 40)}
               for row in sorted(data.get("alternates") or [], key=lambda row: -int(row.get("rows") or 0))[:8]]
    return {"name": name, "work": work, "work_ko": store.service.group_ko().get(work, ""), "gender": store.service.prompt_head(data),
            "pictures": int(data.get("total_rows") or 0), "looks": looks,
            **({"breasts": sizes} if (sizes := share((data.get("breast_size") or {}).get("distribution"), 2, 10)) else {}),
            "usual_clothes": share(data.get("attire"), 8), **({"outfits": outfits} if outfits else {}), "prompt": store._prompt(work, name),
            "note": "% = share of the pictures that show it"}


def for_search(source: Any, args: Any) -> dict[str, Any]:
    """What `search` adds when its words name a character, or are only looks: its samples cannot answer such questions."""
    terms = [" ".join(term.replace("_", " ").replace("\\", "").lower().split()) for term in args.query.split(",") if term.strip()]
    if not terms or args.parquet or any(term[0] in "*~-" or set(term) & set("{}|") for term in terms):
        return {}
    try:
        store = CharacterThumbs(source, args.mode)
        service = store.service
        for work, name, _ in service._iter_all_chars():
            if service._norm_feature(name) in terms and not service.is_hidden(work, name):
                return {"character": about(store, (work, name)),
                        "about_character": "From the character data; it answers what the character looks like. The samples below are single posts."}
        looks, works = service.feature_index()[0], service._work_counts()
        if not all(term in looks or term in works for term in terms) or not any(term in looks for term in terms):
            return {}
        plan = {"query": "", "include": [term if term in looks else "work:" + term for term in terms], "exclude": None, "genders": None}
        found = listed(service, plan, 0, 8)
        return {"characters_with_these_looks": {"total": found["total"], "first": [row["character"] for row in found["items"]],
                                                "more": ["characters", args.query]}} if found["total"] else {}
    except (OSError, ValueError, KeyError):   # an extra: the search itself is answered in any case
        return {}


def row_of(store: CharacterThumbs, row: dict[str, Any]) -> dict[str, Any]:
    work = row["group"]
    return {"name": row["character"], "work": work, "work_ko": store.service.group_ko().get(work, ""), "gender": row["gender"],
            "posts": row["count"], "has_picture": row["has_thumbnail"], "prompt": store._prompt(work, row["character"])}


def picture_of(source: Any, store: CharacterThumbs, people: list[dict[str, Any]]) -> dict[str, Any]:
    """The first ones as one image for the chat. Comes first in the answer: some agents read only its beginning."""
    if not people:
        return {}
    try:
        rows = []
        for row in people[:agent_sheet.MOST]:
            found = store.picture(row["name"], row["work"]) if row["has_picture"] else None
            rows.append({"picture": found[0] if found else None, "number": row["number"], "name": row["name"],
                         "line": f"{row['work_ko'] or row['work']} · {row['posts']:,}장"})
        path = agent_sheet.make(source.cache_dir, "characters", rows)
    except (OSError, ValueError, KeyError):   # the answer itself does not need it
        return {}
    if path is None:
        return {}
    what = rows[0]["name"] if len(rows) == 1 else f"characters {rows[0]['number']}-{rows[-1]['number']}, with their numbers"
    return {"picture": agent_sheet.shown(path, what, "run the same command with --page")}


def missing_pack(source: Any) -> dict[str, Any] | None:
    from core.agent_pictures import _data_file
    if _data_file(source, "character_preview/character_pack.json"):
        return None
    return {"complete": False, "ask_the_user": False, "run": ["assets", "install", PACK],
            "note": "Only part of the characters has a picture yet. Before showing pictures run this download (about 420 MB, once) "
                    "yourself; no approval is needed, just say that it is running."}
