"""Changing a part of a past picture: the words, the painted place, the request to NovelAI (a stand-in) and the picture that comes out."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from PIL import Image

from core import agent_album, agent_inpaint, agent_look, agent_mcp
import test_agent_album as album

SECRET = album.SECRET


def paint(size, *boxes):
    wide, high = -(-size[0] // 8), -(-size[1] // 8)
    return "".join("1" if any(left <= x * 8 < right and top <= y * 8 < bottom for left, top, right, bottom in boxes) else "0"
                   for y in range(high) for x in range(wide))


class Words(unittest.TestCase):
    def test_which_picture(self):
        for text, said in (("손 좀 고쳐줘", ""), ("이 그림 손만 고쳐줘", ""), ("어제 만든 미쿠 그림 손 좀 고쳐줘", "어제 만든 미쿠 그림"), ("3번 그림에서 배경을 수정해줘", "3번 그림"),
                           ("방금 그거 눈 고쳐줘", "방금 그거"), ("fix the hand in the last picture", "the last picture"), ("fix the hand", "")):
            with self.subTest(text):
                self.assertEqual(agent_album.which(text), said)


class Place(unittest.TestCase):
    SIZE = 832, 1216

    def frame(self, *boxes, size=SIZE, focus=True):
        return agent_inpaint.frame(size, agent_inpaint.mask_of(paint(size, *boxes), size), focus)

    def test_what_is_sent(self):
        self.assertEqual(self.frame((400, 600, 480, 680), focus=False), ((0, 0, 832, 1216), (832, 1216), False))
        for box in ((400, 600, 480, 680), (0, 0, 80, 80), (752, 1136, 832, 1216), (0, 600, 832, 680), (400, 0, 440, 1216)):
            with self.subTest(box):
                shot = self.frame(box)
                left, top, right, bottom = shot.box
                self.assertTrue(0 <= left <= box[0] and 0 <= top <= box[1] and box[2] <= right <= 832 and box[3] <= bottom <= 1216)
                self.assertLessEqual(shot.size[0] * shot.size[1], agent_inpaint.PIXELS)
                self.assertEqual((shot.size[0] % 64, shot.size[1] % 64), (0, 0))
                if shot.focus:
                    self.assertAlmostEqual((right - left) / (bottom - top) / (shot.size[0] / shot.size[1]), 1, delta=.06)
        self.assertTrue(self.frame((400, 600, 480, 680)).focus)
        self.assertFalse(self.frame((0, 0, 832, 1216)).focus, "nothing gets larger")

    def test_a_large_picture(self):
        size = 2048, 3072
        whole = self.frame((0, 0, 400, 400), size=size, focus=False)
        self.assertLessEqual(whole.size[0] * whole.size[1], agent_inpaint.PIXELS)
        self.assertTrue(self.frame((0, 0, 400, 400), size=size).focus)

    def test_the_mask_of_the_part(self):
        mask = agent_inpaint.mask_of(paint(self.SIZE, (400, 600, 480, 680)), self.SIZE)
        shot = agent_inpaint.frame(self.SIZE, mask, True)
        small = Image.open(io.BytesIO(agent_inpaint.small_mask(mask, self.SIZE, shot)))
        self.assertEqual((small.width * 8, small.height * 8), shot.size)
        share = sum(1 for value in small.getdata() if value) / (small.width * small.height)
        area = 80 * 80 / ((shot.box[2] - shot.box[0]) * (shot.box[3] - shot.box[1]))
        self.assertAlmostEqual(share, area, delta=area * .3)

    def test_what_is_refused(self):
        for given in ("", "2" * (104 * 152), "0" * (104 * 152), None, "1"):
            with self.assertRaises(agent_album.AlbumError):
                agent_inpaint.mask_of(given, self.SIZE)
        mask = agent_inpaint.mask_of(paint(self.SIZE, (400, 600, 408, 608)), self.SIZE)
        with self.assertRaises(agent_album.AlbumError):
            agent_inpaint.small_mask(mask, self.SIZE, agent_inpaint.frame(self.SIZE, mask, False))

    def test_who_is_in_the_part(self):
        rows = [{"prompt": "a", "uc": "", "position": {"x": .1, "y": .5}}, {"prompt": "b", "uc": "", "position": {"x": .9, "y": .5}}]
        shot = agent_inpaint.Frame((0, 400, 300, 800), (832, 1216), True)
        kept = agent_inpaint._people(rows, self.SIZE, shot, "free")
        self.assertEqual([row["prompt"] for row in kept], ["a"])
        self.assertAlmostEqual(kept[0]["position"]["x"], 83.2 / 300, places=2)
        self.assertEqual(agent_inpaint._people(rows, self.SIZE, shot, "none"), [])
        whole = agent_inpaint.Frame((0, 0, *self.SIZE), self.SIZE, False)
        self.assertEqual(agent_inpaint._people(rows, self.SIZE, whole, "free"), rows)

    def test_only_the_painted_part_changes(self):
        import random
        noise = random.Random(1)
        old = Image.frombytes("RGB", self.SIZE, noise.randbytes(832 * 1216 * 3))
        for focus in (True, False):
            mask = agent_inpaint.mask_of(paint(self.SIZE, (400, 600, 480, 680)), self.SIZE)
            shot = agent_inpaint.frame(self.SIZE, mask, focus)
            new = io.BytesIO(album.nai("x", size=shot.size))
            out = Image.open(io.BytesIO(agent_inpaint.put_back(new.getvalue(), old, mask, shot)))
            self.assertEqual(out.size, self.SIZE)
            self.assertIn("Comment", out.info)
            self.assertEqual(out.getpixel((440, 640)), (0, 128, 128))
            before, after = old.copy(), out.convert("RGB")
            for picture in (before, after):
                picture.paste("black", (376, 576, 504, 704))
            self.assertEqual(before.tobytes(), after.tobytes(), "everything else is the same to the pixel")

    def test_words_are_not_written_twice(self):
        # Seen with NovelAI V5 (2026-12-27): the mug that was painted over got the words of the bubble.
        said = {"girl, happy, speech bubble, korean, handwritten text: 하핫": "girl, happy", "girl, smile, speech bubble, \"Hi, you\"": "girl, smile",
                "object, paper note, text: Sorry": "object, paper note", "girl, speech bubble, smile": "girl, speech bubble, smile", "girl, texture": "girl, texture"}
        self.assertEqual({prompt: agent_inpaint.silent(prompt) for prompt in said}, said)
        rows = [{"prompt": prompt, "uc": ""} for prompt in (list(said)[0], "object, speech bubble, korean, handwritten text: 하핫")]
        people = agent_inpaint._people(rows, (832, 1216), agent_inpaint.Frame((0, 0, 832, 1216), (832, 1216), False), "free")
        self.assertEqual([row["prompt"] for row in people], ["girl, happy"])
        self.assertEqual(rows[0]["prompt"], list(said)[0], "the record keeps what the picture was made from")
        self.assertEqual(agent_inpaint.joined("speech bubble, text: 안녕", "1girl, cafe"), "1girl, cafe, speech bubble, text: 안녕")

    def test_the_change_comes_first(self):
        self.assertEqual(agent_inpaint.joined("a mug, ", "1girl, text: hi"), "a mug, 1girl, text: hi")
        self.assertEqual(agent_inpaint.joined("", "1girl"), "1girl")


class Server(unittest.TestCase):
    """The same server as in the album's tests, with one picture of the right size and one of this conversation."""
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

    def press(self, given, *, refuse=0):
        seen = []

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
            body, files = got.get("json"), {}
            if body is None:
                files = dict(got.get("files") or {})
                part = files["request"][1]
                body = json.loads(part.read() if hasattr(part, "read") else part)
            seen.append((url, body, files))
            if refuse:
                return Answer(status_code=refuse, content=b"{}", headers={"Content-Type": "application/json"}, text="{}", ok=False)
            size = body["parameters"]["width"], body["parameters"]["height"]
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w") as pack:
                pack.writestr("image_0.png", album.nai(body["input"], size=size, seed=body["parameters"]["seed"], request_type="NativeInfillingRequest"))
            return Answer(status_code=200, content=archive.getvalue(), headers={"Content-Type": "application/zip"}, text="", ok=True)
        with patch("requests.Session.post", post):
            status, body = self.page("fix", given)
            self.assertEqual(status, 202, body)
            self.assertEqual(self.page("fix", given)[0], 409)
            for _ in range(600):
                state = self.page("state")[1]
                if state["making"]["state"] != "working":
                    break
                time.sleep(0.05)
        return state, seen

    def wanted(self, **more):
        state = self.page("state")[1]
        return {"asked": state["asked"], "id": state["fix"]["open"], "mask": paint((832, 1216), (400, 600, 480, 680)), "change": "holding a mug",
                "prompt": None, "strength": .7, "focus": True, "count": 1, **more}

    def test_from_the_words_to_the_picture(self):
        found = self.ask("미쿠 우산 그림 손 고쳐줘", "--change", "holding a mug")
        self.assertIn("not_made_yet", found)
        self.assertIn("hidden_from_you", found)
        state = self.page("state")[1]
        self.assertEqual((state["fix"]["kind"], state["fix"]["change"]), ("part", "holding a mug"))
        row = next(row for row in self.shown()["rows"] if Path(self.server.albums["default"].picture(row["id"]).path) == self.file)
        given = self.wanted(id=row["id"])
        cost = self.page("fix-price", given)
        self.assertEqual((cost[0], cost[1]["anlas"], cost[1]["focus"]), (200, 0, True), cost)
        state, seen = self.press({**given, "count": 2})
        self.assertEqual(state["making"], {"state": "done", "count": 2}, state["making"])
        url, sent, files = seen[0]
        params = sent["parameters"]
        self.assertEqual((sent["action"], sent["model"]), ("infill", "nai-diffusion-4-5-full-inpainting"))
        self.assertTrue(sent["input"].startswith(f"holding a mug, 1girl, hatsune miku, umbrella, {SECRET}"))
        self.assertEqual([params["width"], params["height"]], cost[1]["size"])
        self.assertNotEqual(params["seed"], 7)
        self.assertEqual([item["char_caption"] for item in params["v4_prompt"]["caption"]["char_captions"]], [f"girl, {SECRET}"])
        for made in state["made"]:
            self.assertEqual(made["base"], row["id"])
            with Image.open(self.server.albums["default"].picture(made["id"]).path) as opened:
                self.assertEqual(opened.size, (832, 1216))
        self.assertEqual(self.file.read_bytes(), self.file_bytes)
        again = self.ask("미쿠 우산 그림 손 고쳐줘", "--change", "holding a mug")
        self.assertEqual(again["changed"], {"pictures": 2, "state": "done"})
        self.cli("session", "show")
        self.hidden(self.text)

        # A changed picture is changed once more: from its first prompt, with everybody in it.
        state = self.page("state")[1]
        detail = self.page(f"detail/{state['asked']}/n0")[1]
        self.assertFalse(detail["again"]["ok"])
        self.assertEqual((detail["fix"]["ok"], detail["fix"]["prompt"]), (True, f"1girl, hatsune miku, umbrella, {SECRET}"))
        state, seen = self.press(self.wanted(id="n0", change="red ribbon"))
        self.assertTrue(seen[0][1]["input"].startswith("red ribbon, 1girl"), seen[0][1]["input"][:60])
        self.assertEqual(len(seen[0][1]["parameters"]["v4_prompt"]["caption"]["char_captions"]), 1)

    def test_a_picture_of_this_conversation(self):
        file = album.place(self.root / "elsewhere", "own.png", self.file_bytes, datetime.now())   # where the user wanted it
        name = self.server.session("default").add("images", {"group": "a" * 12, "title": "x", "file": str(file), "mode": "NAI"})
        found = self.ask("손 고쳐줘", "--picture", name, "--change", "holding a mug")
        self.assertNotIn("hidden_from_you", found)
        state = self.page("state")[1]
        self.assertTrue(state["fix"]["open"])
        self.press(self.wanted())
        found = self.ask("손 고쳐줘", "--picture", name, "--change", "holding a mug")
        self.assertEqual(found["changed"]["state"], "done")
        kept = self.server.session("default").get("images", found["changed"]["images"][0])
        self.assertTrue(Path(kept["file"]).is_file())
        self.assertNotEqual(Path(kept["file"]), file)

    def test_a_file_from_the_chat(self):
        file = album.place(self.root / "desk", "given.png", self.file_bytes, datetime.now())
        self.ask("이 그림에서 눈만 고쳐줘", "--picture", file, "--change", "blue eyes")
        state = self.page("state")[1]
        self.assertTrue(state["fix"]["open"])
        detail = self.page(f"detail/{state['asked']}/{state['fix']['open']}")[1]
        self.assertTrue(detail["fix"]["ok"])
        Image.new("RGB", (64, 64)).save(self.root / "desk" / "photo.png")
        self.assertEqual(self.ask("눈 고쳐줘", "--picture", self.root / "desk" / "photo.png", "--change", "x", code=2)["code"], "not_available")

    def test_the_open_one(self):
        self.ask("미쿠 우산")
        state = self.page("state")[1]
        rows = self.shown()["rows"]
        self.page(f"detail/{state['asked']}/{rows[-1]['id']}")
        self.ask("손 고쳐줘", "--change", "hand")
        self.assertEqual(self.page("state")[1]["fix"]["open"], rows[-1]["id"])
        self.ask("1번 그림 손 고쳐줘", "--change", "hand")
        self.assertEqual(self.page("state")[1]["fix"]["open"], rows[0]["id"])
        self.assertEqual(self.ask("9번 그림 손 고쳐줘", "--change", "hand", code=2)["code"], "number_not_found")

    def test_what_is_refused(self):
        self.assertEqual(self.ask("손 고쳐줘", "--change", "x", "--picture", "C:/no such.png", code=2)["code"], "invalid_arguments")
        self.assertEqual(self.ask("ANIMA로 만든 그림 손 고쳐줘", "--change", "x", code=2)["code"], "not_available")
        self.ask("미쿠 우산 그림 손 고쳐줘", "--change", "x")
        rows = self.shown()["rows"]
        given = self.wanted(id=rows[0]["id"])
        for wrong in ({"mask": "0" * len(given["mask"])}, {"mask": "x"}, {"strength": 2}, {"count": 9}, {"count": True}, {"change": 3}, {"id": "n77"}):
            with self.subTest(wrong):
                status, body = self.page("fix", {**given, **wrong})
                self.assertEqual(status, 422)
                self.assertTrue(body["why"])
        self.assertEqual(self.page("fix", {**given, "asked": 1})[0], 409)
        self.assertEqual(self.cli("generate", "--like", self.file, "--fix")[1]["error"]["code"], "invalid_arguments")

    def test_novelai_refuses(self):
        self.ask("미쿠 우산 그림 손 고쳐줘", "--change", "x")
        rows = self.shown()["rows"]
        row = next(row for row in rows if Path(self.server.albums["default"].picture(row["id"]).path) == self.file)
        state, _ = self.press(self.wanted(id=row["id"]), refuse=401)
        self.assertEqual(state["making"]["state"], "failed")
        self.assertIn("토큰", state["making"]["error"])


class Tool(unittest.TestCase):
    def test_arguments(self):
        self.assertEqual(agent_mcp.command("image", {"words": "손 고쳐줘", "change": "hand", "picture": "g1", "cells": "B3"}, Path(".")),   # `cells` is gone
                         ["image", "--change=hand", "--picture=g1", "--", "손 고쳐줘"])
        self.assertNotIn("cells", agent_mcp.TOOLS["image"][1])
        self.assertEqual(agent_mcp.command("look", {"characters": ["rumia @ left"], "rows": "1 2"}, Path(".")),
                         ["look", "--character=rumia @ left", "--rows=1 2", "--", ""])

    def test_the_picture_goes_along(self):
        file = Path(__file__).with_name("look-test.jpg")
        self.addCleanup(file.unlink)
        file.write_bytes(agent_look.small(album.nai("x")))
        part = agent_mcp.seen("look", {"picture": {"file": str(file)}})[0]
        self.assertEqual((part["type"], part["mimeType"], base64.b64decode(part["data"])), ("image", "image/jpeg", file.read_bytes()))
        self.assertEqual(agent_mcp.seen("image", {"picture": {"file": str(file)}}), [])


if __name__ == "__main__":
    unittest.main()
