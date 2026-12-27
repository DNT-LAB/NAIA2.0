"""The remote (리모컨) of the Agent CLI: what is handed over, `generate --picked`, its searches, its page and its window.

No provider, no network; nothing is generated. The clipboard of the PC is never touched.
"""
from __future__ import annotations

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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import agent_character_page, agent_cli, agent_link, agent_mcp, agent_profile, agent_remote as remote, agent_sample_page, agent_server  # noqa: E402
from core.agent_remote_window import ON, PANEL, Desk, Only, Trouble, Window  # noqa: E402
from core.agent_session import Session  # noqa: E402

SCENE = {"tags": ["1girl", "solo", "rain", "blue hair", "dress", "holding umbrella"], "rating": "g"}
MIKU = {"name": "hatsune miku", "work": "vocaloid", "prompt": "girl, hatsune miku"}

_shared = tempfile.TemporaryDirectory(prefix="naia-cli-remote-index-")


def setUpModule():
    """One tag index for all tests here: making it takes half a minute."""
    index = patch("core.agent_tags.FOLDER", Path(_shared.name))
    index.start()
    unittest.addModuleCleanup(_shared.cleanup)
    unittest.addModuleCleanup(index.stop)


class Folder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="naia-cli-remote-")
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        env = patch.dict(os.environ, {"NAIA_USER_DATA_DIR": str(self.data), "NAIA_DISABLE_LEGACY_SAVE_FALLBACK": "1", "NAIA_CLI_NO_SERVER": "1",
                                      "NAIA_CLI_NO_BROWSER": "1", "NAIA_ELECTRON": "0", "NAIA_CLI_TEST_TOKEN": "not-a-real-token-123456"})
        env.start()
        self.addCleanup(env.stop)
        main = {"model": "NAID5F", "width": 832, "height": 1216, "steps": 23}
        module = {"pre_prompt": "artist:old one, newest", "post_prompt": "best quality"}
        self.write("presets/NAI/mine.json", {"api_mode": "NAI", "module_settings": module, "main_settings": main})
        self.write("presets/last_used_preset.json", {"NAI": "mine"})
        self.write("PromptEngineeringModule_NAI.json", {"NAI": module})
        self.write("app_settings.json", {"remote_web": {"version": 2, "api_mode": "NAI", "remote_param_planes": {"NAI": main},
                                                        "prompt_planes": {"NAI": {"prompt": "", "negative_prompt": "lowres"}}}})
        self.source = agent_profile.resolve(SimpleNamespace(user_data=str(self.data)))[0]

    def write(self, name, value):
        path = self.data / "save" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def call(self, *words):
        payload, _ = agent_cli.respond(["--credential-env", "NAIA_CLI_TEST_TOKEN", "--user-data", str(self.data), "--mode", "NAI", *words])
        return payload

    def give(self, kind, value, label="x"):
        return remote.hand_over(self.source, kind, value, label)


class HandedOver(Folder):
    def test_kinds_go_together_and_the_newest_of_a_kind_counts(self):
        self.give("outfit", ["blazer"], "a")
        self.give("scene", SCENE, "비, 우산")
        rows = self.give("outfit", ["kimono"], "b")
        self.assertEqual({kind: row["label"] for kind, row in rows.items()}, {"scene": "비, 우산", "outfit": "b"})
        self.assertEqual(remote.sentence(rows), "리모컨에서 고른 걸로 그려줘 (비, 우산 · b)")
        rows = self.give("found", {"kind": "event_map", "conditions": {"include": "*rain"}, "total": 9}, "rain")
        self.assertEqual(set(rows), {"outfit", "found"}, "one post is drawn, so a scene and a found scene do not go together")

    def test_an_image_is_another_wish(self):
        self.give("scene", SCENE)
        rows = self.give("image", {"file": "C:/a.png"}, "g1")
        self.assertEqual(set(rows), {"image"})
        self.assertFalse(remote.sentence(rows).endswith("그려줘"))
        self.assertEqual(set(self.give("tags", ["cat"])), {"tags"})

    def test_after_a_day_it_is_forgotten(self):
        self.give("tags", ["cat"])
        with patch.object(remote.time, "time", return_value=time.time() + remote.KEPT + 5):
            self.assertEqual(remote.kept(self.source), {})

    def test_what_is_no_choice_is_refused(self):
        for kind, value in (("nothing", ["a"]), ("tags", []), ("tags", "cat"), ("tags", [1]), ("characters", [{"name": "a"}]), ("scene", {"tags": ["a"], "rating": "x"}),
                            ("found", {"kind": "archive", "conditions": {}}), ("image", {})):
            with self.subTest(kind=kind, value=value), self.assertRaises(remote.RemoteError):
                self.give(kind, value)
        self.assertEqual(remote.kept(self.source), {})

    def test_a_damaged_file_is_nothing(self):
        self.give("tags", ["cat"])
        (self.data / "cache" / "agent_remote" / "picked.json").write_text('{"items": {"tags": 3}}', encoding="utf-8")
        self.assertEqual(remote.kept(self.source), {})


class Drawing(Folder):
    def picture(self, *words):
        body = self.call("generate", "--picked", "--dry-run", *words)
        self.assertTrue(body["ok"], body.get("error"))
        return body["result"], (body["result"].get("items") or [body["result"]])[0]

    def test_everything_handed_over_is_in_the_picture(self):
        self.give("scene", SCENE, "비")
        self.give("characters", [MIKU], "미쿠")
        self.give("outfit", ["blazer", "pleated skirt"], "blazer")
        self.give("artists", ["wlop"], "wlop")
        result, item = self.picture()
        prompt = item["prompt"]
        for tag in ("rain", "holding umbrella", "blazer", "pleated skirt", "artist:wlop"):
            self.assertIn(tag, prompt)
        self.assertNotIn("blue hair", prompt, "the looks of the person on the post are hers, not Miku's")
        self.assertNotIn("dress", prompt, "other clothes were chosen")
        self.assertNotIn("old one", prompt, "the chosen artist takes the place of the preset's")
        self.assertEqual([row["name"] for row in result["cast"]], ["hatsune miku"])
        self.assertEqual(result["picked"], {"scene": "비", "characters": "미쿠", "outfit": "blazer", "artists": "wlop"})

    def test_a_scene_alone_keeps_its_person_and_words_are_added(self):
        self.give("scene", SCENE)
        _, item = self.picture("--scene", "looking up")
        for tag in ("blue hair", "dress", "looking up"):
            self.assertIn(tag, item["prompt"])

    def test_a_character_named_in_the_chat_goes_first(self):
        self.give("scene", SCENE)
        self.give("characters", [MIKU])
        result, _ = self.picture("--character", "shiroko (blue archive)")
        self.assertEqual([row["name"] for row in result["cast"]], ["shiroko (blue archive)"])
        self.assertNotIn("characters", result["picked"])

    def test_the_shown_prompt_is_kept_until_another_choice(self):
        self.give("scene", SCENE)
        args = agent_cli.parse_args(["generate", "--picked", "--dry-run", "--output", str(self.data / "a.png")])
        agent_cli.validate(args)
        session = Session(self.source, "default")
        args.mode = "NAI"
        remote.use(self.source, session, args)
        first = agent_cli.draw_seed(session, args)[1]
        self.give("outfit", ["blazer"])
        remote.use(self.source, session, args)
        self.assertNotEqual(first, agent_cli.draw_seed(session, args)[1])

    def test_a_found_scene_becomes_a_result_of_this_conversation(self):
        self.give("found", {"kind": "event_map", "conditions": {"include": "*rain", "ratings": "g"}, "total": 90, "phrases": ["wet hair"]})
        session = Session(self.source, "another")
        args = SimpleNamespace(character=[], from_result="", include="")
        remote.use(self.source, session, args)
        self.assertEqual(Session(self.source, "another").get("results", args.from_result)["conditions"]["include"], "*rain")

    def test_nothing_handed_over(self):
        self.assertEqual(self.call("generate", "--picked", "--dry-run")["error"]["code"], "nothing_picked")
        self.give("image", {"file": "C:/a.png"}, "g1")
        self.assertEqual(self.call("generate", "--picked", "--dry-run")["error"]["code"], "nothing_picked")
        self.assertIn("image", self.call("picked")["result"]["picked"])

    def test_what_it_goes_with(self):
        self.assertEqual(self.call("generate", "--picked", "--prompt", "x", "--dry-run")["error"]["code"], "invalid_arguments")
        body = self.call("generate", "--dry-run")
        self.assertEqual(body["error"]["code"], "invalid_arguments")
        self.assertIn("--scene", body["error"]["message"])


class Material(Folder):
    def test_a_character(self):
        row = self.call("remote", "--kind=characters", "--", "draw", "blonde hair")["result"]
        self.assertEqual(row["kind"], "characters")
        self.assertIn("blonde hair", row["text"])
        self.assertTrue(self.give(row["kind"], row["value"], row["label"]))
        self.assertFalse((self.data / "cache" / "agent_pictures").exists(), "no picture is made for a window that shows text")

    def test_adult_sets_only_with_their_ratings(self):
        made = [{"id": str(at), "kind": "outfit", "seed": f"s{at}", "adult": bool(at), "tags": ["a"], "add": []} for at in range(2)]
        for ratings, allowed in (("g", {"s0"}), ("gq", {"s0", "s1"})):
            with patch.object(agent_cli, "preset_sets", return_value={"sets": made, "candidates": 2}):
                seen = {self.call("remote", "--kind=outfit", f"--ratings={ratings}", "draw")["result"]["label"] for _ in range(12)}
            self.assertLessEqual(seen, allowed)
        with patch.object(agent_cli, "preset_sets", return_value={"sets": made[1:], "candidates": 1}):
            self.assertEqual(self.call("remote", "--kind=outfit", "draw")["error"]["code"], "no_matches")

    def test_searches_can_be_handed_over(self):
        for kind, word in (("artists", "wlop"), ("tags", "umbrella"), ("sets", "blazer"), ("characters", "hatsune miku"), ("artists", ""), ("sets", "")):
            with self.subTest(kind=kind, word=word):
                rows = self.call("remote", f"--kind={kind}", "--", "find", word)["result"]["rows"]
                self.assertTrue(0 < len(rows) <= remote.MOST)
                self.assertTrue(agent_sample_page.give(self.source, rows[:1]))

    def test_what_the_window_does_not_ask(self):
        for words in (("draw", "--kind=artists"), ("find", "--kind=scene"), ("draw", "--ratings=x")):
            self.assertEqual(self.call("remote", *words)["error"]["code"], "invalid_arguments")

    def test_the_record_is_of_all_conversations_and_has_no_archive_searches(self):
        for name, time_ in (("one", "2026-12-01 10:00:00"), ("two", "2026-12-02 10:00:00")):
            Session(self.source, name).update(lambda data: data.update(
                images=[{"id": f"g{at}", "time": time_, "group": "a", "title": name, "file": "x.png", "prompt": "p"} for at in (1, 2)],
                results=[{"id": "r1", "time": time_, "kind": "event_map", "total": 5, "conditions": {"include": "*rain, umbrella"}},
                         {"id": "r2", "time": time_, "kind": "archive", "total": 5, "conditions": {"query": "cat"}}]))
        self.assertEqual([(row["session"], row["sub"], row["image"]) for row in remote.log(self.source, "images")], [("two", "2장", "g2"), ("one", "2장", "g2")])
        found = remote.log(self.source, "results")
        self.assertEqual([row["label"] for row in found], ["rain, umbrella"] * 2)
        self.assertTrue(self.give("found", found[0]["value"]))


class WithServer(Folder):
    def setUp(self):
        super().setUp()
        folder = self.source.cache_dir / agent_server.FOLDER
        folder.mkdir(parents=True)
        self.server = agent_server.Server(folder, ROOT, self.source)
        threading.Thread(target=self.server.http.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.server.http.server_close)
        self.addCleanup(self.server.http.shutdown)

    def ask(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        answer = connection.getresponse()
        data = answer.read()
        return answer.status, json.loads(data) if answer.getheader("Content-Type", "").startswith("application/json") else data

    ROWS = [{"label": name, "sub": "", "text": name, "kind": "artists", "value": [name]} for name in ("wlop", "nobody of this name", "ask (askzy)")]

    def test_the_page_of_samples(self):
        self.assertEqual(self.ask("POST", "/control/samples", {"rows": self.ROWS})[0], 403)
        key = {"X-NAIA-Agent": self.server.key}
        self.assertEqual(self.ask("POST", "/control/samples", {"rows": [{}]}, **key)[0], 400)
        status, body = self.ask("POST", "/control/samples", {"title": "w", "rows": self.ROWS}, **key)
        self.assertEqual((status, body["open_now"]), (200, False))
        page = {"X-NAIA-Page": body["page"].split("#")[1]}
        self.assertEqual(self.ask("GET", "/samples")[0], 200)
        self.assertEqual(self.ask("GET", "/sample-page/state/0", **{"X-NAIA-Page": "default:0"})[0], 403)
        state = self.ask("GET", "/sample-page/state/0", **page)[1]
        self.assertEqual([row["label"] for row in state["rows"]], [row["label"] for row in self.ROWS])
        self.assertNotIn("rows", self.ask("GET", f"/sample-page/state/{state['asked']}", **page)[1])
        store = SimpleNamespace(picture=lambda name: (b"\x89PNG....", {}) if name == "wlop" else None)
        with patch.dict("core.agent_pictures.STORES", {"artist": lambda source, mode: store}):
            self.assertEqual(self.ask("GET", f"/sample-page/picture/{state['asked']}/0", **page), (200, b"\x89PNG...."))
            self.assertEqual(self.ask("GET", f"/sample-page/picture/{state['asked']}/1", **page)[0], 404)
            self.assertEqual(self.ask("GET", f"/sample-page/picture/{state['asked']}/9", **page)[0], 404)
        self.assertEqual(self.ask("POST", "/sample-page/give", {"asked": 1, "rows": [0]}, **page)[0], 409)
        self.assertEqual(self.ask("POST", "/sample-page/give", {"asked": state["asked"], "rows": [0, 2]}, **page)[1]["sentence"], "리모컨에서 고른 걸로 그려줘 (wlop, ask (askzy))")
        self.assertEqual(remote.kept(self.source)["artists"]["value"], ["wlop", "ask (askzy)"])

    def test_the_button_on_the_setup_page(self):
        self.server.setups["default"] = SimpleNamespace(seen=0.0)
        page = {"X-NAIA-Page": "default:" + self.server.setup_key("default")}
        with patch.object(remote, "open_window", return_value={"opened": True}) as opened:
            self.assertEqual(self.ask("POST", "/setup-page/remote", {}, **page), (200, {"opened": True}))
        opened.assert_called_once()
        self.assertEqual(self.ask("POST", "/setup-page/remote", {}, **page)[0], 409, "windows cannot be opened in this test")
        self.assertEqual(self.ask("POST", "/setup-page/remote")[0], 403)

    def test_characters_of_the_page_count_too(self):
        prompts = SimpleNamespace(service=SimpleNamespace(analysis=lambda: {"vocaloid": {"hatsune miku": {}}}), _prompt=lambda work, name: "girl, " + name)
        grid = SimpleNamespace(asked=5, store=prompts)
        self.server.grids["default"] = grid
        status, _ = agent_character_page._pick(self.server, "default", grid, {"asked": 5, "characters": [["vocaloid", "hatsune miku"]]})
        self.assertEqual(status, 200)
        self.assertEqual(remote.kept(self.source)["characters"]["value"][0]["name"], "hatsune miku")

    def test_what_the_window_asks_the_server(self):
        desk = Desk(SimpleNamespace(user_data=str(self.data), session="default", mode=None))
        (self.server.folder / "server.json").write_text(json.dumps({"pid": os.getpid(), "port": self.server.port, "key": self.server.key,
                                                                    "fingerprint": self.server.fingerprint}), encoding="utf-8")
        self.assertEqual((desk.state()["engine"], desk.state()["say"], desk.state()["job"]), ("NovelAI", "대기 중", None))
        before = self.server.used
        job = self.server.jobs["a" * 16] = agent_server.Job({"id": "a" * 16, "command": "generate", "session": "other"})
        job.state, job.progress = "running", (1, 4)
        self.assertEqual((desk.state()["say"], desk.state()["job"]), ("만드는 중 2 / 4", "a" * 16))
        desk.stop("a" * 16)
        self.assertTrue(job.stop.is_set())
        self.assertEqual((desk.state()["say"], desk.state()["job"]), ("멈추는 중", None))
        self.assertEqual(self.server.used, before, "a window that is only open does not keep the server alive")
        opened = []
        with patch.object(agent_link, "open_browser", side_effect=lambda url: opened.append(url) or True):
            desk.image_page("other", "g3")
        self.assertEqual(opened, [self.server.page_url("other") + ":g3"])


class Picked(Folder):
    def args(self):
        return SimpleNamespace(user_data=str(self.data), session=None)

    def test_characters_picked_knows_the_remote(self):
        self.give("characters", [MIKU])
        self.assertEqual(agent_link.picked(self.args(), 0)[0]["result"]["picked"][0]["name"], "hatsune miku")
        Session(self.source, "default").choose(picked=None, picking=time.time() + 1)   # a page was opened with a new question since
        self.assertTrue(agent_link.picked(self.args(), 0)[0]["result"]["waiting"])

    def test_tools(self):
        make = agent_mcp.command("generate", {"picked": True, "dry_run": True}, Path("."))
        self.assertIn("--picked", make)
        self.assertEqual(agent_mcp.command("setup", {"run": ["remote"]}, Path(".")), ["remote"])
        self.assertEqual(agent_mcp.command("more", {"words": ["picked"]}, Path(".")), ["picked"])
        with self.assertRaises(agent_mcp.Refused):
            agent_mcp.command("generate", {"picked": True, "exact_prompt": "x"}, Path("."))
        with self.assertRaises(agent_mcp.Refused):
            agent_mcp._allowed(agent_cli.parse_args(["remote", "window"]), agent_mcp.ANSWERS)


class Opening(Folder):
    def open(self, **more):
        with patch.dict(os.environ, {"NAIA_CLI_NO_BROWSER": "0", "DISPLAY": ":0"}):
            return remote.open_window(self.source, "default")

    def test_never_where_windows_are_turned_off(self):
        with self.assertRaises(remote.RemoteError):
            remote.open_window(self.source, "default")
        self.assertEqual(agent_link.remote(SimpleNamespace(user_data=str(self.data), session=None))[0]["error"]["code"], "not_available")

    def test_without_tk_or_during_an_update_nothing_starts(self):
        with patch.object(agent_link, "detached") as started:
            with patch.object(remote.importlib.util, "find_spec", return_value=None), self.assertRaises(remote.RemoteError):
                self.open()
            with patch.object(agent_server, "update_starting", return_value=True), self.assertRaises(remote.RemoteError):
                self.open()
        started.assert_not_called()

    def test_a_new_window_says_that_it_is_there(self):
        sign = self.data / "cache" / "agent_remote" / "show"

        def start(command, folder, log_file):
            self.assertEqual(command[-2:], ["remote", "window"])
            sign.unlink()
            return SimpleNamespace(poll=lambda: None)
        with patch.object(remote.importlib.util, "find_spec"), patch.object(agent_link, "detached", side_effect=start):
            self.assertFalse(self.open()["already_open"])

    def test_one_that_ends_at_once_is_reported(self):
        with patch.object(remote.importlib.util, "find_spec"), patch.object(agent_link, "detached", return_value=SimpleNamespace(poll=lambda: 1)), \
                self.assertRaises(remote.RemoteError):
            self.open()

    def test_an_open_window_comes_to_the_front(self):
        only = Only(self.data / "cache" / "agent_remote" / "window.lock")
        self.addCleanup(only.file.close)
        self.assertTrue(only.held())
        sign = self.data / "cache" / "agent_remote" / "show"

        def take_away():
            while not sign.exists():
                time.sleep(0.01)
            while sign.exists():
                try:
                    sign.unlink()
                except PermissionError:
                    time.sleep(0.01)
        threading.Thread(target=take_away, daemon=True).start()
        with patch.object(remote.importlib.util, "find_spec"), patch.object(agent_link, "detached") as started:
            self.assertTrue(self.open()["already_open"])
        started.assert_not_called()


class OnScreen(Folder):
    """The real widgets, in a window that is never shown."""

    def setUp(self):
        super().setUp()
        try:
            import tkinter
        except ImportError as exc:
            self.skipTest(f"no Tk here: {exc}")
        for attempt in range(3):   # under load Tk sometimes cannot read its own start-up files
            try:
                self.root = tkinter.Tk()
                break
            except tkinter.TclError as exc:
                if attempt == 2:
                    self.skipTest(f"no screen here: {exc}")
        self.root.withdraw()
        self.desk = Desk(SimpleNamespace(user_data=str(self.data), session="default", mode=None))
        self.window = Window(self.root, self.desk, watch=False)
        self.addCleanup(lambda: self.window.closed.is_set() or self.window.close())
        self.copied = []
        self.window.set_clipboard = lambda text: self.copied.append(text) or True

    def settle(self):
        end = time.monotonic() + 5
        while time.monotonic() < end and (self.window.working is not None or not self.window.results.empty()):
            self.root.update()
            time.sleep(0.01)
        self.root.update()

    def buttons(self):
        look = {ON: "blue", PANEL: "off"}
        return {one.cget("text"): "off" if str(one.cget("state")) == "disabled" else look.get(one.cget("bg"), "plain") for one, *_ in self.window.actions}

    def test_draw_and_hand_over(self):
        row = {"kind": "scene", "label": "비", "text": "rain", "of": 12, "unit": "게시물", "not_on_the_post": [], "value": SCENE}
        gate, asked = threading.Event(), []
        self.desk.draw = lambda *what: (asked.append(what), gate.wait(5), row)[2]
        self.assertEqual(self.buttons(), {"뽑기": "blue", "복사": "off", "채팅에 넘기기": "off"}, "nothing was drawn yet")
        self.window.give_drawn()
        self.assertEqual((self.copied, remote.kept(self.source)), ([], {}))
        self.window.draw()
        self.window.draw()
        self.assertEqual((self.buttons()["뽑기"], {str(one.cget("state")) for one in self.window.chips}), ("off", {"disabled"}))
        gate.set()
        self.settle()
        self.assertEqual(self.buttons(), {"다시 뽑기": "plain", "복사": "plain", "채팅에 넘기기": "blue"})
        self.assertEqual(asked, [("scene", "", "g")], "pressed twice, asked once")
        self.assertIn("rain", self.window.sheet.get("1.0", "end"))
        before = time.monotonic()
        time.sleep(0.05)   # the clock of Windows moves in steps
        self.window.give_drawn()
        self.assertEqual(self.copied, ["리모컨에서 고른 걸로 그려줘 (비)"])
        self.assertIn("장면 비", self.window.basket_text.cget("text"))
        old = {"at": before, "engine": "", "say": "", "job": None, "picked": {}}
        self.window.paint_state(old)
        self.assertIn("장면 비", self.window.basket_text.cget("text"), "what was read before the press is old")
        self.root.update()
        self.assertGreater(self.window.basket.winfo_reqheight(), 1)
        self.window.paint_state({**old, "at": time.monotonic() + 1})
        self.root.update()
        self.assertEqual((self.window.basket_text.cget("text"), self.window.basket.winfo_reqheight()), ("", 1))
        self.window.empty()
        self.assertEqual((remote.kept(self.source), self.window.basket_text.cget("text")), ({}, ""))
        with patch.object(remote, "clear", side_effect=OSError):
            self.window.empty()
        self.assertIn("비우지 못했습니다", self.window.told.cget("text"))

    def test_find_and_hand_over(self):
        rows = [{"label": f"n{at}", "sub": "", "text": "t", "kind": "tags", "value": [f"n{at}"]} for at in range(3)]
        self.desk.find = lambda kind, query: {"rows": rows, "total": 9}
        self.window.kinds["find"] = "tags"
        self.window.show("find")
        self.window.find()
        self.assertIsNone(self.window.working, "tags need a word")
        self.window.queries["find"].set("n")
        self.window.find()
        self.settle()
        self.assertEqual(self.buttons(), {"찾기": "blue", "그림으로 보기 ↗": "plain", "채팅에 넘기기": "off"})
        self.window.names.selection_set(0)
        self.window.names.selection_set(2)
        self.window.pick_found()
        self.assertEqual((self.window.detail.cget("text"), self.buttons()["찾기"], self.buttons()["채팅에 넘기기"]), ("n0, n2", "plain", "blue"))
        self.window.give_found()
        self.assertEqual(remote.kept(self.source)["tags"]["value"], ["n0", "n2"])
        self.assertIn("넘긴 것", self.window.basket_text.cget("text"))
        self.window.show("help")
        self.assertEqual((self.window.told.cget("text"), self.window.basket_text.cget("text")), ("", ""), "what was said belongs to the tab that is left")
        self.window.show("find")
        self.assertIn("넘긴 것", self.window.basket_text.cget("text"))
        rows.clear()
        self.window.find()
        self.settle()
        self.assertEqual((self.window.names.size(), self.window.detail.cget("text"), self.window.names.note.winfo_manager()), (0, "", "place"))
        self.assertIn("맞는 것이 없습니다", self.window.names.note.cget("text"))
        self.assertEqual(self.buttons()["그림으로 보기 ↗"], "off")

    def test_an_answer_that_comes_after_the_tab_was_left(self):
        rows = [{"label": "n", "sub": "", "text": "t", "kind": "tags", "value": ["n"]}]
        gate = threading.Event()
        self.desk.find = lambda kind, query: (gate.wait(5), {"rows": rows, "total": 1})[1]
        self.window.show("find")
        self.window.find()
        self.window.show("draw")
        self.assertIn("찾고 있습니다", self.window.told.cget("text"), "it is still being done")
        gate.set()
        self.settle()
        self.assertEqual(self.window.told.cget("text"), "")
        self.window.show("find")
        self.assertEqual(self.window.names.size(), 1)

    def test_a_picture_of_the_record_is_changed(self):
        session = Session(self.source, "other")
        files = [self.data / f"{name}.png" for name in "abc"]
        for at, file in enumerate(files):
            file.write_bytes(b"x")
            session.add("images", {"group": "one" if at < 2 else "two", "title": file.stem, "file": str(file), "prompt": "p"})
        asked = []
        self.desk.run = lambda *words, session="": asked.append((session, *words)) or {"page": {"opened": True}}
        self.window.kinds["log"] = "images"
        self.window.show("log")
        end = time.monotonic() + 5
        while not self.window.logged and time.monotonic() < end:
            self.settle()
        for at, row in enumerate(self.window.logged):
            self.window.lines.selection_clear(0, "end")
            self.window.lines.selection_set(at)
            self.window.pick_logged()
            self.assertEqual(self.window.which.cget("text"), "고른 2장 중 마지막 그림을" if row["sub"] == "2장" else "고른 그림을")
            self.window.change_logged("크게 해줘")
            self.settle()
            self.assertEqual(asked.pop(), ("other", "image", f"--picture={row['image']}", "--", "크게 해줘"))
        files[1].unlink()
        files[2].unlink()
        self.window.change_logged("크게 해줘")
        self.settle()
        self.assertEqual((asked, self.window.told.cget("text")), ([], "그림 파일이 없어졌습니다."))

    def test_an_empty_record_says_so(self):
        self.window.show("log")
        end = time.monotonic() + 5
        while not self.window.lines.note.cget("text") and time.monotonic() < end:
            self.settle()
        self.assertIn("아직 없습니다", self.window.lines.note.cget("text"))
        self.assertEqual(set(self.buttons().values()), {"off"})

    def test_trouble_is_told_and_the_window_goes_on(self):
        for trouble, told in ((Trouble("맞는 것이 없습니다."), "맞는 것이 없습니다."), (RuntimeError("secret"), "지금은 할 수 없습니다. (RuntimeError)")):
            def fail(*_, trouble=trouble):
                raise trouble
            self.desk.draw = fail
            self.window.draw()
            self.settle()
            self.assertEqual(self.window.told.cget("text"), told)
            self.assertEqual((self.buttons()["뽑기"], {str(one.cget("state")) for one in self.window.chips}), ("blue", {"normal"}))

    def test_every_tab_and_what_is_remembered(self):
        for tab in ("find", "log", "help", "draw"):
            self.window.show(tab)
            self.settle()
        self.window.ratings, self.window.kinds["draw"], self.window.top = "gs", "pose", False
        self.window.show("log")
        self.window.close()
        kept = self.desk.remembered()
        self.assertEqual((kept["tab"], kept["ratings"], kept["draw"], kept["top"]), ("log", "gs", "pose", False))


if __name__ == "__main__":
    unittest.main()
