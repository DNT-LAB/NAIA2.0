"""Discover, describe and invoke NAIA capabilities as JSON.

Start with capabilities overview/search/describe/audit. call and batch invoke
registered transports on a live backend, using that backend's state and credentials.
Convenience commands (all others) own a separate serverless session that starts from the
settings the app last saved; they do not define the full feature boundary.

Every result names the NAIA folder it used (`profile`). See `profile` and `workflow status`
first when a model, preset or workflow is not the expected one. Typical flow:
  profile -> presets -> search "tag, tag" (or event-map narrow --include "tag, *tag" --exclude "tag")
  -> generate --random --query "tag, tag" (or the same --include/--exclude) --count 4 --output out.png --dry-run -> without --dry-run
Images carry their prompt, seed and model; read them back with `inspect <image>`.

preset-sets is the read-only browser for the web UI's /의상 · /자세 · /표정 · /배경 popup: ready-made tag sets
(outfit, pose, two-person, expression, background). Typical flow:
  preset-sets kinds -> categories --kind K -> seeds --kind K --category C
  -> sets --kind K --seed S -> use a set's "text" in a prompt
  (or: search <tag or Korean name>, text --id <set id>, random --kind K [--seed S]).
It never generates, spends Anlas or writes user data. `presets` is a different thing:
saved generation settings.
"""
from __future__ import annotations

import argparse
from collections import deque
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
import io
import json
import math
import os
from pathlib import Path
import random
import shutil
import sys
import tempfile
from typing import Any


class CliError(ValueError):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code, self.details = code, details


# Tag-set kinds of the preset catalog, in the web UI's tab order: kind -> (UI label, meaning).
PRESET_SET_KINDS = {
    "outfit": ("의상", "Outfit: clothing tags that are worn together"),
    "event": ("자세", "Pose/action of one character"),
    "link": ("2인", "Interaction between two characters"),
    "expression": ("표정", "Facial expression"),
    "scene": ("배경", "Background/scene"),
}
EVENT_MAP_ACTIONS = ("state", "suggest", "narrow", "explore", "sample", "browse", "tree", "describe")
EVENT_MAP_NEEDS = {"suggest": "query", "describe": "query", "explore": "pins", "browse": "group"}
PRESET_SET_ACTIONS = ("kinds", "categories", "seeds", "sets", "search", "text", "random")
_PRESET_SET_NEEDS = {"categories": ("kind",), "seeds": ("kind",), "sets": ("kind", "seed"),
                     "search": ("query",), "text": ("id",), "random": ("kind",)}


PROVIDER_FAILURES = {"batch_incomplete", "provider_rejected_workflow"}


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise CliError("invalid_arguments", message)


def parser() -> argparse.ArgumentParser:
    p = JsonParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--user-data", help="Existing NAIA user-data directory (default: see `profile`)")
    p.add_argument("--credentials-file", help="Existing secure_tokens.json; contents are never printed")
    p.add_argument("--mode", choices=["NAI", "WEBUI", "COMFYUI"], help="Provider (default: NAI)")
    p.add_argument("--credential-env", help="Read a credential from this environment variable, without saving it")
    p.add_argument("--log", help="Append service diagnostics (secrets removed) to this .log or .txt file")
    commands = p.add_subparsers(dest="command", required=True)
    profile = commands.add_parser("profile", help="Show which NAIA folder is used and why; save or clear the choice")
    profile.add_argument("action", choices=["status", "use", "clear"], nargs="?", default="status")
    profile.add_argument("path", nargs="?", default="", help="use: the user-data folder to use from now on")
    workflow = commands.add_parser("workflow", help="ComfyUI: show the workflow and model really used, list server models, change them")
    workflow.add_argument("action", choices=["status", "models", "use", "load", "set-model"], nargs="?", default="status")
    workflow.add_argument("target", nargs="?", default="", help="use: custom|bypass|default; load: file; set-model: model file name; models: filter")
    workflow.add_argument("--apply", action="store_true", help="Write the change to the user's profile; without it only the plan is shown")
    workflow.add_argument("--keep-preset", action="store_true", help="set-model: leave the current preset's model as it is")
    workflow.add_argument("--force", action="store_true", help="set-model: accept a name the server does not list")
    search = commands.add_parser("search", help="Count and sample posts of the tag archive; no prompt is made")
    event_map = commands.add_parser("event-map", help="Tags that really occur together: find, explore and sample")
    event_map.add_argument("action", choices=EVENT_MAP_ACTIONS, nargs="?", default="state")
    event_map.add_argument("query", nargs="?", default="", help="narrow: show only remaining tags with this word; suggest: word, or several with commas (English or Korean); describe: tag")
    for name, text in (("group", "browse/narrow: group id from state"), ("subcategory", "browse: subcategory id"),
                       ("d1", "tree: branch"), ("d2", "tree: group"), ("d3", "tree: section")):
        event_map.add_argument("--" + name, default="", help=text)
    event_map.add_argument("--sort", choices=["mix", "lift", "posts"], help="explore (default lift), narrow (default mix)")
    inspect_image = commands.add_parser("inspect", help="Read prompt, seed, model and workflow from an image file")
    inspect_image.add_argument("image")
    wildcards = commands.add_parser("wildcards", help="List wildcards, or the lines of one")
    wildcards.add_argument("name", nargs="?", default="")
    wildcards.add_argument("--query", default="", help="Part of a wildcard name")
    for sub in (search, event_map, wildcards):
        sub.add_argument("--limit", type=int, default=3 if sub is search else 20)
        if sub is not search:
            sub.add_argument("--offset", type=int, default=0)
    capabilities = commands.add_parser("capabilities", help="Discover, describe and audit the full registered/source capability catalog")
    capabilities.add_argument("action", choices=["overview", "list", "search", "describe", "audit"], nargs="?", default="overview")
    capabilities.add_argument("query", nargs="?", default="", help="Search terms or capability ID")
    capabilities.add_argument("--kind", default="", choices=["", "http", "websocket", "module", "service", "python", "frontend", "shell"])
    capabilities.add_argument("--offset", type=int, default=0)
    capabilities.add_argument("--limit", type=int, default=30)
    capability_target = capabilities.add_mutually_exclusive_group()
    capability_target.add_argument("--server", help="Inspect the actual live backend; omitted means source-only discovery")
    capability_target.add_argument("--standalone", action="store_true", help="Inspect a private command-scoped runtime using existing local data")
    capabilities.add_argument("--timeout", type=float, default=60)
    capabilities.add_argument("--details", action="store_true", help="Include full audit gaps and file coverage")
    capabilities.add_argument("--output", help="Write full discovery JSON to a new file")
    call = commands.add_parser("call", help="Invoke a discovered HTTP/WebSocket/module capability on a live backend")
    call.add_argument("capability", help="ID returned by capabilities; e.g. http:GET:/api/thumb/state")
    batch = commands.add_parser("batch", help="Invoke a JSON array of discovered operations in one connected session")
    for sub in (call, batch):
        target = sub.add_mutually_exclusive_group()
        target.add_argument("--server", default="http://127.0.0.1:7243")
        target.add_argument("--standalone", action="store_true", help="Run existing routes in a private CLI session; no running web server required")
        sub.add_argument("--input", default="{}" if sub is call else "-", help="JSON, @file.json or - for stdin")
        sub.add_argument("--timeout", type=float, default=60)
        sub.add_argument("--observe", type=float, default=0, help="Observe WebSocket events after dispatch, in seconds (0..300)")
    call.add_argument("--output", help="Save an HTTP response (including binary images) to a new file")
    run = commands.add_parser("run", help="Read a JSON request object from a file or stdin (-)")
    run.add_argument("request", help="JSON file path, or - for stdin")
    commands.add_parser("auth", help="Report credential availability; does not call a provider")
    commands.add_parser("models", help="Offline model catalog, differences, constraints and exact selection keys")
    assets = commands.add_parser("assets", help="Inspect required downloads; install only after item-specific user approval")
    assets.add_argument("action", choices=["list", "install"], nargs="?", default="list")
    assets.add_argument("item", nargs="?", default="")
    assets.add_argument("--approve-download", help="Exact asset ID approved by the user; never infer consent from the original task")
    presets = commands.add_parser("presets", help="List presets (saved generation settings), or inspect one with --name")
    presets.add_argument("--name")
    preset_sets = commands.add_parser(
        "preset-sets", help="Browse ready-made tag sets (outfit/pose/two-person/expression/background) and get "
                            "prompt text for one; read-only. Not the generation settings of `presets`")
    preset_sets.add_argument("action", choices=PRESET_SET_ACTIONS, nargs="?", default="kinds")
    preset_sets.add_argument("query", nargs="?", default="", help="search: English tag or Korean name")
    preset_sets.add_argument("--kind", choices=list(PRESET_SET_KINDS), help="Required except for kinds/search/text")
    preset_sets.add_argument("--category", default="", help="Category name exactly as returned by categories")
    preset_sets.add_argument("--subcategory", default="", help="Subcategory name exactly as returned by categories")
    preset_sets.add_argument("--seed", default="", help="Seed tag naming a group of sets (from seeds/search); not an image seed")
    preset_sets.add_argument("--pool", default="", help="Pool returned with a seed; empty = the normal merged pools")
    preset_sets.add_argument("--id", default="", help="Set id (from sets/search) for text")
    preset_sets.add_argument("--include-separate", action="store_true",
                             help="search/seeds/random: also use the separately listed pools (rows whose pool is not empty)")
    preset_sets.add_argument("--random-seed", type=int, help="random: make the pick repeatable")
    preset_sets.add_argument("--limit", type=int, default=50)
    preset_sets.add_argument("--offset", type=int, default=0)
    tags = commands.add_parser("tags", help="Search the existing English/Korean tag index")
    tags.add_argument("query")
    tags.add_argument("--limit", type=int, default=20)
    composing = []
    for name in ("random", "generate"):
        sub = commands.add_parser(name, help="Compose a parquet prompt" if name == "random" else "Generate and save one image")
        sub.add_argument("--preset", help="Omit to use the app's current preset and settings; override only for a deliberate change")
        sub.add_argument("--query", default="", help="Existing search syntax: comma AND, {a|b} OR, *exact; not ratings")
        sub.add_argument("--count", type=int, default=1, help="Number of different prompts/images (random: 1..100, generate: 1..50)")
        sub.add_argument("--negative", help="Override the preset negative, including an empty string")
        sub.add_argument("--model", help="NAI: namespaced ID such as nai:NAID5F; run models for valid choices")
        sub.add_argument("--width", type=int)
        sub.add_argument("--height", type=int)
        sub.add_argument("--steps", type=int)
        sub.add_argument("--cfg", type=float)
        sub.add_argument("--seed", type=int, help="Image generation seed")
        if name == "generate":
            source = sub.add_mutually_exclusive_group(required=True)
            source.add_argument("--random", action="store_true", help="Compose a parquet prompt, then generate it")
            source.add_argument("--prompt", help="Exact prompt (preset still supplies generation settings)")
            sub.add_argument("--output", required=True, help="New PNG path; existing files are never overwritten")
            sub.add_argument("--workflow", default="current",
                             help="ComfyUI: current, custom, bypass, default, or a workflow file; for this call only")
            sub.add_argument("--dry-run", action="store_true", help="Normalize request without calling the provider")
        composing.append(sub)
    search.add_argument("query", nargs="?", default="", help="Existing search syntax: comma AND, {a|b} OR, *exact; not ratings")
    for sub in (*composing, search, event_map):
        everything = sub is search
        sub.add_argument("--exclude", default="", help="Terms or tags to leave out")
        sub.add_argument("--ratings", default="gsqe" if everything else "g",
                         help="Allowed ratings, e.g. g or gsqe (default: %(default)s). The only way to filter by rating")
        sub.add_argument("--random-seed", type=int, help="Seed Python/NumPy prompt sampling separately from image seed")
        sub.add_argument("--no-permanent-exclude", action="store_true",
                         help="Do not apply the app's standing exclusion line (reported as permanent_exclude; never applied to --parquet)")
        if sub is not event_map:
            sub.add_argument("--parquet", action="append", default=[], help="Input parquet file or folder instead of the archive; repeatable")
        if sub is not search:
            sub.add_argument("--include", default="", help="Event map, as in the app's Draft Mode: comma list of words that must be "
                             "part of a tag name on the post, or *name for exactly that tag. --exclude then works the same way")
            sub.add_argument("--pins", default="", help="Event map: comma list of exact tag names that must all be on the post")
            sub.add_argument("--persons", default="", help="Event map: person groups such as 1girl_solo (see event-map state)")
    return p


# Commands whose positional words come after the options in a JSON request.
_POSITIONALS = {"tags": ("query",), "search": ("query",), "event-map": ("action", "query"), "profile": ("action", "path"),
                "workflow": ("action", "target"), "inspect": ("image",), "wildcards": ("name",)}
_DEFAULT_ACTIONS = {"event-map": "state", "profile": "status", "workflow": "status"}
_FLAGS = {"random", "dry_run", "details", "standalone", "include_separate", "apply", "keep_preset", "force", "no_permanent_exclude"}


def parse_args(argv=None):
    args = _parse(argv)
    args.mode_given = args.mode is not None
    args.mode = args.mode or ("COMFYUI" if args.command == "workflow" else "NAI")
    return args


def _parse(argv):
    args = parser().parse_args(argv)
    if args.command != "run":
        return args
    try:
        raw = sys.stdin.read() if args.request == "-" else Path(args.request).read_text(encoding="utf-8-sig")
        request = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise CliError("invalid_request", "Cannot read JSON request") from exc
    if not isinstance(request, dict) or request.get("command") not in {"auth", "models", "assets", "presets", "preset-sets", "tags", "random", "generate", "capabilities", "call", "batch", *_POSITIONALS}:
        raise CliError("invalid_request", "Request must be an object with a supported command")
    tokens = []
    request = dict(request)
    command = request.pop("command")
    for key in ("user_data", "credentials_file", "credential_env", "mode", "log"):
        value = request.pop(key, getattr(args, key))
        if value is not None:
            tokens.extend(["--" + key.replace("_", "-"), str(value)])
    tokens.append(command)
    if command == "capabilities":
        tokens.extend([str(request.pop("action", "overview")), str(request.pop("query", ""))])
    elif command == "assets":
        tokens.extend([str(request.pop("action", "list")), str(request.pop("item", ""))])
    elif command == "call":
        tokens.append(str(request.pop("capability", "")))
    elif command == "preset-sets":
        tokens.extend([str(request.pop("action", "kinds")), str(request.pop("query", ""))])
    words = [str(request.pop(key, _DEFAULT_ACTIONS.get(command, "") if key == "action" else ""))
             for key in _POSITIONALS.get(command, ())]
    for key, value in request.items():
        if key == "input" and command in {"call", "batch"} and isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        if key in _FLAGS:
            if not isinstance(value, bool):
                raise CliError("invalid_request", f"{key} must be a JSON boolean")
            if value:
                tokens.append("--" + key.replace("_", "-"))
            continue
        if isinstance(value, list) and key in {"include", "pins", "persons", "exclude"} and all(isinstance(item, str) for item in value):
            value = ", ".join(value)
        values = value if isinstance(value, list) and key == "parquet" else [value]
        for item in values:
            if isinstance(item, (dict, list, bool)) or item is None:
                raise CliError("invalid_request", f"Invalid value for {key}")
            # Equals keeps a prompt starting with '-' from being parsed as a flag.
            tokens.append("--" + key.replace("_", "-") + "=" + str(item))
    if words:
        tokens.extend(["--", *words])
    return parser().parse_args(tokens)


def check_log(args):
    """--log appends, so it must never be able to reach a settings, preset or image file."""
    if args.log and Path(args.log).suffix.lower() not in {".log", ".txt"}:
        args.log, given = None, args.log
        raise CliError("invalid_arguments", f"--log needs a .log or .txt file: {given}")


def validate(args):
    check_log(args)
    if args.command == "tags" and not 1 <= args.limit <= 100:
        raise CliError("invalid_arguments", "--limit must be between 1 and 100")
    if args.command == "preset-sets":
        missing = [name for name in _PRESET_SET_NEEDS.get(args.action, ())
                   if not str(getattr(args, name) or "").strip()]
        if missing:
            raise CliError("invalid_arguments", f"preset-sets {args.action} requires "
                           + ", ".join("a query" if name == "query" else "--" + name for name in missing))
        if not 1 <= args.limit <= 500 or args.offset < 0:
            raise CliError("invalid_arguments", "--limit must be between 1 and 500 and --offset must not be negative")
    if args.command == "event-map":
        need = EVENT_MAP_NEEDS.get(args.action)
        if need and not str(getattr(args, need)).strip():
            raise CliError("invalid_arguments", f"event-map {args.action} requires " + ("a word" if need == "query" else "--" + need))
        if args.action == "narrow" and (args.pins or args.limit > 200):
            raise CliError("invalid_arguments", "event-map narrow takes --include, not --pins, and --limit up to 200")
        if args.action != "narrow" and args.include:
            raise CliError("invalid_arguments", f"--include is for event-map narrow; event-map {args.action} takes --pins")
    if args.command in {"search", "event-map", "wildcards"} and (not 0 <= args.limit <= 500 or getattr(args, "offset", 0) < 0):
        raise CliError("invalid_arguments", "--limit must be between 0 and 500 and --offset must not be negative")
    if args.command not in {"random", "generate", "search", "event-map"}:
        return
    if not args.ratings or set(args.ratings) - set("gsqe"):
        raise CliError("invalid_arguments", "--ratings must contain only g, s, q, e")
    if args.command in {"search", "event-map"}:
        return
    most = 50 if args.command == "generate" else 100
    if not 1 <= args.count <= most:
        raise CliError("invalid_arguments", f"--count must be between 1 and {most}")
    if (args.include or args.pins or args.persons) and (args.query or args.parquet):
        raise CliError("invalid_arguments",
                       "--include/--pins/--persons use the event map; --query/--parquet use the tag archive. Choose one")
    if args.include and args.pins:
        raise CliError("invalid_arguments", "Write exact tags as *name in --include instead of using --pins with it")
    if args.cfg is not None and (not math.isfinite(args.cfg) or args.cfg < 0):
        raise CliError("invalid_arguments", "--cfg must be a finite non-negative number")
    for key in ("width", "height", "steps"):
        value = getattr(args, key)
        if value is not None and value <= 0:
            raise CliError("invalid_arguments", f"--{key} must be positive")
    if args.command == "generate":
        if args.prompt is not None and not args.prompt.strip():
            raise CliError("invalid_arguments", "--prompt must not be empty")
        if args.prompt is not None and (args.parquet or args.query or args.exclude or args.include or args.pins or args.persons):
            raise CliError("invalid_arguments", "Parquet/search options require --random")
        if args.workflow != "current" and args.mode != "COMFYUI":
            raise CliError("invalid_arguments", "--workflow is for --mode COMFYUI")
        target = Path(args.output).expanduser().resolve()
        if target.suffix.lower() != ".png":
            raise CliError("invalid_arguments", "--output must be a .png path")
        if any(path.exists() for path in output_paths(args)):
            raise CliError("output_exists", "Output already exists; choose a new path")


@contextmanager
def isolated_session(args, secrets: list[str]):
    from core import agent_profile
    from core.runtime_paths import RuntimePaths
    from core.secure_token_manager import SecureTokenManager
    from core.headless_token_store import InMemoryTokenManager

    source, selected_by = agent_profile.resolve(args)
    if args.user_data and source.user_root.exists() and not source.user_root.is_dir():
        raise CliError("missing_data", "--user-data must be a directory")
    credential_path = (Path(args.credentials_file).expanduser().resolve() if args.credentials_file
                       else source.config_dir / "secure_tokens.json")
    if args.credentials_file and not credential_path.is_file():
        raise CliError("missing_credentials", "--credentials-file does not exist")
    # No blank token file is created by a read-only auth check.
    token_store = SecureTokenManager(credential_path) if credential_path.is_file() else InMemoryTokenManager()
    values = {key: token_store.get_token(key) for key in ("nai_token", "webui_url", "comfyui_url")}
    if args.credential_env:
        value = os.environ.get(args.credential_env, "")
        if not value:
            raise CliError("missing_credentials", "Credential environment variable is empty or missing")
        values[{"NAI": "nai_token", "WEBUI": "webui_url", "COMFYUI": "comfyui_url"}[args.mode]] = value
    secrets.extend(value for value in values.values() if value)

    @dataclass(frozen=True)
    class SessionPaths(RuntimePaths):
        def writable_dir(self, name):
            # Large shared dictionaries, wildcards and rebuildable caches stay in
            # their normal locations. All settings/results use the private root.
            if name in {"data", "wildcards", "cache", "ui_assets"}:
                return source.writable_dir(name)
            return super().writable_dir(name)

    with tempfile.TemporaryDirectory(prefix="naia-cli-") as temporary:
        root = Path(temporary)
        paths = SessionPaths(source.project_root, source.resource_root, root, source.portable)
        # Mirror preset JSON only, not thumbnails, images or web-session state.
        roots = [source.project_root / "save", source.save_dir]
        # Another program folder's presets do not belong to a profile that was chosen by path.
        if selected_by != "default" or os.environ.get("NAIA_DISABLE_LEGACY_SAVE_FALLBACK") == "1" or os.environ.get("NAIA_ELECTRON") == "1":
            roots = [source.save_dir]
        for save_root in roots:
            files = list((save_root / "presets").rglob("*.json")) if (save_root / "presets").is_dir() else []
            files += list(save_root.glob("PromptEngineeringModule_*.json"))
            files += [save_root / name for name in ("nai_models.json", "comfyui_workflow_slots.json")
                      if (save_root / name).is_file()]
            for file in files:
                dest = paths.save_dir / file.relative_to(save_root)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, dest)
        agent_profile.mirror_settings(source, paths, args.mode)
        env_keys = {"NAIA_USER_DATA_DIR": str(root), "NAIA_DISABLE_LEGACY_SAVE_FALLBACK": "1"}
        before = {key: os.environ.get(key) for key in env_keys}
        os.environ.update(env_keys)
        context = None
        try:
            from core.web_session_context import WebSessionContext
            context = WebSessionContext(runtime_paths=paths, token_manager=InMemoryTokenManager(values))
            context.agent_source_paths = source
            # Read installed previews from persistent storage; panel preferences
            # remain private even though images live alongside them in Web mode.
            from core.artist_thumbnail_service import ArtistThumbnailService
            context.artist_thumbnail_service = ArtistThumbnailService(
                source.project_root, mode_getter=context.get_api_mode,
                mode_data_root=source.ui_assets_dir / "artist_thumb",
                state_root=root / "artist_thumb", wildcards_root=root / "artist-wildcards")
            context.set_api_mode(args.mode)
            # Explicit standalone invocation always uses the external COMFYUI URL.
            if args.mode == "COMFYUI":
                context.remote_params["comfyui_engine"] = "external"
            yield context, source
        finally:
            if getattr(context, "event_map_service", None) is not None:
                context.event_map_service.close()   # the index is a mapped file; do not hold it past this call
            for key, value in before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def select_preset(context, name):
    from core.prompt_engineering_settings import get_prompt_engineering_store
    store = get_prompt_engineering_store(context)
    selected = name or store.state().get("current_preset", "default")
    if selected not in store.preset_options():
        raise CliError("preset_not_found", f"Unknown preset: {selected}")
    response = context._prompt_engineering_service().set_param("preset", selected)
    messages = response if isinstance(response, list) else [response]
    for message in messages:
        if isinstance(message, dict) and message.get("level") == "error":
            raise CliError("preset_failed", str(message.get("message") or "Preset selection failed"))
    return selected


def overrides(args):
    values = {key: getattr(args, key) for key in ("model", "width", "height", "steps", "seed")
              if getattr(args, key) is not None}
    if args.cfg is not None:
        values["cfg_scale"] = args.cfg
    if args.negative is not None:
        values["negative_prompt"] = args.negative
    return values


def draw_rows(context, source, args):
    """Pick --count source posts from the event map (--include/--pins/--persons) or the tag archive."""
    from core import agent_explore
    if args.include:
        rows, info = agent_explore.draw_narrowed_rows(context, source, args, args.count)
        return rows, {"dataset": info, "matched_rows": info["observed_posts"]}
    if args.pins or args.persons:
        rows, info = agent_explore.draw_event_rows(context, source, args, args.count)
        return rows, {"dataset": info, "matched_rows": info["observed_posts"]}
    matches, dataset, _ = agent_explore.match_archive(source, args)
    if not matches.total:
        raise CliError("no_matches", "No parquet rows match the query and ratings",
                       agent_explore.explain_empty(source, args, dataset))
    rows = [matches.row(position) for position in matches.pick(random.Random(random.getrandbits(64)), args.count)]
    return rows, {"dataset": dataset, "matched_rows": matches.total}


def compose_row(context, args, params, row):
    """Run one source post through the app's prompt pipeline (preset, filters, wildcards)."""
    from app.backend.server.search_runtime import normalize_custom_parquet_frame
    from core.headless_random_prompt_service import HeadlessRandomPromptService
    from core.search_result_model import SearchResultModel
    service = HeadlessRandomPromptService(context)
    options = {**params, "auto_generate": False, "prompt_fixed": False, "wildcard_standalone": False}
    if isinstance(row, dict):
        result = service.generate_from_source_row(row, active_ratings=set(args.ratings), overrides=options, source="event_map")
    else:
        frame = normalize_custom_parquet_frame(row)
        context.search_results = SearchResultModel(frame)
        context.search_results_snapshot = frame.copy()
        result = service.generate(active_ratings=set(args.ratings), overrides=options)
    if not result.success:
        raise CliError("composition_failed", result.error)
    picked = context.current_source_row
    row_id = picked.get("id") if picked is not None and not isinstance(row, dict) else None
    return {"prompt": result.prompt, "negative_prompt": context.negative_prompt_text, "prompt_run_id": result.prompt_run_id,
            "source_id": str(row_id) if row_id is not None else None}


def preset_summary(store, name, current):
    from core.prompt_engineering_settings import is_randomized_preset_name
    data = store.read_preset_data(name, store.mode()) or {}
    main = data.get("main_settings") or {}
    module = data.get("module_settings") or {}
    randomized = is_randomized_preset_name(name)
    model = main.get("model") or None
    size = (f"{main['width']} x {main['height']}" if main.get("width") and main.get("height")
            else main.get("resolution") or None)
    prefix = None if randomized else bool(str(module.get("pre_prompt") or "").strip())
    postfix = None if randomized else bool(str(module.get("post_prompt") or "").strip())
    def label(value):
        return "dynamic" if value is None else "yes" if value else "no"
    return {"name": name, "is_current": name == current, "model": model, "size": size,
            "has_prefix": prefix, "has_postfix": postfix,
            "summary": f"{'*' if name == current else '-'} {name}: model={model or 'inherited'}, size={size or 'inherited'}, prefix={label(prefix)}, postfix={label(postfix)}"}


def set_prompt_text(row):
    """Prompt text for one preset set: its tags, then the tags that go with it (add), without repeats.

    Same rule as the web /의상 · /자세 · /표정 · /배경 popup (setPromptText in app/web/remote/js/features/presetMiniPopup.mjs).
    """
    out = []
    for raw in [*(row.get("tags") or ()), *(row.get("add") or ())]:
        tag = str(raw or "").strip()
        if tag and tag not in out:
            out.append(tag)
    return ", ".join(out)


def preset_sets(context, args):
    """Read-only view of the preset bench catalog (same data as GET /api/presets/catalog|sets|search)."""
    from core.preset_bench_service import APART_GROUPS, SEARCH_LIMIT, PresetBenchService, apart_pool

    separate = {pool for pool, _ in APART_GROUPS}
    # An absent thumbnail path: this command never opens, indexes or marks the installed image pack.
    service = PresetBenchService(None, thumbs_path=Path(context.runtime_paths.user_root) / "preset-thumbs-not-used.json")
    cache = {}

    def names():
        # Korean tag dictionary (the one `tags` searches). Missing dictionary = English only, not an error.
        if "names" not in cache:
            try:
                from app.backend.server.autocomplete_commands import _ensure_kr_raw
                raw = _ensure_kr_raw(context)
            except Exception:
                raw = None
            cache["names"] = raw if isinstance(raw, dict) else {}
        return cache["names"]

    def summary(row):
        return {"id": row["id"], "kind": row["kind"], "seed": row["seed"], "pool": row["pool"],
                "separate_pool": apart_pool(row), "adult": bool(row["adult"]),
                "tags": list(row["tags"]), "add": list(row["add"]), "text": set_prompt_text(row)}

    def total(seeds):
        return sum(seed["sets"] for seed in seeds)

    def groups(translate=False, separate_too=False):
        found = service.catalog(args.kind, args.pool, names() if translate else None)["groups"]
        if args.category:
            found = [group for group in found if group["slot"] == args.category]
        elif not separate_too:
            found = [group for group in found if not group.get("pool")]
        rows = [(group, sub, seed) for group in found for sub in group["subs"]
                if not args.subcategory or sub["name"] == args.subcategory for seed in sub["seeds"]]
        if not rows and (args.category or args.subcategory):
            raise CliError("preset_category_not_found",
                           f"No such category/subcategory; run preset-sets categories --kind {args.kind}")
        return rows

    try:
        if args.action == "kinds":
            kinds = []
            for kind, (label, about) in PRESET_SET_KINDS.items():
                found = service.catalog(kind, "")["groups"]
                kinds.append({"kind": kind, "label": label, "about": about, "categories": len(found),
                              "seeds": sum(len(group["seeds"]) for group in found),
                              "sets": sum(total(group["seeds"]) for group in found)})
            return {"kinds": kinds, "read_only": True,
                    "next": "preset-sets categories --kind <kind>; then seeds, sets. A set's text goes into a prompt as is."}
        if args.action == "categories":
            found = service.catalog(args.kind, args.pool)["groups"]
            return {"kind": args.kind, "pool": args.pool, "categories": [
                {"category": group["slot"], "pool": group.get("pool", ""), "separate": bool(group.get("pool")),
                 "seeds": len(group["seeds"]), "sets": total(group["seeds"]),
                 "subcategories": [{"name": sub["name"], "seeds": len(sub["seeds"]), "sets": total(sub["seeds"])}
                                   for sub in group["subs"]]} for group in found],
                "note": "separate = listed apart from the normal pools; pass its pool with --pool when asking for sets."}
        if args.action == "seeds":
            rows = groups(translate=True, separate_too=args.include_separate)
            page = rows[args.offset:args.offset + args.limit]
            return {"kind": args.kind, "total": len(rows), "offset": args.offset, "limit": args.limit,
                    "next_offset": args.offset + args.limit if args.offset + args.limit < len(rows) else None,
                    "seeds": [{"seed": seed["seed"], "ko": seed["ko"], "sets": seed["sets"], "posts": seed["posts"],
                               "category": group["slot"], "subcategory": sub["name"],
                               "pool": group.get("pool") or args.pool} for group, sub, seed in page]}
        if args.action == "sets":
            rows = service.sets(args.kind, args.pool, args.seed)["sets"]
            if not rows:
                raise CliError("preset_seed_not_found", "No sets for that kind/pool/seed; take seed and pool from seeds or search")
            return {"kind": args.kind, "pool": args.pool, "seed": args.seed, "sets": [summary(row) for row in rows]}
        if args.action == "search":
            # --category / --subcategory 를 주면 그 분류의 시드만(따로 뺀 분류면 그 풀이 곧 허락이다 · Codex 리뷰 11-20).
            allowed = None
            if args.category or args.subcategory:
                if not args.kind:
                    raise CliError("invalid_arguments", "search --category needs --kind")
                picked = [group for group in service.catalog(args.kind, "")["groups"]
                          if not args.category or group["slot"] == args.category]
                allowed = {(group.get("pool") or "", seed["seed"]) for group in picked for sub in group["subs"]
                           if not args.subcategory or sub["name"] == args.subcategory for seed in sub["seeds"]}
                if not allowed:
                    raise CliError("preset_category_not_found",
                                   f"No such category/subcategory; run preset-sets categories --kind {args.kind}")
            hits = service.search(args.query, args.kind, names())
            found = {}
            for hit in hits:
                pool = hit["pool"] if hit["pool"] in separate else ""
                if allowed is not None:
                    if (pool, hit["seed"]) not in allowed:
                        continue
                    pool_ok = True
                else:
                    pool_ok = False
                if args.pool in separate and pool != args.pool:
                    continue  # 별도 풀을 직접 말했으면 그 풀만
                if pool and not args.include_separate and pool != args.pool and not pool_ok:
                    continue
                item = found.setdefault((hit["kind"], pool, hit["seed"]), {
                    "kind": hit["kind"], "pool": pool, "seed": hit["seed"], "ko": hit["ko"],
                    "matched": [], "matched_sets": 0, "set_ids": []})
                item["matched_sets"] += 1
                if hit["matched"] not in item["matched"]:
                    item["matched"].append(hit["matched"])
                if len(item["set_ids"]) < 5:
                    item["set_ids"].append(hit["set_id"])
            rows = list(found.values())
            return {"query": args.query, "kind": args.kind, "total": len(rows), "offset": args.offset, "limit": args.limit,
                    "seeds": rows[args.offset:args.offset + args.limit],
                    # The service ranks, then keeps the best SEARCH_LIMIT sets: counts are lower bounds when truncated.
                    "truncated": len(hits) >= SEARCH_LIMIT,
                    "note": "Best match first. set_ids = first matching sets; use text --id, or sets --kind --seed --pool for all. "
                            "truncated = more sets matched than were ranked; narrow the query or pass --kind."}
        if args.action == "text":
            return summary(service.set_info(args.id))
        # random: every candidate set has the same chance.
        picker = random.Random(args.random_seed)
        if args.seed:
            rows = service.sets(args.kind, args.pool, args.seed)["sets"]
            if not rows:
                raise CliError("preset_seed_not_found", "No sets for that kind/pool/seed; take seed and pool from seeds or search")
            count = len(rows)
        else:
            candidates = groups(separate_too=args.include_separate)
            count = sum(seed["sets"] for _, _, seed in candidates)
            if not count:
                raise CliError("preset_seed_not_found", "No sets to choose from")
            group, _, seed = picker.choices(candidates, weights=[seed["sets"] for _, _, seed in candidates])[0]
            rows = service.sets(args.kind, group.get("pool") or args.pool, seed["seed"])["sets"]
        return {**summary(picker.choice(rows)), "candidates": count}
    except CliError:
        raise
    except KeyError as exc:
        raise CliError("preset_set_not_found", "Unknown preset set id; take ids from sets or search") from exc
    except ValueError as exc:
        raise CliError("invalid_arguments", str(exc)) from exc


def generation_cost(context, params, mode):
    if mode != "NAI":
        return {"applicable": False, "reason": "Anlas applies only to NAI"}
    from core.nai_anlas_cost import estimate_anlas_cost
    from core.nai_free_usage import is_free_generation
    return {"applicable": True, "unit": "Anlas", "estimated": True,
            "anlas": estimate_anlas_cost(context, params),
            "anlas_if_paid": estimate_anlas_cost(context, params, ignore_free=True),
            "meets_free_conditions": is_free_generation(context, params),
            "account_access_verified": False, "quota_verified": False,
            "note": "Local estimate only. Zero requires eligible Opus access and available free usage; otherwise anlas_if_paid applies. Actual provider billing may differ."}


def app_or_preset_settings(context, source, args, store):
    """Settle the settings of one request, in the app's order.

    --preset given: that preset over the app's settings, as when it is picked in the app.
    Otherwise: what the app shows now (the user may have changed values after picking the preset).
    """
    from core.agent_profile import app_settings
    selected = select_preset(context, args.preset)
    saved = (store.read_preset_data(selected, store.mode()) or {}).get("main_settings") or {}
    app = app_settings(source, args.mode)
    if args.preset or not app["parameters"]:
        return selected, saved, {"from": "preset"}
    context.remote_params.update(app["parameters"])
    if app["negative_prompt"] is not None:
        context.negative_prompt_text = app["negative_prompt"]
    if args.mode == "WEBUI":
        from core.headless_remote_ui_state_service import _restore_webui_hiresfix_assist_state
        _restore_webui_hiresfix_assist_state(context, {"WEBUI": app["parameters"]})
    record = {"from": "app"}
    changed = {key: {"app": app["parameters"][key], "preset": saved[key]}
               for key in ("model", "width", "height", "steps", "cfg_scale", "sampler", "scheduler")
               if key in saved and key in app["parameters"] and saved[key] != app["parameters"][key]}
    if changed:
        record["differs_from_preset"] = changed
    return selected, saved, record


def workflow_command(context, source, args, store):
    from core import agent_workflow as workflow
    if args.mode != "COMFYUI":
        raise CliError("invalid_arguments", "workflow commands are for --mode COMFYUI")
    url = context.secure_token_manager.get_token("comfyui_url") or ""
    if args.action == "models":
        names = workflow.server_models(url)
        if names is None:
            raise CliError("provider_unavailable", "The ComfyUI server did not answer; start it or check its address")
        wanted = args.target.lower()
        names = [name for name in names if wanted in name.lower()]
        return {"total": len(names), "models": names, "use": "Pass the exact file name to --model or `workflow set-model`"}
    name = store.state()["current_preset"]
    preset = (name, store.read_preset_data(name, store.mode()) or {})
    if args.action == "status":
        return workflow.status(context, preset)
    if not args.target:
        raise CliError("invalid_arguments", f"workflow {args.action} needs a value")
    before = workflow.pipeline(context.remote_params)
    model, new_preset, extra = None, None, {}
    if args.action == "set-model":
        model = args.target
        names = workflow.server_models(url)
        if names is None:
            extra["warning"] = "The ComfyUI server did not answer, so the file name was not checked"
        elif model not in names and not args.force:
            import difflib
            raise CliError("model_not_found", "The ComfyUI server does not have this model file (--force skips this check)",
                           {"model": model, "similar": difflib.get_close_matches(model, names, 8, 0.4)})
        writable = not args.keep_preset and (source.save_dir / "presets" / "COMFYUI" / f"{name}.json").is_file()
        changes, data = workflow.set_model(context, model, preset if writable else None)
        new_preset = (name, data) if data is not None else None
        extra["changes"] = changes
    else:
        if args.action == "use" and args.target not in ("custom", "bypass", "default"):
            raise CliError("invalid_arguments", "workflow use takes custom, bypass or default; use `workflow load <file>` for a file")
        workflow.select(context, args.target if args.action == "use" else str(Path(args.target).expanduser().resolve()))
    result = {"before": before, "after": workflow.pipeline(context.remote_params), **extra, "applied": bool(args.apply)}
    if args.apply:
        result.update(workflow.commit(context, source, model=model, preset=new_preset))
    else:
        result["note"] = "Nothing was written. Add --apply to save this in the user's profile (a backup is made)."
    return result


def pick_seed(context, args, index):
    """A concrete image seed, so the result can be made again. A seed fixed in the app is respected."""
    base = args.seed
    if base is None or base < 0:
        fixed = context.remote_params.get("seed")
        if not (context._coerce_bool(context.remote_params.get("seed_fixed")) and str(fixed).isdigit()):
            return random.SystemRandom().randrange(2**32)
        base = int(fixed)
    return base + index


def is_nai_model(context, name):
    from core.nai_model_contract import normalize_nai_model_key
    try:
        return bool(name) and context._nai_model_registry().has_key(normalize_nai_model_key(name))
    except Exception:
        return False


def output_paths(args):
    target = Path(args.output).expanduser().resolve()
    if args.count == 1:
        return [target]
    return [target.with_name(f"{target.stem}-{number:03d}{target.suffix}") for number in range(1, args.count + 1)]


def provider_errors(service):
    """What the ComfyUI server said about a graph it refused (node, input, reason)."""
    comfy = getattr(getattr(service.context, "api_service", None), "comfyui_service", None)
    return list(getattr(comfy, "queue_errors", None) or [])


def save_image(service, request, target, record, secrets):
    """Execute one request and save its PNG with the text record. Returns (stored result, byte count)."""
    from core.agent_image import KEY, stamp
    from core.result_image_payload_service import history_item_png_payload, image_media_type_for_bytes
    target.parent.mkdir(parents=True, exist_ok=True)
    # Reserve before any paid call, and never truncate an existing image.
    output = target.open("xb")
    reservation = os.fstat(output.fileno())
    try:
        with output:
            stored = service.execute_request(request)
            png, _ = history_item_png_payload(stored.item)
            executed = stored.item.generation_params
            for key, name in (("prompt", "input"), ("negative_prompt", "negative_prompt")):
                record[key] = executed.get(name, record[key])
            try:
                png = stamp(png, redact(record, secrets))
                metadata = {"embedded": True, "text_key": KEY}
            except (ValueError, TypeError) as exc:   # the image is worth more than its label
                metadata = {"embedded": False, "reason": str(exc)}
            raw = getattr(stored.item, "raw_bytes", None)
            if raw:
                metadata["provider_format"] = image_media_type_for_bytes(raw)
            output.write(png)
    except BaseException:
        # Only remove the empty reservation created by this invocation. A partial
        # image is retained for recovery if disk writing failed after generation.
        try:
            current = target.stat()
            if (current.st_size == 0 and current.st_ino == reservation.st_ino
                    and current.st_dev == reservation.st_dev):
                target.unlink()
        except OSError:
            pass
        raise
    return stored, len(png), metadata


def execute(context, source, args, secrets=()):
    if args.command == "preset-sets":
        return preset_sets(context, args)
    from core import agent_explore, agent_workflow
    from core.prompt_engineering_settings import get_prompt_engineering_store
    if args.command == "search":
        return agent_explore.search(source, args)
    if args.command == "event-map":
        return agent_explore.event_map(context, source, args)
    if args.command == "wildcards":
        return agent_explore.wildcards(context, args)
    store = get_prompt_engineering_store(context)
    if args.command == "workflow":
        return workflow_command(context, source, args, store)
    if args.command == "auth":
        return {"providers": {mode: {"configured": bool(context.secure_token_manager.get_token(key))}
                              for mode, key in (("NAI", "nai_token"), ("WEBUI", "webui_url"), ("COMFYUI", "comfyui_url"))},
                "user_data": str(source.user_root)}
    if args.command == "presets":
        current = store.state()["current_preset"]
        if args.name:
            selected = select_preset(context, args.name)
            return {"mode": args.mode, "preset": selected, "current_preset": current,
                    **preset_summary(store, selected, current), "data": store.read_preset_data(selected, store.mode())}
        names = store.preset_options()
        return {"mode": args.mode, "current_preset": current, "presets": names,
                "items": [preset_summary(store, name, current) for name in names],
                "selection_help": "Omit --preset to use the user's current preset; only override settings you have a reason to change."}
    if args.command == "tags":
        from app.backend.server.autocomplete_commands import search_kr_tags
        from core import agent_tags
        agent_tags.prepare(context, source)
        words = agent_tags.words(args.query)
        found = [search_kr_tags(context, word, limit=args.limit) for word in (words if len(words) > 1 else [args.query])]
        if not getattr(context, "kr_tags_raw", None):
            from core.agent_setup import SetupRequired, asset_catalog
            raise SetupRequired("asset_setup_required", "Bundled tag dictionaries are unavailable. Inspect the catalog and restore missing bundle files; preview packs do not replace dictionaries.",
                                {"requires_user_input": True, "catalog": asset_catalog(source),
                                 "request": {"command": "tags", "query": args.query}, "submitted": False})
        if len(words) > 1:
            return {"queries": [{"query": word, "tags": rows} for word, rows in zip(words, found)]}
        return {"query": args.query, "tags": found[0]}
    if args.random_seed is not None:
        import numpy as np
        random.seed(args.random_seed)
        np.random.seed(args.random_seed % (2**32))
    selected, saved, settings = app_or_preset_settings(context, source, args, store)
    if args.command == "generate" and args.mode == "NAI":
        from core.agent_setup import SetupRequired, model_catalog, resolve_model
        # A generated default preset is not a user's model choice. The app's own
        # settings, existing saved presets and explicit --preset/--model remain authoritative.
        persisted = any((base / "presets" / args.mode / (selected + ".json")).is_file()
                        for base in (source.save_dir,))
        from core.agent_profile import app_settings
        chosen = (args.model or (saved.get("model") if args.preset else None)
                  or app_settings(source, args.mode)["parameters"].get("model")
                  or (saved.get("model") if persisted else None))
        if not chosen:
            raise SetupRequired("model_selection_required", "Choose a model before generating in a fresh environment.",
                                {"requires_user_input": True, "catalog": model_catalog(source)})
        args.model = resolve_model(source, chosen)
    params = overrides(args)
    warnings = []
    pipeline = None
    if args.command == "generate" and args.mode == "COMFYUI":
        agent_workflow.select(context, args.workflow if args.workflow in agent_workflow.CHOICES
                              else str(Path(args.workflow).expanduser().resolve()))
        patched = agent_workflow.patch_request(context.remote_params, params)
        pipeline = agent_workflow.pipeline({**context.remote_params, **params, **patched})
        if pipeline["model_from"] == "parameters" and (not pipeline["model"] or is_nai_model(context, pipeline["model"])):
            message = ((f"{pipeline['model']} is a NovelAI model, not a ComfyUI model file. " if pipeline["model"] else "")
                       + "No ComfyUI model is set in this profile; pass --model <file> (list: workflow models)")
            if not args.dry_run:
                raise CliError("model_mode_mismatch", message)
            warnings.append(message)
        params.update(patched)
    composed = args.command == "random" or args.random
    rows, info = draw_rows(context, source, args) if composed else ([None] * args.count, {})
    base = {"mode": args.mode, "preset": selected, "settings": settings}
    items = []
    service = None
    if args.command == "generate":
        from core.headless_generation_service import HeadlessGenerationService
        service = HeadlessGenerationService(context)
        if not args.dry_run and not context.headless_generation_execute_enabled:
            raise CliError("generation_disabled", "Generation execution is disabled by the environment")
    for index, row in enumerate(rows):
        try:
            result = compose_row(context, args, params, row) if composed else {
                "prompt": args.prompt, "negative_prompt": (
                    args.negative if args.negative is not None else context.negative_prompt_text)}
            if service is not None:
                result.update(generate_one(context, service, args, {**result, **base}, params, pipeline, index, info, secrets))
        except Exception as exc:
            failure = {"provider_errors": provider_errors(service)} if service is not None and provider_errors(service) else {}
            if not items:
                if failure:
                    raise CliError("provider_rejected_workflow", str(exc), failure) from exc
                raise
            raise CliError("batch_incomplete", f"Item {index + 1} of {len(rows)} failed; the earlier ones are done: {exc}",
                           {**base, **info, "items": items, "failed_item": index + 1, "error": str(exc),
                            "error_code": getattr(exc, "code", type(exc).__name__), **failure}) from exc
        items.append(result)
    if warnings:
        base["warnings"] = warnings
    if args.command == "generate":
        base.update(executed=not args.dry_run, **({"workflow": pipeline} if pipeline else {}))
        if args.dry_run:
            base["cost"] = batch_cost([item.pop("cost") for item in items])
    if args.count == 1:
        return {**items[0], **info, **base}
    return {**info, **base, "count": len(items), "items": items}


def batch_cost(costs):
    if len(costs) == 1 or not costs[0]["applicable"]:
        return costs[0]
    return {**costs[0], "images": len(costs), "anlas_each": [cost["anlas"] for cost in costs],
            "anlas": sum(cost["anlas"] for cost in costs), "anlas_if_paid": sum(cost["anlas_if_paid"] for cost in costs)}


def generate_one(context, service, args, result, params, pipeline, index, info, secrets):
    seed = pick_seed(context, args, index)
    dispatch = service.enqueue_remote_request({"prompt": result["prompt"],
        "negative_prompt": result["negative_prompt"], "prompt_run_id": result.get("prompt_run_id", ""),
        "overrides": {**params, "seed": seed, **({"_comfyui_bypass_seed": seed} if pipeline else {})}}, enqueue=False)
    if not dispatch.ok:
        raise CliError("generation_blocked", dispatch.blocked_reason)

    def effective(values):
        # A Bypass or locked graph fixes these itself; report what is really used.
        if pipeline:
            values = {**values, **pipeline.get("fixed_by_workflow", {}), "model": pipeline["model"]}
        return values

    request = dispatch.request
    out = {"request_id": dispatch.request_id, "parameters": effective(dispatch.websocket_payload()["params"]),
           "negative_prompt": request.params.get("negative_prompt", "")}
    if args.dry_run:
        return {**out, "cost": generation_cost(context, request.params, args.mode)}
    target = output_paths(args)[index]
    record = {"schema": 1, "mode": args.mode, "preset": result["preset"], "prompt": request.params.get("input", ""),
              "negative_prompt": out["negative_prompt"], "request_id": dispatch.request_id,
              **{key: out["parameters"].get(key) for key in ("model", "seed", "width", "height", "steps", "cfg_scale", "sampler", "scheduler")}}
    if pipeline:
        record["workflow"] = pipeline["workflow"]
    for key, value in (("source_id", result.get("source_id")), ("event_map_pins", (info.get("dataset") or {}).get("pins")),
                       ("event_map_include", (info.get("dataset") or {}).get("include")),
                       ("event_map_exclude", (info.get("dataset") or {}).get("exclude")),
                       ("random_seed", args.random_seed)):
        if value is not None:
            record[key] = value
    stored, size, metadata = save_image(service, request, target, record, secrets)
    executed = stored.item.generation_params
    out["parameters"] = effective({key: executed.get(key, value) for key, value in out["parameters"].items()})
    return {**out, "prompt": executed.get("input", result["prompt"]),
            "negative_prompt": executed.get("negative_prompt", out["negative_prompt"]), "output": str(target), "bytes": size,
            "width": stored.item.image.width, "height": stored.item.image.height, "metadata": metadata}


def redact(value, secrets):
    if isinstance(value, dict):
        return {key: redact(item, secrets) for key, item in value.items()
                if str(key).lower() not in {"credential", "token", "nai_token", "authorization", "_key"}}
    if isinstance(value, (list, tuple)):
        return [redact(item, secrets) for item in value]
    if isinstance(value, str):
        from core.agent_protocol import mask_url_credentials
        for secret in sorted((s for s in secrets if isinstance(s, str) and len(s) >= 4), key=len, reverse=True):
            value = value.replace(secret, "[REDACTED]")
        value = mask_url_credentials(value)
    return value


class Diagnostics(io.TextIOBase):
    """Service prints: kept out of the JSON protocol, but the last lines go with an error (and to --log)."""

    def __init__(self):
        self.lines = deque(maxlen=400)

    def writable(self):
        return True

    def write(self, text):
        self.lines.extend(line.rstrip() for line in str(text).splitlines() if line.strip())
        return len(text)

    def tail(self, secrets, count=15):
        # Remove secrets before shortening: half a token would no longer be recognised.
        return [line[:600] for line in redact(list(self.lines)[-count:], secrets)]


def write_log(path, lines):
    try:
        with open(Path(path).expanduser(), "a", encoding="utf-8") as file:
            file.write("".join(line + "\n" for line in lines))
    except OSError:
        pass   # a missing log must not turn a finished generation into an error


def uses_profile(args):
    if args.command in {"capabilities", "call", "batch"}:
        return bool(getattr(args, "standalone", False))
    return args.command not in {"inspect", "profile"}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    secrets: list[str] = []
    args = profile = None
    diagnostics = Diagnostics()
    from core.agent_client import AgentCallError
    try:
        args = parse_args(argv)
        validate(args)
        # Legacy services print diagnostics, including provider errors. Keep them
        # out of both the JSON protocol and stderr; only return sanitized errors.
        with redirect_stdout(diagnostics), redirect_stderr(diagnostics):
            from core import agent_profile
            if uses_profile(args):
                profile = agent_profile.describe(args)
                app_mode = profile.get("app_mode")
                if not args.mode_given and app_mode not in (None, args.mode) and args.command in {"presets", "random", "generate"}:
                    profile["mode_note"] = f"The app is in {app_mode} mode; this call used {args.mode}. Pass --mode {app_mode} for the app's own settings"
                if args.command == "generate" and not args.dry_run and profile.get("other_profiles"):
                    raise CliError("profile_selection_required", profile["warning"] + " Nothing was generated.",
                                   {"requires_user_input": True, **profile})
            if args.command == "profile":
                if args.action == "use" and not args.path:
                    raise CliError("invalid_arguments", "profile use needs a folder")
                result = (agent_profile.status(args) if args.action == "status"
                          else agent_profile.save_choice(args.path if args.action == "use" else None))
            elif args.command == "inspect":
                from core.agent_image import inspect
                if not Path(args.image).expanduser().is_file():
                    raise CliError("missing_data", "Image file does not exist")
                result = inspect(args.image)
            elif args.command in {"models", "assets"}:
                from core.agent_setup import source_paths, model_catalog, asset_catalog, install_asset
                source = source_paths(args)
                if args.command == "models":
                    result = model_catalog(source, args.mode)
                elif args.action == "list":
                    result = asset_catalog(source)
                else:
                    result = install_asset(source, args.item, args.approve_download)
            elif args.command in {"capabilities", "call", "batch"}:
                from core.agent_client import run_discovery_command
                result = run_discovery_command(args, Path(__file__).resolve().parents[1], secrets)
            else:
                with isolated_session(args, secrets) as (context, source):
                    result = execute(context, source, args, secrets)
        payload, code = {"ok": True, "schema_version": 1, "result": result}, 0
    except AgentCallError as exc:
        payload, code = {"ok": False, "schema_version": 1, "error": {
            "code": exc.code, "message": str(exc), "details": exc.details}}, 2
    except KeyboardInterrupt:
        payload, code = {"ok": False, "schema_version": 1, "error": {"code": "interrupted", "message": "Interrupted; inspect the operation state before retrying. Work may already have started."}}, 130
    except Exception as exc:
        # Every error class of the agent modules carries a stable code; anything else is a service failure.
        known = isinstance(exc, ValueError) and type(exc).__module__.startswith("core.agent_") and hasattr(exc, "code")
        error = {"code": exc.code if known else "execution_failed", "message": str(exc)}
        if known and getattr(exc, "details", None):
            error["details"] = exc.details
        if not known:
            error["type"] = type(exc).__name__
        if not known or exc.code in PROVIDER_FAILURES:
            error["log_tail"] = diagnostics.tail(secrets)
        payload, code = {"ok": False, "schema_version": 1, "error": error}, 2 if known and exc.code not in PROVIDER_FAILURES else 1
    if profile:
        payload["profile"] = profile
    if args is not None and args.log:
        write_log(args.log, redact(list(diagnostics.lines), secrets))
    try:
        serialized = json.dumps(redact(payload, secrets), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        serialized = json.dumps({"ok": False, "schema_version": 1, "error": {
            "code": "serialization_failed", "message": "Service result is not valid JSON"}})
        code = 1
    print(serialized)
    return code
