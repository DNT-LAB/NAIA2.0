"""A past picture larger or neater: the words, what is possible, and the way from the words to the file."""
import base64
import io
import json
from datetime import datetime, timedelta
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import test_agent_album as album
from core import agent_album, agent_enlarge
from core.agent_image import KEY
from core.api_service import APIService

SECRET = album.SECRET


class Words(unittest.TestCase):
    def test_what_they_want(self):
        for kind, texts in {
            "big": ("이거 업스케일해줘", "3번 키워줘", "방금 그거 더 크게 해줘", "어제 만든 미쿠 그림 2배로 키워줘", "그림을 크게 해줘", "make it bigger", "Upscale the last image"),
            "fine": ("마지막 그림 다듬어줘", "3번을 다듬어줘", "이 그림 좀 더 깔끔하게 해줘", "enhance number 2"),
            "part": ("눈을 크게 해줘", "손만 다듬어줘", "가슴을 더 크게 만들어줘", "손만 고쳐줘"),
            "": ("업스케일한 그림 보여줘", "어제 다듬은 그림 찾아줘", "방금 그거 다시", "어제 미쿠 그림 찾아줘"),
        }.items():
            for text in texts:
                with self.subTest(text):
                    self.assertEqual(agent_album.kind_of(text), kind)

    def test_which_picture(self):
        for text, rest in (("3번 키워줘", "3번"), ("어제 만든 미쿠 그림 2배로 키워줘", "어제 만든 미쿠 그림"), ("마지막 그림 다듬어줘", "마지막 그림"), ("이거 크게 해줘", "")):
            self.assertEqual(agent_album.which(text), rest)

    def test_sizes(self):
        self.assertEqual(agent_enlarge.fit((832, 1216), 1), (832, 1216))
        self.assertEqual(agent_enlarge.fit((832, 1216), 1.5), (1280, 1856))
        self.assertEqual(agent_enlarge.fit((1000, 700), 1), (1024, 704))


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        album.Server.setUpClass.__func__(cls)
        cls.file = album.place(cls.data / "cli_images", "big.png", album.nai(f"1girl, hatsune miku, umbrella, {SECRET}", people=[f"girl, {SECRET}"], size=(832, 1216)),
                               datetime.now() - timedelta(minutes=1))
        cls.file_bytes = cls.file.read_bytes()

    end, setUp, cli, hidden, page, shown = (album.Server.__dict__[name] for name in ("end", "setUp", "cli", "hidden", "page", "shown"))

    def ask(self, words, *more, code=0):
        got, body = self.cli("image", *more, words)
        self.assertEqual(got, code, body)
        self.hidden(self.text.replace(words, ""))
        return body["result"] if code == 0 else body["error"]

    def press(self, given, *, refuse=None, twice=True):
        """`refuse`: the status for each address."""
        seen, refuse = [], refuse or {}

        class Answer(SimpleNamespace):
            def raise_for_status(self):
                if self.status_code >= 400:
                    import requests
                    raise requests.exceptions.HTTPError(f"{self.status_code} Client Error", response=self)

            def json(self):
                return {"message": "no"}

            def close(self):
                return None

        def post(session, url, **got):
            body = got.get("json")
            if body is None:
                part = dict(got["files"])["request"][1]
                body = json.loads(part.read() if hasattr(part, "read") else part)
            seen.append((url, body, got.get("headers")))
            if url in refuse:
                return Answer(status_code=refuse[url], content=b"{}", headers={"Content-Type": "application/json"}, text="{}", ok=False)
            if "upscale" in url:
                with Image.open(io.BytesIO(base64.b64decode(body["image"]))) as given_picture:
                    self.assertEqual((given_picture.format, given_picture.mode), ("PNG", "RGB"))
                    size = given_picture.width * 2, given_picture.height * 2
                out = io.BytesIO()
                Image.new("RGB", size, "teal").save(out, "PNG")
                made = out.getvalue()
            else:
                size = body["parameters"]["width"], body["parameters"]["height"]
                made = album.nai(body["input"], size=size, seed=body["parameters"]["seed"], request_type="Img2ImgRequest")
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w") as pack:
                pack.writestr("image_0.png", made)
            return Answer(status_code=200, content=archive.getvalue(), headers={"Content-Type": "application/zip"}, text="", ok=True)
        with patch("requests.Session.post", post):
            status, body = self.page("rework", given)
            self.assertEqual(status, 202, body)
            if twice:
                self.assertEqual(self.page("rework", given)[0], 409)
            for _ in range(600):
                state = self.page("state")[1]
                if state["making"]["state"] != "working":
                    break
                time.sleep(0.05)
        return state, seen

    def row(self):
        return next(row for row in self.shown()["rows"] if Path(self.server.albums["default"].picture(row["id"]).path) == self.file)["id"]

    def start(self, words, **more):
        self.ask(words)
        return {"asked": self.page("state")[1]["asked"], "id": self.row(), **more}

    def test_larger(self):
        found = self.ask("미쿠 우산 그림 크게 해줘")
        self.assertEqual(found["wish"], "twice as large")
        self.assertIn("not_made_yet", found)
        self.assertNotIn("change", found)
        state = self.page("state")[1]
        self.assertEqual(state["fix"]["kind"], "big")
        name = self.row()
        detail = self.page(f"detail/{state['asked']}/{name}")[1]
        self.assertEqual((detail["big"]["size"], detail["big"]["anlas"], detail["big"]["measured"]), ([1664, 2432], 1, True))
        state, seen = self.press({"asked": state["asked"], "id": name, "kind": "big"})
        self.assertEqual(state["making"], {"state": "done", "count": 1}, state["making"])
        self.assertEqual(len(seen), 1)
        self.assertEqual((seen[0][0], set(seen[0][1]), seen[0][1]["model"]), (APIService.NAI_UPSCALE_URL, {"image", "model"}, "nai-diffusion-5-full"))
        made = Path(self.server.albums["default"].picture(state["made"][0]["id"]).path)
        self.assertNotIn("base", {key for key, value in state["made"][0].items() if value})
        with Image.open(made) as opened:
            self.assertEqual(opened.size, (1664, 2432))
            self.assertEqual(json.loads(opened.info["Comment"])["seed"], 7)
            self.assertEqual(json.loads(opened.info[KEY])["enlarged"], {"from": "big.png", "size": [832, 1216]})
        self.assertEqual(self.file.read_bytes(), self.file_bytes)
        self.assertEqual(self.ask("미쿠 우산 그림 크게 해줘")["made"], {"pictures": 1, "state": "done"})
        # What came is too large for one more time, and can be made again from its own settings.
        detail = self.page(f"detail/{state['asked']}/n0")[1]
        self.assertEqual((detail["big"]["ok"], detail["fine"]["ok"]), (False, False))

    def test_never_the_dear_way_by_itself(self):
        given = self.start("미쿠 우산 그림 크게 해줘", kind="big")
        self.assertEqual(self.page("rework", {**given, "old": True})[0], 422)
        state, seen = self.press(given, refuse={APIService.NAI_UPSCALE_URL: 400})
        self.assertEqual([url for url, *_ in seen], [APIService.NAI_UPSCALE_URL])
        self.assertEqual((state["making"]["state"], state["making"]["old"]), ("failed", given["id"]))
        self.assertIn("약 7 Anlas", state["making"]["error"])
        state, seen = self.press({**given, "old": True})
        self.assertEqual([url for url, *_ in seen], [APIService.NAI_UPSCALE_LEGACY_URL])
        self.assertEqual({key: seen[0][1][key] for key in ("width", "height", "scale")}, {"width": 832, "height": 1216, "scale": 2})
        self.assertEqual(state["making"]["state"], "done")

    def test_refused_for_another_reason(self):
        given = self.start("미쿠 우산 그림 크게 해줘", kind="big")
        before = set((self.data / "cli_images").iterdir())
        for status, word in ((401, "토큰"), (402, "Anlas")):
            state, seen = self.press(given, refuse={APIService.NAI_UPSCALE_URL: status})
            self.assertEqual((len(seen), state["making"]["state"], "old" in state["making"]), (1, "failed", False))
            self.assertIn(word, state["making"]["error"])
        self.assertEqual(set((self.data / "cli_images").iterdir()), before)

    def test_neater(self):
        found = self.ask("미쿠 우산 그림 다듬어줘")
        self.assertEqual(found["wish"], "drawn lightly anew")
        state = self.page("state")[1]
        name = self.row()
        ways = self.page(f"detail/{state['asked']}/{name}")[1]["fine"]["ways"]
        self.assertEqual((ways["1"]["size"], ways["1"]["anlas"], ways["1.5"]["size"]), ([832, 1216], 0, [1280, 1856]))
        self.assertGreater(ways["1.5"]["anlas"], 20)
        given = {"asked": state["asked"], "id": name, "kind": "fine", "scale": 1, "strength": .2}
        state, seen = self.press(given)
        self.assertEqual(state["making"], {"state": "done", "count": 1}, state["making"])
        body = seen[0][1]
        self.assertEqual((body["action"], body["model"], body["input"]), ("img2img", "nai-diffusion-4-5-full", f"1girl, hatsune miku, umbrella, {SECRET}"))
        self.assertEqual([body["parameters"][key] for key in ("strength", "noise", "width", "height")], [.2, 0, 832, 1216])
        self.assertEqual([item["char_caption"] for item in body["parameters"]["v4_prompt"]["caption"]["char_captions"]], [f"girl, {SECRET}"])
        self.assertNotEqual(body["parameters"]["seed"], 7)
        state, seen = self.press({**given, "scale": 1.5, "strength": .4})
        with Image.open(io.BytesIO(base64.b64decode(seen[0][1]["parameters"]["image"]))) as sent:
            self.assertEqual(sent.size, (1280, 1856))
        self.assertEqual(seen[0][1]["parameters"]["strength"], .4)
        made = Path(self.server.albums["default"].picture(state["made"][0]["id"]).path)
        with Image.open(made) as opened:
            self.assertEqual(json.loads(opened.info[KEY])["refined"], {"from": "big.png", "strength": .4, "scale": 1.5})
        self.cli("session", "show")
        self.hidden(self.text)

    def test_what_is_refused(self):
        given = self.start("미쿠 우산 그림 다듬어줘", kind="fine", scale=1, strength=.2)
        for wrong in ({"kind": "x"}, {"kind": None}, {"scale": 2}, {"scale": True}, {"strength": .9}, {"strength": "0.2"}, {"strength": float("nan")}, {"id": "n77"}):
            with self.subTest(wrong):
                status, body = self.page("rework", {**given, **wrong})
                self.assertEqual(status, 422)
                self.assertTrue(body["why"])
        self.assertEqual(self.page("rework", {**given, "asked": 1})[0], 409)
        self.assertEqual(self.ask("ANIMA로 만든 그림 크게 해줘", code=2)["code"], "not_available")
        self.assertEqual(self.ask("오른쪽으로 그림을 더 넓혀줘", "--picture", self.file, code=2)["code"], "not_available")

    def test_a_picture_of_this_conversation(self):
        file = album.place(self.root / "elsewhere", "own.png", self.file_bytes, datetime.now())
        name = self.server.session("default").add("images", {"group": "a" * 12, "title": "x", "file": str(file), "mode": "NAI"})
        found = self.ask("이거 크게 해줘", "--picture", name, "--change", "larger")   # a word too much from a small model
        self.assertNotIn("hidden_from_you", found)
        state = self.page("state")[1]
        self.assertEqual((state["fix"]["kind"], bool(state["fix"]["open"])), ("big", True))
        self.press({"asked": state["asked"], "id": state["fix"]["open"], "kind": "big"})
        found = self.ask("이거 크게 해줘", "--picture", name)
        kept = self.server.session("default").get("images", found["made"]["images"][0])
        self.assertEqual(kept["title"], "크게")
        self.assertTrue(Path(kept["file"]).is_file())
        other = album.place(self.root / "elsewhere", "other.png", self.file_bytes, datetime.now())
        found = self.ask("이거 크게 해줘", "--picture", other)
        self.assertNotIn("made", found, "the same words about another picture are another wish")
        self.assertEqual(self.page("state")[1]["making"]["state"], "none")

    def test_a_transparent_picture(self):
        file = album.place(self.root / "elsewhere", "clear.png", self.file_bytes, datetime.now())
        with Image.open(file) as opened:
            opened.load()
            clear, info = opened.convert("RGBA"), opened.info
        clear.putpixel((3, 3), (0, 0, 0, 0))
        from PIL.PngImagePlugin import PngInfo
        texts = PngInfo()
        for key, value in info.items():
            texts.add_text(key, value)
        clear.save(file, pnginfo=texts)
        self.ask("이거 크게 해줘", "--picture", file)
        state = self.page("state")[1]
        state, seen = self.press({"asked": state["asked"], "id": state["fix"]["open"], "kind": "big"}, twice=False)   # over before a second press
        self.assertEqual((seen, state["making"]["state"]), ([], "failed"))
        self.assertIn("투명", state["making"]["error"])


if __name__ == "__main__":
    unittest.main()
