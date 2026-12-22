"""`event-map narrow` and --include: the calculation of the app's Draft Mode as single calls, on a tiny real index."""
from array import array
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import agent_cli as cli
from core.event_map.index import SCHEMA
from core.event_map.pack import PackWriter
from tools.build_event_map_index import encode_sorted

NAMES = ["1girl", "solo", "1boy", "long hair", "very long hair", "solo focus", "smile", "window", "glasses", "hat", "witch hat"]
PARTS = ["g_1girl_solo", "s_1girl_solo", "g_1girl_1boy", "e_1girl_solo"]
# (partition, tags): four general posts, one sensitive, one explicit
POSTS = [(0, [0, 1, 3, 6, 7]), (0, [0, 1, 4, 6]), (0, [0, 1, 6, 10]), (2, [0, 2, 5, 6, 8]), (1, [0, 1, 6, 9]), (3, [0, 1, 8])]


def write_index(path: Path) -> None:
    postings: dict[int, list[int]] = {tid: [] for tid in range(len(NAMES))}
    offsets, body, parts = array("I", [0, 0]), array("H"), bytearray([0])
    for rid, (part, tids) in enumerate(POSTS, 1):
        body.extend(tids)
        offsets.append(len(body))
        parts.append(part)
        for tid in tids:
            postings[tid].append(rid)
    path.parent.mkdir(parents=True)
    writer = PackWriter(path)
    writer.add("body", body.tobytes())
    writer.add("offsets", offsets.tobytes())
    writer.add("partitions", bytes(parts))
    pointers = array("Q", [0])
    writer.begin("postings")
    for tid in range(len(NAMES)):
        blob = zlib.compress(encode_sorted(postings[tid]), 6)
        writer.write(blob)
        pointers.append(pointers[-1] + len(blob))
    writer.end()
    writer.add("post_index", pointers.tobytes())
    writer.add_json("tags", [[name, len(postings[tid]), "population" if tid < 3 else "actor_state", "general"]
                             for tid, name in enumerate(NAMES)])
    writer.add_json("meta", {"schema": SCHEMA, "state": "ready", "record_width": 2, "records": len(POSTS),
                             "tags": len(NAMES), "partitions": PARTS})
    writer.close()


class Narrow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="naia-cli-narrow-")
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "profile"
        write_index(self.data / "data" / "event_map" / "event_map.naiamap")
        (self.data / "save" / "event_map").mkdir(parents=True)
        self.draft = self.data / "save" / "event_map" / "draft.json"
        self.draft.write_text('{"mine": "do not touch"}', encoding="utf-8")
        env = patch.dict(os.environ, {"APPDATA": temp.name})
        env.start()
        self.addCleanup(env.stop)
        for key in ("NAIA_USER_DATA_DIR", "NAIA_PORTABLE", "NAIA_EVENT_MAP_INDEX"):
            os.environ.pop(key, None)

    def call(self, *args):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(io.StringIO()):
            code = cli.main(["--user-data", str(self.data), *map(str, args)])
        return code, json.loads(output.getvalue())

    def ok(self, *args):
        code, body = self.call(*args)
        self.assertEqual(code, 0, body)
        self.assertEqual(self.draft.read_text(encoding="utf-8"), '{"mine": "do not touch"}')
        return body["result"]

    def fails(self, expected, *args):
        code, body = self.call(*args)
        self.assertNotEqual(code, 0, body)
        self.assertEqual(body["error"]["code"], expected, body)
        return body["error"]

    def test_words_match_parts_of_names_and_a_star_only_that_tag(self):
        part = self.ok("event-map", "narrow", "--include", "solo")
        self.assertEqual((part["remaining"], part["include"][0]["such_as"]), (4, ["solo", "solo focus"]))
        exact = self.ok("event-map", "narrow", "--include", "*solo")
        self.assertEqual((exact["remaining"], exact["include"][0]["term"]), (3, "*solo"))
        self.assertEqual(exact["by_rating"], {"g": 3, "s": 1, "q": 0, "e": 1})
        self.assertEqual({row["tag"]: row["count"] for row in exact["tags"]}["smile"], 3)

    def test_what_a_count_promises_is_what_the_next_call_gives(self):
        first = self.ok("event-map", "narrow", "--include", "*1girl", "--limit", 50)
        for row in first["tags"]:
            code, body = self.call("event-map", "narrow", "--include", f"*1girl, *{row['tag']}")
            self.assertEqual(body["result"]["remaining"], row["count"], row)
            if first["remaining"] > row["count"]:
                left = self.ok("event-map", "narrow", "--include", "*1girl", "--exclude", f"*{row['tag']}")
                self.assertEqual(left["remaining"], first["remaining"] - row["count"], row)

    def test_exclude_ratings_and_persons(self):
        self.assertEqual(self.ok("event-map", "narrow", "--exclude", "hat")["remaining"], 3)
        self.assertEqual(self.ok("event-map", "narrow", "--exclude", "*hat")["remaining"], 4)
        self.assertEqual(self.ok("event-map", "narrow", "--include", "smile", "--ratings", "gsqe")["remaining"], 5)
        self.assertEqual(self.ok("event-map", "narrow", "--persons", "1girl_1boy")["remaining"], 1)
        self.assertEqual(self.ok("event-map", "narrow", "window", "--include", "smile")["tags_total"], 1)
        self.assertEqual(self.ok("event-map", "narrow", "--limit", 0)["tags"], [])

    def test_permanent_exclusion(self):
        (self.data / "save" / "remote_web_filter_state.json").write_text('{"exclude_permanent": "witch hat"}', encoding="utf-8")
        result = self.ok("event-map", "narrow")
        self.assertEqual((result["remaining"], result["permanent_exclude"], result["permanently_excluded_posts"]), (3, "witch hat", 1))
        self.assertEqual(self.ok("event-map", "narrow", "--no-permanent-exclude")["remaining"], 4)
        self.fails("no_matches", "event-map", "narrow", "--include", "*witch hat")

    def test_failures_name_the_term(self):
        error = self.fails("unknown_terms", "event-map", "narrow", "--include", "smile, nothere", "--exclude", "{a|b}")
        self.assertEqual(error["details"]["unknown"], ["nothere", "{a|b}"])
        error = self.fails("no_matches", "event-map", "narrow", "--include", "smile, *glasses, *window")
        self.assertEqual((error["details"]["term"], error["details"]["posts_before"]), ("*window", 1))
        error = self.fails("no_matches", "random", "--include", "*hat")
        self.assertEqual(error["details"]["posts_in_each_rating"], {"g": 0, "s": 1, "q": 0, "e": 0})
        self.fails("rating_in_query", "event-map", "narrow", "--include", "rating:general")
        self.fails("invalid_arguments", "event-map", "narrow", "--include", "smile", "--exclude", "smile")
        self.fails("invalid_arguments", "event-map", "narrow", "--persons", "nobody")
        self.ok("event-map", "narrow", "--include", "smile, smile")

    def test_options_that_do_not_belong_together(self):
        for args in (("event-map", "narrow", "--pins", "smile"), ("event-map", "explore", "--pins", "smile", "--include", "hat"),
                     ("random", "--include", "smile", "--pins", "hat"), ("random", "--include", "smile", "--query", "hat"),
                     ("generate", "--prompt", "x", "--include", "smile", "--output", "x.png"),
                     ("event-map", "narrow", "--limit", 201)):
            self.fails("invalid_arguments", *args)

    def test_random_draws_different_matching_posts_and_protects_the_included_tag(self):
        presets = self.data / "save" / "presets" / "NAI"
        presets.mkdir(parents=True)
        result = self.ok("random", "--include", "*smile, *solo", "--count", 5, "--random-seed", 1)
        self.assertEqual((result["matched_rows"], result["dataset"]["include"]), (3, ["*smile", "*solo"]))
        first = [item["prompt"] for item in result["items"][:3]]
        self.assertEqual(sum("witch hat" in text for text in first), 1)   # every matching post once before any repeats
        self.assertEqual(sum("window" in text for text in first), 1)
        for item in result["items"]:
            self.assertIn("smile", item["prompt"])
            self.assertNotIn("glasses", item["prompt"])
        again = self.ok("random", "--include", "*smile, *solo", "--count", 5, "--random-seed", 1)
        self.assertEqual([item["prompt"] for item in again["items"]], [item["prompt"] for item in result["items"]])

    def test_rows_are_marked_like_draft_rows(self):
        from core import agent_explore
        args = cli.parse_args(["--user-data", str(self.data), "random", "--include", "*window"])
        with redirect_stdout(io.StringIO()), cli.isolated_session(args, []) as (context, source):
            rows, _ = agent_explore.draw_narrowed_rows(context, source, args, 1)
        self.assertEqual(rows[0]["draft_protected"], ["window", "rating:general"])
        self.assertEqual((rows[0]["rating"], rows[0]["draft_extra"]), ("g", ""))

    def test_json_request_takes_lists(self):
        request = {"command": "event-map", "action": "narrow", "include": ["*solo", "smile"], "exclude": ["*witch hat"]}
        with patch("sys.stdin", io.StringIO(json.dumps(request))):
            self.assertEqual(self.ok("run", "-")["remaining"], 2)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    unittest.main()
