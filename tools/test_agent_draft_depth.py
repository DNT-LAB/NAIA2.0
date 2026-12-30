"""Draft depth, the Assist repair turn, and character-only archive research. No app or provider."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import test_agent_narrow as tiny
from core import agent_cli as cli, agent_mcp, agent_character_research
from core.event_map.draft import EventMapDraft

NAMES = ["1girl", "solo", "2girls", "beach", "ball", "sky", "cloud", "ocean", "smile", "rain", "walking",
         "umbrella", "running", "shoulder carry", "covering another's eyes", "holding ball", "book", "reading"]
PARTS = ["g_1girl_solo", "g_2girls", "s_2girls"]
POSTS = [
    *[(1, [2, 3, 4, 5, 6, 7, 12, 13, 14, 15])] * 10,
    *[(1, [2, 3, 4, 5, 7, 12, 13, 14, 15])] * 6,
    *[(1, [2, 3, 4, 5, 8, 12, 13, 14, 15])] * 4,
    *[(1, [2, 3, 4, 8, 12, 13, 14, 15])] * 2,
    *[(1, [2, 3, 5])] * 6,
    *[(2, [2, 3, 4, 6, 7])] * 5,
    *[(0, [0, 1, 3, 4, 6, 8])] * 4,
    *[(0, [0, 1, 9, 10, 11, 12])] * 13,
]


class Depth(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="naia-depth-")
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "profile"
        with patch.multiple(tiny, NAMES=NAMES, PARTS=PARTS, POSTS=POSTS):
            tiny.write_index(self.data / "data/event_map/event_map.naiamap")
        self.draft = self.data / "save/event_map/draft.json"
        self.draft.parent.mkdir(parents=True)
        self.draft.write_bytes(b'{"user":"preserve"}')
        for change in (patch.dict(os.environ, {"APPDATA": temp.name, "NAIA_CLI_NO_BROWSER": "1"}),
                       patch("core.agent_profile.data_folders", side_effect=lambda source, *a, **k: [(source.data_dir, "profile")]),
                       patch("core.agent_scenes.evidence", return_value={})):
            change.start()
            self.addCleanup(change.stop)
        for key in ("NAIA_EVENT_MAP_INDEX", "NAIA_CLI_SESSION", "NAIA_USER_DATA_DIR", "NAIA_PORTABLE"):
            os.environ.pop(key, None)

    def call(self, *args, error=None):
        body, code = cli.respond(["--user-data", str(self.data), "--mode", "NAI", *args])
        self.assertEqual(self.draft.read_bytes(), b'{"user":"preserve"}')
        if error:
            self.assertEqual(body.get("error", {}).get("code"), error, str(body)[:450])
            self.assertNotEqual(code, 0)
            return body["error"]
        self.assertEqual(code, 0, str(body)[:450])
        return body["result"]

    def test_recounts_sampled_shortlist_and_continues_each_depth(self):
        original = EventMapDraft.remaining_tags

        def sampled(*a, **k):
            batch = original(*a, **k)
            batch["sampled"] = True
            for row in batch["items"]:
                row.update(count=70000, share=5, lift=9000)
            return batch
        with patch.object(EventMapDraft, "remaining_tags", sampled):
            result = self.call("draft", "beach, ball", "--people", "2", "--exclude", "*smile", "--depth", "2")
        self.assertEqual(result["exact_posts"], 16)
        self.assertTrue(result["depths"])
        subset = [tags for part, tags in POSTS if part == 1 and 3 in tags and 4 in tags and 8 not in tags]
        for level in result["depths"]:
            self.assertTrue(level["shortlist_sampled"])
            self.assertEqual(level["before"], len(subset))
            for tag in level["candidates"]:
                index = NAMES.index(tag["tag"])
                count = sum(index in p for p in subset)
                base = sum(index in p for _, p in POSTS)
                self.assertEqual(tag["count"], count)
                self.assertAlmostEqual(tag["lift"], count / len(subset) * len(POSTS) / base, places=3)
            subset = [p for p in subset if NAMES.index(level["chosen"]) in p]
            self.assertEqual(len(subset), level["after"])
            again = self.call("draft", "--from", level["result"])
            self.assertEqual(again["posts"], len(subset))
            self.assertIn(level["chosen"], again["counted_tags"])
            self.assertEqual(again["people"], 2)

    def test_ambiguous_term_needs_a_grounded_assist_turn_before_use(self):
        with patch("core.agent_compose._korean_tags", return_value=[]):
            first = self.call("draft", "beach, 미확인행동하는", "--people", "2")
        self.assertIsNone(first["exact_posts"])
        self.assertEqual(first["intent"]["unresolved"], ["미확인행동하는"])
        self.assertEqual(first["depths"], [])
        self.call("random", "--from", first["result"], error="intent_unresolved")
        self.call("draft", "--from", first["result"], "--resolve", '[{"ko":"other","en":"sky"}]', error="invalid_arguments")
        resolved = self.call(*agent_mcp.command("explore", {"from": first["result"], "resolve": [
            {"ko": "미확인행동하는", "en": "ball"}]}, self.data))
        self.assertEqual((resolved["intent"]["status"], resolved["exact_posts"], resolved["people"]), ("ready", 22, 2))
        self.assertEqual(resolved["intent"]["interpreted"], {"미확인행동하는": "ball"})
        self.assertIn("ball", self.call("random", "--from", resolved["result"])["prompt"])
        self.call("random", "--from", first["result"], error="intent_unresolved")

    def test_no_unasked_activity_and_a_separate_path_per_case(self):
        rows = [{"scene": "beach, ball, passing the ball to each other", "people": 2, "count": 2, "depth": 2},
                {"scene": "rain, walking, umbrella", "people": 1, "depth": 1}]
        result = self.call("random", "--cases", json.dumps(rows), "--random-seed", "33")
        self.assertEqual(result["count"], 3)
        for case in result["cases"]:
            for item in case.get("items", [case]):
                text = item["prompt"]
                for forbidden in ("shoulder carry", "holding ball", "covering another's eyes", "running"):
                    self.assertNotIn(forbidden, text)
                if case["case"] == 1:
                    self.assertIn("passing the ball to each other", text)
                    self.assertIn("2girls", text)
                    self.assertEqual(len(item["depths"]), 2)
                else:
                    self.assertIn("walking", text)
                    self.assertIn("umbrella", text)
                    self.assertIn("1girl", text)
                for layer in item["depths"]:
                    self.assertGreater(layer["after"], 0)
                    self.assertLessEqual(layer["after"], layer["before"])
                    self.assertIsInstance(layer["in_prompt"], bool)
        self.call("random", "--scene", "rain", "--depth", "6", error="invalid_arguments")
        self.call("random", "--scene", "rain", "--depth", "2", "--no-post", error="invalid_arguments")

    def test_compound_activity_is_not_a_light_verb_and_ambiguous_nouns_stay_in_context(self):
        def translate(context, source, word, knows, **kwargs):
            return {"해변에서": ["beach"], "해변": ["beach"]}.get(word, [])
        with patch("core.agent_compose._korean_tags", side_effect=translate):
            first = self.call("draft", "해변에서 공놀이하는 두 사람")
            self.assertEqual((first["posts"], first["people"]), (22, 2))
            self.assertIn("playing with a ball", first["written_as_words"])
            self.assertIsNone(first["exact_posts"])
            self.assertIn("playing with a ball", self.call("random", "--from", first["result"])["prompt"])
            other = self.call("draft", "공이 두 사람 사이 공중에 떠 있음")
            self.assertEqual(other["counted_tags"], ["ball"])
            self.assertIn("ball in midair between them", other["written_as_words"])
            self.assertNotIn("holding ball", str(other["depths"]))
            self.call("random", "--scene", "해변에서 미확인행동하는 두 사람", error="words_not_understood")

    def test_multiple_interpretations_cannot_silently_drop_a_pending_term(self):
        with patch("core.agent_compose._korean_tags", return_value=[]):
            start = self.call("draft", "beach, 애매단어, 불명단어", "--people", "2")
        partial = self.call("draft", "--from", start["result"], "--resolve", '[{"ko":"애매단어","en":"ball"}]')
        self.assertEqual(partial["intent"]["unresolved"], ["불명단어"])
        self.assertIsNone(partial["exact_posts"])
        self.call("random", "--from", partial["result"], error="intent_unresolved")
        final = self.call("draft", "--from", partial["result"], "--resolve", '[{"ko":"불명단어","en":"cloud"}]')
        self.assertEqual(final["exact_posts"], 10)
        self.assertEqual(final["intent"]["status"], "ready")
        self.assertEqual(self.call("random", "--from", final["result"], "--depth", "1", "--people", "2")["made_from"]["people"], 2)

    def test_unverified_guess_stays_pending_until_resolved_or_explicitly_literal(self):
        with patch("core.agent_compose._korean_tags", return_value=[]):
            first = self.call("draft", "beach, 책멍모드", "--people", "1")
        guess = {"ko": "책멍모드", "en": "book daze"}
        attempt = self.call("draft", "--from", first["result"], "--resolve", json.dumps([guess]))
        self.assertEqual(attempt["intent"]["unverified"], {"책멍모드": "book daze"})
        self.assertEqual(attempt["intent"]["status"], "resolve")
        self.assertEqual(attempt["depths"], [])
        self.call("random", "--from", attempt["result"], error="intent_unresolved")
        self.call("generate", "--scene", "", "--from", attempt["result"], "--dry-run", error="intent_unresolved")
        self.call("draft", "--from", attempt["result"], "--resolve", json.dumps([{**guess, "literal": "true"}]), error="invalid_arguments")
        confirmed = self.call(*agent_mcp.command("explore", {"from": attempt["result"], "resolve": [{**guess, "literal": True}]}, self.data))
        self.assertEqual(confirmed["intent"]["status"], "ready")
        self.assertIsNone(confirmed["exact_posts"])
        self.assertIn("book daze", self.call("random", "--from", confirmed["result"])["prompt"])

    def test_requested_weather_and_open_umbrella_are_not_reversed(self):
        from core import agent_compose, agent_draft
        known = {"street", "rain", "umbrella", "closed umbrella", "walking"}
        good = agent_compose.read_words(None, None, "rainy street, umbrella, walking", known.__contains__)
        self.assertEqual([r["tag"] for r in good], ["rain", "street", "umbrella", "walking"])
        for conflict in ("closed umbrella", "broken umbrella", "blue sky"):
            self.assertTrue(agent_draft._conflict(conflict, {r["tag"] for r in good}))
        exact = agent_compose.read_words(None, None, "closed umbrella", known.__contains__)
        self.assertEqual(exact[0]["tag"], "closed umbrella")
        known.add("rainy street")
        self.assertEqual(agent_compose.read_words(None, None, "rainy street", known.__contains__)[0]["tag"], "rainy street")

    def test_each_call_rotates_but_explicit_seeds_and_previous_results_are_stable(self):
        opts = ("random", "--scene", "beach, ball", "--people", "2", "--depth", "1")
        with patch("core.agent_draft.random.choices", side_effect=lambda rows, **kwargs: [rows[0]]):
            first = self.call(*opts)["depths"][0]["chosen"]
            second = self.call(*opts)["depths"][0]["chosen"]
        self.assertNotEqual(first, second)
        seeded = self.call(*opts, "--random-seed", "21")
        self.call(*opts)
        self.assertEqual(seeded["depths"], self.call(*opts, "--random-seed", "21")["depths"])

    def test_bare_random_and_generation_have_the_same_draft_path(self):
        options = ("--depth", "2", "--people", "2", "--random-seed", "45")
        sample = self.call("random", *options)
        with patch.dict(os.environ, {"NAIA_CLI_TEST_TOKEN": "pst-test-not-real"}):
            preview = self.call("--credential-env", "NAIA_CLI_TEST_TOKEN", "generate", "--random", "--dry-run",
                                "--model", "nai:NAID5F", *options)
        self.assertEqual(sample["made_from"]["method"], "draft")
        self.assertEqual(sample["depths"], preview["depths"])
        self.assertEqual(sample["prompt"], preview["prompt"])
        self.assertIsNone(cli.parse_args(["generate", "--random", "--query", "sky"]).scene)
        self.assertIsNone(cli.parse_args(["generate", "--random", "--pins", "sky"]).scene)

    def test_deep_research_requires_a_specific_character(self):
        self.call("characters", "랜덤 캐릭터", "--limit", "1", "--deep", error="invalid_arguments")

    def test_variants_do_not_just_permute_the_same_choices(self):
        # Force reversed choices from the same pool if available. The second
        # path has another valid final chip, so it should use it instead.
        wanted = iter(["sky", "ocean", "ocean", "sky"])
        def choose(options, **kwargs):
            tag = next(wanted)
            return [next((row for row in options if row["tag"] == tag), options[0])]
        with patch("core.agent_draft.random.choices", side_effect=choose):
            result = self.call("random", "--scene", "beach, ball", "--people", "2", "--depth", "2",
                               "--count", "2", "--random-seed", "27")
        left, right = [[step["chosen"] for step in item["depths"]] for item in result["items"]]
        self.assertEqual(left, ["sky", "ocean"])
        self.assertEqual(right[0], "ocean")
        self.assertEqual(len(right), 2)
        self.assertNotEqual(set(left), set(right))
        constrained = self.call("random", "--scene", "rain, umbrella, walking", "--people", "1", "--count", "2")
        self.assertEqual(constrained["items"][0]["prompt"], constrained["items"][1]["prompt"])
        self.assertEqual(constrained["items"][1]["same_prompt_as"], 1)


class Responses(unittest.TestCase):
    def test_random_character_after_a_ranked_page_prefers_unseen_rows(self):
        from core import agent_characters as characters
        session = SimpleNamespace(name="test", data={}, update=lambda change: change(session.data))
        service = SimpleNamespace(GROUP_ALL="", build_list=lambda *a, **kw: {"total": 12, "items": []})
        plan = {"query": "one", "include": [], "exclude": [], "genders": None}
        characters._remember_page(session.data, plan, 0, 4)
        characters._remember_page(session.data, plan, 4, 4)
        order = characters._draw(service, plan, session, 4)
        self.assertEqual(set(characters._order(order, 12)[:4]), {8, 9, 10, 11})
        self.assertEqual(characters._draw(service, {**plan, "query": "two"}, session, 4)["seen"], [])
        session.data["draft_recent"] = ["rain"]
        cli.session_command(session, SimpleNamespace(action="clear"))
        self.assertNotIn("drawn", session.data)
        self.assertNotIn("draft_recent", session.data)

    def test_mcp_trimming_keeps_all_depths_and_repairs(self):
        self.assertEqual(json.loads(agent_mcp.written({"items": 17})), {"items": 17})
        steps = [{"depth": n, "before": 10, "chosen": "sky", "after": 9, "lift": 1.3,
                  "candidates": [{"tag": "too long " * 500}]} for n in range(1, 6)]
        answer = {"cases": [{"case": case, "result": "r" + str(case), "intent": {"unresolved": ["용어"]},
                             "depths": steps, "read": ["a" * 5000]} for case in range(1, 11)]}
        written = agent_mcp.written(answer)
        self.assertLessEqual(len(written), agent_mcp.MOST)
        rows = json.loads(written)["cases"]
        self.assertEqual([len(row["depths"]) for row in rows], [5] * 10)
        self.assertTrue(all(row.get("unresolved", row.get("intent", {}).get("unresolved")) == ["용어"] for row in rows))
        many = {"items": [{"depths": steps, "prompt": "long " * 4000, "image": f"g{i}"} for i in range(10)]}
        self.assertEqual([r["image"] for r in json.loads(agent_mcp.written(many))["items"]], [f"g{i}" for i in range(10)])

    def test_boost_exclusions_are_private_and_preset_settings_survive(self):
        from core.agent_draft import filter_boost
        from core.headless_prompt_boost_service import get_headless_prompt_boost_service
        context = SimpleNamespace()
        original = {"hidden_tags": ["before"], "weight": 1.15}
        filter_boost(context, ["unwanted"])
        with patch("core.headless_prompt_boost_service.load_e621_settings", return_value=original):
            service = get_headless_prompt_boost_service(context)
            service._refresh_e621_settings()
            self.assertEqual(service._e621_settings["hidden_tags"], ["before", "unwanted"])
            self.assertEqual(original["hidden_tags"], ["before"])
        request = agent_mcp.command("random_prompt", {"scene": "rain", "leave_out": "unwanted"}, Path())
        self.assertIn("--leave-out=unwanted", request)


class Archive(unittest.TestCase):
    def test_character_column_not_any_match_and_distinct_posts_only(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = SimpleNamespace(project_root=ROOT)
            files = []
            for i, rows in enumerate((
                [(1, "tenko_shibuki, other one, other one", "weapon, sword, sword", "g"),
                 (2, "other two", "tenko shibuki, gun", "g"), (3, "tenko shibuki cosplay", "gun", "g")],
                [(1, "tenko shibuki, duplicate", "dagger", "g"), (4, "TENKO SHIBUKI, other two", "sword, gun", "g"),
                 (5, "tenko shibuki", "axe", "s"), (6, "tenko shibuki", "sunlight", "g")])):
                file = folder / f"{i}.parquet"
                pq.write_table(pa.table(dict(zip(("id", "character", "general", "rating"), zip(*rows)))), file, row_group_size=2)
                files.append(str(file))
            args = SimpleNamespace(parquet=files, ratings="g", limit=5)
            result = agent_character_research.investigate(source, args, "tenko shibuki")
            self.assertEqual((result["posts"], result["posts_with_others"]), (3, 2))
            self.assertEqual([row["tag"] for row in result["companions"]], ["other one", "other two"])
            self.assertEqual([(row["tag"], row["posts"]) for row in result["weapons"]], [("sword", 2), ("gun", 1)])
            self.assertEqual(result["weapon_tag_posts"], 1)
            self.assertEqual((result["weapon_tag_without_type_posts"], result["weapon_tag_with_type_posts"]), (0, 1))
            self.assertEqual((result["posts_with_any_weapon"], result["posts_with_weapon_type"]), (2, 2))
            self.assertAlmostEqual(result["weapons"][0]["share"], 2 / 3, places=5)
            args.limit = 1
            limited = agent_character_research.investigate(source, args, "tenko shibuki")
            self.assertEqual((limited["weapon_types_total"], limited["weapon_types_omitted"], limited["weapon_type_tag_hits"]), (2, 1, 3))
            self.assertEqual((limited["companion_tags_total"], limited["companion_tags_omitted"]), (2, 1))
            self.assertEqual(limited["posts_with_any_weapon"], 2)
            self.assertEqual(limited["weapons"], result["weapons"][:1])
            args.ratings = "gs"
            self.assertEqual(agent_character_research.investigate(source, args, "tenko shibuki")["posts"], 4)
            request = agent_mcp.command("character", {"query": "tenko shibuki", "deep": True, "ratings": "g"}, folder)
            self.assertIn("--deep", request)
            result = cli.respond(["--user-data", str(folder), *request[:-2], "--parquet", files[0], *request[-2:]])[0]
            self.assertEqual(result["result"]["research"]["posts"], 1, str(result)[:300])


if __name__ == "__main__":
    unittest.main()
