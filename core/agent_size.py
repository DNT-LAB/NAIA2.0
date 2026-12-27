"""The size of an image of the Agent CLI when the call names none: as in the app.

Rnd Res (one of the user's sizes, new for each image) and Auto Res (the shape of the source post) are switches of the app's window. As with the
app's own one-press generations (event_preset_routes._apply_server_side_resolution) Rnd Res goes before Auto Res; with both off, or when
the post has no size, it is the size of the preset. The sizes come from the same lists as in the app (generation_runner._reroll_random_resolution).
"""
from __future__ import annotations

import random
from typing import Any

WAYS = ("app", "random", "post", "preset")
_UNKNOWN = ("The shape of the source post is not known, so it is the preset's size (a prompt without a post of the tag archive has none). "
            "Say so only if the user wanted the post's shape")


def settle(source: Any, args: Any) -> None:
    """args.size_way: random, post or preset; "" when the size is given (width or height, or a past picture).
    args.sized_posts: whether the source posts should have a size. It decides which prompt is drawn, so it is the same for `random`, and
    a width given later does not change it."""
    chosen = "" if getattr(args, "like", None) else _chosen(source, args)
    args.sized_posts = chosen == "post"
    args.size_way = "" if args.command != "generate" or args.width or args.height else chosen


def _chosen(source: Any, args: Any) -> str:
    return args.size if getattr(args, "size", "app") != "app" else in_app(source, args.mode)


def in_app(source: Any, mode: str) -> str:
    from core.agent_profile import size_switches
    switches = size_switches(source, mode)
    return "random" if switches["random_resolution"] else "post" if switches["auto_fit_resolution"] else "preset"


def labels(context: Any, mode: str) -> tuple[str, ...]:
    """The sizes Rnd Res draws from: the size preset if one is on, else the user's own list."""
    from core import resolution_utils as sizes
    values = context.remote_params
    on = lambda key: context._coerce_bool(values.get(key, False))
    if mode == "NAI" and on("nai_resolution_preset_enabled"):
        return sizes.NAI_RESOLUTION_PRESET_LABELS[sizes.normalize_nai_resolution_preset_id(values.get("nai_resolution_preset"))]
    if mode != "NAI" and on("resolution_preset_enabled"):
        return sizes.ANIMA_RESOLUTION_PRESET_LABELS[sizes.normalize_anima_resolution_preset_id(values.get("resolution_preset"))]
    return tuple(context.resolution_options_for_mode(mode))


def pick(context: Any, args: Any, index: int, detected: Any) -> tuple[dict[str, Any], dict[str, str]]:
    """(width and height for the request, what the answer says about them) of image `index`."""
    if args.size_way == "random":
        # A generator of its own: the prompt stays the same with and without Rnd Res, and a dry run shows the size that is then made.
        label = random.Random(f"{args.random_seed}/{index}").choice(labels(context, args.mode))
        width, height = (int(part) for part in label.lower().split("x"))
        return {"width": width, "height": height, "resolution": f"{width} x {height}"}, {"size_from": "Rnd Res: one of the user's sizes, by chance"}
    if args.size_way == "post":
        if not detected:
            return {}, {"size_from": _UNKNOWN}
        width, height = detected
        return {"width": width, "height": height, "resolution": f"{width} x {height}"}, {"size_from": "Auto Res: the shape of the source post"}
    return {}, {}
