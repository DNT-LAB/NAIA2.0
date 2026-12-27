"""generate --reference: a picture that shows NovelAI a person, a style or an outfit (Character Reference, "Precise Reference" on its site).

The app's own service sends it: the pictures are put into the private context of the command as if they were the enabled
slots of the app's REFERENCE panel. The user's panel and stored pictures are only read, and what is enabled there does not
come along. What each model takes is defined in core.nai_character_reference_spec.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import json
from pathlib import Path
import re
import time
from types import SimpleNamespace
from typing import Any

from core.agent_pictures import PictureError, _fold, _json, _references, saved_character

# name -> (type NAI knows, the same with the clothes of the picture kept, what it takes from the picture)
KINDS: dict[str, tuple[str, str | None, str]] = {
    "character": ("character", "character_mainoutfit", "the person (face, hair, body), not the drawing style"),
    "character+style": ("character&style_anyoutfit", "character&style", "the person and the drawing style"),
    "style": ("style", None, "only the drawing style"),
    "outfit": ("costume", None, "only the clothes (V5 models)"),
}
_MEANT = {"character": "character", "캐릭터": "character", "char": "character", "person": "character", "인물": "character",
          "style": "style", "스타일": "style", "그림체": "style",
          "outfit": "outfit", "의상": "outfit", "옷": "outfit", "clothes": "outfit", "costume": "outfit"}
_SAME_OUTFIT = {**dict.fromkeys(("same outfit", "same_outfit", "clothes on", "same clothes", "같은 옷"), True),
                **dict.fromkeys(("clothes off", "clothes_off", "other outfit", "new outfit", "other clothes", "new clothes", "no outfit", "without clothes", "다른 옷", "옷 빼고"), False)}
CLIPBOARD = {"clipboard", "클립보드"}
_ANSWER_TAKES = 6   # seconds: no person copies a picture and says so in less
_COPIES = 20     # pictures from the clipboard that are kept in the cache
ANLAS = 5        # per reference picture and image, also where the image itself is free (docs.novelai.net/en/image/precisereference)
MOST = 10        # pictures of one request; each costs
_BIGGEST = 64 * 1024 * 1024


class ReferenceError_(PictureError):
    pass


def _wrong(message: str) -> ReferenceError_:
    return ReferenceError_("invalid_arguments", message)


def _number(value: Any, name: str, most: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = -1.0
    if isinstance(value, bool) or not 0 <= number <= most:
        raise _wrong(f"A reference's {name} must be a number from 0 to {most:g}")
    return number


def read(text: str) -> dict[str, Any]:
    """{image, as, same_outfit, strength, fidelity} from "PICTURE, style, 0.6" or a JSON object; what was not said is None."""
    row: dict[str, Any] = {"image": "", "as": None, "same_outfit": None, "strength": None, "fidelity": None}
    text, kinds = text.strip(), set()
    if text.startswith("{"):
        try:
            given = json.loads(text)
        except ValueError as exc:
            raise _wrong("--reference: this JSON object cannot be read") from exc
        if unknown := sorted(set(given) - set(row)):
            raise _wrong(f"A reference has no {unknown[0]}; it has {', '.join(row)}")
        row.update({key: value for key, value in given.items() if value not in (None, "")})
        row["image"] = str(row["image"]).strip()
        if row["as"] is not None and not (kinds := _kind(row["as"])):
            raise _wrong(f"A reference is taken as one of: {', '.join(KINDS)}")
    else:   # from the end: a file name may have commas itself
        while "," in text:
            rest, _, last = text.rpartition(",")
            word = last.strip().lower()
            if found := _kind(word):
                kinds |= found
            elif word in _SAME_OUTFIT:
                row["same_outfit"] = _SAME_OUTFIT[word]
            elif found := re.fullmatch(r"(strength|fidelity)?\s*[=:]?\s*(\d+(?:\.\d+)?)", word):
                row[found[1] or "strength"] = found[2]
            else:
                break
            text = rest.strip()
        row["image"] = text
    row["image"] = row["image"].strip("\"'<> ")
    if not row["image"]:
        raise _wrong("A reference needs a picture: a file, the name of a saved one, or a picture of this conversation such as g1")
    if "character" in kinds and "outfit" in kinds:   # the person in these clothes
        kinds, row["same_outfit"] = kinds - {"outfit"}, True
    if kinds:
        row["as"] = "+".join(sorted(kinds))
        if row["as"] not in KINDS:
            raise _wrong("Style and outfit of one picture are two references: give it once for each")
    if not isinstance(row["same_outfit"], (bool, type(None))):
        raise _wrong("same_outfit is true or false")
    for name, most in (("strength", 5), ("fidelity", 1)):
        if row[name] is not None:
            row[name] = _number(row[name], name, most)
    return row


def _kind(text: Any) -> set[str]:
    """What "character+style", "캐릭터 & 옷" takes from the picture; empty when it is something else."""
    parts = [part.strip() for part in re.split(r"[+&]", str(text).lower())]
    return {_MEANT[part] for part in parts} if all(part in _MEANT for part in parts) else set()


# -- which picture --

def _called(row: dict[str, Any]) -> str:
    return row["name"] or row["id"][:12]


def _saved(source: Any, session: Any, word: str) -> dict[str, Any]:
    """The kept picture somebody means: its number in the last list, its id, its name, or folder/name."""
    rows = _references(source)
    listed = (session.data.get("listed_references") or []) if session is not None else []
    if number := re.fullmatch(r"#?(\d{1,4})(번|\.)?", word):
        wanted = next((row["id"] for row in listed if row.get("number") == int(number[1])), None)
        if row := next((row for row in rows if row["id"] == wanted), None):
            return row
    wish = _fold(word)
    found = [row for row in rows if row["id"] == word] or [row for row in rows if wish in (_fold(row["name"]), _fold(f"{row['folder']}/{row['name']}"))]
    found = found or [row for row in rows if len(word) >= 6 and row["id"].startswith(word.lower())]
    found = found or [row for row in rows if len(wish) > 1 and wish in _fold(row["name"])]
    if len(found) == 1:
        return found[0]
    if found:
        raise ReferenceError_("reference_unclear", f"Several saved pictures are called \"{word}\". The user has to say which one.",
                              {"requires_user_input": True, **shown(source, session, found),
                               "then": "Repeat the call with the user's number as the picture of this reference"})
    names = [row["name"] for row in rows if row["name"]]
    raise ReferenceError_("reference_not_found", f"There is no file and no saved reference picture \"{word}\"", {
        "similar": difflib.get_close_matches(word, names, 5, 0.5), "saved_pictures": len(rows),
        "note": "Give the full path of a picture file, or a name or number from the user's saved ones (library list --kind reference). "
                "A picture that was only pasted into the chat has no file: ask the user to copy it (Ctrl+C) and pass \"clipboard\" as the picture, or for its path. "
                "A picture from the internet has to be a file on this PC first"})


def _copied(source: Any, session: Any) -> dict[str, Any]:
    """The picture the user copied. Kept as a file, because the clipboard has something else the next time. Read only after the user was asked:
    it may hold anything, and small models look into it at once."""
    from PIL import Image, ImageGrab
    ask = {"requires_user_input": True, "ask": "채팅에 올린 그림을 쓰려면 파일이 필요합니다. 그 그림을 복사(Ctrl+C)한 뒤 알려 주세요. 그림 파일의 위치를 알려 주셔도 됩니다."}
    nothing = ReferenceError_("reference_not_found", "There is no picture on the clipboard", ask)
    asked = float((session.data.get("clipboard_asked") if session is not None else None) or 0)
    if not _ANSWER_TAKES <= time.time() - asked <= 3600:
        if session is not None:
            session.update(lambda data: data.__setitem__("clipboard_asked", time.time()))
        raise ReferenceError_("clipboard_ask_first", "The clipboard was not read. Ask the user the question in `ask`, end your turn, and repeat this call after they answered", ask)
    if session is not None:
        session.update(lambda data: data.pop("clipboard_asked", None))   # the next picture is asked for again
    try:
        got = ImageGrab.grabclipboard()
        if isinstance(got, list):   # files copied in a folder window
            file = next((Path(name) for name in got if Path(name).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}), None)
            if file is None:
                raise nothing
            return {"path": file.resolve(), "name": file.name, "kept": True}
        if not isinstance(got, Image.Image):
            raise nothing
        out = io.BytesIO()
        (got.convert("RGBA") if got.mode in {"RGBA", "LA", "P", "PA"} else got.convert("RGB")).save(out, "PNG")
    except (OSError, NotImplementedError, ValueError) as exc:
        raise nothing from exc
    folder = Path(source.cache_dir) / "agent_references"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"copied-{hashlib.sha256(out.getvalue()).hexdigest()[:16]}.png"
    path.write_bytes(out.getvalue())
    for old in sorted(folder.glob("copied-*.png"), key=lambda file: file.stat().st_mtime, reverse=True)[_COPIES:]:
        old.unlink(missing_ok=True)
    return {"path": path, "name": "clipboard", "kept": True}


def _find(source: Any, session: Any, word: str) -> dict[str, Any]:
    """{path, name, id?, row?, kept?}"""
    if word.lower() in CLIPBOARD:
        return _copied(source, session)
    if re.fullmatch(r"g\d+", word) and session is not None:
        return {"path": Path(session.get("images", word)["file"]), "name": word}
    if word.startswith("asset:"):
        _, item, variation = [*word.split(":", 2), ""][:3]
        saved = saved_character(source, item, variation)
        return {"path": Path(saved.get("image") or ""), "name": saved["name"] or item, "prompt": saved["character_prompt"], "negative": saved["character_negative"]}
    if re.match(r"https?://", word):
        raise ReferenceError_("reference_not_found", "A reference has to be a file on this PC; save the picture first")
    if re.match(r"file:/", word):
        from urllib.parse import unquote, urlparse
        from urllib.request import url2pathname
        word = url2pathname(unquote(urlparse(word).path))
    try:
        path = Path(word).expanduser()
        is_file = path.is_file()
    except (OSError, ValueError, RuntimeError):
        is_file = False
    if is_file:
        return {"path": path.resolve(), "name": path.name}
    row = _saved(source, session, word)
    note = _json(Path(source.save_dir) / "character_reference" / "metadata" / f"{row['id']}.json")
    return {"path": Path(row["image"]), "name": _called(row), "id": row["id"], "row": row,
            "prompt": str(note.get("character_prompt") or ""), "negative": str(note.get("character_uc") or "")}


def shown(source: Any, session: Any, rows: list[dict[str, Any]], first: int = 1) -> dict[str, Any]:
    """Rows with numbers, and one picture file of them that can go into the chat."""
    from core import agent_sheet
    rows = [{"number": number, **row} for number, row in enumerate(rows, first)]
    if session is not None:
        keep = [{"number": row["number"], "id": row["id"]} for row in rows]
        session.update(lambda data: data.__setitem__("listed_references", keep if first == 1 else [
            row for row in data.get("listed_references") or [] if row["number"] < first] + keep))
    pictures = []
    for row in rows[:agent_sheet.MOST]:
        try:
            data = Path(row["image"]).read_bytes()
        except OSError:
            data = None
        pictures.append({"picture": data, "number": row["number"], "name": _called(row), "line": " · ".join(filter(None, (row["group"], row["folder"])))})
    try:
        path = agent_sheet.make(Path(source.cache_dir), "references", pictures) if pictures else None
    except (OSError, ValueError):   # the answer itself does not need it
        path = None
    what = f"saved reference pictures {rows[0]['number']}-{rows[0]['number'] + len(pictures) - 1}, with their numbers" if rows else ""
    return {**({"picture": agent_sheet.shown(path, what, "name them instead")} if path else {}), "items": rows}


# -- what a model takes --

def supported(spec: Any) -> dict[str, Any] | None:
    """For the model list: which references a NovelAI model takes. None = none."""
    from core.nai_character_reference_spec import cr_profile
    profile = cr_profile(spec) if getattr(spec, "supports_character_reference", False) else None
    if profile is None:
        return None
    return {"as": [name for name in KINDS if profile.outfit or name != "outfit"], "same_outfit": profile.outfit, "strength_max": profile.strength_max,
            "fidelity": profile.fidelity, "anlas_per_picture_and_image": ANLAS}


def _models(source: Any, kind: str) -> list[dict[str, Any]]:
    from core.agent_setup import model_catalog
    return [row for row in model_catalog(source)["items"] if kind in ((row.get("references") or {}).get("as") or ())]


def _other(source: Any, message: str, ask: str, kind: str, *, engine: bool) -> ReferenceError_:
    rows = _models(source, kind)
    options = [] if engine else [{"value": row["id"], "label": row["label"], "then": ["connections", "use", "NAI", "--model", row["id"]]} for row in rows]
    return ReferenceError_("reference_not_supported", message, {
        "requires_user_input": True, "models": [row["id"] for row in rows],
        "needs": [{"id": "reference_engine" if engine else "reference_model", "kind": "choice", "ask": ask,
                   **({"then": ["connections", "use", "NAI"]} if engine else {"options": options})}]})


# -- one request --

def _names_clothes(args: Any) -> bool:
    """The request itself says what is worn: then the clothes of the picture are not wanted."""
    from core.agent_compose import is_garment
    said = ", ".join(str(text) for text in (args.scene, args.prompt, *args.character) if text)
    for tag in {part.strip(" .:()[]{}0123456789").lower() for part in said.split(",")}:
        words = tag.split()
        if words and any(is_garment(" ".join(words[at:])) for at in range(len(words))):   # "a long red dress"
            return True
    return False


def _once(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same picture twice for one person ("a.png" and "a.png, same outfit") is one reference, and is paid once."""
    out: list[dict[str, Any]] = []
    for row in rows:
        person = row["as"].startswith("character")
        same = next((old for old in out if old["bytes"] == row["bytes"] and (old["as"] == row["as"] or person and old["as"].startswith("character"))), None)
        if same is None:
            out.append(row)
            continue
        kind = max(same["as"], row["as"], key=len)
        same.update({"as": kind, "same_outfit": same["same_outfit"] or row["same_outfit"]})
        same["type"] = KINDS[kind][1 if same["same_outfit"] else 0]
        for name in ("strength", "fidelity"):
            if same["said"][name] is None and row["said"][name] is not None:
                same[name], same["said"] = row[name], {**same["said"], name: row[name]}
    return out


def prepare(source: Any, session: Any, args: Any) -> list[dict[str, Any]]:
    """Before anything is drawn or paid: find every picture and read it. The rows also tell the scene what to leave out (args.shows)."""
    wanted = [read(text) for text in args.reference]
    if len(wanted) > MOST:
        raise _wrong(f"At most {MOST} --reference")
    if args.mode != "NAI":
        extra = " ComfyUI: the app's built-in ANIMA engine has references of its own, only in the app." if args.mode == "COMFYUI" else ""
        raise _other(source, f"Reference pictures need NovelAI; this call would use {args.mode}.{extra}",
                     "레퍼런스 그림은 NovelAI에서만 쓸 수 있습니다. 이번에는 NovelAI로 만들까요? "
                     f"(이미지 1장마다 레퍼런스 그림 1장당 {ANLAS} Anlas가 듭니다.)", wanted[0]["as"] or "character", engine=True)
    rows, changed = [], None
    pictures = [_find(source, session, wish["image"]) for wish in wanted]
    kinds = [wish["as"] or {"style": "style", "outfit": "outfit"}.get((found.get("row") or {}).get("group"), "character") for wish, found in zip(wanted, pictures)]
    for wish, found, kind in zip(wanted, pictures, kinds):
        row = found.get("row") or {}
        plain, dressed, _ = KINDS[kind]
        if wish["same_outfit"] and dressed is None:
            raise _wrong(f"same outfit is for a reference taken as character, not as {kind}")
        worn = bool(wish["same_outfit"])
        if wish["same_outfit"] is None and dressed is not None:   # as in the app: somebody in a picture comes with the clothes, unless others are asked for
            if changed is None:
                changed = "outfit" in kinds or _names_clothes(args)
            worn = not changed
        fidelity = wish["fidelity"]
        try:
            if found["path"].stat().st_size > _BIGGEST:
                raise ReferenceError_("reference_unreadable", f"This file is too large for a reference: {found['name']}")
            data = found["path"].read_bytes()
            from PIL import Image
            with Image.open(io.BytesIO(data)) as opened:
                opened.verify()
        except (OSError, SyntaxError, ValueError) as exc:
            if isinstance(exc, ReferenceError_):
                raise
            raise ReferenceError_("reference_unreadable", f"This is no picture that can be read: {found['name']}") from exc
        rows.append({"name": found["name"], "as": kind, "same_outfit": worn, "type": dressed if worn else plain,
                     "strength": 1.0 if wish["strength"] is None else wish["strength"], "said": wish,
                     "fidelity": fidelity if fidelity is not None else row.get("fidelity", 0.8), "bytes": data, "id": found.get("id"), "file": found["path"].as_posix() if found.get("kept") else None,
                     "prompt": found.get("prompt", ""), "negative": found.get("negative", "")})
    rows = _once(rows)
    people = [row for row in rows if row["as"].startswith("character")]
    args.shows = SimpleNamespace(person=bool(people), clothes=any(row["same_outfit"] or row["as"] == "outfit" for row in rows))
    if args.scene is not None and not args.character:   # as in the app: a kept person brings the words the user wrote for them
        args.characters = [{"prompt": row["prompt"], "negative": row["negative"], "asset": "reference", "name": row["name"]} for row in people if row["prompt"].strip()]
    return rows


def attach(context: Any, source: Any, rows: list[dict[str, Any]], model: str) -> list[dict[str, Any]]:
    """Put them into this command's own context, fitted to the model. Returns what the answer says about them."""
    from core.nai_character_reference_spec import wire_strength, cr_profile
    from core.nai_model_contract import resolve_nai_model_for_context
    spec = resolve_nai_model_for_context(context, model)
    can = supported(spec)
    cost = f"(이미지 1장마다 레퍼런스 그림 1장당 {ANLAS} Anlas가 듭니다.)"
    if can is None:
        raise _other(source, f"{model} takes no reference pictures", f"지금 모델은 레퍼런스 그림을 받지 않습니다. 어느 모델로 만들까요? {cost}", rows[0]["as"], engine=False)
    if any(row["as"] not in can["as"] for row in rows):
        raise _other(source, f"{model} takes no outfit reference", f"의상 레퍼런스는 V5 모델에서만 쓸 수 있습니다. 어느 모델로 만들까요? {cost}", "outfit", engine=False)
    profile = cr_profile(spec)
    frames, out = [], []
    for row in rows:
        frame = context._character_reference_service().frame_from_bytes(row["bytes"], file_name=row["name"], enabled=True)
        frame.update(reference_type=row["type"], strength=row["strength"], fidelity=row["fidelity"], **({"file_hash": row["id"]} if row["id"] else {}))
        frames.append(frame)
        strength, notes = wire_strength(row["strength"], profile), []
        if row["strength"] > profile.strength_max:
            notes.append(f"{model} takes a strength up to {profile.strength_max:g}")
        if row["said"]["fidelity"] is not None and not profile.fidelity:
            notes.append(f"{model} has no fidelity; it was not used")
        if row["said"]["same_outfit"] and not profile.outfit:
            notes.append(f"{model} cannot be told to keep the outfit; describe the clothes in the scene")
        out.append({"name": row["name"], "id": frame["file_hash"], "as": row["as"], "takes": KINDS[row["as"]][2] + ("" if KINDS[row["as"]][1] is None else ", WITH the clothes in the picture" if row["same_outfit"] else ", NOT the clothes in the picture"),
                    **({"file": row["file"]} if row["file"] else {}),
                    **({"same_outfit": True} if row["same_outfit"] and profile.outfit else {}), "strength": strength,
                    **({"fidelity": round(row["fidelity"] * 20) / 20} if profile.fidelity else {}), **({"note": "; ".join(notes)} if notes else {})})
    context.remote_params["model"] = model   # the service asks the context, not the request, which model it is for
    context.character_reference_frames = frames
    context._character_reference_frames_loaded_mode = "NAI"   # its own list, not the one in the settings
    context.character_reference_bypass = False
    return out


def record(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For the text inside the PNG, which may be passed on: no file names."""
    return [{key: row[key] for key in ("id", "as", "same_outfit", "strength", "fidelity") if key in row} for row in rows]


def price(rows: list[dict[str, Any]], images: int) -> dict[str, Any]:
    return {"anlas": ANLAS * len(rows) * images, "note": f"{ANLAS} Anlas for each reference picture and image, on top of the image itself, also when that is free. "
                                                          "Tell the user what it costs"}
