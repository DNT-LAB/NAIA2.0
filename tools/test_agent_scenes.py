"""`explore`: the user's words -> tags, posts left, tags to add, usual scenes; and drawing from such a result.

A tiny real event map with the bundled dictionaries, no archive, no engine."""
from __future__ import annotations

import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import test_agent_narrow as tiny  # noqa: E402
from core import agent_cli, agent_compose, agent_mcp  # noqa: E402
from core.agent_scenes import stems  # noqa: E402

NAMES = ["1girl", "solo", "library", "book", "reading", "holding book", "rain", "umbrella", "street", "tiptoes", "smile", "black hair", "wet", "forest", "open mouth", "russia", "crested ibis", "odd one out"]
PARTS = ["g_1girl_solo", "s_1girl_solo"]


def post(part, text):
    return part, sorted(NAMES.index(name) for name in ("1girl, solo, " + text).split(", "))


POSTS = [*[post(0, "rain, umbrella, street, smile")] * 4, *[post(0, "rain, umbrella, forest")] * 3, *[post(0, "rain, wet")] * 2,
         post(0, "library, reading, book, black hair, open mouth, russia, crested ibis, odd one out"), post(0, "library, holding book, book, tiptoes"),
         *[post(1, "tiptoes, library")] * 9]


class Explore(tiny.Narrow):
    def setUp(self):
        for name, value in (("NAMES", NAMES), ("PARTS", PARTS), ("POSTS", POSTS)):
            change = patch.object(tiny, name, value)
            change.start()
            self.addCleanup(change.stop)
        super().setUp()
        for change in (patch.object(agent_compose, "ENOUGH", 1), patch.dict(os.environ, {"NAIA_CLI_NO_BROWSER": "1"}),
                       patch("core.agent_profile.data_folders", side_effect=lambda source, *rest, **more: [(source.data_dir, "profile")])):
            change.start()
            self.addCleanup(change.stop)

    def explore(self, *words):
        return self.ok("--mode", "NAI", "explore", *words)

    def test_draft_checks_both_dictionaries_without_mixing_related_tags_into_the_query(self):
        from types import SimpleNamespace
        service = SimpleNamespace(_ensure_loaded=lambda: True, tag_card=lambda word: {
            "tag": word, "kor": "도서관", "description": "책을 읽는 곳", "broader": [], "narrower": [], "together": [{"tag": "bookshelf"}]})
        with patch("core.agent_tags.prepare", side_effect=lambda ctx, _: setattr(ctx, "kr_tags_raw", {"library": {}})), \
             patch("core.agent_tags.lookup", return_value={"tags": [{"tag": "library", "desc": "도서관"}]}), \
             patch("core.e621_event_service.E621EventService", return_value=service):
            found = self.ok("draft", "library")
            self.assertEqual(found["counted_tags"], ["library"])
            self.assertEqual(found["dictionary"][0]["matches"][0]["desc"], "도서관")
            self.assertEqual(found["e621"][0]["together"], ["bookshelf"])
            service._ensure_loaded = lambda: False
            self.assertTrue(self.ok("draft", "library")["e621"]["unavailable"])
            self.assertNotIn("dictionary", self.explore("library"))

    def test_the_users_korean_words_become_tags_that_narrow_posts(self):
        found = self.explore("비, 우산")
        self.assertEqual([(row["said"], row["tag"], row["posts_left"]) for row in found["read"]], [("비", "rain", 9), ("우산", "umbrella", 7)])
        self.assertEqual((found["posts"], found["posts_by_rating"]["g"]), (7, 7))
        add = {row["tag"]: row["posts"] for row in found["add"]}
        self.assertEqual((add["street"], add["forest"]), (4, 3))
        self.assertFalse({"rain", "umbrella", "1girl", "solo"} & set(add), "used already, or on every post")

    def test_scenes_differ_and_one_can_be_drawn_with_a_character(self):
        found = self.explore("rain")
        name = found["result"]
        scenes = {row["scene"]: row for row in found["scenes"]}
        self.assertEqual(list(scenes), [f"{name}.{number}" for number in range(1, len(scenes) + 1)])
        self.assertEqual(found["scenes"][0]["posts"], 4, "the most usual one first")
        self.assertIn("street", found["scenes"][0]["tags"])
        second = next(row for row in found["scenes"] if "forest" in row["tags"])
        for _ in range(4):
            drawn = self.ok("--mode", "NAI", "random", "--scene", "", "--from", second["scene"], "--character", "rumia")
            self.assertEqual(drawn["matched_rows"], second["posts"], "drawn from exactly the posts that were counted")
            self.assertLessEqual({"rain", "forest"}, set(drawn["made_from"]["posts_have"]))
            self.assertEqual(drawn["cast"][0]["name"], "rumia")

    def test_going_deeper_keeps_the_conditions_and_the_ratings(self):
        first = self.explore("library", "--ratings", "gs")
        self.assertEqual(first["posts"], 11)
        second = self.explore("tiptoes", "--from", first["result"])
        self.assertEqual((second["posts"], second["ratings"]), (10, "gs"))
        drawn = self.ok("--mode", "NAI", "random", "--scene", "book", "--from", second["result"])
        self.assertEqual(drawn["matched_rows"], 1, "the same posts as counted, and one word more")

    def test_what_has_no_tag_is_said_and_written(self):
        found = self.explore("library, other hand holding a big book")
        row = found["read"][1]
        self.assertTrue(row["no_tag"])
        self.assertIn("holding book", row["near"])
        self.assertEqual(found["written_as_words"], ["other hand holding a big book"])
        drawn = self.ok("--mode", "NAI", "random", "--scene", "", "--from", found["result"])
        self.assertIn("other hand holding a big book", drawn["prompt"])

    def test_tags_that_do_not_go_together_are_told_and_left_out(self):
        found = self.explore("rain, library")
        self.assertEqual((found["written_as_words"], found["posts"]), (["library"], 9))
        self.assertIn("no post", found["read"][1]["not_used"])
        self.assertIn("library", self.ok("--mode", "NAI", "random", "--scene", "", "--from", found["result"])["prompt"], "said by the user, so written")

    def test_a_word_that_leaves_too_few_posts_is_written_instead(self):
        with patch.object(agent_compose, "ENOUGH", 5):
            found = self.explore("rain, street")
        self.assertEqual((found["posts"], found["read"][1]["posts_together"], found["written_as_words"]), (9, 4, ["street"]))

    def test_the_number_before_and_after_leaving_something_out(self):
        found = self.explore("비", "--exclude", "우산")
        self.assertEqual((found["left_out"], found["posts"]), ({"tags": ["umbrella"], "posts_before": 9}, 2))
        self.assertEqual(self.explore("wet", "--from", found["result"])["left_out"]["tags"], ["umbrella"])

    def test_a_korean_wish_without_a_tag_is_not_turned_into_something_near(self):
        row, = self.explore("비 오는 숲 길", "--limit", "3")["read"][:1]
        self.assertEqual(row["tag"], "rain")
        self.assertIn("only_part", row)
        found = self.explore("rain, 책 꺼내기")["read"]
        self.assertNotIn("breasts out", str(found))
        none = self.explore("rain, 뚫훍")["read"][1]
        self.assertEqual((none["no_tag"], "English" in none["do"]), (True, True))

    def test_two_tags_in_one_entry(self):
        self.assertEqual([(row.get("tag"), row.get("posts_left")) for row in self.explore("reading book")["read"]], [("reading", 1), ("book", 1)])

    def test_a_tag_that_only_comes_near_is_not_taken(self):
        found = self.explore("library, 겨드랑이 벌리기, 로시")["read"]
        self.assertEqual([row.get("tag") for row in found], ["library", None, None], "not open mouth, not russia (로시야)")

    def test_what_was_left_out_before_stays_left_out_in_the_same_way(self):
        name = self.ok("event-map", "narrow", "--include", "*library", "--exclude", "book", "--ratings", "gs")["result"]
        self.assertEqual(self.explore("tiptoes", "--from", name)["left_out"]["tags"], ["book"])
        self.assertEqual(self.explore("tiptoes", "--from", name)["posts"], 9)
        self.assertEqual(self.ok("session")["results"][-1]["conditions"]["exclude"], "book", "part of a name: `holding book` too")

    def test_every_command_draws_a_result_the_same_way(self):
        name = self.explore("library, other hand holding a big book")["result"]
        for words in (("random",), ("random", "--scene", "")):
            self.assertIn("other hand holding a big book", self.ok("--mode", "NAI", *words, "--from", name)["prompt"])

    def test_the_prompt_shown_is_the_one_made(self):
        name = self.explore("rain, wandering without aim")["result"]
        shown = self.ok("--mode", "NAI", "random", "--from", name, "--model", "nai:NAID5F")["prompt"]
        with patch.object(agent_cli, "generate_one", lambda *_: {}), patch.object(agent_cli, "keep_image", lambda *_: {}):
            made = self.ok("--mode", "NAI", "generate", "--scene", "", "--from", name, "--model", "nai:NAID5F")
        self.assertTrue(made.get("prompt_as_shown"))
        self.assertEqual(made["prompt"], shown)

    def test_a_result_of_words_alone_is_still_drawn_from_its_posts(self):
        name = self.explore("wandering without aim", "--ratings", "s")["result"]
        drawn = self.ok("--mode", "NAI", "random", "--scene", "", "--from", name, "--character", "rumia")
        self.ok("options", "set", "prompt_from", "written")
        self.assertEqual(self.ok("--mode", "NAI", "random", "--scene", "", "--from", name)["made_from"]["source"], "event map")
        self.assertEqual((drawn["made_from"]["source"], "wandering without aim" in drawn["prompt"]), ("event map", True))

    def test_a_plain_narrow_does_not_inherit_phrases(self):
        name = self.explore("rain, wandering without aim")["result"]
        self.assertNotEqual(self.ok("event-map", "narrow", "--include", "*rain")["result"], name)
        further = self.ok("event-map", "narrow", "--include", "*umbrella", "--from", name)["result"]
        self.assertIn("wandering without aim", self.ok("--mode", "NAI", "random", "--from", further)["prompt"], "but going on from it does")

    def test_a_wish_that_is_left_out_later_is_not_written(self):
        name = self.explore("rain, holding a big book")["result"]
        self.assertNotIn("written_as_words", self.explore("umbrella", "--from", name, "--exclude", "book"))
        self.assertNotIn("big book", self.ok("--mode", "NAI", "random", "--from", name, "--exclude", "book")["prompt"])

    def test_no_number_is_claimed_when_nothing_was_counted(self):
        many = "1girl,*1girl,solo,*solo,library,*library,book,*book,reading,*reading,lib,libr,libra,librar,read,readi"
        row = self.explore("black hair", "--include", many)["read"][0]
        self.assertIn("too many", row["not_used"])
        self.assertNotIn("posts_together", row)

    def test_how_many_people(self):
        self.assertEqual([row.get("tag") for row in self.explore("rain, 여자아이 한 명")["read"]], ["rain", "1girl"])
        self.assertEqual([row.get("tag") for row in self.explore("책 읽는 여자아이 한 명")["read"]], ["reading", "1girl"], "all of it, not just the book")
        self.assertEqual([row.get("tag") for row in self.explore("비 오는 거리, 혼자 있는 여자아이")["read"]], ["rain", "street", "solo", "1girl"],
                         "not crested ibis (크레스티드 이비스) and not odd one out")

    def test_a_rare_rating_is_told(self):
        self.assertIn("ratings_note", self.explore("tiptoes"))
        self.assertNotIn("ratings_note", self.explore("rain"))
        self.assertNotIn("ratings_note", self.explore("tiptoes", "--ratings", "g"), "the user's own choice")

    def test_mistakes(self):
        name = self.explore("rain")["result"]
        self.assertEqual(self.fails("result_not_found", "explore", "umbrella", "--from", name + ".99")["code"], "result_not_found")
        self.fails("result_not_found", "random", "--scene", "", "--from", "r99.1")
        self.fails("invalid_arguments", "explore")
        self.fails("invalid_arguments", "explore", "rain", "--pins", "rain")

    def test_the_same_question_keeps_its_name(self):
        self.assertEqual(self.explore("rain")["result"], self.explore("rain")["result"])
        self.assertNotEqual(self.explore("rain")["result"], self.explore("rain, umbrella")["result"])


for _name in [name for name in dir(tiny.Narrow) if name.startswith("test_")]:
    setattr(Explore, _name, None)


class Words(unittest.TestCase):
    def test_stems(self):
        self.assertEqual(stems("fingers spreading the armpit open"), ["finger", "spread", "armpit"])
        self.assertEqual(stems("holding glasses, dress"), ["glass", "dress"])

    def test_what_counts_as_the_tag_for_korean_words(self):
        """Every rule by itself, with a small dictionary: (posts, Korean names, description)."""
        words = {"rain": (19000, "비", ""), "ibis pond": (5000, "이비스 오기", ""), "street": (9000, "거리", ""), "solo": (90000, "혼자", ""),
                 "odd one": (6000, "혼자만 다름", "예외가 있는 경우"), "arm up": (130000, "팔 들기", "한 팔을 올린 자세"), "arm above head": (800, "한 팔 들기", ""),
                 "holding": (900000, "들기, 잡기", "손에 든 것"), "holding hands": (90000, "손 잡기", ""), "nature": (25000, "자연, 숲", ""), "forest": (19000, "숲, 숲", ""),
                 "crossed arms": (45000, "팔짱", "팔짱을 낀 자세"), "stage dress": (40, "무대 의상", "흰 리본이 달린 원피스"), "dress": (90000, "원피스", ""),
                 "notebook": (3000, "공책 들기", ""), "book": (90000, "책", "")}
        context = SimpleNamespace(kr_tags_raw={tag: {"_kw_lower": names, "description": about} for tag, (_, names, about) in words.items()})
        order = ["odd one", "ibis pond", "nature", "holding", "stage dress", "arm above head", *words]
        rows = [[(tag, words[tag][0]) for tag in dict.fromkeys(order)]]
        with patch("core.agent_characters._korean", lambda *_: rows):
            read = {row["said"]: row["tag"] or row["parts"] for row in agent_compose.read_words(
                context, None, "비 오는 거리, 혼자 있는 여자아이, 한 팔 들기, 손 잡기, 숲, 팔짱 끼기, 흰 원피스, 책 들기", words.__contains__)}
        self.assertEqual(read, {"비 오는 거리": ["rain", "street"], "혼자 있는 여자아이": ["solo", "1girl"], "한 팔 들기": "arm up", "손 잡기": "holding hands",
                                "숲": "forest", "팔짱 끼기": "crossed arms", "흰 원피스": ["dress"], "책 들기": ["book", "holding"]})

    def test_a_korean_name_with_its_work(self):
        from core.agent_characters import name_and_work
        self.assertEqual(name_and_work("시로코(블루 아카이브), 검은 머리"), "시로코, 블루 아카이브, 검은 머리")
        self.assertEqual(name_and_work("shiroko (blue archive)"), "shiroko (blue archive)")

    def test_the_tools_lead_to_it(self):
        folder = Path("x")
        self.assertEqual(agent_mcp.command("explore", {"words": "비, 우산", "from": "r1"}, folder), ["draft", "--from=r1", "--", "비, 우산"])
        words = agent_mcp.command("generate", {"from": "r6.2", "characters": ["rumia"], "output": "a.png"}, folder)
        self.assertEqual(words[:4], ["--no-wait", "generate", "--scene=", "--from=r6.2"])
        self.assertEqual(agent_mcp.command("tag_sets", {"kind": "scene", "word": "scene-female-rain-2"}, folder), ["preset-sets", "text", "--id=scene-female-rain-2"])
        with self.assertRaises(agent_mcp.Refused):
            agent_mcp.command("explore", {}, folder)
        self.assertNotIn("archive_posts", agent_mcp.TOOLS)

    def test_no_tool_tells_the_user_about_commands(self):
        self.assertIn("without tool names, commands, options or ids", agent_mcp.INSTRUCTIONS)
        self.assertIn("No commands", agent_cli.TO_USER)


if __name__ == "__main__":
    unittest.main()
