"""The app's helper tools for the Agent CLI: e621 research, viewpoint (구도), tag combinations, artists by tag.

They read bundled dictionaries and the user's own marks (hidden e621 tags, male mode) and write nothing. None of them
needs a running NAIA or an image engine; the engine only decides how a weight is written.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

COMMANDS = {"e621", "viewpoint", "combos", "artists"}

VIEWS = {"front": 0, "three-quarter": 45, "side": 90, "rear-three-quarter": 135, "rear": 180}
HEIGHTS = {"overhead": 90, "above": 60, "slightly-above": 30, "level": 0, "slightly-below": -30, "below": -60, "underfoot": -90}
DISTANCES = {"close": 2.4, "medium": 4.0, "far": 7.0}


class ExtrasError(ValueError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.details = code, details or {}


def add_commands(commands: Any) -> None:
    e621 = commands.add_parser("e621", help="e621 tag research (the app's E621 연구모듈): find a tag, its meaning, related tags and a test prompt")
    e621.add_argument("action", choices=("search", "show", "categories"), nargs="?", default="categories")
    e621.add_argument("query", nargs="?", default="", help="search: English or Korean words; show: one tag")
    e621.add_argument("--category", default="", help="search: only this category (names from categories); may be used without words")
    e621.add_argument("--weight", type=float, default=1.0, help="show: weight of the tag in the test prompt")
    e621.add_argument("--limit", type=int, default=30)
    e621.add_argument("--offset", type=int, default=0)
    view = commands.add_parser("viewpoint", help="Camera viewpoint and gaze (the app's 구도 / 시점 제어) as weighted prompt tags; "
                                                 "without options it lists the choices")
    view.add_argument("--view", choices=list(VIEWS), help="Which side of the character the camera sees")
    view.add_argument("--height", choices=list(HEIGHTS), help="Camera height: above looks down on the character")
    view.add_argument("--distance", choices=list(DISTANCES))
    view.add_argument("--azimuth", type=float, help="Instead of --view, in degrees: 0 front, 90 side, 180 rear")
    view.add_argument("--pitch", type=float, help="Instead of --height, in degrees: 90 overhead, -90 underfoot")
    view.add_argument("--radius", type=float, help="Instead of --distance: 2.4 close to 7 far")
    view.add_argument("--extra", action="append", default=[], help="Extra composition tag such as 'dutch angle' or pov; repeatable")
    view.add_argument("--gaze", action="append", default=[], help="Where the character looks, such as 'looking back'; repeatable")
    combos = commands.add_parser("combos", help="Tags that go well with these tags (the app's tag combination suggestions)")
    combos.add_argument("query", help="Comma list of tags already in the prompt")
    combos.add_argument("--persons", default="", help="Person group such as 1girl_solo; read from the tags when omitted")
    combos.add_argument("--anchor", default="", help="The tag the suggestions should be about; chosen when omitted")
    artists = commands.add_parser("artists", help="Artists who draw given tags often; pictures of their style: thumbs save --kind artist")
    artists.add_argument("query", help="Comma list of tags; an artist must have drawn all of them")
    artists.add_argument("--order", choices=("share", "count", "posts"), default="share",
                         help="By how large a part of the artist's posts has the last tag, by how many do, or by all posts")
    artists.add_argument("--min-posts", type=int, default=0, help="Only artists with at least this many posts")
    artists.add_argument("--limit", type=int, default=30)
    artists.add_argument("--offset", type=int, default=0)


def run(args: Any, source: Any) -> dict[str, Any]:
    if hasattr(args, "limit") and (not 1 <= args.limit <= 200 or args.offset < 0):
        raise ExtrasError("invalid_arguments", "--limit must be between 1 and 200 and --offset must not be negative")
    return {"e621": e621, "viewpoint": viewpoint, "combos": combos, "artists": artists}[args.command](args, source)


def _words(text: str) -> list[str]:
    return [word for part in str(text).replace("_", " ").split(",") if (word := " ".join(part.split()))]


def _page(args: Any, total: int) -> dict[str, Any]:
    end = args.offset + args.limit
    return {"total": total, "offset": args.offset, "next_offset": end if end < total else None}


# ---- e621 ----
def e621(args: Any, source: Any) -> dict[str, Any]:
    from core.e621_event_service import E621EventService, no_furry_pieces
    from core.e621_prompt_composer import display_tag, validate_weight
    service = E621EventService(SimpleNamespace(repo_root=source.project_root, runtime_paths=source, get_api_mode=lambda: args.mode))
    if not service._ensure_loaded():
        raise ExtrasError("missing_data", "The bundled e621 dictionary is missing from this NAIA folder")

    def row(item: dict[str, Any]) -> dict[str, Any]:
        research = service.research_metadata.for_tag(item["tag"], include_body=False)
        return {"tag": display_tag(item["tag"]), "ko": research["korean_label"], "posts": int(item.get("count") or 0)}

    if args.action == "categories":
        return {"categories": [{"category": entry["name"], "tags": entry["tag_count"]} for entry in service._categories()],
                "next": "e621 search <word> [--category NAME]; then e621 show <tag>"}
    if args.action == "show":
        if not args.query.strip():
            raise ExtrasError("invalid_arguments", "e621 show requires a tag")
        name = args.query.strip().lower().replace(" ", "_")
        card = service.tag_card(name)
        if card is None:
            near = [entry["tag"] for entry in service.autocomplete(args.query, 5)]
            raise ExtrasError("tag_not_found", f"No such e621 tag: {args.query}", {"similar": near})
        try:
            service.test_weight = validate_weight(args.weight, args.mode)
        except ValueError as exc:
            raise ExtrasError("invalid_arguments", str(exc)) from exc
        bench = service._bench_payload(name)
        out = {"tag": card["tag"], "ko": card["kor"], "posts": int(service._find_tag(name).get("count") or 0),
               "description": card["description"],
               **{key: [{"tag": other["tag"], "ko": other["kor"], "posts": other["count"]} for other in card[key]]
                  for key in ("broader", "narrower", "together")},
               "prompt": bench["prompt"], "people": bench["count_shares"],
               "note": "prompt = the app's test prompt for this tag: subject, the tag, tags that usually come with it. "
                       "together = often on the same posts."}
        if service.no_furry:
            end, negative = no_furry_pieces(args.mode)
            out["user_setting"] = {"no_furry": True, "add_to_prompt_end": end, "add_to_negative": negative}
        return out
    if not args.query.strip() and not args.category:
        raise ExtrasError("invalid_arguments", "e621 search requires a word or --category")
    if args.category and args.category not in {entry["name"] for entry in service._categories()}:
        raise ExtrasError("category_not_found", "No such category; names come from e621 categories")
    service.search_text, service.current_category = args.query.strip(), args.category or None
    found = service._visible_tags()
    out = {"query": args.query, "category": args.category or None, **_page(args, len(found)),
           "tags": [row(item) for item in found[args.offset:args.offset + args.limit]],
           "order": "best match first, then most posts", "next": "e621 show <tag>"}
    if not found and not args.query.isascii():
        out["note"] = "Only some e621 tags have Korean names. Search again with an English word."
    return out


# ---- viewpoint ----
def viewpoint(args: Any, source: Any) -> dict[str, Any]:
    from core import viewpoint as math
    for word, number in (("view", "azimuth"), ("height", "pitch"), ("distance", "radius")):
        if getattr(args, word) and getattr(args, number) is not None:
            raise ExtrasError("invalid_arguments", f"Give --{word} or --{number}, not both")
    extras, gaze = [_words(text)[:1] for text in args.extra], [_words(text)[:1] for text in args.gaze]
    extras, gaze = [name for item in extras for name in item], [name for item in gaze for name in item]
    known = {tag: line for line, tags in math.GAZE.items() for tag in tags}
    if wrong := [name for name in extras if name not in math.EXTRAS] + [name for name in gaze if name not in known]:
        raise ExtrasError("invalid_arguments", "Unknown composition or gaze tag: " + ", ".join(wrong),
                          {"extra": list(math.EXTRAS), "gaze": {line: list(tags) for line, tags in math.GAZE.items()}})
    if len({known[name] for name in gaze}) < len(set(gaze)):
        raise ExtrasError("invalid_arguments", "At most one --gaze of each line", {"gaze": {line: list(tags) for line, tags in math.GAZE.items()}})
    given = [value for value in (args.view, args.height, args.distance, args.azimuth, args.pitch, args.radius) if value is not None]
    if not given and not extras and not gaze:
        return {"view": list(VIEWS), "height": list(HEIGHTS), "distance": list(DISTANCES), "extra": math.EXTRAS, "gaze": math.GAZE,
                "numbers": {"azimuth": "0 front, 90 side, 180 rear", "pitch": "90 overhead, 0 level, -90 underfoot", "radius": "2.4 close, 4 medium, 7 far"},
                "note": "One gaze of each line. The result is text for a prompt; nothing is stored."}
    tags, out = [], {}
    if given:
        azimuth = args.azimuth if args.azimuth is not None else VIEWS[args.view or "front"]
        pitch = args.pitch if args.pitch is not None else HEIGHTS[args.height or "level"]
        radius = args.radius if args.radius is not None else DISTANCES[args.distance or "medium"]
        if any(value != value or abs(value) == float("inf") for value in (azimuth, pitch, radius)):
            raise ExtrasError("invalid_arguments", "Angles and radius must be finite numbers")
        rear, yaw = math.split_azimuth(azimuth)
        converted = math.convert(rear, yaw, pitch, radius)
        tags = converted["tags"]
        out["summary"] = converted["summary"]
    # The camera's own `looking away` / suppressed `looking at viewer` would work against a gaze the caller asked for.
    if gaze:
        tags = [(tag, weight) for tag, weight in tags if not tag.startswith("looking ")]
    text = ", ".join(part for part in (math.format_tags(tags, args.mode), *dict.fromkeys(extras), *dict.fromkeys(gaze)) if part)
    out.update(text=text, mode=args.mode, tags=[{"tag": tag, "weight": weight} for tag, weight in tags])
    if args.mode != "NAI" and (left := [tag for tag, weight in tags if weight < 0]):
        out["left_out"] = left
        out["left_out_reason"] = f"{args.mode} has no negative weight; put these in the negative prompt if they appear"
    out["note"] = "Put text into the prompt as it is. The model decides left or right by itself."
    return out


# ---- tag combinations ----
_combo: dict[str, Any] = {}


def combos(args: Any, source: Any) -> dict[str, Any]:
    from core.tag_combo.service import ComboService, resolve_dirs
    words = _words(args.query)
    if not 1 <= len(words) <= 24:
        raise ExtrasError("invalid_arguments", "combos takes 1 to 24 tags")
    key = str(source.data_dir)
    if key not in _combo:   # the bank takes seconds to open; the resident server keeps it
        from core.agent_profile import data_folders
        target, search = resolve_dirs(source.project_root, source.data_dir)
        search += [folder / "tag_combo" for folder, whose in data_folders(source) if whose == "other_profile"]
        service = ComboService(target, search_dirs=search)
        if not service.bank_groups():
            raise ExtrasError("asset_setup_required", "The tag combination data is not installed on this PC",
                              {"requires_user_input": True, "asset": "tag_combo", "see": ["assets", "list"]})
        _combo[key] = service
    found = _combo[key].recommend(words, group=args.persons.strip(), anchor=args.anchor.strip().lower())
    if found.get("error"):
        raise ExtrasError("invalid_arguments", str(found["error"]), {"persons": _combo[key].bank_groups()})
    return {"query": words, "persons": found.get("group"), "about": found.get("anchor") or None,
            "tags": [{"tag": row["tag"], "share": row["p"], "lift": row["lift"]} for row in found.get("tags") or []],
            "sets": [{"tags": row["tags"], "share": row["coverage"]} for row in found.get("combos") or []],
            "note": "share = part of the posts about this tag that also have it; lift = how many times more often than usual."}


# ---- artists by tag ----
def artists(args: Any, source: Any) -> dict[str, Any]:
    from core.artist_affinity import default_pack
    from core.artist_search import ArtistSearchError, search
    words = _words(args.query.lower())
    if not words:
        raise ExtrasError("invalid_arguments", "artists requires at least one tag")
    pack = default_pack()
    if not pack.available():
        raise ExtrasError("missing_data", "The bundled artist data is missing from this NAIA folder")
    order = {"share": "wilson", "count": "count", "posts": "posts"}[args.order]
    try:
        found = search(pack, [{"kind": "tag", "tag": word, "min_posts": args.min_posts} for word in words],
                       order=order, limit=args.limit, offset=args.offset)
    except ArtistSearchError as exc:
        raise ExtrasError("invalid_arguments", str(exc)) from exc
    if found["state"] == "unknown_tag":
        near = [row["tag"] for row in pack.suggest(found["tag"], "general", 8)]
        raise ExtrasError("tag_not_found", f"The artist data has no tag \"{found['tag']}\"", {"tag": found["tag"], "similar": near, "find": ["tags", found["tag"]]})
    return {"query": words, **_page(args, found["total"]), "order": args.order,
            "artists": [{"artist": row["artist"], "posts": row["total"], "with_tag": dict(zip(words, row["hits"])), "share": row["share"]}
                        for row in found["rows"]],
            "note": "share is for the last tag. In a NAI prompt write artist:NAME."}
