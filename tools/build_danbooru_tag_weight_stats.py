"""Build the unfiltered, deduplicated rating/person table (development only)."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import sys

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

try:
    from tools.build_danbooru_tag_counts_by_rating import _keep_masks, _sort_key
except ModuleNotFoundError:
    from build_danbooru_tag_counts_by_rating import _keep_masks, _sort_key

ROOT = Path(__file__).resolve().parents[1]
RATINGS = ["g", "s", "q", "e"]
PERSONS = ["girls", "boys", "mixed", "other"]
GIRLS = ["1girl", "2girls", "3girls", "4girls", "5girls", "6+girls", "multiple girls"]
BOYS = ["1boy", "2boys", "3boys", "4boys", "5boys", "6+boys", "multiple boys"]


def _count_file(path: Path, mask):
    names = set(pq.ParquetFile(path).schema_arrow.names)
    columns = [c for c in ("general", "character", "copyright", "rating", "created_at") if c in names]
    table = pq.read_table(path, columns=columns)
    if mask is not None:
        table = table.filter(pa.array(mask))
    rows = table.num_rows
    ratings = pc.index_in(pc.utf8_lower(table["rating"]), value_set=pa.array(RATINGS))
    ri = pc.fill_null(ratings, -1).to_numpy(zero_copy_only=False)
    general = pc.utf8_lower(pc.fill_null(table["general"], ""))
    general = pc.replace_substring_regex(general, pattern=r"\s*,\s*", replacement=",")
    general = pc.utf8_trim_whitespace(general)
    import re
    girl = pc.match_substring_regex(general, r"(^|,)(" + "|".join(map(re.escape, GIRLS)) + r")($|,)").to_numpy()
    boy = pc.match_substring_regex(general, r"(^|,)(" + "|".join(map(re.escape, BOYS)) + r")($|,)").to_numpy()
    person = np.where(girl & boy, 2, np.where(girl, 0, np.where(boy, 1, 3)))
    cells = ri * 4 + person
    totals = np.bincount(cells[ri >= 0], minlength=16).astype(np.uint64)
    parts = []
    for column in ("general", "character", "copyright"):
        if column not in columns:
            continue
        lists = pc.split_pattern(pc.fill_null(table[column], ""), ",")
        parents = pc.list_parent_indices(lists)
        tags = pc.utf8_lower(pc.utf8_trim_whitespace(pc.list_flatten(lists)))
        parts.append(pa.table({"tag": tags, "row": parents, "cell": pc.take(pa.array(cells), parents)}))
    flat = pa.concat_tables(parts)
    flat = flat.filter(pc.and_(pc.greater_equal(flat["cell"], 0), pc.and_(
        pc.not_equal(flat["tag"], ""), pc.not_equal(flat["tag"], "nan"))))
    # A tag repeated within/across columns still counts as one post.
    unique = flat.group_by(["tag", "row", "cell"]).aggregate([])
    counts = unique.group_by(["tag", "cell"]).aggregate([([], "count_all")])
    newest = pc.max(table["created_at"]).as_py() if "created_at" in columns and rows else None
    return rows, totals, counts, str(newest) if newest is not None else None


def _aliases(path: Path, keys: set[str]) -> dict[str, str]:
    if not path.exists():
        print(f"Warning: alias parquet missing: {path}", file=sys.stderr)
        return {}
    table = pq.read_table(path, columns=["antecedent_name", "consequent_name", "status"])
    result = {}
    for row in table.to_pylist():
        if row["status"] != "active":
            continue
        source = " ".join(str(row["antecedent_name"] or "").lower().replace("_", " ").split())
        target = " ".join(str(row["consequent_name"] or "").lower().replace("_", " ").split())
        if source and source not in keys and target in keys:
            result[source] = target
    return dict(sorted(result.items()))


def build(*, repo_root: Path, tags_root: Path, extra=(), min_posts=5, out: Path, max_files=None, dry_run=False):
    files = []
    for root in (tags_root, *extra):
        if not root.is_dir():
            raise ValueError(f"archive directory missing: {root}")
        files.extend(sorted(root.glob("*.parquet"), key=_sort_key))
    files = list(dict.fromkeys(p.resolve() for p in files))
    if max_files is not None:
        files = files[:max_files]
    if not files:
        raise ValueError("no parquet buckets found")
    masks, duplicates = _keep_masks(files, 4)
    totals, rows, newest, counts = np.zeros(16, dtype=np.uint64), 0, None, {}
    # Bounded readers; merge each result rather than retaining flattened archive data.
    with ThreadPoolExecutor(4) as executor:
        for nrows, cell_totals, grouped, date in executor.map(lambda pair: _count_file(*pair), zip(files, masks)):
            rows += nrows
            totals += cell_totals
            newest = max(newest or "", date or "") or None
            for tag, cell, count in zip(grouped["tag"].to_pylist(), grouped["cell"].to_pylist(),
                                        grouped["count_all"].to_pylist()):
                counts.setdefault(tag, [0] * 16)[cell] += count
    tags = sorted(tag for tag, values in counts.items() if sum(values) >= min_posts)
    aliases = _aliases(repo_root / "data/danbooru_tag_snapshot/tag_aliases.parquet", set(tags))
    meta = {"schema": "naia-danbooru-weight-stats-v1", "cells": "rating*4+person", "ratings": RATINGS,
            "persons": PERSONS, "min_posts": min_posts, "archive_files": len(files), "archive_rows": rows,
            "newest_created_at": newest, "built_at_utc": datetime.now(timezone.utc).isoformat()}
    buffer = BytesIO()
    np.savez_compressed(buffer, tags=np.array(tags, dtype=np.str_),
                        counts=np.array([counts[t] for t in tags], dtype=np.uint32).reshape(-1, 16),
                        cell_totals=totals, alias_from=np.array(list(aliases), dtype=np.str_),
                        alias_to=np.array(list(aliases.values()), dtype=np.str_),
                        meta=np.array(json.dumps(meta, ensure_ascii=False)))
    size = buffer.tell()
    if not dry_run:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(buffer.getvalue())
    return {**meta, "tags": len(tags), "aliases": len(aliases), "bytes": size,
            "size_mb": round(size / 1_000_000, 3), "dry_run": dry_run, "sampled": max_files is not None,
            "duplicate_rows_skipped": duplicates, "out": str(out)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--tags-root", type=Path)
    parser.add_argument("--extra", type=Path, action="append", default=[])
    parser.add_argument("--min-posts", type=int, default=5)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--max-files", type=int)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.min_posts < 1 or (args.max_files is not None and args.max_files < 1):
        parser.error("--min-posts and --max-files must be positive")
    summary = build(repo_root=args.repo_root, tags_root=args.tags_root or args.repo_root / "data/tags",
                    extra=args.extra, min_posts=args.min_posts,
                    out=args.out or args.repo_root / "data/danbooru_tag_weight_stats.npz",
                    max_files=args.max_files, dry_run=args.dry_run)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if summary["bytes"] > 25_000_000:
        print("Warning: exceeds 25 MB; increase --min-posts before distribution.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
