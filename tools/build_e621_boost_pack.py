"""Offline, exact, block-sparse builder for the E621 Auto-Boost v2 contract.

No product settings, user data, or ban lists are read. Only the CLI performs IO.
Corpus matrices are caller-owned; build releases each derived transpose/product
before entering the next stage. Timings belong to the report, never pack bytes.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass, field
import gc
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sys
import time
import zipfile

import numpy as np
from scipy import sparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.e621_boost_pack_format import (
    ATTIRE_SCORE_FACTOR, CONTEXTS, MEMBERS, MISSING_ID, SCHEMA, e_form, encode_id_lists,
)
from core.event_map.policy import normalize
from core.tag_combo.person import PERSON_GROUPS

E_CLASSES = ("solo", "duo_mf", "duo_ff", "duo_mm", "group")
D_CLASS = {"1girl_solo": 0, "1boy_solo": 0, "1girl_1boy": 1, "2girls": 2, "2boys": 3,
           "1girl_multiple_boys": 4, "1boy_multiple_girls": 4, "multiple_girls": 4, "multiple_boys": 4,
           "multiple_girls_multiple_boys": 4}
E_PAIRINGS = {"duo_mf": "male/female", "duo_ff": "female/female", "duo_mm": "male/male"}
QUALITY_SAMPLE = frozenset({"bow_ribbon", "bow_(feature)", "bow_accessory", "male_pov", "penetrating_pov",
                            "human_pov", "oral_penetration", "penis_in_mouth"})


@dataclass(frozen=True)
class BuildParams:
    input_min_posts: int = 200
    input_max_posts: int = 2_500_000
    strong_support: int = 50
    strong_lift: float = 2.0
    k_a: int = 48
    b_support: int = 100
    b_lift: float = 20.0
    b_probability: float = 0.05
    b_max_share: float = 0.05
    b_max_children: int = 20
    k_b: int = 24
    transfer_min: float = 0.25
    transfer_common_support: int = 20
    neighbor_min_support: int = 3
    anchor_min_posts: int = 1000
    opposition_expected: float = 20.0
    opposition_rho: float = 0.35
    population_expected: float = 20.0
    population_rho: float = 0.35
    dup_max_conditional: float = 0.8
    dup_min_conditional: float = 0.5
    opposition_cap: int = 2048
    max_pack_bytes: int = 12_000_000
    reduction_order: tuple[tuple[str, int], ...] = (
        ("opposition_cap", 1024), ("opposition_cap", 512), ("k_b", 16), ("k_a", 32),
    )
    block_rows: int = 256
    memory_budget_bytes: int = 24_000_000_000
    stats_post_rows: int = 100_000
    limit_inputs: int | None = None
    pool_seed: int = 20261019
    pool_rows: int = 500_000
    pool_sample: int = 30

    def __post_init__(self):
        for name in ("block_rows", "stats_post_rows", "max_pack_bytes", "memory_budget_bytes"):
            if getattr(self, name) <= 0:
                raise ValueError(name + " must be positive")
        if self.limit_inputs is not None and self.limit_inputs <= 0:
            raise ValueError("limit_inputs must be positive")


@dataclass
class Corpus:
    matrix: sparse.csr_matrix
    ratings: np.ndarray
    solo: np.ndarray
    names: list[str]
    posts: np.ndarray | None = None
    boy: np.ndarray | None = None
    girl: np.ndarray | None = None
    population: np.ndarray | None = None
    rating_names: tuple[str, ...] = ("g", "s", "q", "e")
    groups: np.ndarray | None = None

    def __post_init__(self):
        if not sparse.isspmatrix_csr(self.matrix) or self.matrix.dtype != np.int32:
            raise ValueError("Corpus requires a post x tag int32 CSR")
        n, tags = self.matrix.shape
        if tags != len(self.names) or len(set(self.names)) != tags:
            raise ValueError("invalid corpus names")
        self.ratings = np.asarray(self.ratings, dtype=np.uint8)
        self.solo = np.asarray(self.solo, dtype=bool)
        if len(self.ratings) != n or len(self.solo) != n:
            raise ValueError("invalid post attributes")
        if n and int(self.ratings.max()) >= len(self.rating_names):
            raise ValueError("unknown rating index")
        if self.posts is None:
            self.posts = np.asarray(self.matrix.sum(axis=0)).ravel().astype(np.int64)
        else:
            self.posts = np.asarray(self.posts, dtype=np.int64)
        for attr, length in (("boy", n), ("girl", n), ("population", tags)):
            value = getattr(self, attr)
            setattr(self, attr, np.zeros(length, dtype=bool) if value is None else np.asarray(value, dtype=bool))
        if len(self.posts) != tags or any(len(getattr(self, a)) != n for a in ("boy", "girl")):
            raise ValueError("invalid corpus counts or flags")
        if len(self.population) != tags:
            raise ValueError("invalid population flags")
        self.groups = (np.full(n, PERSON_GROUPS.index("other"), dtype=np.int8) if self.groups is None
                       else np.asarray(self.groups, dtype=np.int8))
        if self.groups.shape != (n,) or np.any((self.groups < 0) | (self.groups >= len(PERSON_GROUPS))):
            raise ValueError("invalid population groups")


@dataclass
class MetaTables:
    danbooru_tags: dict[str, int]
    danbooru_implications: list[dict]
    e621_tags: dict[str, int]
    e621_relations: list[dict]
    source_hashes: dict[str, str] = field(default_factory=dict)
    prompts: list[list[str]] = field(default_factory=list)
    prompt_rows: list[int] = field(default_factory=list)
    pool_sha256: str | None = None


@dataclass
class PackData:
    meta: dict
    arrays: dict[str, np.ndarray]
    dan_tags: list[str]
    e_tags: list[str]
    a: list[list[tuple[int, float]]]
    b: list[list[tuple[int, float]]]
    dan_anc: list[list[int]]
    e_anc: list[list[int]]
    a_opp: dict[str, list[list[int]]]  # Context -> deficit order, needed for size reductions.
    b_opp: dict[str, list[list[int]]]
    report: dict
    b_dup: list[list[int]]


def load_danbooru(path: Path) -> Corpus:
    from core.event_map.index import EventMapIndex

    index = EventMapIndex(path)
    try:
        n = index.total_posts
        # rid zero and deleted/empty records are holes. `records` is NOT max rid.
        # Empty rows contribute no body entries, so compact indptr without copying CSR rows.
        live = np.flatnonzero(np.diff(index.offsets) > 0)
        if len(live) != n or (len(live) and (live[0] == 0 or live[-1] >= len(index.part_arr))):
            raise ValueError("invalid Danbooru record bounds")
        offsets = np.append(index.offsets[live], index.offsets[-1]).astype(np.int32)
        first, last = int(offsets[0]), int(offsets[-1])
        offsets -= first
        ids = index.body[first:last].astype(np.int32)
        matrix = sparse.csr_matrix((np.ones(len(ids), dtype=np.int32), ids, offsets),
                                   shape=(n, index.n_tags))
        parts = index.part_arr[live]
        groups = np.array([PERSON_GROUPS.index(p.partition("_")[2]) for p in index.partitions],
                          dtype=np.int8)[parts]
        ratings = np.array(["gsqe".index(p.split("_")[0]) for p in index.partitions], dtype=np.uint8)[parts]
        attributes = [np.array([word in p for p in index.partitions])[parts] for word in ("solo", "boy", "girl")]
        population = np.array([index.role[i] == "population" for i in range(index.n_tags)])
        names = [index.by_id[i] for i in range(index.n_tags)]
        del parts
        return Corpus(matrix, ratings, attributes[0], names, boy=attributes[1], girl=attributes[2],
                      population=population, groups=groups)
    finally:
        index.close()


def load_e621(path: Path) -> Corpus:
    from core.event_map.pack import PackReader

    reader = PackReader(path)
    try:
        meta = reader.json_of("meta")
        if meta.get("schema") != "naia.e621-observations.v1" or meta.get("rating_values") != ["s", "q", "e"]:
            raise ValueError("unknown E621 corpus format")
        names = [row[0] for row in reader.json_of("tags")]

        def copy(section, dtype, target):
            start, length = reader.span(section)
            return np.frombuffer(reader.map, dtype=dtype, count=length // np.dtype(dtype).itemsize,
                                 offset=start).astype(target)

        ids = copy("body", "<u4", np.int32)
        offsets = copy("offsets", "<u8", np.int32)
        ratings = copy("ratings", "u1", np.uint8)
        matrix = sparse.csr_matrix((np.ones(len(ids), dtype=np.int32), ids, offsets),
                                   shape=(len(ratings), len(names)))
        solo = np.zeros(len(ratings), dtype=bool)
        if "solo" in names:
            solo = np.asarray(matrix[:, names.index("solo")].toarray()).ravel() > 0
        return Corpus(matrix, ratings, solo, names, rating_names=("s", "q", "e"))
    finally:
        reader.close()


def is_a_input(posts, population=False, params=BuildParams()):
    return (posts >= params.input_min_posts) & (posts <= params.input_max_posts) & ~np.asarray(population)


def is_strong(support, lift, params=BuildParams()):
    return (support >= params.strong_support) & (lift >= params.strong_lift)


def is_b_input(posts, transfer, params=BuildParams()):
    return (posts >= params.input_min_posts) & (transfer >= params.transfer_min)


def is_anchor(posts, population=False, shared=False, params=BuildParams()):
    return (posts >= params.anchor_min_posts) | np.asarray(population) | np.asarray(shared)


def is_b_pair(support, lift, probability, share, children, params=BuildParams()):
    return ((support >= params.b_support) & (lift >= params.b_lift) & (probability >= params.b_probability)
            & (share <= params.b_max_share) & (children < params.b_max_children))


def is_opposed(expected, observed, params=BuildParams()):
    # Multiplication avoids division by zero; preserves the strict rho boundary.
    return (expected >= params.opposition_expected) & (observed < params.opposition_rho * expected)


def is_population_veto(expected, observed, params=BuildParams()):
    return (expected >= params.population_expected) & (observed < params.population_rho * expected)


def is_duplicate(forward, reverse, params=BuildParams()):
    return ((np.maximum(forward, reverse) >= params.dup_max_conditional)
            | (np.minimum(forward, reverse) >= params.dup_min_conditional))


def e_population_classes(corpus):
    """Population veto only: group > uniquely paired duo > solo; otherwise unclassified."""
    flags = post_flags(corpus, ["solo", "duo", "trio", "group", *E_PAIRINGS.values()])
    classes = np.full(corpus.matrix.shape[0], -1, dtype=np.int8)
    classes[flags["solo"] & ~flags["duo"]] = 0
    pairing_count = sum(flags[tag].astype(np.uint8) for tag in E_PAIRINGS.values())
    for name, tag in E_PAIRINGS.items():
        classes[flags["duo"] & (pairing_count == 1) & flags[tag]] = E_CLASSES.index(name)
    classes[flags["trio"] | flags["group"]] = E_CLASSES.index("group")
    return classes


def population_veto(corpus, candidates, classes, class_names, params, *, population=None):
    """Rating-stratified counts for listed columns only, in bounded post blocks."""
    nc, nr = len(class_names), len(corpus.rating_names)
    totals = np.zeros(nr * nc, dtype=np.float64)
    counts = np.zeros((nr * nc, len(candidates)), dtype=np.float64)
    for lo in range(0, corpus.matrix.shape[0], params.stats_post_rows):
        hi = min(lo + params.stats_post_rows, corpus.matrix.shape[0])
        valid = classes[lo:hi] >= 0
        if population is not None:
            valid &= population[lo:hi]
        positions = np.flatnonzero(valid)
        strata = corpus.ratings[lo:hi][positions].astype(np.int64) * nc + classes[lo:hi][positions]
        totals += np.bincount(strata, minlength=nr * nc)
        selector = sparse.csr_matrix((np.ones(len(positions)), (strata, positions)), shape=(nr * nc, hi - lo))
        counts += (selector @ corpus.matrix[lo:hi, candidates]).toarray()
        check_memory(params)
    totals = totals.reshape(nr, nc)
    counts = counts.reshape(nr, nc, len(candidates))
    rates = totals / np.maximum(totals.sum(axis=1, keepdims=True), 1)
    expected = counts.sum(axis=1).T @ rates
    veto = is_population_veto(expected, counts.sum(axis=0).T, params)
    bits = veto.astype(np.uint16) @ (1 << np.arange(nc, dtype=np.uint16))
    return dict(zip(candidates, map(int, bits))), {
        "any": int(np.count_nonzero(bits)),
        "by_class": dict(zip(class_names, map(int, veto.sum(axis=0)))),
    }


def post_flags(corpus, names):
    """Project indicator columns together, without copying the corpus's other columns."""
    ids = {name: i for i, name in enumerate(corpus.names)}
    present = [name for name in names if name in ids]
    flags = {name: np.zeros(corpus.matrix.shape[0], dtype=bool) for name in names}
    selected = corpus.matrix[:, [ids[name] for name in present]].tocoo()
    for col, name in enumerate(present):
        flags[name][selected.row[selected.col == col]] = True
    return flags


def gender_shares(corpus, candidates, population, roles, params):
    """Within-population gender shares, only for retained candidate columns."""
    counts = np.zeros((3, len(candidates)), dtype=np.float64)
    for lo in range(0, corpus.matrix.shape[0], params.stats_post_rows):
        hi = min(lo + params.stats_post_rows, corpus.matrix.shape[0])
        masks = np.array([population[lo:hi], *(population[lo:hi] & r[lo:hi] for r in roles)])
        counts += (sparse.csr_matrix(masks.astype(np.float64)) @ corpus.matrix[lo:hi, candidates]).toarray()
        check_memory(params)
    shares = counts[1:].T / np.maximum(counts[0, :, None], 1)
    return dict(zip(candidates, shares))


def context_opposition(corpus, candidates, anchor_ids, anchor_corpus_ids, classes, futa, params, *,
                       fallback=False, e_flags=None):
    """Project columns once; population masks and rating strata never copy the full corpus."""
    started = time.perf_counter()
    columns = sorted(set(candidates) | set(anchor_corpus_ids))
    selected = corpus.matrix[:, columns]
    local = {value: i for i, value in enumerate(columns)}
    projection_seconds = time.perf_counter() - started
    results, reports, sizes = {}, {}, {}
    nr = len(corpus.rating_names)
    for context in CONTEXTS:
        base = context.removesuffix("_futa")
        if e_flags is None:
            population = classes == CONTEXTS.index(base)
        elif base in E_PAIRINGS:
            # Opposition uses the raw duo tag, even when the population-veto class is group.
            population = e_flags["duo"].copy()
            if not context.endswith("_futa") or fallback:
                pairing = E_PAIRINGS[base]
                if pairing in corpus.names:
                    population &= e_flags[pairing]
        else:
            population = classes == E_CLASSES.index(base)
        if context.endswith("_futa") and not fallback:
            population &= futa
        sizes[context] = int(population.sum())
        if context.endswith("_futa") and fallback:
            results[context] = results[base]
            reports[context] = {**reports[base], "fallback_to": base,
                                "projection_seconds": 0.0, "block_seconds": 0.0, "statistics_seconds": 0.0}
            continue
        stage = time.perf_counter()
        marginals = np.zeros((nr, len(corpus.names)), dtype=np.float64)
        totals = np.bincount(corpus.ratings[population], minlength=nr).astype(np.float64)
        for lo in range(0, len(population), params.stats_post_rows):
            hi = min(lo + params.stats_post_rows, len(population))
            positions = np.flatnonzero(population[lo:hi])
            selector = sparse.csr_matrix((np.ones(len(positions)), (corpus.ratings[lo:hi][positions], positions)),
                                         shape=(nr, hi - lo))
            marginals[:, columns] += (selector @ selected[lo:hi]).toarray()
            check_memory(params)
        stats_seconds = time.perf_counter() - stage
        results[context], reports[context] = opposition(
            corpus, candidates, anchor_ids, anchor_corpus_ids, marginals, totals, params,
            population=population, projection=(selected, local))
        reports[context]["statistics_seconds"] = stats_seconds
    return results, reports, sizes, projection_seconds


def duplicates(corpus, candidates, params):
    """Symmetric listed-candidate graph; never materialize the full squared vocabulary."""
    result = {cid: [] for cid in candidates}
    selected = corpus.matrix[:, candidates]
    transposed = selected.T.tocsr()
    posts = corpus.posts[candidates].astype(np.float64)
    pair_count, sample = 0, []
    for lo in range(0, len(candidates), params.block_rows):
        block = (transposed[lo:lo + params.block_rows] @ selected).tocoo()
        left, right = block.row + lo, block.col
        support = block.data.astype(np.float64)
        keep = (left < right) & is_duplicate(support / np.maximum(posts[left], 1),
                                             support / np.maximum(posts[right], 1), params)
        for y, z in zip(left[keep], right[keep]):
            a, b = candidates[y], candidates[z]
            result[a].append(b)
            result[b].append(a)
            pair_count += 1
            if corpus.names[a] in QUALITY_SAMPLE and corpus.names[b] in QUALITY_SAMPLE:
                sample.append(sorted([corpus.names[a], corpus.names[b]]))
        check_memory(params)
    return result, {"pairs": pair_count, "sample_pairs": sorted(sample)}


COLOUR_UMBRELLA = re.compile(
    r"^((light|dark)_)?(black|white|grey|gray|red|orange|yellow|green|blue|purple|pink|brown|tan|beige|gold|"
    r"silver|teal|aqua|cyan|magenta|maroon|navy|lime|multicolored|two_tone|rainbow)_"
    r"(clothing|topwear|bottomwear|legwear|footwear|handwear|headwear|underwear|swimwear|body)$"
)


def b_name_allowed(name: str) -> bool:
    return not COLOUR_UMBRELLA.fullmatch(name) and not any(x in name for x in ("anthro", "feral", "humanoid", "taur"))


def aliases_for(names: list[str], tables: MetaTables) -> tuple[dict[str, str], dict]:
    normalized = {normalize(n) for n in names}
    aliases, reasons = {}, {}
    counts = Counter(accepted=0, rejected_non_general=0, rejected_lossy=0, inactive=0)
    for row in sorted(tables.e621_relations, key=lambda r: (r["source"], r["target"], r["relation"])):
        if row["relation"] != "alias":
            continue
        source, target = row["source"], row["target"]
        if row["upstream_status"] != "active":
            counts["inactive"] += 1
            continue
        if tables.e621_tags.get(target) != 0:
            reason = "rejected_non_general"
        elif normalize(target) in normalized and normalize(target) != normalize(source):
            reason = "rejected_lossy"
        else:
            reason = "accepted"
            if source in aliases and aliases[source] != target:
                raise ValueError("ambiguous active alias: " + source)
            aliases[source] = target
        counts[reason] += 1
        reasons[source] = {"target": target, "decision": reason}
    samples = ("kiss", "swimsuit", "couch", "indoors", "closed_eyes", "sex_from_behind",
               "night_sky", "cat_girl", "fox_girl", "wolf_girl")
    return aliases, {**dict(counts), "samples": {n: reasons.get(n, {"decision": "absent"}) for n in samples}}


def parent_maps(tables: MetaTables, dan_names: list[str]):
    exact = {normalize(n): n for n in dan_names}
    dan, e621, children = {}, {}, {}
    for row in tables.danbooru_implications:
        if row["status"] == "active":
            source, target = (exact.get(normalize(row[k]), normalize(row[k]))
                              for k in ("antecedent_name", "consequent_name"))
            dan.setdefault(source, set()).add(target)
    for row in tables.e621_relations:
        if row["relation"] == "implication" and row["upstream_status"] == "active":
            e621.setdefault(row["source"], set()).add(row["target"])
            children.setdefault(row["target"], set()).add(row["source"])
    return dan, e621, {name: len(value) for name, value in children.items()}


def ancestors(parents: dict, name: str) -> set[str]:
    seen, todo = set(), list(parents.get(name, ()))
    while todo:
        node = todo.pop()
        if node != name and node not in seen:
            seen.add(node)
            todo.extend(parents.get(node, ()))
    return seen


def close_vocabulary(names, parents):
    result = set(names)
    todo = list(result)
    while todo:
        for parent in parents.get(todo.pop(), ()):
            if parent not in result:
                result.add(parent)
                todo.append(parent)
    return sorted(result)


def peak_rss_bytes() -> int:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in (
                    "peak", "working", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "page", "peak_page")]

        value = Counters()
        value.cb = ctypes.sizeof(value)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(value), value.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        return int(value.peak)
    import resource
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(value if sys.platform == "darwin" else value * 1024)


def check_memory(params):
    if peak_rss_bytes() > params.memory_budget_bytes:
        raise MemoryError("build exceeded RSS budget; reduce --block-rows")


def statistics(corpus: Corpus, params: BuildParams):
    """One bounded assignment scan: rating/solo marginals and D boy/girl counts."""
    matrix, tags = corpus.matrix, len(corpus.names)
    nr = len(corpus.rating_names)
    rated = np.zeros((nr, tags), dtype=np.int64)
    solo = np.zeros_like(rated)
    gender = np.zeros((2, tags), dtype=np.int64)
    for lo in range(0, matrix.shape[0], params.stats_post_rows):
        hi = min(lo + params.stats_post_rows, matrix.shape[0])
        ids = matrix.indices[matrix.indptr[lo]:matrix.indptr[hi]]
        lengths = np.diff(matrix.indptr[lo:hi + 1])
        rating = np.repeat(corpus.ratings[lo:hi], lengths).astype(np.int64)
        packed = rating * tags + ids
        rated += np.bincount(packed, minlength=nr * tags).reshape(nr, tags)
        mask = np.repeat(corpus.solo[lo:hi], lengths)
        solo += np.bincount(packed[mask], minlength=nr * tags).reshape(nr, tags)
        for i, values in enumerate((corpus.boy, corpus.girl)):
            mask = np.repeat(values[lo:hi], lengths)
            gender[i] += np.bincount(ids[mask], minlength=tags)
    denominator = np.bincount(corpus.ratings[corpus.solo], minlength=nr).astype(np.float64)
    return rated, solo.astype(np.float64), denominator, gender


def pair_blocks(corpus: Corpus, inputs: list[int], params: BuildParams):
    """Yield exact input x all-tag products; never construct all-tag squared products."""
    transposed = corpus.matrix.T.tocsr()
    try:
        for lo in range(0, len(inputs), params.block_rows):
            block = transposed[inputs[lo:lo + params.block_rows]] @ corpus.matrix
            block.sort_indices()
            check_memory(params)
            yield lo, block
    finally:
        del transposed


def d_neighbors(corpus, inputs, params):
    blocks = []
    # Keep support needed by either exact A or the prototype cosine neighborhood.
    cutoff = min(params.neighbor_min_support, params.strong_support)
    for _, block in pair_blocks(corpus, inputs, params):
        block.data[block.data < cutoff] = 0
        block.eliminate_zeros()
        blocks.append(block)
    return sparse.vstack(blocks, format="csr") if blocks else sparse.csr_matrix((0, len(corpus.names)), dtype=np.int32)


def neighbor_map(indices, counts, own, keys, marginals, total, params):
    result = {}
    for tid, count in zip(indices, counts):
        if tid == own or count < params.neighbor_min_support:
            continue
        key = keys[tid]
        if key in result and result[key][0] >= count:
            continue
        lift = float(count) * total / (float(marginals[own]) * float(marginals[tid]))
        result[key] = (int(count), lift)
    return result


def transfer_cosine(dmap, emap, dkeys, ekeys, params=BuildParams()):
    """Exact-count counterpart of prototype_compare_v2.maps (including one-sided strong neighbors)."""
    dv, ev = [], []
    for key in sorted(dmap.keys() & emap.keys()):
        if dmap[key][0] >= params.transfer_common_support and emap[key][0] >= params.transfer_common_support:
            dv.append(max(math.log2(dmap[key][1]), 0.0))
            ev.append(max(math.log2(emap[key][1]), 0.0))
    for key in sorted(dmap.keys() - emap.keys()):
        count, lift = dmap[key]
        if key in ekeys and is_strong(count, lift, params):
            dv.append(math.log2(lift))
            ev.append(0.0)
    for key in sorted(emap.keys() - dmap.keys()):
        count, lift = emap[key]
        if key in dkeys and is_strong(count, lift, params):
            dv.append(0.0)
            ev.append(math.log2(lift))
    d, e = np.asarray(dv, dtype=np.float64), np.asarray(ev, dtype=np.float64)
    denominator = float(np.linalg.norm(d) * np.linalg.norm(e))
    return float(d @ e) / denominator if denominator else 0.0


def opposition(corpus, candidates, anchor_ids, anchor_corpus_ids, solo_marginals, solo_totals, params,
               *, population=None, projection=None):
    """Dense expected block catches zeros absent from sparse observed products.

    Return deficit-ranked original D anchor IDs, raw lengths and cap hits. Anchors
    may map to repeated E IDs; retain each original D ID independently.
    """
    started = time.perf_counter()
    requested = len(candidates)
    result, lengths = {}, []
    # exp(X,Y) <= min(n_solo(X), n_solo(Y)); this removes only impossible positives.
    marginals = solo_marginals.sum(axis=0)
    candidates = [i for i in candidates if marginals[i] >= params.opposition_expected]
    lengths.extend([0] * (requested - len(candidates)))
    eligible = [i for i, old in enumerate(anchor_corpus_ids) if marginals[old] >= params.opposition_expected]
    anchor_ids = [anchor_ids[i] for i in eligible]
    anchor_corpus_ids = [anchor_corpus_ids[i] for i in eligible]
    audit = {"requested_candidates": requested, "active_candidates": len(candidates),
             "active_anchors": len(anchor_ids), "projection_seconds": 0.0, "block_seconds": 0.0}
    if not candidates or not anchor_ids:
        return result, {**audit, "cap_hits": 0, "max_raw_length": 0, "raw_lengths": [0] * requested}
    # Project columns first: do not copy the complete solo corpus or its transpose.
    if projection is None:
        columns = sorted(set(candidates) | set(anchor_corpus_ids))
        local = {value: i for i, value in enumerate(columns)}
        selected = corpus.matrix[:, columns]
    else:
        selected, local = projection
    solo_matrix = selected[corpus.solo if population is None else population]
    del selected
    transposed = solo_matrix.T.tocsr()
    anchor_rows = np.array([local[i] for i in anchor_corpus_ids], dtype=np.int32)
    # Anchor x solo-post transpose, shared by every candidate block.
    anchor_matrix = transposed[anchor_rows].T.tocsr()
    del solo_matrix
    anchor_rates = solo_marginals[:, anchor_corpus_ids] / np.maximum(solo_totals[:, None], 1.0)
    audit["projection_seconds"] = time.perf_counter() - started
    started = time.perf_counter()
    for lo in range(0, len(candidates), params.block_rows):
        ids = candidates[lo:lo + params.block_rows]
        expected = solo_marginals[:, ids].T @ anchor_rates
        observed = (transposed[[local[i] for i in ids]] @ anchor_matrix).toarray()
        opposed = is_opposed(expected, observed, params)
        deficits = expected - observed
        for row, candidate in enumerate(ids):
            eligible = np.flatnonzero(opposed[row])
            lengths.append(len(eligible))
            # Anchor IDs are supplied in D name order; secondary sort is name ascending.
            order = np.lexsort((eligible, -deficits[row, eligible]))[:params.opposition_cap]
            result[candidate] = [anchor_ids[int(i)] for i in eligible[order]]
        check_memory(params)
    del transposed, anchor_matrix
    audit["block_seconds"] = time.perf_counter() - started
    return result, {**audit, "cap_hits": sum(n >= params.opposition_cap for n in lengths),
                    "max_raw_length": max(lengths, default=0), "raw_lengths": lengths}


def quantize(values):
    # Correct a one-ULP multiplication error at decimal half boundaries (e.g. .00015).
    scaled = np.nextafter(np.asarray(values, dtype=np.float64) * 10000, np.inf)
    return np.floor(scaled + 0.5).astype("<u2")


def distribution(lengths):
    values = np.asarray(lengths, dtype=np.int64)
    return {"rows": len(lengths), "nonempty": int(np.count_nonzero(values)),
            "min": int(values.min()) if len(values) else 0, "max": int(values.max()) if len(values) else 0,
            "mean": float(values.mean()) if len(values) else 0.0,
            "histogram": dict(sorted(Counter(map(int, lengths)).items()))}


def build(corpus_d: Corpus, corpus_e: Corpus, meta_tables: MetaTables, params: BuildParams) -> PackData:
    """Compute a pack without reading/writing files or mutating caller-owned inputs."""
    started = time.perf_counter()
    timings = {}
    d, e, tables, p = corpus_d, corpus_e, meta_tables, params
    did, eid = ({name: i for i, name in enumerate(c.names)} for c in (d, e))
    aliases, alias_report = aliases_for(d.names, tables)
    keys = [aliases.get(e_form(n), e_form(n)) for n in d.names]
    key_set, e_set = set(keys), set(e.names)
    key_ids = np.array([eid.get(k, -1) for k in keys], dtype=np.int32)
    dcat = {normalize(n): category for n, category in tables.danbooru_tags.items()}
    shared = {i for i, n in enumerate(d.names)
              if dcat.get(normalize(n)) == 0 and not d.population[i] and key_ids[i] >= 0}
    dnorm = {normalize(n) for n in d.names}
    exclusive = {i for i, n in enumerate(e.names)
                 if tables.e621_tags.get(n) == 0 and normalize(n) not in dnorm and n not in key_set}
    dparents, eparents, children = parent_maps(tables, d.names)
    inputs = sorted(np.flatnonzero(is_a_input(d.posts, d.population, p)).tolist(), key=lambda i: d.names[i])
    full_inputs, full_shared, full_exclusive = len(inputs), len(shared), len(exclusive)
    norm_ids = {normalize(n): i for i, n in enumerate(d.names)}
    prompt_ids = [[did.get(n, did.get(n.lower(), norm_ids.get(normalize(n)))) for n in row] for row in tables.prompts]
    if p.limit_inputs is not None:
        wanted = set(inputs[:p.limit_inputs]) | {i for row in prompt_ids for i in row if i is not None}
        inputs = [i for i in inputs if i in wanted]
    full_anchors = set(np.flatnonzero(is_anchor(d.posts, d.population, params=p))) | shared
    timings["definitions"] = time.perf_counter() - started
    stage = time.perf_counter()
    drated, dsolo, dsolo_n, dgender = statistics(d, p)
    timings["d_statistics"] = time.perf_counter() - stage
    stage = time.perf_counter()
    dn = d_neighbors(d, inputs, p)
    timings["d_neighbors"] = time.perf_counter() - stage
    check_memory(p)
    stage = time.perf_counter()
    erated, esolo, esolo_n, _ = statistics(e, p)
    # Three tag-post indicators, one sparse multiplication; no per-tag corpus scan.
    role_ids = [eid[n] for n in ("male", "female", "human") if n in eid]
    role_counts = (e.matrix[:, role_ids].T.tocsr() @ e.matrix).toarray() if role_ids else np.zeros((0, len(e.names)))
    eroles = {i: row for i, row in zip(role_ids, role_counts)}
    timings["e_statistics"] = time.perf_counter() - stage
    stage = time.perf_counter()
    a, b, binputs, transfers = {}, {}, set(), {}
    shared_mask = np.array([i in shared for i in range(len(d.names))])
    b_allowed = np.array([i in exclusive and b_name_allowed(n) for i, n in enumerate(e.names)])
    child_counts = np.array([children.get(n, 0) for n in e.names])
    mapped_rows = [r for r, i in enumerate(inputs) if key_ids[i] >= 0]
    mapped_inputs = [int(key_ids[inputs[r]]) for r in mapped_rows]
    for lo, block in pair_blocks(e, mapped_inputs, p):
        for offset in range(block.shape[0]):
            r = mapped_rows[lo + offset]
            x, ex = inputs[r], mapped_inputs[lo + offset]
            ds, de = dn.indptr[r:r + 2]
            di, dc = dn.indices[ds:de], dn.data[ds:de]
            es, ee = block.indptr[offset:offset + 2]
            ei, ec = block.indices[es:ee], block.data[es:ee]
            ec_dense = np.zeros(len(e.names), dtype=np.int32)
            ec_dense[ei] = ec
            dm = neighbor_map(di, dc, x, keys, d.posts, d.matrix.shape[0], p)
            em = neighbor_map(ei, ec, ex, e.names, e.posts, e.matrix.shape[0], p)
            cosine = transfer_cosine(dm, em, key_set, e_set, p)
            transfers[d.names[x]] = cosine
            valid = shared_mask[di] & (di != x) & (key_ids[di] != ex)
            candidates, support_d = di[valid], dc[valid].astype(np.float64)
            ey = key_ids[candidates]
            support_e = ec_dense[ey].astype(np.float64)
            lift_d = support_d * d.matrix.shape[0] / (float(d.posts[x]) * d.posts[candidates])
            lift_e = support_e * e.matrix.shape[0] / np.maximum(float(e.posts[ex]) * e.posts[ey], 1.0)
            keep = is_strong(support_d, lift_d, p) & is_strong(support_e, lift_e, p)
            sd = support_d[keep] / d.posts[x] * np.log2(lift_d[keep])
            se = support_e[keep] / max(e.posts[ex], 1) * np.log2(lift_e[keep])
            ranked = [(int(y), float(s)) for y, s in zip(candidates[keep], np.sqrt(sd * se))]
            a[x] = sorted(ranked, key=lambda item: (-item[1], d.names[item[0]]))[:p.k_a]
            if not is_b_input(e.posts[ex], cosine, p):
                continue
            binputs.add(x)
            support = ec.astype(np.float64)
            probability = support / max(e.posts[ex], 1)
            share = e.posts[ei].astype(np.float64) / max(e.matrix.shape[0], 1)
            lift = probability / np.maximum(share, np.finfo(np.float64).tiny)
            keep = b_allowed[ei] & (ei != ex) & is_b_pair(support, lift, probability, share, child_counts[ei], p)
            ranked = [(int(y), float(s)) for y, s in zip(ei[keep], probability[keep] * np.log2(lift[keep]))]
            b[x] = sorted(ranked, key=lambda item: (-item[1], e.names[item[0]]))[:p.k_b]
    del dn
    gc.collect()
    timings["lists_transfer"] = time.perf_counter() - stage
    full_active = {
        "d_candidates": sum(dsolo[:, i].sum() >= p.opposition_expected for i in shared),
        "e_candidates": sum(esolo[:, i].sum() >= p.opposition_expected for i in exclusive),
        "d_anchors": sum(dsolo[:, i].sum() >= p.opposition_expected for i in full_anchors),
        "e_anchors": sum(esolo[:, key_ids[i]].sum() >= p.opposition_expected
                         for i in full_anchors if key_ids[i] >= 0),
    }
    # Only candidates that appear in some list can ever be output, so opposition rows, candidate anchors and the
    # vocabulary are limited to them (supervisor review 2026-10-19: computing all ~26k shared tags only grew time
    # and pack size). Prompt-side anchors stay complete: every tag >= anchor_min_posts plus population tags.
    shared = {y for row in a.values() for y, _ in row}
    exclusive = {y for row in b.values() for y, _ in row}
    stage = time.perf_counter()
    dclasses = np.array([D_CLASS.get(g, -1) for g in PERSON_GROUPS], dtype=np.int8)[d.groups]
    eclasses = e_population_classes(e)
    dfuta = post_flags(d, ["futanari"])["futanari"]
    efuta_key = aliases.get("futanari", "futanari")
    efallback = efuta_key not in eid
    eflags_context = post_flags(e, list(dict.fromkeys([efuta_key, "male", "female", "duo", *E_PAIRINGS.values()])))
    epairings = {ctx: {"tag": tag, "present": tag in eid, "fallback_to": None if tag in eid else "duo"}
                 for ctx, tag in E_PAIRINGS.items()}
    efuta_duo = {"contexts": [ctx + "_futa" for ctx in E_PAIRINGS],
                 "population": "base_context" if efallback else "duo & " + efuta_key,
                 "pairing_split": efallback, "missing_futa_key_fallback": efallback}
    efuta = eflags_context[efuta_key]
    e_population_posts = {
        kind: {name: int(np.count_nonzero((eclasses == i) & mask)) for i, name in enumerate(E_CLASSES)}
        for kind, mask in (("base", True), ("futa", efuta))
    }
    epopulation = None if efallback else efuta
    dpop, dpop_report = population_veto(d, sorted(shared), d.groups, PERSON_GROUPS, p)
    epop, epop_report = population_veto(e, sorted(exclusive), eclasses, E_CLASSES, p)
    dpop_futa, dpop_futa_report = population_veto(d, sorted(shared), d.groups, PERSON_GROUPS, p, population=dfuta)
    if efallback:
        epop_futa, epop_futa_report = epop, epop_report
    else:
        epop_futa, epop_futa_report = population_veto(
            e, sorted(exclusive), eclasses, E_CLASSES, p, population=epopulation)
    dgender_futa = gender_shares(d, sorted(shared), dfuta, [d.boy, d.girl], p)
    egender_futa = gender_shares(e, sorted(exclusive), np.ones(len(e.ratings), dtype=bool) if efallback else efuta,
                                [eflags_context["male"], eflags_context["female"]], p)
    dup, dup_report = duplicates(e, sorted(exclusive), p)
    timings["population_duplicates"] = time.perf_counter() - stage
    base_anchors = set(np.flatnonzero(is_anchor(d.posts, d.population, params=p)))
    if p.limit_inputs is not None:
        # Limited packs only promise opposition against their inputs/candidates/population anchors.
        anchors = (base_anchors | shared) & (set(inputs) | shared | set(np.flatnonzero(d.population)))
    else:
        anchors = base_anchors | shared
    anchor_ids = sorted(anchors, key=lambda i: d.names[i])
    stage = time.perf_counter()
    aopp, aopp_report, dpop_sizes, dprojection = context_opposition(
        d, sorted(shared), anchor_ids, anchor_ids, dclasses, dfuta, p)
    del dsolo
    timings["d_opposition"] = time.perf_counter() - stage
    stage = time.perf_counter()
    mapped_anchors = [i for i in anchor_ids if key_ids[i] >= 0]
    bopp, bopp_report, epop_sizes, eprojection = context_opposition(
        e, sorted(exclusive), mapped_anchors, [int(key_ids[i]) for i in mapped_anchors],
        eclasses, efuta, p, fallback=efallback, e_flags=eflags_context)
    del esolo
    gc.collect()
    timings["e_opposition"] = time.perf_counter() - stage
    stage = time.perf_counter()
    dan_tags = close_vocabulary([d.names[i] for i in set(inputs) | shared | anchors], dparents)
    dan_keys = [aliases.get(e_form(n), e_form(n)) for n in dan_tags]
    e_tags = close_vocabulary({e.names[i] for i in exclusive} | (set(dan_keys) & e_set), eparents)
    new_d, new_e = ({n: i for i, n in enumerate(names)} for names in (dan_tags, e_tags))
    inputs_set = set(inputs)
    dshares = np.zeros((len(dan_tags), 3), dtype=np.float64)
    dposts = np.zeros(len(dan_tags), dtype="<u4")
    dflags = np.zeros(len(dan_tags), dtype="u1")
    for ni, name in enumerate(dan_tags):
        old = did.get(name)
        if old is None:
            continue
        dposts[ni] = d.posts[old]
        qe = sum(drated[d.rating_names.index(r), old] for r in ("q", "e") if r in d.rating_names)
        dshares[ni] = np.array([qe, dgender[0, old], dgender[1, old]]) / max(d.posts[old], 1)
        dflags[ni] = (int(d.population[old]) | (int(old in inputs_set) << 1) | (int(old in binputs) << 2)
                      | (int(old in shared) << 3) | (int(old in anchors) << 4))
    eshares = np.zeros((len(e_tags), 4), dtype=np.float64)
    eflags = np.zeros(len(e_tags), dtype="u1")
    zero = np.zeros(len(e.names), dtype=np.int64)
    for old in exclusive:
        ni = new_e[e.names[old]]
        counts = [erated[e.rating_names.index("e"), old]]
        counts.extend(eroles.get(eid.get(role), zero)[old] for role in ("male", "female", "human"))
        eshares[ni] = np.asarray(counts) / max(e.posts[old], 1)
        eflags[ni] = 1
    arrays = {"dan_posts.u32": dposts, "dan_shares.u16": quantize(dshares), "dan_flags.u8": dflags,
              "dan_key.u32": np.array([new_e.get(k, MISSING_ID) for k in dan_keys],
                                      dtype="<u4"),
              "e_shares.u16": quantize(eshares), "e_flags.u8": eflags,
              "dan_popveto.u16": np.array([dpop.get(did.get(n), 0) for n in dan_tags], dtype="<u2"),
              "e_popveto.u8": np.array([epop.get(eid.get(n), 0) for n in e_tags], dtype="u1"),
              "dan_popveto_futa.u16": np.array([dpop_futa.get(did.get(n), 0) for n in dan_tags], dtype="<u2"),
              "e_popveto_futa.u8": np.array([epop_futa.get(eid.get(n), 0) for n in e_tags], dtype="u1"),
              "dan_gender_futa.u16": quantize([dgender_futa.get(did.get(n), [0, 0]) for n in dan_tags]).reshape(-1, 2),
              "e_gender_futa.u16": quantize([egender_futa.get(eid.get(n), [0, 0]) for n in e_tags]).reshape(-1, 2)}
    arows = [[(new_d[d.names[y]], s) for y, s in a.get(did.get(n), [])] for n in dan_tags]
    brows = [[(new_e[e.names[y]], s) for y, s in b.get(did.get(n), [])] for n in dan_tags]
    da = [sorted(new_d[n] for n in ancestors(dparents, name)) for name in dan_tags]
    ea = [sorted(new_e[n] for n in ancestors(eparents, name)) for name in e_tags]
    ao = {c: [[new_d[d.names[i]] for i in aopp[c].get(did.get(n), [])] for n in dan_tags] for c in CONTEXTS}
    bo = {c: [[new_d[d.names[i]] for i in bopp[c].get(eid.get(n), [])] for n in e_tags] for c in CONTEXTS}
    bd = [sorted(new_e[e.names[i]] for i in dup.get(eid.get(n), [])) for n in e_tags]
    counts = {"a_inputs": len(inputs), "b_inputs": len(binputs), "shared_candidates": len(shared),
              "e621_candidates": len(exclusive), "anchors": len(anchors), "dan_tags": len(dan_tags),
              "e_tags": len(e_tags), "full_a_inputs": full_inputs, "full_shared_candidates": full_shared,
              "full_e621_candidates": full_exclusive, "full_anchors": len(full_anchors),
              "dan_posts": d.matrix.shape[0], "e621_posts": e.matrix.shape[0],
              "dan_assignments": d.matrix.nnz, "e621_assignments": e.matrix.nnz,
              "dan_solo_posts": int(dsolo_n.sum()), "e621_solo_posts": int(esolo_n.sum())}
    meta = {"schema": SCHEMA, "sources": dict(tables.source_hashes), "params": asdict(p), "counts": counts,
            "dan_groups": list(PERSON_GROUPS), "e_classes": list(E_CLASSES),
            "contexts": list(CONTEXTS), "context_populations": {"dan": dpop_sizes, "e621": epop_sizes},
            "e_futa_key": efuta_key, "e_futa_fallback": efallback,
            "e_population_posts": e_population_posts,
            "e_pairings": epairings, "e_futa_duo_population": efuta_duo,
            "futa_posts": {"dan": int(dfuta.sum()), "e621": int(efuta.sum())},
            "base_e": float(np.mean(e.ratings == e.rating_names.index("e"))) if len(e.ratings) else 0.0,
            "base_human": float(e.posts[eid["human"]] / len(e.ratings)) if "human" in eid and len(e.ratings) else 0.0,
            "size_reductions": [], "pool_sha256": tables.pool_sha256, "prompt_rows": tables.prompt_rows}
    report = {"counts": counts, "aliases": alias_report, "ban_list_comparison": None,
              "population": {"dan": dpop_report, "e621": epop_report,
                             "dan_futa": dpop_futa_report, "e621_futa": epop_futa_report}, "duplicates": dup_report,
              **{k: meta[k] for k in ("contexts", "context_populations", "e_futa_key",
                                     "e_futa_fallback", "futa_posts", "e_pairings", "e_futa_duo_population",
                                     "e_population_posts")},
              "opposition_projection_seconds": {"dan": dprojection, "e621": eprojection},
              "colour_umbrella_names": sorted(n for n in e.names if COLOUR_UMBRELLA.fullmatch(n)),
              "opposition": {c: {"a": aopp_report[c], "b": bopp_report[c]} for c in CONTEXTS},
              "transfer": transfers,
              "full_opposition_active": {k: int(v) for k, v in full_active.items()},
              "stage_seconds": timings,
              "limited_scope": "retained list candidates; input/shared/population anchors" if p.limit_inputs else None,
              "prompt_input_ids": prompt_ids, "prompt_rows": tables.prompt_rows,
              "prompt_a_ids": [[new_d[d.names[i]] for i in row if i in inputs_set] for row in prompt_ids],
              "prompt_tag_count": sum(map(len, tables.prompts)),
              "prompt_a_tag_count": sum(i in inputs_set for row in prompt_ids for i in row),
              "prompt_unique_tags": len({normalize(n) for row in tables.prompts for n in row}),
              "prompt_unique_a_tags": len({i for row in prompt_ids for i in row if i in inputs_set}),
              "matrix_bytes": {"d": sum(v.nbytes for v in (d.matrix.data, d.matrix.indices, d.matrix.indptr)),
                               "e": sum(v.nbytes for v in (e.matrix.data, e.matrix.indices, e.matrix.indptr))}}
    timings["vocabularies"] = time.perf_counter() - stage
    check_memory(p)
    return PackData(meta, arrays, dan_tags, e_tags, arows, brows, da, ea, ao, bo, report, bd)


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def nsfw_targets() -> set[str]:
    """Resolve both the general NSFW subcategories and the dedicated category offline."""
    from core.site_tag_repository import walk_legacy_tags

    general = json.loads((ROOT / "data/e621_data").read_bytes())["General"]
    exempt = {row["tag"] for path, row in walk_legacy_tags(general)
              if "NSFW" in path or "성적 행위·상황" in path}
    if not exempt:
        raise ValueError("missing E621 category data")
    return exempt


def apply_attire_priority(pack: PackData) -> None:
    """Weigh individual Danbooru -> E621 edges before sources are summed.

    Keep the existing candidate set. A non-clothing source of the same target
    keeps its own full score. Only the offline builder needs the taxonomy.
    """
    from core.event_map.attire import attire_classifier

    if "attire_score_factor" in pack.meta:
        raise ValueError("attire priority already applied")
    exempt = nsfw_targets()
    classifier = attire_classifier()
    for source, row in zip(pack.dan_tags, pack.b, strict=True):
        if not row or not classifier.is_attire(source):
            continue
        for i, (target, score) in enumerate(row):
            if pack.e_tags[target] not in exempt:
                row[i] = (target, float(np.float32(score)) * ATTIRE_SCORE_FACTOR)
        row.sort(key=lambda item: (-item[1], pack.e_tags[item[0]]))
    pack.meta["attire_score_factor"] = ATTIRE_SCORE_FACTOR


def serialize(pack: PackData, caps: dict, reductions: list) -> bytes:
    meta = {**pack.meta, "size_reductions": list(reductions), "effective_caps": dict(caps)}
    members = {"meta.json": json_bytes(meta), "dan_tags.json": json_bytes(pack.dan_tags),
               "e_tags.json": json_bytes(pack.e_tags)}
    members.update({name: array.astype(array.dtype.newbyteorder("<"), copy=False).tobytes()
                    for name, array in pack.arrays.items()})
    for prefix, rows in (("a", pack.a), ("b", pack.b)):
        offsets, ids, scores = [0], [], []
        for row in rows:
            kept = row[:caps["k_" + prefix]]
            ids.extend(i for i, _ in kept)
            scores.extend(s for _, s in kept)
            offsets.append(len(ids))
        members[prefix + "_offsets.u32"] = np.asarray(offsets, dtype="<u4").tobytes()
        members[prefix + "_ids.u32"] = np.asarray(ids, dtype="<u4").tobytes()
        members[prefix + "_scores.f32"] = np.asarray(scores, dtype="<f4").tobytes()
    id_rows = [("dan_anc", pack.dan_anc), ("e_anc", pack.e_anc), ("b_dup", pack.b_dup)]
    id_rows.extend((tier + "_opp." + c, getattr(pack, tier + "_opp")[c]) for c in CONTEXTS for tier in ("a", "b"))
    for prefix, rows in id_rows:
        if "_opp." in prefix:
            rows = [sorted(row[:caps["opposition_cap"]]) for row in rows]
        offsets, payload = encode_id_lists(rows)
        members[prefix + ".idx"] = offsets.tobytes()
        members[prefix + ".bin"] = payload
    return _encode_members(members)


def _encode_members(members: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in MEMBERS:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o600 << 16
            archive.writestr(info, members[name], compresslevel=9)
    return output.getvalue()


def update_report(pack, caps, reductions, payload):
    report, flags = pack.report, pack.arrays["dan_flags.u8"]
    report["size_reductions"] = list(reductions)
    report["effective_caps"] = dict(caps)
    report["pack_bytes"] = len(payload)
    report["pack_sha256"] = hashlib.sha256(payload).hexdigest()
    report["list_lengths"] = {}
    for prefix, rows, mask in (("a", pack.a, flags & 2 != 0), ("b", pack.b, flags & 4 != 0)):
        lengths = [min(len(rows[i]), caps["k_" + prefix]) for i in np.flatnonzero(mask)]
        report["list_lengths"][prefix] = distribution(lengths)
    for context in CONTEXTS:
        for tier in ("a", "b"):
            prefix = tier + "_opp." + context
            rows = getattr(pack, tier + "_opp")[context]
            report["list_lengths"][prefix] = distribution([min(len(row), caps["opposition_cap"]) for row in rows])
            audit = report["opposition"][context][tier]
            audit["effective_cap_hits"] = sum(n >= caps["opposition_cap"] for n in audit["raw_lengths"])
    coverage = {}
    for tier in ("a", "b"):
        dist = report["list_lengths"][tier]
        coverage[tier + "_inputs_with_lists"] = {"numerator": dist["nonempty"], "denominator": dist["rows"],
                                                 "ratio": dist["nonempty"] / dist["rows"] if dist["rows"] else 0.0}
    total, admitted = report["prompt_tag_count"], report["prompt_a_tag_count"]
    coverage["prompt_tags_a_input"] = {"numerator": admitted, "denominator": total,
                                       "ratio": admitted / total if total else 0.0}
    total, admitted = report["prompt_unique_tags"], report["prompt_unique_a_tags"]
    coverage["unique_prompt_tags_a_input"] = {"numerator": admitted, "denominator": total,
                                              "ratio": admitted / total if total else 0.0}
    coverage["prompt_a_list_inputs"] = [sum(bool(pack.a[i][:caps["k_a"]]) for i in set(row))
                                        for row in report["prompt_a_ids"]]
    report["input_coverage"] = coverage


def encode_pack(pack: PackData) -> bytes:
    """Deterministic ZIP; size reductions always start at the original requested caps."""
    params = pack.meta["params"]
    caps = {key: params[key] for key in ("opposition_cap", "k_b", "k_a")}
    reductions = []
    steps = iter(params["reduction_order"])
    while True:
        payload = serialize(pack, caps, reductions)
        if len(payload) <= params["max_pack_bytes"]:
            pack.meta.update(size_reductions=list(reductions), effective_caps=dict(caps))
            update_report(pack, caps, reductions, payload)
            return payload
        for name, value in steps:
            if name not in caps or value < 0:
                raise ValueError("invalid size reduction")
            if value < caps[name]:
                reductions.append({"parameter": name, "from": caps[name], "to": value})
                caps[name] = value
                break
        else:
            raise ValueError(f"pack exceeds {params['max_pack_bytes']} bytes after all reductions: {len(payload)}")


SOURCE_NAMES = ("danbooru_events.naiamap", "danbooru_tags.parquet", "danbooru_tag_implications.parquet",
                "e621_events.e621map", "e621_tags.parquet", "e621_relations.parquet")


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_meta(source, pool, params):
    import pyarrow.parquet as pq

    def categories(name):
        table = pq.read_table(source / name, columns=["name", "category"]).to_pydict()
        return dict(zip(table["name"], table["category"]))

    tables = MetaTables(categories("danbooru_tags.parquet"),
                        pq.read_table(source / "danbooru_tag_implications.parquet",
                                      columns=["antecedent_name", "consequent_name", "status"]).to_pylist(),
                        categories("e621_tags.parquet"),
                        pq.read_table(source / "e621_relations.parquet",
                                      columns=["source", "target", "relation", "upstream_status"]).to_pylist(),
                        source_hashes={n: sha256(source / n) for n in SOURCE_NAMES})
    if pool is not None:
        table = pq.read_table(pool, columns=["general"])
        if table.num_rows != params.pool_rows:
            raise ValueError(f"pool requires {params.pool_rows} rows, found {table.num_rows}")
        # Sorted presentation matches the prototype; sampling is exactly SRS 10.5.
        picks = sorted(np.random.default_rng(params.pool_seed).choice(params.pool_rows, params.pool_sample,
                                                                      replace=False).tolist())
        tables.prompt_rows = picks
        tables.prompts = [[t.strip() for t in text.split(",") if t.strip()]
                          for text in table.take(picks).column("general").to_pylist()]
        tables.pool_sha256 = sha256(pool)
    return tables


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "codex_out/e621-foundation-v1/data")
    parser.add_argument("--output", type=Path, default=ROOT / "data/e621_boost_v2.pack")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--pool", type=Path, default=ROOT / "docs/e621_boost_review/general_pool/general_pool.parquet")
    parser.add_argument("--limit-inputs", type=int)
    parser.add_argument("--block-rows", type=int, default=256)
    parser.add_argument("--memory-budget-gb", type=float, default=24.0,
                        help="abort when peak RSS exceeds this (SRS target 24)")
    args = parser.parse_args(argv)
    params = BuildParams(limit_inputs=args.limit_inputs, block_rows=args.block_rows,
                         memory_budget_bytes=int(args.memory_budget_gb * 1_000_000_000))
    started = stage = time.perf_counter()
    tables = load_meta(args.source, args.pool, params)
    times = {"metadata_and_hashes": time.perf_counter() - stage}
    print("metadata loaded", flush=True)
    stage = time.perf_counter()
    dan = load_danbooru(args.source / SOURCE_NAMES[0])
    times["load_d"] = time.perf_counter() - stage
    check_memory(params)
    print("Danbooru loaded", flush=True)
    stage = time.perf_counter()
    e621 = load_e621(args.source / SOURCE_NAMES[3])
    times["load_e"] = time.perf_counter() - stage
    check_memory(params)
    print("E621 loaded; building", flush=True)
    pack = build(dan, e621, tables, params)
    del dan, e621, tables
    gc.collect()
    stage = time.perf_counter()
    apply_attire_priority(pack)
    payload = encode_pack(pack)
    times["encode"] = time.perf_counter() - stage
    pack.report["stage_seconds"].update(times)
    pack.report["total_seconds"] = time.perf_counter() - started
    pack.report["peak_rss_bytes"] = peak_rss_bytes()
    counts, timing = pack.report["counts"], pack.report["stage_seconds"]
    input_scale = counts["full_a_inputs"] / max(counts["a_inputs"], 1)
    opp = pack.report["opposition"]
    a_scale = counts["full_shared_candidates"] / max(counts["shared_candidates"], 1)
    b_scale = counts["full_e621_candidates"] / max(counts["e621_candidates"], 1)
    projection_scale = counts["full_anchors"] / max(counts["anchors"], 1)
    opposition_estimate = projection_scale * sum(pack.report["opposition_projection_seconds"].values())
    for context in CONTEXTS:
        for tier, scale in (("a", a_scale), ("b", b_scale)):
            audit = opp[context][tier]
            opposition_estimate += (scale * projection_scale * audit["block_seconds"]
                                    + max(scale, projection_scale)
                                    * (audit["projection_seconds"] + audit["statistics_seconds"]))
    estimate = (sum(times.values()) + timing["definitions"] + timing["d_statistics"] + timing["e_statistics"]
                + timing["vocabularies"] + input_scale * (timing["d_neighbors"] + timing["lists_transfer"])
                + opposition_estimate + max(a_scale, b_scale) * timing["population_duplicates"])
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        size_estimate = sum(info.compress_size * (a_scale if info.filename.startswith("a_opp.") else
                                                 b_scale if info.filename.startswith("b_opp.") else input_scale)
                            for info in archive.infolist())
    pack.report["full_build_estimate"] = {
        "seconds_work_scaled": estimate, "input_factor": input_scale,
        "pack_bytes_before_reductions_work_scaled": int(size_estimate),
        "opposition_a_cell_factor": a_scale * projection_scale,
        "opposition_b_cell_factor": b_scale * projection_scale,
        "peak_rss_planning_bytes": pack.report["peak_rss_bytes"] + 3 * sum(pack.report["matrix_bytes"].values()),
        "reason": "Ten contexts; extrapolate listed candidates toward all eligible candidates (upper planning proxy). "
                  "Scale neighbor rows and opposition cells; compression, sparsity and cap reductions are uncertain. "
                  "RSS allows three extra corpus-sized sparse buffers; estimate, not a measured full-build bound.",
    }
    check_memory(params)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(payload)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(pack.report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                               encoding="utf-8", newline="\n")
    print(json.dumps({"pack_bytes": len(payload), "seconds": pack.report["total_seconds"],
                      "peak_rss_bytes": pack.report["peak_rss_bytes"]}), flush=True)


if __name__ == "__main__":
    main()
