"""Generation-local vibration, quantization and adjacent grouping."""
from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from functools import lru_cache
import json
import math
from pathlib import Path
import random
import re

from core.danbooru_weight_stats import strip_weight_syntax

DEFAULTS = {
    "magnitude": 3, "override_on": False, "override_scale": None, "override_min": None, "override_max": None,
    "invert_weight": False, "rating_override_on": False, "rating_override": "s",
    "context_mode": "rating_person", "rating_blend": {"rating": 0.3, "rating_person": 0.45, "off": 0.0},
    "vibration_on": False, "vibration_count": 2, "vibration_strength": 1.6, "vibration_chance": 60,
    "vibration_pools": ["body", "face", "clothes"], "vibration_prefer_weak": True,
    "step": 0, "group_equal": True,
    "chaos_on": False, "chaos_width": 10, "vibration_ratio": 10,
    "vibration_add_min": 0.0, "vibration_add_max": 0.6, "reroll_on_generate": False,
}
TREE_PATH = Path(__file__).resolve().parent / "event_map" / "tree_3depth.json"


def split_prompt(prompt: str) -> list[str]:
    """Comma splitter preserving parentheses, braces and escaped delimiters."""
    result, start, depth, escaped = [], 0, 0, False
    for i, char in enumerate(prompt):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char in "({[":
            depth += 1
        elif char in ")}]":
            depth = max(0, depth - 1)
        elif char == "," and not depth:
            if prompt[start:i].strip():
                result.append(prompt[start:i].strip())
            start = i + 1
    if prompt[start:].strip():
        result.append(prompt[start:].strip())
    return result


_NAI_OPENERS = re.compile(r"^(?:\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*::)+")
_NAI_CLOSERS = re.compile(r"(?:\s*::)+\s*$")


def _nai_delta(tag: str) -> int:
    """Leading `w::` openers minus trailing `::` closers - every level, so `-1::0.5::a` opens two and
    `a :: ::` closes two. A token complete in itself (`0.5::a ::`) nets zero."""
    head = _NAI_OPENERS.match(tag)
    opens = head.group(0).count("::") if head else 0
    rest = tag[head.end():] if head else tag
    tail = _NAI_CLOSERS.search(rest)
    closes = tail.group(0).count("::") if tail else 0
    return opens - closes
_POOL_NAMES = ("body", "face", "clothes", "composition", "objects", "place")
_BOOL_KEYS = ("override_on", "invert_weight", "rating_override_on", "vibration_on", "vibration_prefer_weak",
              "group_equal", "chaos_on", "reroll_on_generate")


def _bracket_delta(tag: str) -> int:
    """Net unescaped `({[` minus `)}]`. Emoticons (no letter or digit, e.g. `>:(`) never open a group."""
    if not any(char.isalnum() for char in tag):
        return 0
    delta, escaped = 0, False
    for char in tag:
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char in "({[":
            delta += 1
        elif char in ")}]":
            delta -= 1
    return delta


def group_indices(tags: list[str]) -> set[int]:
    """Protect every token of a user-written multi-token group - `1.2::a, b ::`, `-1::a, b ::`, `(a, b:1.2)`,
    `{a, b}`, `[a, b]` and nests. A complete single-token weight stays outside (it is reported as `user`)."""
    protected, depth, nai = set(), 0, 0
    for i, raw in enumerate(tags):
        tag = raw.strip()
        inside = depth > 0 or nai > 0
        if not inside and strip_weight_syntax(tag) != tag:
            continue
        # 여는 토큰(`0.5::a`)은 +1, 닫는 토큰(`b ::`)은 -1, 한 토큰에 닫힌 것(`0.5::a ::`)은 그대로 - 단계마다 센다.
        delta = _nai_delta(tag)
        opened = delta > 0
        nai = max(0, nai + delta)
        depth = max(0, depth + _bracket_delta(tag))
        if inside or opened or depth > 0:
            protected.add(i)
    return protected


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def sanitize_settings(raw) -> dict:
    """Drop invalid saved values so their defaults apply - a bad settings file must never break generation.
    Unknown keys pass through untouched (older saves carry extra keys)."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, value in raw.items():
        number = _finite(value)
        if key in _BOOL_KEYS:
            if isinstance(value, bool):
                out[key] = value
        elif key in ("chaos_width", "vibration_ratio"):
            allowed = range(2, 51, 2) if key == "chaos_width" else (5, 10, 15)
            if type(value) is int and value in allowed:
                out[key] = value
        elif key in ("vibration_add_min", "vibration_add_max"):
            if number is not None and 0 <= number <= 1:
                out[key] = number
        elif key in ("magnitude", "vibration_count"):
            high = 10 if key == "magnitude" else 3
            if number is not None and number == int(number) and 1 <= number <= high:
                out[key] = int(number)
        elif key in ("override_scale", "override_min", "override_max"):
            high = 10.0 if key == "override_max" else 5.0   # 창의 입력칸 범위와 같다
            if value is None or (number is not None and 0 <= number <= high):
                out[key] = number
        elif key == "rating_blend":
            if number is not None and 0 <= number <= 1:
                out[key] = number
        elif key == "vibration_strength":
            if number is not None and 1.3 <= number <= 2.0:
                out[key] = number
        elif key == "vibration_chance":
            if number is not None and 0 <= number <= 100:
                out[key] = number
        elif key == "step":
            match = next((step for step in (0, 0.05, 0.1, 0.25) if number is not None and abs(number - step) < 1e-9),
                         None)
            if match is not None:
                out[key] = match
        elif key == "context_mode":
            if value in ("off", "rating", "rating_person"):
                out[key] = value
        elif key == "rating_override":
            if value in ("g", "s", "q", "e"):
                out[key] = value
        elif key == "design":
            if value in ("new", "classic"):
                out[key] = value
        elif key == "vibration_pools":
            if isinstance(value, list):
                out[key] = list(dict.fromkeys(p for p in value if p in _POOL_NAMES))
        else:
            out[key] = value
    return out


def effective_settings(raw) -> dict:
    """What the engine runs with. The window's [기존 디자인] (user choice 2026-12-07) means the old behaviour
    too: rating-only context, no Vibration, no step grouping. The new-design values stay in the saved settings
    (sanitize_settings keeps them) so switching back restores them - only the run ignores them."""
    settings = sanitize_settings(raw)
    if settings.get("design") == "classic":
        settings.update(context_mode="rating", vibration_on=False, step=0, chaos_on=False, reroll_on_generate=False)
    return settings


@lru_cache(maxsize=1)
def load_pools() -> dict[str, frozenset[str]]:
    pools = {name: set() for name in ("body", "face", "clothes", "composition", "objects", "place")}
    names = {"신체": "body", "의상·장신구": "clothes", "구도·스타일": "composition",
             "사물": "objects", "장소·배경": "place"}
    try:
        tree = json.loads(TREE_PATH.read_text(encoding="utf-8"))
        for d1 in tree["d1"]:
            for d2 in d1["d2"]:
                pool = "face" if d2["ko"] == "얼굴·표정" else names.get(d1["ko"])
                if pool:
                    for d3 in d2["d3"]:
                        pools[pool].update(" ".join(t.lower().replace("_", " ").split()) for t in d3["tags"])
    except (OSError, ValueError, KeyError, TypeError):
        return {name: frozenset() for name in pools}
    return {name: frozenset(tags) for name, tags in pools.items()}


def round_weight(weight: float, step: float) -> float:
    unit = Decimal(str(step))
    return float((Decimal(str(weight)) / unit).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * unit)


def format_weight(tag: str, weight: float, api_mode: str) -> str:
    if weight == 1.0:
        return tag
    return f"{weight:.2f}::{tag} ::" if api_mode == "NAI" else f"({tag}:{weight:.2f})"


def choose_spikes(records: list[dict], settings: dict, rng, pools: dict) -> list[dict]:
    if not settings.get("vibration_on", DEFAULTS["vibration_on"]):
        return []
    chance = max(0, min(100, settings.get("vibration_chance", DEFAULTS["vibration_chance"])))
    if rng.random() * 100 >= chance:
        return []
    allowed = set().union(*(pools.get(p, ()) for p in settings.get("vibration_pools", DEFAULTS["vibration_pools"])))
    # Select distinct normalized tags, even if the same spelling occurs in prefix and main.
    candidates = list({r["key"]: r for r in records if r["key"] in allowed}.values())
    ratio = settings.get("vibration_ratio", DEFAULTS["vibration_ratio"])
    count = max(1, math.floor(len(records) * ratio / 100 + 0.5))
    selected = []
    for _ in range(min(count, len(candidates))):
        weights = ([max(0.05, 1.25 - r["base"]) ** 2 for r in candidates]
                   if settings.get("vibration_prefer_weak", DEFAULTS["vibration_prefer_weak"]) else None)
        record = rng.choices(candidates, weights=weights, k=1)[0]
        selected.append(record)
        candidates.remove(record)
    return selected


def _runs(records: list[dict], grouped: bool) -> list[list[dict]]:
    """The same adjacency rule for chaos units and final rendering; spikes always stand alone."""
    runs = []
    for record in records:
        previous = runs[-1][-1] if runs else None
        joins = (grouped and previous is not None and record.get("groupable", True)
                 and previous.get("groupable", True) and not record["spike"] and not previous["spike"]
                 and record.get("list") == previous.get("list")
                 and record["index"] == previous["index"] + 1 and record["weight"] == previous["weight"]
                 and (record.get("raw") is None) == (previous.get("raw") is None))
        if not joins:
            runs.append([])
        runs[-1].append(record)
    return runs


def stochastic_round(weight: float, step: float, rng) -> float:
    units = Decimal(str(weight)) / Decimal(str(step))
    lower = units.to_integral_value(rounding=ROUND_FLOOR)
    upper = lower + (1 if rng.random() < float(units - lower) else 0)
    return float(upper * Decimal(str(step)))


def _bounded_grid(weight: float, low: float, high: float, step: float) -> float:
    # At a non-grid boundary use the nearest in-range grid point. A range narrower
    # than one grid cell has no such point, so its hard bounds take precedence.
    if step:
        unit = Decimal(str(step))
        first = float((Decimal(str(low)) / unit).to_integral_value(rounding=ROUND_CEILING) * unit)
        last = float((Decimal(str(high)) / unit).to_integral_value(rounding=ROUND_FLOOR) * unit)
        if first <= last:
            return max(first, min(last, weight))
    return max(low, min(high, weight))


def assign_weights(records: list[dict], settings: dict, rng, weight_range, pools: dict) -> list[dict]:
    """Pure weight math: never mutate the records, settings, pools or session."""
    settings = effective_settings(settings)
    step = settings.get("step", DEFAULTS["step"])
    chaos = settings.get("chaos_on", DEFAULTS["chaos_on"])
    grouped = bool(step and settings.get("group_equal", DEFAULTS["group_equal"]))
    result = [dict(record, weight=record["base"], spike=False) for record in records]
    for record in choose_spikes(result, settings, rng, pools):
        low, high = sorted(settings.get(k, DEFAULTS[k]) for k in ("vibration_add_min", "vibration_add_max"))
        top = max(2.5, record["base"])   # additive: a base already above the cap stays, never drops
        weight = min(top, record["base"] + rng.uniform(low, high))
        weight = round_weight(weight, step) if step else round(weight, 2)
        record.update(weight=_bounded_grid(weight, record["base"], top, step or .01), spike=True)
    for record in result:
        if not record["spike"]:
            record["weight"] = round_weight(record["base"], step) if step else record["base"]
    if chaos:
        low, high = weight_range
        half_span = settings.get("chaos_width", DEFAULTS["chaos_width"]) / 200
        for run in _runs(result, grouped):
            first = run[0]
            if first["spike"] or first.get("raw") is None:
                continue
            weight = max(low, min(high, first["weight"] * rng.uniform(1 - half_span, 1 + half_span)))
            weight = stochastic_round(weight, step, rng) if step else round(weight, 2)
            weight = _bounded_grid(weight, low, high, step or .01)
            for record in run:
                record["weight"] = weight
    return result


def render_tokens(records: list[dict], mode: str, grouped: bool) -> list[str]:
    """Render one piece per record, including opening/closing pieces of grouped runs."""
    output = []
    for run in _runs(records, grouped):
        weight = run[0]["weight"]
        tags = [record["display"] for record in run]
        if len(run) > 1 and weight != 1:
            tags[0] = f"{weight:.2f}::{tags[0]}" if mode == "NAI" else f"({tags[0]}"
            tags[-1] += " ::" if mode == "NAI" else f":{weight:.2f})"
            output.extend(tags)
        else:
            output.extend(format_weight(tag, weight, mode) for tag in tags)
    return output


def finalize(context, settings: dict, rng=None) -> None:
    """Apply exactly once; references are JSON-safe and checked against current tokens."""
    meta = context.metadata
    if meta.get("_danbooru_weight_finalized") or "danbooru_weight_report" not in meta:
        return
    meta["_danbooru_weight_finalized"] = True
    settings = effective_settings(settings)
    rng = rng or random
    report = meta["danbooru_weight_report"]
    step = settings.get("step", DEFAULTS["step"])
    grouped = bool(step > 0 and settings.get("group_equal", DEFAULTS["group_equal"]))
    report.update(step=step, grouped=grouped,
                  chaos={"on": settings.get("chaos_on", False), "width": settings.get("chaos_width", 10)})
    records, occupied = [], set()
    protected = {name: group_indices(getattr(context, name)) for name in ("prefix_tags", "main_tags")}
    draft = context.source_row is not None and context.source_row.get("draft_protected") is not None
    excluded = "category_annotation" if meta.get("category_annotation") else "draft" if draft else ""
    if grouped and excluded:
        report["grouping_excluded"] = excluded
    for record in meta.get("_danbooru_weighted", []):
        tags = getattr(context, record["list"])
        index = record["index"]
        # Wildcard expansion can replace a list or shift its indices. Match only our exact emitted token.
        if index >= len(tags) or tags[index] != record["rendered"] or (record["list"], index) in occupied:
            index = next((i for i, t in enumerate(tags) if t == record["rendered"]
                          and (record["list"], i) not in occupied), -1)
        if index < 0 or index in protected[record["list"]]:
            continue
        record["index"] = index
        occupied.add((record["list"], index))
        records.append(dict(record, groupable=not (record["list"] == "main_tags" and excluded)))
    records.sort(key=lambda r: (r["list"] != "prefix_tags", r["index"]))
    records = assign_weights(records, settings, rng, meta.get("_danbooru_weight_range", [0, 10]), load_pools())
    mode = context.settings.get("api_mode", "NAI")
    for record in records:
        entry = report["tags"][record["report_index"]]
        entry.update(final=round(record["weight"], 2), spike=record["spike"])
        if record["spike"]:
            report["vibration"].append({"tag": entry["tag"], "weight": entry["final"]})
        tag = record["tag"]
        if mode != "NAI":
            tag = re.sub(r"(?<!\\)([()])", r"\\\1", tag)
        record["display"] = tag
    for record, token in zip(records, render_tokens(records, mode, grouped)):
        getattr(context, record["list"])[record["index"]] = token
        record["emitted"] = token
    meta["_danbooru_weight_final_records"] = records
