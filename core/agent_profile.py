"""Which NAIA data folder the Agent CLI works on, and what it takes over from the app that uses that folder.

One rule decides the folder for every command, and every result names it. Order:
  1. --user-data
  2. NAIA_USER_DATA_DIR / NAIA_PORTABLE (set by the app shell)
  3. the folder saved with `profile use <path>` (kept per program folder)
  4. the `user-data` next to the portable that contains this program
  5. %APPDATA%/NAIA
Settings, presets and credentials come from that folder only. The large read-only data (tag archive, event map) is shared:
if the folder lacks it, another NAIA folder on this PC lends its copy before anything is downloaded (`data_folders`).
Reading a profile never writes to it: a command works on a private copy of the settings built by `mirror_settings`.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
import json
import os
from pathlib import Path
from typing import Any

from core.runtime_paths import RuntimePaths, resolve_runtime_paths

SOURCE_LABELS = {
    "argument": "--user-data",
    "environment": "NAIA_USER_DATA_DIR / NAIA_PORTABLE",
    "saved": "profile use",
    "portable": "user-data of the portable that contains this program",
    "default": "%APPDATA%/NAIA (nothing else selected)",
}
# App state that belongs to the running window, not to a request the agent describes itself.
_SESSION_KEYS = frozenset({"random_resolution", "auto_fit_resolution", "prompt_fixed", "wildcard_standalone",
                           "auto_generate"})


class ProfileError(ValueError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.details = code, details or {}


def _default_root(env: Mapping[str, str]) -> Path:
    clean = {key: value for key, value in env.items() if key not in {"NAIA_USER_DATA_DIR", "NAIA_PORTABLE"}}
    return resolve_runtime_paths(env=clean, portable=False).user_root


def _pin_file(env: Mapping[str, str]) -> Path:
    return _default_root(env) / "config" / "agent_cli.json"


def _pins(env: Mapping[str, str]) -> dict[str, str]:
    pins = _settings(env).get("profiles")
    return {str(key): str(value) for key, value in pins.items()} if isinstance(pins, dict) else {}


def _key(project_root: Path) -> str:
    return os.path.normcase(str(project_root))


def _enclosing_portable(project_root: Path) -> Path | None:
    """<portable>/resources/naia-backend -> <portable>/user-data."""
    if project_root.name.lower() != "naia-backend" or project_root.parent.name.lower() != "resources":
        return None
    root = project_root.parent.parent / "user-data"
    return root if root.is_dir() else None


def _used(root: Path) -> bool:
    """A folder the app has actually run in (an empty or config-only folder is no choice to offer)."""
    return (root / "save" / "app_settings.json").is_file() or (root / "data" / "tags").is_dir()


def _candidates(project_root: Path, env: Mapping[str, str]) -> list[Path]:
    found = [_enclosing_portable(project_root), project_root / "NAIA-Portable" / "user-data",
             project_root / "user-data", _default_root(env)]
    unique = {os.path.normcase(str(path.resolve())): path.resolve() for path in found if path is not None}
    return [path for path in unique.values() if _used(path)]


def _user_data_of(path: str | Path) -> Path:
    """A portable's own folder (with NAIA.exe) stands for the user-data inside it."""
    root = Path(path).expanduser().resolve()
    return root / "user-data" if not _used(root) and _used(root / "user-data") else root


def _settings(env: Mapping[str, str]) -> dict[str, Any]:
    try:
        data = json.loads(_pin_file(env).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def data_folders(paths: RuntimePaths, *, env: Mapping[str, str] | None = None) -> list[tuple[Path, str]]:
    """(`data` folder, whose it is), in the order they are read: this profile, other NAIA folders, the program folder."""
    env = os.environ if env is None else env
    saved = _settings(env).get("data_folders")
    named = [Path(str(item)) for item in saved] if isinstance(saved, list) else []
    others = [*named, *(Path(value) for value in _pins(env).values()), *_candidates(paths.project_root, env)]
    rows = [(paths.data_dir, "profile"), *((root / "data", "other_profile") for root in others),
            (paths.project_root / "data", "program_folder")]
    unique: dict[str, tuple[Path, str]] = {}
    for folder, whose in rows:
        if whose == "profile" or folder.is_dir():
            unique.setdefault(os.path.normcase(str(folder.resolve())), (folder, whose))
    return list(unique.values())


def share_data(path: str, *, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """`profile share <folder>`: a NAIA folder elsewhere on this PC whose large data may be read."""
    env = os.environ if env is None else env
    root = _user_data_of(path)
    if not (root / "data").is_dir():
        raise ProfileError("profile_not_found", "Not a NAIA folder: it has no data folder", {"user_data": str(root)})
    settings = _settings(env)
    folders = [str(item) for item in settings.get("data_folders") or [] if os.path.normcase(str(item)) != os.path.normcase(str(root))]
    _write_settings({**settings, "version": 1, "data_folders": [str(root), *folders]}, env)
    return {"data_folders": [str(root), *folders], "note": "Only its tag archive and event map are read. Settings still come from the profile."}


def _write_settings(settings: dict[str, Any], env: Mapping[str, str]) -> None:
    file = _pin_file(env)
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(f"{file.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, file)


def resolve(args: Any = None, *, env: Mapping[str, str] | None = None) -> tuple[RuntimePaths, str]:
    """(paths, how it was chosen). Never creates anything."""
    env = os.environ if env is None else env
    base = resolve_runtime_paths(env=env)
    given = getattr(args, "user_data", None)
    if given:
        root, source = Path(given).expanduser().resolve(), "argument"
    elif env.get("NAIA_USER_DATA_DIR") or base.portable:
        return base, "environment"
    elif pinned := _pins(env).get(_key(base.project_root)):
        root, source = Path(pinned), "saved"
        if not root.is_dir():
            raise ProfileError("profile_not_found", "The saved profile folder no longer exists; choose one with "
                               "`profile use <path>` or remove the choice with `profile clear`", {"user_data": str(root)})
    elif enclosing := _enclosing_portable(base.project_root):
        root, source = enclosing.resolve(), "portable"
    else:
        return base, "default"
    return RuntimePaths(base.project_root, base.resource_root, root, base.portable), source


def describe(args: Any, *, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Short profile record that goes with every result."""
    env = os.environ if env is None else env
    paths, source = resolve(args, env=env)
    record: dict[str, Any] = {"user_data": str(paths.user_root), "selected_by": source}
    if mode := app_state(paths).get("api_mode"):
        record["app_mode"] = mode
    if source == "default":
        others = [str(root) for root in _candidates(paths.project_root, env)
                  if os.path.normcase(str(root)) != os.path.normcase(str(paths.user_root))]
        if others:
            record["other_profiles"] = others
            record["warning"] = ("No profile was selected, so this is the default folder. Other NAIA folders with their own "
                                 "presets and settings exist. Pass --user-data, or save the choice with `profile use <path>`.")
    return record


def label_of(root: Path, project_root: Path, env: Mapping[str, str]) -> str:
    """The name of a NAIA folder for the user."""
    def same(other: Path) -> bool:
        return os.path.normcase(str(root.resolve())) == os.path.normcase(str(other.resolve()))
    if same(_default_root(env)):
        return "설치판 기본 폴더"
    if same(project_root / "user-data"):
        return "개발 폴더"
    return root.parent.name if root.name.lower() == "user-data" else root.name


def folders(args: Any, *, env: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """The NAIA folders the user can choose from. Only one if the caller named it (--user-data or the environment)."""
    env = os.environ if env is None else env
    paths, source = resolve(args, env=env)
    roots = [paths.user_root]
    if source not in {"argument", "environment"}:
        known = _candidates(paths.project_root, env)
        roots = ([paths.user_root] if source != "default" or _used(paths.user_root) or not known else []) + known
    rows: dict[str, dict[str, Any]] = {}
    for root in roots:
        file = root / "save" / "app_settings.json"
        saved = file.stat().st_mtime if file.is_file() else None
        rows.setdefault(os.path.normcase(str(root.resolve())), {
            "path": str(root), "label": label_of(root, paths.project_root, env), "time": saved,
            "saved": datetime.fromtimestamp(saved).strftime("%Y-%m-%d %H:%M") if saved else None,
            "in_use": source != "default" and root == paths.user_root})
    latest = max(rows.values(), key=lambda row: row["time"] or 0)
    for row in rows.values():
        row["last_used"] = len(rows) > 1 and row is latest and bool(row.pop("time"))
        row.pop("time", None)
    return sorted(rows.values(), key=lambda row: (not row["in_use"], not row["last_used"]))


def app_state(paths: RuntimePaths) -> dict[str, Any]:
    """The app's saved `remote_web` state, read only (no repair or rename of a damaged file)."""
    for name in ("app_settings.json", "app_settings.json.bak"):
        try:
            data = json.loads((paths.save_dir / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        state = data.get("remote_web") if isinstance(data, dict) else None
        if isinstance(state, dict):
            return state
    return {}


def _plane(state: Mapping[str, Any], mode: str) -> dict[str, Any]:
    planes = state.get("remote_param_planes")
    plane = planes.get(mode) if isinstance(planes, dict) else None
    if not isinstance(plane, dict) and not planes and str(state.get("api_mode") or "NAI").upper() == mode:
        plane = state.get("remote_params")   # settings file from before per-mode planes
    if not isinstance(plane, dict):
        return {}
    return {key: value for key, value in plane.items()
            if key not in _SESSION_KEYS and not key.startswith("web_session_")}


def size_switches(paths: RuntimePaths, mode: str) -> dict[str, bool]:
    """Rnd Res and Auto Res as they stand in the app."""
    state = app_state(paths)
    planes = state.get("remote_param_planes") or {str(state.get("api_mode") or "NAI").upper(): state.get("remote_params")}
    plane = planes.get(mode) or {}
    return {key: str(plane.get(key, False)).lower() == "true" for key in ("random_resolution", "auto_fit_resolution")}


def app_settings(paths: RuntimePaths, mode: str) -> dict[str, Any]:
    """The app's current settings for one mode: {"parameters", "negative_prompt" (None = never saved)}."""
    state = app_state(paths)
    prompts = state.get("prompt_planes")
    prompt = prompts.get(mode) if isinstance(prompts, dict) else None
    if not isinstance(prompt, dict) and not prompts and state and str(state.get("api_mode") or "NAI").upper() == mode:
        prompt = state
    negative = prompt.get("negative_prompt") if isinstance(prompt, dict) else None
    return {"parameters": _plane(state, mode), "negative_prompt": None if negative is None else str(negative)}


def permanent_exclude(paths: RuntimePaths) -> str:
    """The app's standing exclusion line (Search window); the app applies it to Random and to the event map."""
    try:
        data = json.loads((paths.save_dir / "remote_web_filter_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("exclude_permanent") or "").strip() if isinstance(data, dict) else ""


def mirror_settings(source: RuntimePaths, private: RuntimePaths, mode: str) -> None:
    """Give the private session the app's saved settings, without its window state, prompt text or folders."""
    state = app_state(source)
    if not state:
        return
    settings = {name: app_settings(source, name) for name in ("NAI", "WEBUI", "COMFYUI")}
    mirrored = {
        "version": 2, "api_mode": mode,
        "remote_param_planes": {name: value["parameters"] for name, value in settings.items() if value["parameters"]},
        "prompt_planes": {name: {"prompt": "", "negative_prompt": value["negative_prompt"]}
                          for name, value in settings.items() if value["negative_prompt"] is not None},
    }
    for key in ("local_generation_timeout_seconds", "comfyui_return_format", "inpaint_request_options"):
        if key in state:
            mirrored[key] = state[key]
    private.save_dir.mkdir(parents=True, exist_ok=True)
    (private.save_dir / "app_settings.json").write_text(
        json.dumps({"remote_web": mirrored}, ensure_ascii=False), encoding="utf-8")
    keywords = source.save_dir / "comfyui_loras.json"      # 프롬프트의 lora:예약어(외부 ComfyUI)
    if keywords.is_file():
        (private.save_dir / keywords.name).write_bytes(keywords.read_bytes())


# What the app reads from its save folder while it makes a prompt, besides the presets: the conditional rules, protected and hidden
# tags, and the user's values for the automatic weights. Without them the same preset gives another prompt than in the app.
# resolutions.json: the user's list of sizes, for Rnd Res.
PROMPT_FILES = ("PromptListModifierModule_*.json", "pp_category_filters.json", "danbooru_auto_weight_user.json", "e621_boost_user.json",
                "resolutions.json")
CHUNKS = "instant_wildcard"   # $group:key


def prompt_files(save_roots: list[Path]) -> list[tuple[Path, Path]]:
    """(file, place below the save folder) of these settings. A later folder wins: file by file, but the chunks as one folder, as in the app."""
    found = {}
    for root in save_roots:
        found.update({file.name: file for pattern in PROMPT_FILES for file in root.glob(pattern) if file.is_file()})
    chunks = next((root / CHUNKS for root in reversed(save_roots) if (root / CHUNKS).is_dir()), None)
    return [*((file, Path(name)) for name, file in found.items()),
            *((file, Path(CHUNKS) / file.name) for file in (chunks.glob("*.json") if chunks else ()) if file.is_file())]


def tag_archive(paths: RuntimePaths) -> tuple[Path, list[Path], str]:
    """(folder, files, where) of the one tag archive that is read: the profile's own, else the fullest other copy."""
    found = [(folder / "tags", sorted((folder / "tags").glob("tags_*.parquet")), where) for folder, where in data_folders(paths)]
    if found[0][1]:
        return found[0]
    return max(found, key=lambda row: len(row[1]))   # the first of equals


def _archive_stat(folder: Path) -> dict[str, tuple[int, int, int]]:
    rows = {}
    for file in folder.glob("tags_*.parquet"):
        stat = file.stat()
        rows[file.name] = (stat.st_size, stat.st_dev, stat.st_ino)
    return rows


def status(args: Any, *, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    env = os.environ if env is None else env
    paths, source = resolve(args, env=env)
    state = app_state(paths)
    folder, files, where = tag_archive(paths)
    mine = _archive_stat(folder)
    copies = []
    for root in _candidates(paths.project_root, env):
        other = _archive_stat(root / "data" / "tags")
        if not other or os.path.normcase(str((root / "data" / "tags").resolve())) == os.path.normcase(str(folder.resolve())):
            continue
        shared = all(name in mine and mine[name][1:] == row[1:] for name, row in other.items())
        copies.append({"directory": str(root / "data" / "tags"), "files": len(other),
                       "bytes": sum(row[0] for row in other.values()),
                       "same_names_and_sizes": {k: v[0] for k, v in other.items()} == {k: v[0] for k, v in mine.items()},
                       "uses_extra_disk_space": not shared})
    result = {
        "user_data": str(paths.user_root), "exists": paths.user_root.is_dir(), "selected_by": source,
        "selection_rule": SOURCE_LABELS[source], "program_folder": str(paths.project_root),
        "app_mode": state.get("api_mode"), "app_settings_found": bool(state),
        "profiles": [{"user_data": str(root), "selected": os.path.normcase(str(root)) == os.path.normcase(str(paths.user_root)),
                      "app_mode": app_state(RuntimePaths(paths.project_root, paths.resource_root, root, False)).get("api_mode")}
                     for root in _candidates(paths.project_root, env)],
        "tag_archive": {"directory": str(folder), "source": where, "files": len(files),
                        "bytes": sum(row[0] for row in mine.values()),
                        "authority": "Searches read only this directory. Another copy is read instead only if this profile has none; copies are never merged."},
        "other_tag_archives": copies,
        "shared_data_order": [str(folder) for folder, _ in data_folders(paths, env=env)],
    }
    if copies:
        result["note"] = ("Other copies belong to other NAIA folders. The CLI never deletes them; ask the user before "
                          "removing one, because the app that uses that folder needs it.")
    return result


def save_choice(path: str | None, *, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Remember (path) or forget (None) the folder for this program folder."""
    env = os.environ if env is None else env
    base = resolve_runtime_paths(env=env)
    pins = _pins(env)
    if path is None:
        previous = pins.pop(_key(base.project_root), None)
    else:
        root = _user_data_of(path)
        if not _used(root):
            raise ProfileError("profile_not_found", "Not a NAIA user-data folder (no save/app_settings.json and no data/tags)",
                               {"user_data": str(root)})
        previous = pins.get(_key(base.project_root))
        pins[_key(base.project_root)] = str(root)
    if path is not None or previous is not None:
        _write_settings({**_settings(env), "version": 1, "profiles": pins}, env)
    return {"program_folder": str(base.project_root), "saved": None if path is None else str(root), "previous": previous,
            "note": "Applies to CLI calls from this program folder that do not pass --user-data."}
