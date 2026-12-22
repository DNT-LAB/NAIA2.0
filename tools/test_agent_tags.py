"""The CLI's fast tag dictionary: same answers as the app's readers, and a snapshot that is only used when it fits."""
from contextlib import redirect_stdout
import gc
import gzip
import io
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.backend.server import autocomplete_commands as tags
from core import agent_tags, tag_index_disk_cache as disk
from core.runtime_paths import RuntimePaths
from core.tag_search_index import (KR_METADATA_FALLBACK_INDEX_PATH, KR_METADATA_FALLBACK_INDEX_SCHEMA_VERSION,
                                   TagSearchIndex)

RAW = {"library": {"_tag": "library", "freq": 9, "description": "도서관", "keywords_kr": "도서관", "_cat": ""},
       "book": {"_tag": "book", "freq": 5, "description": "책", "keywords_kr": "책", "_cat": ""}}


class Terms(unittest.TestCase):
    def test_every_answer_equals_the_parsed_file(self):
        if not KR_METADATA_FALLBACK_INDEX_PATH.is_file():
            self.skipTest("bundled term file is not in this checkout")
        with gzip.open(KR_METADATA_FALLBACK_INDEX_PATH, "rt", encoding="utf-8") as file:
            whole = json.load(file)["term_to_tags"]
        terms = agent_tags.TermFile.open(KR_METADATA_FALLBACK_INDEX_PATH)
        names = list(whole)
        awkward = [name for name in names if any(mark in name for mark in '"\\[]')][:40]
        brackets = [name for name in names if any("]" in tag or '"' in tag for tag in whole[name])][:20]
        for name in [names[0], names[-1], *awkward, *brackets, *random.Random(1).sample(names, 150)]:
            self.assertEqual(terms.get(name), whole[name], name)
        self.assertEqual(terms.get("도서관없는낱말", ()), ())

    def test_quotes_and_brackets(self):
        with tempfile.TemporaryDirectory(prefix="naia-cli-terms-") as folder:
            path = Path(folder) / "terms.json.gz"
            index = {'say "hi': ["wrong"], "hi": ["a]", "b [c]", '"q"]'], "x": []}
            TagSearchIndex._write_metadata_index_payload(path, {
                "schema_version": KR_METADATA_FALLBACK_INDEX_SCHEMA_VERSION, "kind": "kr_metadata_fallback_terms",
                "term_to_tags": index})
            terms = agent_tags.TermFile.open(path)
            for name, value in index.items():
                self.assertEqual(terms.get(name), value)
            TagSearchIndex._write_metadata_index_payload(path, {"schema_version": -1, "term_to_tags": index})
            self.assertIsNone(agent_tags.TermFile.open(path))
            path.write_bytes(b"broken")
            self.assertIsNone(agent_tags.TermFile.open(path))


class Snapshot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="naia-cli-tags-")
        self.addCleanup(temp.cleanup)
        self.source = RuntimePaths(ROOT, ROOT, Path(temp.name), False)
        self.value, self.builds, self.clean = "one", 0, True

        def fingerprint(*args):
            return disk.Fingerprint(self.value, "a" * 64, ROOT, (), {})

        def build(context):
            if getattr(context, "tag_search_index", None) is not None:
                return context.tag_search_index
            self.builds += 1
            raw = {key: dict(row) for key, row in RAW.items()}
            context.kr_tags_raw = raw
            context._tag_cache_raw = raw if self.clean else None
            context.tag_search_index = TagSearchIndex.from_raw_tag_records(raw)
            return context.tag_search_index

        for target, name, value in ((disk, "fingerprint", fingerprint), (tags, "ensure_tag_search_index", build),
                                    (agent_tags, "_loaded", False)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def session(self):
        return SimpleNamespace(repo_root=ROOT, runtime_paths=self.source, autocomplete_state=SimpleNamespace(kr_tags_loaded=False))

    def prepare(self):
        context = self.session()
        with redirect_stdout(io.StringIO()):
            return agent_tags.prepare(context, self.source), context

    def own(self):
        return sorted((self.source.cache_dir / agent_tags.FOLDER).rglob("*.cache"))

    def test_second_call_reads_the_snapshot_and_changed_data_does_not(self):
        self.assertEqual(self.prepare()[0], "built")
        origin, context = self.prepare()
        self.assertEqual((origin, self.builds), ("cli", 1))
        self.assertEqual([row["tag"] for row in tags.search_kr_tags(context, "도서관")][:1], ["library"])
        self.assertTrue(context.autocomplete_state.kr_tags_loaded)
        self.value = "two"
        self.assertEqual((self.prepare()[0], self.builds), ("built", 2))
        self.assertTrue(gc.isenabled())

    def test_the_apps_snapshot_is_used_and_never_written(self):
        self.prepare()
        self.assertFalse((self.source.cache_dir / "tag_index").exists())
        built = self.session()
        index = tags.ensure_tag_search_index(built)
        disk.write_cache(self.source.cache_dir, disk.fingerprint(), built.kr_tags_raw, index)
        self.assertEqual(self.prepare()[0], "app")

    def test_a_dictionary_read_with_warnings_is_not_kept(self):
        self.clean = False
        self.prepare()
        self.assertEqual((self.prepare()[0], self.own()), ("built", []))

    def test_old_snapshots_of_other_folders_are_removed(self):
        folder = self.source.cache_dir / agent_tags.FOLDER / "tag_index"
        folder.mkdir(parents=True)
        for age in (300, 200, 100):
            file = folder / f"autocomplete-{age}.cache"
            file.write_bytes(b"x")
            os.utime(file, (time.time() - age,) * 2)
        self.prepare()
        self.assertEqual(sorted(file.name for file in self.own()), ["autocomplete-100.cache", "autocomplete-" + "a" * 16 + ".cache"])

    def test_quick_exit_only_after_the_index_was_loaded(self):
        with patch.object(agent_tags.os, "_exit") as leave:
            agent_tags.exit_after(3)
            leave.assert_not_called()
            self.prepare()
            agent_tags.exit_after(3)
            leave.assert_called_once_with(3)

    def test_words(self):
        self.assertEqual(agent_tags.words(" 책, 안경 ,,책"), ["책", "안경"])


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    unittest.main()
