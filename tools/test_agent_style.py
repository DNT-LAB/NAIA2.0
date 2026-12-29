"""Samples of artist mixes (generate --artists) and keeping a look, a character or a reference (save): core.agent_style.

A tiny event map and a stand-in for NovelAI; the user folder is a temporary one."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import test_agent_album as album  # noqa: E402
import test_agent_scene as scenes  # noqa: E402
from core import agent_mcp, agent_references, agent_style  # noqa: E402

PREFIX = "newest, 0.9::artist:old one ::, 1.2::artist:tied, detailed ::, great quality"
NAI = ("--mode", "NAI", "--credential-env", "NAIA_CLI_TEST_TOKEN")


class Mixes(unittest.TestCase):
    def test_reading(self):
        read = agent_style.read
        self.assertEqual(read("wlop"), [("wlop", .85)])
        self.assertEqual(read("wlop, ask_(askzy), artist:ixy:0.36"), [("wlop", .85), ("ask (askzy)", .5), ("ixy", .36)])
        self.assertEqual(read("0.9::artist:xiujia yihuizi ::, 0.55::naga u ::"), [("xiujia yihuizi", .9), ("naga u", .55)])
        self.assertEqual(read("(wlop:1.1)"), [("wlop", 1.1)])
        self.assertEqual((read("none"), read("preset")), ([], None))
        for wrong in ("", "wlop:9", "wlop, wlop", "<lora>", "wlop:0"):
            with self.subTest(wrong), self.assertRaises(agent_style.StyleError):
                read(wrong)

    def test_the_place_in_the_preset(self):
        def put(prefix, postfix="", mix=(("new", .85),)):
            done = agent_style.put(prefix, postfix, list(mix))
            return done["prefix"], done["postfix"], done["taken_out"], done["left_in"]
        self.assertEqual(put("a, 0.9::artist:x ::, artist:y, b"), ("a, 0.85::artist:new ::, b", "", ["0.9::artist:x ::", "artist:y"], []))
        self.assertEqual(put("a, b"), ("0.85::artist:new ::, a, b", "", [], []))
        self.assertEqual(put("a, artist:x, b", mix=()), ("a, b", "", ["artist:x"], []))
        self.assertEqual(put("", "c, artist:x"), ("0.85::artist:new ::", "c", ["artist:x"], []))
        self.assertEqual(put("1.2::artist:x, soft ::, b")[3], ["1.2::artist:x"], "it shares its weight with a tag")
        self.assertEqual(put("a, 0.4::cutesexyrobutts ::, very aesthetic, pink crown")[0], "a, 0.85::artist:new ::, very aesthetic, pink crown", "many leave artist: out")

    def test_a_name_nobody_has(self):
        self.assertIsNone(agent_style.unknown("Cutesexyrobutts"))
        self.assertIn("cutesexyrobutts", agent_style.unknown("cutesexyrobuts")["similar"])


class Style(scenes.Scene):
    def setUp(self):
        super().setUp()
        self.save = self.data / "save"
        folder = self.save / "presets" / "NAI"
        folder.mkdir(parents=True, exist_ok=True)
        for name, text in (("mine", PREFIX), ("other", "x")):
            (folder / f"{name}.json").write_text(json.dumps({"api_mode": "NAI", "module_settings": {"pre_prompt": text, "post_prompt": "very aesthetic", "auto_hide_prompt": "hat"},
                "main_settings": {"model": "NAID5F", "width": 1024, "height": 1024, "resolution": "1024 x 1024", "steps": 23, "cfg_scale": 6.0, "sampler": "k_euler_ancestral",
                                  "scheduler": "karras", "negative": "lowres", "prompt": "", "nai_resolution_preset_enabled": True}}), encoding="utf-8")
        (self.save / "presets" / "last_used_preset.json").write_text('{"NAI": "mine"}', encoding="utf-8")
        self.sent = []
        test = self

        def post(session, url, **given):
            body = given.get("json")
            if body is None:
                part = dict(given["files"])["request"][1]
                body = json.loads(part.read() if hasattr(part, "read") else part)
            test.sent.append(body)
            pack = io.BytesIO()
            with zipfile.ZipFile(pack, "w") as archive:
                archive.writestr("image_0.png", album.nai("x", size=(832, 1216), people=["girl, silver hair"], seed=len(test.sent)))
            return SimpleNamespace(status_code=200, content=pack.getvalue(), headers={"Content-Type": "application/zip"}, text="", ok=True,
                                   raise_for_status=lambda: None, close=lambda: None)
        for change in (patch.dict(os.environ, {"NAIA_CLI_TEST_TOKEN": "x" * 20, "NAIA_HEADLESS_GENERATION_EXECUTE": "1"}), patch("requests.Session.post", post),
                       patch("core.agent_workflow.app_is_open", return_value=False)):
            change.start()
            self.addCleanup(change.stop)

    def samples(self, *mixes, more=("--scene", "library, reading"), size=("--width", "832", "--height", "1216")):
        return self.ok(*NAI, "generate", *more, *size, *(word for mix in mixes for word in ("--artists", mix)))

    def presets(self):
        return {path.stem: path.read_bytes() for path in (self.save / "presets" / "NAI").glob("*.json")}

    def test_the_same_picture_with_other_artists(self):
        before = self.presets()
        done = self.samples("ixy", "ixy:0.5, wlop", "preset", "none")
        texts = [body["input"] for body in self.sent]
        self.assertEqual(len({body["parameters"]["seed"] for body in self.sent}), 1)
        self.assertIn("newest, 0.85::artist:ixy ::, 1.2::artist:tied", texts[0])
        self.assertIn("0.5::artist:ixy ::, 0.5::artist:wlop ::", texts[1])
        self.assertIn("0.9::artist:old one ::", texts[2])
        self.assertNotIn("old one", texts[0] + texts[1] + texts[3])
        bare = {text.replace("0.85::artist:ixy ::, ", "").replace("0.5::artist:ixy ::, 0.5::artist:wlop ::, ", "").replace("0.9::artist:old one ::, ", "") for text in texts}
        self.assertEqual(len(bare), 1, "nothing but the artists differs")
        self.assertEqual([(row["number"], row["artists"]) for row in done["samples"]], [(1, "ixy:0.85"), (2, "ixy:0.5, wlop:0.5"), (3, "프리셋 그대로"), (4, "작가 없음")])
        self.assertTrue(Path(done["show"]["file"]).is_file())
        self.assertEqual(done["replaced_artists"], ["0.9::artist:old one ::"])
        self.assertEqual(done["artists_left_in"]["parts"], ["1.2::artist:tied"])
        self.assertEqual(self.presets(), before, "the preset itself stays")

        first = dict(self.sent[0]["parameters"])
        self.samples("ixy:1.1", more=("--again",), size=())
        again = self.sent[-1]
        self.assertEqual(again["input"], texts[0].replace("0.85::artist:ixy", "1.1::artist:ixy"))
        self.assertEqual([again["parameters"][key] for key in ("seed", "width", "height")], [first[key] for key in ("seed", "width", "height")])

    def test_again_draws_the_named_character_after_a_new_list(self):
        self.ok("characters", "touhou, blonde hair", "--limit", "3")
        number = next(row["number"] for row in self.ok("characters", "rumia")["characters"] if row["name"] == "rumia")
        self.samples("ixy", more=("--scene", "library", "--character", str(number)))
        self.ok("characters", "hatsune miku")
        self.assertEqual(self.samples("wlop", more=("--again",))["cast"][0]["name"], "rumia")

    def test_a_dry_run_shows_the_prompts_and_the_cost(self):
        done = self.samples("ixy", "wlop", more=("--scene", "library", "--dry-run"))
        self.assertEqual((len(done["samples"]), done["cost"]["images"], self.sent), (2, 2, []))
        self.assertIn("artist:wlop", done["samples"][1]["prompt"])

    def test_what_is_refused(self):
        for words in (("--prompt", "x", "--artists", "a"), ("--scene", "x", "--artists", "a", "--count", "2"), ("--again",), ("--scene", "x", *["--artists", "a"] * 13)):
            code, body = self.call(*NAI, "generate", *words)
            self.assertEqual((code, body["error"]["code"]), (2, "invalid_arguments"), words)
        (self.save / "presets" / "randomized_pool.json").write_text('{"NAI": {"pool": ["mine"]}}', encoding="utf-8")
        code, body = self.call(*NAI, "generate", "--scene", "library", "--artists", "ixy", "--preset", "*randomized")
        self.assertEqual(body["error"]["code"], "preset_not_fixed")
        self.assertEqual(self.sent, [])

    def test_the_chosen_sample_becomes_a_preset(self):
        self.samples("ixy", "ixy:0.5, wlop")
        done = self.ok("save", "preset", "나의 그림체", "--from", "2")
        kept = json.loads((self.save / "presets" / "NAI" / "나의 그림체.json").read_text(encoding="utf-8"))
        self.assertEqual(kept["module_settings"]["pre_prompt"], "newest, 0.5::artist:ixy ::, 0.5::artist:wlop ::, 1.2::artist:tied, detailed ::, great quality")
        self.assertEqual((kept["module_settings"]["post_prompt"], kept["module_settings"]["auto_hide_prompt"]), ("very aesthetic", "hat"))
        main = kept["main_settings"]
        self.assertEqual((main["model"], main["resolution"], main["width"], main["steps"], main["negative"], main["nai_resolution_preset_enabled"]),
                         ("NAID5F", "832 x 1216", 832, 23, "lowres", False))
        self.assertTrue((self.save / "presets" / "previews" / "나의 그림체.png").is_file())
        self.assertEqual((done["made_from"], done["artists"]), ("mine", "ixy:0.5, wlop:0.5"))
        self.ok(*NAI, "generate", "--scene", "library", "--preset", "나의 그림체")
        self.assertIn("0.5::artist:ixy ::, 0.5::artist:wlop ::", self.sent[-1]["input"])
        self.assertEqual((self.sent[-1]["parameters"]["width"], self.sent[-1]["parameters"]["height"]), (832, 1216))

    def test_overwriting_needs_the_users_answer(self):
        self.samples("ixy")
        before = self.presets()
        for words in ((), ("--replace",)):
            code, body = self.call("save", "preset", "Other", "--from", "g1", *words)
            self.assertEqual((code, body["error"]["code"]), (2, "name_exists"))
            self.assertIn("덮어쓸까요", body["error"]["details"]["ask"])
        self.assertEqual(self.presets(), before)
        with patch.object(agent_style, "_ANSWER_TAKES", 0):
            with patch("core.agent_workflow.app_is_open", return_value=True):
                self.assertEqual(self.call("save", "preset", "Other", "--from", "g1", "--replace")[1]["error"]["code"], "app_is_running")
            self.call("save", "preset", "Other", "--from", "g1")
            done = self.ok("save", "preset", "Other", "--from", "g1", "--replace")
        self.assertEqual(Path(done["backup"]).read_bytes(), before["other"])
        self.assertEqual(done["name"], "other")
        self.assertEqual(set(self.presets()), set(before))
        self.assertIn(b"artist:ixy", self.presets()["other"])
        for name in ("default", "DEFAULT", "***", "a.hires", "a.HIRES"):
            self.assertEqual(self.call("save", "preset", name, "--from", "g1")[1]["error"]["code"], "invalid_arguments")
        self.assertEqual(self.call("save", "preset", "x", "--from", "9")[1]["error"]["code"], "picture_not_found")

    def test_a_character(self):
        self.ok(*NAI, "generate", "--scene", "library", "--character", "girl, Sera, silver hair")
        done = self.ok("save", "character", "세라", "--from", "g1", "--note", "주인공")
        self.assertIn("silver hair", done["character_prompt"])
        shown = self.ok("library", "show", done["id"], "--kind", "character")
        self.assertEqual((shown["name"], shown["about"], shown["character_prompt"]), ("세라", "주인공", done["character_prompt"]))
        self.assertIn("silver hair", self.ok(*NAI, "generate", "--scene", "library", "--character", f"asset:{done['id']}", "--dry-run")["cast"][0]["prompt"])
        self.assertEqual(self.call("save", "character", "세라", "--from", "g1")[1]["error"]["code"], "name_exists")
        plain = self.data / "plain.jpg"
        album.Image.new("RGB", (64, 64), "red").save(plain)
        self.assertEqual(self.call("save", "character", "빨강", "--from", str(plain))[1]["error"]["code"], "prompt_needed")
        self.assertEqual(self.ok("save", "character", "빨강", "--from", str(plain), "--prompt", "girl, red hair")["character_prompt"], "girl, red hair")

    def test_a_reference(self):
        file = self.data / "style.webp"
        album.Image.new("RGB", (64, 64), "blue").save(file)
        done = self.ok("save", "reference", "푸른 느낌", "--from", str(file), "--as", "style")
        self.assertEqual((done["as"], done["name"]), ("style", "푸른 느낌"))
        row = self.ok("library", "list", "--kind", "reference")["items"][0]
        self.assertEqual((row["name"], row["group"]), ("푸른 느낌", "style"))
        used = self.ok(*NAI, "generate", "--scene", "library", "--reference", "푸른 느낌", "--dry-run", "--model", "NAID5F")["references"][0]
        self.assertEqual((used["id"], used["as"]), (done["id"], "style"))
        self.assertTrue(self.ok("save", "reference", "다른 이름", "--from", str(file))["already"])
        other = self.data / "b.png"
        album.Image.new("RGB", (64, 64), "green").save(other)
        self.assertEqual(self.call("save", "reference", "푸른 느낌", "--from", str(other))[1]["error"]["code"], "name_exists")
        self.assertEqual(self.call("save", "reference", "a, b", "--from", str(other))[1]["error"]["code"], "invalid_arguments")
        self.assertEqual(len(self.ok("library", "list", "--kind", "reference")["items"]), 1)

    def test_the_tools(self):
        words = agent_mcp.command("generate", {"artists": ["ixy", "ixy:1.1"]}, self.data)
        self.assertIn("--again", words)
        words = agent_mcp.command("generate", {"scene": "library", "artists": "ixy"}, self.data)
        self.assertEqual((words.count("--artists=ixy"), "--again" in words), (1, False))
        self.assertIn("--replace", agent_mcp.command("save", {"what": "preset", "name": "a", "from": "1", "replace": True}, self.data))
        listed = agent_mcp.command("generate", {"scene": '["library", "reading"]', "characters": '["rumia", "cirno"]', "artists": '["ixy", "wlop"]'}, self.data)
        for word in ("--scene=library, reading", "--character=cirno", "--artists=wlop"):   # lists that came as text
            self.assertIn(word, listed)
        self.assertIn("watercolor (medium)", self.call("artists", "watercolor")[1]["error"]["details"]["similar"])
        with self.assertRaises(agent_mcp.Refused):
            agent_mcp.command("generate", {"exact_prompt": "x", "artists": ["ixy"]}, self.data)
        guide = self.ok("guide", "style")["text"]
        self.assertIn("ONLY artists", guide)


for _name in [name for name in dir(scenes.Scene) if name.startswith("test_")]:   # they run in their own file
    if _name not in vars(Style):
        setattr(Style, _name, None)

if __name__ == "__main__":
    unittest.main()
