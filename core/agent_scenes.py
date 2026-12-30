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


def evidence(context: Any, source: Any, args: Any, read: list[dict[str, Any]]) -> dict[str, Any]:
    """Short, source-labelled answers. A related E621 name is never a Draft condition."""
    from core import agent_tags
    from core.e621_event_service import E621EventService
    words = list(dict.fromkeys(row.get("tag") or row["said"] for row in read)) or agent_tags.words(args.query)
    out: dict[str, Any] = {}
    if not words:
        return out
    if len(words) > 6:
        out["checked_first"] = 6
    words = words[:6]
    try:
        agent_tags.prepare(context, source)
        out["dictionary"] = [{"word": word, "matches": [
            {key: str(tag[key])[:180] if key == "desc" else tag[key] for key in ("tag", "count", "desc") if tag.get(key)}
            for tag in agent_tags.lookup(context, word, 3)["tags"]]} for word in words] if context.kr_tags_raw else {"unavailable": True}
    except (OSError, ValueError, ImportError) as exc:
        out["dictionary"] = {"unavailable": type(exc).__name__}
    try:
        service = E621EventService(SimpleNamespace(repo_root=source.project_root, runtime_paths=source, get_api_mode=lambda: args.mode))
        rows = []
        if service._ensure_loaded():
            for word in words:
                if card := service.tag_card(word.lower()):
                    rows.append({"word": word, "tag": card["tag"], "ko": card["kor"], "meaning": card["description"][:240],
                                 **{key: [row["tag"] for row in card[key][:3]] for key in ("broader", "narrower", "together")}})
                else:
                    rows.append({"word": word, "near": [row["tag"] for row in service.autocomplete(word, 3)]})
        out["e621"] = rows or {"unavailable": True}
    except (OSError, ValueError, ImportError) as exc:
        out["e621"] = {"unavailable": type(exc).__name__}
    return out


def _count_all(engine: Any, state: dict, read: list[dict], phrases: list[str]) -> dict:
    """A relaxed draw pool is useful for variety. Count the full conjunction separately for questions."""
    strict = {**state, "include": list(state["include"])}
    deferred = [row.get("tag") or row["said"] for row in read if row.get("not_used") or row.get("no_tag")]
    missed = list(dict.fromkeys([*phrases, *deferred, *(term for row in read for term in row.get("unread", []))]))
    out = {"counted_tags": [chip["text"] for chip in state["include"]], "not_counted": missed}
    if any(row.get("unread") or row.get("no_tag") for row in read):
        return {**out, "exact_posts": None, "count_note": "Some words are not tags. Only the listed filters were counted"}
    for tag in missed:
        check = engine.check("include", "*" + tag, state=strict)
        if check["kind"] == "chip" or check.get("reason") == "zero_match":
            strict["include"].append({"id": f"c{len(strict['include']) + len(strict['exclude']) + 1}", "text": check["text"], "exact": True})
        elif check.get("reason") != "duplicate" or not any(chip["exact"] and chip["text"] == tag for chip in state["include"]):
            return {**out, "exact_posts": None, "count_note": "Only the listed filters were counted. The full request cannot be counted"}
    return {**out, "exact_posts": engine.count(strict), **({"count_note": "Use exact_posts for the full tag combination. posts is a broader draw pool"} if missed else {})}


def explore(context: Any, source: Any, args: Any, session: Any) -> dict[str, Any]:
    from core import agent_intent
    service, status, standing = agent_explore.event_map_service(context, source, args)
    agent_intent.interpret(args, service)
    agent_compose.read_people(args, "query")
    index = service.index()

    def knows(tag: str) -> bool:
        return index.resolve(tag) is not None
    left_out, kept = [], agent_explore.split_list(getattr(args, "kept_exclude", ""))
    for term in agent_explore.split_list(args.exclude):   # what the user does not want is said in the same words
        excluded = [] if term.startswith("*") or term in kept else agent_compose.read_words(context, source, term, knows, args.ratings)
        left_out.extend(["*" + row["tag"] for row in excluded if row["tag"]] or [term])
    args.exclude = ", ".join(dict.fromkeys(left_out))
    read, phrases = [], agent_compose.still_wished(getattr(args, "phrases", None) or [], args.exclude)
    block = service.permanent_block(index, service.permanent_text())
    words = []
    for word in agent_compose.read_words(context, source, args.query, knows, args.ratings):
        whole = " ".join(word["parts"]).split() == word["phrase"].split()   # "reading book" is two tags and nothing else
        korean = not word["tag"] and not word["phrase"]
        words += [{**word, "tag": part, "phrase": "", "partly": korean} for part in word["parts"]] if word["parts"] and (whole or korean) else [word]
    crowd = [word["tag"] for word in words if agent_compose._COUNTED.fullmatch(word["tag"])]
    args.persons = agent_compose.draft_people(args, crowd, status)
    engine, state = agent_explore._conditions(service, args)
    for unresolved in getattr(args, "unresolved", ()):
        read.append({"said": unresolved, "no_tag": True, "words": "", "do": "Resolve this previous condition first"})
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
               **({"only_part": True} if word.get("partly") else {}), **({"unread": word["left"]} if word.get("left") else {})}
        # A word that would leave a handful of posts is not a condition: it is written into the prompt, and the images stay varied.
        together = int(found.get("count_after") or 0) if found["kind"] == "chip" else 0
        now = engine.count(state)
        if together and (word["tag"] in crowd or together >= agent_compose.ENOUGH or now < agent_compose.ENOUGH):
            state["include"].append({"id": f"c{len(state['include']) + len(state['exclude']) + 1}", "text": found["text"], "exact": True})
            row["posts_left"] = found["count_after"]
        elif found.get("reason") != "duplicate":
            if word["tag"] in crowd:
                raise ExploreError("no_matches", "No Draft posts match the requested people and conditions", {"tags": crowd})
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
    limit = max(1, args.limit)
    intent = agent_intent.describe(service, state, read, phrases, args.people)
    if getattr(args, "interpreted", None):
        intent["interpreted"] = args.interpreted
    if getattr(args, "unverified", None):
        intent["unverified"] = args.unverified
        intent["ask"] = "No matching tag for that interpretation. Clarify the meaning before continuing. Do not guess or give a full count."
    levels = None
    if getattr(args, "depth", None) or getattr(args, "research", False) or getattr(args, "unresolved", None):
        from core import agent_draft
        levels = [] if intent["unresolved"] else agent_draft.path(engine, state, args.depth or agent_draft.DEFAULT_DEPTH,
                                                                  terms=phrases, limit=min(5, limit))
        different = [{"tags": [step["chosen"] for step in levels[:i]], "posts": level["after"]}
                     for i, level in enumerate(levels, 1)]
        how = {}
    else:
        related = [row for row in _related(engine, state, [word for tag in used for word in stems(tag)], 3, used) if row["count"] * 30 >= total]
        left = engine.remaining_tags(state, sort="mix", limit=limit + 8)
        usual = [row for row in left["items"] if row["tag"] not in used]
        add = list({row["tag"]: {"tag": row["tag"], "posts": row["count"]} for row in [*related, *usual] if row["count"] < total}.values())[:limit]
        different, how = scenes(engine, state) if total > 1 else ([], {})
    counts = engine.rating_counts(state)
    row = {"kind": "event_map", "total": total, "phrases": phrases, "scenes": [scene["tags"] for scene in different], "conditions": {
        "include": ", ".join(("*" if chip["exact"] else "") + chip["text"] for chip in state["include"]), "exclude": args.exclude,
        "ratings": args.ratings, "persons": args.persons, "people": args.people, "no_permanent_exclude": args.no_permanent_exclude}}
    row["conditions"] = {key: value for key, value in row["conditions"].items() if value}
    row["unresolved"] = intent["unresolved"]
    name = keep(session, row)
    out: dict[str, Any] = {"result": name, "method": "draft", "intent": intent, "persons": state["tags"]["persons"], **_count_all(engine, state, read, phrases),
                           "read": read, "posts": total, "ratings": args.ratings, "posts_by_rating": counts}
    if args.people:
        out["people"] = args.people
    if levels is not None:
        out["depths"] = [{"result": f"{name}.{step['depth']}", **step} for step in levels]
        out["depth_note"] = ("One optional tag per step. Exact post counts after all preceding choices. "
                             "Lift compares that conditional share to the whole index. Use the base result to skip optional tags.")
        add = [{"tag": r["tag"], "posts": r["count"], "lift": r["lift"]}
               for r in (levels[0]["candidates"] if levels else [])]
    if getattr(args, "research", False):
        out.update(evidence(context, source, args, read))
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
    if levels is None and left["sampled"]:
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
