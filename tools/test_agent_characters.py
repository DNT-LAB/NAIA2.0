"""Agent CLI: one character's looks, the grid page of `characters --page`, and the permanent tools (`mcp`).

The bundled character data is used as it is, so only well-known facts are expected. No download and no real engine."""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from PIL import Image  # noqa: E402

from core import agent_character_page, agent_characters, agent_link, agent_mcp, agent_sheet  # noqa: E402
import test_agent_server as base  # noqa: E402

QUERY = "blonde hair, small breasts, touhou"


class _Server(base.Resident):
    def setUp(self):
        super().setUp()
        # Another NAIA folder of the PC that runs the test may have the pictures.
        alone = patch("core.agent_profile.data_folders", side_effect=lambda source, *rest, **more: [(source.data_dir, "profile")])
        alone.start()
        self.addCleanup(alone.stop)
        FakePack.started, FakePack.now = [], {"state": "downloading", "percent": 40}
        pack = patch.object(agent_character_page, "Pack", FakePack)   # no test may start the real download
        pack.start()
        self.addCleanup(pack.stop)


for _name in [name for name in dir(base.Resident) if name.startswith("test_")]:
    setattr(_Server, _name, None)


class FakePack:
    """Stands for the 420 MB download."""
    started: list[str] = []
    now = {"state": "downloading", "percent": 40}

    def __init__(self, source):
        self.started.append(str(source.user_root))

    def state(self):
        return dict(self.now)


class Page(_Server):
    def setUp(self):
        super().setUp()
        change = patch.dict(os.environ, {"NAIA_CLI_NO_BROWSER": "1"})
        change.start()
        self.addCleanup(change.stop)

    def page(self, *words):
        code, body = self.cli("characters", *words, "--page")
        self.assertEqual(next(iter(body.get("result") or {})), "page", body)
        self.assertEqual(code, 0, body)
        self.assertNotIn("grid", body["result"])
        return body["result"]

    def look(self, page, path, method="GET", body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=20)
        try:
            connection.request(method, "/character-page/" + path, body=json.dumps(body) if body is not None else None,
                               headers={"X-NAIA-Page": page["address"].split("#")[1], **headers})
            answer = connection.getresponse()
            data = answer.read()
            return answer.status, json.loads(data) if answer.getheader("Content-Type").startswith("application/json") else data
        finally:
            connection.close()

    def test_the_page_shows_the_whole_answer_and_returns_the_choice(self):
        result = self.page(QUERY, "--limit", "1")
        page = result["page"]
        self.assertEqual((page["opened"], page["next"]), (False, ["characters", "--picked"]))
        self.assertIn("give the user this address", page["note"])
        state = self.look(page, "state")[1]
        self.assertEqual((state["total"], [row["tag"] for row in state["words"]]), (result["total"], QUERY.split(", ")))
        status, rows = self.look(page, f"list/{state['asked']}/0")
        self.assertEqual((status, rows["rows"][0]["name"]), (200, result["characters"][0]["name"]))
        self.assertEqual(len(rows["rows"]), min(result["total"], agent_character_page.STEP))
        self.assertEqual(self.look(page, f"picture/{state['asked']}/99999")[0], 404)
        shown = next(row for row in rows["rows"] if row["has_picture"])
        status, data = self.look(page, f"picture/{state['asked']}/{shown['number']}")
        self.assertEqual(status, 200)
        self.assertGreater(len(data), 500)
        with patch.object(agent_link.time, "sleep"):
            self.assertTrue(agent_link.picked(self.args(), 0)[0]["result"]["waiting"])
        two = [[row["work"], row["name"]] for row in rows["rows"][:2]]
        for body in ({"asked": state["asked"], "characters": []}, {"asked": state["asked"], "characters": [["touhou", "nobody at all"]]}):
            self.assertEqual(self.look(page, "pick", "POST", body)[0], 400)
        self.assertEqual(self.look(page, "pick", "POST", {"asked": state["asked"], "characters": [*two, ["touhou", "nobody at all"]]}), (200, {"kept": 2}))
        code, body = self.cli("characters", "--picked")
        self.assertEqual([[row["work"], row["name"]] for row in body["result"]["picked"]], two)
        self.assertIn("blonde hair", body["result"]["picked"][0]["prompt"])

    def args(self):
        return SimpleNamespace(user_data=str(self.data), session=None, mode=None)

    def test_a_new_question_replaces_the_page_and_the_old_choice(self):
        first = self.page(QUERY)["page"]
        old = self.look(first, "state")[1]["asked"]
        row = self.look(first, f"list/{old}/0")[1]["rows"][0]
        self.assertEqual(self.look(first, "pick", "POST", {"asked": old, "characters": [[row["work"], row["name"]]]})[0], 200)
        again = self.page(QUERY)["page"]
        self.assertTrue(again["opened"], "the open page is used, no second one is opened")
        self.assertEqual(self.look(again, "state")[1]["asked"], old, "the same question leaves the user's choice alone")
        self.assertEqual(len(self.cli("characters", "--picked")[1]["result"]["picked"]), 1)
        time.sleep(0.002)
        self.page("pink hair", "--gender", "boy")
        new = self.look(first, "state")[1]
        self.assertNotEqual(new["asked"], old)
        self.assertEqual(self.look(first, f"list/{old}/0")[0], 404)
        self.assertEqual(self.look(first, "pick", "POST", {"asked": old, "characters": [[row["work"], row["name"]]]})[0], 409)
        self.assertTrue(agent_link.picked(self.args(), 0)[0]["result"]["waiting"])

    def test_a_choice_that_arrives_while_the_question_changes_is_not_kept(self):
        page = self.page(QUERY)["page"]
        grid = self.server.grids["default"]
        name = self.look(page, f"list/{grid.asked}/0")[1]["rows"][0]
        prompt = grid.store._prompt

        def late(*args):   # the new question comes between the check and the saving
            self.page("pink hair")
            return prompt(*args)
        with patch.object(grid.store, "_prompt", late):
            self.assertEqual(self.look(page, "pick", "POST", {"asked": grid.asked, "characters": [[name["work"], name["name"]]]})[0], 409)
        self.assertTrue(agent_link.picked(self.args(), 0)[0]["result"]["waiting"])

    def test_the_browser_is_left_alone_without_page(self):
        page = self.page(QUERY)["page"]
        before = self.look(page, "state")[1]
        with patch.object(agent_link, "open_browser") as opened:
            code, body = self.cli("characters", "pink hair")
        self.assertEqual((code, "page" in body["result"], "grid" in body["result"], opened.call_count), (0, False, False, 0))
        self.assertEqual(self.look(page, "state")[1], before, "what the user is choosing from stays")

    def test_an_answer_without_a_page_also_gets_the_missing_pictures(self):
        first = self.cli("characters", "pink hair")[1]["result"]
        self.assertIn("downloaded by the server (40%)", first["pictures"])
        self.cli("characters", "blonde hair")
        self.assertEqual(FakePack.started, [str(self.source.user_root)])
        with patch.dict(os.environ, {"NAIA_CLI_NO_SERVER": "1"}):
            self.assertEqual(self.cli("characters", "pink hair")[1]["result"]["pictures"]["run"], ["assets", "install", "character_pack"])

    def test_the_browser_opens_once(self):
        with patch.object(agent_link, "open_browser", return_value=True) as opened:
            first = self.page(QUERY)["page"]
            self.assertEqual((opened.call_count, first["opened"]), (1, True))
            self.look(first, "state")   # the page is there now
            self.page("pink hair")
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(self.cli("characters", "blonde hair", "--page", "--no-open")[1]["result"]["page"]["opened"], True)

    def test_only_its_own_key_opens_the_page(self):
        page = self.page(QUERY)["page"]
        self.assertEqual(self.look(page, "state")[0], 200)
        image_key, setup_key = self.server.page_url("default").split("#")[1], self.server.setup_url("default").split("#")[1]
        for headers in ({"X-NAIA-Page": ""}, {"X-NAIA-Page": image_key}, {"X-NAIA-Page": setup_key}, {"Origin": "http://evil.example"}, {"Host": "evil.example"}):
            self.assertEqual(self.look(page, "state", **headers)[0], 403, headers)
        self.assertEqual(self.ask("/page/state", headers={"X-NAIA-Page": page["address"].split("#")[1]})[0], 403)

    def test_a_missing_pack_is_downloaded_by_the_server(self):
        result = self.page(QUERY)
        page = result["page"]
        self.assertEqual(FakePack.started, [str(self.source.user_root)])
        self.assertIn("downloaded by the server", page["pictures"])
        self.assertEqual(self.look(page, "state")[1]["pack"], {"state": "downloading", "percent": 40})
        self.assertTrue(self.server.busy(), "a download keeps the server")
        self.page("pink hair")
        self.assertEqual(len(FakePack.started), 1, "one download at a time")
        before = self.look(page, "state")[1]["pictures"]
        FakePack.now = {"state": "ready", "percent": 100}
        self.assertEqual(self.look(page, "state")[1]["pictures"], before + 1, "the page draws its pictures again")
        self.assertEqual(self.look(page, "state")[1]["pictures"], before + 1)
        self.assertFalse(self.server.busy())
        FakePack.started.clear()
        pack = self.data / "data" / "character_preview" / "character_pack.json"
        pack.parent.mkdir(parents=True, exist_ok=True)
        pack.write_text("damaged", encoding="utf-8")
        self.assertNotIn("pictures", self.page("touhou")["page"])
        self.assertEqual(FakePack.started, [])

    def test_without_a_server_there_is_a_list_but_no_page(self):
        with patch.dict(os.environ, {"NAIA_CLI_NO_SERVER": "1"}):
            code, body = self.cli("characters", QUERY, "--page")
            self.assertEqual((code, body["error"]["code"]), (2, "server_unavailable"))
            code, body = self.cli("characters", QUERY)
        self.assertEqual((code, "page" in body["result"], "grid" in body["result"]), (0, False, False))


def thumbnail(color, size=(384, 384)):
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, "WEBP")
    return data.getvalue()


class Sheet(unittest.TestCase):
    """The numbered thumbnails as one file."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="naia-cli-sheet-test-")
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name)

    def rows(self, count, picture=b""):
        return [{"picture": picture, "number": number, "name": f"name {number}", "line": "작품 · 1,234장"} for number in range(1, count + 1)]

    def test_shape_and_cells(self):
        red, blue = thumbnail("red"), thumbnail("blue", (100, 300))
        for count, size in ((1, (404, 456)), (2, (470, 322)), (4, (930, 322)), (5, (930, 634)), (30, (930, 946))):
            path = agent_sheet.make(self.cache, "x", self.rows(count, red))
            with Image.open(path) as image:
                self.assertEqual(image.size, size, count)
        rows = self.rows(5, red)
        rows[4]["picture"], rows[1]["picture"], rows[2]["picture"] = blue, None, b"damaged"
        with Image.open(agent_sheet.make(self.cache, "x", rows)) as image:
            def main(place):
                pixel = image.getpixel((10 + place % 4 * 230 + 110, 10 + place // 4 * 312 + 200))
                return "red" if pixel[0] > 200 else "blue" if pixel[2] > 200 else "none"
            self.assertEqual([main(place) for place in range(5)], ["red", "none", "none", "red", "blue"])

    def test_same_rows_same_file_and_old_files_go(self):
        red = thumbnail("red")
        first = agent_sheet.make(self.cache, "x", self.rows(2, red))
        with patch.object(agent_sheet, "draw", side_effect=AssertionError("drawn again")):
            self.assertEqual(agent_sheet.make(self.cache, "x", self.rows(2, red)), first)
        self.assertNotEqual(agent_sheet.make(self.cache, "x", self.rows(2, thumbnail("blue"))), first)
        with patch.object(agent_sheet, "KEEP", 2):
            os.utime(first, (1, 1))
            last = agent_sheet.make(self.cache, "x", self.rows(3, red))
        self.assertEqual((first.exists(), last.exists(), len(list(last.parent.iterdir()))), (False, True, 2))

    def test_nothing_to_show_and_long_or_foreign_names(self):
        self.assertIsNone(agent_sheet.make(self.cache, "x", self.rows(3, None)))
        rows = self.rows(2, thumbnail("red"))
        rows[0].update(name="w" * 300, number=1234), rows[1].update(name="名前 이름", line="")
        self.assertTrue(agent_sheet.make(self.cache, "x", rows).is_file())

    def test_markdown_keeps_a_windows_path_whole(self):
        told = agent_sheet.shown(Path("C:/My Files/a.jpg"), "x", "y")
        self.assertEqual((told["file"], told["markdown"]), ("C:/My Files/a.jpg", "![x](<C:/My Files/a.jpg>)"))


class Tools(_Server):
    """The tools against a running server, without the pipe."""

    def setUp(self):
        super().setUp()
        change = patch.dict(os.environ, {"NAIA_CLI_NO_BROWSER": "1"})
        change.start()
        self.addCleanup(change.stop)
        args = agent_link.understand(["--user-data", str(self.data), "mcp"])[0]
        self.bridge = agent_mcp.Bridge(args)

    def tool(self, name, call=None, **given):
        return self.bridge.run(name, given, call or agent_mcp.Call())

    def test_one_call_answers_what_a_character_looks_like(self):
        for words in ("Maiden (NIKKE)", "maiden nikke"):
            answer = self.tool("character", query=words)
            about = answer["about"]
            self.assertEqual(about["name"], "maiden (nikke)")
            looks = " ".join(about["looks"])
            self.assertTrue("black hair" in looks and "red eyes" in looks, looks)
            self.assertIn("under the sun", [row["name"] for row in about["outfits"]])
            self.assertLess(len(agent_mcp.written(answer)), 3000)
        self.assertIn("again", self.tool("character", query="maiden nikke"))
        rossi = self.tool("character", query="Rossi")
        self.assertEqual((rossi["about"]["name"], rossi["total"]), ("rossi (arknights)", 1), "not everybody of animal cROSSIng")
        for word in ("asuna", "앨리스"):   # no answer about one of them before the user said which
            asked = self.tool("character", query=word)
            self.assertIn("번호", asked["which"]["ask"])
            self.assertNotIn("about", asked)
            self.assertGreater(len(asked["characters"]), 2)
        self.assertIn("alice margatroid", [row["name"] for row in asked["characters"]])
        clear = self.tool("character", query="shiroko")
        self.assertEqual((clear["about"]["name"], "which" in clear), ("shiroko (blue archive)", False))
        self.assertNotIn("again", self.tool("character", query="rumia"))

    def test_a_search_of_posts_also_answers_the_question_about_characters(self):
        from core.agent_characters import for_search

        def extra(query, **more):
            return for_search(self.source, SimpleNamespace(**{"query": query, "parquet": [], "mode": "NAI", **more}))
        self.assertEqual(extra("Maiden_(NIKKE), solo")["character"]["name"], "maiden (nikke)")
        found = extra("blonde hair, small breasts")["characters_with_these_looks"]
        self.assertGreater(found["total"], 100)
        self.assertIn("flandre scarlet", found["first"])
        for query, more in (("", {}), ("library", {}), ("maiden", {}), ("{maiden (nikke)|rumia}", {}), ("*blonde hair", {}), ("touhou", {}), ("blonde hair, library", {}),
                            ("rumia", {"parquet": ["x.parquet"]})):
            self.assertEqual(extra(query, **more), {}, query)
        with patch("core.agent_characters.CharacterThumbs", side_effect=OSError("no data")):
            self.assertEqual(extra("rumia"), {})

    def test_the_answer_has_one_picture_with_the_numbers_of_its_rows(self):
        code, body = self.cli("characters", "blonde hair", "--limit", "30", "--offset", "5")
        result = body["result"]
        self.assertEqual(next(iter(result)), "picture")
        self.assertEqual([row["number"] for row in result["characters"]], list(range(6, 36)))
        shown = Path(result["picture"]["file"])
        self.assertEqual(shown.parent, self.source.cache_dir / agent_sheet.FOLDER)
        self.assertIn("characters 6-17", result["picture"]["markdown"])
        with Image.open(shown) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (930, 946)))
        with patch.object(agent_sheet, "make", side_effect=OSError("disk full")):
            code, body = self.cli("characters", "blonde hair")
        self.assertEqual((code, "picture" in body["result"], len(body["result"]["characters"])), (0, False, 20), "the answer does not need it")
        self.assertNotIn("picture", self.cli("characters", "rumia, blue archive")[1]["result"])

    def test_random_means_a_real_draw_and_others_next_time(self):
        def drawn(**given):
            answer = self.tool("character", **given)
            return answer, [row["name"] for row in answer["characters"]]
        best, first = drawn(query="small breasts")
        self.assertIn("random: true", best["order"])
        answer, one = drawn(query="small breasts", random=True, offset=1848)   # a small model "draws" with offset
        self.assertEqual((answer["total"], answer["next_offset"], [row["number"] for row in answer["characters"]]), (best["total"], None, list(range(1, 9))))
        self.assertIn("random draw", answer["order"])
        if any(row["has_picture"] for row in answer["characters"]):   # the bundled data has pictures of a part only
            self.assertIn("characters 1-8", answer["picture"]["markdown"])
        posts = [row["posts"] for row in answer["characters"]]
        self.assertNotEqual(posts, sorted(posts, reverse=True), "not a stretch of the list")
        two = drawn(query="랜덤 small breasts")[1]   # said in the words, option forgotten: the same question
        self.assertEqual((len(set(one + two)), set(one + two) & set(first)), (16, set()))
        self.assertEqual(self.server.session("default").data["listed"][0]["name"], two[0], "number 1 is the one the user sees")
        self.assertGreater(drawn(random=True)[0]["total"], 10_000)
        self.assertEqual(drawn(query="무작위 캐릭터")[0]["total"], drawn(query="아무나")[0]["total"])
        few, names = drawn(query="alic", random=True)   # part of a name: without random this is a question
        self.assertNotIn("which", few, "nothing to ask: any of them")
        self.assertNotIn("about", few)
        alone, only = drawn(random=True, limit=1)
        self.assertEqual(alone["about"]["name"], only[0])
        self.assertTrue(all("alic" in name for name in names), names)

    def test_a_draw_reaches_everybody_before_it_repeats(self):
        everybody = [{"group": "w", "character": str(number)} for number in range(10)]
        service = SimpleNamespace(GROUP_ALL="", build_list=lambda *_, offset, limit, **__: {"total": 10, "items": everybody[offset:offset + limit]})
        session = SimpleNamespace(data={}, update=lambda change: change(session.data))
        plan = {"query": "", "names": [], "include": [], "exclude": [], "genders": None}

        def draw(question=plan):
            wanted = {**question, "random": agent_characters._draw(service, question, session, 4)}
            shown = [row["character"] for row in agent_characters.listed(service, wanted, 0, 4)["items"]]
            self.assertEqual(shown + [row["character"] for row in agent_characters.listed(service, wanted, 4, 6)["items"]],
                             [row["character"] for row in agent_characters.listed(service, wanted, 0, 10)["items"]], "the page shows the same order")
            return shown
        three = [draw(), draw(), draw()]
        self.assertEqual(len(set(sum(three, []))), 10)
        self.assertEqual(len(set(three[2] + draw())), 8, "then anew, but not the same ones at once")
        self.assertEqual(agent_characters._draw(service, {**plan, "include": ["x"]}, session, 4)["seen"], [], "another question starts anew")
        self.assertGreater(len({tuple(agent_characters._order({"seed": seed, "seen": []}, 10)) for seed in range(20)}), 15)

    def test_random_tag_sets(self):
        one = self.tool("tag_sets", kind="outfit")
        self.assertEqual((len(one["sets"]), len({row["id"] for row in one["sets"]})), (6, 6))
        self.assertGreater(one["candidates"], 100)
        self.assertNotEqual(one["sets"], self.tool("tag_sets", kind="outfit", random=True)["sets"])
        found = {name for row in self.tool("tag_sets", kind="outfit", word="교복")["seeds"] for name in row["set_ids"]}
        uniforms = self.tool("tag_sets", kind="outfit", word="랜덤 교복")
        self.assertTrue(found and uniforms["sets"])
        self.assertLess(uniforms["candidates"], one["candidates"])
        self.assertTrue(all(row["kind"] == "outfit" for row in uniforms["sets"]))
        self.assertIn("tags", self.tool("tag_sets", kind="outfit", word=uniforms["sets"][0]["id"]))
        self.assertFalse(self.tool("tag_sets", kind="outfit", word="zzqqx", random=True)["ok"])

    def test_what_the_tools_may_run(self):
        for words in (["generate", "--prompt", "x", "--output", "x.png"], ["thumbs", "save", "--kind", "style", "--item", "x", "--output", "x"],
                      ["workflow", "set-model", "x"], ["session", "clear"], ["connections", "use", "NAI"], ["call", "x"], ["--log", "x.log", "presets"], [], ["characters", "rumia"]):
            self.assertEqual(self.tool("more", words=words)["error"]["code"], "invalid_arguments", words)
        self.assertEqual(self.tool("more", words=["viewpoint", "--view", "rear"])["summary"][:3], "뒷모습")
        self.assertIn("--name", self.tool("more", words=["presets", "--he"])["text"])
        self.assertIn("engines", self.tool("setup", run=["connections", "--check"]))
        for words in (["generate", "--prompt", "x", "--output", "x.png"], ["workflow", "use", "default", "--apply"], ["session", "clear"]):
            self.assertEqual(self.tool("setup", run=words)["error"]["code"], "invalid_arguments", words)

    def test_settings_that_go_on_are_one_line(self):
        said = agent_mcp.tidy("setup", {"ok": True, "result": {"summary": "s", "resumed": "t", "engine": "NAI", "needs": [], "optional": [{"id": "x"}], "workflow": None,
                                                               "data": [], "page": {"address": "a", "show": ["setup", "--page"]}}})
        self.assertEqual(list(said)[:2], ["summary", "to_user"])
        self.assertEqual((said["optional"], said["page"]["show"], {"data", "needs", "workflow"} & set(said)), ([{"id": "x"}], "setup with show_page: true", set()))

    def test_the_server_can_be_stopped_and_comes_back(self):
        stopped = self.tool("setup", run=["server", "stop"])
        self.assertTrue(stopped["stopping"])
        self.assertIn("starts again by itself", stopped["note"])
        self.assertNotIn("naia_folder", stopped)
        for _ in range(100):
            if self.tool("setup", run=["server", "status"])["running"] is False:
                break
            time.sleep(0.05)
        else:
            self.fail("still running")

    def test_generation(self):
        answer = self.tool("generate", exact_prompt="robot", count="2")
        self.assertEqual([Path(item["output"]).parent for item in answer["items"]], [self.data / "cli_images"] * 2, answer)
        self.assertEqual(len(self.comfy.graphs), 2)
        self.assertEqual(self.tool("generate", exact_prompt="robot", scene="x")["error"]["code"], "invalid_arguments")
        self.assertEqual(self.tool("generate")["error"]["code"], "invalid_arguments")
        self.assertEqual(len(self.comfy.graphs), 2)

    def test_a_long_generation_answers_with_its_job(self):
        go = threading.Event()
        self.addCleanup(go.set)
        from core import agent_cli
        make = agent_cli.generate_one

        def slow(*args, **kwargs):
            go.wait(20)
            return make(*args, **kwargs)
        with patch.object(agent_cli, "generate_one", slow), patch.object(agent_mcp, "PATIENCE", 0.3):
            answer = self.tool("generate", exact_prompt="robot")
            self.assertEqual(answer["state"], "running", answer)
            self.assertIn("Do not call generate again", answer["next"])
            self.assertEqual(self.tool("job", id=answer["job"])["state"], "running")
            go.set()
            with patch.object(agent_mcp, "PATIENCE", 20):
                self.assertTrue(self.tool("job", id=answer["job"])["executed"])
        self.assertEqual(len(self.comfy.graphs), 1)

    def test_a_started_generation_never_loses_its_id(self):
        real, first = agent_mcp.agent_link.local, []

        def gone(args):
            if args.command == "jobs":
                first.append(args.job)
                return {"ok": False, "error": {"code": "server_unavailable", "message": "timeout"}}, 2
            return real(args)
        with patch.object(agent_link, "local", gone), patch.object(agent_mcp, "PATIENCE", 0.1):
            answer = self.tool("generate", exact_prompt="robot")
            self.assertEqual((answer["job"], answer["state"]), (first[0], "unknown"))
            self.assertIn("Do not call generate again", answer["next"])
            self.assertFalse(self.tool("job", id=first[0])["ok"])

    def test_giving_up_waiting_does_not_stop_the_generation(self):
        from core import agent_cli
        go, call = threading.Event(), agent_mcp.Call()
        self.addCleanup(go.set)
        make = agent_cli.generate_one

        def slow(*args, **kwargs):
            go.wait(20)
            return make(*args, **kwargs)
        with patch.object(agent_cli, "generate_one", slow):
            with patch.object(agent_mcp, "PATIENCE", 0.1):
                job = self.tool("generate", exact_prompt="robot", count=2)["job"]
            thread = threading.Thread(target=self.tool, args=("job", call), kwargs={"id": job})
            thread.start()
            time.sleep(0.3)
            self.bridge.stop(call)
            thread.join(10)
            go.set()
            self.assertEqual(self.tool("job", id=job)["count"], 2)
        self.assertEqual(len(self.comfy.graphs), 2)

    def test_cancelling_stops_the_job(self):
        go, call, making = threading.Event(), agent_mcp.Call(), threading.Event()
        self.addCleanup(go.set)
        from core import agent_cli
        make = agent_cli.generate_one

        def slow(*args, **kwargs):
            making.set()
            go.wait(20)
            return make(*args, **kwargs)
        with patch.object(agent_cli, "generate_one", slow):
            thread = threading.Thread(target=self.tool, args=("generate", call), kwargs={"exact_prompt": "robot", "count": 3})
            thread.start()
            self.assertTrue(making.wait(20))
            self.bridge.stop(call)
            thread.join(10)
            self.assertFalse(thread.is_alive())
            go.set()
            for _ in range(200):
                if not self.server.busy():
                    break
                time.sleep(0.02)
        self.assertEqual(len(self.comfy.graphs), 1, "nothing after the image that was being made")

    def test_answers_name_tools_not_commands(self):
        answer = self.tool("character", query=QUERY, limit=3)
        self.assertNotIn("page", answer)
        self.assertIn("show_page: true", answer["picture"]["note"])
        self.assertNotIn("--page", json.dumps(answer))
        page = self.tool("character", query=QUERY, show_page=True)["page"]
        self.assertEqual(page["next"], "character with picked: true")
        with patch.object(agent_mcp, "PATIENCE", 0.1):
            self.assertEqual(self.tool("character", picked=True)["next"], "character with picked: true")
        self.tokens.save_token("webui_url", "http://192.0.2.1:7860")
        with patch("core.agent_connections._answers", return_value=True):
            asked = self.tool("generate", exact_prompt="robot", dry_run=True)
        self.assertIn("setup as run", asked["next"])
        then = asked["error"]["details"]["needs"][0]["options"][0]["then"]
        self.assertNotEqual(self.tool("setup", run=then).get("ok"), False)


class Leaving(base.Profile):
    def test_an_image_that_is_being_made_is_saved_after_the_client_left(self):
        """Without a server the generation runs in a child of the tool process; it may already be paid for."""
        go, asked, handler = threading.Event(), threading.Event(), self.comfy.server.RequestHandlerClass
        self.addCleanup(go.set)
        real = handler.do_GET

        def slow(this):
            if this.path.startswith("/view"):
                asked.set()
                go.wait(30)
            real(this)
        environment = {**os.environ, "NAIA_CLI_NO_SERVER": "1", "NAIA_CLI_NO_BROWSER": "1"}
        with patch.object(handler, "do_GET", slow):
            process = subprocess.Popen([sys.executable, "-X", "utf8", str(ROOT / "NAIA_cli.py"), "--user-data", str(self.data), "mcp"],
                                       stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment)
            self.addCleanup(lambda: process.poll() is None and process.kill())
            process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "generate", "arguments": {"exact_prompt": "robot"}}}).encode() + b"\n")
            process.stdin.flush()
            self.assertTrue(asked.wait(60))
            process.stdin.close()
            self.assertEqual(process.wait(15), 0)
            go.set()
            for _ in range(300):
                files = [path for path in (self.data / "cli_images").glob("*.png") if path.stat().st_size]
                if files:
                    break
                time.sleep(0.05)
            time.sleep(1.5)   # the child writes its records and ends before the folder is removed
        self.assertEqual(len(files), 1)


class Pipe(unittest.TestCase):
    """The protocol, through a real process."""

    def test_protocol(self):
        with tempfile.TemporaryDirectory(prefix="naia-cli-mcp-test-") as folder:
            environment = {**{key: value for key, value in os.environ.items() if not key.startswith("NAIA_")},
                           "NAIA_CLI_NO_SERVER": "1", "NAIA_CLI_NO_BROWSER": "1", "APPDATA": folder, "XDG_DATA_HOME": folder}
            process = subprocess.Popen([sys.executable, "-X", "utf8", str(ROOT / "NAIA_cli.py"), "--user-data", folder, "mcp"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environment)
            self.addCleanup(process.stdout.close)
            self.addCleanup(lambda: process.poll() is None and process.kill())   # first: a reader waits on that pipe
            lines: queue.Queue = queue.Queue()
            threading.Thread(target=lambda: [lines.put(line) for line in process.stdout], daemon=True).start()

            def send(message):
                process.stdin.write((message if isinstance(message, str) else json.dumps({"jsonrpc": "2.0", **message})).encode() + b"\n")
                process.stdin.flush()

            def ask(message):
                send(message)
                return json.loads(lines.get(timeout=60))
            start = ask({"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
            self.assertEqual((start["id"], start["result"]["protocolVersion"]), (1, "2025-06-18"))
            tools = ask({"id": "two", "method": "tools/list"})["result"]["tools"]
            self.assertEqual([tool["name"] for tool in tools], list(agent_mcp.TOOLS))
            self.assertLess(len(json.dumps(tools, ensure_ascii=False)), 13_000, "these stay in the model's context")
            self.assertEqual(ask({"id": 3, "method": "resources/list"})["error"]["code"], -32601)
            self.assertEqual(ask("{broken")["error"]["code"], -32700)
            self.assertEqual(ask({"id": 4, "method": "ping"})["result"], {})
            for number, (name, given) in enumerate([("nothing", {}), ("tags", {}), ("tags", {"word": "x"}), ("job", {"id": ""})], 10):
                answer = ask({"id": number, "method": "tools/call", "params": {"name": name, "arguments": given}})
                self.assertEqual((answer["id"], answer["result"]["isError"]), (number, True))
            answer = ask({"id": 20, "method": "tools/call", "params": {"name": "character", "arguments": {"query": "hatsune miku"}}})["result"]
            self.assertFalse(answer["isError"], answer)
            self.assertEqual(json.loads(answer["content"][0]["text"])["about"]["name"], "hatsune miku")
            process.stdin.close()
            self.assertEqual(process.wait(15), 0)

    def test_changed_code_is_answered_by_a_new_process(self):
        with tempfile.TemporaryDirectory(prefix="naia-cli-mcp-test-") as folder, \
                patch.dict(os.environ, {"NAIA_CLI_NO_SERVER": "1", "NAIA_CLI_NO_BROWSER": "1", "APPDATA": folder}):
            code, sent = ["a"], queue.Queue()
            out = SimpleNamespace(write=lambda data: sent.put(json.loads(data)), flush=lambda: None)
            with patch("core.agent_server.fingerprint", lambda root: code[0]):
                protocol = agent_mcp.Protocol(agent_mcp.Bridge(SimpleNamespace(user_data=folder, mode=None, session=None)), out)
                hand = agent_mcp.Handover(protocol)
                asks = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "tags", "arguments": {}}}
                self.assertFalse(hand.take(asks), "the same code: this process answers")
                code[0] = "b"
                self.assertTrue(hand.take(asks))
                answer = sent.get(timeout=30)
                self.assertEqual((answer["id"], answer["result"]["isError"]), (1, True))
                self.assertIn("tags needs", answer["result"]["content"][0]["text"])
                first = hand.successors[0]
                self.assertTrue(hand.take({**asks, "id": "two", "method": "tools/list"}))
                self.assertEqual((sent.get(timeout=30)["id"], hand.successors), ("two", [first]), "one process for one state of the code")
                self.assertFalse(hand.take({"id": 3, "method": "ping"}))
                self.assertFalse(hand.take({"method": "notifications/cancelled", "params": {"requestId": 9}}))

                first.waiting.append(5)   # still being answered when the code changes once more
                self.assertTrue(hand.take({"method": "notifications/cancelled", "params": {"requestId": 5}}), "it has that call")
                code[0] = "c"
                self.assertTrue(hand.take({**asks, "id": 6}))
                second = hand.successors[1]
                self.assertEqual((sent.get(timeout=30)["id"], first.process.poll(), first.retired), (6, None, True))
                first.waiting.remove(5)
                first.retire()
                self.assertEqual(first.process.wait(15), 0)

                second.waiting.append(7)
                second.process.kill()   # one this test started
                lost = sent.get(timeout=30)
                self.assertEqual((lost["id"], "generate again" in lost["error"]["message"]), (7, True))
                self.assertTrue(hand.take({**asks, "id": 8}), "and the next call gets a new one")
                self.assertEqual(sent.get(timeout=30)["id"], 8)
                third = hand.successors[-1]
                hand.end()
                self.assertEqual(third.process.wait(15), 0)
                for one in (first, second, third):
                    one.process.stdout.close()
                    with contextlib.suppress(OSError):
                        one.process.stdin.close()
                with patch.dict(os.environ, {"NAIA_MCP_SUCCESSOR": "1"}):
                    successor = agent_mcp.Handover(protocol)
                    self.assertNotIn("NAIA_MCP_SUCCESSOR", os.environ)
                code[0] = "d"
                self.assertFalse(successor.take(asks), "no chain of processes")

    def test_the_configuration_shows_the_tools_to_the_model_and_is_not_written(self):
        output = io.StringIO()
        with patch.object(agent_link, "print", lambda text: output.write(text), create=True):
            self.assertEqual(agent_link.main(["--user-data", "some-folder", "mcp", "--config"]), 0)
        entry = json.loads(output.getvalue())["result"]["config"]["mcpServers"]["naia"]
        self.assertEqual((entry["command"], entry["exposure"], entry["args"][-1]), (sys.executable, "direct", "mcp"))
        self.assertTrue(Path(entry["args"][2]).is_file())
        self.assertEqual(entry["args"][3:5], ["--user-data", str(Path("some-folder").absolute())], "the agent runs in another folder")


if __name__ == "__main__":
    unittest.main()
