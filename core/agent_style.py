"""A look of the user's own: samples of artist mixes to choose from, and keeping what they chose in their NAIA folder.

Nobody can say beforehand what a mix of artists looks like, a person cannot and a model cannot. So nothing is searched or scored here:
`generate --artists A --artists "A:0.9, B:0.5"` draws the same post with the same seed once per mix, the user looks and says a number, and
`--again` draws that very picture once more with other mixes. `save` then writes a preset, a character or a reference picture where the app
and later conversations find it. That is the memory of an agent that has none.
"""
from __future__ import annotations

import copy
from datetime import datetime
import difflib
import io
from pathlib import Path
import random
import re
import shutil
import time
from types import SimpleNamespace
from typing import Any

from core.agent_pictures import PictureError, _characters

MOST = 12                 # samples of one call: what fits on one sheet
FIRST, NEXT = 0.85, 0.5   # weights of an artist without one: alone or leading, and every further one (NAIA's own style guide)
SCENE = "1girl, solo, cowboy shot, looking at viewer, outdoors"   # when nobody said what to draw
_ANSWER_TAKES = 6         # seconds; a yes that comes faster was not the user's
# What makes the picture of a round of samples; the next round takes it over.
_SAME = ("scene", "no_post", "leave_out", "query", "exclude", "include", "pins", "persons", "from_result", "parquet", "ratings", "ratings_given", "no_permanent_exclude", "random",
         "character", "character_negative", "rows", "reference", "preset", "model", "negative", "width", "height", "steps", "cfg")
_KINDS = {"character": ("character", "character"), "style": ("style", "style"), "outfit": ("outfit", "costume"), "character+style": ("character", "character&style")}


class StyleError(PictureError):
    pass


def add_command(commands: Any) -> None:
    save = commands.add_parser("save", help="Keep something in the user's NAIA folder for later conversations and for the app: the look of an image as a "
                                            "preset, a character, or a reference picture. Nothing is overwritten without the user's yes")
    save.add_argument("what", choices=["preset", "character", "reference"])
    save.add_argument("name", help="The name the user gave it")
    save.add_argument("--from", dest="picture", required=True, metavar="PICTURE",
                      help="g3 (an image of this session) or its number among the last samples; character, reference: also a picture file")
    save.add_argument("--as", dest="kind", choices=list(_KINDS), default="character", help="reference: what will be taken from it")
    save.add_argument("--prompt", default="", help="character, reference: the looks as tags, \"girl, silver hair, green eyes\". A NovelAI image with one character has them already")
    save.add_argument("--note", default="", help="character: a line about it")
    save.add_argument("--replace", action="store_true", help="preset: overwrite the one with this name, after the user said yes to exactly that")


# -- artist mixes --

def read(text: str) -> list[tuple[str, float]] | None:
    """"wlop:0.9, ask" -> [("wlop", 0.9), ("ask", 0.5)]. "none": no artists. "preset": as the preset has them (None)."""
    said = text.strip()
    if said.lower() in {"preset", "current", "프리셋", "지금"}:
        return None
    if said.lower() in {"none", "no artists", "없음"}:
        return []
    out = []
    for part in said.split(","):
        part = part.strip()
        weight = None
        if ahead := re.fullmatch(r"(-?\d*\.?\d+)\s*::(.*?)(?:::)?", part):
            weight, part = ahead[1], ahead[2]
        elif behind := re.fullmatch(r"\(?(.*?)\s*[:=]\s*(\d*\.?\d+)\)?", part):
            part, weight = behind[1], behind[2]
        name = " ".join(re.sub(r"^artist\s*:", "", part.strip(), flags=re.I).replace("_", " ").split())
        if not name or any(sign in name for sign in "<>{}|\n") or "::" in name:
            raise StyleError("invalid_arguments", f"Not an artist: \"{part}\". Write artists as a comma list with weights: \"wlop:0.85, ask (askzy):0.5\"")
        weight = float(weight) if weight is not None else (NEXT if out else FIRST)
        if not 0 < weight <= 3:
            raise StyleError("invalid_arguments", f"The weight of {name} must be above 0 and at most 3; usual are 0.3 to 1.15")
        out.append((name, weight))
    if len({name.casefold() for name, _ in out}) < len(out):
        raise StyleError("invalid_arguments", f"The same artist twice in \"{text}\"")
    return out


def written(mix: list[tuple[str, float]]) -> str:
    return ", ".join(f"{weight:g}::artist:{name} ::" for name, weight in mix)


def _artists() -> frozenset[str]:
    """Every known artist, without the few names that are also ordinary tags."""
    from core.artist_affinity import default_pack
    global _KNOWN
    if _KNOWN is None:
        pack = default_pack()
        if not pack.available():
            return frozenset()
        _KNOWN = frozenset(name.replace("_", " ").casefold() for name in pack.artist_names if len(name) > 2 and not pack.resolve(name, "general"))
    return _KNOWN


_KNOWN: frozenset[str] | None = None


def unknown(name: str) -> dict[str, Any] | None:
    known, fold = _artists(), name.casefold()
    if not known or fold in known:
        return None
    near = [other for other in known if other[:1] == fold[:1] and abs(len(other) - len(fold)) <= 3 or len(fold) > 3 and other.startswith(fold)]
    return {"artist": name, "similar": difflib.get_close_matches(fold, near, 5, 0.6)}


def put(prefix: str, postfix: str, mix: list[tuple[str, float]]) -> dict[str, Any]:
    """The two preset texts with other artists, at the place where the first one stood. Everything else stays as it is."""
    from core.artist_mix_preset import strip_artists
    ahead, behind = (strip_artists(text, known=_artists(), allow_bare=True) for text in (prefix, postfix))
    head = ""
    if ahead["removed"]:
        at = prefix.find(ahead["removed"][0].split(",")[0])
        head = prefix[:max(at, 0)].strip(" ,\n")
    rest = ahead["text"]
    if not rest.startswith(head):   # the text was put together differently: then at the front
        head = ""
    parts = [head, written(mix), rest[len(head):].strip(" ,\n")]
    return {"prefix": ", ".join(part for part in parts if part), "postfix": behind["text"],
            "taken_out": ahead["removed"] + behind["removed"], "left_in": ahead["kept"] + behind["kept"]}


def again(args: Any, session: Any) -> None:
    """--again: the same post and seed as the last samples; whatever is given in this call replaces it."""
    before = (session.data.get("samples") or {}) if session is not None else {}
    if not before:
        args.scene = SCENE
        return
    ratings = args.ratings_given
    for key in _SAME:
        if key in before["asked"] and (not ratings if key in ("ratings", "ratings_given") else getattr(args, key, None) in (None, "", [], False)):
            setattr(args, key, before["asked"][key])
    args.random_seed = before["random_seed"]
    if args.seed is None:
        args.seed = before["seed"]


class Samples:
    """One image per mix. The post, its wildcards and the seed are the same for all, so that only the artists differ."""

    def __init__(self, args: Any, store: Any, selected: str):
        from core.prompt_engineering_settings import is_randomized_preset_name
        if args.mode != "NAI":
            raise StyleError("invalid_arguments", "Artist samples are for NovelAI (--mode NAI)")
        if args.scene is None and not args.random:
            raise StyleError("invalid_arguments", "Artist samples need a scene, or --again for the picture of the last ones")
        if is_randomized_preset_name(selected):
            raise StyleError("preset_not_fixed", f"The current preset \"{selected}\" draws another preset for each image, so samples could not be compared. "
                             "Take a fixed one with --preset NAME (`presets` lists them)", {"requires_user_input": True,
                             "ask": "지금은 무작위 프리셋을 쓰고 있어 비교할 수 없습니다. 어느 프리셋을 바탕으로 견본을 만들까요?"})
        self.store, self.preset = store, selected
        self.mixes = [read(text) for text in args.artists]
        settings = store.collect_settings()
        self.base = str(settings.get("pre_prompt") or ""), str(settings.get("post_prompt") or "")
        self.texts = [None if mix is None else put(*self.base, mix) for mix in self.mixes]
        self.state: Any = None

    def names(self, index: int) -> str:
        mix = self.mixes[index]
        return "프리셋 그대로" if mix is None else ", ".join(f"{name}:{weight:g}" for name, weight in mix) or "작가 없음"

    def turn(self, index: int, row: Any) -> Any:
        """Set the artists of this sample; returns the post to compose from."""
        import numpy as np
        if self.state is None:
            self.state = random.getstate(), np.random.get_state()
        random.setstate(self.state[0])
        np.random.set_state(self.state[1])
        text = self.texts[index]
        self.store.apply_settings({"pre_prompt": text["prefix"] if text else self.base[0], "post_prompt": text["postfix"] if text else self.base[1]})
        return copy.deepcopy(row)

    def about(self, index: int) -> dict[str, Any]:
        """For the session: what `save preset` needs. The user may have changed the preset by then."""
        text = self.texts[index]
        return {"artists": self.names(index), "prefix": text["prefix"] if text else self.base[0], "postfix": text["postfix"] if text else self.base[1]}

    def record(self) -> dict[str, Any]:
        out = {"base_preset": self.preset}
        texts = [text for text in self.texts if text]
        if texts and texts[0]["taken_out"]:
            out["replaced_artists"] = texts[0]["taken_out"]
        if texts and texts[0]["left_in"]:
            out["artists_left_in"] = {"parts": texts[0]["left_in"], "note": "These share a weight with other tags of the preset and stay in every sample. Tell the user"}
        names = {name.casefold(): name for mix in self.mixes for name, _ in mix or []}
        if strange := [row for row in map(unknown, names.values()) if row]:
            out["not_in_the_artist_list"] = strange
        return out

    def finish(self, source: Any, session: Any, args: Any, items: list[dict[str, Any]]) -> dict[str, Any]:
        """The answer: one numbered picture, short rows, and what the next call needs."""
        from core import agent_sheet
        rows = [{"number": number, "artists": self.names(number - 1), **{key: item[key] for key in ("image", "output") if item.get(key)}}
                for number, item in enumerate(items, 1)]
        out: dict[str, Any] = {"samples": rows}
        pictures = []
        for row in rows:
            try:
                data = Path(row["output"]).read_bytes()
            except (KeyError, OSError):
                data = None
            parts = row["artists"].split(", ")
            pictures.append({"picture": data, "number": row["number"], "name": parts[0], "line": " + ".join(parts[1:])})
        try:
            path = agent_sheet.make(Path(source.cache_dir), "artists", pictures, large=True)
        except (OSError, ValueError):   # the images are there
            path = None
        if path is not None:
            shown = agent_sheet.shown(path, f"the samples 1-{len(rows)}, with their numbers", "give the paths of the images")
            shown["note"] = ("Show this picture IN THE CHAT, with your tool that presents files or by putting `markdown` into your answer, and let the USER choose a "
                             "number. Do not choose for them")
            out["picture"] = shown
        out["next"] = ("Ask which number they like and what is still wrong with it. Then the same picture with other weights: --again with new --artists "
                       "(over MCP: generate with only artists). When they are content: save preset NAME --from NUMBER")
        return out


def remember(args: Any) -> dict[str, Any]:
    """What was asked, before the call resolves it. Taken in dispatch."""
    return {key: copy.deepcopy(getattr(args, key, None)) for key in _SAME}


def keep_round(session: Any, args: Any, base: dict[str, Any], items: list[dict[str, Any]]) -> None:
    asked = args.asked
    # A number of a list and the clipboard mean something else by the next round.
    if len(base.get("cast") or []) == len(asked["character"] or []):
        asked["character"] = [re.sub(r"^#?\d+(번|\.)?(?=\s*([,@]|$))", lambda _: row["name"], text.strip()) if row.get("name") else text
                              for text, row in zip(asked["character"] or [], base.get("cast") or [])]
    asked["reference"] = [re.sub(r"^(clipboard|클립보드)", lambda _: str(row["file"]), text.strip(), flags=re.I) if row.get("file") else text
                          for text, row in zip(asked["reference"] or [], base.get("references") or [])]
    if not asked["width"] and not asked["height"]:   # Rnd Res may have chosen it
        asked.update({key: (items[0].get("parameters") or {}).get(key) for key in ("width", "height")})
    session.update(lambda data: data.__setitem__("samples", {
        "asked": asked, "random_seed": args.random_seed, "seed": args.seed, "images": [item.get("image") for item in items]}))


# -- keeping things --

def _picture(session: Any, word: str, *, made_here: bool) -> dict[str, Any]:
    """{path, image?}"""
    word = word.strip()
    if number := re.fullmatch(r"#?(\d{1,2})(번|\.)?", word):
        images = (session.data.get("samples") or {}).get("images") or []
        at = int(number[1]) - 1
        if not 0 <= at < len(images) or not images[at]:
            raise StyleError("picture_not_found", f"The last samples have no number {number[1]}", {"samples": len(images)})
        word = images[at]
    if re.fullmatch(r"g\d+", word):
        image = session.get("images", word)
        if not Path(image["file"]).is_file():
            raise StyleError("picture_not_found", f"The file of {word} is no longer there")
        return {"path": Path(image["file"]), "image": image}
    if made_here:
        raise StyleError("picture_not_found", "A preset is saved from an image of this conversation: g3, or a number of the last samples",
                         {"images": [row["id"] for row in session.data["images"][-10:]]})
    if word.lower() in {"clipboard", "클립보드"}:
        raise StyleError("picture_not_found", "Use the `file` that generate or look named for the copied picture")
    path = Path(word.strip('"')).expanduser()
    try:
        there = path.is_file()
    except (OSError, ValueError):
        there = False
    if not there:
        raise StyleError("picture_not_found", f"There is no picture \"{word}\"; give g1, a number of the last samples or the full path of a file")
    return {"path": path.resolve()}


def _png(path: Path) -> bytes:
    """The file as it is when it is a PNG (its text records matter), else changed into one."""
    from PIL import Image
    data = path.read_bytes()
    if data.startswith(b"\x89PNG"):
        return data
    try:
        with Image.open(io.BytesIO(data)) as picture:
            out = io.BytesIO()
            (picture if picture.mode in {"RGB", "RGBA"} else picture.convert("RGBA")).save(out, "PNG")
    except (OSError, ValueError) as exc:
        raise StyleError("picture_not_found", f"Not a readable picture: {path.name}") from exc
    return out.getvalue()


def _agreed(session: Any, key: str, given: bool, ask: str) -> None:
    """Overwriting needs a question to the user first; a model that says --replace at once has not asked."""
    asked = (session.data.get("asked_to_replace") or {}).get(key, 0)
    if given and _ANSWER_TAKES <= time.time() - asked <= 3600:
        session.update(lambda data: data["asked_to_replace"].pop(key, None))
        return
    session.update(lambda data: data.setdefault("asked_to_replace", {}).__setitem__(key, time.time()))
    raise StyleError("name_exists", "There is something with this name already. Nothing was saved. Ask the user the question in `ask` and end your turn",
                     {"requires_user_input": True, "ask": ask, "then": "Yes: the same call with --replace (over MCP: replace true). No: another name"})


def save(args: Any, source: Any, session: Any) -> dict[str, Any]:
    """character and reference; a preset needs the app's own settings, see save_preset."""
    args.name = " ".join(args.name.split())
    if not args.name or len(args.name) > 80:
        raise StyleError("invalid_arguments", "The name needs 1 to 80 characters")
    return (_save_character if args.what == "character" else _save_reference)(args, source, _picture(session, args.picture, made_here=False))


def _people(path: Path) -> list[dict[str, str]]:
    """The character prompts written in an image."""
    from core.agent_image import KEY, _json
    from PIL import Image
    from utils.image_info import ImageMetadataExtractor
    with Image.open(path) as picture:
        record = _json(dict(picture.info).get(KEY))
    rows = record.get("characters") if isinstance(record, dict) else None
    if isinstance(rows, list) and rows:
        return [{"prompt": str(row.get("prompt") or ""), "negative": str(row.get("negative") or "")} for row in rows if isinstance(row, dict)]
    found = ImageMetadataExtractor.extract_metadata(path) or {}
    negatives = list(found.get("characters_uc") or [])
    return [{"prompt": str(text), "negative": str(negatives[at]) if at < len(negatives) else ""} for at, text in enumerate(found.get("characters") or []) if str(text).strip()]


def _save_character(args: Any, source: Any, picture: dict[str, Any]) -> dict[str, Any]:
    service = _characters(source)
    if any(row["display_name"].casefold() == args.name.casefold() for row in service.list_state()["characters"]):
        raise StyleError("name_exists", f"There is a saved character \"{args.name}\" already. Ask the user for another name", {
            "requires_user_input": True, "ask": f"'{args.name}' 캐릭터가 이미 있습니다. 어떤 이름으로 저장할까요?"})
    prompt, negative = args.prompt.strip(), ""
    if not prompt:
        people = _people(picture["path"])
        if len(people) != 1:
            raise StyleError("prompt_needed", ("Several characters are in this image" if people else "No character prompt is written in this picture")
                             + ". Give the looks of the one to save as tags with --prompt: \"girl, silver hair, green eyes, school uniform\"")
        prompt, negative = people[0]["prompt"], people[0]["negative"]
    try:
        kept = service.save_bytes(_png(picture["path"]), {"kind": "new", "name": args.name, "description": args.note.strip()})
        service.update_prompt(kept["character_id"], prompt, negative)
    except (ValueError, OSError, RuntimeError) as exc:
        raise StyleError("not_saved", str(exc)) from exc
    return {"saved": "character", "name": args.name, "id": kept["character_id"], "character_prompt": prompt,
            "use": f"generate --character asset:{kept['character_id']}", "in_app": "Characters (Assets)"}


def _save_reference(args: Any, source: Any, picture: dict[str, Any]) -> dict[str, Any]:
    from core.headless_character_reference_service import HeadlessCharacterReferenceService
    from core.ref_vibe_library import LibraryError, get_ref_vibe_library
    from core.agent_pictures import _references
    group, kind = _KINDS[args.kind]
    data = _png(picture["path"])

    def place(*parts: str) -> Path:
        return Path(source.save_dir).joinpath(*parts)
    context = SimpleNamespace(_save_path=place, _existing_save_path=place, get_api_mode=lambda: "NAI",
                              _current_model_key=lambda: "")   # asked for vibes only
    service, library = HeadlessCharacterReferenceService(context), get_ref_vibe_library(context)
    frame = service.frame_from_bytes(data, file_name=picture["path"].name)
    rows = _references(source)
    if same := next((row for row in rows if row["id"] == frame["file_hash"] and row["name"]), None):
        return {"saved": "reference", "already": True, "name": same["name"], "id": same["id"], "note": "This picture was saved before, under this name. Nothing was changed"}
    if any(row["name"].casefold() == args.name.casefold() for row in rows):
        raise StyleError("name_exists", f"There is a saved reference \"{args.name}\" already. Ask the user for another name", {
            "requires_user_input": True, "ask": f"'{args.name}' 레퍼런스가 이미 있습니다. 어떤 이름으로 저장할까요?"})
    from core.ref_vibe_library import callable_name_problem
    if callable_name_problem(args.name):   # checked before anything is written
        raise StyleError("invalid_arguments", "The name of a reference must not contain a colon, a comma or two underscores")
    try:
        service.save_storage(frame)
        library.edit_item("character_reference", frame["file_hash"], name=args.name, group=group, reference_type=kind)
        if args.prompt.strip():
            library.set_character_prompt(frame["file_hash"], args.prompt)
    except (LibraryError, OSError) as exc:
        raise StyleError("not_saved", str(exc)) from exc
    return {"saved": "reference", "name": args.name, "id": frame["file_hash"], "as": args.kind,
            "use": f"generate --reference \"{args.name}, {args.kind}\"", "in_app": "the reference storage (REF & VIBE)"}


def save_preset(context: Any, source: Any, args: Any, session: Any, store: Any, select: Any) -> dict[str, Any]:
    """The preset an image was made with, with the artists and the settings of that image, under a new name."""
    from core.agent_workflow import app_is_open
    from core.prompt_engineering_settings import is_synthetic_preset_name, is_randomized_preset_name, sanitize_preset_name, write_preset_data
    name = sanitize_preset_name(args.name).rstrip(". ")
    if not name or name.casefold() == "default" or name.casefold().endswith(".hires") or is_synthetic_preset_name(name) or len(name) > 80:
        raise StyleError("invalid_arguments", f"\"{args.name}\" cannot be the name of a preset")
    image = _picture(session, args.picture, made_here=True)["image"]
    base, style = image["preset"], image.get("style") or {}
    if is_randomized_preset_name(base) and not style:
        raise StyleError("preset_not_fixed", "This image was made with a random preset, which has no text of its own to save")
    mode = store.mode()
    select(context, base)
    saved = store.read_preset_data(base, mode) or {}
    module = store.collect_settings(mode)
    if style:
        module.update(pre_prompt=style["prefix"], post_prompt=style["postfix"])
    main = dict(saved.get("main_settings") or context.remote_params)
    if (main.get("width"), main.get("height")) != (image["width"], image["height"]):
        main["nai_resolution_preset_enabled"] = False   # it would bring its own size
    main.update({key: value for key, value in {"model": image.get("model"), **(image.get("settings") or {})}.items() if value is not None})
    main.update(width=image["width"], height=image["height"], resolution=f"{image['width']} x {image['height']}",
                negative=image.get("negative_prompt") or "", prompt=str(main.get("prompt") or "") if saved else "")
    main = {key: value for key, value in main.items() if not key.startswith("_")}
    # Match the app's case-insensitive collision rule even on case-sensitive filesystems.
    # Keep the stored spelling for the prompt, backup, write and preview.
    folder = Path(source.save_dir) / "presets" / mode
    matches = [p.stem for p in folder.glob("*.json") if p.stem.casefold() == name.casefold() and p.is_file()]
    if len(matches) > 1:
        raise StyleError("name_exists", "Several presets have this name with different capitalization. Choose another name.")
    if matches:
        name = matches[0]
    file = folder / f"{name}.json"
    backup = None
    if file.exists():
        _agreed(session, f"preset {mode} {name.casefold()}", args.replace, f"'{name}' 프리셋이 이미 있습니다. 새 내용으로 덮어쓸까요, 다른 이름으로 저장할까요?")
        if app_is_open(source):
            raise StyleError("app_is_running", "NAIA is open and may write its own copy of this preset over the new one. Close it first, or save under another name")
        backup = Path(source.save_dir) / "cli_backups" / datetime.now().strftime("%Y%m%d_%H%M%S_%f") / "presets" / mode / file.name
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, backup)
    write_preset_data(name, mode, {"api_mode": mode, "module_settings": module, "main_settings": main}, save_root=source.save_dir)
    thumbnail = Path(source.save_dir) / "presets" / "previews" / f"{name}.png"
    if backup or not thumbnail.exists():   # one folder for all engines: another engine's preset may have this name
        from PIL import Image
        thumbnail.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(image["file"]) as picture:
            picture.convert("RGBA").save(thumbnail, "PNG")
    out = {"saved": "preset", "name": name, "engine": mode, "made_from": base, **({"artists": style["artists"]} if style else {}),
           "model": main.get("model"), "size": main["resolution"], **({"backup": str(backup)} if backup else {}),
           "use": f"generate --preset \"{name}\"", "for_this_conversation": f"connections use {args.mode} --preset \"{name}\"",
           "to_user": "Say in one line that it is saved under this name and can be used here and in the app; offer to use it from now on"}
    if app_is_open(source):
        out["in_app"] = "NAIA is open: the new preset appears in its list after a restart"
    return out
