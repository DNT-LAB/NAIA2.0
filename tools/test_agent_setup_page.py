"""Agent CLI: the setup page. Two NAIA folders, a fake ComfyUI, a server in this process and no real browser."""
from __future__ import annotations

import http.client
import io
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from core import agent_cli, agent_connections, agent_link, agent_profile, agent_server  # noqa: E402
from core.runtime_paths import RuntimePaths  # noqa: E402
from core.secure_token_manager import SecureTokenManager  # noqa: E402
from test_agent_workspace import Workspace as _Workspace, bypass_graph  # noqa: E402


class SetupPage(_Workspace):
    def setUp(self):
        super().setUp()
        self.other = self.root / "appdata" / "NAIA"
        for folder in (self.data, self.other):
            (folder / "config").mkdir(parents=True, exist_ok=True)
            SecureTokenManager(folder / "config" / "secure_tokens.json").save_token("comfyui_url", self.comfy.url)
        SecureTokenManager(self.data / "config" / "secure_tokens.json").save_token("nai_token", "pst-secret-value-123")
        (self.other / "save").mkdir()
        old = self.other / "save" / "app_settings.json"
        old.write_text(json.dumps({"remote_web": {"version": 2, "api_mode": "COMFYUI", "remote_param_planes": {
            "COMFYUI": {"width": 512, "height": 512, "steps": 5, "sampling_mode": "anima", "workflow_type": "unet"}}}}), encoding="utf-8")
        os.utime(old, (time.time() - 86400,) * 2)
        both = patch.object(agent_profile, "_candidates", return_value=[self.other, self.data])
        both.start()
        self.addCleanup(both.stop)
        browser = patch("webbrowser.open", return_value=True)
        self.browser = browser.start()
        self.addCleanup(browser.stop)
        # Model the graphical session required by the mocked browser, even on headless CI.
        desktop = patch.dict(os.environ, {"DISPLAY": ":0", "NAIA_CLI_NO_BROWSER": "0"})
        desktop.start()
        self.addCleanup(desktop.stop)
        answers = agent_connections._answers
        self.nai = [True]   # what NovelAI says to the token; it is never really asked here
        contact = patch.object(agent_connections, "_answers", lambda mode, value: self.nai[-1] if mode == "NAI" else answers(mode, value))
        contact.start()
        self.addCleanup(contact.stop)
        self.servers = []
        spawn = patch.object(agent_link, "_spawn", self.spawn)
        spawn.start()
        self.addCleanup(spawn.stop)
        self.addCleanup(self.stop)

    def test_headless_linux_never_opens_a_text_browser(self):
        with patch.object(agent_link, "os", SimpleNamespace(name="posix", environ={})), \
                patch.object(agent_link, "sys", SimpleNamespace(platform="linux")):
            self.assertFalse(agent_link.open_browser("http://127.0.0.1/"))
        self.browser.assert_not_called()

    def spawn(self, folder, args):
        """As `serve`, for whichever NAIA folder the command resolved to."""
        source, _ = agent_profile.resolve(args)
        server = agent_server.Server(folder, ROOT, RuntimePaths(ROOT, ROOT, source.user_root, False))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        self.servers.append((server, thread))

    def stop(self):
        for server, thread in self.servers:
            server.stop()
            thread.join(20)
            server.http.server_close()
        agent_cli.RESIDENT = agent_cli.JOB = None

    def cli(self, *args):
        output = io.StringIO()
        with patch.object(agent_link, "print", lambda text: output.write(text), create=True):
            code = agent_link.main([str(item) for item in args])
        return code, json.loads(output.getvalue())

    def ask(self, path, body=None, *, key=None, origin=None):
        server = self.servers[0][0]
        connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=20)
        try:
            connection.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body),
                               {"X-NAIA-Page": key or f"default:{server.setup_key('default')}", **({"Origin": origin} if origin else {})})
            answer = connection.getresponse()
            data = answer.read()
            return answer.status, json.loads(data) if data[:1] == b"{" else data
        finally:
            connection.close()

    def preset(self, name, **main):
        """Two more presets, saved before and after the current one ("mine")."""
        self.write(f"presets/COMFYUI/{name}.json", {"module_settings": {
            "pre_prompt": f"{name} first", "post_prompt": f"{name} last", "auto_hide_prompt": "tattoo",
            "preprocessing_options": {"remove_color": True, "closed_eyes_sync": False}},
            "main_settings": {"model": "new.safetensors", "steps": 30, "width": 896, "height": 1152, "negative": f"{name} negative", **main}})

    def listed(self, folder, engine="COMFYUI"):
        status, body = self.ask(f"/setup-page/presets/{folder}/{engine}")
        self.assertEqual(status, 200, body)
        return body

    def card(self, folder, engine, preset="app"):
        for _ in range(200):
            status, body = self.ask(f"/setup-page/card/{folder}/{engine}/{preset}")
            self.assertEqual(status, 200, body)
            if body["card"]:
                return body["card"]
            time.sleep(0.05)
        self.fail("no card")

    def open(self, *args):
        code, body = self.cli("setup", *args)
        self.assertEqual((code, body["error"]["code"]), (2, "profile_selection_required"), body)
        return body["error"]["details"]

    def test_both_questions_are_asked_and_the_page_opens_once(self):
        details = self.open()
        self.assertEqual([need["id"] for need in details["needs"]], ["profile"], "the default folder has one engine")
        self.assertEqual([row["value"] for row in details["needs"][0]["options"]], [str(self.data), str(self.other)], "last used first")
        self.assertEqual(details["page"]["next"], ["setup", "--wait"])
        self.browser.assert_called_once_with(details["page"]["address"])
        self.assertEqual(self.ask("/setup-page/state")[0], 200)   # the page is open now
        self.assertTrue(self.open()["page"]["opened"])
        self.assertEqual(self.browser.call_count, 1, "no second tab while the page is open")

    def test_page_shows_what_a_generation_would_use(self):
        self.open()
        state = self.ask("/setup-page/state")[1]
        self.assertEqual([(row["path"], row["last_used"], row["in_use"]) for row in state["folders"]],
                         [(str(self.data), True, False), (str(self.other), False, False)])
        self.assertEqual((state["folder"], state["suggested"], state["decided"]), (state["folders"][0]["id"], "COMFYUI", ""))
        self.assertNotIn("pst-secret-value-123", json.dumps(state))
        mine, other = (row["id"] for row in state["folders"])
        card = self.card(mine, "COMFYUI")
        code, body = self.cli("--user-data", self.data, "--mode", "COMFYUI", "generate", "--prompt", "robot", "--output", self.root / "a.png", "--dry-run")
        self.assertEqual(code, 0, body)
        used = body["result"]["parameters"]
        self.assertEqual({key: card["settings"][key] for key in ("model", "steps", "cfg_scale", "sampler", "scheduler", "width", "height")},
                         {key: used[key] for key in ("model", "steps", "cfg_scale", "sampler", "scheduler", "width", "height")})
        self.assertEqual((card["settings"]["preset"], card["workflow"]["workflow"]), ("mine", "bypass"))
        nai = self.card(mine, "NAI")
        self.assertEqual((nai["settings"]["model"], nai["settings"]["width"], nai["needs"]), ("NAID5F", 1088, []))
        self.assertIn("anlas", nai["settings"])
        self.assertEqual([need["id"] for need in self.card(other, "COMFYUI")["needs"]], ["comfyui_model"])
        self.assertEqual([need["id"] for need in self.card(other, "NAI")["needs"]], ["nai_token", "nai_model"])
        self.assertEqual([job.command for job in self.servers[0][0].jobs.values() if job.command == "setup"], ["setup"],
                         "the page's own reads are not listed as the agent's commands")
        # The user changes something in the app while the page is open.
        settings = self.read("app_settings.json")
        settings["remote_web"]["remote_param_planes"]["NAI"]["width"] = 832
        self.write("app_settings.json", settings)
        for _ in range(100):
            if self.card(mine, "NAI")["settings"]["width"] == 832:
                break
        self.assertEqual(self.card(mine, "NAI")["settings"]["width"], 832)

    def test_button_ends_the_wait_and_later_commands_use_the_choice(self):
        before = {path: path.read_bytes() for path in [*self.save.rglob("*.json"), *(self.other / "save").rglob("*.json")]}
        self.open()
        mine = self.ask("/setup-page/state")[1]["folders"][0]["id"]
        self.card(mine, "NAI")
        answers = []
        waiting = threading.Thread(target=lambda: answers.append(self.cli("setup", "--wait")))
        waiting.start()
        for _ in range(200):
            if self.servers[0][0].setups["default"].waiting:
                break
            time.sleep(0.02)
        self.assertEqual(self.ask("/setup-page/choose", {"folder": mine, "engine": "NAI", "preset": "app", "model": ""}), (200, {"waiting": True}))
        waiting.join(30)
        code, body = answers[0]
        self.assertEqual((code, body["result"]["ready"], body["result"]["engine"], body["profile"]["user_data"]), (0, True, "NAI", str(self.data)), body)
        self.assertEqual(self.browser.call_count, 1)
        code, body = self.cli("generate", "--prompt", "robot", "--output", self.root / "a.png", "--dry-run")
        self.assertEqual((body["profile"]["selected_by"], body["profile"]["engine"], body["profile"]["engine_from"]), ("saved", "NAI", "session"), body)
        self.assertEqual({path: path.read_bytes() for path in before}, before, "the app's files are untouched")
        self.assertIn("NovelAI", self.ask("/setup-page/state")[1]["decided"])
        self.cli("connections", "use", "NAI", "--model", "NAID4.5F")
        settings = self.cli("setup")[1]["result"]["settings"]
        real = self.cli("generate", "--prompt", "robot", "--output", self.root / "b.png", "--dry-run")[1]["result"]
        self.assertEqual((settings["model"], settings["anlas"], settings["anlas_if_paid"]),
                         ("NAID4.5F", real["cost"]["anlas"], real["cost"]["anlas_if_paid"]), "named and priced as the generation")
        code, body = self.cli("setup")
        self.assertEqual((body["result"]["page"]["opened"], self.browser.call_count), (False, 1), "nothing is undecided any more")

    def test_model_must_be_one_of_the_offered(self):
        self.open()
        other = self.ask("/setup-page/state")[1]["folders"][1]["id"]
        offered = [row["value"] for row in self.card(other, "COMFYUI")["needs"][0]["options"]]
        for body in ({"folder": other, "engine": "COMFYUI", "model": ""}, {"folder": other, "engine": "COMFYUI", "model": "../x"},
                     {"folder": other, "engine": "NAI", "model": ""}, {"folder": "0" * 12, "engine": "COMFYUI"}, {"folder": other, "engine": "X"},
                     {"folder": other, "engine": "COMFYUI", "model": offered[0], "preset": "0" * 12}):
            self.card(other, "NAI")
            body = {"preset": "app", **body}
            self.assertEqual(self.ask("/setup-page/choose", body)[0], 409, body)
        self.assertFalse((self.other / "config" / "agent_cli.json").exists())
        self.assertEqual(self.ask("/setup-page/choose", {"folder": other, "engine": "COMFYUI", "preset": "app", "model": offered[0]})[0], 200)
        code, body = self.cli("setup", "--wait")
        self.assertEqual((code, body["result"]["ready"], body["result"]["settings"]["model"], body["profile"]["user_data"]),
                         (0, True, offered[0], str(self.other)), body)

    def test_options_of_the_session_are_chosen_with_the_rest(self):
        from core import agent_compose, agent_setup_page
        ways = agent_setup_page.JS.split("const WAYS = {", 1)[1].split("\n\n")[0]
        for name, (_, values) in agent_compose.OPTIONS.items():
            part = ways.split(f"  {name}: [", 1)[1].split("}]", 1)[0]
            self.assertEqual(re.findall(r"^    '([a-z-]+)': \[", part, re.M), list(values), "the page offers what the CLI knows")
        self.open()
        state = self.ask("/setup-page/state")[1]
        mine = state["folders"][0]["id"]
        self.assertEqual(state["options"], {"prompt_from": "auto", "characters_in": "auto", "strip_looks": "auto"})
        self.cli("options", "set", "characters_in", "main")   # no folder is chosen yet
        self.assertEqual(self.ask(f"/setup-page/state/{mine}")[1]["options"]["characters_in"], "main", "said in the chat before the folder was chosen")
        self.card(mine, "NAI")
        body = {"folder": mine, "engine": "NAI", "preset": "app", "model": ""}
        for wrong in ({"strip_looks": "sometimes"}, {"colour": "red"}, {"strip_looks": ["auto"]}, ["auto"], "auto"):
            self.assertEqual(self.ask("/setup-page/choose", {**body, "options": wrong})[0], 409, wrong)
        self.assertEqual(self.ask("/setup-page/state")[1]["decided"], "", "nothing was stored")
        chosen = {"prompt_from": "written", "characters_in": "main", "strip_looks": "always"}
        self.assertEqual(self.ask("/setup-page/choose", {**body, "options": chosen})[0], 200)
        self.assertEqual(self.cli("setup", "--wait")[1]["result"]["options"], chosen)
        self.assertEqual(self.ask("/setup-page/state")[1]["options"], chosen)
        self.cli("options", "set", "strip_looks", "preset")
        self.assertEqual(self.ask("/setup-page/state")[1]["options"], {**chosen, "strip_looks": "preset"}, "a change in chat is shown")
        self.assertEqual(self.ask("/setup-page/choose", body)[0], 200, "a page without them changes none")
        self.assertEqual(self.cli("options")[1]["result"]["options"], {**chosen, "strip_looks": "preset"})
        self.assertEqual(self.cli("--session", "second", "options")[1]["result"]["options"]["strip_looks"], "auto", "this session only")

    def test_presets_are_listed_by_last_change_with_their_text(self):
        self.preset("older")
        self.preset("newer")
        self.write("presets/COMFYUI/newer.hires.json", {})
        now = time.time()
        for name, age in (("older", 9000), ("mine", 6000), ("newer", 3000)):
            os.utime(self.save / f"presets/COMFYUI/{name}.json", (now - age,) * 2)
        self.write("presets/randomized_pool.json", {"NAI": {"pool": []}, "COMFYUI": {"pool": ["older"]},
                                                   "slots": {"COMFYUI": {"5.0": {"pool": ["newer"], "main_settings": {}}}}})
        self.open()
        mine, other = (row["id"] for row in self.ask("/setup-page/state")[1]["folders"])
        listed = self.listed(mine)
        self.assertEqual([(row["name"], row["in_app"]) for row in listed["rows"]],
                         [("newer", False), ("mine", True), ("older", False), ("default", False), ("*randomized", False), ("*randomized:5.0", False)])
        self.assertEqual((listed["chosen"], listed["rows"][1]["id"], listed["rows"][3]["modified"]), ("app", "app", None))
        self.assertEqual([row["name"] for row in self.listed(mine, "NAI")["rows"]], ["default"])
        self.assertEqual([row["name"] for row in self.listed(other)["rows"]], ["default"], "each folder has its own")
        code, body = self.cli("--user-data", self.data, "--mode", "COMFYUI", "presets")
        self.assertEqual((body["result"]["presets"], body["result"]["current_preset"]), ([row["name"] for row in listed["rows"]], "mine"),
                         "the page offers what the CLI knows")
        ids = {row["name"]: row["id"] for row in listed["rows"]}
        text = self.ask(f"/setup-page/preset/{mine}/COMFYUI/{ids['newer']}")[1]
        self.assertEqual(text, {"name": "newer", "fixed": True, "prefix": "newer first", "postfix": "newer last", "negative": "newer negative",
                                "auto_hide": "tattoo", "options": ["remove_color"]})
        text = self.ask(f"/setup-page/preset/{mine}/COMFYUI/app")[1]
        self.assertEqual((text["prefix"], text["negative"], text["options"]), ("prefixmarker", "app negative", ["closed_eyes_sync"]),
                         "for the app's preset the negative the app shows now")
        self.assertFalse(self.ask(f"/setup-page/preset/{mine}/COMFYUI/{ids['*randomized']}")[1]["fixed"])
        # What a preset does not say comes from the mode's own settings, as when it is picked in the app.
        self.write("PromptEngineeringModule_COMFYUI.json", {"COMFYUI": {
            "pre_prompt": "mode first", "auto_hide_prompt": "mode hides", "preprocessing_options": {"remove_color": False, "remove_clothes": True}}})
        file = self.save / "presets/COMFYUI/newer.json"
        data = json.loads(file.read_text(encoding="utf-8"))
        del data["module_settings"]["auto_hide_prompt"]
        file.write_text(json.dumps(data), encoding="utf-8")
        text = self.ask(f"/setup-page/preset/{mine}/COMFYUI/{ids['newer']}")[1]
        self.assertEqual((text["prefix"], text["auto_hide"], sorted(text["options"])), ("newer first", "mode hides", ["remove_clothes", "remove_color"]))
        self.assertEqual(self.ask(f"/setup-page/preset/{mine}/COMFYUI/{'0' * 12}")[0], 404)

    def test_chosen_preset_is_used_by_later_commands_and_the_app_stays(self):
        self.preset("newer")
        self.preset("-dash")
        before = {path: path.read_bytes() for path in self.save.rglob("*.json")}
        self.open()
        mine = self.ask("/setup-page/state")[1]["folders"][0]["id"]
        ids = {row["name"]: row["id"] for row in self.listed(mine)["rows"]}
        self.assertTrue(self.card(mine, "COMFYUI", ids["-dash"])["ok"])
        card = self.card(mine, "COMFYUI", ids["newer"])
        self.assertEqual((card["settings"]["preset"], card["settings"]["width"], card["settings"]["height"]), ("newer", 896, 1152))
        self.assertEqual((card["settings"]["model"], card["settings"]["steps"]), ("old.safetensors", 9), "Bypass keeps its own")
        self.assertEqual(card["workflow"]["filled_by_naia"], ["prompt", "negative_prompt", "width", "height", "seed"])
        choice = {"folder": mine, "engine": "COMFYUI", "preset": ids["newer"], "model": ""}
        self.assertEqual(self.ask("/setup-page/choose", choice)[0], 200)
        self.assertEqual(self.listed(mine)["chosen"], ids["newer"])
        self.assertIn("newer", self.ask("/setup-page/state")[1]["decided"])

        def generate(*more):
            return self.cli("generate", "--prompt", "robot", "--output", self.root / "a.png", "--dry-run", *more)[1]["result"]
        used = generate()
        self.assertEqual((used["preset"], used["negative_prompt"], used["parameters"]["width"]), ("newer", "newer negative", 896))
        self.assertRegex(" ".join(used["warnings"]), "model, steps not used", "the agent hears it when it matters")
        self.assertEqual(generate("--preset", "mine")["preset"], "mine", "an option of the command wins")
        self.assertEqual(generate("--workflow", "default")["parameters"]["model"], "new.safetensors", "the built-in graph uses the preset's model")
        result = self.cli("setup")[1]["result"]
        self.assertEqual((result["settings"]["preset"], result["presets"]["chosen_for_this_session"], result["presets"]["in_app"]),
                         ("newer", "newer", "mine"))
        self.assertEqual({path: path.read_bytes() for path in before}, before, "the app's files are untouched")
        self.card(mine, "COMFYUI")
        self.assertEqual(self.ask("/setup-page/choose", {**choice, "preset": "app"})[0], 200)
        self.assertEqual((generate()["preset"], self.cli("session")[1]["result"]["presets"]), ("mine", {}), "follows the app again")

    def test_preset_and_model_in_chat(self):
        self.preset("newer")
        self.cli("profile", "use", self.data)
        use = lambda *more: self.cli("connections", "use", "COMFYUI", *more)
        code, body = use("--preset", "newr")
        self.assertEqual((code, body["error"]["code"], body["error"]["details"]["similar"][0]), (2, "preset_not_found", "newer"))
        kept = lambda: tuple(self.cli("session")[1]["result"][key].get("COMFYUI") for key in ("presets", "models"))
        use("--preset", "newer", "--model", "new.safetensors")
        self.assertEqual(kept(), ("newer", "new.safetensors"))
        use()
        self.assertEqual(kept(), ("newer", "new.safetensors"), "naming the engine again changes nothing")
        use("--app-preset")
        self.assertEqual(kept(), (None, None), "a model goes with the preset it was chosen for")
        use("--preset", "newer")
        (self.save / "presets/COMFYUI/newer.json").unlink()
        code, body = self.cli("setup")
        self.assertEqual((code, body["error"]["code"], body["error"]["details"]["then"]),
                         (2, "preset_not_found", ["connections", "use", "COMFYUI", "--app-preset"]))

    def test_agent_is_told_what_a_bypass_graph_does_not_take(self):
        from core import agent_workflow
        run = lambda *more: self.cli("--user-data", self.data, "--mode", "COMFYUI", *more)[1]["result"]
        rules = " ".join(run("setup")["workflow_guide"])
        for words in ("another preset changes the prompt parts", "the negative prompt and the size, not the model", "--model, --steps, --cfg would change", "CFG is 1"):
            self.assertIn(words, rules)
        self.assertEqual(run("workflow", "status")["guide"], run("setup")["workflow_guide"])
        self.assertNotIn("workflow_guide", self.cli("--user-data", self.data, "--mode", "NAI", "setup")[1]["result"])
        graph = bypass_graph()
        graph["6"]["inputs"].update(width=512, height=512)
        graph["8"] = {"class_type": "UNETLoader", "inputs": {"unet_name": "second.safetensors"}}
        graph["10"] = {"class_type": "ModelMergeSimple", "inputs": {"model1": ["1", 0], "model2": ["8", 0], "ratio": 0.5}}
        graph["7"]["inputs"].update(cfg=4, steps=["99", 0], model=["10", 0])
        params = self.read("app_settings.json")["remote_web"]["remote_param_planes"]["COMFYUI"]
        active = agent_workflow.pipeline({**params, "comfyui_workflow": graph})
        rules = " ".join(agent_workflow.guide(active))
        self.assertIn("--width and --height have no effect", rules)
        self.assertNotIn("the size and", rules)
        self.assertIn("and the negative prompt, not the model", rules)
        self.assertIn("--cfg would change", rules)
        self.assertRegex(rules, r"--model, --steps: refused")
        self.assertNotIn("CFG is 1", rules)
        for option, value in (("model", "x.safetensors"), ("steps", 5)):
            with self.assertRaises(agent_workflow.WorkflowError):
                agent_workflow.patch_request({**params, "comfyui_workflow": graph}, {option: value})
        self.assertEqual(agent_workflow.guide(agent_workflow.pipeline({"model": "a"})), [])

    def test_an_earlier_choice_is_shown_once_and_the_page_opens_on_request(self):
        self.cli("profile", "use", self.data)
        self.cli("connections", "use", "COMFYUI")
        page = self.cli("setup")[1]["result"]["page"]
        self.assertEqual((page["opened"], self.browser.call_count), (False, 0), "answered in chat a moment ago")
        self.assertEqual(page["show"], ["setup", "--page"])
        self.assertIn("only if they explicitly ask for the NAIA program or the NAIA web app", page["note"])
        self.assertTrue(self.cli("setup", "--page")[1]["result"]["page"]["opened"])
        self.ask("/setup-page/state")   # the page is open now
        self.cli("setup", "--page")
        self.assertEqual(self.browser.call_count, 2, "asked for it: the first one may be behind other windows")
        self.cli("setup")
        self.assertEqual(self.browser.call_count, 2)
        # Another conversation, later, with a new server.
        for server, thread in self.servers:
            server.stop()
            thread.join(20)
        file = self.data / "cache/agent_session/default.json"
        saved = json.loads(file.read_text(encoding="utf-8"))
        file.write_text(json.dumps({**saved, "saved": "2026-01-01 10:00:00"}), encoding="utf-8")
        body = self.cli("setup")[1]
        self.assertEqual((body["result"]["ready"], body["result"]["page"]["opened"], self.browser.call_count), (True, True, 3))
        self.cli("setup")
        self.assertEqual(self.browser.call_count, 3, "once")

    def session_file(self, name="default", **change):
        file = self.data / f"cache/agent_session/{name}.json"
        data = {**json.loads(file.read_text(encoding="utf-8")), **change} if file.is_file() else change
        file.write_text(json.dumps({key: value for key, value in data.items() if value is not None}), encoding="utf-8")

    def ago(self, hours):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))

    def test_reuse_stops_at_exactly_one_day(self):
        saved = "2026-01-15 12:00:00"
        stamp = time.mktime(time.strptime(saved, "%Y-%m-%d %H:%M:%S"))
        session = SimpleNamespace(data={"saved": saved})
        for elapsed, eligible in ((-1, False), (0, True), (86399, True), (86400, False), (86401, False)):
            with self.subTest(seconds=elapsed), patch.object(agent_connections.time, "time", return_value=stamp + elapsed):
                self.assertEqual(agent_connections.used_lately(session), eligible)
        for value in (None, "bad date", "2026-02-30 10:00:00"):
            self.assertFalse(agent_connections.used_lately(SimpleNamespace(data={"saved": value})))

    def test_unavailable_inherited_settings_are_not_resumed_or_refreshed(self):
        self.cli("profile", "use", self.data)
        self.cli("connections", "use", "COMFYUI")
        when = self.ago(23)
        self.session_file(saved=when)
        with patch.object(agent_connections, "_answers", return_value=False):
            result = self.cli("--session", "new", "setup")[1]["result"]
        self.assertFalse(result["ready"])
        self.assertNotIn("resumed", result)
        self.assertTrue(result["page"]["opened"])
        self.assertTrue(result["needs"])
        copied = json.loads((self.data / "cache/agent_session/new.json").read_text(encoding="utf-8"))
        self.assertEqual(copied["saved"], when, "copying a setting cannot make it fresh for another day")
        self.assertEqual(copied["engine"], "COMFYUI")
        self.assertNotIn("pst-secret", json.dumps(copied))
        with patch.object(agent_connections, "_answers", return_value=True):
            self.assertEqual(self.cli("--session", "new", "setup", "--no-open")[1]["result"]["resumed"], when)

    def test_successive_copies_share_the_original_expiry(self):
        from core.agent_session import Session
        source = SimpleNamespace(cache_dir=self.data / "cache")
        args = SimpleNamespace(mode=None)
        when = "2026-01-15 12:00:00"
        stamp = time.mktime(time.strptime(when, "%Y-%m-%d %H:%M:%S"))
        Session(source, "a").choose(engine="COMFYUI")
        self.session_file("a", saved=when)
        with patch.object(agent_connections.time, "time", return_value=stamp + 86399):
            for name in ("b", "c"):
                target = Session(source, name)
                self.assertEqual(agent_connections.take_over(args, source, target), when)
                self.assertEqual(target.data["saved"], when)
        with patch.object(agent_connections.time, "time", return_value=stamp + 86400):
            expired = Session(source, "d")
            self.assertIsNone(agent_connections.take_over(args, source, expired))
            self.assertFalse(expired.file.exists())

    def test_takeover_keeps_a_concurrent_explicit_engine_choice(self):
        from core.agent_session import Session
        source = SimpleNamespace(cache_dir=self.data / "cache")
        args = SimpleNamespace(mode=None)
        Session(source, "old").choose(engine="COMFYUI")
        stale = Session(source, "current")
        Session(source, "current").choose(engine="NAI")
        self.assertIsNone(agent_connections.take_over(args, source, stale))
        self.assertEqual(Session(source, "current").data["engine"], "NAI")
        # Race two independent session objects at the same file lock. Either ordering
        # must finish with the explicit choice and an intact file.
        from concurrent.futures import ThreadPoolExecutor
        copy, manual = Session(source, "race"), Session(source, "race")
        start = threading.Barrier(2, timeout=5)
        with ThreadPoolExecutor(max_workers=2) as pool:
            inherited = pool.submit(lambda: (start.wait(), agent_connections.take_over(args, source, copy)))
            chosen = pool.submit(lambda: (start.wait(), manual.choose(engine="WEBUI")))
            inherited.result(timeout=10)
            chosen.result(timeout=10)
        self.assertEqual(Session(source, "race").data["engine"], "WEBUI")

    def test_the_settings_of_the_last_day_go_on_without_the_page(self):
        self.cli("profile", "use", self.data)
        self.preset("other")
        self.cli("connections", "use", "COMFYUI", "--preset", "other")
        when = self.ago(23)
        self.session_file(saved=when)
        result = self.cli("setup")[1]["result"]
        self.assertEqual((result["ready"], result["resumed"], result["page"]["opened"], self.browser.call_count), (True, when, False, 0))
        self.assertEqual(next(iter(result)), "summary")
        self.assertRegex(result["summary"], "^이전 설정을 이어서 사용합니다: 폴더 .+ · 엔진 ComfyUI · 프리셋 other$")
        self.assertIn("Not opened, on purpose", result["page"]["note"])
        self.session_file(saved=self.ago(25))
        result = self.cli("setup", "--no-open")[1]["result"]
        self.assertNotIn("resumed", result)
        self.assertTrue(result["summary"].startswith("폴더 "))

    def test_the_page_opens_when_the_last_settings_cannot_be_used(self):
        self.cli("profile", "use", self.data)
        self.cli("connections", "use", "COMFYUI")
        with patch.object(agent_connections, "_answers", return_value=False):   # ComfyUI was closed
            result = self.cli("setup")[1]["result"]
        self.assertEqual(([need["id"] for need in result["needs"]], result["page"]["opened"], self.browser.call_count), (["comfyui_server"], True, 1))
        self.assertNotIn("resumed", result)
        self.assertIn("next", result["page"])
        self.session_file(presets={"COMFYUI": "deleted"})
        body = self.cli("setup")[1]
        self.assertEqual((body["error"]["code"], body["error"]["details"]["page"]["opened"], self.browser.call_count), ("preset_not_found", True, 2))
        self.cli("connections", "use", "NAI")
        self.nai.append(False)
        self.assertEqual([need["id"] for need in self.cli("setup", "--no-open")[1]["result"]["needs"]], ["nai_server"])
        self.assertEqual(self.browser.call_count, 2)
        self.nai.append(True)
        self.assertIn("resumed", self.cli("setup")[1]["result"])
        self.assertEqual(self.browser.call_count, 2)

    def test_a_new_session_starts_with_what_the_last_one_used(self):
        self.cli("profile", "use", self.data)
        self.cli("connections", "use", "NAI")
        self.preset("other")
        self.cli("--session", "older", "connections", "use", "COMFYUI", "--preset", "other")
        self.session_file("default", saved=self.ago(5))
        when = self.ago(2)
        self.session_file("older", saved=when)
        self.session_file("no-engine", saved=self.ago(1))
        result = self.cli("--session", "fresh", "setup")[1]["result"]
        self.assertEqual((result["engine"], result["settings"]["preset"], result["resumed"], self.browser.call_count), ("COMFYUI", "other", when, 0))
        self.assertEqual(self.cli("setup")[1]["result"]["engine"], "NAI", "a session keeps its own choice")
        for name in ("default", "older", "fresh"):
            self.session_file(name, saved=self.ago(30))
        code, body = self.cli("--session", "late", "setup")
        self.assertEqual((code, body["error"]["code"], self.browser.call_count), (2, "engine_choice_required", 1), body)

    def test_a_chosen_server_that_does_not_answer_is_not_ready(self):
        SecureTokenManager(self.data / "config" / "secure_tokens.json").save_token("webui_url", "http://192.0.2.7:7860")
        asked = []

        def answers(mode, value):
            asked.append(mode)
            return mode == "COMFYUI"
        with patch.object(agent_connections, "_answers", answers):
            result = self.cli("--user-data", self.data, "--mode", "WEBUI", "setup")[1]["result"]
            self.assertEqual((result["ready"], [need["id"] for need in result["needs"]]), (False, ["webui_server"]))
            self.assertIn("WEBUI", asked)
            self.assertIn("run `show`. Start NAIA itself only if they explicitly ask", result["page"]["note"])
            # Nobody looks at the page: nothing to wait for. With the page open, the user is choosing something else.
            self.assertFalse(self.cli("--user-data", self.data, "--mode", "WEBUI", "setup", "--wait")[1]["result"]["ready"])
            folder = self.ask("/setup-page/state")[1]["folders"][0]["id"]
            self.assertTrue(self.card(folder, "COMFYUI")["ok"])
            began, found = time.monotonic(), []
            waiting = threading.Thread(target=lambda: found.append(agent_link.setup(
                agent_cli.parse_args(["--user-data", str(self.data), "setup", "--wait"]),
                ["--user-data", str(self.data), "setup", "--wait"], None)[0]))
            self.cli("--user-data", self.data, "connections", "use", "WEBUI")
            waiting.start()
            time.sleep(1)
            self.assertTrue(waiting.is_alive())
            self.assertEqual(self.ask("/setup-page/choose", {"folder": folder, "engine": "COMFYUI", "preset": "app", "model": ""})[0], 200)
            waiting.join(15)
            self.assertLess(time.monotonic() - began, 20)
            self.assertEqual((found[0]["result"]["engine"], found[0]["result"]["ready"]), ("COMFYUI", True))
            asked.clear()
            self.assertTrue(self.cli("--user-data", self.data, "--mode", "COMFYUI", "setup")[1]["result"]["ready"])
            self.assertEqual(set(asked), {"COMFYUI"}, "other computers are left alone unless they are used")
            asked.clear()
            self.cli("--user-data", self.data, "--mode", "NAI", "setup")
            self.assertNotIn("NAI", asked, "NovelAI only with --check")

    def test_an_answer_in_chat_counts_as_well_and_a_named_folder_is_the_only_one(self):
        details = self.open("--no-open")
        self.browser.assert_not_called()
        self.assertEqual(self.cli(*details["needs"][0]["options"][0]["then"])[0], 0)
        self.assertEqual(self.cli("connections", "use", "COMFYUI")[0], 0)
        code, body = self.cli("setup", "--wait")
        self.assertEqual((code, body["result"]["ready"], body["result"]["engine"]), (0, True, "COMFYUI"), body)
        self.cli("--user-data", self.other, "setup", "--page")
        self.assertEqual([row["path"] for row in self.ask("/setup-page/state")[1]["folders"]], [str(self.other)])

    def test_keys(self):
        self.open()
        server = self.servers[0][0]
        self.assertEqual(self.ask("/setup-page/state", origin=f"http://127.0.0.1:{server.port}")[0], 200)
        for key, origin in ((f"default:{server.view_key('default')}", None), ("default:" + "0" * 64, None),
                            (f"other:{server.setup_key('default')}", None), (None, "http://evil.example")):
            self.assertEqual(self.ask("/setup-page/state", key=key, origin=origin)[0], 403)
        self.assertEqual(self.ask("/page/state")[0], 403, "the setup key does not open the images")
        for path in ("/setup", "/setup.js", "/setup.css"):
            status, body = self.ask(path)
            self.assertEqual(status, 200)
            self.assertNotIn(server.key.encode(), body)

    def test_waiting_ends_by_itself_and_without_a_server_there_is_no_page(self):
        with patch.object(agent_link.time, "monotonic", side_effect=(lambda real: lambda: real() * 60)(time.monotonic)):
            code, body = self.cli("setup", "--wait")
        self.assertEqual((code, body["result"]["waiting"], body["result"]["undecided"]), (0, True, ["profile"]), body)
        code, body = self.cli("--no-server", "setup")
        self.assertNotIn("page", body["error"]["details"])
        code, body = self.cli("--session", "bad name!", "setup")
        self.assertEqual((code, body["error"]["code"]), (2, "invalid_arguments"))


for _name in [name for name in dir(_Workspace) if name.startswith("test_")]:
    setattr(SetupPage, _name, None)
del _Workspace

if __name__ == "__main__":
    unittest.main()
