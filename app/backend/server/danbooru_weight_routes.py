"""Stateless Auto-Weight preview. Never consult the application's generation state."""
from __future__ import annotations

import math
import random

from fastapi import Request
from fastapi.responses import JSONResponse

from core.danbooru_weight_post import DEFAULTS, finalize, sanitize_settings, split_prompt
from core.danbooru_weight_stats import get_stats
from core.headless_prompt_boost_service import HeadlessPromptBoostService
from core.prompt_context import PromptContext


def _validate(body):
    if not isinstance(body, dict) or not isinstance(body.get("prompt"), str):
        raise ValueError("prompt must be a string")
    if body.get("api_mode", "NAI") not in ("NAI", "WEBUI", "COMFYUI"):
        raise ValueError("api_mode must be NAI, WEBUI or COMFYUI")
    if body.get("rating") not in (None, "g", "s", "q", "e"):
        raise ValueError("rating must be g, s, q, e or null")
    if body.get("seed") is not None and type(body["seed"]) is not int:
        raise ValueError("seed must be an integer or null")
    settings = body.get("settings", {})
    if not isinstance(settings, dict):
        raise ValueError("settings must be an object")
    for key, default in DEFAULTS.items():
        if key not in settings:
            continue
        value = settings[key]
        if isinstance(default, bool) and type(value) is not bool:
            raise ValueError(f"{key} must be a boolean")
    for key in ("magnitude", "rating_blend", "override_scale", "override_min", "override_max", "step",
                "vibration_count", "vibration_strength", "vibration_chance"):
        if key in settings:
            value = settings[key]
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"{key} must be a finite number")
    for key, low, high in (("magnitude", 1, 10), ("vibration_count", 1, 3), ("vibration_strength", 1.3, 2.0),
                           ("vibration_chance", 0, 100), ("rating_blend", 0, 1)):
        if key in settings and not low <= settings[key] <= high:
            raise ValueError(f"{key} must be between {low} and {high}")
    for key in ("magnitude", "vibration_count"):
        if key in settings and type(settings[key]) is not int:
            raise ValueError(f"{key} must be an integer")
    if settings.get("context_mode", DEFAULTS["context_mode"]) not in ("off", "rating", "rating_person"):
        raise ValueError("invalid context_mode")
    if settings.get("step", DEFAULTS["step"]) not in (0, 0.05, 0.1, 0.25):
        raise ValueError("step must be 0, 0.05, 0.1 or 0.25")
    if settings.get("rating_override", DEFAULTS["rating_override"]) not in ("g", "s", "q", "e"):
        raise ValueError("invalid rating_override")
    pools = settings.get("vibration_pools", DEFAULTS["vibration_pools"])
    if not isinstance(pools, list) or any(p not in ("body", "face", "clothes", "composition", "objects", "place")
                                          for p in pools):
        raise ValueError("invalid vibration_pools")
    clean = sanitize_settings(settings)
    rejected = [key for key in settings if key not in clean or clean[key] != settings[key]]
    if rejected:
        raise ValueError(f"{rejected[0]} is out of range")


def preview_danbooru_weight(body: dict) -> dict:
    _validate(body)
    settings = dict(body.get("settings", {}))
    rng = random.Random(body.get("seed"))
    context = PromptContext(source_row={"rating": body.get("rating")},
                            settings={"api_mode": body.get("api_mode", "NAI"), "wildcard_standalone": True},
                            main_tags=split_prompt(body["prompt"]))
    service = HeadlessPromptBoostService(None)
    service._apply_danbooru_auto_weight(context.main_tags, context, settings=settings, rng=rng)
    finalize(context, settings, rng)
    report = context.metadata["danbooru_weight_report"]
    coverage = {name: 0 for name in ("weighted", "unchanged", "quality", "person", "artist", "user", "missing")}
    missing = []
    for item in report["tags"]:
        reason = item["reason"]
        if reason == "ok":
            coverage["weighted" if item["final"] is not None and item["final"] != 1.0 else "unchanged"] += 1
        else:
            coverage[reason] += 1
        if reason == "missing" and item["tag"] not in missing:
            missing.append(item["tag"])
    coverage["missing_tags"] = missing
    return {"ok": True, "output": ", ".join(context.main_tags), "report": report,
            "coverage": coverage, "table": get_stats().info()}


def register_danbooru_weight_routes(app, context, run_in_thread):
    @app.post("/api/danbooru-weight/preview")
    async def preview(request: Request):
        try:
            body = await request.json()
            _validate(body)
        except (ValueError, TypeError, OverflowError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        # The box still holds the last Random's Auto-Weight weights - preview those tags as fresh, not as 'user'.
        from core.danbooru_weight_reroll import unweighted_prompt

        body = {**body, "prompt": unweighted_prompt(context, body["prompt"])}
        return await run_in_thread(preview_danbooru_weight, body)
