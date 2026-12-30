"""Optional exact co-occurrence counts on the random-prompt archive, never on Draft samples."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
import re
from typing import Any

from core.agent_explore import ExploreError, archive_files


def _key(text: str) -> str:
    return " ".join(text.lower().replace("_", " ").split())


def _tags(text: str | None) -> set[str]:
    return {name for piece in (text or "").split(",") if (name := _key(piece))}


@lru_cache(maxsize=2)
def _weapons(file: Path, revision: int) -> frozenset[str]:
    import pyarrow.parquet as pq
    table = pq.read_table(file, columns=["tag", "category"], use_threads=False)
    return frozenset(_key(tag) for tag, category in zip(table["tag"].to_pylist(), table["category"].to_pylist())
                     if tag and category and "무기" in category and not category.startswith(("포즈", "행위", "동작")))


def _rows(file: Path, name: str, ratings: str, exclude: str):
    """Read the character column first. Only decompress general tags for matching row groups."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    import pandas as pd
    from core.search_engine import SearchEngine

    pattern = r"(?:^|,)\s*" + r"[\s_]+".join(map(re.escape, name.split())) + r"\s*(?:,|$)"
    results = []
    with pq.ParquetFile(file) as parquet:
        fields = parquet.schema_arrow.names
        if not {"character", "rating", "general"}.issubset(fields):
            raise ExploreError("invalid_parquet", "Character research needs character, rating and general columns")
        for group in range(parquet.num_row_groups):
            head = parquet.read_row_group(group, columns=["character", "rating"], use_threads=False)
            people = head["character"].cast(pa.string())
            rating = head["rating"].cast(pa.string())
            keep = pc.and_(pc.is_in(rating, value_set=pa.array(list(ratings))),
                           pc.match_substring_regex(people, pattern, ignore_case=True))
            if not pc.any(keep).as_py():
                continue
            columns = ["general", *(["id"] if "id" in fields else [])]
            if exclude:
                columns += [c for c in SearchEngine.TAG_COLUMNS if c in fields and c not in ("character", "general")]
            extra = parquet.read_row_group(group, columns=columns, use_threads=False).filter(keep)
            table = head.filter(keep)
            if exclude:
                strings = [table["character"].cast(pa.string()), *(extra[c].cast(pa.string()) for c in columns if c != "id")]
                joined = pc.binary_join_element_wise(*strings, ",", null_handling="replace")
                frame = pd.DataFrame({"tags_string": pd.array(joined, dtype=pd.ArrowDtype(pa.string()))})
                indices = SearchEngine()._apply_filters(frame, "", exclude).index.to_numpy()
                table, extra = table.take(indices), extra.take(indices)
            ids = extra["id"].to_pylist() if "id" in columns else [None] * len(table)
            results.extend(zip(ids, table["rating"].to_pylist(), table["character"].to_pylist(), extra["general"].to_pylist()))
    return results


def investigate(source: Any, args: Any, character: str) -> dict:
    """One vote per tag per distinct, matching post, independent of archive order and draw seeds."""
    from core import agent_profile
    import pyarrow as pa

    files, dataset = archive_files(source, args.parquet)
    exclude = "" if args.parquet else agent_profile.permanent_exclude(source)
    subject = _key(character)
    names, general, by_rating = Counter(), Counter(), Counter()
    seen: set[str] = set()
    paired = missing_id = armed = typed = 0
    vocab = source.project_root / "data" / "KR_tags.parquet"
    try:
        weapons = _weapons(vocab, vocab.stat().st_mtime_ns)
    except (OSError, pa.ArrowException, KeyError):
        weapons = None
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for rows in pool.map(lambda file: _rows(file, subject, args.ratings, exclude), files):
                for identifier, rating, people, tags in rows:
                    others = _tags(people)
                    if subject not in others:
                        continue
                    if identifier is None:
                        missing_id += 1
                    elif str(identifier) in seen:
                        continue
                    else:
                        seen.add(str(identifier))
                    others.remove(subject)
                    paired += int(bool(others))
                    by_rating[rating] += 1
                    names.update(others)
                    labels = _tags(tags)
                    general.update(labels)
                    if weapons is not None:
                        gear = labels.intersection(weapons)
                        armed += int(bool(gear) or "weapon" in labels)
                        typed += int(bool(gear - {"weapon"}))
    except (OSError, pa.ArrowException) as exc:
        raise ExploreError("missing_data", "Cannot read the character archive") from exc
    total = sum(by_rating.values())

    def top(values: Counter):
        ranked = sorted(values.items(), key=lambda x: (-x[1], x[0]))
        return [{"tag": tag, "posts": n, "share": round(n / total, 6)} for tag, n in ranked[:min(args.limit, 30)]]

    companions = top(names)
    kinds = Counter({tag: count for tag, count in general.items() if tag != "weapon" and tag in (weapons or ())})
    shown = top(kinds)
    return {"source": "tag archive", "character": character, "ratings": args.ratings, "files": dataset["files"], "posts": total,
            "posts_by_rating": dict(by_rating), "posts_with_others": paired, "companions": companions,
            "companion_tags_total": len(names), "companion_tags_omitted": len(names) - len(companions),
            "posts_with_any_weapon": armed if weapons is not None else None,
            "posts_with_weapon_type": typed if weapons is not None else None, "weapon_tag_posts": general["weapon"],
            "weapon_tag_without_type_posts": armed - typed if weapons is not None else None,
            "weapon_tag_with_type_posts": general["weapon"] + typed - armed if weapons is not None else None,
            "weapon_types_total": len(kinds) if weapons is not None else None,
            "weapon_types_omitted": len(kinds) - len(shown) if weapons is not None else None,
            "weapon_type_tag_hits": sum(kinds.values()) if weapons is not None else None,
            "weapons": shown if weapons is not None else None,
            "related_tags": top(general),
            "weapon_category": "KR_tags categories containing 무기" if weapons is not None else "unavailable",
            "permanent_exclude_applied": bool(exclude), "rows_without_id": missing_id,
            "note": "Exact character field. Each tag once per post ID, rows without IDs counted separately. "
                    "Shares use all matched posts. Use posts_with_any_weapon for the union. weapon_tag_posts counts the literal "
                    "weapon tag including posts with named types. weapon_type_tag_hits sums all type counts including omitted rows and overlaps. "
                    "Do not total the displayed rows. Co-occurrence cannot tell who uses a weapon or who interacts."}
