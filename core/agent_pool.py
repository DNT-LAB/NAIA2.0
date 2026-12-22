"""Ordered, rating-specific tag archive matches for the agent CLI."""
from __future__ import annotations

from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from hashlib import sha256
from itertools import accumulate
import os
from pathlib import Path
import random
import re
from tempfile import NamedTemporaryFile
from typing import Iterable, NamedTuple

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from core.search_engine import SearchEngine

RATINGS = "gsqe"
_ENTRY = re.compile(r"agent-pool-[0-9a-f]{64}\.bin")


class PoolError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class PoolMatches:
    _files: list[Path]
    _offsets: list[int]
    _positions: np.ndarray
    rating_counts: dict[str, int]
    cache: str
    scanned_files: int

    @property
    def total(self) -> int:
        return len(self._positions)

    def pick(self, rng: random.Random, count: int) -> list[int]:
        if not self.total:
            return []
        rows = range(self.total)
        picks = rng.sample(rows, min(count, self.total))
        picks.extend(rng.randrange(self.total) for _ in range(count - self.total))
        return picks

    def source(self, position: int) -> tuple[Path, int]:
        if not 0 <= position < self.total:
            raise IndexError(position)
        row = int(self._positions[position])
        i = bisect_right(self._offsets, row) - 1
        return self._files[i], row - self._offsets[i]

    def row(self, position: int) -> pd.DataFrame:
        path, row = self.source(position)
        try:
            with pq.ParquetFile(path) as parquet:
                for group in range(parquet.num_row_groups):
                    size = parquet.metadata.row_group(group).num_rows
                    if row < size:
                        table = parquet.read_row_group(group, use_threads=False)
                        frame = table.slice(row, 1).to_pandas(use_threads=False).reset_index(drop=True)
                        _restore_nullable_dtypes(frame, parquet)
                        return frame
                    row -= size
        except (OSError, pa.ArrowException) as exc:
            raise PoolError("missing_data", f"Cannot read {path}: {exc}") from exc
        raise PoolError("missing_data", f"Row no longer present in {path}")


def _restore_nullable_dtypes(frame: pd.DataFrame, parquet: pq.ParquetFile) -> None:
    # A full pandas read promotes plain integers and booleans even if only another group has nulls.
    for i in range(parquet.metadata.num_columns):
        name = parquet.schema.column(i).path
        dtype = frame[name].dtype if name in frame else None
        if isinstance(dtype, np.dtype) and dtype.kind in "iub":
            stats = (parquet.metadata.row_group(g).column(i).statistics for g in range(parquet.num_row_groups))
            if any(s is not None and s.null_count for s in stats):
                frame[name] = frame[name].astype(object if dtype.kind == "b" else float)


def _entries(directory: Path) -> list[tuple[int, Path, int]]:
    entries = []
    with suppress(OSError):
        for path in directory.iterdir():
            if _ENTRY.fullmatch(path.name) and not path.is_symlink() and path.is_file():
                with suppress(OSError):
                    stat = path.stat()
                    entries.append((stat.st_mtime_ns, path, stat.st_size))
    return entries


def cache_stats(cache_dir: str | Path) -> dict[str, int]:
    entries = _entries(Path(cache_dir))
    return {"entries": len(entries), "bytes": sum(size for _, _, size in entries)}


def _load(path: Path, rows: int) -> np.ndarray | None:
    size = (rows + 7) // 8
    with suppress(OSError):
        if path.is_symlink():
            return None
        with path.open("rb") as stream:
            digest, data = stream.read(32), stream.read(size + 1)
        if len(data) == size and digest == sha256(path.name.encode() + data).digest():
            with suppress(OSError):
                os.utime(path)
            return np.unpackbits(np.frombuffer(data, dtype=np.uint8), count=rows).view(bool)
    return None


def _store(path: Path, mask: np.ndarray) -> None:
    data = np.packbits(mask).tobytes()
    with suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with stream:
                stream.write(sha256(path.name.encode() + data).digest())
                stream.write(data)
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)
        for _, old, _ in sorted(_entries(path.parent))[:-64]:
            with suppress(OSError):
                old.unlink()


def _state(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def _filter(parquet: pq.ParquetFile, selected: np.ndarray, query: str, exclude: str) -> np.ndarray:
    engine = SearchEngine()
    columns = [name for name in engine.TAG_COLUMNS if name in parquet.schema_arrow.names]
    tags = parquet.read(columns=columns, use_threads=False).filter(selected)
    fields = [tags[name].cast(pa.string()) if name in columns else "" for name in engine.TAG_COLUMNS]
    joined = pc.binary_join_element_wise(*fields, ",", null_handling="replace")
    frame = pd.DataFrame({"tags_string": pd.array(joined, dtype=pd.ArrowDtype(pa.string()))})
    return engine._apply_filters(frame, query, exclude).index.to_numpy()


class _Part(NamedTuple):
    size: int
    ids: np.ndarray | None
    masks: dict[str, np.ndarray]
    scanned: bool


def _scan(path: Path, missing: list[str], query: str, exclude: str) -> _Part:
    try:
        with pq.ParquetFile(path) as parquet:
            names, size = parquet.schema_arrow.names, parquet.metadata.num_rows
            if "general" not in names or "rating" not in names:
                raise PoolError("invalid_parquet", f"{path} must contain general and rating columns")
            columns = ["id"] if "id" in names else []
            table = parquet.read(columns=columns + (["rating"] if missing else []), use_threads=False)
            # A nullable int64 otherwise passes through float64 and can merge distinct large IDs.
            ids = table["id"].to_pandas(integer_object_nulls=True, use_threads=False).to_numpy() if columns else None
            if not missing:
                return _Part(size, ids, {}, False)
            ratings = table["rating"].cast(pa.string())
            codes = pc.index_in(ratings, value_set=pa.array(missing)).fill_null(-1).to_numpy()
            selected = codes >= 0
            scanned = bool((query or exclude) and selected.any())
            if scanned:
                matches = _filter(parquet, selected, query, exclude)
                keep = np.flatnonzero(selected)[matches]
                selected[:] = False
                selected[keep] = True
            masks = {r: selected & (codes == i) for i, r in enumerate(missing)}
            return _Part(size, ids, masks, scanned)
    except (OSError, pa.ArrowException) as exc:
        raise PoolError("missing_data", f"Cannot read {path}: {exc}") from exc


def _deduplicate(rows: np.ndarray, offsets: list[int], parts: list[_Part]) -> None:
    # Files without an id retain all their matches, including on mixed archives.
    indexed = rows.copy()
    chunks = []
    for start, end, part in zip(offsets, offsets[1:], parts):
        if part.ids is None:
            indexed[start:end] = False
        else:
            chunks.append(part.ids[rows[start:end]])
    if chunks:
        kinds = {chunk.dtype.kind for chunk in chunks}
        ids = np.concatenate(chunks, dtype=object if len(kinds) > 1 else None)
        if ids.dtype.kind == "O":
            ids = pd.factorize(ids)[0]
        _, first = np.unique(ids, return_index=True)
        if len(first) != len(ids):
            rows[indexed] = False
            rows[np.flatnonzero(indexed)[first]] = True


def match(files: Iterable[str | Path], *, query: str = "", exclude: str = "", ratings: str = "g",
          cache_dir: str | Path | None = None, workers: int | None = None) -> PoolMatches:
    paths = [Path(file).resolve() for file in files]
    if not paths:
        raise PoolError("missing_data", "No parquet files")
    query, exclude = query.strip(), exclude.strip()
    requested = list(dict.fromkeys(ratings or RATINGS))
    masks = {}
    entries = {}
    cache = "off"
    with ThreadPoolExecutor(max_workers=min(workers or 8, 8)) as pool:
        if cache_dir is not None and (query or exclude):
            try:
                states = [_state(path) for path in paths]
                sizes = [meta.num_rows for meta in pool.map(pq.read_metadata, paths)]
            except (OSError, pa.ArrowException) as exc:
                raise PoolError("missing_data", f"Cannot read parquet archive: {exc}") from exc
            engine_hash = sha256(Path(__file__).with_name("search_engine.py").read_bytes()).hexdigest()
            archive = (1, engine_hash, list(zip(paths, states, sizes)), query, exclude)
            for rating in requested:
                key = sha256(repr((archive, rating)).encode()).hexdigest()
                entries[rating] = Path(cache_dir) / f"agent-pool-{key}.bin"
                mask = _load(entries[rating], sum(sizes))
                if mask is not None:
                    masks[rating] = mask
            cache = "hit" if len(masks) == len(requested) else "partial" if masks else "miss"
        missing = [r for r in requested if r not in masks]
        parts = list(pool.map(lambda p: _scan(p, missing, query, exclude), paths))

    unchanged = False
    if entries:
        with suppress(OSError):
            unchanged = states == [_state(path) for path in paths]
        if not unchanged and masks:
            # Cached offsets may no longer describe the files we read. Retry once without the cache.
            return match(paths, query=query, exclude=exclude, ratings=ratings, workers=workers)

    offsets = list(accumulate((part.size for part in parts), initial=0))
    for rating in missing:
        masks[rating] = np.concatenate([part.masks[rating] for part in parts])
        if unchanged:
            _store(entries[rating], masks[rating])

    rows = np.logical_or.reduce(list(masks.values()))
    _deduplicate(rows, offsets, parts)
    counts = {r: int(np.count_nonzero(rows & masks[r])) for r in requested}
    return PoolMatches(paths, offsets, np.flatnonzero(rows), counts, cache, sum(part.scanned for part in parts))
