"""ComfyUI workflow view and changes for the Agent CLI.

The app keeps the model in several places: the current parameters, the graph in use (a Bypass or locked graph fixes its
own loader), one remembered graph per workflow mode, and the preset. `status` shows all of them with what will really be
sent; `set-model` changes them together. Changes go to the user's files only with --apply, with a backup, and never while
the app has that profile open (the app would write its own copy back).
"""
from __future__ import annotations

import copy
from datetime import datetime
import json
from pathlib import Path
import shutil
from typing import Any

from core import comfyui_return_format
from core import comfyui_workflow_slots as slots
from core.anima_engine.integration import managed_selected
from core.safe_json_file import write_json_safely

CHOICES = ("current", "custom", "bypass", "default")
_MODEL_SUFFIXES = (".safetensors", ".ckpt", ".gguf", ".pt", ".pth", ".bin", ".onnx", ".sft")
_MODEL_INPUTS = ("unet_name", "ckpt_name", "model_name", "diffusion_model", "model_path", "gguf_name")
_NOT_MODEL_INPUTS = ("clip", "vae", "lora", "control", "upscale", "text_encoder", "embedding")
_SAVE_CLASSES = ("SaveImage", "SaveAnimatedWEBP")
# parameter -> sampler input, for graphs whose sampler NAIA does not fill in
_SAMPLER_INPUTS = {"steps": "steps", "cfg_scale": "cfg", "sampler": "sampler_name", "scheduler": "scheduler"}


class WorkflowError(ValueError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.details = code, details or {}


def _inputs(node: Any) -> dict[str, Any]:
    value = node.get("inputs") if isinstance(node, dict) else None
    return value if isinstance(value, dict) else {}


def _linked(value: Any) -> str | None:
    return str(value[0]) if isinstance(value, list) and len(value) == 2 else None


def model_loaders(graph: Any) -> list[dict[str, Any]]:
    """Loader nodes the samplers' `model` chains start from, with the file each one names."""
    if not isinstance(graph, dict):
        return []
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for start, node in graph.items():
        if _linked(_inputs(node).get("model")) is None:
            continue
        current, seen = str(start), set()
        while current in graph and current not in seen:
            seen.add(current)
            source = _linked(_inputs(graph[current]).get("model"))
            if source is None or source not in graph:
                break
            current = source
        files = {key: value for key, value in _inputs(graph.get(current)).items()
                 if isinstance(value, str) and value.lower().endswith(_MODEL_SUFFIXES)
                 and not any(word in key.lower() for word in _NOT_MODEL_INPUTS)}
        # An unknown loader may name other files too; without a known input name all are listed and none is changed.
        known = [key for key in _MODEL_INPUTS if key in files]
        for key in known[:1] or files:
            found.setdefault((current, key), {"node": current, "class": str(graph[current].get("class_type") or ""),
                                              "input": key, "model": files[key]})
    return list(found.values())


def _samplers(graph: Any) -> list[tuple[str, dict[str, Any]]]:
    if not isinstance(graph, dict):
        return []
    return [(str(key), node) for key, node in graph.items()
            if _linked(_inputs(node).get("model")) and "latent_image" in _inputs(node)]


def _kind(params: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """(default|custom|bypass, graph, node map) of the graph these parameters select."""
    graph = params.get("comfyui_workflow")
    if not params.get("comfyui_workflow_has_custom") or not isinstance(graph, dict) or not graph:
        return "default", {}, {}
    node_map = params.get("comfyui_workflow_node_map")
    node_map = node_map if isinstance(node_map, dict) else {}
    kinds = {str(node_map.get("workflow_type") or "").lower(), str(params.get("comfyui_workflow_type") or "").lower()}
    return ("bypass" if kinds & {"bypass", "free"} else "custom"), graph, node_map


def pipeline(params: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """What a request with these parameters will really use."""
    kind, graph, node_map = _kind(params)
    if kind == "default":
        family = str(params.get("workflow_type") or "").lower()
        mode = str(params.get("comfyui_sampling_mode") or params.get("sampling_mode") or "anima").lower()
        unet = family == "unet" or (family not in {"checkpoint"} and mode == "anima")
        webp = comfyui_return_format.configured(context) == comfyui_return_format.WEBP and not managed_selected(context)
        return {"workflow": "default", "graph": "built-in " + ("ANIMA (UNET)" if unet else "checkpoint"),
                "model": params.get("model"), "model_from": "parameters",
                "save_node": "SaveAnimatedWEBP" if webp else "SaveImage", "saves_as": "webp" if webp else "png"}
    fixed = kind == "bypass" or node_map.get("model_compat") == "locked_unknown"
    loaders = model_loaders(graph)
    save = str(node_map.get("save_image") or "")
    save_class = str((graph.get(save) or {}).get("class_type") or "") if save else ""
    if not save_class:
        save_class = next((str(node.get("class_type")) for node in graph.values()
                           if isinstance(node, dict) and node.get("class_type") in _SAVE_CLASSES), "")
    result = {"workflow": kind, "graph": f"{len(graph)} nodes", "save_node": save_class or None,
              "saves_as": "webp" if save_class == "SaveAnimatedWEBP" else "png",
              "model": (loaders[0]["model"] if loaders else None) if fixed else params.get("model"),
              "model_from": "workflow node" if fixed else "parameters"}
    if fixed:
        result["loaders"] = loaders
    if kind == "bypass":
        # The app writes into the naia_* nodes; a size node nothing reads has no effect.
        read = {str(value[0]) for node in graph.values() for value in _inputs(node).values() if _linked(value)}
        result["filled_by_naia"] = ["prompt", "negative_prompt", *(
            ["width", "height"] if {str(node_map.get(key)) for key in ("width_primitive", "height_primitive")} <= read else []), "seed"]
        samplers = _samplers(graph)
        result["fixed_by_workflow"] = {
            key: _inputs(samplers[0][1]).get(name) for key, name in _SAMPLER_INPUTS.items()
            if len(samplers) == 1 and not isinstance(_inputs(samplers[0][1]).get(name), (list, type(None)))}
    return result


def unused_preset_values(active: dict[str, Any], preset: dict[str, Any]) -> list[str]:
    """Settings of a chosen preset that this workflow replaces with other values of its own."""
    own = dict(active.get("fixed_by_workflow") or {})
    if active["model_from"] == "workflow node":
        own["model"] = active["model"]
    return [key for key in ("model", "steps", "cfg_scale", "sampler", "scheduler")
            if preset.get(key) not in (None, "") and own.get(key) is not None and own[key] != preset[key]]


def guide(active: dict[str, Any]) -> list[str]:
    """What an agent has to know before it changes a setting on this workflow. Empty for the built-in graphs."""
    if active["workflow"] == "default":
        return []
    once = "They are for that call only. To change it for good: `workflow set-model <file>` shows the plan; add --apply only if the user agrees."
    if active["workflow"] == "custom":
        fixed = active["model_from"] == "workflow node"
        return ["The user's own ComfyUI graph is in use. NAIA fills in the prompt, negative prompt, size, seed, steps, CFG, sampler and scheduler"
                + ("; the model stays as the graph has it, so a preset's model is not used." if fixed else " and the model.")
                + " Everything else in the graph (LoRAs, upscalers, extra nodes) stays as the user made it.",
                *(["Do not pass --model unless the user asks for another model. " + once] if fixed else [])]
    sized = "width" in active["filled_by_naia"]
    settable = [option for option, key in (("--steps", "steps"), ("--cfg", "cfg_scale")) if key in active["fixed_by_workflow"]]
    refused = [option for option in ("--steps", "--cfg") if option not in settable]
    if len(active["loaders"]) == 1:
        settable.insert(0, "--model")
    else:
        refused.insert(0, "--model")
    lines = [
        "The user's own ComfyUI graph is in use as it is (Bypass). NAIA fills in only the prompt, the negative prompt"
        + (", the size" if sized else "") + " and the seed. Model, LoRAs, steps, CFG, sampler and scheduler come from the graph: "
        "see `model` and `fixed_by_workflow`.",
        "So another preset changes the prompt parts (prefix, postfix, tag filters)" + (", the negative prompt and the size" if sized else " and the negative prompt")
        + ", not the model or the sampling. If the user wants a preset's own model and sampling, tell them this and offer "
        "`generate --workflow default`, which uses the built-in graph for that call."]
    if not sized:
        lines.append("The graph does not read NAIA's size, so --width and --height have no effect.")
    if settable:
        lines.append(f"{', '.join(settable)} would change the user's graph values. Pass them only if the user asks. " + once)
    if refused:
        lines.append(f"{', '.join(refused)}: refused on this graph, because it does not have exactly one place for the value.")
    if active["fixed_by_workflow"].get("cfg_scale") == 1:
        lines.append("CFG is 1: ComfyUI then normally ignores the negative prompt. Leave unwanted things out of the prompt itself "
                     "(for random prompts with --exclude) instead of adding them to --negative.")
    return lines


def _sync_ui(graph_ui: Any, node_id: str, old: Any, new: Any) -> None:
    for node in (graph_ui.get("nodes") if isinstance(graph_ui, dict) else None) or []:
        if isinstance(node, dict) and str(node.get("id")) == node_id and isinstance(node.get("widgets_values"), list):
            node["widgets_values"] = [new if value == old else value for value in node["widgets_values"]]


def set_graph_model(graph: Any, graph_ui: Any, model: str) -> list[dict[str, Any]]:
    """Point the graph's loader at `model` in place. Refuses to guess between several loaders."""
    loaders = model_loaders(graph)
    if len(loaders) != 1:
        raise WorkflowError("workflow_model_ambiguous", "Cannot change the model of this workflow: it has "
                            f"{len(loaders)} model loaders; edit the workflow and load it again", {"loaders": loaders})
    row = loaders[0]
    if row["model"] == model:
        return []
    graph[row["node"]]["inputs"][row["input"]] = model
    _sync_ui(graph_ui, row["node"], row["model"], model)
    return [{"node": row["node"], "from": row["model"], "to": model}]


def patch_request(params: dict[str, Any], explicit: dict[str, Any]) -> dict[str, Any]:
    """Overrides that make explicit --model/--steps/... reach a graph that fixes them. The user's graph is not touched."""
    kind, graph, node_map = _kind(params)
    if kind == "default" or not (kind == "bypass" or node_map.get("model_compat") == "locked_unknown"):
        return {}
    graph, graph_ui = copy.deepcopy(graph), copy.deepcopy(params.get("_comfyui_workflow_ui"))
    changed = False
    if explicit.get("model"):
        changed = bool(set_graph_model(graph, graph_ui, str(explicit["model"])))
    if kind == "bypass":
        for key in ("steps", "cfg_scale"):
            if key not in explicit:
                continue
            samplers, name = _samplers(graph), _SAMPLER_INPUTS[key]
            if len(samplers) != 1 or isinstance(_inputs(samplers[0][1]).get(name), (list, type(None))):
                raise WorkflowError("workflow_fixes_parameter", f"This Bypass workflow does not expose {key}; remove that "
                                    "option or use --workflow default", {"parameter": key})
            node_id, node = samplers[0]
            old = node["inputs"][name]
            node["inputs"][name] = explicit[key]
            changed = changed or old != explicit[key]
            _sync_ui(graph_ui, node_id, old, explicit[key])
    return {"comfyui_workflow": graph, "_comfyui_workflow_ui": graph_ui} if changed else {}


def _read_file(path: str) -> dict[str, Any]:
    from app.backend.server.params_workflow_routes import _extract_comfyui_workflow_metadata_from_image
    file = Path(path).expanduser()
    if not file.is_file():
        raise WorkflowError("workflow_not_found", f"Workflow file does not exist: {file}; choices are {', '.join(CHOICES)}, or a file")
    return _extract_comfyui_workflow_metadata_from_image(file.read_bytes())


def _drop_graph_modes(params: dict[str, Any]) -> None:
    """A saved "bypass" sampling mode only makes sense together with that graph."""
    for key in ("workflow_type", "sampling_mode"):
        if str(params.get(key) or "").lower() in {"bypass", "free", "locked"}:
            params.pop(key)


def select(context: Any, choice: str) -> None:
    """Put one workflow in use inside the private session."""
    if choice in ("", "current"):
        return
    params = context.remote_params
    if choice == "default":
        slots.remember(context)
        for key in slots.ACTIVE_KEYS:
            params.pop(key, None)
        _drop_graph_modes(params)
        return
    if choice in slots.SLOT_KINDS:
        if _kind(params)[0] == choice:
            return
        entry = slots.load_slots(context).get(choice)
        if entry is None:
            raise WorkflowError("workflow_not_found", f"No {choice} workflow is remembered in this profile; load one with "
                                "`workflow load <file>`")
        slots.remember(context)
        slots.apply_entry(params, entry)
        return
    from app.backend.server.params_workflow_routes import _apply_comfyui_workflow_metadata
    try:
        metadata = _read_file(choice)
        errors = []
        for mode in ("custom", "bypass"):
            try:
                _apply_comfyui_workflow_metadata(context, metadata, workflow_mode=mode, file_name=Path(choice).name)
                return
            except ValueError as exc:
                errors.append(f"{mode}: {exc}")
    except WorkflowError:
        raise
    except ValueError as exc:
        errors = [str(exc)]
    raise WorkflowError("workflow_invalid", "This file is not a workflow NAIA can run", {"reasons": errors})


def _preset_row(preset: tuple[str, dict[str, Any]] | None) -> dict[str, Any] | None:
    if preset is None:
        return None
    name, data = preset
    main = data.get("main_settings") if isinstance(data.get("main_settings"), dict) else {}
    row = {"name": name, "model": main.get("model"), "has_workflow": bool(main.get("comfyui_workflow_has_custom"))}
    if row["has_workflow"]:
        row["workflow_models"] = [item["model"] for item in model_loaders(main.get("comfyui_workflow"))]
    return row


def status(context: Any, preset: tuple[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    params = context.remote_params
    active = pipeline(params, context)
    remembered = {}
    for kind in slots.SLOT_KINDS:
        entry = slots.load_slots(context).get(kind)
        remembered[kind] = None if entry is None else {
            "uploaded_as": entry.get("file_name"), "saved_at": entry.get("saved_at"),
            "stored_models": [row["model"] for row in model_loaders(entry.get("workflow"))],
            "model_is_replaced_when_sent": kind == "custom" and entry.get("model_compat") != "locked_unknown"}
    preset_row = _preset_row(preset)
    places = [("current parameters", params.get("model"))]
    places += [("workflow in use", row["model"]) for row in active.get("loaders", [])]
    places += [(f"remembered {kind} workflow", model) for kind, row in remembered.items() if row
               for model in row["stored_models"]]
    if preset_row and preset_row["model"]:
        places.append((f"preset {preset_row['name']}", preset_row["model"]))
    if preset_row:
        places += [(f"workflow in preset {preset_row['name']}", model) for model in preset_row.get("workflow_models", [])]
    different = [{"place": place, "model": model} for place, model in places if model != active["model"]]
    return {"in_use": active, "guide": guide(active), "parameters_model": params.get("model"), "remembered": remembered, "preset": preset_row,
            "consistent": not different, "different": different,
            "note": "in_use.model is what will be sent. uploaded_as is only the name of the uploaded file; it does not follow "
                    "later model changes. `workflow set-model <file>` changes every place at once."}


def set_model(context: Any, model: str, preset: tuple[str, dict[str, Any]] | None) -> tuple[list[dict[str, Any]], dict | None]:
    """Change the model everywhere inside the private session. Returns (changes, new preset data)."""
    params, changes = context.remote_params, []

    def note(place, rows):
        changes.extend({"place": place, "from": row["from"], "to": row["to"]} for row in rows)

    if params.get("model") != model:
        note("current parameters", [{"from": params.get("model"), "to": model}])
        params["model"] = model
    kind, graph, node_map = _kind(params)
    if kind != "default":
        rows = set_graph_model(graph, params.get("_comfyui_workflow_ui"), model)
        note("workflow in use", rows)
        if rows and node_map.get("locked_model_display") == rows[0]["from"]:
            node_map["locked_model_display"] = params["comfyui_workflow_locked_model_display"] = model
    remembered = slots.load_slots(context)
    for name, entry in remembered.items():
        if len(model_loaders(entry.get("workflow"))) != 1:
            continue   # reported by status; an unused graph must not block the change
        rows = set_graph_model(entry["workflow"], entry.get("workflow_ui"), model)
        note(f"remembered {name} workflow", rows)
        for target in (entry, entry.get("node_map") or {}):
            if rows and target.get("locked_model_display") == rows[0]["from"]:
                target["locked_model_display"] = model
    slots._write_slots(context, remembered)
    if preset is None:
        return changes, None
    name, data = preset[0], copy.deepcopy(preset[1])
    main = data.get("main_settings")
    if not isinstance(main, dict) or not (main.get("model") or main.get("comfyui_workflow_has_custom")):
        return changes, None
    before = len(changes)
    if main.get("model") and main["model"] != model:
        note(f"preset {name}", [{"from": main["model"], "to": model}])
        main["model"] = model
    if main.get("comfyui_workflow_has_custom") and len(model_loaders(main.get("comfyui_workflow"))) == 1:
        note(f"workflow in preset {name}", set_graph_model(main["comfyui_workflow"], main.get("_comfyui_workflow_ui"), model))
    return changes, (data if len(changes) > before else None)


def server_models(url: str, timeout: float = 10) -> list[str] | None:
    """Model files the ComfyUI server lists for its two standard loaders; None = the server did not answer."""
    import requests
    from core.headless_api_option_service import extract_combo_options
    if not url:
        return None
    base = (url if url.startswith("http") else "http://" + url).rstrip("/")
    try:
        with requests.Session() as http:
            http.trust_env = False
            names: list[str] = []
            for loader, key in (("UNETLoader", "unet_name"), ("CheckpointLoaderSimple", "ckpt_name")):
                response = http.get(f"{base}/object_info/{loader}", timeout=timeout)
                response.raise_for_status()
                spec = ((response.json().get(loader) or {}).get("input") or {}).get("required", {}).get(key)
                names += [str(value) for value in extract_combo_options(spec)]
            return list(dict.fromkeys(names))
    except (requests.RequestException, ValueError, AttributeError):
        return None


def app_is_open(source: Any) -> bool:
    """True if the desktop shell holds this profile, or a local web server answers with it."""
    lock = source.user_root / "electron" / "lockfile"
    if lock.exists():
        try:
            with lock.open("rb"):
                pass
        except OSError:
            return True
    import requests
    try:
        with requests.Session() as http:
            http.trust_env = False
            body = http.get("http://127.0.0.1:7243/api/agent/assets", timeout=(0.5, 10)).json()
        return Path(str(body.get("user_data") or "")).resolve() == source.user_root
    except (requests.RequestException, ValueError, AttributeError, OSError):
        return False


def commit(context: Any, source: Any, *, model: str | None = None,
           preset: tuple[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Write the private session's workflow (and a new model) back to the user's profile. Only those keys change."""
    if app_is_open(source):
        raise WorkflowError("app_is_running", "NAIA is open on this profile and would overwrite the change. Close it, or change "
                            "the running app: capabilities search workflow --server http://127.0.0.1:7243")
    settings_file = source.save_dir / "app_settings.json"
    try:
        settings = json.loads(settings_file.read_text(encoding="utf-8"))
        state = settings["remote_web"]
        planes = state.setdefault("remote_param_planes", {})
        if not planes and isinstance(state.get("remote_params"), dict):
            # A file from before per-mode planes: once a plane exists the flat values are no longer read, so move them first.
            planes[str(state.get("api_mode") or "NAI").upper()] = copy.deepcopy(state["remote_params"])
        plane = planes.setdefault("COMFYUI", {})
        flat = state.setdefault("remote_params", {}) if state.get("api_mode") == "COMFYUI" else None
        if not all(isinstance(item, dict) for item in (state, planes, plane)):
            raise TypeError
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise WorkflowError("app_settings_missing", "This profile has no readable app settings; open NAIA once with it first") from exc
    for target in (plane, flat):
        if not isinstance(target, dict):
            continue
        for key in slots.ACTIVE_KEYS:
            if key in context.remote_params:
                target[key] = context.remote_params[key]
            else:
                target.pop(key, None)
        if not context.remote_params.get("comfyui_workflow_has_custom"):
            _drop_graph_modes(target)
        if model is not None:
            target["model"] = model
    writes = [(source.save_dir / slots.SLOTS_FILE_NAME, {"version": 1, "slots": slots.load_slots(context)}),
              (settings_file, settings)]
    if preset is not None:
        writes.append((source.save_dir / "presets" / "COMFYUI" / f"{preset[0]}.json", preset[1]))
    writes = [(file, data) for file, data in writes if _differs(file, data)]
    if not writes:
        return {"files": [], "backup": None}
    backup = source.save_dir / "cli_backups" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    for file, _ in writes:
        if file.is_file():
            target = backup / file.relative_to(source.save_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, target)
    for file, data in writes:
        write_json_safely(file, data)
    return {"files": [str(file) for file, _ in writes], "backup": str(backup)}


def _differs(file: Path, data: Any) -> bool:
    try:
        return json.loads(file.read_text(encoding="utf-8")) != data
    except (OSError, ValueError):
        return True
