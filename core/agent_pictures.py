"""Pictures and saved work for the Agent CLI: the installed thumbnail packs (`thumbs`) and what the user saved in the app (`library`).

Both only read. A thumbnail lives inside a pack, so it is written out where the caller asks; a saved Asset is already a
file, so its path is given. The app's own services are avoided where opening them would move, copy or repair user files.
"""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import re
import threading
from types import SimpleNamespace
from typing import Any

COMMANDS = {"thumbs", "library"}
THUMB_KINDS = {
    "style": ("Thumb", "Style, quality, camera and similar tags; the picture shows what the tag does", None),
    "artist": ("Artists", "An artist's style on one test prompt", "artist_thumbnail:*"),
    "character": ("Characters", "A known character, with the tags that draw it", "character_pack"),
    "preset": ("Presets", "Ready-made tag sets; ids come from preset-sets", "preset_thumbs"),
}
LIBRARY_KINDS = {
    "character": "Characters the user made in Assets: picture, character prompt, variations",
    "v5-scene": "V5 scenes: prompt, characters with positions, resolution",
    "scene": "Interactive scenes: background, composition, characters",
    "snapshot": "Interactive character looks",
    "reference": "Pictures the user keeps as character, outfit or style references; generate takes them by name or number",
}


class PictureError(ValueError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.details = code, details or {}


def add_commands(commands: Any) -> None:
    thumbs = commands.add_parser("thumbs", help="Look at the app's thumbnails (style tags, artists, characters, preset sets) and save some as files")
    thumbs.add_argument("action", choices=("kinds", "categories", "search", "save"), nargs="?", default="kinds")
    thumbs.add_argument("query", nargs="?", default="", help="search: a name or part of it")
    thumbs.add_argument("--kind", choices=list(THUMB_KINDS))
    thumbs.add_argument("--category", default="", help="Category from categories (style group, work of the character, artist pack, preset kind)")
    thumbs.add_argument("--item", action="append", default=[], help="save: name or id from search; repeatable, up to 40")
    thumbs.add_argument("--output", help="save: folder for the picture files; other files in it are never overwritten")
    thumbs.add_argument("--limit", type=int, default=30)
    thumbs.add_argument("--offset", type=int, default=0)
    library = commands.add_parser("library", help="What the user saved in the app's Assets: characters, scenes, looks, reference pictures "
                                                  "(read only; `assets` is about downloads)")
    library.add_argument("action", choices=("kinds", "list", "show"), nargs="?", default="kinds")
    library.add_argument("item", nargs="?", default="", help="show: id from list")
    library.add_argument("--kind", choices=list(LIBRARY_KINDS))
    library.add_argument("--variation", default="", help="show --kind character: one variation of it")
    library.add_argument("--limit", type=int, default=50)
    library.add_argument("--offset", type=int, default=0)


def run(args: Any, source: Any) -> dict[str, Any]:
    if not 1 <= args.limit <= 200 or args.offset < 0:
        raise PictureError("invalid_arguments", "--limit must be between 1 and 200 and --offset must not be negative")
    if args.action != "kinds" and not args.kind:
        raise PictureError("invalid_arguments", f"{args.command} {args.action} requires --kind", {"kinds": kinds_of(args.command)})
    if args.command == "library":
        return library(args, source)
    if args.action == "kinds":
        return thumb_kinds(source)
    if args.action == "save":
        return save(args, source)
    return STORES[args.kind](source, args.mode).browse(args)


def kinds_of(command: str) -> list[str]:
    return list(THUMB_KINDS if command == "thumbs" else LIBRARY_KINDS)


def _page(args: Any, rows: list[Any]) -> dict[str, Any]:
    end = args.offset + args.limit
    return {"total": len(rows), "offset": args.offset, "next_offset": end if end < len(rows) else None}


def _fold(text: Any) -> str:
    return " ".join(str(text or "").replace("_", " ").replace("\\", "").casefold().split())


def _data_file(source: Any, relative: str) -> Path | None:
    """The file in this profile's data, or in another NAIA folder on this PC."""
    from core.agent_profile import data_folders
    return next((path for folder, _ in data_folders(source) if (path := folder / relative).is_file()), None)


# ---- thumbnails ----
# Opened packs. An index of a pack takes a moment to build; the resident server keeps it, keyed by the file it belongs to.
_open: dict[Any, Any] = {}
_opening = threading.RLock()   # the character page reads from other threads than the commands


def _kept(key: Any, path: Path, make: Any) -> Any:
    stat = path.stat()
    stamp = (str(path), stat.st_size, stat.st_mtime_ns)
    with _opening:
        if key not in _open or _open[key][0] != stamp:
            _open[key] = (stamp, make())
        return _open[key][1]


def _missing(kind: str) -> PictureError:
    return PictureError("asset_setup_required", f"The {kind} thumbnails are not installed on this PC",
                        {"requires_user_input": True, "asset": THUMB_KINDS[kind][2], "see": ["assets", "list"]})


class StyleThumbs:
    def __init__(self, source: Any, mode: str):
        from core.style_thumbnail_service import StyleThumbnailService
        path = Path(source.project_root) / StyleThumbnailService.THUMBNAILS_PATH
        if not path.is_file():
            raise PictureError("missing_data", "The bundled style thumbnails are missing from this NAIA folder")
        self.service = _kept("style", path, lambda: StyleThumbnailService(source.project_root))

    def state(self) -> dict[str, Any]:
        return {"pictures": self.service.state()["total_available"]}

    def browse(self, args: Any) -> dict[str, Any]:
        if args.action == "categories":
            return {"kind": "style", "categories": [{"category": row["key"], "name": row["name"], "about": row["description"],
                                                      "pictures": row["available"]} for row in self.service.state()["categories"]]}
        if args.category and args.category not in self.service.categories():
            raise PictureError("category_not_found", "No such category; take one from thumbs categories --kind style")
        if args.query.strip():
            groups = [group for group in self.service.search(args.query)["groups"] if args.category in ("", group["key"])]
        elif args.category:
            groups = [self.service.category_payload(args.category)]
        else:
            raise PictureError("invalid_arguments", "thumbs search --kind style requires a word or --category")
        rows = [{"item": item["tag"], "category": group["key"], "about": item.get("desc", "")} for group in groups for item in group["tags"]]
        return {"kind": "style", **_page(args, rows), "items": rows[args.offset:args.offset + args.limit]}

    def picture(self, item: str) -> tuple[bytes, dict[str, Any]] | None:
        found = next((key for key in self.service.thumbnails() if not key.startswith("__") and _fold(key) == _fold(item)), None)
        return (self.service.image_payload(found)[0], {"item": found}) if found else None

    def also(self, found: list[str]) -> list[tuple[str, bytes]]:
        """The same test prompt without the tag, to compare with."""
        bases = self.service.metadata().get("bases") or {}
        used = [str(info.get("base") or "") for info in self.service.categories().values() if set(info.get("tags") or []) & set(found)]
        rows = []
        for base in dict.fromkeys(used):
            key = str((bases.get(base) or {}).get("gt") or "")
            if key in self.service.thumbnails():
                rows.append((f"without the tag ({base})", self.service.image_payload(key)[0]))
        return rows


class ArtistThumbs:
    """Reads the packs directly: opening ArtistThumbnailService writes the app's own state files."""

    def __init__(self, source: Any, mode: str):
        from core.agent_profile import data_folders
        from core.artist_thumbnail_service import ArtistThumbnailService
        self.source = source
        family = {"COMFYUI": "ANIMA", "WEBUI": "NoobNAI"}.get(mode, "NAID5")
        roots = [Path(source.ui_assets_dir), Path(source.project_root) / "data",
                 *(folder.parent / "ui_assets" for folder, whose in data_folders(source) if whose == "other_profile")]
        self.packs: dict[str, Path] = {}
        names = sorted(ArtistThumbnailService.ARTIST_THUMB_MODES, key=lambda name: name.split("-")[0] != family)
        for name in names:
            relative = Path(ArtistThumbnailService.ARTIST_THUMB_MODES[name]["path"])
            tail = relative.relative_to("data") if relative.parts[0] == "data" else relative
            path = next((path for root in roots if (path := (root if root.name == "data" else root / "artist_thumb") / tail).is_file()), None)
            if path:
                self.packs[name] = path
        self.family = [name for name in self.packs if name.split("-")[0] == family]
        if not self.packs:
            raise _missing("artist")

    def _index(self, name: str) -> Any:
        from core.artist_pack_index import ArtistPackIndex
        path = self.packs[name]
        cache = Path(self.source.cache_dir) / "agent_thumbs" / f"{name}.idx.json"
        return _kept(("artist", str(cache)), path, lambda: ArtistPackIndex(path, cache))

    def state(self) -> dict[str, Any]:
        return {"packs": list(self.packs), "packs_for_this_engine": self.family}

    def browse(self, args: Any) -> dict[str, Any]:
        if args.action == "categories":
            return {"kind": "artist", "categories": [{"category": name, "pictures": len(self._index(name).offsets),
                                                       "for_this_engine": name in self.family} for name in self.packs]}
        if args.category and args.category not in self.packs:
            raise PictureError("category_not_found", "No such installed pack; see thumbs categories --kind artist")
        from artist_dictionary import artist_dict
        where: dict[str, str] = {}
        for name in [args.category] if args.category else self.family or list(self.packs):
            for artist in self._index(name).offsets:
                where.setdefault(artist, name)
        wanted = _fold(args.query)
        rows = [{"item": artist, "posts": int(artist_dict.get(artist) or 0), "category": name}
                for artist, name in where.items() if wanted in _fold(artist)]
        rows.sort(key=lambda row: (_fold(row["item"]) != wanted, -row["posts"], row["item"]))
        return {"kind": "artist", **_page(args, rows), "items": rows[args.offset:args.offset + args.limit],
                "note": "Only artists with a picture. By tag: artists \"tag, tag\". In a NAI prompt write artist:NAME."}

    def picture(self, item: str, category: str = "") -> tuple[bytes, dict[str, Any]] | None:
        name = re.sub(r"^artist:\s*", "", item.strip())
        for pack in [category] if category else self.packs:
            index = self._index(pack)
            if actual := index.find(name) or next((key for key in index.offsets if _fold(key) == _fold(name)), None):
                return base64.b64decode(index.read(actual).split(",", 1)[-1]), {"item": actual, "category": pack}
        return None


def _character_service(source: Any) -> Any:
    from core.character_preview_index import PreviewKeyIndex, character_pack_fingerprint
    from core.character_viewer_service import CharacterViewerService

    class ReadOnly(CharacterViewerService):
        """The app copies old thumbnails into the user folder, marks damaged packs and refreshes index files on first use."""

        def _adopt_legacy_thumbs(self):
            return None

        def thumb_index(self):   # a command may ask for a fresh look while the character page reads
            found = self._thumb_index
            if found is None:
                found = self._thumb_index = self._load_user_json(self.thumb_index_path, {})
            return found

        def _mark_extension_pack_corrupt(self):
            self._extension_keys = {}

        def preview_pack(self):
            if self._preview_pack is None:
                self._preview_pack = PreviewKeyIndex(self.preview_path, self.preview_index_cache_path, cache_write=False)
            return self._preview_pack

        def extension_pack(self):
            with self._extension_lock:
                if self._extension_keys is None:
                    pack = _data_file(source, "character_preview/character_pack.json")
                    try:
                        self._extension_keys = {} if pack is None or pack.with_suffix(".corrupt").exists() else PreviewKeyIndex(
                            pack, pack.with_name("ext-key-index.json"), extension=True, cache_write=False,
                            source_fingerprint=character_pack_fingerprint(pack))
                    except (OSError, ValueError):   # a damaged pack costs pictures, not the answer
                        self._extension_keys = {}
                return self._extension_keys

    return ReadOnly(source.project_root, save_root=source.save_dir, thumbnail_root=Path(source.data_dir) / "character_thumbnails")


class CharacterThumbs:
    def __init__(self, source: Any, mode: str):
        self.mode = mode
        dictionary = Path(source.project_root) / "data" / "character_analysis.json"
        if not dictionary.is_file():
            raise PictureError("missing_data", "The bundled character dictionary is missing from this NAIA folder")
        pack = _data_file(source, "character_preview/character_pack.json") or dictionary
        self.service = _kept(("character", str(source.user_root)), pack, lambda: _character_service(source))
        self.service._thumb_index = None   # the user may have made new thumbnails in the app meanwhile

    def state(self) -> dict[str, Any]:
        packs = [self.service.preview_pack(), self.service.extension_pack()]
        return {"pictures": len(set().union(*packs, self.service.thumb_index()))}

    def browse(self, args: Any) -> dict[str, Any]:
        if args.action == "categories":
            rows = [{"category": work, "name": self.service.group_ko().get(work, ""), "characters": len(people)}
                    for work, people in self.service.analysis().items() if isinstance(people, dict) and not work.startswith("_")]
            wanted = _fold(args.query)
            rows = sorted((row for row in rows if wanted in _fold(row["category"]) or wanted in _fold(row["name"])), key=lambda row: -row["characters"])
            return {"kind": "character", **_page(args, rows), "categories": rows[args.offset:args.offset + args.limit]}
        if args.category and args.category not in self.service.analysis():
            raise PictureError("category_not_found", "No such work; see thumbs categories --kind character <word>")
        found = self.service.build_list(args.category or self.service.GROUP_ALL, args.query, thumb_first=False, offset=args.offset, limit=args.limit)
        end = args.offset + args.limit
        return {"kind": "character", "total": found["total"], "offset": args.offset, "next_offset": end if end < found["total"] else None,
                "items": [{"item": row["character"], "category": row["group"], "gender": row["gender"], "posts": row["count"],
                           "has_picture": row["has_thumbnail"], "prompt": self._prompt(row["group"], row["character"])} for row in found["items"]],
                "note": "prompt = the tags the app writes for this character with the user's own character settings."}

    def _prompt(self, work: str, name: str) -> str:
        return self.service.build_prompt(work, name, api_mode=self.mode)["character_prompt"]

    def picture(self, item: str, category: str = "") -> tuple[bytes, dict[str, Any]] | None:
        name = item.replace("\\", "").strip()
        people = self.service.analysis()
        if category:
            work, name = category, next((key for key in people.get(category, {}) if _fold(key) == _fold(name)), "")
        else:
            work, name = next(((work, key) for work, rows in people.items() if isinstance(rows, dict) and not work.startswith("_")
                               for key in rows if _fold(key) == _fold(name)), ("", ""))
        if not name:
            return None
        try:
            data = self.service.thumbnail_path(work, name).read_bytes()
        except FileNotFoundError:
            data = self.service.preview_thumb(work, name)
        return (data, {"item": name, "category": work, "prompt": self._prompt(work, name)}) if data else None


class PresetThumbs:
    def __init__(self, source: Any, mode: str):
        from core.preset_bench_service import PresetBenchService
        from core.preset_thumbs import open_preset_thumbs
        path = _data_file(source, "preset_thumbs/preset_thumbs.json")
        if path is None:
            raise _missing("preset")
        self.index = _kept(("preset", str(path)), path, lambda: open_preset_thumbs(path, cache_write=False)[1])
        catalog = Path(source.project_root) / "data" / "outfit_presets.json"
        # An absent picture path: this object only looks up sets.
        self.sets = _kept("preset-sets", catalog, lambda: PresetBenchService(None, thumbs_path=path.with_name("not-used.json")))

    def state(self) -> dict[str, Any]:
        return {"pictures": len(self.index)}

    def browse(self, args: Any) -> dict[str, Any]:
        raise PictureError("invalid_arguments", "Find preset sets with the preset-sets command, then thumbs save --kind preset --item SET_ID",
                           {"then": ["preset-sets", "search", args.query or "<word>"]})

    def picture(self, item: str) -> tuple[bytes, dict[str, Any]] | None:
        try:
            row = self.sets.set_info(item)
        except KeyError:
            return None
        if row["key"] not in self.index:
            return None
        return base64.b64decode(self.index[row["key"]]), {"item": item, "tags": list(row["tags"])}


STORES = {"style": StyleThumbs, "artist": ArtistThumbs, "character": CharacterThumbs, "preset": PresetThumbs}


def thumb_kinds(source: Any) -> dict[str, Any]:
    rows = []
    for kind, (place, about, asset) in THUMB_KINDS.items():
        row = {"kind": kind, "in_the_app": place, "about": about}
        try:
            row.update(ready=True, **STORES[kind](source, "NAI").state())
        except PictureError as exc:
            row.update(ready=False, reason=str(exc), **({"asset": asset} if asset else {}))
        rows.append(row)
    return {"kinds": rows, "read_only": True,
            "next": "thumbs categories --kind K; thumbs search <word> --kind K; thumbs save --kind K --item NAME --output FOLDER, then look at the files"}


def _suffix(data: bytes) -> str:
    return ".jpg" if data[:2] == b"\xff\xd8" else ".webp" if data[:4] == b"RIFF" else ".png"


def _write(folder: Path, name: str, data: bytes) -> Path:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:100] or "picture"
    for number in range(1, 1000):
        path = folder / f"{stem}{'' if number == 1 else f' ({number})'}{_suffix(data)}"
        try:
            with path.open("xb") as handle:
                handle.write(data)
            return path
        except FileExistsError:
            if path.is_file() and path.read_bytes() == data:
                return path
    raise PictureError("output_exists", f"Too many files named {stem} in the output folder")


def save(args: Any, source: Any) -> dict[str, Any]:
    items = list(dict.fromkeys(item.strip() for item in args.item if item.strip()))
    if not items or len(items) > 40 or not args.output:
        raise PictureError("invalid_arguments", "thumbs save needs --output FOLDER and 1 to 40 --item")
    folder = Path(args.output).expanduser().resolve()
    if folder.exists() and not folder.is_dir():
        raise PictureError("invalid_arguments", "--output must be a folder")
    store = STORES[args.kind](source, args.mode)
    if args.category and args.kind not in {"artist", "character"}:
        raise PictureError("invalid_arguments", "save --category is for artist packs and characters' works")
    if args.category and args.kind == "artist" and args.category not in store.packs:
        raise PictureError("category_not_found", "No such installed pack; see thumbs categories --kind artist")
    found, missing = [], []
    for item in items:
        got = store.picture(item, args.category) if args.category else store.picture(item)
        found.append(got) if got else missing.append(item)
    if not found:
        raise PictureError("thumbnail_not_found", "No picture for: " + ", ".join(missing), {"missing": missing})
    from PIL import Image
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for data, info in found:
        with Image.open(io.BytesIO(data)) as image:
            size = image.size
        rows.append({**info, "file": str(_write(folder, info["item"], data)), "width": size[0], "height": size[1]})
    out = {"kind": args.kind, "items": rows, **({"missing": missing} if missing else {})}
    if args.kind == "style" and (plain := store.also([row["item"] for row in rows])):
        out["compare_with"] = [{"item": name, "file": str(_write(folder, name, data))} for name, data in plain]
    return out


# ---- the user's saved Assets ----
def _json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _inside(folder: Path, name: Any) -> Path | None:
    """A file in the folder itself; names in index files are data and must not lead elsewhere."""
    text = str(name or "")
    path = folder / text
    return path if text and Path(text).name == text and path.is_file() else None


def _picture(path: Path | None) -> dict[str, Any]:
    return {"image": str(path)} if path else {}


def _characters(source: Any) -> Any:
    from core.headless_character_asset_service import HeadlessCharacterAssetService
    service = HeadlessCharacterAssetService(SimpleNamespace(_save_path=lambda *parts: Path(source.save_dir).joinpath(*parts),
                                                            get_api_mode=lambda: ""))
    service._bootstrapped = True   # opening it in the app moves files of an old layout; here nothing is moved
    return service


def saved_character(source: Any, item: str, variation: str = "") -> dict[str, Any]:
    service = _characters(source)
    try:
        row = service.detail(item, variation)
        path = service.resolve_image_path(item, variation)
    except (FileNotFoundError, ValueError) as exc:
        raise PictureError("library_item_not_found", f"No such saved character: {item}{':' + variation if variation else ''}",
                           {"then": ["library", "list", "--kind", "character"]}) from exc
    return {"id": row["id"], "name": row["display_name"], "about": row["description"], "variation": row["variation"] or None,
            "character_prompt": row["character_prompt"], "character_negative": row["character_uc"], **_picture(path),
            "width": row["width"], "height": row["height"],
            "variations": [{"variation": other["hash"], "name": other["name"], "about": other["description"], "made_by": other["origin"],
                            "image": str(service.resolve_image_path(item, other["hash"]))} for other in row["variations"]],
            "use": f"generate --character asset:{row['id']}" + (f":{row['variation']}" if row["variation"] else "")}


def prompt_characters(args: Any, source: Any) -> list[dict[str, str]]:
    """generate --character: asset:ID[:VARIATION] becomes the saved character; core.agent_compose.cast reads the others."""
    negatives = getattr(args, "character_negative", None) or []
    if len(args.character) > 25 or len(negatives) > len(args.character):
        raise PictureError("invalid_arguments", "At most 25 --character, and not more --character-negative than --character")
    from core.agent_places import read
    rows = []
    for index, text in enumerate(args.character):
        said = read(text)
        row = {"prompt": said.pop("prompt"), "negative": ""}
        if row["prompt"].startswith("asset:"):
            _, item, variation = [*row["prompt"].split(":", 2), ""][:3]
            saved = saved_character(source, item, variation)
            row = {"prompt": saved["character_prompt"], "negative": saved["character_negative"], "asset": item, "name": saved["name"]}
        if not row["prompt"]:
            raise PictureError("invalid_arguments", f"--character number {index + 1} has no prompt text")
        if index < len(negatives):
            row["negative"] = negatives[index]
        rows.append({**row, **said})
    return rows


def _interactive(source: Any, kind: str) -> tuple[Path, list[dict[str, Any]]]:
    folder = Path(source.save_dir) / ("interactive_scene" if kind == "scene" else "interactive_snapshot")
    index = _json(folder / "index.json")
    rows = index.get("scenes" if kind == "scene" else "snapshots")
    rows = [row for row in rows if isinstance(row, dict) and row.get("id")] if isinstance(rows, list) else []
    return folder, sorted(rows, key=lambda row: -float(row.get("created_at") or 0))


def _person(row: Any) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}

    def tags(fields: Any) -> str:
        values = fields.values() if isinstance(fields, dict) else []
        return ", ".join(dict.fromkeys(str(tag) for value in values if isinstance(value, list) for tag in value if str(tag).strip()))

    fast = row.get("fast") if isinstance(row.get("fast"), dict) else {}
    gaze = [str(tag) for tag in row.get("gaze") or [] if isinstance(tag, str)]
    return {"name": str(row.get("name") or ""), "gender": str(row.get("gender") or ""), "position": str(row.get("pos") or ""),
            "tags": ", ".join(part for part in (tags(row.get("fields")), ", ".join(gaze), str(fast.get("p") or "")) if part),
            "negative": ", ".join(part for part in (tags(row.get("neg")), str(fast.get("n") or "")) if part)}


def _v5_scenes(source: Any) -> list[tuple[str, Path]]:
    folder = Path(source.save_dir) / "v5_scenes"
    rows = [(path.stem, path) for path in folder.glob("*.json") if not path.name.startswith("_")]   # saved before scenes had folders
    rows += [(f"{path.parent.name}/{path.stem}", path) for path in folder.glob("*/*.json") if not path.name.startswith("_")]
    return sorted(rows)


def _v5_picture(path: Path) -> Path | None:
    from core.v5_scene_store import THUMB_SUFFIX
    return _inside(path.parent, path.stem + THUMB_SUFFIX)


def _references(source: Any) -> list[dict[str, Any]]:
    folder = Path(source.save_dir) / "character_reference"
    book = _json(Path(source.save_dir) / "ref_vibe_library.json").get("character_reference")
    book = book if isinstance(book, dict) else {}
    named = book.get("items") if isinstance(book.get("items"), dict) else {}
    folders = {row.get("id"): row.get("name") for row in book.get("categories") or [] if isinstance(row, dict)}
    from core.ref_vibe_library import item_group, reference_settings
    rows = []
    for path in sorted((folder / "images").glob("*.png"), key=lambda path: -path.stat().st_mtime):
        row = named.get(path.stem) if isinstance(named.get(path.stem), dict) else {}
        name = row.get("name") or _json(folder / "metadata" / f"{path.stem}.json").get("character_name")
        rows.append({"id": path.stem, "name": str(name or ""), "group": item_group(row), "folder": str(folders.get(row.get("category")) or ""),
                     "fidelity": reference_settings(row.get("settings"))["fidelity"], "image": str(path)})
    return rows


def library(args: Any, source: Any) -> dict[str, Any]:
    if args.action == "kinds":
        counts = {"character": len(_characters(source).list_state()["characters"]), "v5-scene": len(_v5_scenes(source)),
                  "scene": len(_interactive(source, "scene")[1]), "snapshot": len(_interactive(source, "snapshot")[1]),
                  "reference": len(_references(source))}
        return {"kinds": [{"kind": kind, "about": about, "items": counts[kind]} for kind, about in LIBRARY_KINDS.items()], "read_only": True,
                "next": "library list --kind K; library show ID --kind K. Pictures are the user's own files: look, never change them"}
    if args.action == "show" and not args.item.strip():
        raise PictureError("invalid_arguments", "library show requires an id from library list")
    if args.variation and args.kind != "character":
        raise PictureError("invalid_arguments", "--variation is for --kind character")
    return {"kind": args.kind, **(show(args, source, args.item.strip()) if args.action == "show" else listing(args, source))}


def listing(args: Any, source: Any) -> dict[str, Any]:
    if args.kind == "character":
        service = _characters(source)
        rows = [{"id": row["id"], "name": row["display_name"], "variations": row["variation_count"],
                 "image": str(service.resolve_image_path(row["id"]))} for row in service.list_state()["characters"]]
    elif args.kind == "v5-scene":
        rows = [{"id": name, **_picture(_v5_picture(path))} for name, path in _v5_scenes(source)]
    elif args.kind == "reference":
        rows = _references(source)
    else:
        folder, found = _interactive(source, args.kind)
        rows = [{"id": row["id"], "name": str(row.get("name") or ""), "summary": str(row.get("summary") or ""),
                 "characters": row.get("char_count"), **_picture(_inside(folder, row.get("thumb")))} for row in found]
    return {**_page(args, rows), "items": rows[args.offset:args.offset + args.limit]}


def show(args: Any, source: Any, item: str) -> dict[str, Any]:
    if args.kind == "character":
        return saved_character(source, item, args.variation.strip())
    missing = PictureError("library_item_not_found", f"No such {args.kind}: {item}", {"then": ["library", "list", "--kind", args.kind]})
    if args.kind == "v5-scene":
        from core.v5_scene_store import normalize_scene
        path = dict(_v5_scenes(source)).get(item)
        if path is None:
            raise missing
        scene = normalize_scene(_json(path))
        return {"id": item, "mode": scene["mode"], "prompt": scene["prompt"], "resolution": scene["resolution"], "position_mode": scene["position_mode"],
                "characters": [{"name": row["custom_name"], "character_prompt": row["prompt"], "character_negative": row["uc"],
                                "position": row["position"]} for row in scene["characters"]], **_picture(_v5_picture(path))}
    if args.kind == "reference":
        row = next((row for row in _references(source) if row["id"] == item), None)
        if row is None:
            raise missing
        note = _json(Path(source.save_dir) / "character_reference" / "metadata" / f"{item}.json")
        return {**row, "character_prompt": str(note.get("character_prompt") or ""), "character_negative": str(note.get("character_uc") or ""),
                "source_prompt": str(note.get("source_prompt") or "")}
    folder, rows = _interactive(source, args.kind)
    row = next((row for row in rows if row["id"] == item), None)
    body = _json(path) if row and (path := _inside(folder, f"{item}.json")) else {}
    if not body:
        raise missing
    out = {"id": item, "name": str(row.get("name") or ""), "summary": str(row.get("summary") or ""),
           "characters": [_person(person) for person in body.get("chars") or []], **_picture(_inside(folder, row.get("thumb")))}
    if args.kind == "scene":
        overall = body.get("globals") if isinstance(body.get("globals"), dict) else {}
        slots = overall.get("slots") if isinstance(overall.get("slots"), dict) else {}
        parts = [tag for value in slots.values() if isinstance(value, list) for tag in value] + list(overall.get("composition_tags") or [])
        out["scene_tags"] = ", ".join(str(part) for part in [*parts, overall.get("free_text")] if part)
        out["negative"] = str(overall.get("fast_negative") or "")
    return out
