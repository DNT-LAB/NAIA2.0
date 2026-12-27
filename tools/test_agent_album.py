"""`image`: the user's past pictures. All pictures here are made up; NovelAI is a stand-in."""
from __future__ import annotations

from datetime import datetime, timedelta
import http.client
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from core import agent_album, agent_album_page, agent_cli, agent_link, agent_mcp, agent_server
from core.output_index.scanner import index_folder, list_tree
from core.output_index.store import IndexStore

NOW = datetime(2026, 12, 26, 15, 0)   # a Saturday
SECRET = "zqxsecret"                    # in every prompt: must never reach the agent


def nai(prompt, *, seed=7, people=(), size=(64, 96), **more):
    """The bytes of a picture as NovelAI writes it."""
    comment = {"prompt": prompt, "steps": 28, "height": 1216, "width": 832, "scale": 5.5, "uncond_scale": 0.0, "cfg_rescale": 0.2, "seed": seed, "n_samples": 1,
               "noise_schedule": "karras", "sampler": "k_euler_ancestral", "sm": False, "sm_dyn": False, "uc": "lowres, " + SECRET, "request_type": "PromptGenerateRequest",
               "v4_prompt": {"caption": {"base_caption": prompt, "char_captions": [{"char_caption": text, "centers": [{"x": 0.3, "y": 0.5}]} for text in people]},
                             "use_coords": False, "use_order": True},
               "v4_negative_prompt": {"caption": {"base_caption": "lowres", "char_captions": [{"char_caption": "hat", "centers": [{"x": 0.3, "y": 0.5}]} for _ in people]}},
               **more}
    info = PngInfo()
    for key, value in (("Title", "NovelAI generated image"), ("Description", prompt), ("Software", "NovelAI"),
                       ("Source", "NovelAI Diffusion V4.5 4BDE2A90"), ("Comment", json.dumps(comment))):
        info.add_text(key, value)
    out = io.BytesIO()
    Image.new("RGB", size, "teal").save(out, "PNG", pnginfo=info)
    return out.getvalue()


def comfy(prompt):
    graph = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "anima-base-v1.0.safetensors"}},
             "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["9", 0]}}, "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["9", 0]}},
             "4": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "seed": 5, "steps": 20, "cfg": 4.0,
                                                        "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}}}
    info = PngInfo()
    info.add_text("prompt", json.dumps(graph))
    out = io.BytesIO()
    Image.new("RGB", (64, 64), "olive").save(out, "PNG", pnginfo=info)
    return out.getvalue()


def place(folder, name, raw, when):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(raw)
    os.utime(folder / name, (when.timestamp(),) * 2)
    return folder / name


def index(data, folder):
    from core.output_index.bits import IndexBits
    file = data / "cache" / "output_index" / "index.sqlite3"
    file.parent.mkdir(parents=True, exist_ok=True)
    store = IndexStore(file)
    try:
        root = store.add_root(folder, "output")
        bits = IndexBits()
        for rel, entries in list_tree(folder)[0].items():
            index_folder(store, bits, root, rel, entries, time.time())
    finally:
        store.close()


class Meaning:
    """Stands in for the dictionaries."""
    KNOWN = {"미쿠": {"hatsune miku"}, "하츠네 미쿠": {"hatsune miku"}, "비": {"rain"}, "우산": {"umbrella", "red umbrella"}, "miku": {"hatsune miku"},
             "rain": {"rain"}, "안경": set()}

    def tags(self, words):
        for end in range(len(words), 0, -1):
            text = " ".join(words[:end])
            for one in (text, text[:-1]):
                if one in self.KNOWN:
                    return end, one, set(self.KNOWN[one])
        return 0, "", set()


class Reading(unittest.TestCase):
    def read(self, text):
        return agent_album.read(text, Meaning(), now=NOW)

    def said(self, text):
        return [(row["kind"], row["said"]) for row in self.read(text)["conditions"]]

    def span(self, text):
        rows = [row for row in self.read(text)["conditions"] if row["kind"] == "time"]
        self.assertEqual(len(rows), 1, text)
        return tuple(datetime.fromtimestamp(rows[0][key]) for key in ("from", "to"))

    def test_times(self):
        day = datetime(2026, 12, 26)
        for text, start, end in (
                ("오늘 만든 그림", day, day + timedelta(1)), ("어제 그림", day - timedelta(1), day), ("yesterday's pictures", day - timedelta(1), day),
                ("그저께 만든 거", day - timedelta(2), day - timedelta(1)), ("어제 저녁에 만든 그림", day - timedelta(hours=7), day - timedelta(hours=1)),
                ("어젯밤 그림", day - timedelta(hours=6), day + timedelta(hours=6)), ("이번 주 그림", datetime(2026, 12, 21), day + timedelta(1)),
                ("지난주에 만든 그림", datetime(2026, 12, 14), datetime(2026, 12, 21)), ("지난 달 그림", datetime(2026, 11, 1), datetime(2026, 12, 1)),
                ("3일 전에 만든 그림", day - timedelta(3), day - timedelta(2)), ("최근 3일 그림", day - timedelta(2), day + timedelta(1)),
                ("last 3 days", day - timedelta(2), day + timedelta(1)), ("12월 24일 그림", datetime(2026, 12, 24), datetime(2026, 12, 25)),
                ("12월 30일 그림", datetime(2025, 12, 30), datetime(2025, 12, 31)), ("2025년 3월 2일", datetime(2025, 3, 2), datetime(2025, 3, 3)),
                ("11월에 만든 그림", datetime(2026, 11, 1), datetime(2026, 12, 1))):
            with self.subTest(text):
                self.assertEqual(self.span(text), (start, end))
                self.assertEqual(self.read(text)["unknown"], [])

    def test_a_day_that_does_not_exist_is_not_used(self):
        found = self.read("13월 45일 그림")
        self.assertEqual((found["conditions"], found["unknown"]), ([], ["13월 45일"]))

    def test_words(self):
        self.assertEqual(self.said("어제 만든 하츠네 미쿠 그림 찾아줘"), [("time", "어제"), ("tags", "하츠네 미쿠")])
        self.assertEqual(self.said("노벨AI로 만든 미쿠"), [("engine", "노벨AI"), ("tags", "미쿠")])
        self.assertEqual(self.read("miku in the rain")["conditions"][0]["tags"], ["hatsune miku"])
        found = self.read("우산 없는 미쿠 그림")["conditions"]
        self.assertEqual([(row["said"], row.get("not", False)) for row in found], [("우산", True), ("미쿠", False)])
        self.assertTrue(self.read("miku without rain")["conditions"][1]["not"])
        for text in ("지난주에 만든 미쿠 그림 어디 있어? 어떤 그림이었는지도 설명해줘", "어제 만든 미쿠 그림 몇 장이야? 확인해주세요"):
            found = self.read(text)
            self.assertEqual(([row["kind"] for row in found["conditions"]], found["unknown"]), (["time", "tags"], []), text)
        self.assertEqual(self.read("뿡뿡이 그림 보여줘")["unknown"], ["뿡뿡이"])

    def test_again(self):
        for text, count, same in (("방금 그거 다시 만들어줘", 1, False), ("어제 미쿠 그림 다시 3장 만들어줘", 3, False), ("한 장 더", 1, False), ("마지막 그림 똑같이 다시", 1, True),
                                  ("make the last one again", 1, False), ("다시 99장 만들어줘", agent_album.MOST, False)):
            with self.subTest(text):
                found = self.read(text)
                self.assertEqual((found["again"], found["count"], found["same"]), (True, count, same))
                self.assertEqual(found["unknown"], [])
        last = self.read("마지막으로 만든 그림 다시 두 장 만들어줘")
        self.assertEqual((last["conditions"][0]["count"], last["count"]), (1, 2))
        self.assertEqual(self.read("3번 다시 만들어줘")["number"], 3)
        self.assertFalse(self.read("어제 만든 미쿠 그림 찾아줘")["again"])
        self.assertFalse(self.read("어제 만들었던 그림")["again"])
        self.assertFalse(self.read("어제 그림 다시 보여줘")["again"])

    def test_newest(self):
        for text, count in (("마지막 3장 보여줘", 3), ("방금 만든 그림", 1), ("최근 다섯 장", 5), ("last 4 images", 4), ("the last image", 1)):
            with self.subTest(text):
                found = self.read(text)
                self.assertEqual([(row["kind"], row["count"]) for row in found["conditions"]], [("newest", count)], found)
                self.assertEqual(found["unknown"], [])

    def test_what_it_does_not_do(self):
        for text in ("어제 그림 지워줘", "3번 삭제해줘", "이거 키우고 원본은 지워줘", "오른쪽으로 그림을 더 넓혀줘", "배경을 좀 더 확장해줘", "아웃페인팅 해줘", "extend the picture", "delete the last image"):
            with self.subTest(text), self.assertRaises(agent_album.AlbumError) as caught:
                self.read(text)
            self.assertEqual(caught.exception.code, "not_available")


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="naia-cli-album-", ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name).resolve()
        cls.data, cls.out = cls.root / "data", cls.root / "my output"
        (cls.data / "save").mkdir(parents=True)
        today = datetime.now()
        noon = today.replace(hour=0, minute=30, second=0, microsecond=0)
        place(cls.out / "a", "1.png", nai(f"1girl, hatsune miku, umbrella, rain, {SECRET}", people=[f"girl, twintails, {SECRET}"]), noon - timedelta(1))
        place(cls.out / "a", "2.png", nai(f"1girl, hatsune miku, library, {SECRET}"), noon - timedelta(1, 60))
        place(cls.out / "b", "3.png", nai(rf"1girl, shiroko \(blue archive\), red umbrella, {SECRET}", seed=9), noon - timedelta(5))
        place(cls.out / "b", "4.png", comfy(f"1girl, hatsune miku, {SECRET}"), noon - timedelta(6))
        place(cls.out / "b", "5.png", nai(f"1girl, rain, {SECRET}", request_type="NativeInfillingRequest"), noon - timedelta(7))
        index(cls.data, cls.out)
        place(cls.data / "cli_images", "own.png", nai(f"1girl, bow, {SECRET}", director_reference_strength_values=[0.5]), noon - timedelta(8))
        for change in (patch.dict(os.environ, {"NAIA_USER_DATA_DIR": str(cls.data), "NAIA_DISABLE_LEGACY_SAVE_FALLBACK": "1", "NAIA_ELECTRON": "0",
                                               "NAIA_CLI_NO_BROWSER": "1", "NAIA_HEADLESS_GENERATION_EXECUTE": "1"}),
                       patch("core.agent_profile.data_folders", side_effect=lambda source, *rest, **more: [(Path(source.data_dir), "profile")])):
            change.start()
            cls.addClassCleanup(change.stop)
        from core import agent_profile
        from core.secure_token_manager import SecureTokenManager
        (cls.data / "config").mkdir()
        SecureTokenManager(cls.data / "config" / "secure_tokens.json").save_token("nai_token", "pst-cli-secret-never-output-123456")
        cls.source = agent_profile.resolve(SimpleNamespace(user_data=str(cls.data)))[0]
        folder = cls.source.cache_dir / agent_server.FOLDER
        folder.mkdir(parents=True)
        cls.server = agent_server.Server(folder, ROOT, cls.source)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.end)
        for _ in range(200):
            if agent_link.Link.read(folder):
                break
            time.sleep(0.02)

    @classmethod
    def end(cls):
        cls.server.stop()
        cls.thread.join(20)
        cls.server.http.server_close()
        agent_cli.RESIDENT = agent_cli.JOB = None

    def setUp(self):
        self.server.albums.clear()
        self.before = set((self.data / "cli_images").glob("*.png"))
        self.addCleanup(lambda: [path.unlink() for path in set((self.data / "cli_images").glob("*.png")) - self.before])
        spawn = patch.object(agent_link, "_spawn", side_effect=AssertionError("must use the running server"))
        spawn.start()
        self.addCleanup(spawn.stop)

    def cli(self, *args):
        output = io.StringIO()
        with patch.object(agent_link, "print", lambda text: output.write(text), create=True):
            code = agent_link.main(["--user-data", str(self.data), *map(str, args)])
        self.text = output.getvalue()
        return code, json.loads(self.text)

    def find(self, words, code=0):
        got, body = self.cli("image", words)
        self.assertEqual(got, code, body)
        self.hidden(self.text.replace(words, ""))
        return body["result"] if code == 0 else body["error"]

    def hidden(self, text):
        """Nothing of the pictures: no prompt, tag, or place."""
        for word in (SECRET, "twintails", "library", "umbrella", "red umbrella", "my output", "hatsune", "Comment"):
            self.assertNotIn(word, text)
        self.assertNotRegex(text, r"(?<![\w-])1\.png")   # not a new image whose random name ends so

    def page(self, path, body=None, key=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=20)
        try:
            headers = {"X-NAIA-Page": "default:" + self.server.page_key("album", "default") if key is None else key}
            connection.request("GET" if body is None else "POST", "/album-page/" + path, None if body is None else json.dumps(body), headers)
            answer = connection.getresponse()
            raw = answer.read()
            return answer.status, json.loads(raw) if (answer.getheader("Content-Type") or "").startswith("application/json") else raw
        finally:
            connection.close()

    def shown(self, mask=None):
        state = self.page("state")[1]
        return self.page(f"list/{state['asked']}/{mask or '1' * len(state['words']) or '-'}/0")[1]

    def test_only_the_number_is_told(self):
        found = self.find("어제 만든 미쿠 그림")
        self.assertEqual((found["found"], found["searched_for"]), (2, ["어제", "미쿠"]))
        self.assertIn("/album#default:", found["page"]["address"])
        self.assertFalse(found["page"]["opened"])
        self.assertEqual(len(self.shown()["rows"]), 2)

    def test_words_find_what_the_prompts_say(self):
        for words, count in (("미쿠", 3), ("miku", 3), ("hatsune miku", 3), ("시로코", 1), ("블루 아카이브", 1), ("우산", 2), ("노벨AI 미쿠", 2), ("ANIMA로 만든 그림", 1),
                             ("미쿠 우산", 1), ("우산 없는 미쿠", 2), ("마지막 2장", 2)):
            with self.subTest(words):
                self.assertEqual(self.find(words)["found"], count)

    def test_nothing_fits_and_the_old_page_stays(self):
        self.find("미쿠")
        old = self.server.albums["default"]
        found = self.find("미쿠, 2020년 1월 1일")
        self.assertEqual((found["found"], found["each_word_alone"]), (0, {"2020년 1월 1일": 0, "미쿠": 3}))
        self.assertNotIn("page", found)
        self.assertIs(self.server.albums["default"], old)
        self.assertEqual(self.find("뿡뿡이빵빵이", 2)["code"], "not_understood")
        self.assertEqual(self.find("3번 다시 만들어줘")["found"], 3)
        self.assertEqual(self.page("state")[1]["select"], str(self.server.albums["default"].rows("1")[2]))
        self.assertEqual(self.find("9번 다시", 2)["code"], "number_not_found")

    def test_a_number_needs_a_list(self):
        self.assertEqual(self.find("3번 다시 만들어줘", 2)["code"], "no_list")

    def test_a_number_means_the_list_as_the_user_left_it(self):
        self.find("어제 만든 미쿠")
        rows = self.shown("01")["rows"]   # the user took away "yesterday"
        self.assertEqual(len(rows), 3)
        self.find("3번 다시")
        self.assertEqual(self.page("state")[1]["select"], rows[2]["id"])

    def test_the_page_has_the_picture_and_its_own_key(self):
        self.find("미쿠")
        state = self.page("state")[1]
        rows = self.shown()["rows"]
        self.assertEqual([row["number"] for row in rows], [1, 2, 3])
        detail = self.page(f"detail/{state['asked']}/{rows[0]['id']}")[1]
        self.assertIn(SECRET, detail["prompt"])
        self.assertIn("twintails", detail["people"][0])
        self.assertEqual((detail["again"]["ok"], detail["again"]["anlas"]), (True, 0))
        self.assertGreater(detail["again"]["if_paid"], 0)
        self.assertEqual(self.page(f"thumb/{state['asked']}/{rows[0]['id']}")[0], 200)
        self.assertEqual(self.page(f"picture/{state['asked']}/{rows[0]['id']}")[1], (self.out / "a" / "1.png").read_bytes())
        for key in ("", "default:" + self.server.view_key("default"), "other:" + self.server.page_key("album", "default")):
            self.assertEqual(self.page("state", key=key)[0], 403)
        for path in (f"picture/{state['asked']}/99999", f"picture/1/{rows[0]['id']}", f"picture/{state['asked']}/..", f"list/{state['asked']}/111/0"):
            self.assertEqual(self.page(path)[0], 404, path)

    def test_what_cannot_be_made_again_says_why(self):
        self.find("그림 전부 최근 9장")
        state = self.page("state")[1]
        why = {}
        for row in self.shown()["rows"]:
            again = self.page(f"detail/{state['asked']}/{row['id']}")[1]["again"]
            why[Path(self.server.albums["default"].picture(row["id"]).path).name] = again
            if not again["ok"]:
                self.assertEqual(self.page("make", {"asked": state["asked"], "id": row["id"], "same": False, "count": 1})[0], 400)
        self.assertIn("ANIMA", why["4.png"]["why"])
        self.assertIn("다른 그림을 고쳐서", why["5.png"]["why"])
        self.assertIn("레퍼런스", why["own.png"]["why"])
        self.assertTrue(why["own.png"]["ok"])

    def test_a_changed_file_is_not_served(self):
        path = place(self.data / "cli_images", "later.png", nai("1girl, tent"), datetime.now())
        self.find("tent")
        state, row = self.page("state")[1], self.shown()["rows"][0]
        self.assertEqual(self.page(f"picture/{state['asked']}/{row['id']}")[0], 200)
        path.write_bytes(nai("1girl, tent, other things"))
        for what in ("picture", "thumb", "detail"):
            self.assertEqual(self.page(f"{what}/{state['asked']}/{row['id']}")[0], 404)
        self.assertEqual(self.page("make", {"asked": state["asked"], "id": row["id"], "same": False, "count": 1})[0], 400)

    def test_blur_is_kept(self):
        self.find("미쿠")
        self.assertFalse(self.page("state")[1]["blur"])
        self.assertEqual(self.page("blur", {"on": True})[0], 200)
        self.find("우산")
        self.assertTrue(self.page("state")[1]["blur"])
        self.page("blur", {"on": False})

    # -- the button --

    def press(self, *, same=False, count=1, refuse=0, row=0):
        """Presses it; (state of the page afterwards, what NovelAI got)."""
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

        def post(session, url, **given):
            body = given.get("json")
            if body is None:
                parts = given.get("files") or {}
                part = dict(parts)["request"][1]
                body = json.loads(part.read() if hasattr(part, "read") else part)
            seen.append(body)
            if refuse:
                return Answer(status_code=refuse, content=b"{}", headers={"Content-Type": "application/json"}, text="{}", ok=False)
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w") as pack:
                pack.writestr("image_0.png", nai(f"made again {len(seen)}, {SECRET}", seed=100 + len(seen)))
            return Answer(status_code=200, content=archive.getvalue(), headers={"Content-Type": "application/zip"}, text="", ok=True)
        state = self.page("state")[1]
        wanted = {"asked": state["asked"], "id": self.shown()["rows"][row]["id"], "same": same, "count": count}
        with patch("requests.Session.post", post):
            self.assertEqual(self.page("make", wanted)[0], 202)
            self.assertEqual(self.page("make", wanted)[0], 409, "two presses are one")
            for _ in range(600):
                state = self.page("state")[1]
                if state["making"]["state"] != "working":
                    break
                time.sleep(0.05)
        return state, seen

    def test_same_picture_is_asked_for_again(self):
        self.find("미쿠 우산")
        state, seen = self.press(same=True)
        self.assertEqual((state["making"], len(state["made"])), ({"state": "done", "count": 1}, 1))
        sent, given = seen[0], seen[0]["parameters"]
        self.assertEqual(sent["model"], "nai-diffusion-4-5-full")
        self.assertEqual({key: given[key] for key in ("width", "height", "steps", "scale", "cfg_rescale", "seed", "sampler", "noise_schedule")},
                         {"width": 832, "height": 1216, "steps": 28, "scale": 5.5, "cfg_rescale": 0.2, "seed": 7, "sampler": "k_euler_ancestral", "noise_schedule": "karras"})
        self.assertEqual(sent["input"], f"1girl, hatsune miku, umbrella, rain, {SECRET}")
        self.assertEqual(given["negative_prompt"], "lowres, " + SECRET)
        self.assertEqual([row["char_caption"] for row in given["v4_prompt"]["caption"]["char_captions"]], [f"girl, twintails, {SECRET}"])
        self.assertEqual([row["char_caption"] for row in given["v4_negative_prompt"]["caption"]["char_captions"]], ["hat"])

    def test_others_with_new_seeds_stay_out_of_the_agents_sight(self):
        self.find("미쿠 우산")
        state, seen = self.press(count=3)
        seeds = {body["parameters"]["seed"] for body in seen}
        self.assertEqual((len(seen), len(seeds), 7 in seeds), (3, 3, False))
        self.assertEqual([row["id"] for row in state["made"]], ["n2", "n1", "n0"])
        detail = self.page(f"detail/{state['asked']}/n0")[1]
        self.assertIn(detail["seed"], seeds)
        self.assertTrue(detail["again"]["ok"])
        found = self.find("미쿠 우산")   # asked again: what became of it
        self.assertEqual(found["made_again"], {"pictures": 3, "state": "done"})
        self.cli("jobs")
        self.hidden(self.text)
        for job in list(self.server.jobs):
            self.cli("jobs", job)
            self.hidden(self.text)
        self.cli("session", "show")
        self.hidden(self.text)
        self.assertEqual(self.cli("page")[1].get("ok"), self.cli("page")[1].get("ok"))
        kept = self.source.cache_dir / "agent_session"
        for file in kept.rglob("*.json") if kept.is_dir() else ():
            self.assertNotIn(SECRET, file.read_text(encoding="utf-8"))

    def test_a_refusal_is_explained_on_the_page(self):
        self.find("미쿠 우산")
        state, _ = self.press(refuse=401)
        self.assertEqual(state["making"]["state"], "failed")
        self.assertIn("토큰", state["making"]["error"])
        self.assertEqual(self.find("미쿠 우산")["made_again"]["state"], "failed")

    def test_the_agent_cannot_press_it(self):
        found = self.find("미쿠 우산 다시 만들어줘")
        self.assertIn("not_made_yet", found)
        self.assertNotIn("generate", [job.command for job in self.server.jobs.values()])
        self.assertEqual(self.server.albums["default"].making, {"state": "none"})


class Around(unittest.TestCase):
    def test_tool(self):
        self.assertEqual(agent_mcp.command("image", {"words": "--어제 그림"}, Path(".")), ["image", "--", "--어제 그림"])
        args = agent_cli.parser().parse_args(["image", "어제 그림"])
        self.assertEqual((args.command, args.words, args.no_open), ("image", "어제 그림", False))

    def test_without_the_server(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            payload, _ = agent_cli.respond(["--user-data", folder, "image", "어제 그림"])
        self.assertEqual(payload["error"]["code"], "server_unavailable")

    def test_like_takes_everything_from_the_picture(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            file = place(Path(folder), "x.png", nai("1girl"), datetime.now())
            for more in (("--steps", "5"), ("--negative", "x"), ("--character", "miku")):
                payload, _ = agent_cli.respond(["--user-data", folder, "generate", "--like", str(file), *more])
                self.assertEqual(payload["error"]["code"], "invalid_arguments")


if __name__ == "__main__":
    unittest.main()
