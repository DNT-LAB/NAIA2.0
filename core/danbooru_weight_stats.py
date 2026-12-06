"""Read-only, process-wide Danbooru frequency table; no archive dependencies."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import math
from pathlib import Path
import re
import threading

import numpy as np

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
STATS_PATH = DATA_DIR / "danbooru_tag_weight_stats.npz"
LEGACY_PATH = DATA_DIR / "danbooru_tag_counts_by_rating.json"
RATINGS = ("g", "s", "q", "e")
PERSONS = ("girls", "boys", "mixed", "other")
GIRLS = frozenset({"1girl", "2girls", "3girls", "4girls", "5girls", "6+girls", "multiple girls"})
BOYS = frozenset({"1boy", "2boys", "3boys", "4boys", "5boys", "6+boys", "multiple boys"})
PERSON_TAGS = GIRLS | BOYS | {"1other", "2others", "3others", "4others", "5others", "6+others"}
QUALITY = frozenset((
    "masterpiece,best quality,high quality,good quality,normal quality,low quality,worst quality,"
    "amazing quality,very aesthetic,aesthetic,displeasing,very displeasing,absurdres,highres,newest,"
    "recent,mid,early,old,oldest,sensitive,nsfw,explicit,questionable,general,safe"
).split(","))
_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_NAI = re.compile(rf"^{_NUMBER}\s*::(.*?)\s*::$", re.S)
_WEBUI = re.compile(rf"^\((.*):\s*{_NUMBER}\s*\)$", re.S)
_lock = threading.Lock()
_table = None


def strip_weight_syntax(raw: str) -> str:
    text = raw.strip()
    while text:
        match = _NAI.fullmatch(text) or _WEBUI.fullmatch(text)
        if match:
            text = match[1].strip()
        elif (text.startswith("{") and text.endswith("}")) or (text.startswith("[") and text.endswith("]")):
            text = text[1:-1].strip()
        else:
            break
    return text


@dataclass
class Stats:
    tags: list[str]
    counts: np.ndarray
    cell_totals: np.ndarray
    aliases: dict[str, str] = field(default_factory=dict)
    source: str = "none"

    def __post_init__(self):
        self.index = {tag: i for i, tag in enumerate(self.tags)}
        self.persons = self.counts.shape[1] == 16
        self.rating_counts = self.counts.reshape(-1, 4, 4).sum(axis=2) if self.persons else self.counts
        self.rating_totals = self.cell_totals.reshape(4, 4).sum(axis=1) if self.persons else self.cell_totals
        totals = self.counts.sum(axis=1)
        self.global_idfs = -np.log2(np.maximum(totals, 1) / max(int(self.cell_totals.sum()), 1))

    def normalize_tag(self, raw: str) -> str:
        text = strip_weight_syntax(raw).lower()
        text = re.sub(r"^artist:\s*", "", text).replace(r"\(", "(").replace(r"\)", ")")
        text = " ".join(text.split())
        if text in self.index:  # Preserve archive emoticons such as ^_^.
            return text
        text = " ".join(text.replace("_", " ").split())
        return text if text in self.index else self.aliases.get(text, text)

    def reason(self, tag: str) -> str:
        # Artist tags are style choices, not content: never reweight them by rarity.
        if re.match(r"^artist:", strip_weight_syntax(tag).strip().lower()):
            return "artist"
        key = self.normalize_tag(tag)
        if key in QUALITY or re.fullmatch(r"year \d{4}", key):
            return "quality"
        if key in PERSON_TAGS:
            return "person"
        return "ok" if key in self.index else "missing"

    def lookup(self, tag: str):
        index = self.index.get(self.normalize_tag(tag))
        return None if index is None else self.counts[index]

    def idf(self, key: str, rating: int, person: int, mode: str, alpha: float) -> float:
        index = self.index[key]
        global_idf = float(self.global_idfs[index])
        if mode == "off":
            return global_idf
        count, total = int(self.rating_counts[index, rating]), int(self.rating_totals[rating])
        # Legacy rating-only behaviour uses any nonzero count; sparse 16-cell data requires three posts.
        minimum = 3 if self.persons else 1
        conditional = -math.log2(count / total) if count >= minimum and total else global_idf
        if self.persons and mode == "rating_person":
            cell = rating * 4 + person
            count, total = int(self.counts[index, cell]), int(self.cell_totals[cell])
            if count >= 3 and total:
                conditional = -math.log2(count / total)
        return global_idf + alpha * (conditional - global_idf)

    def info(self) -> dict:
        return {"source": self.source, "tags": len(self.tags), "persons": self.persons}


def _load() -> Stats:
    try:
        with np.load(STATS_PATH, allow_pickle=False) as data:
            tags, counts, totals = data["tags"], data["counts"], data["cell_totals"]
            meta = json.loads(str(data["meta"].item()))
            if (meta.get("schema") != "naia-danbooru-weight-stats-v1" or tags.ndim != 1
                    or tags.dtype.kind != "U" or counts.shape != (len(tags), 16)
                    or counts.dtype != np.uint32 or totals.shape != (16,) or totals.dtype != np.uint64
                    or len(set(tags)) != len(tags) or np.any(counts > totals)):
                raise ValueError("invalid stats schema")
            source, target = data["alias_from"], data["alias_to"]
            if source.ndim != 1 or source.shape != target.shape or source.dtype.kind != "U" or target.dtype.kind != "U":
                raise ValueError("invalid aliases")
            keys = set(tags)
            aliases = {str(a): str(b) for a, b in zip(source, target) if a not in keys and b in keys}
            return Stats(tags.tolist(), counts, totals, aliases, "npz")
    except Exception:
        pass
    try:
        payload = json.loads(LEGACY_PATH.read_text(encoding="utf-8"))
        rows = {str(k).lower(): v for k, v in payload.items() if k != "_meta" and isinstance(v, list)
                and len(v) == 4 and all(isinstance(n, (int, float)) and math.isfinite(n) and n >= 0 for n in v)}
        if not rows:
            raise ValueError("empty legacy table")
        counts = np.array(list(rows.values()), dtype=np.uint64)
        totals = payload.get("_meta", {}).get("total_posts")
        # Bare historical dictionaries have no post totals; column maxima are a conservative denominator.
        totals = np.array(totals if totals is not None else counts.max(axis=0), dtype=np.uint64)
        if totals.shape != (4,):
            raise ValueError("invalid legacy totals")
        return Stats(list(rows), counts, totals, source="legacy_json")
    except Exception:
        logging.getLogger(__name__).warning("Danbooru Auto-Weight: no usable stats table; weighting disabled")
        return Stats([], np.zeros((0, 4), dtype=np.uint32), np.zeros(4, dtype=np.uint64))


def get_stats() -> Stats:
    global _table
    if _table is None:
        with _lock:
            if _table is None:
                _table = _load()
    return _table


def normalize_tag(raw: str) -> str:
    return get_stats().normalize_tag(raw)


def lookup(tag: str):
    return get_stats().lookup(tag)


def reason(tag: str) -> str:
    return get_stats().reason(tag)


def person_group(tags) -> int:
    keys = {normalize_tag(tag) for tag in tags}
    girl, boy = bool(keys & GIRLS), bool(keys & BOYS)
    return 2 if girl and boy else 0 if girl else 1 if boy else 3
