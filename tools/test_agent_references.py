"""generate --reference: a picture as character, style or outfit reference (core.agent_references).

The request goes through the app's own services up to the HTTP call, which is replaced: nothing is contacted or paid."""
from __future__ import annotations

import base64
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from PIL import Image  # noqa: E402

import test_agent_scene as scenes  # noqa: E402
from core import agent_cli as cli  # noqa: E402
from core import agent_mcp, agent_references  # noqa: E402


def picture(color, size=(64, 96)):
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, "PNG")
    return data.getvalue()


class Words(unittest.TestCase):
    def test_a_picture_with_wishes_behind_it(self):
        read = agent_references.read
        self.assertEqual(read("C:/my pictures/a, b.png"), {"image": "C:/my pictures/a, b.png", "as": None, "same_outfit": None, "strength": None, "fidelity": None})
        self.assertEqual(read("Mia, 캐릭터, 같은 옷, 0.6, fidelity 0.4"),
                         {"image": "Mia", "as": "character", "same_outfit": True, "strength": 0.6, "fidelity": 0.4})
        self.assertEqual(read("a.png, style, strength=2")["strength"], 2)
        self.assertEqual(read('{"image": "a, style.png", "as": "character&style", "same_outfit": true}')["as"], "character+style")
        for words in ("character+outfit", "outfit, character", "캐릭터 & 옷", "character, same outfit"):
            row = read("a.png, " + words)
            self.assertEqual((row["image"], row["as"], row["same_outfit"]), ("a.png", "character", True), words)
        self.assertEqual(read("a.png, character+style+outfit")["as"], "character+style")
        for wrong in ("a.png, style+outfit", "", ", style", '{"image": "a.png", "as": "pose"}', '{"image": "a.png", "weight": 1}', "a.png, 9", '{"image": "a.png", "strength": true}', "{no"):
            with self.assertRaises(agent_references.ReferenceError_, msg=wrong):
                read(wrong)


class References(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="naia-cli-references-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.data = cls.root / "user-data"
        kept = cls.data / "save" / "character_reference"
        for part in ("images", "metadata"):
            (kept / part).mkdir(parents=True)
        for name, color in (("aaaa1111", "red"), ("bbbb2222", "green"), ("cccc3333", "blue")):
            (kept / "images" / f"{name}.png").write_bytes(picture(color))
        (kept / "metadata" / "aaaa1111.json").write_text('{"character_prompt": "girl, cape", "character_uc": "hat"}', encoding="utf-8")
        (cls.data / "save" / "ref_vibe_library.json").write_text(json.dumps({"version": 2, "character_reference": {
            "items": {"aaaa1111": {"name": "Mia", "group": "character", "settings": {"reference_type": "character", "strength": 1, "fidelity": 0.5}},
                      "bbbb2222": {"name": "Coat", "category": "c1", "group": "outfit"}, "cccc3333": {"name": "Coat", "group": "style"}},
            "categories": [{"id": "c1", "name": "Winter", "group": "outfit"}]}}), encoding="utf-8")
        # What is switched on in the app must not come along.
        (cls.data / "save" / "CharacterReferenceModule_NAI.json").write_text(json.dumps({"NAI": {"frames": [
            {"file_hash": "cccc3333", "is_enabled": True, "reference_type": "style"}]}}), encoding="utf-8")
        # The app shows a model without references; the one of the call decides.
        (cls.data / "save" / "app_settings.json").write_text(json.dumps({"remote_web": {
            "version": 2, "api_mode": "NAI", "remote_param_planes": {"NAI": {"model": "NAID3"}}}}), encoding="utf-8")
        cls.file = cls.root / "my, picture.png"
        cls.file.write_bytes(picture("yellow"))
        for change in (patch.dict(os.environ, {"NAIA_USER_DATA_DIR": str(cls.data), "NAIA_DISABLE_LEGACY_SAVE_FALLBACK": "1", "NAIA_ELECTRON": "0",
                                               "NAIA_CLI_NO_BROWSER": "1", "NAIA_CLI_TEST_TOKEN": "cli-secret-never-output-123456"}),
                       patch("core.agent_profile.data_folders", side_effect=lambda source, *rest, **more: [(Path(source.data_dir), "profile")])):
            change.start()
            cls.addClassCleanup(change.stop)

    def files(self):
        return {path: path.read_bytes() for path in (self.data / "save").rglob("*") if path.is_file()}

    def call(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        self.assertNotIn("cli-secret-never-output", out.getvalue() + err.getvalue())
        return code, json.loads(out.getvalue())

    def draw(self, model, *references, more=("--dry-run",), mode="NAI", name="new"):
        words = [word for text in references for word in ("--reference", text)]
        return self.call("--mode", mode, "--credential-env", "NAIA_CLI_TEST_TOKEN", "generate", "--prompt", "1girl, reading", "--model", model,
                         "--width", "832", "--height", "1216", "--steps", "28", "--output", str(self.root / f"{name}.png"), *words, *more)

    def sent(self, model, *references, name, more=()):
        """(answer, the parameters NovelAI would have got)"""
        seen = []
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as pack:
            pack.writestr("image_0.png", picture("white", (832, 1216)))

        class Answer(SimpleNamespace):
            def raise_for_status(self):
                return None

            def close(self):
                return None

        def post(session, url, **given):
            if "json" in given:
                seen.append(given["json"])
            else:
                parts = given.get("files") or {}
                parts = dict(parts) if not isinstance(parts, dict) else parts
                body = parts["request"][1]
                body = json.loads(body.read() if hasattr(body, "read") else body)
                body["blobs"] = [key for key in parts if key != "request"]
                seen.append(body)
            return Answer(status_code=200, content=archive.getvalue(), headers={"Content-Type": "application/zip"}, text="", ok=True)
        with patch("requests.Session.post", post), patch.dict(os.environ, {"NAIA_HEADLESS_GENERATION_EXECUTE": "1"}):
            code, body = self.draw(model, *references, more=more, name=name)
        self.assertEqual(code, 0, body)
        self.assertEqual(len(seen), 1)
        return body["result"], seen[0]

    def test_clothes_come_along_unless_others_are_wanted(self):
        def kind(*references, more=("--dry-run",)):
            code, body = self.draw("NAID5F", *references, more=more)
            self.assertEqual(code, 0, body)
            return [bool(row.get("same_outfit")) for row in body["result"]["references"]], body["result"]["references"][0]["takes"]
        self.assertEqual(kind(str(self.file))[0], [True])
        self.assertIn("WITH the clothes", kind(f"{self.file}, character")[1])
        for words in ("character, clothes off", "캐릭터, 다른 옷"):
            self.assertEqual(kind(f"{self.file}, {words}")[0], [False])
        self.assertIn("NOT the clothes", kind(f"{self.file}, clothes off")[1])
        self.assertEqual(kind(str(self.file), "Winter/Coat")[0], [False, False], "the clothes of the other picture")
        self.assertEqual(kind(f"{self.file}, style")[0], [False])
        for said, worn in (("1girl, long red dress, reading", False), ("1girl, (school uniform:1.1)", False), ("1girl, petting a cat", True)):
            args = SimpleNamespace(scene=said, prompt=None, character=[])
            self.assertEqual(agent_references._names_clothes(args), not worn, said)

    def test_the_clipboard(self):
        drawn = Image.open(io.BytesIO(picture("orange")))
        with patch("PIL.ImageGrab.grabclipboard", side_effect=AssertionError("read without asking")):
            for _ in range(2):   # and not on the spot either
                code, body = self.draw("NAID5F", "clipboard, character")
                self.assertEqual((code, body["error"]["code"]), (2, "clipboard_ask_first"))
        waited = patch("core.agent_references._ANSWER_TAKES", 0)
        waited.start()
        self.addCleanup(waited.stop)
        with patch("PIL.ImageGrab.grabclipboard", return_value=drawn):
            code, body = self.draw("NAID5F", "clipboard, character")
        self.assertEqual(code, 0, body)
        kept = Path(body["result"]["references"][0]["file"])
        with Image.open(kept) as image:
            self.assertEqual(image.convert("RGB").getpixel((3, 3)), (255, 165, 0))
        self.assertEqual(self.draw("NAID5F", f"{kept.as_posix()}, style")[0], 0)
        self.assertEqual(self.draw("NAID5F", "clipboard")[1]["error"]["code"], "clipboard_ask_first", "asked again for the next one")
        with patch("PIL.ImageGrab.grabclipboard", return_value=[str(self.file)]):
            self.assertEqual(self.draw("NAID5F", "클립보드")[1]["result"]["references"][0]["file"], self.file.as_posix())
        for nothing in (None, [str(self.root / "a.txt")]):
            self.draw("NAID5F", "clipboard")
            with patch("PIL.ImageGrab.grabclipboard", return_value=nothing):
                code, body = self.draw("NAID5F", "clipboard")
            self.assertEqual((code, body["error"]["code"]), (2, "reference_not_found"))
            self.assertIn("ask", body["error"]["details"])

    def test_a_file_goes_to_v45_as_the_model_takes_it(self):
        before = self.files()
        result, request = self.sent("NAID4.5F", f"{self.file}, 0.6, fidelity 0.4", name="v45")
        given = request["parameters"]
        self.assertEqual([row["caption"]["base_caption"] for row in given["director_reference_descriptions"]], ["character"])
        self.assertEqual((given["director_reference_strength_values"], given["director_reference_secondary_strength_values"]), ([0.6], [0.6]))
        with Image.open(io.BytesIO(base64.b64decode(given["director_reference_images"][0]))) as image:
            self.assertEqual(image.size, (1024, 1536))
        row = result["references"][0]
        self.assertEqual((row["name"], row["as"], row["strength"], row["fidelity"]), ("my, picture.png", "character", 0.6, 0.4))
        self.assertNotIn("references_problem", result)
        self.assertEqual(result["references_cost"]["anlas"], 5)
        kept = self.call("inspect", str(self.root / "v45.png"))[1]
        self.assertIn(row["id"], json.dumps(kept))
        self.assertNotIn("my, picture", json.dumps(kept["result"].get("naia_cli") or kept["result"]).replace(str(self.root), ""))
        self.assertEqual(before, self.files(), "the user's panel and pictures are only read")

    def test_v5_takes_outfits_and_more_strength(self):
        result, request = self.sent("NAID5F", "Mia, same outfit, 2", "Winter/Coat", name="v5")
        given = request["parameters"]
        self.assertEqual([row["caption"]["base_caption"] for row in given["director_reference_descriptions"]], ["character_mainoutfit", "costume"])
        self.assertEqual(given["director_reference_strength_values"], [2, 1])
        self.assertEqual([row["as"] for row in result["references"]], ["character", "outfit"], "a saved picture is what the user keeps it as")
        self.assertEqual(result["references_cost"]["anlas"], 10)

    def test_the_cost_counts_every_picture_and_image(self):
        code, body = self.draw("NAID4.5F", str(self.file), "Mia", more=("--dry-run", "--count", "3"))
        self.assertEqual(code, 0, body)
        self.assertEqual((body["result"]["cost"]["anlas"], body["result"]["references_cost"]["anlas"]), (30, 30))
        self.assertNotIn(base64.b64encode(picture("yellow")).decode()[:40], json.dumps(body), "no picture data in the answer")
        self.assertEqual(self.draw("NAID4.5F")[1]["result"]["cost"]["anlas"], 0)

    def test_the_same_picture_twice_is_paid_once(self):
        result, request = self.sent("NAID5F", str(self.file), f"{self.file}, same outfit, 0.7", f"{self.file}, style", name="twice")
        self.assertEqual([row["caption"]["base_caption"] for row in request["parameters"]["director_reference_descriptions"]], ["character_mainoutfit", "style"])
        self.assertEqual((result["references"][0]["strength"], result["references_cost"]["anlas"]), (0.7, 10))

    def test_what_a_model_or_engine_cannot_do_is_asked_before_anything_is_made(self):
        for model, reference in (("NAID5FM", "Mia"), ("NAID4.5F", "Mia, outfit")):
            code, body = self.draw(model, reference)
            self.assertEqual((code, body["error"]["code"]), (2, "reference_not_supported"), body)
            options = body["error"]["details"]["needs"][0]["options"]
            self.assertIn(["connections", "use", "NAI", "--model", "nai:NAID5F"], [row["then"] for row in options])
            self.assertNotIn("nai:NAID5FM", [row["value"] for row in options])
        code, body = self.call("--mode", "COMFYUI", "generate", "--prompt", "x", "--reference", "Mia", "--output", str(self.root / "c.png"), "--dry-run")
        self.assertEqual((body["error"]["code"], body["error"]["details"]["needs"][0]["then"]), ("reference_not_supported", ["connections", "use", "NAI"]), body)
        row = self.draw("NAID4.5F", "Mia, same outfit, 3, fidelity 0")[1]["result"]["references"][0]
        self.assertEqual((row["strength"], row["fidelity"], "same_outfit" in row), (1, 0, False))
        self.assertIn("up to 1", row["note"])

    def test_the_picture_somebody_means(self):
        def error(word):
            code, body = self.draw("NAID5F", word)
            self.assertEqual(code, 2, body)
            return body["error"]
        unclear = error("coat")
        self.assertEqual((unclear["code"], [row["number"] for row in unclear["details"]["items"]]), ("reference_unclear", [1, 2]))
        self.assertTrue(Path(unclear["details"]["picture"]["file"]).is_file())
        chosen = unclear["details"]["items"][1]
        self.assertEqual(self.draw("NAID5F", "2")[1]["result"]["references"][0]["id"], chosen["id"], "the number of that question")
        self.assertEqual(self.draw("NAID5F", "bbbb2222")[1]["result"]["references"][0]["as"], "outfit")
        missing = error("Miaa")
        self.assertEqual((missing["code"], missing["details"]["similar"]), ("reference_not_found", ["Mia"]))
        self.assertEqual(error("https://example.com/a.png")["code"], "reference_not_found")
        self.assertEqual(error("g7")["code"], "result_not_found")
        text = self.root / "text.png"
        text.write_text("no picture", encoding="utf-8")
        self.assertEqual(error(str(text))["code"], "reference_unreadable")

    def test_the_saved_ones_are_listed_with_numbers_and_a_picture(self):
        code, body = self.call("--mode", "NAI", "library", "list", "--kind", "reference", "--limit", "2")
        self.assertEqual(code, 0, body)
        first = body["result"]["items"][0]
        self.assertEqual([row["number"] for row in body["result"]["items"]], [1, 2])
        self.assertTrue(Path(body["result"]["picture"]["file"]).is_file())
        body = self.call("--mode", "NAI", "library", "list", "--kind", "reference", "--limit", "2", "--offset", "2")[1]
        third = body["result"]["items"][0]
        self.assertEqual(third["number"], 3)
        self.assertEqual(self.draw("NAID5F", "3번")[1]["result"]["references"][0]["id"], third["id"])
        self.assertEqual(self.draw("NAID5F", "1")[1]["result"]["references"][0]["id"], first["id"], "the first page still counts")

    def test_the_models_say_what_they_take(self):
        rows = {row["id"]: row["references"] for row in self.call("--mode", "NAI", "models")[1]["result"]["items"]}
        self.assertIn("outfit", rows["nai:NAID5F"]["as"])
        self.assertNotIn("outfit", rows["nai:NAID4.5F"]["as"])
        self.assertIsNone(rows["nai:NAID5FM"])

    def test_a_json_request_and_the_tool_take_objects(self):
        request = self.root / "request.json"
        request.write_text(json.dumps({"command": "generate", "mode": "NAI", "credential_env": "NAIA_CLI_TEST_TOKEN", "prompt": "1girl", "model": "NAID5F",
                                       "output": str(self.root / "json.png"), "dry_run": True,
                                       "reference": [{"image": str(self.file), "as": "style", "strength": 0.5}, "Mia"]}), encoding="utf-8")
        code, body = self.call("run", str(request))
        self.assertEqual(code, 0, body)
        self.assertEqual([(row["as"], row["strength"]) for row in body["result"]["references"]], [("style", 0.5), ("character", 1)])
        words = agent_mcp.command("generate", {"scene": "library", "references": [{"image": "C:/a, b.png", "as": "outfit"}, "Mia"]}, self.root)
        given = cli.parse_args(words).reference
        self.assertEqual([agent_references.read(text)["image"] for text in given], ["C:/a, b.png", "Mia"])
        self.assertIn("캐릭터 레퍼런스", agent_mcp.INSTRUCTIONS)
        with self.assertRaises(agent_mcp.Refused):
            agent_mcp.command("generate", {"scene": "library", "references": [3]}, self.root)


class ReferenceScene(scenes.Scene):
    """With --scene the post gives way to what the picture shows."""

    def drawn(self, *references):
        words = [word for text in references for word in ("--reference", text)]
        with patch.dict(os.environ, {"NAIA_CLI_TEST_TOKEN": "x" * 20}):
            return self.ok("--mode", "NAI", "--credential-env", "NAIA_CLI_TEST_TOKEN", "generate", "--scene", self.wish, "--model", "NAID5F", "--dry-run", *words)

    def setUp(self):
        super().setUp()
        self.wish = "library, reading"
        self.file = Path(self.temp_folder()) / "a.png"
        self.file.write_bytes(picture("red"))

    def temp_folder(self):
        folder = tempfile.TemporaryDirectory(prefix="naia-cli-reference-scene-")
        self.addCleanup(folder.cleanup)
        return folder.name

    def test_looks_and_clothes_of_the_post(self):
        self.assertNotIn("black hair", self.body(self.drawn(f"{self.file}")))
        self.assertIn("black hair", self.body(self.drawn(f"{self.file}, style")))
        self.wish = "beach"
        self.assertIn("dress", self.body(self.drawn(f"{self.file}, clothes off")), "the clothes stay those of the scene")
        self.assertNotIn("dress", self.body(self.drawn(f"{self.file}")), "somebody in a picture comes with the clothes")
        self.assertNotIn("dress", self.body(self.drawn(f"{self.file}, same outfit")))
        self.assertNotIn("dress", self.body(self.drawn(f"{self.file}, outfit")))


for _name in [name for name in dir(scenes.Scene) if name.startswith("test_")]:   # only its small event map is wanted here
    setattr(ReferenceScene, _name, None)


if __name__ == "__main__":
    unittest.main()
