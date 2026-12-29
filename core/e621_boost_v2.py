"""Pack-backed Auto-Boost recommendation; no service, user-data or ban-loader IO."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
from functools import lru_cache
import copy
import json
import math
from pathlib import Path
import random
import re
from typing import Protocol, TypedDict
import zipfile

import numpy as np

from core.e621_boost_pack_format import CONTEXTS, MEMBERS, MISSING_ID, SCHEMA, decode_id_list, e_form, read_array
from core.event_map.policy import is_color_only, normalize
from core.tag_combo.noise import is_color_tag
from core.tag_combo.person import PERSON_GROUPS, person_group_of


class BannedLike(Protocol):
    def match(self, tag: str, *, dan_ancestors: Iterable[str] = (),
              e621_ancestors: Iterable[str] = ()) -> str | None: ...


class BoostItem(TypedDict):
    tag: str
    score: float
    cat: str
    src: str


class PoolItem(TypedDict):
    id: int
    tier: str
    tag: str
    score: float
    src: str
    banned: str | None


_NUMBER = r"-?\d+(?:\.\d+)?"
_NAI = re.compile(r"(" + _NUMBER + r")::|::")
_WEBUI = re.compile(r":" + _NUMBER + r"$")
_OPEN = {"(": ")", "[": "]", "{": "}"}
_PERSON_TAGS = frozenset(
    [str(i) + suffix for suffix in ("boy", "girl", "other") for i in (1,)]
    + [str(i) + suffix for suffix in ("boys", "girls", "others") for i in (2, 3, 4, 5)]
    + ["6+boys", "6+girls", "6+others"]
)
_BOYS = frozenset({"1boy", "2boys", "3boys", "4boys", "5boys", "6+boys", "multiple boys",
                   "male focus", "hetero", "yaoi"})
_GIRLS = frozenset({"1girl", "2girls", "3girls", "4girls", "5girls", "6+girls", "multiple girls",
                    "female focus", "hetero", "yuri", "futanari"})
_FURRY = frozenset({"furry", "furry female", "furry male", "anthro", "animal nose", "snout", "body fur", "kemono"})
_E_CLASSES = ("solo", "duo_mf", "duo_ff", "duo_mm", "group")
_E_CLASS = {"1girl_solo": 0, "1boy_solo": 0, "1girl_1boy": 1, "2girls": 2, "2boys": 3,
            "1girl_multiple_boys": 4, "1boy_multiple_girls": 4, "multiple_girls": 4, "multiple_boys": 4,
            "multiple_girls_multiple_boys": 4}
_PROMPT_CLASS = {group: _E_CLASSES[cls] for group, cls in _E_CLASS.items()}
# 입력이 뜻을 직접 부정하는 후보 - 통계(반대 관계)가 못 잡는 짝을 사람이 검토해 적는다(12-14 품질 분석의 두 반례).
# 'eyebrows hidden by hair' 는 e621 대응 키가 없어 반대 관계 계산에 못 들고, 'no eyebrows' 는 solo 의 반대 목록에 없다.
# 정규화한 이름끼리 맞춘다(부분 문자열 아님). 양쪽 다 막는다 - 입력이 어느 쪽이든 반대쪽을 넣지 않는다.
_EXPLICIT_CONFLICTS = (
    ("eyebrows hidden by hair", "eyebrow through hair"),
    ("no eyebrows", "eyebrow through hair"),
    ("no eyebrows", "eyebrows"),
)
_CONFLICTS: dict[str, frozenset[str]] = {}
for _left, _right in _EXPLICIT_CONFLICTS:
    _CONFLICTS[_left] = _CONFLICTS.get(_left, frozenset()) | {_right}
    _CONFLICTS[_right] = _CONFLICTS.get(_right, frozenset()) | {_left}
del _left, _right


# The combo matcher carries the feature-removal color.txt vocabulary, including
# prints and stripes. E621 also spells two-tone as two_tone and uses its own
# names for markings, shading and patterns. Match words so "covered" survives.
_E621_COLOR_OR_PATTERN = re.compile(
    r"\b(?:gray|blond|amber|tan|rgb|colou?rs?|colou?red|multicoloured|monotone|monochrome|"
    r"(?:two|three|multi)[ -]toned?|iridescent|countershade|countershading|"
    r"patterns?|patterned|camo|floral|polka[ -]dot(?:s|ted)?|stripes?|spotted|speckled|mottled|"
    r"markings?|pawprint|checkerboard|gingham|tartan|pinstriped)\b"
    r"|^(?:light|lighter|darker|pale)[ -]"
    r"(?:skin|skinned|body|hair|fur|ears|tail|face|nose|belly|breasts|balls|areolae)\b"
)
# Reviewed E621 names that imply a specific color or design without a color word.
# Keep these exact: a heart gesture and a flag held in the hand are still useful.
_E621_DESIGNS = frozenset({
    "highlights (coloring)", "dipstick antennae", "dipstick ears", "dipstick horn", "dipstick tail",
    "ringed tail", "tighty whities", "flag clothing", "flag design", "flag swimwear", "pokeball clothing",
    "heart boxers", "heart clothing", "heart diaper", "heart shirt", "heart topwear", "heart underwear",
    "star clothing", "starry diaper", "pentagram harness", "childish panties", "childish underwear",
    "geometric background", "psychedelic background", "dotted background",
})
_NON_COLOR_NAMES = frozenset({
    "black eye (injury)", "black hole", "red panda", "red fox", "dark elf", "dark room",
    "gold (metal)", "silver (metal)", "orange (fruit)", "strawberry", "tan line", "tan lines",
    "hand print on butt", "mole (marking)", "colored pencil", "color wheel", "game boy color",
})


@lru_cache(maxsize=16384)
def is_color_or_pattern(name: str) -> bool:
    """Only for proposed additions, before either engine spends a selection slot."""
    tag = normalize(name)
    if tag in _NON_COLOR_NAMES:
        return False
    return (tag in _E621_DESIGNS or is_color_tag(tag) or is_color_only(tag)
            or bool(_E621_COLOR_OR_PATTERN.search(tag)))


def split_prompt_tags(items: Iterable[str]) -> list[tuple[str, float]]:
    """Remove NAI markers, then recursively split complete bracket wrappers.

    Character weights preserve NAI scope even inside a WEBUI wrapper. Unclosed
    brackets make all brackets in the current substring literal; commas split it.
    """
    text = ", ".join(items)
    chunks, weights, stack, at = [], [], [1.0], 0
    for match in _NAI.finditer(text):
        chunk = text[at:match.start()]
        chunks.append(chunk)
        weights.extend([stack[-1]] * len(chunk))
        if match.group(1) is not None:
            stack.append(stack[-1] * float(match.group(1)))
        elif len(stack) > 1:
            stack.pop()
        at = match.end()
    chunks.append(text[at:])
    weights.extend([stack[-1]] * (len(text) - at))
    text = "".join(chunks)
    result = []

    def split(lo, hi, multiplier):
        opened, commas, pairs = [], [], {}
        for i in range(lo, hi):
            char = text[i]
            if char in _OPEN:
                opened.append(i)
            elif opened and char == _OPEN[text[opened[-1]]]:
                pairs[opened.pop()] = i
            elif char == "," and not opened:
                commas.append(i)
        literal = bool(opened)
        if literal:
            commas = [i for i in range(lo, hi) if text[i] == ","]
        start = lo
        for stop in [*commas, hi]:
            left, right = start, stop
            start = stop + 1
            while left < right and text[left].isspace():
                left += 1
            while right > left and text[right - 1].isspace():
                right -= 1
            if left == right:
                continue
            if not literal and pairs.get(left) == right - 1:
                inner_end, factor = right - 1, 1.0
                if text[left] == "(":
                    match = _WEBUI.search(text, left + 1, inner_end)
                    if match is not None:
                        factor = float(text[match.start() + 1:inner_end])
                        inner_end = match.start()
                split(left + 1, inner_end, multiplier * factor)
            else:
                result.append((text[left:right], weights[left] * multiplier))

    split(0, len(text), 1.0)
    return result


class _IdRows:
    """Immutable wire bytes plus a bounded cache of compact, validated rows."""

    def __init__(self, payload, offsets, count, bound):
        _check_offsets(offsets, count, len(payload))
        self.payload, self.offsets, self.bound = payload, offsets, bound
        self.cache = OrderedDict()

    def __getitem__(self, row):
        if row in self.cache:
            self.cache.move_to_end(row)
            return self.cache[row]
        values = decode_id_list(self.payload, self.offsets, row)
        if values and values[-1] >= self.bound:
            raise ValueError("id-list value outside vocabulary")
        array = np.asarray(values, dtype="<u4")
        array.flags.writeable = False
        self.cache[row] = array
        if len(self.cache) > 1024:
            self.cache.popitem(last=False)
        return array


def _check_offsets(offsets, rows, size):
    if (len(offsets) != rows + 1 or offsets[0] != 0 or offsets[-1] != size
            or np.any(offsets[1:] < offsets[:-1])):
        raise ValueError("invalid row offsets")


def _overlap(row, ids):
    if not len(row) or not len(ids):
        return None
    positions = np.searchsorted(row, ids)
    valid = positions < len(row)
    matches = ids[valid][row[positions[valid]] == ids[valid]]
    return int(matches[0]) if len(matches) else None


def _drop(item, reason):
    return {"tag": item["tag"], "score": item["score"], "cat": item["tier"], "reason": reason}


def select_candidates(pool: list[PoolItem], *, max_shared: int, max_e621: int, mode: str,
                      seed: int | None, pack: E621BoostV2, context: str = "solo") -> tuple[list[PoolItem], list[dict]]:
    """Select without changing the pool or filtering its ban verdicts (evaluation API)."""
    if context not in CONTEXTS:
        raise ValueError("invalid prompt context")
    rng = random.Random(seed)
    picked, dropped = [], []
    for tier, cap in (("shared", max_shared), ("e621", max_e621)):
        names = pack.dan_tags if tier == "shared" else pack.e_tags
        ordered = sorted((p for p in pool if p["tier"] == tier), key=lambda p: (-p["score"], names[p["id"]]))
        cap = max(0, cap)
        if mode == "confused":
            head = ordered[:2 * cap]
            # log(u)/score has the same descending order as u**(1/score), without underflow.
            keys = [(math.log(max(rng.random(), float.fromhex("0x1p-1074"))) / p["score"], i, p)
                    for i, p in enumerate(head)]
            ordered = [p for _, _, p in sorted(keys, key=lambda k: (-k[0], k[1]))] + ordered[2 * cap:]
        accepted = []
        ancestors = pack.dan_anc if tier == "shared" else pack.e_anc
        for candidate in ordered:
            if len(accepted) >= cap:
                break
            cid, reason = candidate["id"], None
            shared = accepted if tier == "shared" else picked
            for previous in shared:
                pid = previous["id"]
                opposed = pid in (pack.a_opp[context][cid] if tier == "shared" else pack.b_opp[context][cid])
                if opposed or (tier == "shared" and cid in pack.a_opp[context][pid]):
                    reason = "opposes_pick:" + previous["tag"]
                    break
            if reason is None and tier == "e621":
                for previous in picked:
                    key = int(pack.arrays["dan_key"][previous["id"]])
                    if key != MISSING_ID and cid in pack.e_anc[key]:
                        reason = "ancestor_of:" + previous["tag"]
                        break
            if reason is None:
                for previous in accepted:
                    if cid in ancestors[previous["id"]]:
                        reason = "ancestor_of:" + previous["tag"]
                        break
            if reason is None and tier == "e621":
                for previous in accepted:
                    if previous["id"] in pack.b_dup[cid]:
                        reason = "duplicate_of:" + previous["tag"]
                        break
            if reason is not None:
                dropped.append(_drop(candidate, reason))
                continue
            descendants = ancestors[cid]
            for previous in accepted[:]:
                if previous["id"] in descendants:
                    accepted.remove(previous)
                    dropped.append(_drop(previous, "ancestor_of:" + candidate["tag"]))
            accepted.append(candidate)
        picked.extend(accepted)
    return picked, dropped


class E621BoostV2:
    def __init__(self, data_dir: Path):
        # Explicit pack paths also support limited-build smoke runs and offline evaluation.
        path = Path(data_dir)
        self.path = path if path.suffix == ".pack" else path / "e621_boost_v2.pack"
        self.status = "unloaded"
        self._debug = {"pool": [], "dropped": [], "inputs": [], "context": "solo"}

    def _load(self):
        with zipfile.ZipFile(self.path) as archive:
            if set(archive.namelist()) != set(MEMBERS) or len(archive.namelist()) != len(MEMBERS):
                raise ValueError("invalid pack members")
            self.meta = json.loads(archive.read("meta.json"))
            if self.meta["schema"] != SCHEMA:
                raise ValueError("unknown schema")
            if (self.meta.get("dan_groups") != list(PERSON_GROUPS)
                    or self.meta.get("e_classes") != list(_E_CLASSES)):
                raise ValueError("invalid population bit order")
            if self.meta.get("contexts") != list(CONTEXTS):
                raise ValueError("invalid contexts")
            for name in ("base_e", "base_human"):
                value = self.meta[name]
                if not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
                    raise ValueError("invalid base share")
            for prefix in ("dan", "e"):
                names = json.loads(archive.read(prefix + "_tags.json"))
                if (not isinstance(names, list) or any(not isinstance(n, str) or not n for n in names)
                        or names != sorted(set(names))):
                    raise ValueError("invalid vocabulary")
                if len(names) != self.meta["counts"][prefix + "_tags"]:
                    raise ValueError("vocabulary count mismatch")
                setattr(self, prefix + "_tags", names)
                setattr(self, prefix + "_ids", {n: i for i, n in enumerate(names)})
            nd, ne = len(self.dan_tags), len(self.e_tags)
            self.arrays = {}
            shapes = {"dan_posts": (nd,), "dan_shares": (nd, 3), "dan_flags": (nd,), "dan_key": (nd,),
                      "e_shares": (ne, 4), "e_flags": (ne,), "dan_popveto": (nd,), "e_popveto": (ne,),
                      "dan_popveto_futa": (nd,), "e_popveto_futa": (ne,),
                      "dan_gender_futa": (nd, 2), "e_gender_futa": (ne, 2)}
            for name in MEMBERS:
                stem, kind = name.rsplit(".", 1)
                if kind in ("u32", "u16", "u8", "f32"):
                    self.arrays[stem] = read_array(archive.read(name), kind, shapes.get(stem))
            a = self.arrays
            if np.any((a["dan_key"] != MISSING_ID) & (a["dan_key"] >= ne)):
                raise ValueError("invalid Danbooru key")
            if any(np.any(a[n] > 10000) for n in ("dan_shares", "e_shares",
                                                 "dan_gender_futa", "e_gender_futa")):
                raise ValueError("invalid quantized share")
            if any(np.any(a["dan_popveto" + suffix] >= 1 << len(PERSON_GROUPS))
                   or np.any(a["e_popveto" + suffix] >= 32) for suffix in ("", "_futa")):
                raise ValueError("invalid population bits")
            for prefix, bound, flags, bit in (("a", nd, a["dan_flags"], 8), ("b", ne, a["e_flags"], 1)):
                ids, scores = a[prefix + "_ids"], a[prefix + "_scores"]
                _check_offsets(a[prefix + "_offsets"], nd, len(ids))
                if len(ids) != len(scores) or np.any(ids >= bound):
                    raise ValueError("invalid candidates")
                if np.any(flags[ids] & bit == 0) or np.any(~np.isfinite(scores)) or np.any(scores <= 0):
                    raise ValueError("invalid candidate flags or scores")
            for prefix, count, bound in (("dan_anc", nd, nd), ("e_anc", ne, ne),
                                         ("b_dup", ne, ne)):
                offsets = read_array(archive.read(prefix + ".idx"), "u32")
                setattr(self, prefix, _IdRows(archive.read(prefix + ".bin"), offsets, count, bound))
            for tier, count in (("a", nd), ("b", ne)):
                rows = {}
                for context in CONTEXTS:
                    prefix = tier + "_opp." + context
                    offsets = read_array(archive.read(prefix + ".idx"), "u32")
                    rows[context] = _IdRows(archive.read(prefix + ".bin"), offsets, count, nd)
                setattr(self, tier + "_opp", rows)
            # Like every other id list, b_dup rows are validated when first decoded (_IdRows bound check).
            # An eager decode of all rows cost ~100 ms of the 400 ms cold-start budget (supervisor review 2026-10-19).

    def last_debug(self) -> dict:
        return copy.deepcopy(self._debug)

    def debug_summary(self, limit: int = 30) -> dict:
        """Cheap per-call view for the service: the context and the top `limit` dropped items by score.

        `last_debug()` deep-copies the whole pool and drop list (~1,000 dicts); calling it on every generation cost
        several ms of the 15 ms warm budget (supervisor review 2026-10-19).
        """
        dropped = sorted(self._debug["dropped"], key=lambda item: (-item["score"], item["tag"]))[:limit]
        return {"context": self._debug.get("context", "solo"), "adult_gate": self._debug.get("adult_gate"),
                "dropped": [dict(item) for item in dropped]}

    def recommend(self, items: list[str], *, banned: BannedLike, max_shared: int = 6, max_e621: int = 3,
                  mode: str = "stable", seed: int | None = None, hidden: Iterable[str] = (),
                  rating: str | None = None, present: Iterable[str] = ()) -> list[BoostItem]:
        """`rating` = the source row's rating (g/s/q/e) when known. The product (service) passes max_shared=0:
        shared tags are pivots only and are never output (SRS §18.1).

        `present` = tags already in the prompt that are **not evidence** (e.g. Variable Prompt additions): they only
        block candidates (in_prompt · explicit conflicts), never generate them (12-14 quality analysis)."""
        self._debug = {"pool": [], "dropped": [], "inputs": [], "context": "solo"}
        literals = {normalize(n) for n, _ in split_prompt_tags(items)}
        context = _PROMPT_CLASS.get(person_group_of(literals), "solo")
        context += "_futa" if "futanari" in literals else ""
        self._debug["context"] = context
        if self.status == "unloaded":
            try:
                self._load()
                self.status = "available"
            except FileNotFoundError:
                self.status = "missing"
            except Exception:
                self.status = "invalid"
        if self.status != "available":
            return []
        try:
            return self._recommend(items, banned, max_shared, max_e621, mode, seed, hidden, rating, present)
        except (ValueError, IndexError, zipfile.BadZipFile):
            # Malformed lazily decoded rows mean a corrupt pack: stop using it. Never leak partial recommendations.
            self.status = "invalid"
            self._debug = {"pool": [], "dropped": [], "inputs": [], "context": context}
            return []
        except Exception as exc:
            # Any other failure affects this call only; the pack stays usable (supervisor review 2026-10-19:
            # flipping to "invalid" here silently moved the whole session to the legacy fallback).
            self._debug = {"pool": [], "dropped": [], "inputs": [], "context": context, "error": type(exc).__name__}
            return []

    def _resolve(self, raw):
        literal = normalize(raw)
        did = next((self.dan_ids[n] for n in (raw, raw.lower(), literal) if n in self.dan_ids), None)
        eid = self.e_ids.get(e_form(raw)) if did is None else None
        return literal, ("dan", did) if did is not None else ("e", eid) if eid is not None else ("literal", literal)

    def _recommend(self, items, banned, max_shared, max_e621, mode, seed, hidden, rating=None, present=()):
        a = self.arrays
        resolved, literals, affirmed = {}, set(), set()
        for raw, weight in split_prompt_tags(items):
            literal, key = self._resolve(raw)
            literals.add(literal)
            if weight > 0:
                affirmed.add(literal)
            # Duplicate spellings are one source; any positive occurrence enables it.
            resolved[key] = max(resolved.get(key, -math.inf), weight)
        direct_d = {value for (kind, value) in resolved if kind == "dan"}
        prompt_d = direct_d.copy()
        prompt_e = {value for (kind, value) in resolved if kind == "e"}
        blocked = set(literals)   # in_prompt - 근거 + 근거 아닌 '이미 있는' 태그
        present_d = set()         # 근거 아닌 '이미 있는' 태그도 겹침 · 반대 검사에는 든다(만들지는 않는다)
        for raw, weight in split_prompt_tags(list(present)):
            literal, (kind, value) = self._resolve(raw)
            blocked.add(literal)
            if weight > 0:
                affirmed.add(literal)
            if kind == "dan":
                present_d.add(value)
            elif kind == "e":
                prompt_e.add(value)
        prompt_d |= present_d
        for did in tuple(prompt_d):
            prompt_d.update(map(int, self.dan_anc[did]))
            key = int(a["dan_key"][did])
            if key != MISSING_ID:
                prompt_e.add(key)
        for eid in tuple(prompt_e):
            prompt_e.update(map(int, self.e_anc[eid]))
        anchors = np.asarray(sorted(i for i in direct_d | present_d if a["dan_flags"][i] & 16), dtype="<u4")
        # SRS §18.2: the adult gate is closed for g/s source rows; q/e (and unknown) rows keep the tag-based rule.
        row_rating = str(rating or "").strip().lower()[:1]
        if row_rating in ("g", "s"):
            adult, self._debug["adult_gate"] = False, "closed:rating_" + row_rating
        else:
            adult = any(a["dan_posts"][i] >= 1000 and a["dan_shares"][i, 0] >= round(.6 * 10000)
                        for i in direct_d)
            self._debug["adult_gate"] = ("open" if adult else "closed") + ":tags"
        boy, girl, furry = bool(literals & _BOYS), bool(literals & _GIRLS), bool(literals & _FURRY)
        context = self._debug["context"]
        suffix = "_futa" if "futanari" in literals else ""
        group = person_group_of(literals)
        dan_bit = 0 if group == "other" else 1 << PERSON_GROUPS.index(group)
        e_bit = 1 << _E_CLASS[group] if group in _E_CLASS else 0
        candidates = {}
        for (kind, did), weight in resolved.items():
            if kind != "dan" or weight <= 0:
                continue
            flags = a["dan_flags"][did]
            if not flags & 6:
                continue
            self._debug["inputs"].append(self.dan_tags[did])
            for prefix, tier, bit in (("a", "shared", 2), ("b", "e621", 4)):
                if not flags & bit:
                    continue
                lo, hi = a[prefix + "_offsets"][did:did + 2]
                for cid, score in zip(a[prefix + "_ids"][lo:hi], a[prefix + "_scores"][lo:hi]):
                    contributions = candidates.setdefault((tier, int(cid)), {})
                    contributions[did] = float(score)
        hidden = {normalize(n) for n in hidden}
        pool, dropped = self._debug["pool"], self._debug["dropped"]
        for (tier, cid), contributions in candidates.items():
            shared = tier == "shared"
            name = self.dan_tags[cid] if shared else self.e_tags[cid]
            if is_color_or_pattern(name):
                continue
            tag = name if shared else name.replace("_", " ")
            src = sorted(contributions, key=lambda i: (-contributions[i], self.dan_tags[i]))[:3]
            item = PoolItem(id=cid, tier=tier, tag=tag, score=math.fsum(contributions.values()),
                            src=", ".join(self.dan_tags[i] for i in src), banned=None)
            key = int(a["dan_key"][cid]) if shared else cid
            reason, literal = None, normalize(name)
            shares = a["dan_shares"][cid] if shared else a["e_shares"][cid]
            gender = (a["dan_gender_futa" if shared else "e_gender_futa"][cid]
                      if suffix else shares[1:3])
            if (shared and cid in prompt_d) or key in prompt_e or literal in blocked:
                reason = "in_prompt"
            elif literal in _CONFLICTS and _CONFLICTS[literal] & affirmed:   # 후보 수천 개 - 사전에 있는 이름만 본다
                reason = "conflicts:" + min(_CONFLICTS[literal] & affirmed)
            elif literal in hidden:
                reason = "hidden"
            elif literal in _PERSON_TAGS:
                reason = "person"
            elif shared and len(contributions) < 2:
                reason = "single_source"
            elif not adult and shares[0] >= round(
                    (.6 if shared else self.meta["base_e"] + (1 - self.meta["base_e"]) * .5) * 10000):
                reason = "adult"
            elif shared:
                if not boy and gender[0] >= round(.9 * 10000):
                    reason = "needs_male"
                elif not girl and gender[1] >= round(.9 * 10000):
                    reason = "needs_female"
            else:
                if girl and gender[1] < round(.2 * 10000):
                    reason = "female_absent"
                elif not boy and gender[0] >= round(.9 * 10000) and gender[1] < round(.5 * 10000):
                    reason = "needs_male"
                elif boy and not girl and gender[0] < round(.2 * 10000):
                    reason = "male_absent"
            if reason is None and not shared and not furry and shares[3] < round(self.meta["base_human"] * 10000):
                reason = "non_human"
            if reason is None:
                opposed = _overlap((self.a_opp if shared else self.b_opp)[context][cid], anchors)
                if opposed is not None:
                    reason = "opposes:" + self.dan_tags[opposed]
            if reason is None:
                veto = (a["dan_popveto" + suffix][cid] & dan_bit if shared
                        else a["e_popveto" + suffix][cid] & e_bit)
                if veto:
                    reason = "population:" + group
            if reason is not None:
                dropped.append(_drop(item, reason))
                continue
            dan_anc = (self.dan_tags[i] for i in self.dan_anc[cid]) if shared else ()
            e_anc = (self.e_tags[i] for i in self.e_anc[key]) if key != MISSING_ID else ()
            item["banned"] = banned.match(tag, dan_ancestors=dan_anc, e621_ancestors=e_anc)
            pool.append(item)
            if item["banned"] is not None:
                dropped.append(_drop(item, "banned:" + item["banned"]))
        selected, selection_drops = select_candidates(
            [p for p in pool if p["banned"] is None], max_shared=max_shared, max_e621=max_e621,
            mode=mode, seed=seed, pack=self, context=context)
        dropped.extend(selection_drops)
        return [BoostItem(tag=p["tag"], score=p["score"], cat=p["tier"], src=p["src"]) for p in selected]
