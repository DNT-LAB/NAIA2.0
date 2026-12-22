"""Agent pool contract, using only temporary synthetic parquet files."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import random
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.backend.server.search_runtime import filter_source_frame
from core import agent_pool as pool
from core.search_engine import SearchEngine


class AgentPoolContract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="agent-pool-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cache = self.root / "cache"
        self.a, self.b = self.root / "z.parquet", self.root / "a.parquet"
        self.files = [self.a, self.b]
        self.frame = pd.DataFrame({
            "id": [9, 7, 3, 5, 5, 8, 1],
            "rating": list("sgqggge"),
            "copyright": ["series", None, "game", "", "", "", ""],
            "character": ["alice", None, None, None, "bob", None, None],
            "artist": ["ink", "ink", "pen", None, "", "ink", ""],
            "meta": ["scan", None, "", None, None, None, None],
            "general": ["1girl, solo, dog", "1girl, solo, dog ears", "cat, @_@", "solo, ^_^",
                        "solo, cat", None, "solo, bird"],
            "physical": range(7),
            "extra": [None, 1, 2, 3, 4, 5, 6],
        }, index=[40, 2, 2, 80, 4, 3, 1])
        self.frame.to_parquet(self.a, row_group_size=2)
        pd.DataFrame({"id": [9, 7, 12], "rating": list("ggs"),
                      "general": ["solo, dog", "solo, cat", "solo, fox"]}).to_parquet(self.b)

    @staticmethod
    def sources(result):
        return [result.source(i) for i in range(result.total)]

    def test_search_parity(self):
        for query, exclude, ratings in [
            ("1girl, solo", "", "gs"), ("*dog", "", "gs"), ("solo, ~dog", "", "gsqe"),
            ("{*dog|cat}", "", "gsq"), ("{dog|bird}, {solo|cat}", "", "gsqe"),
            ("{absent|none}, {solo|cat}", "", "gsqe"), ("@_@", "", "q"), ("*^_^", "", "g"),
            ("ink", "dog", "g"), ("", "{cat|*dog}", "gsqe"), ("", "~dog", "gs"),
            ("solo", "*dog_ears", "gs"), ("series, alice, ink, scan", "", "s"), ("", "", "ge"),
        ]:
            with self.subTest(query=query, exclude=exclude, ratings=ratings):
                expected = filter_source_frame(self.frame, query=query, exclude=exclude, ratings=set(ratings))
                expected = expected.drop_duplicates("id")
                result = pool.match([self.a], query=query, exclude=exclude, ratings=ratings)
                self.assertEqual(self.sources(result), [(self.a, n) for n in expected.physical])
                self.assertEqual(result.rating_counts, {r: int((expected.rating == r).sum()) for r in ratings})

    def test_projection_join_and_rating_filter(self):
        reads, strings = [], []
        read, apply = pq.ParquetFile.read, SearchEngine._apply_filters

        def record_read(file, columns=None, **kwargs):
            reads.append(columns)
            return read(file, columns=columns, **kwargs)

        def record_filter(engine, frame, query, exclude):
            strings.extend(frame["tags_string"].tolist())
            return apply(engine, frame, query, exclude)

        with (patch.object(pq.ParquetFile, "read", record_read),
              patch.object(SearchEngine, "_apply_filters", record_filter)):
            empty = pool.match(self.files, ratings="gs", cache_dir=self.cache, workers=1)
            self.assertEqual((empty.cache, empty.scanned_files), ("off", 0))
            self.assertTrue(all(set(cols) == {"id", "rating"} for cols in reads))
            reads.clear()
            pool.match(self.files, ratings="g", query="solo", workers=1)
            self.assertTrue(all(set(cols) <= {"id", "rating", *SearchEngine.TAG_COLUMNS} for cols in reads))
        expected = SearchEngine()._build_tags_string(self.frame[self.frame.rating == "g"]).tolist()
        self.assertEqual(strings, expected + [",,,,solo, dog", ",,,,solo, cat"])
        self.assertFalse(self.cache.exists())

    def test_cache_modes_order_and_rating_dependent_duplicates(self):
        def run(directory, ratings="gs", query="solo"):
            return pool.match(self.files, ratings=ratings, query=query, cache_dir=directory, workers=2)

        off = run(None)
        cold = run(self.root / "cold")
        single = run(self.cache, "g")
        self.assertEqual(self.sources(single), [(self.a, 1), (self.a, 3), (self.b, 0)])
        with patch.object(pool.pc, "binary_join_element_wise", wraps=pool.pc.binary_join_element_wise) as join:
            partial = run(self.cache)
            self.assertEqual(sum(len(call.args[-2]) for call in join.call_args_list), 2)
        read = pq.ParquetFile.read
        with (patch.object(pool.pc, "binary_join_element_wise", side_effect=AssertionError("warm join")),
              patch.object(pq.ParquetFile, "read", autospec=True, side_effect=read) as reads):
            warm = run(self.cache, query=" solo ")
            self.assertEqual((warm.cache, warm.scanned_files), ("hit", 0))
            self.assertEqual(self.sources(run(self.root / "cold", "g")), self.sources(single))
            for call in reads.call_args_list:
                self.assertLessEqual(set(call.kwargs["columns"]), {"id", "rating"})
        for result, status in [(off, "off"), (cold, "miss"), (partial, "partial"), (warm, "hit")]:
            self.assertEqual(result.cache, status)
            self.assertEqual(result.scanned_files, 0 if status == "hit" else 2)
            self.assertEqual(result.total, 4)
            self.assertEqual(result.rating_counts, {"g": 2, "s": 2})
            self.assertEqual(self.sources(result), [(self.a, 0), (self.a, 1), (self.a, 3), (self.b, 2)])
            for count in [0, 3, 4, 12]:
                picks = result.pick(random.Random(17), count)
                self.assertEqual(picks, off.pick(random.Random(17), count))
                self.assertEqual(len(picks), count)
                self.assertEqual(len(set(picks[:4])), min(4, count))
                self.assertTrue(all(0 <= p < 4 for p in picks))
        self.assertNotEqual(warm.pick(random.Random(1), 12), warm.pick(random.Random(2), 12))

    def test_no_id_and_null_ratings(self):
        other = self.root / "other.parquet"
        pd.DataFrame({"rating": ["g", "g"], "general": ["solo", "solo"]}).to_parquet(other)
        for status in ["miss", "hit"]:
            result = pool.match([self.a, other, self.b], query="solo", cache_dir=self.cache)
            self.assertEqual(result.cache, status)
            self.assertEqual(self.sources(result), [(self.a, 1), (self.a, 3), (other, 0), (other, 1), (self.b, 0)])
        pd.DataFrame({"rating": [None], "general": [None]}).to_parquet(other)
        result = pool.match([other], query="solo")
        self.assertEqual((result.total, result.rating_counts, result.scanned_files), (0, {"g": 0}, 0))
        self.assertEqual(result.pick(random.Random(0), 3), [])

    def test_large_nullable_ids(self):
        big = 2 ** 60
        pd.DataFrame({"id": pd.array([big, big + 1, None, big], dtype="Int64"),
                      "rating": ["g"] * 4, "general": ["solo"] * 4}).to_parquet(self.a)
        pd.DataFrame({"id": [big + 1, big + 2], "rating": ["g", "g"],
                      "general": ["solo", "solo"]}).to_parquet(self.b)
        for _ in range(2):
            result = pool.match(self.files, query="solo", cache_dir=self.cache)
            self.assertEqual(self.sources(result), [(self.a, 0), (self.a, 1), (self.a, 2), (self.b, 1)])

    def test_row_reads_only_physical_group(self):
        result = pool.match(self.files, query="ink", ratings="g")
        self.assertEqual(result.source(1), (self.a, 5))
        expected = pd.read_parquet(self.a, use_threads=False).reset_index(drop=True).iloc[[5]].reset_index(drop=True)
        read = pq.ParquetFile.read_row_group
        with patch.object(pq.ParquetFile, "read_row_group", autospec=True, side_effect=read) as group:
            pd.testing.assert_frame_equal(result.row(1), expected)
            self.assertEqual([call.args[1] for call in group.call_args_list], [2])
        for bad in (-1, result.total):
            with self.assertRaises(IndexError):
                result.source(bad)

    def test_nulls_in_another_group(self):
        table = pa.table({"rating": ["g", "s"], "general": ["solo", None], "score": [7, None], "ok": [True, None]})
        pq.write_table(table, self.a, row_group_size=1)
        result = pool.match([self.a], query="solo")
        expected = pd.read_parquet(self.a, use_threads=False).iloc[[0]].reset_index(drop=True)
        pd.testing.assert_frame_equal(result.row(0), expected)

    def test_fingerprint_and_corruption(self):
        def run(query="solo", exclude="", files=None):
            return pool.match(files or self.files, query=query, exclude=exclude, cache_dir=self.cache)

        self.assertEqual(run().cache, "miss")
        entry, = self.cache.iterdir()
        data = entry.read_bytes()
        self.assertEqual(pool.cache_stats(self.cache), {"entries": 1, "bytes": len(data)})
        self.assertEqual(len(data), 32 + 2)  # 10 physical rows
        for invalid in [data[:-1], data[:-1] + bytes([data[-1] ^ 1]), b"foreign"]:
            entry.write_bytes(invalid)
            result = run()
            self.assertEqual((result.cache, result.total), ("miss", 3))
        self.assertEqual(run("SOLO").total, 0)
        self.assertEqual(run(exclude="dog").cache, "miss")
        self.assertEqual(run(files=self.files[::-1]).source(0), (self.b, 0))
        with patch.object(Path, "read_bytes", return_value=b"changed search rules"):
            self.assertEqual(run().cache, "miss")
        stamp = self.a.stat().st_mtime_ns + 10_000_000_000
        self.frame.assign(general="changed").to_parquet(self.a)
        os.utime(self.a, ns=(stamp, stamp))
        self.assertEqual(self.sources(run()), [(self.b, 0), (self.b, 1)])
        os.utime(self.a, ns=(stamp, stamp + 10_000_000_000))
        self.assertEqual(run().cache, "miss")

    def test_change_during_scan_and_failed_writes(self):
        scan = pool._scan

        def changed(path, *args):
            part = scan(path, *args)
            stamp = path.stat().st_mtime_ns + 10_000_000_000
            os.utime(path, ns=(stamp, stamp))
            return part

        with patch.object(pool, "_scan", changed):
            self.assertEqual(pool.match([self.a], query="solo", cache_dir=self.cache).total, 2)
        self.assertEqual(pool.cache_stats(self.cache)["entries"], 0)
        with patch.object(os, "replace", side_effect=PermissionError) as replace:
            self.assertEqual(pool.match([self.a], query="solo", cache_dir=self.cache).total, 2)
            replace.assert_called_once()
            self.assertEqual(list(self.cache.iterdir()), [])

    def test_changed_archive_during_hit(self):
        scan = pool._scan

        def changed(path, missing, *args):
            if not missing:
                self.frame.assign(general="different").to_parquet(path)
            return scan(path, missing, *args)

        pool.match([self.a], query="solo", cache_dir=self.cache)
        with patch.object(pool, "_scan", changed):
            result = pool.match([self.a], query="solo", cache_dir=self.cache)
        self.assertEqual(result.total, 0)
        self.assertEqual(pool.cache_stats(self.cache)["entries"], 1)

    def test_competing_writers(self):
        barrier, replace = Barrier(2), os.replace

        def together(src, dest):
            self.assertEqual(Path(src).parent, self.cache)
            barrier.wait(timeout=5)
            replace(src, dest)

        def run():
            return pool.match([self.a], exclude="dog", cache_dir=self.cache, workers=1)

        with patch.object(os, "replace", together), ThreadPoolExecutor(max_workers=2) as executor:
            jobs = [executor.submit(run) for _ in range(2)]
            self.assertEqual([job.result().cache for job in jobs], ["miss", "miss"])
        warm = run()
        self.assertEqual((warm.cache, warm.total), ("hit", 2))
        self.assertEqual(len(list(self.cache.iterdir())), 1)

    def test_lru_eviction(self):
        def run(n):
            return pool.match([self.b], query=str(n), cache_dir=self.cache)

        run(0)
        first, = self.cache.iterdir()
        run(1)
        second, = set(self.cache.iterdir()) - {first}
        for n in range(2, 64):
            run(n)
        foreign = self.cache / "agent-pool-foreign.bin"
        foreign.write_bytes(b"keep")
        for i, path in enumerate([foreign, first, second]):
            os.utime(path, (100 + i, 100 + i))
        self.assertEqual(run(0).cache, "hit")
        run(64)
        self.assertEqual(pool.cache_stats(self.cache)["entries"], 64)
        self.assertTrue(first.is_file())
        self.assertFalse(second.exists())
        self.assertEqual(foreign.read_bytes(), b"keep")

    def test_invalid_files(self):
        bad = self.root / "bad.parquet"
        for cache in (None, self.cache):
            for name in ("general", "rating"):
                self.frame.drop(columns=name).to_parquet(bad)
                with self.assertRaises(pool.PoolError) as error:
                    pool.match([self.a, bad], query="solo", cache_dir=cache)
                self.assertEqual(error.exception.code, "invalid_parquet")
            bad.write_bytes(b"not parquet")
            for path in [bad, self.root / "missing.parquet"]:
                with self.assertRaises(pool.PoolError) as error:
                    pool.match([self.a, path], query="solo", cache_dir=cache)
                self.assertEqual(error.exception.code, "missing_data")


if __name__ == "__main__":
    unittest.main()
