"""The remote (리모컨): what the small window of core.agent_remote_window asks for, and what the user hands over to the chat there.

The window makes no images. The user looks for material in it (a scene, a character, clothes, an artist) and hands it over;
`generate --picked` then takes it from here, so that neither the user nor a small model has to copy long tag lists through
the chat. One file per NAIA folder, not per conversation: the user does not know which conversation an agent calls its own.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import random
import sys
import time
from typing import Any, Callable

from core.agent_pictures import PictureError
from core.agent_session import FOLDER as SESSIONS, Session, _locked

FOLDER = "agent_remote"
KEPT = 24 * 60 * 60     # seconds that something handed over counts
MOST = 30               # rows of one search
# kind -> what the window calls it. Everything but the first five is a list of tags that is written beside the scene.
KINDS = {"scene": "장면", "found": "찾은 장면", "characters": "캐릭터", "artists": "작가", "image": "그림", "outfit": "의상", "pose": "자세",
         "link": "2인 자세", "expression": "표정", "background": "배경", "tags": "태그"}
SETS = {"outfit": "outfit", "event": "pose", "link": "link", "expression": "expression", "scene": "background"}   # of preset-sets -> ours
_POST = {"scene", "found"}   # one of them at a time: both say which post the picture is drawn from
_LONGEST = {"characters": 6, "artists": 6, "tags": 40}


class RemoteError(PictureError):
    pass


# -- what was handed over --

def _file(source: Any) -> Path:
    return Path(source.cache_dir) / FOLDER / "picked.json"


def _read(file: Path) -> dict[str, Any]:
    try:
        rows = json.loads(file.read_text(encoding="utf-8"))["items"]
        return {kind: row for kind, row in rows.items() if kind in KINDS and 0 <= time.time() - float(row["at"]) < KEPT and row["value"]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def kept(source: Any) -> dict[str, Any]:
    """kind -> {"at", "label", "value"}, without what is older than a day."""
    return _read(_file(source))


def _change(source: Any, change: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    file = _file(source)
    file.parent.mkdir(parents=True, exist_ok=True)
    with _locked(file):
        rows = change(_read(file))
        temporary = file.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"items": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporary, file)
    return rows


def _checked(kind: str, value: Any) -> bool:
    text = (lambda item: isinstance(item, str) and 0 < len(item) < 300)
    if kind == "characters":
        return isinstance(value, list) and all(isinstance(row, dict) and all(text(row.get(key)) for key in ("name", "work")) for row in value)
    if kind == "scene":
        return isinstance(value, dict) and isinstance(value.get("tags"), list) and all(map(text, value["tags"])) and str(value.get("rating") or "g") in "gsqe"
    if kind == "found":
        return isinstance(value, dict) and value.get("kind") == "event_map" and isinstance(value.get("conditions"), dict)
    if kind == "image":
        return isinstance(value, dict) and text(value.get("file"))
    return isinstance(value, list) and all(map(text, value))


def hand_over(source: Any, kind: str, value: Any, label: str) -> dict[str, Any]:
    """Keep a choice. It replaces the last one of its kind; a scene and a pose, for example, go together."""
    if kind not in KINDS or not value or not _checked(kind, value):
        raise RemoteError("invalid_arguments", "Nothing that can be handed over")
    if kind in _LONGEST:
        value = value[:_LONGEST[kind]]

    def change(rows: dict[str, Any]) -> dict[str, Any]:
        if kind == "image":   # "this picture" and "draw with these" are two different wishes
            rows = {}
        rows.pop("image", None)
        for other in _POST if kind in _POST else {kind}:
            rows.pop(other, None)
        return {**rows, kind: {"at": time.time(), "label": " ".join(str(label).split())[:60], "value": value}}
    return _change(source, change)


def clear(source: Any) -> None:
    _change(source, lambda rows: {})


def sentence(rows: dict[str, Any]) -> str:
    """What the user pastes into the chat. Short: the tags themselves stay here."""
    if "image" in rows:
        return f"리모컨에서 고른 그림({rows['image']['label']})을 "
    return f"리모컨에서 고른 걸로 그려줘 ({' · '.join(row['label'] for row in rows.values())})" if rows else ""


def _short(kind: str, value: Any) -> Any:
    """For the agent: what it is, in the form in which it may talk about it."""
    if kind == "found":
        return {"tags": _tags_of(value), "posts": value.get("total")}
    return value


def picked_command(source: Any) -> dict[str, Any]:
    """`picked`: what the user handed over, and what to do with it."""
    rows = kept(source)
    if not rows:
        return {"picked": {}, "note": "The user has handed nothing over (or more than a day ago). In the NAIA remote or on the page of characters they press "
                                      "[채팅에 넘기기]. The remote opens with: remote"}
    out: dict[str, Any] = {"picked": {kind: _short(kind, row["value"]) for kind, row in rows.items()}}
    if "image" in rows:
        out["note"] = ("An image the user means by \"this picture\". What to do with it is in their words: larger, neater or a part changed = image with it as "
                       "picture; the same person, style or outfit in a new image = generate with it as reference. Only \"draw it\": ask which of these")
    else:
        out.update(draw="generate --picked", note="generate --picked fills all of this in by itself; do not copy the tags. Add only what the user says besides, as --scene")
    return out


def use(source: Any, session: Any, args: Any) -> dict[str, Any]:
    """`generate --picked`: put the user's choice into the command. What the command itself says goes first."""
    rows = kept(source)
    drawable = {kind: row for kind, row in rows.items() if kind != "image"}
    if not drawable:
        raise RemoteError("nothing_picked", "The user has handed over an image, not something to draw. Ask what to do with it (see `picked`)" if rows else
                          "The user has not handed anything over. Ask what to draw, or tell them to choose in the NAIA remote and press [채팅에 넘기기]",
                          {"requires_user_input": True, "see": ["picked"]})
    used = {}
    for kind, row in drawable.items():
        value = row["value"]
        if kind == "characters":
            if args.character:   # named again in the chat, with a place or other clothes
                continue
            args.picked_people = [[one["work"], one["name"]] for one in value]
        elif kind in _POST:
            if args.from_result or args.include:
                continue
            if kind == "scene":
                args.picked_post = {"tags": value["tags"], "rating": value.get("rating") or "g"}
            else:
                # Its conditions become a result of this conversation: the one they come from may be another.
                args.from_result = session.add("results", {key: value[key] for key in ("kind", "conditions", "total", "phrases", "scenes") if key in value})
        elif kind == "artists":
            args.picked_artists = list(value)
        else:
            args.picked_tags = [*(getattr(args, "picked_tags", None) or []), *value]
        used[kind] = row["label"]
    return used


def put_artists(store: Any, preset: str, args: Any) -> None:
    """The picked artists in place of the preset's, as in artist samples. Where that cannot be done they are written into the prompt."""
    names = getattr(args, "picked_artists", None)
    if not names:
        return
    from core.agent_style import put, read
    from core.prompt_engineering_settings import is_randomized_preset_name
    if args.mode != "NAI" or is_randomized_preset_name(preset):
        args.picked_tags = [*(getattr(args, "picked_tags", None) or []), *(f"artist:{name}" if args.mode == "NAI" else name for name in names)]
        return
    settings = store.collect_settings()
    text = put(str(settings.get("pre_prompt") or ""), str(settings.get("post_prompt") or ""), read(", ".join(names)))
    store.apply_settings({"pre_prompt": text["prefix"], "post_prompt": text["postfix"]})


# -- what the window asks for (runs like any other command, in the server) --

def add_command(commands: Any) -> None:
    sub = commands.add_parser("remote", help="Open the small NAIA window beside the chat (리모컨): the user draws or looks up scenes, characters, outfits "
                                             "and artists there and hands them over for `generate --picked`. Only when the user asks for it")
    sub.add_argument("action", choices=("open", "draw", "find", "window"), nargs="?", default="open", help="open; the others are used by the window itself")
    sub.add_argument("query", nargs="?", default="")
    sub.add_argument("--kind", default="scene")
    sub.add_argument("--ratings", default="g")
    commands.add_parser("picked", help="What the user handed over in the remote or on the page of characters (\"고른 걸로\"); `generate --picked` draws it")


def answer(context: Any, source: Any, args: Any) -> dict[str, Any]:
    if set(args.ratings) - set("gsqe") or not args.ratings:
        raise RemoteError("invalid_arguments", "--ratings must contain only g, s, q, e")
    ways = {"draw": {"scene": _draw_scene, "characters": _draw_character, "outfit": _draw_set, "pose": _draw_set},
            "find": {"characters": _find_characters, "tags": _find_tags, "artists": _find_artists, "sets": _find_sets}}[args.action]
    if args.kind not in ways:
        raise RemoteError("invalid_arguments", f"remote {args.action} --kind takes: {', '.join(ways)}")
    return ways[args.kind](context, source, args)


def _parsed(args: Any, *words: str) -> Any:
    from core import agent_cli
    made = agent_cli.parse_args(list(words))
    made.mode = args.mode
    return made


def _split(text: str) -> list[str]:
    return [part.strip() for part in str(text or "").split(",") if part.strip()]


def _draw_scene(context: Any, source: Any, args: Any) -> dict[str, Any]:
    """One real post, with the tags it has: the person on it goes when a character is picked too (agent_compose.rows)."""
    from core import agent_compose
    asked = _parsed(args, "random", f"--scene={args.query}", f"--ratings={args.ratings}")
    rows, info = agent_compose.rows(context, source, asked, [], agent_compose.options(None), apart=True)
    row = rows[0]
    tags = list(dict.fromkeys([*_split(row.get("draft_extra")), *_split(row["general"])]))
    return {"kind": "scene", "label": args.query.strip() or ", ".join(tags[:3]), "text": ", ".join(tag for tag in tags if not tag.startswith("rating:")), "of": info["matched_rows"], "unit": "게시물",
            "not_on_the_post": info["made_from"].get("added_without_a_post") or [], "value": {"tags": tags, "rating": str(row.get("rating") or "g")[:1]}}


def _people(context: Any, source: Any, args: Any, *words: str) -> dict[str, Any]:
    from core import agent_characters
    asked = _parsed(args, "characters", *words, "--", args.query)
    asked.no_picture = True
    return agent_characters.find(context, source, asked)


def _person(row: dict[str, Any]) -> dict[str, Any]:
    return {"label": row["name"], "sub": row.get("work_ko") or row["work"], "text": row["prompt"], "kind": "characters",
            "value": [{key: row[key] for key in ("name", "work", "prompt")}]}


def _draw_character(context: Any, source: Any, args: Any) -> dict[str, Any]:
    found = _people(context, source, args, "--random", "--limit=1")
    if not found["characters"]:
        raise RemoteError("no_matches", "No character fits")
    return {**_person(found["characters"][0]), "of": found["total"], "unit": "캐릭터"}


def _find_characters(context: Any, source: Any, args: Any) -> dict[str, Any]:
    found = _people(context, source, args, f"--limit={MOST}", *([] if args.query.strip() else ["--random"]))
    return {"rows": [_person(row) for row in found["characters"]], "total": found["total"]}


def _set(row: dict[str, Any]) -> dict[str, Any]:
    tags = [*row["tags"], *row["add"]]
    return {"label": row["seed"], "sub": KINDS[SETS[row["kind"]]] + (" · 성인" if row["adult"] else ""), "text": ", ".join(tags), "kind": SETS[row["kind"]],
            "id": row["id"], "value": tags}


def _draw_set(context: Any, source: Any, args: Any) -> dict[str, Any]:
    from core import agent_cli
    kind = next(name for name, ours in SETS.items() if ours == args.kind)
    asked = _parsed(args, "preset-sets", f"--kind={kind}", "--count=20", "--", "random", args.query)
    drawn = agent_cli.preset_sets(context, asked)
    adult = bool(set(args.ratings) & set("qe"))
    fitting = [row for row in drawn["sets"] if adult or not row["adult"]]
    if not fitting:
        raise RemoteError("no_matches", "No set fits these ratings")
    return {**_set(random.choice(fitting)), "of": drawn["candidates"], "unit": "세트"}


def _find_sets(context: Any, source: Any, args: Any) -> dict[str, Any]:
    from core import agent_cli
    from core.preset_bench_service import PresetBenchService
    if not args.query.strip():
        kind = random.choice(["outfit", "outfit", "event", "expression", "scene"])
        found = agent_cli.preset_sets(context, _parsed(args, "preset-sets", f"--kind={kind}", "--count=20", "random"))
        return {"rows": [_set(row) for row in found["sets"]], "total": found["candidates"]}
    found = agent_cli.preset_sets(context, _parsed(args, "preset-sets", "--limit=15", "--", "search", args.query))
    service = PresetBenchService(None, thumbs_path=Path(context.runtime_paths.user_root) / "preset-thumbs-not-used.json")
    rows = [_set(service.set_info(name)) for seed in found["seeds"] for name in seed["set_ids"][:3]]
    return {"rows": rows[:MOST], "total": sum(seed["matched_sets"] for seed in found["seeds"]) if found["total"] <= 15 else None}


def _find_tags(context: Any, source: Any, args: Any) -> dict[str, Any]:
    from app.backend.server.autocomplete_commands import search_kr_tags
    from core import agent_tags
    words = agent_tags.words(args.query)
    if not words:
        raise RemoteError("invalid_arguments", "A word is needed")
    agent_tags.prepare(context, source)
    found: dict[str, Any] = {}
    for word in words[:6]:
        for row in search_kr_tags(context, word, limit=MOST // len(words[:6])):
            found.setdefault(row["tag"], row)
    return {"rows": [{"label": row["tag"], "sub": str(row.get("desc") or "").split(".")[0], "text": row["tag"], "kind": "tags", "value": [row["tag"]]}
                     for row in list(found.values())[:MOST]], "total": len(found)}


def _find_artists(context: Any, source: Any, args: Any) -> dict[str, Any]:
    from artist_dictionary import artist_dict
    wanted = " ".join(args.query.replace("_", " ").casefold().split())
    rows = [(name, int(count or 0)) for name, count in artist_dict.items() if wanted in name.replace("_", " ").casefold()]
    if wanted:
        rows.sort(key=lambda row: (row[0].replace("_", " ").casefold() != wanted, -row[1], row[0]))
        shown = rows[:MOST]
    else:
        rows = [row for row in rows if row[1] >= 100]
        shown = random.sample(rows, min(MOST, len(rows)))
    return {"rows": [{"label": name, "sub": f"게시물 {count:,}", "text": name, "kind": "artists", "value": [name]} for name, count in shown], "total": len(rows)}


# -- what was made and found (read from the conversations' own files) --

def _tags_of(result: dict[str, Any]) -> list[str]:
    return [*(tag.lstrip("*") for tag in _split((result.get("conditions") or {}).get("include"))), *(result.get("phrases") or [])]


def log(source: Any, what: str, most: int = 60) -> list[dict[str, Any]]:
    """Newest first: "images" the CLI made, one row per request, or "results" that explore found. Of all conversations."""
    rows: list[dict[str, Any]] = []
    for file in (Path(source.cache_dir) / SESSIONS).glob("*.json"):
        data = Session(source, file.stem).data
        if what == "results":
            for row in data["results"]:
                tags = _tags_of(row)
                if row.get("kind") == "event_map" and tags:
                    rows.append({"time": row["time"], "label": ", ".join(tags), "sub": f"{int(row.get('total') or 0):,}개", "text": ", ".join(tags), "kind": "found",
                                 "session": file.stem, "value": {key: row[key] for key in ("kind", "conditions", "total", "phrases", "scenes") if key in row}})
            continue
        groups: dict[str, list[dict[str, Any]]] = {}
        for row in data["images"]:
            groups.setdefault(row.get("group") or row["id"], []).append(row)
        for made in groups.values():
            last = made[-1]
            rows.append({"time": last["time"], "label": last.get("title") or "이미지", "sub": f"{len(made)}장", "text": last.get("prompt") or "", "kind": "image",
                         "session": file.stem, "image": last["id"], "value": {"file": last.get("file"), "image": last["id"], "session": file.stem}})
    return sorted(rows, key=lambda row: row["time"], reverse=True)[:most]


# -- opening the window --

def open_window(source: Any, session: str) -> dict[str, Any]:
    """Show the window, or bring the one that is open to the front. It takes the file `show` away as soon as it is there."""
    from core import agent_link
    from core.agent_server import update_starting
    if update_starting(agent_link.ROOT):
        raise RemoteError("not_available", "NAIA is being updated; open the remote afterwards")
    if os.environ.get("NAIA_CLI_NO_BROWSER") == "1" or (
            os.name != "nt" and sys.platform != "darwin" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))):
        raise RemoteError("not_available", "Windows cannot be opened from here")
    if importlib.util.find_spec("_tkinter") is None:
        raise RemoteError("not_available", "This Python has no Tk, which the remote needs. Everything else works without it: tell the user, and go on in the chat")
    folder = Path(source.cache_dir) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    sign, log_file = folder / "show", folder / "window.log"
    sign.write_text(session, encoding="utf-8")

    def shown(seconds: float, child: Any = None) -> bool:
        end = time.monotonic() + seconds
        while sign.exists():
            if time.monotonic() > end or child is not None and child.poll() is not None:
                return not sign.exists()
            time.sleep(0.05)
        return True
    from core.agent_remote_window import Only
    only = Only(folder / "window.lock")
    already = not only.held() and shown(3.0)
    only.file.close()
    if not already:
        child = agent_link.detached([sys.executable, "-X", "utf8", str(agent_link.ROOT / "NAIA_cli.py"), "--user-data", str(source.user_root),
                                     "--session", session, "remote", "window"], folder, log_file)
        if not shown(20, child):
            sign.unlink(missing_ok=True)
            raise RemoteError("window_not_opened", f"The remote did not open; see {log_file}")
    return {"opened": True, "already_open": already, "to_user": "Say in one line that the remote is open. There they can draw or look up scenes, characters, "
            "outfits and artists; [채팅에 넘기기] hands one over, and then they say \"고른 걸로 그려줘\" here"}
