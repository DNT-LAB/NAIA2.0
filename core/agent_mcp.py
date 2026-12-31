"""`NAIA_cli.py mcp`: the CLI as a few tools that stay in front of the agent (MCP over stdio, no extra packages).

A small local model does not remember thirty commands, so each tool is one kind of question and its description says when to
use it. Nothing is answered here: a call becomes a CLI command for the resident server (core.agent_link), which is found or
started anew for each call; when NAIA's own files change, a new process takes over the answers (Handover). What the CLI would have to do in its own process runs as a child process, because this one's
stdout belongs to the protocol. `mcp --config` prints the entry for the agent's own configuration; it is never written there.
"""
from __future__ import annotations

import base64
from contextlib import suppress
import hashlib
import io
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

from core import agent_link

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
PATIENCE = 40      # seconds a call may take before it answers "still working"; clients give up after 60
MOST = 16_000      # characters of one answer; clients cut the middle out of longer ones
ABOUT = "NAIA image app on this PC: character looks, tags, prompt ideas, image generation"
INSTRUCTIONS = ("NAIA: always look up scene, tag and character questions before answering. Use only returned evidence. Use cases for separate requests in one call, never write loops. count = images, people = people per image. Characters (looks, who has these looks, who is in this work): `character`. "
                "How to picture something, which tags, how many posts, which scenes there are: `explore`, with the user's own words. "
                "A prompt without an image: `random_prompt`, never your own. An image: `generate` with scene and characters, or from a result of explore; it writes the prompt from real posts, so do not "
                "write one from memory. If the user shows a picture and means that person, style or outfit (\"이 캐릭터가\", \"이 그림체로\", 캐릭터 레퍼런스), do not describe it in words: `generate` with "
                "references; before the first one read `more` [\"guide\", \"reference\"]. Pictures the user made before, and changing a part of one: `image`. An own art style, artist mixes (그림체, 작가 믹스): `more` [\"guide\", \"style\"] first. If the user wants own tools with it (tagger, rembg) or NAIA to work differently, their way comes first: `more` [\"guide\", \"extend\"]. Generate only when the user asks for an image. The user only chats and sees none of this: answer in their "
                "language, without tool names, commands, options or ids. Tags and prompt text may be named.")

_TEXT, _NUMBER, _YES = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}


def _described(kind: dict[str, Any], text: str, **more: Any) -> dict[str, Any]:
    return {**kind, "description": text, **more}


_RATINGS = _described(_TEXT, "g, s, q, e")
_PEOPLE = _described(_NUMBER, "People per image", enum=[1, 2, 3, 4, 5])
_DEPTH = _described(_NUMBER, "Draft steps (count, lift)", minimum=1, maximum=5)
_CASES = {"type": "array", "maxItems": 10, "items": {"type": "object", "properties": {
    "scene": _TEXT, "characters": {"type": "array", "items": _TEXT}, "people": {"type": "integer", "enum": [1, 2, 3, 4, 5]}, "count": {"type": "integer", "minimum": 1, "maximum": 10}, "depth": _NUMBER,
    "exclude": _TEXT, "from": _TEXT, "no_post": _YES, "leave_out": _TEXT}, "additionalProperties": False},
    "description": "One per scene/cast + shared scene. Count per case, 10 total. No refs, artists or shifts."}
_PRESET = {"preset": _described(_TEXT, "Session preset, kept after preview"),
           "preset_once": _described(_YES, "Once only")}

# name -> (when to use it, its arguments, the required ones, only reads)
TOOLS: dict[str, tuple[str, dict[str, Any], list[str], bool]] = {
    "character": (
        "FIRST for names, looks, works. Use deep:true for companions and weapons of one character.",
        {"query": _described(_TEXT, "Looks, work or name. Keep Korean. Comma = AND"),
         "exclude": _described(_TEXT, "Looks or works to leave out"),
         "gender": _described(_TEXT, "Gender", enum=["girl", "boy", "other"]),
         "deep": _described(_YES, "Archive co-occurrence"),
         "ratings": _described(_TEXT, "Deep research only, default g"),
         "random": _described(_YES, "True for any or random. Query optional"),
         "limit": _described(_NUMBER, "Default 8, up to 50"),
         "offset": _described(_NUMBER, "Next page"),
         "show_page": _described(_YES, "Browse all on request"),
         "picked": _described(_YES, "User's selection, no query")}, [], True),
    "explore": (
        "FIRST for scene/pose/tags. Looks up only: a prompt comes from random_prompt. Check intent, Draft, dictionary, E621. Use exact_posts. Resolve missing terms.",
        {"words": _described(_TEXT, "User's words, untranslated, comma list"),
         "from": _described(_TEXT, "Continue r6 or depth r6.2"), "people": _PEOPLE, "depth": _DEPTH,
         "resolve": {"type": "array", "items": {"type": "object", "properties": {"ko": _TEXT, "en": _TEXT, "literal": _YES},
                     "required": ["ko", "en"], "additionalProperties": False}, "description": "With from, original span and ONE English tag. Only for a user-confirmed free phrase use literal:true"},
         "compare": {"type": "array", "items": {"anyOf": [_TEXT, {"type": "object", "properties": {"scene": _TEXT, "people": _PEOPLE, "depth": _NUMBER},
                     "required": ["scene"], "additionalProperties": False}]}, "description": "Separate Draft searches"},
         "exclude": _TEXT, "ratings": _RATINGS}, [], True),
    "tags": ("English/Korean tag lookup. Scenes use explore.",
             {"words": _described(_TEXT, "Comma list: \"도서관, 책, 안경\""), "limit": _described(_NUMBER, "Per word, default 5")}, ["words"], True),
    "tag_sets": ("Outfits, events, pairs, expressions, backgrounds. word=id shows tags.",
                 {"kind": _described(_TEXT, "Category", enum=["outfit", "event", "link", "expression", "scene"]),
                  "word": _described(_TEXT, "Tag or Korean name (\"교복\"). Omit for random sets"),
                  "random": _described(_YES, "Any set (무작위, 랜덤)")}, ["kind"], True),
    "random_prompt": ("Any request for a prompt: never write one yourself, show the returned one. Draft prompts only. Keep every requested action and object, in Korean or short English tags. Use cases for separate wishes.",
                      {"scene": _TEXT, "characters": {"type": "array", "items": _TEXT}, "people": _PEOPLE, "cases": _CASES, "depth": _DEPTH,
                       "query": _described(_TEXT, "Archive only"), "exclude": _TEXT, "ratings": _RATINGS, "from": _TEXT,
                       "count": _NUMBER, "no_post": _YES, "leave_out": _TEXT, **_PRESET}, [], False),
    "generate": (
        "Images on request after setup. Do not write a prompt or looks yourself. Use cases. Poll job, never resubmit.",
        {"scene": _described(_TEXT, "Wish without names/looks, English tags or phrases. With from, additions only"),
         "people": _PEOPLE, "cases": _CASES, "depth": _DEPTH,
         "plan": _described(_TEXT, "Only preview plan id to generate once"),
         "no_post": _described(_YES, "True for detailed scenes. Else Draft"),
         "leave_out": _described(_TEXT, "Drop unrelated tags from check_first"),
         "picked": _described(_YES, "고른 걸로, 넘긴 걸로. May add scene"),
         "from": _described(_TEXT, "r6 or r6.2 (depth 2). No repeated tags"),
         "characters": {"type": "array", "items": _TEXT, "description": "One name, list number or custom (girl, black hair). Only requested looks. "
                        "2+ PEOPLE: place each. 25x25 grid A1-Y25, center M13. rumia @ grid H13, flandre scarlet @ grid R13. "
                        "Solo: only on request (@ left). Last image: C1 @ nudge left or C1 @ move to grid J13. "
                        "Comic: FIRST more [\"guide\", \"comic\"]. One call with rows. rumia @ panel 1, C1 @ panel 2 left. "
                        "Speech: rumia, \"Hi!\". Thing: object, mug @ bottom"},
         "rows": _described(_TEXT, "Comic: panels per row from the top, \"1 2 1\""),
         "references": {"type": "array", "items": _TEXT, "description": "NovelAI V4.5/V5. FIRST more [\"guide\", \"reference\"]. "
                        "One string per picture: PICTURE, character (includes clothes) or PICTURE, character, clothes off (new clothes in scene), "
                        "PICTURE, style or PICTURE, outfit (V5). PICTURE is a file, g1, or a saved reference. Ask when unclear. "
                        "No guessed looks. Tell user 5 Anlas per reference per image"},
         "artists": {"type": "array", "items": _TEXT, "description": "Samples of art styles; FIRST read more [\"guide\", \"style\"]. One entry = one image: "
                     "[\"wlop\", \"wlop:0.9, ask (askzy):0.5\"]. Without scene: the last picture again"},
         "exact_prompt": _described(_TEXT, "Only a whole prompt the user dictated; replaces scene and the preset's tags"),
         "ratings": _RATINGS, "exclude": _described(_TEXT, "Tags the post must not have"),
         "negative": _described(_TEXT, "Replaces the preset's negative; omit it"),
         "count": _described(_NUMBER, "Images, not people. 1-10"), "width": _NUMBER, "height": _NUMBER,
         "size": _described(_TEXT, "Omit it: the app's settings decide. random = 랜덤 해상도; post = the source post's shape", enum=["random", "post", "preset"]),
         "seed": _NUMBER,
         **_PRESET,
         "output": _described(_TEXT, "New PNG path; omit it"),
         "dry_run": _described(_YES, "Only check request and cost")}, [], False),
    "image": (
        "Find/repeat/upscale/enhance/inpaint via browser. Counts only. Moving uses generate.",
        {"words": _described(_TEXT, "User's words verbatim"),
         "change": _described(_TEXT, "English tags for replacement. User marks the area"),
         "picture": _described(_TEXT, "Which one: \"g2\", an image made here, or a file the user gave")}, ["words"], True),
    "look": (
        "For vision models. Preview a result, or "
        "preview positions for free.",
        {"image": _described(_TEXT, "\"g1\", or a file"),
         "characters": {"type": "array", "items": _TEXT, "description": "As for generate: \"rumia @ left\""},
         "rows": _described(_TEXT, "As for generate")}, [], True),
    "save": (
        "On request only: save a preset, character or reference for later in NAIA.",
        {"what": _described(_TEXT, "Which", enum=["preset", "character", "reference"]),
         "name": _described(_TEXT, "The user's name for it; ask if none"),
         "from": _described(_TEXT, "An image made here (\"g3\") or a sample's number (\"2\"). Not for preset: a file"),
         "as": _described(_TEXT, "reference only", enum=["character", "style", "outfit"]),
         "prompt": _described(_TEXT, "character: looks as tags, if asked for"),
         "replace": _described(_YES, "Only after the user said yes to overwriting")}, ["what", "name", "from"], False),
    "job": ("Wait for status/result",
            {"id": _TEXT, "cancel": _described(_YES, "Stop before the next image")}, ["id"], False),
    "setup": (
        "Before first generation or on needs. Ask each ask and pass then as run. On resumed say only summary.",
        {"run": {"type": "array", "items": _TEXT, "description": "then list, [\"options\"], [\"options\",\"set\",NAME,VALUE], [\"server\",\"stop\"], [\"remote\"] or [\"connections\",\"use\",ENGINE,\"--app-preset\"] to reset"},
         "show_page": _described(_YES, "Settings page only on request"),
         "wait": _described(_YES, "Wait for selection")}, [], False),
    "more": (
        "Other read-only commands: [\"presets\"], [\"models\"], [\"picked\"], [\"e621\",\"show\",\"tail\"], [\"artists\",\"tag\"], "
        "[\"library\",\"list\",\"--kind\",\"reference\"], [\"inspect\",\"file.png\"], [\"viewpoint\",\"--view\",\"rear\"], [\"search\",\"tag\"]. Add --help for options.",
        {"words": {"type": "array", "items": _TEXT}}, ["words"], True),
}
# What `more` may run: command -> allowed actions, or None for a command that only reads.
READS: dict[str, tuple[str, ...] | None] = {
    "combos": None, "artists": None, "viewpoint": None, "e621": None, "event-map": None, "preset-sets": None, "presets": None, "models": None,
    "library": None, "inspect": None, "wildcards": None, "tags": None, "search": None, "thumbs": ("kinds", "categories", "search"),
    "workflow": ("status", "models"), "profile": ("status",), "assets": ("list",), "connections": ("status",), "session": ("show",), "guide": None, "picked": None}
SEEN = {".jpg": "image/jpeg", ".png": "image/png"}
ANSWERS = {"connections": ("status", "use"), "profile": ("use", "share"), "assets": ("install", "list"), "setup": None, "workflow": ("status", "models"),
           "options": ("show", "set", "reset"), "server": ("status", "stop"), "remote": ("open",)}


class Refused(ValueError):
    pass


def _failed(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def _whole(given: dict[str, Any], name: str, default: int, most: int) -> int:
    value = given.get(name, default)
    if isinstance(value, str) and value.strip().isdecimal():   # small models quote numbers
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise Refused(f"{name} must be a whole number")
    return min(value, most)


def _words(given: Any, allowed: dict[str, tuple[str, ...] | None], what: str) -> list[str]:
    if not isinstance(given, list) or not given or not all(isinstance(word, str) for word in given):
        raise Refused(f"{what} must be a list of words, for example [\"presets\"]")
    if given[0] == "characters":   # its page replaces what the user is choosing from
        raise Refused("Use the tool character")
    if given[0] not in allowed:
        raise Refused(f"{given[0]} is not available here. Available: {', '.join(allowed)}")
    return given


def _unpacked(value: Any) -> Any:
    """Small models put a list into a string: "[\\"비\\", \\"우산\\"]"."""
    if isinstance(value, str) and value.strip().startswith("[") and value.strip().endswith("]"):
        with suppress(ValueError):
            rows = json.loads(value)
            return rows if isinstance(rows, list) else value
    return value


def _options(given: dict[str, Any], *names: str) -> list[str]:
    """--name=value: a value may begin with a dash. Lists of tags may come as JSON lists."""
    rows = []
    for name in names:
        value = _unpacked(given.get(name))
        if isinstance(value, list):
            value = ", ".join(str(item) for item in value)
        if value not in (None, ""):
            rows.append(f"--{name}={value}")
    return rows


def _query(given: dict[str, Any], name: str = "query") -> str:
    value = _unpacked(given.get(name)) or ""
    return ", ".join(str(item) for item in value) if isinstance(value, list) else str(value)


def _cases(given: dict[str, Any], name: str = "cases") -> list[str]:
    if name not in given:
        return []
    cases = _unpacked(given[name])
    if not isinstance(cases, list) or not 1 <= len(cases) <= 10:
        raise Refused(f"{name} must contain 1 to 10 entries")
    if name == "compare" and not all(isinstance(text, dict) or isinstance(text, str) and text.strip() for text in cases):
        raise Refused("compare needs search phrases or objects with scene and people")
    if name == "cases":
        if any(not isinstance(case, dict) for case in cases):
            raise Refused("Give an object per case, with scene or characters")
        if sum(_whole(case, "count", 1, 11) for case in cases) > 10:
            raise Refused("Give at most 10 images or prompts in total")
    return ["--cases=" + json.dumps(cases, ensure_ascii=False)]


def command(tool: str, given: dict[str, Any], folder: Path) -> list[str]:
    """The CLI words for one tool call."""
    if tool == "character":
        if "deep" in given and not isinstance(given["deep"], bool):
            raise Refused("deep must be a boolean")
        if given.get("deep") and given.get("picked"):
            raise Refused("Research needs one character name")
        if given.get("picked"):
            return ["characters", "--picked"]
        # One name needs one row; `about` has the details.
        return ["characters", *_options(given, "exclude", "gender", "ratings"), *(["--deep"] if given.get("deep") else []), f"--limit={max(1, _whole(given, 'limit', 8, 50))}",
                f"--offset={_whole(given, 'offset', 0, 10**6)}", *(["--random"] if given.get("random") else []),
                *(["--page"] if given.get("show_page") else []), "--", _query(given)]
    if tool == "tags":
        return ["tags", f"--limit={max(1, _whole(given, 'limit', 5, 20))}", "--", _query(given, "words")]
    if tool == "explore":
        if not given.get("words") and not given.get("from") and not given.get("compare") and not given.get("people"):
            raise Refused("explore needs words, or from")
        resolution = ["--resolve=" + json.dumps(_unpacked(given["resolve"]), ensure_ascii=False)] if "resolve" in given else []
        return ["draft", *_options(given, "from", "exclude", "ratings", "people", "depth"), *resolution, *_cases(given, "compare"), "--", _query(given, "words")]
    if tool == "tag_sets" and re.fullmatch(r"[a-z]+-.+-\d+", _query(given, "word")):
        return ["preset-sets", "text", "--id=" + _query(given, "word")]
    if tool == "tag_sets":
        from core.agent_characters import by_chance
        word = _query(given, "word").strip()
        if given.get("random") or not word or by_chance(word)[1]:
            return ["preset-sets", *_options(given, "kind"), "--count=6", "--", "random", word]
        return ["preset-sets", *_options(given, "kind"), "--limit=12", "--", "search", _query(given, "word")]
    if tool in ("random_prompt", "generate"):
        if any(key in given and not isinstance(given[key], bool) for key in ("preset_once", "dry_run", "no_post")):
            raise Refused("preset_once, dry_run and no_post must be booleans")
        if tool == "generate" and "plan" in given:
            if not given["plan"] or set(given) - {"plan", "dry_run", "output"}:
                raise Refused("Give only the plan id. It already includes the cast, counts, preset and settings")
            return [*([] if given.get("dry_run") else ["--no-wait"]), "generate", *_options(given, "plan", "output"),
                    *(["--dry-run"] if given.get("dry_run") else [])]
        cases = _cases(given)
        preset = _options(given, "preset")
        if preset:
            preset.append("--preset-once" if given.get("preset_once") else "--remember-preset")
        count = _whole(given, "count", 1, 101)
        if not 1 <= count <= 10:
            raise Refused("Give 1 to 10 images or prompts per call, or counts inside cases")
        people = _unpacked(given.get("characters")) or []
        people = [people] if isinstance(people, str) else people
        if not isinstance(people, list) or not all(isinstance(person, str) for person in people):
            raise Refused("characters must be a list of names")
        if tool == "random_prompt":
            scene = given.get("scene") is not None or people or given.get("people") or given.get("no_post") or given.get("leave_out") or cases
            return ["random", *_options(given, "query", "exclude", "ratings", "from", "people", "depth"),
                    *(["--leave-out=" + str(given["leave_out"])] if given.get("leave_out") else []), *preset, *cases,
                    *([f"--scene={_query(given, 'scene')}"] if scene else []), *(["--no-post"] if given.get("no_post") else []),
                    *(f"--character={person}" for person in people), f"--count={count}"]
        if given.get("exact_prompt") and (given.get("scene") or given.get("from") or given.get("picked")):
            raise Refused("Give scene or from, or exact_prompt when the user dictated the whole prompt; not both")
        mixes = _unpacked(given.get("artists")) or []
        mixes = mixes if isinstance(mixes, list) else [mixes]
        if not all(isinstance(mix, str) for mix in mixes):
            raise Refused("artists must be a list, one entry per image: [\"wlop\", \"wlop:0.9, ask (askzy):0.5\"]")
        if mixes and given.get("exact_prompt"):
            raise Refused("artists needs scene, not exact_prompt")
        if not cases and not mixes and not any(given.get(name) for name in ("exact_prompt", "scene", "characters", "from", "references", "picked")) and given.get("scene") is None:
            raise Refused("generate needs scene, characters or both")
        what = [f"--prompt={given['exact_prompt']}"] if given.get("exact_prompt") else [
            *(["--again"] if mixes and not any(given.get(name) for name in ("scene", "from", "characters", "references", "picked")) else [f"--scene={_query(given, 'scene')}"]),
            *(["--picked"] if given.get("picked") else []),
            *(["--no-post"] if given.get("no_post") else []), *([f"--leave-out={_query(given, 'leave_out')}"] if given.get("leave_out") else []),
            *_options(given, "ratings", "exclude", "from", "rows"), *(f"--artists={mix}" for mix in mixes)]
        pictures = _unpacked(given.get("references")) or []
        pictures = pictures if isinstance(pictures, list) else [pictures]
        if not all(isinstance(picture, (str, dict)) for picture in pictures):
            raise Refused("references must be a list of {\"image\": \"C:/file.png\", \"as\": \"character\"}")
        output = given.get("output") or str(folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() // 1000 % 1000:03d}.png")
        return [*([] if given.get("dry_run") else ["--no-wait"]), "generate", *what,
                *(["--negative=" + str(given["negative"])] if given.get("negative") is not None else []),
                *_options(given, "width", "height", "size", "seed", "people", "depth"), *preset, *cases, *(f"--character={person}" for person in people),
                *(f"--reference={picture if isinstance(picture, str) else json.dumps(picture, ensure_ascii=False)}" for picture in pictures),
                f"--count={1 if mixes else count}", f"--output={output}", *(["--dry-run"] if given.get("dry_run") else [])]
    if tool == "image":
        if re.search(r"옮[겨기길]|(더|조금|살짝|약간)\s*(왼쪽|오른쪽|위|아래)(으?로)|\b(move|shift)\b", str(given.get("words") or "")):
            raise Refused("Nothing is searched for that. To shift somebody in the last image call generate with only characters: [\"NAME @ more left\"] "
                          "(or more right, more up, more down)")
        return ["image", *_options(given, "change", "picture"), "--", _query(given, "words")]
    if tool == "look":
        people = _unpacked(given.get("characters")) or []
        people = [people] if isinstance(people, str) else people
        if not isinstance(people, list) or not all(isinstance(person, str) for person in people):
            raise Refused("characters must be a list like [\"rumia @ left\"]")
        return ["look", *(f"--character={person}" for person in people), *_options(given, "rows"), "--", _query(given, "image")]
    if tool == "save":
        return ["save", *_options(given, "from", "as", "prompt"), *(["--replace"] if given.get("replace") else []), "--", _query(given, "what"), _query(given, "name")]
    if tool == "job":
        return ["jobs", *(["--cancel"] if given.get("cancel") else []), "--", _query(given, "id")]
    if tool == "setup":
        if given.get("run"):
            return _words(given["run"], ANSWERS, "run")
        return ["setup", *(["--page"] if given.get("show_page") else []), *(["--wait"] if given.get("wait") else [])]
    if tool == "more":
        return _words(given.get("words"), READS, "words")
    raise Refused(f"No tool {tool}")


def _allowed(args: Any, allowed: dict[str, tuple[str, ...] | None]) -> None:
    """Checked on the parsed command, so that no spelling gets around it."""
    actions = allowed.get(args.command, ())
    if actions is not None and getattr(args, "action", None) not in actions:
        raise Refused(f"{args.command} {getattr(args, 'action', '') or ''} is not available here".replace("  ", " "))


def tidy(tool: str, payload: dict[str, Any]) -> dict[str, Any]:
    """The answer in the words of these tools, without what an agent does not need at every call."""
    if tool == "setup":
        at = payload.get("result") if payload.get("ok") else (payload.get("error") or {}).get("details")
        page = at.get("page") if isinstance(at, dict) else None
        if isinstance(page, dict):
            page.update({"show": "setup with show_page: true"}, **({"next": "setup with wait: true"} if "next" in page else {}))
    profile = payload.get("profile") or {}
    warning = {key: profile[key] for key in ("warning", "mode_note") if profile.get(key)}
    if not payload.get("ok"):
        out = {"ok": False, "error": payload.get("error"), **warning}
        details = (payload.get("error") or {}).get("details")
        if isinstance(details, dict) and details.pop("resume", None):
            out["next"] = "Ask the user each `ask`, pass that answer's `then` to setup as run, then call this tool again"
        return out
    result = payload.get("result")
    if not isinstance(result, dict):
        return {"result": result}
    result = {**warning, **result}
    if result.get("cases"):
        cases = []
        for row in result["cases"]:
            case = {name: row[name] for name in ("case", "result", "people", "persons", "exact_posts", "counted_tags", "not_counted", "count_note",
                                                 "posts", "read", "dictionary", "e621", "add", "scenes", "written_as_words", "depths", "intent", "preset_additions",
                                                 "warnings", "cast", "count", "check_first", "cost", "image", "output", "prompt", "negative_prompt") if name in row}
            if row.get("items"):
                case["items"] = [{name: item[name] for name in ("prompt", "negative_prompt", "image", "output", "depths", "preset_additions", "same_prompt_as") if name in item} for item in row["items"]]
            if row.get("made_from"):
                case["source"] = {key: value for key, value in row["made_from"].items() if key in ("source", "method", "posts", "posts_have", "people", "persons", "why")}
            cases.append(case)
        return {**{key: value for key, value in result.items() if key != "cases"}, "cases": cases}
    if tool == "setup" and "engine" in result:
        result["naia_folder"] = profile.get("user_data")
        if result.get("resumed"):   # nothing to choose: a long answer would be read out to the user
            for key in ("data", "rule", "presets", "needs", *(key for key in ("optional", "workflow") if not result.get(key))):
                result.pop(key, None)
            result = {"summary": result.pop("summary"), "to_user": "Say `summary` in one line with all three: folder, engine and preset. No list, "
                      "no address. Then go on with what they asked", **result}
        if result.get("needs"):
            result["next"] = "Ask the user each `ask`, then pass that answer's `then` to setup as run"
    if tool == "character":
        if "order" in result:
            result["order"] = result["order"].replace("--random draws", "random: true draws").replace("same command", "same call")
        if result.get("waiting"):
            result.update(next="character with picked: true", note="The user has not handed over a choice yet. Ask them to choose on the page and press its blue button.")
        page = result.get("page")
        if isinstance(page, dict) and page.get("address"):
            result["page"] = {**page, "next": "character with picked: true",
                              "note": ("" if page.get("opened") else "Not opened by itself: give the user this address first. ")
                              + "The user sees all of them as pictures there and can choose. Say so in your answer, with the address; no long table is "
                              "needed. When they say they have chosen, call `next`."}
        if isinstance(result.get("picture"), dict):
            result["picture"]["note"] = result["picture"]["note"].replace("run the same command with --page", "call this again with show_page: true")
        if result.get("about") and result.get("total") == 1:
            result.pop("characters", None)
    if tool == "tags":   # a character whose description only mentions the word is not the tag for it
        for row in result.get("queries") or [result]:
            row["tags"] = [{key: tag[key] for key in ("tag", "count", "desc") if tag.get(key)}
                           for tag in sorted(row.get("tags") or [], key=lambda tag: tag.get("cat") == "character")]
    if tool == "more" and isinstance(result.get("presets"), list) and "items" in result:
        result.pop("items")
        result["presets"], result["total"] = result["presets"][:20], len(result["presets"])
    if tool == "explore":
        name = result["result"]
        if result.get("intent", {}).get("unresolved"):
            result["next"] = (f'If a term is invented or ambiguous, ask the user its meaning and wait. Do not guess. '
                              f'Once clear, use explore from "{name}" with resolve. Use one English tag per span, no commas.')
        else:
            result["next"] = (f'Asked for a prompt? Not done yet: call random_prompt with from "{name}" (or a numbered depth) and show its prompt unchanged. '
                              f'Never put one together from these tags. Otherwise answer with findings. generate takes the same from, only on request.')
    if tool == "random_prompt":
        result.pop("dataset", None)
        if result.pop("continue", None) and result.get("result"):
            result["next"] = f"random_prompt with from: \"{result['result']}\""
    if tool in {"generate", "job"} and result.get("cast"):   # the same people, with where they went
        for row in [result, *(result.get("items") or [])]:
            row.pop("characters", None)
    if tool in {"tags", "tag_sets", "character", "random_prompt"} and "to_user" not in result:
        result["to_user"] = "Plain words in the user's language; no tool names or ids"
    if tool in {"generate", "job"} and result.get("job") and result.get("state") != "done":
        result["next"] = "job with this id. Do not call generate again"
    if "preset" in result:
        result = {"preset": result["preset"], **({"preset_remembered": result["preset_remembered"]} if "preset_remembered" in result else {}), **result}
    return result


def seen(tool: str, answer: dict[str, Any]) -> list[dict[str, str]]:
    """The picture itself, for a model that can see; the others have the words."""
    if tool != "look" or not answer.get("picture"):
        return []
    file = Path(answer["picture"]["file"])
    try:
        return [{"type": "image", "data": base64.b64encode(file.read_bytes()).decode("ascii"), "mimeType": SEEN[file.suffix.lower()]}]
    except (OSError, KeyError):
        return []


def written(answer: dict[str, Any]) -> str:
    text = json.dumps(answer, ensure_ascii=False, separators=(",", ":"))
    layered = "cases" in answer or "depths" in answer or (
        isinstance(answer.get("items"), list) and any(isinstance(row, dict) and "depths" in row for row in answer["items"]))
    if len(text) > MOST and layered:
        # Keep the path, its verified counts and any unresolved terms ahead of examples,
        # repeated negative prompts and alternative shortlists.
        def compact(row):
            folded = {k: v for k, v in row.items() if k not in ("negative_prompt", "depth_note")}
            if row.get("depths"):
                folded["depths"] = [{k: v for k, v in step.items() if k != "candidates"} for step in row["depths"]]
            for key in ("items", "cases"):
                if isinstance(row.get(key), list):
                    folded[key] = [compact(item) if isinstance(item, dict) else item for item in row[key]]
            return folded
        answer = compact(answer)
        answer["shortened"] = "Repeated negatives and alternatives omitted. Do not regenerate."
        text = json.dumps(answer, ensure_ascii=False, separators=(",", ":"))
    if len(text) > MOST and answer.get("cases"):
        # Keep every case visible, especially the last one. Never lose the list of saved files.
        small = {key: value for key, value in answer.items() if key != "cases"}
        small["shortened"] = "Details shortened. Never repeat generation to recover text."
        small["cases"] = [{key: row[key] for key in ("case", "result", "exact_posts", "posts", "people", "count", "image", "output", "depths") if key in row}
                          for row in answer["cases"]]
        for short, row in zip(small["cases"], answer["cases"]):
            if row.get("intent", {}).get("unresolved"):
                short["unresolved"] = row["intent"]["unresolved"]
            if row.get("items"):
                short["items"] = [{k: item[k] for k in ("image", "output", "depths", "same_prompt_as") if k in item} for item in row["items"]]
        budget = max(0, (MOST - len(json.dumps(small, ensure_ascii=False)) - 400) // len(answer["cases"]))
        for short, row in zip(small["cases"], answer["cases"]):
            allowance = len(json.dumps(short, ensure_ascii=False)) + budget
            for key in ("counted_tags", "not_counted", "persons", "warnings", "preset_additions", "prompt", "items", "read", "add", "dictionary", "e621", "scenes", "cast"):
                if key in row and len(json.dumps({**short, key: row[key]}, ensure_ascii=False)) <= allowance:
                    short[key] = row[key]
        text = json.dumps(small, ensure_ascii=False, separators=(",", ":"))
    if len(text) > MOST and layered:
        def essentials(row):
            copy = {k: row[k] for k in ("case", "result", "preset", "plan", "count", "people", "posts", "exact_posts",
                                               "image", "output", "executed", "job", "cost", "same_prompt_as") if k in row}
            missing = row.get("unresolved") or row.get("intent", {}).get("unresolved")
            if missing:
                copy["unresolved"] = missing
            if row.get("depths"):
                copy["depths"] = [{k: step[k] for k in ("chosen", "after", "lift", "result") if k in step} for step in row["depths"]]
            for key in ("cases", "items"):
                if isinstance(row.get(key), list) and all(isinstance(x, dict) for x in row[key]):
                    copy[key] = [essentials(x) for x in row[key]]
            return copy
        text = json.dumps({**essentials(answer), "shortened": "Summary only. Do not repeat generation."},
                          ensure_ascii=False, separators=(",", ":"))
    return text if len(text) <= MOST else text[:MOST] + "\n[cut: ask for less, with a smaller limit or more words]"


class Call:
    def __init__(self) -> None:
        self.cancelled, self.finished = threading.Event(), threading.Event()
        self.attached = threading.Event()   # a possible late job/child has seen cancellation
        self.stop_guard = threading.Lock()
        self.stop_sent = False
        self.repeatable = False
        self.job, self.child = "", None   # what a cancellation has to stop
        self.makes = False                # an image, which may be paid for: see serve()


class Bridge:
    """Runs tool calls. Several may wait at the same time; the server does one command after the other."""

    def __init__(self, given: Any):
        self.given = given
        self.base = [word for name in ("user_data", "mode", "session") if getattr(given, name) for word in ("--" + name.replace("_", "-"), str(getattr(given, name)))]
        self.last: bytes | None = None
        self.last_guard = threading.Lock()

    def _args(self) -> Any:
        return SimpleNamespace(user_data=self.given.user_data, mode=self.given.mode, session=self.given.session)

    def folder(self) -> Path:
        from core import agent_profile
        return agent_profile.resolve(self._args())[0].user_root / "cli_images"

    def warm(self) -> None:
        with suppress(Exception):   # the first call tries again and reports
            agent_link.connect(self._args())

    def _child(self, words: list[str], call: Call) -> dict[str, Any]:
        """The whole CLI as its own process: for commands the server does not take, or when there is no server."""
        if call.cancelled.is_set():
            return _failed("cancelled", "Cancelled")
        child = subprocess.Popen([sys.executable, "-X", "utf8", str(agent_link.ROOT / "NAIA_cli.py"), *words], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        call.child = child
        if call.cancelled.is_set():   # it arrived while Popen was starting
            self.stop(call)
        call.attached.set()
        out, _ = child.communicate()
        if call.cancelled.is_set():
            return _failed("cancelled", "Cancelled")
        text = out.decode("utf-8", "replace").strip()
        try:
            payload = json.loads(text.splitlines()[-1])
            return payload if isinstance(payload, dict) else _failed("execution_failed", "Unexpected answer")
        except (ValueError, IndexError):   # --help is text
            return {"ok": True, "result": {"text": text}} if text else _failed("execution_failed", f"The CLI ended with code {child.returncode}")

    def _cli(self, words: list[str], call: Call, allowed: dict[str, tuple[str, ...] | None] | None = None) -> dict[str, Any]:
        argv = [*self.base, *words]
        try:
            args, stdin, problem = agent_link.understand(argv)
        except SystemExit:   # --help, in any spelling
            return self._child([words[0], "--help"], call)
        if args is None:
            return _failed(getattr(problem, "code", "invalid_arguments"), str(problem))
        if allowed is not None:
            _allowed(args, allowed)
        call.makes = args.command == "generate"
        # Use the parsed command so tag_sets without a word and "more preset-sets random"
        # follow the same rule, even when a small pool draws the same item twice.
        call.repeatable = args.command != "random" and not (args.command == "preset-sets" and args.action == "random")
        if args.command == "characters":
            from core.agent_characters import by_chance
            call.repeatable = not (args.picked or args.random or by_chance(args.query)[1])

        def started(job: str) -> None:
            call.job = job
            if call.cancelled.is_set():
                self.stop(call)
            call.attached.set()
        if call.cancelled.is_set():
            return _failed("cancelled", "Cancelled")
        outcome, why = agent_link.outcome_of(args, argv, stdin, started=started, patience=PATIENCE)
        if outcome is not None:
            return outcome[0]
        return self._child([*(["--no-server"] if why else []), *argv], call)

    def _job(self, job: str, call: Call, *, known: bool) -> dict[str, Any]:
        """Wait a while for a generation; it goes on by itself when this gives up. `known`: this call started it, so its id must
        reach the agent even if the server cannot be asked just now; an agent without the id would generate again."""
        end = time.monotonic() + PATIENCE
        while True:
            payload = self._cli(["jobs", "--", job], Call())
            row = payload.get("result") if payload.get("ok") else None
            if (row is None and not known) or (row and row.get("state") == "done") or call.cancelled.is_set() or time.monotonic() > end:
                break
            time.sleep(0.5)
        if row is None and known:
            return {"ok": True, "result": {"job": job, "state": "unknown", "problem": payload.get("error"),
                                           "note": "The generation was accepted, but its state could not be read."}}
        if isinstance(row, dict) and row.get("state") == "done" and isinstance(row.get("payload"), dict):
            return row["payload"]
        if isinstance(row, dict):
            row.pop("payload", None), row.pop("code", None)
            row["job"] = row.pop("id", job)
        return payload

    def run(self, tool: str, given: dict[str, Any], call: Call) -> dict[str, Any]:
        reads = tool in TOOLS and TOOLS[tool][3]
        try:
            payload = self._cli(command(tool, given, self.folder() if tool == "generate" else Path()), call,
                                {"more": READS, "setup": ANSWERS}.get(tool))
            if tool == "generate" and payload.get("ok") and set(payload["result"]) >= {"job", "state"}:
                payload = self._job(payload["result"]["job"], call, known=True)
            elif tool == "job" and not given.get("cancel") and payload.get("ok"):
                payload = self._job(str(given["id"]), call, known=False)
        except Refused as exc:
            return _failed("invalid_arguments", str(exc))
        answer = tidy(tool, payload)
        signature = None
        if reads and call.repeatable and payload.get("ok"):
            # Keep no copy of the user's previous answer. Even deterministic lookups may
            # change between calls when their underlying files or selection change.
            signature = hashlib.sha256(json.dumps([tool, given, answer], ensure_ascii=False, sort_keys=True).encode()).digest()
        with self.last_guard:
            again, self.last = signature is not None and signature == self.last, signature
        return {"again": "You just asked this; the answer is the same. Answer the user with it.", **answer} if again else answer

    def stop(self, call: Call) -> None:
        call.cancelled.set()
        # A notification and the late job/child callback can see each other in either order.
        with call.stop_guard:
            if call.stop_sent or (call.child is None and not call.job):
                return
            call.stop_sent = True
        if call.child is not None:
            with suppress(OSError):
                call.child.terminate()   # a child this process started
        if call.job:
            link = agent_link.Link.read(agent_link.folder_of(self._args()))
            if link:
                with suppress(Exception):
                    link.ask("POST", f"jobs/{call.job}/cancel", {})


class Protocol:
    def __init__(self, bridge: Bridge, out: Any):
        self.bridge, self.out = bridge, out
        self.guard = threading.Lock()
        self.calls: dict[Any, Call] = {}
        self.stopping: list[threading.Thread] = []

    def finish_cancellations(self) -> None:
        # EOF can immediately follow a cancellation, even before a job ID arrives. One
        # shared bound covers /run (15s) and /cancel (5s), irrespective of request count.
        deadline = time.monotonic() + 21
        for call in list(self.calls.values()):
            if call.cancelled.is_set():
                call.attached.wait(max(0, deadline - time.monotonic()))
        for thread in self.stopping:
            thread.join(max(0, deadline - time.monotonic()))

    def send(self, message: dict[str, Any]) -> None:
        self.write(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode("utf-8") + b"\n")

    def write(self, data: bytes) -> None:
        with self.guard, suppress(OSError, ValueError):   # the client went away
            self.out.write(data)
            self.out.flush()

    def _call(self, identifier: Any, call: Call, params: dict[str, Any]) -> None:
        def beat() -> None:   # keeps clients with a time limit waiting
            step = 0
            while not call.finished.wait(10):
                if call.cancelled.is_set():
                    return
                step += 1
                self.send({"method": "notifications/progress", "params": {"progressToken": token, "progress": step}})
        try:
            meta = params.get("_meta", {})
            token = meta.get("progressToken") if isinstance(meta, dict) else None
            if token is not None:
                threading.Thread(target=beat, daemon=True).start()
            tool, given = params.get("name"), params.get("arguments") or {}
            if not isinstance(meta, dict):
                answer = _failed("invalid_arguments", "_meta must be an object")
            elif tool not in TOOLS or not isinstance(given, dict):
                answer = _failed("invalid_arguments", f"No tool {tool}. Tools: {', '.join(TOOLS)}")
            else:
                missing = [name for name in TOOLS[tool][2] if not given.get(name)]
                unknown = [name for name in given if name not in TOOLS[tool][1]]
                answer = (_failed("invalid_arguments", f"{tool} needs {', '.join(missing)}") if missing else
                          _failed("invalid_arguments", f"{tool} has no {', '.join(unknown)}; it takes {', '.join(TOOLS[tool][1])}") if unknown
                          else self.bridge.run(tool, given, call))
        except (Exception, SystemExit) as exc:   # a tool call must always be answered
            answer = _failed("execution_failed", f"{type(exc).__name__}: {exc}")
        finally:
            call.attached.set()
            call.finished.set()
            if self.calls.get(identifier) is call:
                self.calls.pop(identifier, None)
        if not call.cancelled.is_set():
            self.send({"id": identifier, "result": {"content": [{"type": "text", "text": written(answer)}, *seen(tool, answer)], "isError": answer.get("ok") is False}})

    def take(self, message: Any) -> None:
        if not isinstance(message, dict) or not isinstance(message.get("method"), str):
            if isinstance(message, dict) and ("result" in message or "error" in message):
                return   # an answer to a question this server never asks
            return self.send({"id": None, "error": {"code": -32600, "message": "Invalid request"}})
        method, identifier = message["method"], message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if identifier is None:
            if method == "notifications/initialized":
                threading.Thread(target=self.bridge.warm, daemon=True).start()
            elif (method == "notifications/cancelled" and isinstance(params.get("requestId"), (str, int))
                  and (call := self.calls.get(params["requestId"])) and not call.cancelled.is_set()):
                call.cancelled.set()
                self.stopping = [thread for thread in self.stopping if thread.is_alive()]
                stop = threading.Thread(target=self.bridge.stop, args=(call,), daemon=True)
                self.stopping.append(stop)
                stop.start()
            return None
        if method == "initialize":
            wanted = params.get("protocolVersion")
            return self.send({"id": identifier, "result": {
                "protocolVersion": wanted if wanted in VERSIONS else VERSIONS[1], "capabilities": {"tools": {}},
                "serverInfo": {"name": "naia", "version": "1"}, "instructions": INSTRUCTIONS}})
        if method == "ping":
            return self.send({"id": identifier, "result": {}})
        if method == "tools/list":
            return self.send({"id": identifier, "result": {"tools": listing()}})
        if method == "tools/call":
            call = self.calls[identifier] = Call()
            threading.Thread(target=self._call, args=(identifier, call, params), daemon=True).start()
            return None
        return self.send({"id": identifier, "error": {"code": -32601, "message": f"No method {method}"}})


class Successor:
    """A process with the present code, which answers for this one."""

    def __init__(self, protocol: Protocol, code: str):
        self.protocol, self.code = protocol, code
        self.guard, self.waiting, self.retired = threading.Lock(), [], False
        self.ended = False
        self.process = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(agent_link.ROOT / "NAIA_cli.py"), *protocol.bridge.base, "mcp"], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={**os.environ, "NAIA_MCP_SUCCESSOR": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.relay = threading.Thread(target=self._relay, daemon=True)
        self.relay.start()

    def give(self, message: dict[str, Any]) -> None:
        with self.guard:
            if self.ended:   # the relay drained between _current() and give()
                self._lost(message["id"])
                return
            if message.get("id") is not None:
                self.waiting.append(message["id"])
            self._write(message)

    def _write(self, message: dict[str, Any]) -> None:
        try:
            self.process.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
            self.process.stdin.flush()
        except (OSError, ValueError):
            # Never retry an ambiguous delivery. EOF lets _relay settle other requests.
            self.retired = True
            with suppress(OSError, ValueError):
                self.process.stdin.close()
            if message.get("method") == "notifications/cancelled":
                with suppress(OSError, ValueError):
                    print("NAIA could not deliver cancellation. Check the job before retrying.", file=sys.stderr, flush=True)

    def cancel(self, identifier: Any, message: dict[str, Any]) -> bool:
        with self.guard:
            if identifier not in self.waiting:
                return False
            self._write(message)   # flush before a retiring process sees EOF
            self.waiting.remove(identifier)   # a cancelled call deliberately sends no answer
            self._close_if_done()
            return True

    def _close_if_done(self) -> None:
        if self.retired and not self.waiting:
            with suppress(OSError):
                self.process.stdin.close()

    def retire(self) -> None:
        """It ends when all its requests have been answered or cancelled."""
        with self.guard:
            self.retired = True
            self._close_if_done()

    def _relay(self) -> None:
        for line in self.process.stdout:
            with suppress(ValueError, AttributeError):
                message = json.loads(line)
                if "result" in message or "error" in message:
                    with self.guard:
                        if message.get("id") not in self.waiting:
                            continue   # the notification won the race with this reply
                        self.waiting.remove(message.get("id"))
                        self._close_if_done()
            self.protocol.write(line)
        self.process.wait()
        with self.guard:
            self.ended = True
            left, self.waiting = self.waiting, []
        for identifier in left:
            self._lost(identifier)

    def _lost(self, identifier: Any) -> None:
        self.protocol.send({"id": identifier, "error": {"code": -32603, "message": "NAIA's program files changed during this call and it ended "
                                                        "without an answer. An image may still be in the making: look at `job` before you "
                                                        "generate again."}})


class Handover:
    """An agent keeps this process for days, while NAIA's files may be replaced under it. It would then go on with a mixture: modules in
    memory from before and modules it loads now from after. So from that moment on a successor with the new code answers."""

    def __init__(self, protocol: Protocol):
        self.protocol, self.code, self.successors = protocol, self._now(), []
        self.is_one = os.environ.pop("NAIA_MCP_SUCCESSOR", None) is not None   # then the first process looks after changes

    @staticmethod
    def _now() -> str | None:
        from core.agent_server import fingerprint
        try:
            return fingerprint(agent_link.ROOT)
        except OSError:   # files are being replaced at this moment
            return None

    def take(self, message: Any) -> bool:
        """True: a successor has it."""
        if self.is_one or not isinstance(message, dict):
            return False
        method, params = message.get("method"), message.get("params")
        if method == "notifications/cancelled" and message.get("id") is None:
            asked = params.get("requestId") if isinstance(params, dict) else None
            return any(row.cancel(asked, message) for row in self.successors)
        elif method in ("tools/call", "tools/list") and message.get("id") is not None:
            one = self._current()
        else:
            return False
        if one:
            one.give(message)
        return one is not None

    def _current(self) -> Successor | None:
        now = self._now()
        self.successors = [row for row in self.successors if row.process.poll() is None]
        for row in self.successors:
            if row.code != now and not row.retired:
                row.retire()
        if now == self.code:
            return None
        one = next((row for row in self.successors if not row.retired), None)
        if one is None:
            one = Successor(self.protocol, now)
            self.successors.append(one)
        return one

    def end(self) -> None:
        for row in self.successors:
            with row.guard, suppress(OSError):
                row.process.stdin.close()


def listing() -> list[dict[str, Any]]:
    return [{"name": name, "description": about, "inputSchema": {"type": "object", "properties": takes, **({"required": needs} if needs else {}),
             "additionalProperties": False}, "annotations": {"readOnlyHint": reads, "openWorldHint": False}}
            for name, (about, takes, needs, reads) in TOOLS.items()]


def config(args: Any) -> dict[str, Any]:
    """What to put into the agent's MCP configuration. `exposure` is Pi's: without it the model is not shown the tools."""
    words = [*(["--user-data", os.path.abspath(args.user_data)] if args.user_data else []), *(["--session", args.session] if args.session else [])]
    entry = {"command": sys.executable, "args": ["-X", "utf8", str(agent_link.ROOT / "NAIA_cli.py"), *words, "mcp"], "timeout": 120}
    return {"config": {"mcpServers": {"naia": {**entry, "exposure": "direct", "description": ABOUT}}},
            "tools": list(TOOLS), "note": "Add this entry to the agent's MCP configuration (Pi: .pi/mcp.json in the folder it works in, "
            "not mcp.json beside it, and Pi must trust that folder; other agents do not need `exposure` and "
            "`description`). It changes the user's agent, so show it and ask before you write it anywhere."}


def _watch() -> None:
    """The portable replaces its files while it updates; a python running from there would stop that."""
    from core.agent_server import update_starting
    while not update_starting(agent_link.ROOT):
        time.sleep(1)
    os._exit(0)


def serve(args: Any) -> int:
    out = os.fdopen(os.dup(sys.stdout.fileno()), "wb")   # only the protocol writes here; stray prints go to stderr
    lines = os.fdopen(os.dup(sys.stdin.fileno()), "rb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    # Windows: a library that looks at stdin while it loads would wait as long as this thread waits for the client's next line.
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    sys.stdin = io.StringIO("")
    protocol = Protocol(Bridge(args), out)
    handover = Handover(protocol)
    threading.Thread(target=_watch, daemon=True).start()
    for line in lines:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            protocol.send({"id": None, "error": {"code": -32700, "message": "Not JSON"}})
            continue
        for one in message if isinstance(message, list) and message else [message]:
            handover.take(one) or protocol.take(one)
    handover.end()
    protocol.finish_cancellations()
    for call in list(protocol.calls.values()):   # the client is gone; a generation it asked for is still finished and saved
        if call.child is not None and not call.makes:
            with suppress(OSError):
                call.child.terminate()
    out.flush()
    os._exit(0)
