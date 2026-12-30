"""Prompt sources for the Agent CLI: the tag archive (`search`, `random`) and the event map (`event-map`, `--pins`)."""
from __future__ import annotations

import json
from pathlib import Path
import random
import re
from typing import Any

from core import agent_profile

_RATING_TERM = re.compile(r"(?:^|[,{|(\s])[~*-]*rating\s*[:=]", re.IGNORECASE)
_TAG_COLUMNS = ("general", "character", "copyright", "artist", "meta")
_SAMPLE_BATCH = 20


class ExploreError(ValueError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.details = code, details or {}


def check_query(*texts: str) -> None:
    """`rating:e` is not search syntax; it would look for that text in the tags and find nothing."""
    if any(_RATING_TERM.search(text or "") for text in texts):
        raise ExploreError("rating_in_query", "Ratings are not search terms. Remove rating:... from --query/--exclude and use "
                           "--ratings with any of g, s, q, e (for example --ratings e or --ratings gs)")


def split_list(value: str | None) -> list[str]:
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


# -- tag archive ---------------------------------------------------------------

def archive_files(source: Any, given: list[str]) -> tuple[list[Path], dict[str, Any]]:
    """Files to search and where they are from. Folders in --parquet mean every parquet file directly inside."""
    if given:
        files: list[Path] = []
        for item in given:
            path = Path(item).expanduser().resolve()
            files += sorted(path.glob("*.parquet")) if path.is_dir() else [path]
        if not files:
            raise ExploreError("missing_data", "No parquet files in the given folder")
        return files, {"source": "argument", "files": len(files)}
    folder, files, where = agent_profile.tag_archive(source)
    if not files:
        from core.agent_setup import asset_catalog, request_assets
        request_assets(asset_catalog(source, archives_only=True), ["tag_archive"], request={"command": "search"})
    record = {"source": where, "directory": str(folder), "files": len(files)}
    if where == "other_profile":
        record["note"] = "This profile has no tag archive; it is read from another NAIA folder on this PC. Nothing was copied."
    elif where == "program_folder":
        record["warning"] = "This profile has no tag archive; the copy in the program folder was used and may be older."
    return files, record


def match_archive(source: Any, args: Any, *, ratings: str | None = None) -> tuple[Any, dict[str, Any], str]:
    """(matches, dataset record, exclude text really used)."""
    from app.backend.server.search_runtime import join_exclude_terms
    from core.agent_pool import match
    check_query(args.query, args.exclude)
    files, dataset = archive_files(source, args.parquet)
    standing = "" if args.no_permanent_exclude else agent_profile.permanent_exclude(source)
    if args.parquet and standing:   # the caller chose these posts; say so instead of dropping some silently
        dataset["permanent_exclude_not_applied"] = standing
        standing = ""
    exclude = join_exclude_terms(args.exclude, standing)
    matches = match(files, query=args.query, exclude=exclude, ratings=ratings or args.ratings,
                    cache_dir=source.cache_dir / "agent_pool")
    if standing:
        dataset["permanent_exclude"] = standing
    dataset.update(cache=matches.cache, scanned_files=matches.scanned_files)
    return matches, dataset, exclude


def _tag_posts(project_root: Path) -> dict[str, list[int]]:
    try:
        data = json.loads((project_root / "data" / "danbooru_tag_counts_by_rating.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    data.pop("_meta", None)
    return data


def explain_empty(source: Any, args: Any, dataset: dict[str, Any]) -> dict[str, Any]:
    """Why a search found nothing: other ratings, and terms that are not tags."""
    details: dict[str, Any] = {"query": args.query, "exclude": args.exclude, "ratings": args.ratings, "dataset": dataset}
    others = "".join(letter for letter in "gsqe" if letter not in args.ratings)
    if others:
        details["matches_in_other_ratings"] = match_archive(source, args, ratings=others)[0].rating_counts
    posts = _tag_posts(source.project_root)
    if posts:
        terms = [term.strip().lstrip("*~-").strip() for term in re.split(r"[,|{}]", args.query)]
        details["terms"] = [{"term": term, "is_a_tag": found is not None,
                             "posts_by_rating": dict(zip("gsqe", found)) if found else None}
                            for term in dict.fromkeys(filter(None, terms))
                            for found in [posts.get(term.lower()) or posts.get(term.lower().replace("_", " "))]]
    hints = []
    if any(details.get("matches_in_other_ratings", {}).values()):
        hints.append("Posts exist in other ratings; pass them with --ratings")
    if any(not row["is_a_tag"] for row in details.get("terms", [])):
        hints.append("Some terms are not existing tags; look them up with `tags <word>`")
    if dataset.get("permanent_exclude"):
        hints.append("The app's permanent exclusion was applied; --no-permanent-exclude turns it off for this call")
    details["hints"] = hints or ["Each term exists, but no post has all of them; remove a term"]
    return details


def _post(frame: Any, *also: str) -> dict[str, Any]:
    row = frame.iloc[0]
    present = {key: row[key] for key in ("id", "rating", *also, *_TAG_COLUMNS) if key in frame.columns}
    return {key: str(value) for key, value in present.items() if value is not None and value == value and str(value)}


def search(source: Any, args: Any) -> dict[str, Any]:
    matches, dataset, _ = match_archive(source, args)
    from core.agent_characters import for_search
    # Before the samples: agents often cut a long answer.
    result = {"query": args.query, "exclude": args.exclude, **for_search(source, args),
              "counts": "posts; which characters have these looks: characters \"tag, tag\"", "total": matches.total,
              "by_rating": matches.rating_counts, "dataset": dataset}
    if not matches.total:
        return {**result, "samples": [], "why_empty": explain_empty(source, args, dataset)}
    picked = matches.pick(random.Random(args.random_seed), min(args.limit, matches.total))
    return {**result, "samples": [_post(matches.row(position)) for position in picked]}


# -- event map -----------------------------------------------------------------

def event_map_service(context: Any, source: Any, args: Any):
    """The app's own event map service, on the profile's index and with the app's permanent exclusion."""
    from core.event_map.random_link import ensure_event_map_service
    standing = "" if args.no_permanent_exclude else agent_profile.permanent_exclude(source)
    context.search_filter_state = {**(context.search_filter_state or {}), "exclude_permanent": standing}
    service = ensure_event_map_service(context)
    state = service.status()
    if state.get("state") != "ready":
        from core.agent_setup import asset_catalog, request_assets
        request_assets(asset_catalog(source, archives_only=True), ["event_map"], request={"command": args.command})
    return service, state, standing


def event_map(context: Any, source: Any, args: Any) -> dict[str, Any]:
    from core.event_map.service import MapQueryError
    service, state, standing = event_map_service(context, source, args)
    if args.action == "state":
        keep = ("path", "mb", "tags", "posts", "persons", "ratings", "groups", "limits", "build")
        return {**{key: state.get(key) for key in keep}, "permanent_exclude": standing,
                "next": "event-map suggest <word> -> event-map narrow --include \"a, *b\" --exclude \"c\" -> random/generate with the "
                        "same --include/--exclude/--ratings"}
    filters = {"ratings": args.ratings, "persons": split_list(args.persons)}
    ratings = list(args.ratings)
    try:
        if args.action == "suggest":
            from core import agent_tags
            words = agent_tags.words(args.query)
            if len(words) > 1:
                return {"queries": [_suggest(service, context, source, word, args.limit) for word in words]}
            return _suggest(service, context, source, args.query, args.limit)
        if args.action == "describe":
            return service.describe(args.query)
        if args.action == "browse":
            result = service.browse(group=args.group, subcategory=args.subcategory, ratings=ratings,
                                    persons=filters["persons"], limit=args.limit, offset=args.offset)
        elif args.action == "tree":
            place = {"d1": args.d1, "d2": args.d2, "d3": args.d3}
            if not any(place.values()):
                return service.tree_state()
            result = service.tree_browse(**place, ratings=ratings, persons=filters["persons"], limit=args.limit,
                                         offset=args.offset)
        elif args.action == "narrow":
            return narrow(context, source, args, service, standing)
        elif args.action == "explore":
            result = service.explore(pins=split_list(args.pins), exclude=split_list(args.exclude), ratings=ratings,
                                     persons=filters["persons"], limit=args.limit, offset=args.offset, sort=args.sort or "lift")
        else:
            result = service.sample(pins=split_list(args.pins), exclude=split_list(args.exclude), ratings=ratings,
                                    persons=filters["persons"], n=args.limit, seed=args.random_seed, permanent=True)
    except MapQueryError as exc:
        raise _map_error(exc) from exc
    return {**result, "filters": filters, "permanent_exclude": standing}


def _suggest(service: Any, context: Any, source: Any, word: str, limit: int) -> dict[str, Any]:
    from app.backend.server.event_map_routes import _kr_lookup
    from core import agent_tags
    if word.isascii():   # an English name is in the map itself; the dictionary is only for a miss
        found = service.suggest(word, limit)
        if found.get("items"):
            return found
    agent_tags.prepare(context, source)
    return service.suggest(word, limit, kr_lookup=_kr_lookup(context))


def _map_error(exc: Any) -> ExploreError:
    details = {key: value for key, value in exc.to_payload().items() if key not in {"ok", "code", "message"}}
    return ExploreError("event_map_" + str(exc.code), str(exc), details)


def draw_event_rows(context: Any, source: Any, args: Any, count: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """`count` real posts that hold every pin, as source rows for the app's prompt pipeline."""
    from app.backend.server.event_map_routes import _combo_source_row
    from core.event_map.service import MapQueryError
    service, _, standing = event_map_service(context, source, args)
    pins, persons = split_list(args.pins), split_list(args.persons)
    rows: list[dict[str, Any]] = []
    first: dict[str, Any] = {}
    try:
        while len(rows) < count:
            result = service.sample(pins=pins, exclude=split_list(args.exclude), ratings=list(args.ratings), persons=persons,
                                    n=min(count - len(rows), _SAMPLE_BATCH), seed=random.getrandbits(31), permanent=True)
            first = first or result
            samples = result.get("samples") or []
            if result.get("unknown_pins") or not samples:
                break
            rows += [_combo_source_row({"tags": item["tags"], "rating": str(item.get("partition") or "")[:1]})
                     for item in samples]
    except MapQueryError as exc:
        raise _map_error(exc) from exc
    record = {"source": "event_map", "pins": first.get("pins", pins), "persons": persons,
              "observed_posts": first.get("observed_posts")}
    if standing:
        record["permanent_exclude"] = standing
    if len(rows) < count:
        unknown = first.get("unknown_pins") or []
        details = {**record, "unknown_pins": unknown, "ratings": args.ratings}
        for tag in [] if unknown else pins:
            details.setdefault("posts_by_rating", {})[tag] = service.rating_counts(tag)
        raise ExploreError("no_matches", "Unknown event map tags; find the exact names with `event-map suggest <word>`" if unknown
                           else "No event map post has all of these pins with these ratings and persons", details)
    return rows[:count], record


# -- narrowing (the calculation behind the app's Draft Mode, without its session) --

def _counted_draft(service: Any, people: int):
    """Three to five people have no exact partition. Use the numeric tags in this index only.
    Share the same restriction across counting, suggestions, rating splits and random picks.
    """
    import numpy as np
    from core.event_map.draft import EventMapDraft
    index = service.index()
    total = np.zeros(index.offsets.size - 1, dtype=np.uint8)
    for gender in ("girl", "boy", "other"):
        count = np.zeros_like(total)
        for number in range(1, 7):
            tag = ("6+" if number == 6 else str(number)) + gender + ("s" if number > 1 else "")
            if (tid := index.resolve(tag)) is not None:
                rows = index.posting(tid)
                count[rows] = np.where(count[rows] == 0, number, 6)  # conflicting tags cannot be counted
        if (tid := index.resolve("multiple " + gender + "s")) is not None:
            rows = index.posting(tid)
            count[rows[count[rows] < 2]] = 6  # no definite number
        total += count
    mask = np.packbits(total == people)

    class CountedDraft(EventMapDraft):
        def _condition_key(self, state):
            return f"people={people}:" + super()._condition_key(state)

        def _auxiliary(self, state, idx, block):
            partition, live, blocked = super()._auxiliary(state, idx, block)
            return mask if partition is None else partition & mask, live, blocked

    return CountedDraft(service)


def _conditions(service: Any, args: Any) -> tuple[Any, dict[str, Any]]:
    """(engine, state) for --include/--exclude/--ratings/--persons. Never touches the user's draft."""
    from core.event_map.draft import EventMapDraft, new_state
    people = getattr(args, "people", None)
    engine = _counted_draft(service, people) if people and people > 2 else EventMapDraft(service)
    state = new_state()
    known = [str(row.get("id")) for row in service.status().get("persons") or []]
    persons = split_list(args.persons)
    if wrong := [name for name in persons if name not in known]:
        raise ExploreError("invalid_arguments", "Unknown person group: " + ", ".join(wrong), {"persons": known})
    state["tags"]["persons"] = persons
    state["ratings"] = [] if set(args.ratings) == set("gsqe") else [rating for rating in "gsqe" if rating in args.ratings]
    unknown: list[str] = []
    empty: dict[str, Any] | None = None
    for zone, terms in (("include", split_list(args.include)), ("exclude", split_list(args.exclude))):
        for term in dict.fromkeys(terms):
            found = engine.check(zone, term, state=state)
            reason = found.get("reason")
            if found["kind"] == "extra":   # the app would add it to the prompt as free text; here it is a mistake to report
                unknown.append(term)
            elif reason == "rating_toggle":
                raise ExploreError("rating_in_query", "Ratings are not terms; use --ratings with any of g, s, q, e")
            elif reason == "duplicate":
                if any(chip["text"] == found["text"] and chip["exact"] == found["exact"] for chip in state[zone]):
                    continue
                raise ExploreError("invalid_arguments", f"{term} is both included and excluded")
            elif reason == "too_many":
                raise ExploreError("invalid_arguments", "At most 16 --include and 32 --exclude terms of up to 160 characters")
            elif reason == "permanent_excluded":
                raise ExploreError("no_matches", f"The app's permanent exclusion removes every tag that matches {term}",
                                   {"term": term, "permanent_exclude": service.permanent_text(),
                                    "hints": ["--no-permanent-exclude turns it off for this call"]})
            elif empty is None:   # after a dead end only the remaining spelling is still checked
                chip = {"id": f"c{len(state['include']) + len(state['exclude']) + 1}", "text": found["text"], "exact": found["exact"]}
                if reason == "zero_match":
                    empty = {"zone": zone, "term": term, "posts_before": engine.count(state)}
                state[zone].append(chip)
                if empty:
                    empty["posts_in_each_rating"] = engine.rating_counts(state)
    if unknown:
        raise ExploreError("unknown_terms", "The event map has no tag with these words in its name: " + ", ".join(unknown),
                           {"unknown": unknown, "hints": ["A term is part of a tag name, or *name for exactly that tag; there is no OR",
                                                          "Find names with `event-map suggest <word>` (English or Korean)"]})
    if empty:
        raise ExploreError("no_matches", f"No post is left after --{empty['zone']} {empty['term']}", empty)
    return engine, state


def _term_rows(engine: Any, chips: list[dict[str, Any]], derived: list[dict[str, Any]]) -> list[dict[str, Any]]:
    idx = engine.service.index()
    rows = []
    for chip, row in zip(chips, derived):
        item = {"term": ("*" if chip["exact"] else "") + chip["text"], "posts_alone": row["count"]}
        if not chip["exact"]:   # `solo` also takes `solo focus`: show what was caught
            tids = sorted(idx.matching_tags(chip["text"], False).nonzero()[0], key=lambda tid: -int(idx.observed[tid]))
            item.update(tags=len(tids), such_as=[idx.by_id[int(tid)] for tid in tids[:6]])
        rows.append(item)
    return rows


def narrow(context: Any, source: Any, args: Any, service: Any, standing: str) -> dict[str, Any]:
    """How many posts are left, and which tags those posts have."""
    engine, state = _conditions(service, args)
    if args.query and not args.query.isascii():
        from app.backend.server.event_map_routes import _kr_lookup
        from core import agent_tags
        agent_tags.prepare(context, source)
        engine.kr_lookup = _kr_lookup(context)
    derived = engine.derive(state)
    left = engine.remaining_tags(state, group=args.group, sort=args.sort or "mix", q=args.query, limit=args.limit or 1,
                                 offset=args.offset)
    rows = [{key: row[key] for key in ("tag", "count", "share", "lift", "group")} for row in left["items"][:args.limit]]
    return {"remaining": derived["remaining"], "by_rating": derived["rating_counts"], "ratings": args.ratings,
            "persons": state["tags"]["persons"], "include": _term_rows(engine, state["include"], derived["include"]),
            "exclude": _term_rows(engine, state["exclude"], derived["exclude"]),
            "permanent_exclude": standing, "permanently_excluded_posts": derived["perm"]["dropped"],
            "tags": rows, "tags_total": left["pool"], "offset": args.offset, "more": bool(left.get("more")),
            "tag_counts": "estimated from a sample" if left["sampled"] else "exact",
            "note": "count = posts left if you add *tag to --include; remaining - count = posts left if you add it to --exclude. "
                    "Use the same options with random or generate --random."}


def draw_narrowed_rows(context: Any, source: Any, args: Any, count: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """`count` posts that meet the conditions, as the rows Draft Mode's own Random gives to the prompt pipeline."""
    service, _, standing = event_map_service(context, source, args)
    engine, state = _conditions(service, args)
    total = engine.count(state)
    if not total:
        raise ExploreError("no_matches", "No event map post has these ratings and persons", {"ratings": args.ratings})
    rows = rows_of(engine, state, count)
    record = {"source": "event_map", "include": split_list(args.include), "exclude": split_list(args.exclude),
              "persons": state["tags"]["persons"], "observed_posts": total}
    if standing:
        record["permanent_exclude"] = standing
    return rows, record


def rows_of(engine: Any, state: dict[str, Any], count: int) -> list[dict[str, Any]]:
    from types import SimpleNamespace
    total = engine.count(state)
    if not total:
        raise ExploreError("no_matches", "No event map post has these ratings and persons", {"ratings": state["ratings"]})
    places = random.sample(range(total), min(count, total))
    places += [random.randrange(total) for _ in range(count - len(places))]   # fewer posts than prompts: some repeat
    rows = []
    for place in places:
        drawn = engine.pick(state, rng=SimpleNamespace(choice=lambda posts, place=place: posts.nth(place)))
        rows.append(engine.build_row({**state, "extra": "", "drawn": {**drawn, "dropped": []}}))
    return rows


def wildcards(context: Any, args: Any) -> dict[str, Any]:
    from core.wildcard_runtime import ensure_wildcard_manager
    tree = ensure_wildcard_manager(context).wildcard_dict_tree
    if args.name:
        key = next((name for name in tree if name.lower() == args.name.lower().strip("_<>")), None)
        if key is None:
            raise ExploreError("wildcard_not_found", "No such wildcard; run `wildcards --query <word>`")
        lines = [text for _, text in tree[key]]
        return {"name": key, "use": f"__{key}__", "total": len(lines), "offset": args.offset,
                "lines": lines[args.offset:args.offset + args.limit]}
    names = sorted(name for name in tree if args.query.lower() in name.lower())
    return {"query": args.query, "total": len(names), "offset": args.offset, "note": "Write __name__ in a prompt to use one.",
            "wildcards": [{"name": name, "lines": len(tree[name])} for name in names[args.offset:args.offset + args.limit]]}
