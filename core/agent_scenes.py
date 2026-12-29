"""`explore`: from the user's words to real posts, in one answer that a small agent can follow.

It reads the words (Korean as it is), narrows the event map by the tags they mean, and shows how to go on: tags those posts also have
(the app's Draft Mode) and their most common scenes (event compression). The result has a short name; `--from r6` goes deeper or
draws from exactly these posts, `--from r6.2` from the second scene. The user's own draft in the app is never touched.
"""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

from core import agent_compose, agent_explore
from core.agent_explore import ExploreError

SCENES = 5
SCENE_TAGS = 5
LEAST = 3          # posts that make a scene
LARGEST = 60       # events looked through for scenes that differ
MOST_TERMS = 16    # of the narrowing engine
_LITTLE = {"a", "an", "the", "of", "on", "in", "at", "to", "with", "and", "or", "own", "another", "other", "up", "down", "out", "from", "by", "for",
           "her", "his", "their", "one", "two", "while", "is", "open", "looking", "holding", "focus", "girl", "boy", "solo"}


def stems(text: str) -> list[str]:
    """Content words of an English phrase in the form tags have them: "fingers spreading the armpit" -> finger, spread, armpit."""
    out = []
    for word in re.findall(r"[a-z]{3,}", text.lower()):
        if word in _LITTLE:
            continue
        for end in ("ing", "es", "s"):
            if word.endswith(end) and len(word) - len(end) >= 4 and not word.endswith("ss"):
                word = word[:-1] if end == "es" and word[-3] not in "sxzh" else word[:-len(end)]
                break
        out.append(word)
    return list(dict.fromkeys(out))


def _related(engine: Any, state: dict[str, Any], words: list[str], limit: int, skip: set[str]) -> list[dict[str, Any]]:
    """Tags on the posts that share a word with what was said, the most telling ones first."""
    found: dict[str, dict[str, Any]] = {}
    for word in words[:6]:
        for row in engine.remaining_tags(state, sort="mix", q=word, limit=8)["items"]:
            if row["tag"] not in skip and re.search(rf"\b{re.escape(word)}", row["tag"]):
                found.setdefault(row["tag"], row)
    return sorted(found.values(), key=lambda row: -row["count"])[:limit]


def _axes(engine: Any, state: dict[str, Any]) -> list[str]:
    """What makes two scenes different: what is done and where. Clothes or things too, when the words were about them."""
    idx, service = engine.service.index(), engine.service
    groups = {service.group_of(tid) for chip in state["include"] if chip["exact"] for tid in idx.resolve_all(chip["text"])}
    return ["action", "scene", *(group for group in ("clothing", "object") if group in groups)]


def scenes(engine: Any, state: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """([{posts, tags it adds}], how they were found): the largest compressed events, without ones that say nothing new. `posts` = all
    posts with these tags, more than the event itself, because `--from r6.2` draws from all of them."""
    from core.event_map import compress
    service = engine.service
    idx = service.index()
    condition = engine._condition(state, idx, service.permanent_block(idx, service.permanent_text()))
    wanted = [tid for chip in state["include"] if chip["exact"] for tid in idx.resolve_all(chip["text"])]
    axes = _axes(engine, state)
    table = compress.event_table(service, idx, condition.rids, cache_key=("agent", engine.condition_id(state)),
                                 groups=[group for group in compress.COMPRESS_GROUPS if group not in axes], wanted=wanted)
    asked, total = {idx.by_id[tid] for tid in wanted}, engine.count(state)
    often = {row["tag"]: row["count"] for row in engine.remaining_tags(state, sort="posts", limit=200)["items"]}
    out, seen = [], set()
    for place in range(min(LARGEST, int(table.reps.size))):
        added = [idx.by_id[tid] for tid in compress.event_tags(idx, int(table.reps[place]), table.drop, wanted)]
        # By its most common tags: with all of them a scene would be one single post.
        added = sorted((tag for tag in added if tag not in asked and often.get(tag, 0) < total), key=lambda tag: -often.get(tag, 0))
        added = added[:min(SCENE_TAGS, MOST_TERMS - len(state["include"]))]
        if added and not set(added) <= seen:
            more = [{"id": f"s{number}", "text": tag, "exact": True} for number, tag in enumerate(added)]
            posts = engine.count({**state, "include": [*state["include"], *more]})
            if posts >= LEAST:
                out.append({"posts": posts, "tags": added})
            seen.update(added)
        if len(out) == SCENES:
            break
    out.sort(key=lambda scene: -scene["posts"])
    return out, {"axes": axes, "different": int(table.reps.size), **({"looked_at": table.used} if table.used < table.rows else {})}


def explore(context: Any, source: Any, args: Any, session: Any) -> dict[str, Any]:
    service, _, standing = agent_explore.event_map_service(context, source, args)
    index = service.index()

    def knows(tag: str) -> bool:
        return index.resolve(tag) is not None
    left_out, kept = [], agent_explore.split_list(getattr(args, "kept_exclude", ""))
    for term in agent_explore.split_list(args.exclude):   # what the user does not want is said in the same words
        excluded = [] if term.startswith("*") or term in kept else agent_compose.read_words(context, source, term, knows, args.ratings)
        left_out.extend(["*" + row["tag"] for row in excluded if row["tag"]] or [term])
    args.exclude = ", ".join(dict.fromkeys(left_out))
    engine, state = agent_explore._conditions(service, args)
    read, phrases = [], agent_compose.still_wished(getattr(args, "phrases", None) or [], args.exclude)
    block = service.permanent_block(index, service.permanent_text())
    words = []
    for word in agent_compose.read_words(context, source, args.query, knows, args.ratings):
        whole = " ".join(word["parts"]).split() == word["phrase"].split()   # "reading book" is two tags and nothing else
        korean = not word["tag"] and not word["phrase"]
        words += [{**word, "tag": part, "phrase": "", "partly": korean} for part in word["parts"]] if word["parts"] and (whole or korean) else [word]
    for word in words:
        said = word["said"]
        hints = {"hints": word["hints"]} if word.get("hints") else {}
        if not word["tag"]:
            read.append({"said": said, "no_tag": True, "words": word["phrase"], **hints,
                         **({} if word["phrase"] else {"do": "If this is a person's name, look the person up and give the name when drawing; "
                                                                     "otherwise say this part as a short English phrase, with `from` this result"})})
            if word["phrase"] and word["phrase"] not in phrases:
                phrases.append(word["phrase"])
            continue
        found = engine.check("include", "*" + word["tag"], state=state)
        row = {"said": said, "tag": word["tag"], **hints, **({"or": word["or"]} if word["or"] else {}),
               **({"only_part": True} if word.get("partly") else {})}
        # A word that would leave a handful of posts is not a condition: it is written into the prompt, and the images stay varied.
        together = int(found.get("count_after") or 0) if found["kind"] == "chip" else 0
        now = engine.count(state)
        if together and (together >= agent_compose.ENOUGH or now < agent_compose.ENOUGH):
            state["include"].append({"id": f"c{len(state['include']) + len(state['exclude']) + 1}", "text": found["text"], "exact": True})
            row["posts_left"] = found["count_after"]
        elif found.get("reason") != "duplicate":
            banned = found.get("reason") == "permanent_excluded" or (
                block is not None and all(block.tags[tid] for tid in index.resolve_all(word["tag"])))   # not looked at when there is no room
            if word["tag"] not in phrases and not banned:
                phrases.append(word["tag"])
            if found.get("reason") in {None, "zero_match"}:
                row["posts_together"] = together
            row["not_used"] = {None: "too few posts together with the others", "zero_match": "no post together with the others", "too_many": "too many conditions",
                               "permanent_excluded": "the app's permanent exclusion removes it"}.get(found.get("reason"), "it cannot be a condition") + (
                                   "" if banned else "; written into the prompt instead")
        read.append(row)
    total = engine.count(state)
    if not total:
        raise ExploreError("no_matches", "No event map post has these ratings and persons", {"ratings": args.ratings})
    used = {chip["text"] for chip in state["include"]}
    for row in read:
        if row.get("no_tag"):
            near = _related(engine, state, stems(row.pop("words") or ""), 6, used)
            row.update({"near": [item["tag"] for item in near]} if near else {})
    related = [row for row in _related(engine, state, [word for tag in used for word in stems(tag)], 3, used) if row["count"] * 30 >= total]
    limit = max(1, args.limit)
    left = engine.remaining_tags(state, sort="mix", limit=limit + 8)
    usual = [row for row in left["items"] if row["tag"] not in used]
    add = list({row["tag"]: {"tag": row["tag"], "posts": row["count"]} for row in [*related, *usual] if row["count"] < total}.values())[:limit]
    different, how = scenes(engine, state) if total > 1 else ([], {})
    counts = engine.rating_counts(state)
    row = {"kind": "event_map", "total": total, "phrases": phrases, "scenes": [scene["tags"] for scene in different], "conditions": {
        "include": ", ".join(("*" if chip["exact"] else "") + chip["text"] for chip in state["include"]), "exclude": args.exclude,
        "ratings": args.ratings, "persons": args.persons, "no_permanent_exclude": args.no_permanent_exclude}}
    row["conditions"] = {key: value for key, value in row["conditions"].items() if value}
    name = keep(session, row)
    out: dict[str, Any] = {"result": name, "read": read, "posts": total, "ratings": args.ratings, "posts_by_rating": counts}
    if not args.ratings_given and total * 5 < sum(counts.values()):
        out["ratings_note"] = f"Most posts with these tags are not rated {args.ratings}. If the user wants another rating, pass it as ratings"
    if state["exclude"]:
        out["left_out"] = {"tags": [chip["text"] for chip in state["exclude"]], "posts_before": engine.count({**state, "exclude": []})}
    if any(row.get("only_part") for row in read):
        out["only_part"] = "No tag says all of what is marked so. If the rest matters, explore a short English phrase for it, with `from` this result"
    if phrases:
        out["written_as_words"] = phrases
        out["written_note"] = "These belong in the prompt too, exactly so: the image model understands tags and short English phrases side by side"
    if total < agent_compose.ENOUGH:
        out["few"] = "Few posts: images will look alike. Leave out the least important word for more variety"
    out["add"] = add
    if left["sampled"]:
        out["add_note"] = "These numbers are estimates from a sample; `posts` and the scenes are counted"
    out["scenes"] = [{"scene": f"{name}.{number}", **scene} for number, scene in enumerate(different, 1)]
    if how.get("looked_at"):
        out["scenes_from_a_sample_of"] = how["looked_at"]
    return {**out, **({"permanent_exclude": standing} if standing else {})}


def keep(session: Any, row: dict[str, Any]) -> str:
    for old in reversed(session.data["results"]):
        if all(old.get(key) == value for key, value in row.items()):
            return old["id"]   # asked again, nothing changed
    return session.add("results", row)
