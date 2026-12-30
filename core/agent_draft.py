"""Read-only Draft paths. A depth is one additional exact chip, never a new search.

The app can sample its candidate shortlist for a broad pool. Every number shown
here is re-counted on the whole filtered pool before choosing the next chip.
"""
from __future__ import annotations

from copy import deepcopy
import math
import random
import re
from typing import Any

from core.tag_relation_ranker import is_exclusive_pair

MAX_DEPTH = 5
DEFAULT_DEPTH = 3
# Older indexes can lack the reviewed subcategories. Allow a few unambiguous
# visual details in that case, without falling back to the whole post.
_GROUPS = {
    "smile": "expression", "open mouth": "expression", "blush": "expression",
    "book": "object", "umbrella": "object", "ball": "object",
    "dress": "clothing", "blue dress": "clothing", "glasses": "clothing", "reading": "action",
    "rain": "scene", "blue sky": "scene", "beach": "scene",
    "outdoors": "scene", "indoors": "scene", "sky": "scene", "cloud": "scene",
    "street": "scene", "forest": "scene", "tree": "scene", "ocean": "scene",
}
# A post can have competing poses, unrelated characters, objects or places.
# A random expansion may add context. Only the caller can add a second action.
_SCENERY = re.compile(r"\b(sky|clouds?|trees?|flowers?|grass|horizon|water|waves?|ocean|sea|sand|shore|rain|beach|"
                      r"sunlight|sunbeam|sun|shadow|lighting|reflections?|puddle|mountains?|buildings?|"
                      r"windows?|bookshel(?:f|ves)|forest|street|indoors|outdoors|day|night|scenery|background)\b")
_PROPS = {"book": {"library", "reading", "bookshelf"}, "umbrella": {"rain", "rainy"},
          "ball": {"volleyball", "soccer", "basketball", "catch"}}
_CONFLICTS = ({"day", "night"}, {"indoors", "outdoors"}, {"night", "sun", "sunlight", "sunbeam"},
              {"rain", "sunny", "clear sky"}, {"smile", "crying", "sad", "frown", "angry"})
_EYES_HAIR = re.compile(r"(?:black|brown|blonde|white|grey|silver|blue|red|green|pink|purple|orange|yellow|long|short) (?:hair|eyes)$")


def _conflict(tag: str, have: set[str]) -> bool:
    if any(is_exclusive_pair(tag, existing) for existing in have):
        return True
    if tag in {"closed umbrella", "broken umbrella", "folded umbrella"} and any(
            re.search(r"\b(?:rain|rainy|raining|umbrella)\b", text) for text in have):
        return True
    if tag in {"sunny", "clear sky", "blue sky"} and any(re.search(r"\brain(?:y|ing)?\b", text) for text in have):
        return True
    if any(term in tag for term in ("holding ball", "holding beachball", "holding volleyball")):
        if any(re.search(r"\b(midair|airborne|passing|spiking|in the air)\b", text) for text in have):
            return True
    if "(" in tag and not tag.endswith((" (object)", " (ball)", " (sports)")):
        return True
    return any(tag in clash and (clash - {tag}) & have for clash in _CONFLICTS)


def _allow(tag: str, group: str, have: set[str], groups: set[str]) -> bool:
    words = {word for text in have for word in text.split()}
    if any(tag in clash and (clash - {tag}) & words for clash in _CONFLICTS):
        return False
    if group == "clothing":
        return not groups & {"clothing", "action", "situation"} and tag in {"dress", "shirt", "jacket", "shorts", "skirt", "sweater", "jeans"}
    if group == "action":
        return tag == "reading" and bool(have & {"library", "book", "bookshelf"}) and not groups & {"action", "situation"}
    if group == "expression":
        if tag in {"smile", "open mouth"} and {"smile", "open mouth"} & have:
            return "closed mouth" not in have
        return "expression" not in groups and tag in {"smile", "blush", "open mouth", "grin", "closed mouth"}
    if group == "scene":
        return bool(_SCENERY.search(tag)) and not re.search(r"\b(simple|white|black|monochrome|transparent) background", tag)
    if group == "object":
        if tag == "beachball":
            return {"ball", "beach"} <= words
        if tag.endswith(" ball") and not set(tag.split()[:-1]) <= words:
            return False
        return bool(_PROPS.get(tag, set()) & words or set(tag.split()) & (words - {"a", "the", "with", "in", "on", "of", "and", "to"}))
    return False


def _group(service, idx, tag):
    tid = idx.resolve(tag)
    if tid is None:
        return "unsorted"
    group = service.group_of(tid)
    return _GROUPS.get(tag, group) if group == "unsorted" else group


def rank(engine, state, names: list[str], *, total: int) -> list[dict]:
    """Raw lift as in EventMapIndex._rank. Group twins and respect every active Draft filter."""
    idx = engine.service.index()
    names = list(dict.fromkeys(t for t in names if 0 < len(t) <= 160))
    ranked = []
    for start in range(0, len(names), 160):
        counted = engine.chip_counts(state, names[start:start + 160])["counts"]
        for tag, hits in counted.items():
            if not hits:
                continue
            tid = idx.resolve(tag)
            global_hits = int(idx.obs_arr[tid])
            if not global_hits:
                continue
            lift = hits / total * idx.total_posts / global_hits
            ranked.append({"tag": tag, "count": hits, "share": round(hits / total, 6),
                           "lift": round(lift, 3), "group": _group(engine.service, idx, tag)})
    # Draft mix: support times log(lift), using the re-counted support.
    return sorted(ranked, key=lambda r: (-r["count"] * math.log(max(1e-9, r["lift"])), -r["count"], r["tag"]))


def _append(state: dict, tag: str) -> None:
    state["include"].append({"id": f"c{len(state['include']) + len(state['exclude']) + 1}", "text": tag, "exact": True})


def path(engine, state, depth: int, *, terms=(), limit=5, draw=False, cache=None, recent=None, prior=(), completed=()) -> list[dict]:
    """Narrow a private Draft. A sample may supply candidates but never their reported support."""
    current = deepcopy(state)
    service, idx = engine.service, engine.service.index()
    taken = {c["text"] for c in current["include"] + current["exclude"] if c["exact"]}
    have = set(terms) | {c["text"] for c in current["include"]}
    groups = {_group(service, idx, tag) for tag in have}
    levels = []
    for level in range(1, depth + 1):
        if len(current["include"]) >= 16:
            break
        key = tuple(sorted(taken))
        if cache is not None and key in cache:
            total, rows, sampled = cache[key]
        else:
            total = engine.count(current)
            if not total:
                break
            batch = engine.remaining_tags(current, sort="mix", limit=100)
            sampled = bool(batch["sampled"])
            choices = [row["tag"] for row in batch["items"] if row["tag"] not in taken and row["tag"] not in have
                       and row.get("group") not in {"cast", "body", "meta", "franchise", "adult"}
                       and idx.role.get(idx.resolve(row["tag"])) != "population" and not _conflict(row["tag"], have)]
            if draw:
                choices = [tag for tag in choices if _allow(tag, _group(service, idx, tag), have, groups)]
            rows = rank(engine, current, choices[:32], total=total)
            if not draw:
                # Don't pick an unrelated action over the user's own action. The full
                # counts remain available as hypotheses, not as requested conditions.
                rows = [r for r in rows if r["count"] < total and not (
                    r["group"] == "action" and ("action" in groups or "situation" in groups or
                                               any(" " in tag and idx.resolve(tag) is None for tag in have)))]
                rows.sort(key=lambda r: not _allow(r["tag"], r["group"], have, groups))
            if cache is not None:
                cache[key] = total, rows, sampled
        if not rows:
            break
        if recent is not None:
            used = recent.setdefault(key, set())
            if len(used) == len(rows):
                used.clear()
            fresh = [r for r in rows if r["tag"] not in used]
            if completed and level == depth:
                # The same set in a different order still selects the same Draft pool.
                prefix = [step["chosen"] for step in levels]
                fresh = [r for r in fresh if tuple(sorted([*prefix, r["tag"]])) not in completed] or fresh
            if prior and level == 1:
                fresh = [r for r in fresh if r["tag"] not in prior] or fresh
            options = fresh[:limit]
        else:
            options = rows[:limit]
        pick = options[0]
        if draw:
            weights = [r["count"] * math.log1p(max(.001, r["lift"])) for r in options]
            pick = random.choices(options, weights=weights)[0]
        tag = pick["tag"]
        if recent is not None:
            used.add(tag)
        check = engine.check("include", "*" + tag, state=current)
        if check["kind"] != "chip" or check["count_after"] != pick["count"]:
            break
        _append(current, check["text"])
        levels.append({"depth": level, "before": total, "chosen": tag, "after": pick["count"],
                       "lift": pick["lift"], "candidates": options, "shortlist_sampled": sampled})
        taken.add(tag)
        have.add(tag)
        groups.add(pick["group"])
    return levels


def draw(engine: Any, state: dict, count: int, terms: list[str], depth: int, prior=()) -> list[dict]:
    """Choose chips before drawing. A real post supplies the cast and anonymous appearance only.

    Reuse counts for shared prefixes and draw without replacement within identical final pools.
    Keep the original chip protection, so callers can still drop suggested details after preview.
    """
    from core import agent_explore
    from core.agent_compose import _COUNTED, _plain, _split, is_worn_colour
    cache, pools, recent = {}, {}, {}
    paths = []
    for i in range(count):
        steps = path(engine, state, depth, terms=terms, draw=True, cache=cache, recent=recent,
                     prior=prior if i == 0 else (), completed=pools)
        paths.append(steps)
        key = tuple(sorted(s["chosen"] for s in steps))
        pools.setdefault(key, []).append(i)
    rows = [{} for _ in paths]
    for selected, positions in pools.items():
        current = deepcopy(state)
        for tag in selected:
            _append(current, tag)
        chosen = {_plain(t) for t in selected}
        for i, post in zip(positions, agent_explore.rows_of(engine, current, len(positions))):
            protected = {_plain(t) for t in post["draft_protected"]}
            post["draft_protected"] = [t for t in post["draft_protected"] if _plain(t) not in chosen]
            post["general"] = ", ".join(t for t in _split(post["general"]) if _plain(t) in protected
                                         or _COUNTED.fullmatch(_plain(t)) or _EYES_HAIR.fullmatch(_plain(t))
                                         or is_worn_colour(t))
            post["_depths"] = paths[i]
            rows[i] = post
    return rows


def filter_boost(context: Any, omit: list[str]) -> None:
    """Extend E621's own hide list on this private CLI context only, before weighting."""
    from core.headless_prompt_boost_service import HeadlessPromptBoostService

    class DraftBoost(HeadlessPromptBoostService):
        def _refresh_e621_settings(self):
            super()._refresh_e621_settings()
            current = self._e621_settings.get("hidden_tags") or []
            hidden = [tag for tag in current if isinstance(tag, str)]
            self._e621_settings = {**self._e621_settings, "hidden_tags": list(dict.fromkeys([*hidden, *omit]))}

    context.headless_prompt_boost_service = DraftBoost(context)
