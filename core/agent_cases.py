"""Independent Draft searches or scene requests in one CLI command and one cancellable job."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import random
import time
import uuid
from typing import Any

from core import agent_cli as cli, agent_connections, agent_places

# No output file, credentials, CLI flags for execution or arbitrary workflow paths.
_FIELDS = ("cases", "scene", "depth", "from_result", "character", "rows", "no_post", "people", "leave_out", "exclude", "persons",
           "ratings", "ratings_given", "no_permanent_exclude", "preset", "model", "width", "height", "size", "steps", "cfg", "seed", "negative")


def restore(args: Any, session: Any) -> None:
    shown = session.data.get("case_preview") or {}
    if (shown.get("plan") != args.plan or not shown.get("checked") or not shown.get("inputs")
            or not 0 <= time.time() - shown["time"] < cli.PREVIEW_HOURS * 3600):
        raise cli.CliError("plan_unavailable", "This preview expired, changed or was already used. Check jobs and images before retrying")
    if (args.mode or session.data.get("engine") or shown["mode"]) != shown["mode"]:
        raise cli.CliError("preview_changed", "The engine changed. Make a new preview")
    args.mode, args.reusing, args.plan = shown["mode"], args.plan, None
    for name in _FIELDS:
        setattr(args, name, shown["inputs"][name])
    cli.validate(args)


def expand(args: Any) -> list[Any]:
    """Only scene inputs can vary. No nested commands, paths, credentials or execution switches."""
    try:
        cases = json.loads(args.cases)
    except ValueError as exc:
        raise cli.CliError("invalid_arguments", "cases must be a JSON array") from exc
    if not isinstance(cases, list) or not 1 <= len(cases) <= 10:
        raise cli.CliError("invalid_arguments", "Give 1 to 10 cases")
    search, making = args.command == "explore", args.command == "generate"
    allowed = {"scene", "people", "persons", "from", "exclude", "depth"}
    if not search:
        allowed.update(("characters", "count", "leave_out", "no_post"))
    if used := [key for key in ("picked", "like", "again", "artists", "reference", "character_negative", "random", "parquet", "pins", "query")
                if getattr(args, key, None) and not (key == "query" and search)]:
        raise cli.CliError("invalid_arguments", f"cases uses scenes, leave out {used[0]}")
    if getattr(args, "prompt", None) is not None or getattr(args, "count", 1) != 1:
        raise cli.CliError("invalid_arguments", "Give count inside each case, and use scenes without an exact prompt")
    if making:
        output = Path(args.output or cli.new_output(args))
    total, children = 0, []
    for number, case in enumerate(cases, 1):
        if isinstance(case, str):
            case = {"scene": case}
        if not isinstance(case, dict) or not case or case.keys() - allowed:
            raise cli.CliError("invalid_arguments", f"Case {number} takes only {', '.join(sorted(allowed))}")
        child = deepcopy(args)
        child.cases = None
        if "persons" in case:
            case = dict(case)
            groups = case.pop("persons")
            if type(groups) is int and "people" not in case:
                case["people"] = groups
            else:
                if isinstance(groups, list) and all(isinstance(g, str) for g in groups):
                    groups = ", ".join(groups)
                if not isinstance(groups, str) or not groups.strip():
                    raise cli.CliError("invalid_arguments", f"Case {number}: use people for a number or persons for Draft groups")
                child.persons = groups
        for key, value in case.items():
            if key == "characters":
                valid = isinstance(value, list) and all(isinstance(text, str) and text.strip() for text in value)
            elif key in ("people", "count", "depth"):
                valid = type(value) is int and (1 <= value <= 5 if key in ("people", "depth") else value > 0)
            elif key == "no_post":
                valid = type(value) is bool
            else:
                valid = isinstance(value, str)
            if not valid:
                raise cli.CliError("invalid_arguments", f"Invalid {key} in case {number}")
        for key in ("people", "count", "no_post", "depth"):
            if key in case:
                setattr(child, key, case[key])
        child.from_result = case.get("from", args.from_result)
        child.exclude = ", ".join(filter(None, [args.exclude, case.get("exclude")]))
        scene = ", ".join(filter(None, [args.query if search else args.scene, case.get("scene")]))
        if search:
            child.query = scene
        else:
            child.scene, child.character = scene, case.get("characters", child.character)
            child.leave_out = ", ".join(filter(None, [args.leave_out, case.get("leave_out")]))
            child.remember_preset = False
            if not (scene or child.character or child.from_result) or agent_places.again(child.character):
                raise cli.CliError("invalid_arguments", f"Case {number} needs a scene, result or characters. Move a previous image separately")
            if making:
                child.output = str(output.with_name(f"{output.stem}-case{number:02d}{output.suffix}"))
                if child.seed is not None and child.seed >= 0:
                    child.seed += total
            child.case_offset = total
            total += child.count
        children.append(child)
    if total > (50 if making else 100):
        raise cli.CliError("invalid_arguments", "Too many prompts or images across cases")
    for child in children:
        child.case_total = total
    return children


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def signature(item: dict, preset: str) -> str:
    params = item.get("parameters") or {}
    return _digest([preset, item.get("prompt"), item.get("negative_prompt"), item.get("characters"),
                    *[params.get(name) for name in ("model", "width", "height", "steps", "cfg_scale", "sampler", "scheduler", "seed")]])


def run(args: Any, source: Any, session: Any, secrets: list, record: dict) -> dict:
    # Direct CLI calls can reuse the same indexes across cases without starting a server.
    from core.agent_server import Resident
    resident = cli.RESIDENT or Resident()
    try:
        return _run(args, source, session, secrets, record, resident)
    finally:
        if resident is not cli.RESIDENT:
            resident.drop_map()


def _run(args: Any, source: Any, session: Any, secrets: list, record: dict, resident: Any) -> dict:
    search, making = args.command == "explore", args.command == "generate"
    execute = making and not args.dry_run
    mode, origin = agent_connections.settle(args, source, session)
    record.update(engine=mode, engine_from=origin)
    if not search:
        before = agent_connections.picked(session, mode)
        preset = args.preset or before[0]
        key = _digest([mode, preset, [{k: getattr(child, k, None) for k in (*cli._DRAWN_BY, "from_result", "leave_out") if k not in ("mode", "preset")}
                                      for child in args.series]])
        shown = session.data.get("case_preview") or {}
        reuse = getattr(args, "reusing", None)
        repeat = (execute or reuse) and args.random_seed is None and shown.get("key") == key and 0 <= time.time() - shown["time"] < cli.PREVIEW_HOURS * 3600
        if reuse and not repeat:
            raise cli.CliError("preview_changed", "Preset or scene changed. Make a new preview")
        seed = shown["seed"] if repeat else args.random_seed
        if seed is None:
            seed = random.SystemRandom().randrange(2**32)
    # Check every case before sending any paid request. Reuse the same sampling seeds and
    # verify the effective prompt and settings immediately before each submission.
    for sending in ([False, True] if execute else [False]):
        results = []
        for number, child in enumerate(args.series, 1):
            child.mode = mode
            if not search:
                child.random_seed = (seed + number - 1) % (2**32)
            if making:
                child.dry_run = not sending
                child.preflight = execute and not sending
                if repeat and shown.get("image_seeds") and not sending:
                    child.image_seeds = shown["image_seeds"][number - 1]
            try:
                if cli.JOB is not None and cli.JOB.stop.is_set():
                    raise cli.CliError("cancelled", "Cancelled before the next case")
                request = deepcopy(child)
                request.case_resident = resident
                result = cli.dispatch(request, secrets, {})
                if making and not sending:
                    items = result.get("items") or [result]
                    child.checked = [signature(item, result["preset"]) for item in items]
                    child.image_seeds = [item["parameters"]["seed"] for item in items]
                if not search and results and result["preset"] != results[0]["preset"]:
                    raise cli.CliError("preset_changed", "The current preset changed between cases")
            except Exception as exc:
                details = {**(getattr(exc, "details", None) or {}), "failed_case": number, "submitted_cases": len(results) if sending else 0}
                if not sending and making:
                    details["submitted"] = False
                if sending and results:
                    details.update(completed=[{"case": row["case"], "outputs": [item["output"] for item in row.get("items") or [row]]}
                                              for row in results], error_code=getattr(exc, "code", "execution_failed"))
                    raise cli.CliError("batch_incomplete", f"Case {number} failed. Do not repeat completed cases: {exc}", details) from exc
                raise cli.CliError(getattr(exc, "code", "execution_failed"), f"Case {number}: {exc}", details) from exc
            results.append({"case": number, **result})
        if making and not sending:
            fingerprints = [child.checked for child in args.series]
            if repeat and shown.get("checked") and fingerprints != shown["checked"]:
                raise cli.CliError("preview_changed", "The cases changed since preview. Preview them again before generating")
            if execute and repeat:
                def consume(data: dict) -> None:
                    if data.get("case_preview") != shown:
                        raise cli.CliError("plan_unavailable", "This preview changed or was already submitted")
                    data.pop("case_preview")
                session.update(consume)
    if search:
        return {"cases": results, "to_user": cli.TO_USER}
    out = {"mode": mode, "preset": results[0]["preset"], "count": args.series[0].case_total, "cases": results, "to_user": cli.TO_USER}
    if not execute:
        preview = {"key": key, "time": time.time(), "seed": seed, "checked": [child.checked for child in args.series] if making else None}
        if making and args.workflow == "current":
            out.update(plan=uuid.uuid4().hex[:10], next="Only if the user wants all these images: generate with plan alone, once within 6 hours")
            preview.update(plan=out["plan"], mode=mode, inputs={name: getattr(args, name) for name in _FIELDS},
                           image_seeds=[child.image_seeds for child in args.series])
        session.update(lambda data: data.update(case_preview=preview))
    if making:
        out["executed"] = execute
        if execute:
            out["show"] = {**results[0]["show"], "markdown": "\n".join(result["show"]["markdown"] for result in results)}
        else:
            costs = [result["cost"] for result in results]
            out["cost"] = cli.batch_cost(costs)
            if costs[0]["applicable"]:
                out["cost"].update(images=out["count"], anlas_each=[n for c in costs for n in c.get("anlas_each", [c["anlas"]])],
                                   meets_free_conditions=all(c["meets_free_conditions"] for c in costs))
    if args.remember_preset:
        agent_connections.remember_preset(session, mode, out, before)
    return out
