"""Offline CLI slang, with or without the optional Kiwi analyzer. No engine or downloaded event map."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import test_agent_narrow as tiny
from core import agent_compose, agent_korean as ko, agent_tags

TAGS = ["1girl", "solo", "1boy", "all fours", "on stomach", "dog", "tongue out", "heavy breathing",
        "fetal position", "studying", "fried chicken", "beer", "tears", "bus stop", "after exercise", "annoyed",
        "police", "neck", "kabedon", "maid", "named maid", "artist", "rain"]


class Korean(unittest.TestCase):
    def read(self, text):
        with patch.object(agent_compose, "_korean_tags", return_value=[]):
            return agent_compose.read_words(None, None, text, TAGS.__contains__)

    def test_all_three_rules_without_kiwi(self):
        with patch.object(ko, "_kiwi", side_effect=AssertionError("should stay cold")):
            for wish in ("개같이 엎드려", "개같이 엎드리기", "개같이 엎드려 있는", "강아지처럼 기어가는", "짐승마냥 기는", "개 같이 바닥을 기어다니는"):
                self.assertEqual([row["tag"] for row in self.read(wish)], ["all fours"])
            self.assertFalse(ko.hints("작은 가슴"))
            self.assertEqual([row["tag"] for row in self.read("개같이 헐떡이는")], ["tongue out", "heavy breathing"])
            self.assertEqual([row["tag"] for row in self.read("고양이처럼 몸을 웅크린 소녀")], ["fetal position", "1girl"])
            self.assertEqual([row["tag"] for row in self.read("rain, 열공, 치맥, 눙물, 롬곡, 버정, 오운완, 킹받네")], [
                "rain", "studying", "fried chicken", "beer", "tears", "tears", "bus stop", "after exercise", "annoyed"])

    def test_no_substring_or_unrequested_animal(self):
        with patch.object(ko, "_kiwi", return_value=None):
            for text in ("개같이", "개 같이 예쁜", "개같이 기다리는", "개같이 기차", "개같이 긴 머리", "조개같이 엎드려", "열공방", "치맥집"):
                self.assertFalse(self.read(text)[0]["tag"], text)
            self.assertIn("개같다", self.read("개같은 하루")[0]["hints"])
            self.assertNotIn("개같다", self.read("개같이")[0]["hints"])
            self.assertEqual([r["tag"] for r in self.read("모가지, 벽쿵, 짭새")], ["neck", "kabedon", "police"])
            self.assertEqual(self.read("불멍")[0]["phrase"], "staring blankly at a fire")

    def test_slang_is_not_a_prompt_or_a_name(self):
        context = SimpleNamespace(kr_tags_raw={
            name: {"keywords_kr": word, "_cat": cat} for name, word, cat in [
                ("artist", "하루", "artist"), ("named maid", "메이드", "character"), ("maid", "메이드", "")]})
        with patch("core.agent_characters._korean", return_value=[[("artist", 30), ("named maid", 30), ("maid", 50)]]):
            read = agent_compose.read_words(context, None, "개같이 엎드린 메이드, 개같은 하루", TAGS.__contains__)
        self.assertEqual([r["tag"] for r in read], ["all fours", "maid", ""])
        self.assertFalse(read[-1]["parts"])
        self.assertFalse(read[-1]["phrase"])
        self.assertIn("awkward", self.read("갑분싸")[0]["hints"]["갑분싸"])
        self.assertEqual(ko.literal("간지", ko.hints("간지")), "")

    def test_ratings_and_part_of_speech(self):
        with patch.object(ko, "_kiwi", return_value=None):
            for level in ("g", "s", "gsqe", "ge"):
                self.assertFalse(ko.hints("교배", level))
                self.assertFalse(ko.hints("성기", level))
            for level in ("q", "e", "qe"):
                self.assertIn("교배", ko.hints("교배", level))
                self.assertIn("성기", ko.hints("성기", level))
            self.assertNotIn("보지", ko.hints("보지 않는", "e"))
            self.assertNotIn("씹", ko.hints("껌을 씹는", "e"))
            self.assertNotIn("들고 박", ko.hints("들고 박자를", "e"))

    def test_worn_things_leave_no_verb_behind(self):
        for text, said in {"안경 쓴 여자": ["안경", "여자"], "빨간 모자를 쓰고 있는 소녀": ["빨간 모자", "소녀"], "교복 입은 소녀": ["교복", "소녀"],
                           "흰 부츠 신은 소녀": ["흰 부츠", "소녀"], "모자 쓴 채로 앉은": ["모자", "앉은"]}.items():
            self.assertEqual(list(ko.segments(text)), [(word, ()) for word in said], text)
        umbrella = ("umbrella", "holding umbrella")
        self.assertEqual(list(ko.segments("교복 입고 우산 쓴 소녀")), [("교복", ()), ("우산 쓴", umbrella), ("소녀", ())])
        self.assertEqual(list(ko.segments("우산을 쓴 채 걷는")), [("우산을 쓴 채", umbrella), ("걷는", ())])
        for text in ("편지 쓴 소녀", "상처를 입은 소녀", "모자 안 쓴 소녀", "교복 안 입은 소녀", "경찰에 신고 하는"):
            self.assertEqual(list(ko.segments(text)), [(text, ())], text)

    def test_typo_fallback(self):
        with patch.object(ko, "_kiwi", return_value=None):
            self.assertEqual(list(ko.segments("개애애같이 엎드려")), [("개애애같이 엎드려", ())])
        if ko._kiwi() is None:
            self.skipTest("Kiwi is optional")
        for text in ("개애애같이 엎드려", "개같이 엎드렼ㅋㅋ"):
            self.assertEqual(self.read(text)[0]["tag"], "all fours")
        self.assertNotIn("보지", ko.hints("보지 않는", "e"))
        self.assertNotIn("씹", ko.hints("껌을 씹는", "e"))


class Cli(tiny.Narrow):
    def setUp(self):
        for change in (patch.object(tiny, "NAMES", TAGS),
                       patch.object(tiny, "POSTS", [(0, [0, 1, 3, 6, 7])] * 14 + [(0, [0, 1, 4, 5])]),
                       patch.object(agent_tags, "prepare", self.prepare), patch.object(ko, "_kiwi", return_value=None)):
            change.start()
            self.addCleanup(change.stop)
        super().setUp()

    @staticmethod
    def prepare(context, source):
        context.kr_tags_raw = {tag: {"_tag": tag, "keywords_kr": tag} for tag in TAGS}

    def test_cli(self):
        def lookup(context, query, limit):
            return [{"tag": query, "count": 10}] if query in TAGS else []

        with patch("app.backend.server.autocomplete_commands.search_kr_tags", lookup):
            result = self.ok("tags", "개같이 엎드려, 치맥, 갑분싸")
            self.assertEqual([[r["tag"] for r in q["tags"]] for q in result["queries"]],
                             [["all fours"], ["fried chicken", "beer"], []])
            self.assertIn("갑분싸", result["queries"][2]["hints"])
            found = self.ok("explore", "개같이 엎드려, 강아지처럼 헥헥대는, 갑분싸")
            self.assertEqual(found["posts"], 14)
            self.assertEqual([row.get("tag") for row in found["read"]], ["all fours", "tongue out", "heavy breathing", None])
            self.assertIn("갑분싸", found["read"][-1]["hints"])
            self.assertNotIn("written_as_words", found)
            excluded = self.ok("explore", "on stomach", "--exclude", "개같이 헐떡이는")
            self.assertEqual(set(excluded["left_out"]["tags"]), {"tongue out", "heavy breathing"})
            result = self.ok("--mode", "NAI", "random", "--scene", "개같이 엎드리기, 치맥, 불멍", "--no-post")
            for phrase in ("all fours", "fried chicken", "beer", "staring blankly at a fire"):
                self.assertIn(phrase, result["prompt"])
            for phrase in ("dog", "on stomach", "개같이"):
                self.assertNotIn(phrase, result["prompt"])
            error = self.fails("words_not_understood", "--mode", "NAI", "random", "--scene", "갑분싸", "--no-post")
            self.assertIn("갑분싸", error["details"]["hints"])

    def test_written_and_preview_do_not_require_the_index_for_idioms(self):
        from core.secure_token_manager import SecureTokenManager
        (self.data / "config").mkdir(exist_ok=True)
        SecureTokenManager(self.data / "config" / "secure_tokens.json").save_token("nai_token", "pst-test-not-real")
        with patch.object(agent_tags, "prepare", side_effect=AssertionError("no index needed")):
            result = self.ok("--mode", "NAI", "generate", "--dry-run", "--model", "nai:NAID5F", "--scene",
                             "개같이 엎드려", "--no-post", "--output", self.data.parent / "preview.png")
            self.assertIn("all fours", result["prompt"])
            self.assertFalse((self.data.parent / "preview.png").exists())
            self.ok("options", "set", "prompt_from", "written")
            result = self.ok("--mode", "NAI", "random", "--scene", "강아지처럼 헥헥대는")
            self.assertIn("tongue out", result["prompt"])
            self.assertIn("heavy breathing", result["prompt"])


for _name in [name for name in dir(tiny.Narrow) if name.startswith("test_")]:
    setattr(Cli, _name, None)

if __name__ == "__main__":
    unittest.main()
