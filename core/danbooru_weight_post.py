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
    # 2026-12-07: 자동 가중치를 끄면 모든 태그가 1.00 에서 시작한다(Vibration 만 쓰는 모드).
    "base_on": True,
    # 연관 태그 묶기 - 의존 관계(Danbooru 함의) · 이름 겹침(단어가 모두 들어 있음)으로 이어진 태그를 한 괄호로.
    "assoc_on": False, "assoc_implication": True, "assoc_words": True, "assoc_jitter": 10,
    # 태그 섞기 - Random 때 랜덤 본문의 순서를 섞는다. _on_generate: [생성] 재배정 때도 다시 섞는다.
    "shuffle_on": False, "shuffle_on_generate": False,
    # 가변 프롬프트(12-07) - Random 때 일부 태그를 빼고(variable_cut %) 연관된 덜 흔한 태그를 넣는다(variable_add 개).
    # variable_band = 빈도 축(압축 창 슬라이더와 같은 로그 눈금)에서 구간 시작 %(폭 40 - variable.BAND_WIDTH · 12-08). 엔진 = core/danbooru_weight_variable.py
    "variable_on": False, "variable_cut": 10, "variable_add": 2, "variable_band": 60,
    # [생성] 때도 다시 바꾸기(사용자 요청 12-07) - 가중치 재배정과 함께 돈다(태그 섞기의 [생성] 옵션과 같다).
    "variable_on_generate": False,
    # 갈래는 사물 · 배경 · 상황만 고를 수 있고 기본은 상황(사용자 결정 12-07 - 의상 이벤트 쪽은 넣기 어렵다).
    "variable_cut_axes": ["situation"], "variable_add_axes": ["situation"],
}
_VARIABLE_AXES = ("object", "scene", "situation")
TREE_PATH = Path(__file__).resolve().parent / "event_map" / "tree_3depth.json"
IMPLICATIONS_PATH = Path(__file__).resolve().parent.parent / "data" / "danbooru_tag_implications.json"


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
              "group_equal", "chaos_on", "reroll_on_generate", "base_on", "assoc_on", "assoc_implication",
              "assoc_words", "shuffle_on", "shuffle_on_generate", "variable_on",
              "variable_on_generate")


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
        elif key == "assoc_jitter":
            if type(value) is int and value in range(0, 31, 5):
                out[key] = value
        elif key in ("variable_cut", "variable_add", "variable_band"):
            allowed = {"variable_cut": range(0, 31, 5), "variable_add": range(0, 6),
                       "variable_band": range(0, 81, 10)}[key]
            if type(value) is int and value in allowed:
                out[key] = value
        elif key in ("variable_cut_axes", "variable_add_axes"):
            if isinstance(value, list):
                out[key] = list(dict.fromkeys(a for a in value if a in _VARIABLE_AXES))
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


def is_new_design(settings) -> bool:
    """새 디자인(v2 · 테스트 중)은 저장에 `design: "new"` 가 **명시된** 때만이다 - 기본은 기존 디자인."""
    return isinstance(settings, dict) and settings.get("design") == "new"


def effective_settings(raw) -> dict:
    """What the engine runs with. The window's [기존 디자인] (user choice 2026-12-07) means the old behaviour
    too: rating-only context, no Vibration, no step grouping. The new-design values stay in the saved settings
    (sanitize_settings keeps them) so switching back restores them - only the run ignores them."""
    settings = sanitize_settings(raw)
    # 2026-12-16 사용자 지정: 기본은 **기존 디자인**(구 사양)이고 새 디자인(v2)은 스왑해야 켜지는 '테스트 중' 판이다.
    # ⚠️ `design` 이 없는 저장(v2.0.75 이전 사용자 · Agent CLI · 처음 쓰는 사람)은 기존 디자인으로 돈다.
    if not is_new_design(settings):
        settings.update(context_mode="rating", vibration_on=False, step=0, chaos_on=False, reroll_on_generate=False,
                        base_on=True, assoc_on=False, shuffle_on=False, shuffle_on_generate=False,
                        variable_on=False, variable_on_generate=False)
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


@lru_cache(maxsize=1)
def load_implications() -> dict[str, tuple[str, ...]]:
    """antecedent -> direct consequents (general tags in the stats table). Missing file = no edges."""
    try:
        data = json.loads(IMPLICATIONS_PATH.read_text(encoding="utf-8"))
        return {str(a): tuple(str(c) for c in cs) for a, cs in data["implies"].items() if isinstance(cs, list)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _implied(key: str, implies: dict, cache: dict) -> frozenset:
    """Every tag `key` implies, through the chain (hitachi magic wand -> vibrator -> sex toy)."""
    if key not in cache:
        seen, stack = set(), list(implies.get(key, ()))
        while stack:
            tag = stack.pop()
            if tag not in seen:
                seen.add(tag)
                stack.extend(implies.get(tag, ()))
        cache[key] = frozenset(seen)
    return cache[key]


def associate(records: list[dict], settings: dict) -> list[list[int]]:
    """Positions (in `records`) of each group of 2+ connected tags, in record order.
    Connected = one implies the other (Danbooru implications), or every word of one is in the other
    (`shirt` / `white shirt` - one shared word such as `black` is not enough). Only plain weighted records of
    the same list join: never a Vibration spike (it keeps its emphasis), a record the minimum-count gate left
    (`raw` None) or one whose list must not move (`groupable` False - category annotation, Draft)."""
    implication = settings.get("assoc_implication", DEFAULTS["assoc_implication"])
    words = settings.get("assoc_words", DEFAULTS["assoc_words"])
    if not (implication or words):
        return []
    implies = load_implications() if implication else {}
    cache: dict = {}
    eligible = [i for i, r in enumerate(records)
                if r.get("key") and not r.get("spike") and r.get("raw") is not None and r.get("groupable", True)]
    parent = {i: i for i in eligible}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for n, i in enumerate(eligible):
        a = records[i]
        for j in eligible[n + 1:]:
            b = records[j]
            if a.get("list") != b.get("list") or a["key"] == b["key"]:
                continue
            linked = implication and (b["key"] in _implied(a["key"], implies, cache)
                                      or a["key"] in _implied(b["key"], implies, cache))
            if not linked and words:
                wa, wb = set(a["key"].split()), set(b["key"].split())
                linked = wa < wb or wb < wa
            if linked:
                parent[find(j)] = find(i)
    groups: dict[int, list[int]] = {}
    for i in eligible:
        groups.setdefault(find(i), []).append(i)
    return sorted((members for members in groups.values() if len(members) > 1), key=lambda m: m[0])


def shuffle_units(tags: list, rng) -> tuple[list, dict[int, int]] | None:
    """Shuffle a tag list by units: a user-written multi-token group (`(a, b:1.2)`, `0.5::a, b ::`, `{a, b}`,
    `[a, b]` and nests - the same depth walk as group_indices) moves whole.
    Returns (new list, old index -> new index), or None when a `#` line is in it (comments keep their place)
    or a group never closes (`smile, [shirt, white shirt` - any move would pull an outside tag into it)."""
    if any(isinstance(tag, str) and tag.lstrip().startswith("#") for tag in tags):
        return None
    units, depth, nai = [], 0, 0
    for i, raw in enumerate(tags):
        if depth <= 0 and nai <= 0:
            units.append([])
        units[-1].append(i)
        tag = raw.strip() if isinstance(raw, str) else ""
        nai = max(0, nai + _nai_delta(tag))
        depth = max(0, depth + _bracket_delta(tag))
    if depth > 0 or nai > 0:
        return None
    rng.shuffle(units)
    order = [i for unit in units for i in unit]
    return [tags[i] for i in order], {old: new for new, old in enumerate(order)}


def round_weight(weight: float, step: float) -> float:
    unit = Decimal(str(step))
    return float((Decimal(str(weight)) / unit).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * unit)


def format_weight(tag: str, weight: float, api_mode: str) -> str:
    if weight == 1.0:
        return tag
    return f"{weight:.2f}::{tag} ::" if api_mode == "NAI" else f"({tag}:{weight:.2f})"


def choose_spikes(records: list[dict], settings: dict, rng, pools: dict, start=None) -> list[dict]:
    start = start or (lambda record: record["base"])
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
        weights = ([max(0.05, 1.25 - start(r)) ** 2 for r in candidates]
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
        if previous is not None and (record.get("assoc") is not None or previous.get("assoc") is not None):
            # 연관 묶음은 제 식구끼리만 한 괄호 - 단위 묶기가 꺼져 있어도 묶는다.
            if (record.get("assoc") == previous.get("assoc") and record.get("list") == previous.get("list")
                    and record["index"] == previous["index"] + 1):
                runs[-1].append(record)
            else:
                runs.append([record])
            continue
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
    base_on = settings.get("base_on", DEFAULTS["base_on"])
    # 자동 가중치를 끄면 모든 태그가 1.00 에서 시작한다 - Vibration · 연관 묶기 · Chaos 는 그 위에서 돈다.
    # base 는 덮어쓰지 않는다: 스냅숏에 남아 [생성] 재배정이 다시 켠 자동 가중치를 쓸 수 있어야 한다.
    def start(record):
        return record["base"] if base_on else 1.0

    result = [dict(record, weight=start(record), spike=False, assoc=None) for record in records]
    for record in choose_spikes(result, settings, rng, pools, start):
        low, high = sorted(settings.get(k, DEFAULTS[k]) for k in ("vibration_add_min", "vibration_add_max"))
        top = max(3.0, start(record))   # additive: a base already above the cap stays, never drops
        weight = min(top, start(record) + rng.uniform(low, high))
        weight = round_weight(weight, step) if step else round(weight, 2)
        record.update(weight=_bounded_grid(weight, start(record), top, step or .01), spike=True)
    for record in result:
        if not record["spike"]:
            record["weight"] = round_weight(start(record), step) if step else start(record)
    if settings.get("assoc_on", DEFAULTS["assoc_on"]):
        low, high = weight_range
        jitter = settings.get("assoc_jitter", DEFAULTS["assoc_jitter"]) / 100
        for members in associate(result, settings):
            group = [result[i] for i in members]
            weight = sum(r["weight"] for r in group) / len(group)
            if jitter:
                weight *= rng.uniform(1 - jitter, 1 + jitter)
            weight = round_weight(weight, step) if step else round(weight, 2)
            weight = _bounded_grid(weight, low, high, step or .01)
            assoc = f'{group[0].get("list")}:{group[0]["key"]}'
            for record in group:
                record.update(weight=weight, assoc=assoc)
    if chaos:
        low, high = weight_range
        half_span = settings.get("chaos_width", DEFAULTS["chaos_width"]) / 200
        drawn: dict[str, float] = {}
        for run in _runs(result, grouped):
            first = run[0]
            if first["spike"] or first.get("raw") is None:
                continue
            assoc = first.get("assoc")
            if assoc is not None and assoc in drawn:
                weight = drawn[assoc]
            else:
                weight = max(low, min(high, first["weight"] * rng.uniform(1 - half_span, 1 + half_span)))
                weight = stochastic_round(weight, step, rng) if step else round(weight, 2)
                weight = _bounded_grid(weight, low, high, step or .01)
                if assoc is not None:
                    drawn[assoc] = weight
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


def _gather_associated(context, records: list[dict]) -> None:
    """Move each associated group's later members right after its first member (their list order kept),
    and point every record of that list at its new index. Members are plain records - never inside a
    user group - so the move never splits one."""
    lists: dict[str, dict[str, list[dict]]] = {}
    for record in records:
        if record.get("assoc") is not None:
            lists.setdefault(record["list"], {}).setdefault(record["assoc"], []).append(record)
    for name, groups in lists.items():
        tags = getattr(context, name)
        at_first, later = {}, set()
        for members in groups.values():
            members.sort(key=lambda r: r["index"])
            at_first[members[0]["index"]] = [m["index"] for m in members]
            later.update(m["index"] for m in members[1:])
        moved, where = [], {}
        for i, tag in enumerate(tags):
            if i in later:
                continue
            for j in at_first.get(i, (i,)):
                where[j] = len(moved)
                moved.append(tags[j])
        tags[:] = moved
        for record in records:
            if record["list"] == name:
                record["index"] = where[record["index"]]


def main_body_end(context) -> int:
    """Exclude only the intact e621 suffix, including unwrapped suggestions at strength 0."""
    tags = context.main_tags
    tail = context.metadata.get("_e621_appended_tags")
    if tail and tags[-len(tail):] == tail:
        return len(tags) - len(tail)
    return len(tags)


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
    # 태그 섞기(사용자 요청 2026-12-07): 가중치를 정하기 전에 랜덤 본문의 순서를 섞는다 - 단위 묶기 · Chaos ·
    # 연관 묶기가 섞인 순서를 따른다. Draft 는 순서가 사용자 것이라 섞지 않는다.
    if settings.get("shuffle_on", DEFAULTS["shuffle_on"]) and not draft:
        # 실제로 추가한 e621 보강 묶음은 랜덤 본문 끝에 그대로 둔다.
        end = main_body_end(context)
        shuffled = shuffle_units(context.main_tags[:end], rng)
        if shuffled is not None:
            context.main_tags[:end], where = shuffled
            for record in records:
                if record["list"] == "main_tags" and record["index"] < end:
                    record["index"] = where[record["index"]]
    records.sort(key=lambda r: (r["list"] != "prefix_tags", r["index"]))
    records = assign_weights(records, settings, rng, meta.get("_danbooru_weight_range", [0, 10]), load_pools())
    if any(record.get("assoc") is not None for record in records):
        _gather_associated(context, records)
        records.sort(key=lambda r: (r["list"] != "prefix_tags", r["index"]))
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
