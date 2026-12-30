"""`--character "NAME @ PLACE"`: words become coordinates (core.agent_places), up to the request NovelAI would get.

Only the HTTP call is replaced: nothing is contacted or paid."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from PIL import Image  # noqa: E402
from PIL.PngImagePlugin import PngInfo  # noqa: E402

import test_agent_scene as scenes  # noqa: E402
from core import agent_mcp, agent_places  # noqa: E402


def points(*said, family="v5"):
    return [(spot["x"], spot["y"]) for spot in agent_places.coordinates([agent_places.place(text) if text else None for text in said], family)]


class Words(unittest.TestCase):
    def test_fine_cells_round_trip_without_changing_legacy_cells(self):
        from core import agent_look
        cells = [f"{letter}{number}" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXY" for number in range(1, 26)]
        spots = [agent_places.place("grid " + cell) for cell in cells]
        self.assertEqual([agent_places.grid_cell(point) for point in spots], cells)
        self.assertEqual(len(set((point["x"], point["y"]) for point in spots)), 625)
        self.assertEqual(points("grid A1", "grid M13", "grid Y25", "grid B3", "B3"),
                         [(.02, .02), (.5, .5), (.98, .98), (.06, .1), (.3, .5)])
        self.assertEqual(points("F9", "Y25"), points("grid F9", "grid Y25"))
        for bad in ("grid A0", "grid B26", "grid Z1", "grid 5", "grid A-1"):
            with self.assertRaises(agent_places.PlaceError):
                agent_places.place(bad)
        self.assertEqual([p["grid"] for p in agent_look.plan(["one @ grid I13", "two @ grid R13"], None, "v5")[0]], ["I13", "R13"])

    def test_words_in_both_languages(self):
        for text, spot in (("left", (.3, .5)), ("왼쪽", (.3, .5)), ("far right", (.9, .5)), ("맨 오른쪽", (.9, .5)), ("top right", (.7, .2)), ("오른쪽 위", (.7, .2)),
                           ("bottom-left corner", (.1, .9)), ("the center of the image", (.5, .5)), ("middle left", (.3, .5)), ("B3", (.3, .5)),
                           ("E1", (.9, .1)), ("0.25, 0.8", (.25, .8))):
            self.assertEqual(points(text), [spot], text)

    def test_what_is_no_place_is_said(self):
        for text in ("behind rumia", "left right", "more", "", "next to miku", "Z9", "panel 0", "panel 5 of 4"):
            with self.assertRaises(agent_places.PlaceError, msg=text) as raised:
                agent_places.place(text)
            self.assertEqual(raised.exception.code, "invalid_arguments")

    def test_an_entry_is_taken_apart(self):
        for text, prompt, says, said in (('rumia, smile @ left', "rumia, smile", None, "left"), ('rumia @ left, smile', "rumia, smile", None, "left"),
                                         ('rumia, "안녕, 반가워" @ top', "rumia", "안녕, 반가워", "top"), ('rumia says "Hi" @ 0.2, 0.3', "rumia", "Hi", "0.2, 0.3"),
                                         ("producer (idolm@ster)", "producer (idolm@ster)", None, None)):
            row = agent_places.read(text)
            self.assertEqual((row["prompt"], row.get("says"), (row.get("place") or {}).get("said")), (prompt, says, said), text)

    def test_the_others_get_a_free_place(self):
        self.assertEqual(points("left", None), [(.3, .5), (.7, .5)])
        self.assertEqual(points(None, "far right"), [(.3, .5), (.9, .5)])
        self.assertEqual(points("center", None, None), [(.5, .5), (.3, .5), (.7, .5)])

    def test_nobody_stands_in_somebody(self):
        for family in ("v5", "v4.5"):
            for said in (("left", "left"), ("right", "right", "center"), ("center",) * 5, ("top left",) * 3, (None,) * 12 + ("left",)):
                spots = points(*said, family=family)
                self.assertEqual(len(set(spots)), len(spots), (family, said, spots))
                self.assertTrue(all(0 <= part <= 1 for spot in spots for part in spot))
            right = points("right", "right", "center", family=family)
            self.assertEqual(right[2], (.5, .5))
            self.assertGreaterEqual(min(right[0][0], right[1][0]), .65, "still on the right")
        self.assertEqual(points("0.28, 0.5", "0.32, 0.5", family="v4.5"), [(.3, .5), (.5, .5)], "one cell, one person")
        self.assertEqual(points("0.4, 0.5", "0.4, 0.5"), [(.4, .5)] * 2, "exact places are the user's")

    def test_v4_has_25_cells(self):
        self.assertEqual(points("top left", "bottom right", family="v4.5"), [(.3, .3), (.7, .7)])
        self.assertEqual(points("0.27, 0.95", family="v4"), [(.3, .9)])


def drawn(body, source):
    """The picture NovelAI would send, with what it writes into it."""
    given = body["parameters"]
    comment = {"prompt": body["input"], "steps": given["steps"], "width": given["width"], "height": given["height"], "scale": given["scale"], "seed": given["seed"],
               "sampler": given["sampler"], "noise_schedule": given["noise_schedule"], "uc": given["negative_prompt"], "request_type": "PromptGenerateRequest",
               "v4_prompt": given["v4_prompt"], "v4_negative_prompt": given["v4_negative_prompt"]}
    info = PngInfo()
    for key, value in (("Software", "NovelAI"), ("Source", source), ("Comment", json.dumps(comment))):
        info.add_text(key, value)
    data = io.BytesIO()
    Image.new("RGB", (given["width"], given["height"]), "teal").save(data, "PNG", pnginfo=info)
    return data.getvalue()


class Placed(scenes.Scene):
    MODEL, SOURCE = "nai:NAID5F", "NovelAI Diffusion V5 0ADF9AB7"

    def make(self, *people, scene="library", code=0, model=None, source=None, more=()):
        """(answer, the request NovelAI would have got)"""
        seen = []

        def post(_, url, **given):
            body = given.get("json")
            if body is None:
                body = json.loads(dict(given["files"])["request"][1])
            seen.append(body)
            pack = io.BytesIO()
            with zipfile.ZipFile(pack, "w") as archive:
                archive.writestr("image_0.png", drawn(body, source or self.SOURCE))
            return SimpleNamespace(status_code=200, content=pack.getvalue(), headers={"Content-Type": "application/zip"}, text="", ok=True,
                                   raise_for_status=lambda: None, close=lambda: None)
        with patch("requests.Session.post", post), patch.dict(os.environ, {"NAIA_HEADLESS_GENERATION_EXECUTE": "1", "NAIA_CLI_TEST_TOKEN": "cli-secret-123456"}):
            got, body = self.call("--mode", "NAI", "--credential-env", "NAIA_CLI_TEST_TOKEN", "generate", "--scene", scene or "",
                                  *(["--model", model or self.MODEL] if scene is not None else []), *(word for name in people for word in ("--character", name)), *more)
        self.assertEqual(got != 0, code != 0, body)
        self.assertEqual(len(seen), 0 if code else 1)
        return (body["result"], seen[0]["parameters"]) if not code else (body["error"], None)

    @staticmethod
    def centers(request):
        return [tuple(row["centers"][0].values()) for row in request["v4_prompt"]["caption"]["char_captions"]]

    def test_places_reach_novelai(self):
        result, request = self.make("rumia @ left", "flandre scarlet")
        self.assertEqual((request["v4_prompt"]["use_coords"], self.centers(request)), (True, [(.3, .5), (.7, .5)]))
        self.assertEqual(request["v4_negative_prompt"]["caption"]["char_captions"][0]["centers"], [{"x": .3, "y": .5}])
        self.assertEqual([row["at"] for row in result["cast"]], ["x 0.3, y 0.5", "x 0.7, y 0.5 (free place, not said)"])
        self.assertNotIn("@", json.dumps(request["v4_prompt"]))
        _, request = self.make("rumia @ top left", model="nai:NAID4.5F", source="NovelAI Diffusion V4.5 4BDE2A90")
        self.assertEqual(self.centers(request), [(.3, .3)])

    def test_nothing_said_is_novelais_choice(self):
        result, request = self.make("rumia", "flandre scarlet")
        self.assertFalse(request["v4_prompt"]["use_coords"])
        self.assertNotIn("at", result["cast"][0])

    def test_fine_placement_and_move_reach_both_captions(self):
        result, first = self.make("rumia @ grid I13", "flandre scarlet @ grid R13")
        self.assertEqual([row["grid"] for row in result["cast"]], ["I13", "R13"])
        self.assertEqual(self.centers(first), [(.34, .5), (.7, .5)])
        _, second = self.make("C1 @ nudge right", scene=None)
        self.assertEqual(self.centers(second), [(.38, .5), (.7, .5)])
        self.assertEqual(first["seed"], second["seed"])
        self.assertEqual(second["v4_negative_prompt"]["caption"]["char_captions"][0]["centers"], [{"x": .38, "y": .5}])
        _, fourth = self.make("C1 @ move to grid Y25", scene=None)
        self.assertEqual(self.centers(fourth), [(.98, .98), (.7, .5)])
        result, old = self.make("rumia @ grid I13", model="nai:NAID4.5F", source="NovelAI Diffusion V4.5 4BDE2A90")
        self.assertEqual(self.centers(old), [(.3, .5)])
        self.assertIn("5x5", result["warnings"][0])

    def test_cases_check_every_scene_before_sending_then_keep_order_and_seed(self):
        seen = []

        def post(_, url, **given):
            body = given.get("json") or json.loads(dict(given["files"])["request"][1])
            seen.append(body)
            pack = io.BytesIO()
            with zipfile.ZipFile(pack, "w") as archive:
                archive.writestr("image_0.png", drawn(body, self.SOURCE))
            return SimpleNamespace(status_code=200, content=pack.getvalue(), headers={"Content-Type": "application/zip"}, text="", ok=True,
                                   raise_for_status=lambda: None, close=lambda: None)

        cases = [{"scene": "library", "characters": ["rumia"], "count": 2},
                 {"scene": "library", "characters": ["rumia @ grid I13", "flandre scarlet @ grid R13"]}]
        words = ("--mode", "NAI", "--credential-env", "NAIA_CLI_TEST_TOKEN", "generate", "--model", self.MODEL, "--seed", "18", "--cases")
        with patch("requests.Session.post", post), patch.dict(os.environ, {"NAIA_HEADLESS_GENERATION_EXECUTE": "1", "NAIA_CLI_TEST_TOKEN": "cli-secret-123456"}):
            error = self.fails("people_conflict", *words, json.dumps([cases[0], {**cases[1], "people": 1}]))
            self.assertEqual(error["details"]["failed_case"], 2)
            self.assertFalse(seen)
            preview = self.ok(*words, json.dumps(cases), "--dry-run")
            self.assertEqual(preview["cost"]["images"], 3)
            self.assertFalse(seen)
            use = (*words[:5], "--plan", preview["plan"])
            self.fails("invalid_arguments", *use, "--count", "2")
            made = self.ok(*use)
            self.fails("plan_unavailable", *use)
        self.assertEqual(made["count"], 3)
        self.assertEqual([body["parameters"]["seed"] for body in seen], [18, 19, 20])
        self.assertEqual(self.centers(seen[-1]["parameters"]), [(.34, .5), (.7, .5)])
        def tags(result):
            # The provider drops comments and empty separators such as #랜덤프롬프트.
            return [[tag.strip() for tag in item["prompt"].split(",") if tag.strip() and not tag.strip().startswith("#")]
                    for case in result["cases"] for item in case.get("items") or [case]]
        self.assertEqual(tags(preview), tags(made))
        self.assertEqual(len(self.ok("session")["images"]), 3)

    def test_a_comic_of_one_person(self):
        result, request = self.make("rumia, school uniform, smile @ panel 1", "C1, crying @ panel 2 left", "object, coffee mug @ panel 2 right", "C1 @ panel 3", scene="library, comic", more=("--rows", "1 2 1"))
        self.assertEqual(self.centers(request), [(.5, .167), (.3, .5), (.7, .5), (.5, .833)])
        for foreign in ("book", "reading", "open mouth", "black hair"):
            self.assertNotIn(foreign, request["v4_prompt"]["caption"]["base_caption"].split(", "), "what a post shows would be in every panel")
        first, second, mug, third = (row["char_caption"] for row in request["v4_prompt"]["caption"]["char_captions"])
        for text in (second, third):
            self.assertIn("rumia", text)
            self.assertIn("blonde hair", text)
            self.assertIn("school uniform", text)
            self.assertNotIn("smile", text, "what she does there stays there")
        self.assertIn("crying", second)
        self.assertEqual(mug, "object, coffee mug")
        base = request["v4_prompt"]["caption"]["base_caption"]
        for tag in ("4koma", "comic", "1girl"):
            self.assertEqual(base.split(", ").count(tag), 1, base)
        self.assertNotIn("3girls", base)
        self.assertEqual(result["cast"][1]["same_as"], "C1")

    def test_the_scene_knows_the_number_of_panels(self):
        _, request = self.make("rumia @ panel 1", "C1 @ 2컷", scene="library, 4koma")
        self.assertEqual(self.centers(request), [(.5, .125), (.5, .375)])
        self.assertIn("4koma", request["v4_prompt"]["caption"]["base_caption"])

    def test_the_first_one_is_recognized(self):
        from core.agent_compose import same_person
        first = {"prompt": "girl, short black hair, brown eyes, white hoodie, sitting, closed eyes, smile", "gender": "girl"}
        self.assertEqual(same_person(first, ["crying"], "", 1)["prompt"], "girl, short black hair, brown eyes, white hoodie, crying")

    def test_panels_are_sent_as_one_reads(self):
        _, request = self.make("rumia @ panel 1", "flandre scarlet @ panel 2 left", "C1 @ panel 3", '"Hi" @ panel 2 right', scene="4koma, 도서관")
        self.assertEqual(self.centers(request), [(.5, .167), (.3, .5), (.7, .5), (.5, .833)])
        self.assertIn("text: Hi", request["v4_prompt"]["caption"]["char_captions"][2]["char_caption"])
        self.assertIn("library", request["v4_prompt"]["caption"]["base_caption"].split(", "))

    def test_more_in_one_panel_stay_in_it(self):
        _, request = self.make("girl, short brown hair, white hoodie @ panel 1", "boy @ panel 2 left", '"Hi" @ panel 2 right', "other, cat @ panel 2 right",
                               "object, phone @ panel 2 right", "girl, short brown hair, white hoodie, smile @ panel 3", scene="4koma")
        self.assertEqual(self.centers(request), [(.5, .167), (.3, .5), (.6, .5), (.75, .5), (.9, .5), (.5, .833)])
        base = request["v4_prompt"]["caption"]["base_caption"].split(", ")
        self.assertIn("1girl", base, "the same girl written out twice is one girl")
        _, request = self.make("girl, red hair @ panel 1", "girl, red hair @ panel 1", "girl, black hair @ panel 2", scene="2koma")
        self.assertIn("3girls", request["v4_prompt"]["caption"]["base_caption"].split(", "))

    def test_the_second_person_is_c2(self):
        result, request = self.make("girl, red hair in a bun @ panel 1", '"Hello?" @ panel 1 right', "C1, smile @ panel 2 left", "old man, short beard @ panel 2 right", "orange cat @ panel 3 left",
                                    "C2, laughing @ panel 3", scene="rain", more=("--rows", "1 2 1"))
        texts = [row["char_caption"] for row in request["v4_prompt"]["caption"]["char_captions"]]
        self.assertEqual(texts, ["girl, red hair in a bun", "object, speech bubble at the edge of the panel, tail pointing out of the panel, nobody there, handwritten text: Hello?",
                                 "girl, red hair in a bun, smile", "boy, old man, short beard", "object, orange cat", "boy, old man, short beard, laughing"])
        self.assertEqual(self.centers(request)[2:4], [(.3, .5), (.7, .5)])
        base = request["v4_prompt"]["caption"]["base_caption"]
        for part in ("1girl", "1boy", "4koma", "the middle row is split into two panels side by side"):
            self.assertEqual(base.split(", ").count(part), 1, base)
        self.assertEqual(result["cast"][3]["at"], "panel 2 right (x 0.7, y 0.5)")

    def test_an_unclear_row_costs_nothing(self):
        error, _ = self.make("rumia @ panel 1 left", "flandre scarlet @ panel 1 right", "C1 @ panel 2", scene="comic", code=1)
        self.assertEqual((error["code"], error["details"]["rows"]["two panels"]), ("rows_needed", "2 1"))

    def test_speech(self):
        result, request = self.make('rumia, "안녕, 반가워" @ left', 'object, sign, "OPEN" @ right')
        texts = [row["char_caption"] for row in request["v4_prompt"]["caption"]["char_captions"]]
        self.assertTrue(texts[0].endswith("speech bubble, korean, handwritten text: 안녕, 반가워"), texts)
        self.assertEqual(texts[1], "object, sign, text: OPEN")
        self.assertNotIn("warnings", result)
        self.assertNotIn("안녕", request["v4_prompt"]["caption"]["base_caption"], "only where she is")
        self.assertEqual([agent_places._language(text) for text in ("Hi", "ㅎㅎ", "これ、猫", "你好")], [[], ["korean"], ["japanese"], ["chinese"]])
        result, request = self.make('rumia, "안녕"', model="nai:NAID4.5F", source="NovelAI Diffusion V4.5 4BDE2A90")
        self.assertIn("text: 안녕", request["v4_prompt"]["caption"]["base_caption"], "the app moves it, as NovelAI's site does")
        self.assertIn("V5", result["warnings"][0])

    def test_a_bubble_has_a_place_of_its_own(self):
        result, request = self.make("rumia", '"어서 와!" @ top left')
        texts = [row["char_caption"] for row in request["v4_prompt"]["caption"]["char_captions"]]
        self.assertEqual((texts[1], self.centers(request)[1]), ("object, speech bubble, korean, handwritten text: 어서 와!", (.3, .2)))
        self.assertNotIn("어서", texts[0])
        self.assertEqual(self.centers(request)[0], (.5, .5), "a bubble does not push her away")
        self.assertIn("1girl", request["v4_prompt"]["caption"]["base_caption"])
        error, _ = self.make("asuna", '"어서 와!" @ top left', code=2)
        self.assertEqual(error["details"]["characters_then"], ["NUMBER", '"어서 와!" @ top left'])

    def test_a_thing_is_not_a_person(self):
        result, request = self.make("object, coffee mug @ bottom", scene="library, reading")
        self.assertIn("1girl", request["v4_prompt"]["caption"]["base_caption"], "the person of the post stays")
        self.assertNotIn("looks_taken_out", result["made_from"])

    def test_c1_needs_an_earlier_entry(self):
        error, _ = self.make("C2, smile @ left", "rumia", code=1)
        self.assertEqual(error["code"], "invalid_arguments")

    def test_the_question_for_a_name_keeps_the_places(self):
        error, _ = self.make('asuna, "Hi" @ left', "C1, smile @ right", "rumia @ top", code=2)
        self.assertEqual(error["details"]["characters_then"], ['NUMBER, "Hi" @ left', "C1, smile @ right", "rumia @ top"])

    def test_somebody_moves_in_the_last_image(self):
        first, old = self.make("rumia @ left", "flandre scarlet @ right")
        result, new = self.make("rumia @ more left", scene=None)
        self.assertEqual(self.centers(new), [(.2, .5), (.7, .5)])
        for key in ("seed", "steps", "scale", "width", "height", "negative_prompt", "sampler"):
            self.assertEqual(old[key], new[key], key)
        for request in (old, new):
            for row in request["v4_prompt"]["caption"]["char_captions"]:
                row.pop("centers")
        self.assertEqual(old["v4_prompt"], new["v4_prompt"])
        self.assertEqual(result["moved"][0]["to"], "x 0.2, y 0.5")
        _, new = self.make("C2 @ move to the top", scene="library, a new idea")   # small models repeat the scene
        self.assertEqual((self.centers(new), new["seed"]), ([(.2, .5), (.7, .2)], old["seed"]))
        error, _ = self.make("cirno @ more left", scene=None, code=1)
        self.assertEqual((error["code"], len(error["details"]["in_the_image"])), ("character_not_found", 2))

    def test_an_image_without_places_can_be_changed(self):
        self.make("rumia", "flandre scarlet")
        _, request = self.make("루미아 @ 조금 더 위로", scene=None)
        self.assertEqual(self.centers(request)[0], (.5, .4))
        self.assertTrue(request["v4_prompt"]["use_coords"])

    def test_nothing_to_move(self):
        self.assertEqual(self.make("rumia @ more left", scene=None, code=1)[0]["code"], "nothing_to_move")

    def test_where_places_do_not_exist(self):
        result = self.ok("--mode", "WEBUI", "random", "--scene", "library", "--character", "rumia @ left")
        self.assertIn("Tell the user", result["warnings"][0])
        self.assertNotIn("@", result["prompt"])
        self.assertIn("rumia", result["prompt"])


for name in [name for name in dir(scenes.Scene) if name.startswith("test") and name not in vars(Placed)]:
    setattr(Placed, name, None)   # they run in their own file


class Tool(unittest.TestCase):
    def test_the_tool_passes_them_on(self):
        words = agent_mcp.command("generate", {"characters": ["rumia @ more left"]}, Path("."))
        self.assertIn("--character=rumia @ more left", words)
        self.assertIn("@ left", json.dumps(agent_mcp.TOOLS["generate"][1]))

    def test_moving_somebody_is_not_a_search(self):
        for words in ("방금 만든 그림에서 레이무만 조금 더 왼쪽으로 옮겨줘", "미쿠를 살짝 위로", "move miku to the left"):
            with self.assertRaisesRegex(agent_mcp.Refused, "more left"):
                agent_mcp.command("image", {"words": words}, Path("."))
        for words in ("왼쪽에 미쿠가 있는 그림 찾아줘", "어제 만든 그림 하나 더"):
            self.assertEqual(agent_mcp.command("image", {"words": words}, Path(".")), ["image", "--", words])


if __name__ == "__main__":
    unittest.main()
