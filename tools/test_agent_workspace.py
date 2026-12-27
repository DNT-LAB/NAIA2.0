"""Agent CLI state: which profile, the app's saved settings, workflows, seeds, image records, searches.

Uses a loopback ComfyUI stand-in that records the graph it was sent. No GPU, no network, no user profile.
"""
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import agent_cli as cli
from core import agent_profile

MODELS = ["old.safetensors", "new.safetensors"]


def bypass_graph(model="old.safetensors"):
    def titled(kind, value, title):
        return {"class_type": kind, "inputs": {"value": value}, "_meta": {"title": title}}
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": model, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
        "7": {"class_type": "SpectrumSPDKSampler", "inputs": {
            "model": ["1", 0], "seed": 5, "steps": 9, "cfg": 1, "sampler_name": "euler", "scheduler": "simple",
            "latent_image": ["6", 0]}},
        "6": {"class_type": "EmptyLatentImage", "inputs": {"width": ["13", 0], "height": ["14", 0], "batch_size": 1}},
        "9": {"class_type": "SaveAnimatedWEBP", "inputs": {"images": ["7", 0], "filename_prefix": "x"}},
        "11": titled("PrimitiveString", "", "naia_prompt"), "12": titled("PrimitiveString", "", "naia_negative"),
        "13": titled("PrimitiveInt", 832, "naia_width"), "14": titled("PrimitiveInt", 1216, "naia_height"),
    }


class FakeComfy:
    def __init__(self):
        self.graphs, self.reject = [], False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body, kind="application/json", status=200):
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?")[0]
                if path.startswith("/history/"):
                    graph = fake.graphs[-1]
                    save = next(key for key, node in graph.items() if node["class_type"].startswith("Save"))
                    self.reply({path.split("/")[-1]: {"status": {"status_str": "success", "completed": True}, "outputs": {
                        save: {"images": [{"filename": "a.webp", "subfolder": "", "type": "output"}]}}}})
                elif path == "/view":
                    data = io.BytesIO()
                    Image.new("RGB", (64, 64), "blue").save(data, "WEBP")
                    self.reply(data.getvalue(), "image/webp")
                elif path.startswith("/object_info/"):
                    name = path.rsplit("/", 1)[-1]
                    key = "unet_name" if name == "UNETLoader" else "ckpt_name"
                    self.reply({name: {"input": {"required": {key: [MODELS if name == "UNETLoader" else []]}}}})
                else:
                    self.reply({"queue_running": [], "queue_pending": []})

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/prompt" and fake.reject:
                    return self.reply({"error": {"message": "Prompt outputs failed validation"}, "node_errors": {"1": {
                        "class_type": "UNETLoader", "errors": [{"message": "Value not in list",
                                                                "details": "unet_name: 'nope' not in list"}]}}}, status=400)
                if self.path == "/prompt":
                    fake.graphs.append(data["prompt"])
                self.reply({"prompt_id": f"p{len(fake.graphs)}", "node_errors": {}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="naia-cli-workspace-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "profile"
        self.save = self.data / "save"
        self.comfy = FakeComfy()
        self.addCleanup(self.comfy.close)
        env = patch.dict(os.environ, {"APPDATA": str(self.root / "appdata"), "FAKE_COMFY": self.comfy.url})
        env.start()
        self.addCleanup(env.stop)
        for key in ("NAIA_USER_DATA_DIR", "NAIA_PORTABLE", "NAIA_ELECTRON", "NAIA_DISABLE_LEGACY_SAVE_FALLBACK"):
            os.environ.pop(key, None)
        # The developer's own NAIA may be open on 7243; tests must not depend on it.
        closed = patch("core.agent_workflow.app_is_open", return_value=False)
        self.app_open = closed.start()
        self.addCleanup(closed.stop)
        from core.comfyui_workflow_manager import ComfyUIWorkflowManager
        with redirect_stdout(io.StringIO()):
            ok, node_map = ComfyUIWorkflowManager().validate_and_map_workflow(bypass_graph(), allow_free=True)
        self.assertTrue(ok, node_map)
        entry = {"workflow": bypass_graph(), "workflow_ui": None, "node_map": node_map, "type": "bypass",
                 "model_compat": "bypass", "file_name": "first.json", "saved_at": 1}
        plane = {"model": "old.safetensors", "width": 1024, "height": 768, "steps": 20, "cfg_scale": 3.0, "sampler": "euler",
                 "scheduler": "simple", "seed": 77, "seed_fixed": False, "sampling_mode": "anima", "workflow_type": "unet",
                 "random_resolution": False, "web_session_bind_host": "0.0.0.0",
                 "comfyui_workflow": bypass_graph(), "comfyui_workflow_has_custom": True, "comfyui_workflow_type": "bypass",
                 "comfyui_workflow_node_map": node_map, "comfyui_workflow_label": "Bypass Workflow"}
        self.write("app_settings.json", {"other_tool": {"keep": 1}, "remote_web": {
            "version": 2, "api_mode": "COMFYUI", "remote_params": dict(plane), "remote_options": {"auto_generate": True},
            "remote_param_planes": {"COMFYUI": plane, "NAI": {"model": "NAID5F", "steps": 23, "width": 1088, "height": 960}},
            "prompt_planes": {"COMFYUI": {"prompt": "private words", "negative_prompt": "app negative"}},
            "save_directory_state": {"custom": "C:/somewhere"}}})
        self.write("comfyui_workflow_slots.json", {"version": 1, "slots": {"bypass": entry}})
        self.write("presets/COMFYUI/mine.json", {"module_settings": {"pre_prompt": "prefixmarker"}, "main_settings": {
            "model": "old.safetensors", "steps": 12, "width": 640, "height": 640, "negative": "preset negative"}})
        self.write("presets/last_used_preset.json", {"COMFYUI": "mine"})

    def write(self, name, value):
        path = self.save / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def read(self, name):
        return json.loads((self.save / name).read_text(encoding="utf-8"))

    def call(self, *args, user_data=True, mode="COMFYUI"):
        output = io.StringIO()
        prefix = ["--credential-env", "FAKE_COMFY", *(["--mode", mode] if mode else []),
                  *(["--user-data", str(self.data)] if user_data else [])]
        with redirect_stdout(output), redirect_stderr(io.StringIO()):
            code = cli.main([*prefix, *map(str, args)])
        return code, json.loads(output.getvalue())

    def ok(self, *args, **kwargs):
        code, body = self.call(*args, **kwargs)
        self.assertEqual(code, 0, body)
        return body["result"]

    def fails(self, expected, *args, **kwargs):
        code, body = self.call(*args, **kwargs)
        self.assertNotEqual(code, 0, body)
        self.assertEqual(body["error"]["code"], expected, body)
        return body["error"]

    def dry(self, *args):
        return self.ok("generate", "--prompt", "robot", "--output", self.root / "dry.png", "--dry-run", *args)

    # -- profile ---------------------------------------------------------------
    def test_profile_choice_order_and_paid_guard(self):
        default = self.root / "appdata" / "NAIA"
        with patch.object(agent_profile, "_candidates", return_value=[self.data, default]):
            code, body = self.call("generate", "--prompt", "robot", "--output", self.root / "a.png", user_data=False)
            self.assertEqual(body["error"]["code"], "profile_selection_required")
            self.assertIn(str(self.data), body["error"]["details"]["other_profiles"])
            self.assertEqual(self.comfy.graphs, [])
            code, body = self.call("presets", user_data=False)
            self.assertIn("warning", body["profile"])
            self.assertEqual(self.ok("profile", "use", self.data, user_data=False)["saved"], str(self.data.resolve()))
            code, body = self.call("presets", user_data=False)
            self.assertEqual((body["profile"]["selected_by"], body["result"]["current_preset"]), ("saved", "mine"))
            self.assertNotIn("warning", body["profile"])
            with patch.dict(os.environ, {"NAIA_USER_DATA_DIR": str(default)}):
                self.assertEqual(self.call("presets", user_data=False)[1]["profile"]["selected_by"], "environment")
                self.assertEqual(self.call("presets")[1]["profile"]["selected_by"], "argument")
            self.ok("profile", "clear", user_data=False)
            self.assertEqual(self.call("presets", user_data=False)[1]["profile"]["selected_by"], "default")

    def test_program_inside_a_portable_uses_that_portable(self):
        backend = self.root / "Portable" / "resources" / "naia-backend"
        backend.mkdir(parents=True)
        (self.root / "Portable" / "user-data").mkdir()
        self.assertEqual(agent_profile._enclosing_portable(backend), self.root / "Portable" / "user-data")
        self.assertIsNone(agent_profile._enclosing_portable(ROOT))

    def test_use_rejects_a_folder_that_is_not_a_profile(self):
        self.fails("profile_not_found", "profile", "use", self.root, user_data=False)

    # -- app settings ----------------------------------------------------------
    def test_requests_start_from_the_apps_settings_and_leave_files_alone(self):
        before = {path: path.read_bytes() for path in self.save.rglob("*") if path.is_file()}
        result = self.dry()
        self.assertEqual((result["parameters"]["width"], result["parameters"]["height"]), (1024, 768))
        self.assertEqual(result["negative_prompt"], "app negative")
        self.assertEqual(result["settings"]["from"], "app")
        self.assertEqual(result["settings"]["differs_from_preset"]["width"], {"app": 1024, "preset": 640})
        chosen = self.dry("--preset", "mine")
        self.assertEqual((chosen["parameters"]["width"], chosen["negative_prompt"]), (640, "preset negative"))
        self.assertEqual(before, {path: path.read_bytes() for path in self.save.rglob("*") if path.is_file()})

    def test_private_copy_has_no_window_state(self):
        from core.runtime_paths import RuntimePaths
        source, private = (RuntimePaths(ROOT, ROOT, path, False) for path in (self.data, self.root / "private"))
        agent_profile.mirror_settings(source, private, "COMFYUI")
        text = (private.save_dir / "app_settings.json").read_text(encoding="utf-8")
        for word in ("private words", "C:/somewhere", "web_session", "auto_generate", "random_resolution"):
            self.assertNotIn(word, text)

    def test_nai_uses_the_apps_model_without_a_preset_file(self):
        result = self.ok("generate", "--prompt", "robot", "--output", self.root / "dry.png", "--dry-run", mode="NAI")
        self.assertEqual(result["parameters"]["model"], "NAID5F")

    def test_mode_note_when_the_app_is_in_another_mode(self):
        _, body = self.call("generate", "--prompt", "robot", "--output", self.root / "d.png", "--dry-run", mode=None)
        self.assertIn("COMFYUI", body["profile"]["mode_note"])

    # -- workflow --------------------------------------------------------------
    def test_dry_run_and_sent_graph_are_the_apps_bypass_workflow(self):
        shown = self.dry()
        self.assertEqual((shown["workflow"]["workflow"], shown["workflow"]["save_node"]), ("bypass", "SaveAnimatedWEBP"))
        self.assertEqual(shown["parameters"]["steps"], 9)   # fixed by the graph, not the app's 20
        self.ok("generate", "--prompt", "robot", "--output", self.root / "a.png", "--seed", 42)
        sent = self.comfy.graphs[-1]
        self.assertEqual((sent["7"]["class_type"], sent["7"]["inputs"]["seed"]), ("SpectrumSPDKSampler", 42))
        self.assertEqual((sent["11"]["inputs"]["value"], sent["13"]["inputs"]["value"]), ("robot", 1024))

    def test_one_call_overrides_reach_a_graph_that_fixes_them(self):
        self.ok("generate", "--prompt", "robot", "--output", self.root / "a.png", "--model", "new.safetensors", "--steps", 4)
        sent = self.comfy.graphs[-1]
        self.assertEqual((sent["1"]["inputs"]["unet_name"], sent["7"]["inputs"]["steps"]), ("new.safetensors", 4))
        self.assertEqual(self.dry()["parameters"]["model"], "old.safetensors")

    def test_workflow_choice_for_one_call(self):
        self.assertEqual(self.dry("--workflow", "default")["workflow"]["workflow"], "default")
        self.ok("generate", "--prompt", "robot", "--output", self.root / "a.png", "--workflow", "default")
        self.assertIn("KSampler", {node["class_type"] for node in self.comfy.graphs[-1].values()})
        self.fails("workflow_not_found", "generate", "--prompt", "x", "--output", self.root / "b.png", "--dry-run", "--workflow", "custom")
        graph = self.root / "other.json"
        graph.write_text(json.dumps(bypass_graph("new.safetensors")), encoding="utf-8")
        self.assertEqual(self.dry("--workflow", graph)["parameters"]["model"], "new.safetensors")

    def test_status_shows_every_place_that_names_another_model(self):
        settings = self.read("app_settings.json")
        settings["remote_web"]["remote_param_planes"]["COMFYUI"]["model"] = "new.safetensors"
        self.write("app_settings.json", settings)
        result = self.ok("workflow", "status")
        self.assertFalse(result["consistent"])
        self.assertEqual(result["in_use"]["model"], "old.safetensors")
        self.assertEqual([row["place"] for row in result["different"]], ["current parameters"])

    def test_set_model_plans_then_changes_every_place_with_a_backup(self):
        before = {path: path.read_bytes() for path in self.save.rglob("*") if path.is_file()}
        plan = self.ok("workflow", "set-model", "new.safetensors")
        self.assertFalse(plan["applied"])
        self.assertEqual({row["place"] for row in plan["changes"]}, {
            "current parameters", "workflow in use", "remembered bypass workflow", "preset mine"})
        self.assertEqual(before, {path: path.read_bytes() for path in self.save.rglob("*") if path.is_file()})
        done = self.ok("workflow", "set-model", "new.safetensors", "--apply")
        self.assertEqual(len(done["files"]), 3)
        settings = self.read("app_settings.json")
        web = settings["remote_web"]
        for plane in (web["remote_params"], web["remote_param_planes"]["COMFYUI"]):
            self.assertEqual((plane["model"], plane["comfyui_workflow"]["1"]["inputs"]["unet_name"]), ("new.safetensors",) * 2)
            self.assertEqual((plane["random_resolution"], plane["width"]), (False, 1024))
        self.assertEqual((settings["other_tool"], web["remote_options"]), ({"keep": 1}, {"auto_generate": True}))
        self.assertEqual(self.read("presets/COMFYUI/mine.json")["main_settings"]["model"], "new.safetensors")
        self.assertTrue(self.ok("workflow", "status")["consistent"])
        backup = Path(done["backup"])
        self.assertEqual((backup / "app_settings.json").read_bytes(), before[self.save / "app_settings.json"])

    def test_changes_are_refused_while_the_app_is_open_or_the_model_is_unknown(self):
        before = (self.save / "app_settings.json").read_bytes()
        self.fails("model_not_found", "workflow", "set-model", "nwe.safetensors", "--apply")
        self.app_open.return_value = True
        self.fails("app_is_running", "workflow", "set-model", "new.safetensors", "--apply")
        self.assertEqual((self.save / "app_settings.json").read_bytes(), before)

    def test_file_from_before_per_mode_settings_keeps_its_values(self):
        settings = self.read("app_settings.json")
        del settings["remote_web"]["remote_param_planes"]
        self.write("app_settings.json", settings)
        for mode in ("COMFYUI", "NAI"):   # the flat values belong to the mode the app was in
            settings["remote_web"]["api_mode"] = mode
            self.write("app_settings.json", settings)
            self.ok("workflow", "use", "default", "--apply")
            plane = self.read("app_settings.json")["remote_web"]["remote_param_planes"][mode]
            self.assertEqual((plane["width"], plane["height"], plane["cfg_scale"]), (1024, 768, 3.0), mode)

    def test_loader_with_several_files(self):
        from core.agent_workflow import WorkflowError, model_loaders, set_graph_model
        graph = bypass_graph()
        graph["1"]["inputs"] = {"config_file": "config.bin", "unet_name": "old.safetensors"}
        set_graph_model(graph, None, "new.safetensors")
        self.assertEqual(graph["1"]["inputs"], {"config_file": "config.bin", "unet_name": "new.safetensors"})
        graph["1"]["inputs"] = {"config_file": "config.bin", "weights": "old.safetensors"}
        self.assertEqual(len(model_loaders(graph)), 2)
        with self.assertRaises(WorkflowError):
            set_graph_model(graph, None, "new.safetensors")
        self.assertEqual(graph["1"]["inputs"]["weights"], "old.safetensors")

    def test_status_compares_the_workflow_inside_the_preset(self):
        preset = self.read("presets/COMFYUI/mine.json")
        preset["main_settings"].update(comfyui_workflow=bypass_graph("new.safetensors"), comfyui_workflow_has_custom=True,
                                       comfyui_workflow_type="bypass")
        self.write("presets/COMFYUI/mine.json", preset)
        self.assertIn({"place": "workflow in preset mine", "model": "new.safetensors"}, self.ok("workflow", "status")["different"])

    def test_log_cannot_reach_a_settings_file(self):
        target = self.save / "app_settings.json"
        before = target.read_bytes()
        self.fails("invalid_arguments", "--log", target, "presets")
        self.assertEqual(target.read_bytes(), before)
        log = self.root / "service.log"
        self.ok("--log", log, "generate", "--prompt", "robot", "--output", self.root / "l.png")
        self.assertTrue(log.stat().st_size)
        self.assertNotIn(self.comfy.url, log.read_text(encoding="utf-8"))

    def test_service_output_never_carries_the_credential(self):
        from core.headless_generation_service import HeadlessGenerationService as Service
        log = self.root / "service.txt"

        def noisy(service, request, *args, **kwargs):
            print("connecting to " + self.comfy.url)
            print("x" * 590 + self.comfy.url)   # shortened in the error: must not leave a part of it
            raise RuntimeError("no answer from " + self.comfy.url)

        with patch.object(Service, "execute_request", noisy):
            error = self.fails("execution_failed", "--log", log, "generate", "--prompt", "robot", "--output", self.root / "n.png")
        text = json.dumps(error) + log.read_text(encoding="utf-8")
        self.assertIn("connecting to", text)
        self.assertNotIn("http://127", text)

    def test_custom_and_locked_graphs_send_what_the_dry_run_says(self):
        def link(node):
            return [node, 0]
        graph = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "file.safetensors", "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors", "type": "stable_diffusion"}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": "vae.safetensors"}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": link("2")}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": link("2")}},
            "6": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
            "7": {"class_type": "KSampler", "inputs": {
                "model": link("1"), "positive": link("4"), "negative": link("5"), "latent_image": link("6"), "seed": 1,
                "steps": 30, "cfg": 7, "sampler_name": "euler", "scheduler": "simple", "denoise": 1}},
            "8": {"class_type": "VAEDecode", "inputs": {"samples": link("7"), "vae": link("3")}},
            "9": {"class_type": "SaveImage", "inputs": {"images": link("8"), "filename_prefix": "x"}}}
        for kind, loader, app_model in (("custom", "UNETLoader", "old.safetensors"), ("locked", "INT8Loader", "file.safetensors")):
            graph["1"]["class_type"] = loader
            file = self.root / f"{kind}.json"
            file.write_text(json.dumps(graph), encoding="utf-8")
            for number, (extra, model) in enumerate((((), app_model), (("--model", "new.safetensors"), "new.safetensors"))):
                call = ["generate", "--prompt", "robot", "--seed", 9, "--workflow", file, *extra, "--output",
                        self.root / f"{kind}{number}.png"]
                shown = self.ok(*call, "--dry-run")
                self.ok(*call)
                sent = self.comfy.graphs[-1]
                sampler = next(node["inputs"] for node in sent.values() if node["class_type"] == "KSampler")
                self.assertEqual((shown["parameters"]["model"], sent["1"]["inputs"]["unet_name"]), (model, model), kind)
                self.assertEqual(sent["1"]["class_type"], loader)
                self.assertEqual((shown["parameters"]["steps"], sampler["steps"], sampler["seed"]), (20, 20, 9), kind)

    def test_generation_time_limit_of_the_app_is_used(self):
        settings = self.read("app_settings.json")
        settings["remote_web"]["local_generation_timeout_seconds"] = 77
        self.write("app_settings.json", settings)
        args = cli.parse_args(["--mode", "COMFYUI", "--user-data", str(self.data), "presets"])
        with redirect_stdout(io.StringIO()), cli.isolated_session(args, []) as (context, _):
            self.assertEqual(context.local_generation_timeout_seconds, 77)

    def test_wildcards_of_the_profile(self):
        folder = self.data / "wildcards"
        folder.mkdir()
        (folder / "weather.txt").write_text("rain\nsnow\n", encoding="utf-8")
        self.assertIn({"name": "weather", "lines": 2}, self.ok("wildcards", "--query", "weath")["wildcards"])
        self.assertEqual(self.ok("wildcards", "weather")["lines"], ["rain", "snow"])

    def test_use_default_and_back(self):
        self.ok("workflow", "use", "default", "--apply")
        plane = self.read("app_settings.json")["remote_web"]["remote_param_planes"]["COMFYUI"]
        self.assertNotIn("comfyui_workflow", plane)
        self.assertEqual(plane["model"], "old.safetensors")
        self.ok("workflow", "use", "bypass", "--apply")
        self.assertEqual(self.dry()["workflow"]["workflow"], "bypass")

    def test_server_model_list(self):
        self.assertEqual(self.ok("workflow", "models")["models"], MODELS)

    def test_nai_model_is_not_sent_to_comfyui(self):
        (self.save / "app_settings.json").unlink()
        (self.save / "presets/COMFYUI/mine.json").unlink()
        self.assertIn("warnings", self.dry())
        self.fails("model_mode_mismatch", "generate", "--prompt", "robot", "--output", self.root / "a.png")
        self.assertEqual(self.comfy.graphs, [])

    def test_rejected_workflow_says_which_node_and_why(self):
        self.comfy.reject = True
        with patch("time.sleep"):
            error = self.fails("provider_rejected_workflow", "generate", "--prompt", "robot", "--output", self.root / "a.png")
        node = error["details"]["provider_errors"][0]["nodes"][0]
        self.assertEqual((node["node"], node["class"]), ("1", "UNETLoader"))
        self.assertIn("nope", node["reasons"][0])
        self.assertFalse((self.root / "a.png").exists())

    # -- batches and image records --------------------------------------------
    def test_batch_images_say_what_they_are_and_can_be_repeated(self):
        import pandas as pd
        source = self.root / "posts.parquet"
        pd.DataFrame([{"id": n, "general": f"scenery, marker{n}", "rating": "g"} for n in range(1, 7)]).to_parquet(source)
        result = self.ok("generate", "--random", "--parquet", source, "--count", 3, "--output", self.root / "out.png")
        self.assertEqual((result["count"], len({item["source_id"] for item in result["items"]})), (3, 3))
        self.assertEqual([Path(item["output"]).name for item in result["items"]], ["out-001.png", "out-002.png", "out-003.png"])
        self.assertEqual(len({item["parameters"]["seed"] for item in result["items"]}), 3)
        for item, graph in zip(result["items"], self.comfy.graphs):
            seen = self.ok("inspect", item["output"])
            record = seen["record"]
            self.assertEqual((record["prompt"], record["seed"], record["source_id"]),
                             (item["prompt"], graph["7"]["inputs"]["seed"], item["source_id"]))
            self.assertEqual((record["model"], record["workflow"]), ("old.safetensors", "bypass"))
            self.assertEqual(item["metadata"]["provider_format"], "image/webp")
            self.assertNotIn(self.comfy.url, json.dumps(seen))
        first = result["items"][0]
        again = self.ok("generate", "--prompt", first["prompt"], "--seed", first["parameters"]["seed"], "--output", self.root / "r.png")
        self.assertEqual(self.comfy.graphs[0], self.comfy.graphs[-1])
        self.assertTrue(again["executed"])

    def test_failed_batch_keeps_and_reports_finished_images(self):
        from core.headless_generation_service import HeadlessGenerationService as Service
        real, calls = Service.execute_request, []

        def second_fails(service, request, *args, **kwargs):
            calls.append(request)
            if len(calls) == 2:
                raise RuntimeError("provider stopped")
            return real(service, request, *args, **kwargs)

        with patch.object(Service, "execute_request", second_fails):
            error = self.fails("batch_incomplete", "generate", "--prompt", "robot", "--count", 3, "--output", self.root / "b.png")
        self.assertEqual((error["details"]["failed_item"], len(error["details"]["items"]), len(calls)), (2, 1, 2))
        self.assertTrue((self.root / "b-001.png").is_file())
        self.assertFalse((self.root / "b-002.png").exists())

    def test_fixed_seed_of_the_app_is_used(self):
        settings = self.read("app_settings.json")
        settings["remote_web"]["remote_param_planes"]["COMFYUI"]["seed_fixed"] = True
        self.write("app_settings.json", settings)
        self.assertEqual(self.dry()["parameters"]["seed"], 77)

    # -- searches --------------------------------------------------------------
    def test_search_failures_say_why(self):
        import pandas as pd
        source = self.root / "posts.parquet"
        pd.DataFrame([{"id": 1, "general": "scenery, tree", "rating": "s"}]).to_parquet(source)
        for text in ("rating:e", "scenery, rating:g", "{rating:s|tree}"):
            self.fails("rating_in_query", "random", "--parquet", source, "--query", text)
        self.fails("missing_data", "random", "--parquet", self.root / "none.parquet")
        error = self.fails("no_matches", "random", "--parquet", source, "--query", "scenery")
        self.assertEqual(error["details"]["matches_in_other_ratings"]["s"], 1)
        error = self.fails("no_matches", "random", "--parquet", source, "--ratings", "gsqe", "--query", "notatagatall123")
        self.assertFalse(error["details"]["terms"][0]["is_a_tag"])
        found = self.ok("search", "scenery", "--parquet", source)
        self.assertEqual((found["total"], found["by_rating"]["s"], found["samples"][0]["id"]), (1, 1, "1"))

    def test_archive_search_applies_and_reports_the_apps_permanent_exclusion(self):
        import pandas as pd
        tags = self.data / "data" / "tags"
        tags.mkdir(parents=True)
        pd.DataFrame([{"id": 1, "general": "scenery, tree", "rating": "g"},
                      {"id": 2, "general": "scenery, unwanted", "rating": "g"}]).to_parquet(tags / "tags_00.parquet")
        self.write("remote_web_filter_state.json", {"exclude_permanent": "unwanted"})
        found = self.ok("search", "scenery")
        self.assertEqual((found["total"], found["dataset"]["permanent_exclude"]), (1, "unwanted"))
        self.assertEqual((found["dataset"]["cache"], self.ok("search", "scenery")["dataset"]["cache"]), ("miss", "hit"))
        self.assertEqual(self.ok("search", "scenery", "--no-permanent-exclude")["total"], 2)
        own = self.ok("search", "scenery", "--parquet", tags)
        self.assertEqual((own["total"], own["dataset"]["permanent_exclude_not_applied"]), (2, "unwanted"))

    def test_event_map_rows_go_through_the_prompt_pipeline(self):
        class Service:
            def status(self):
                return {"state": "ready"}

            def close(self):
                pass

            def sample(self, **kwargs):
                assert kwargs["pins"] == ["reading", "library"] and kwargs["ratings"] == ["g"]
                return {"pins": kwargs["pins"], "unknown_pins": [], "observed_posts": 9, "samples": [
                    {"tags": ["1girl", "reading", f"book{n}"], "partition": "g_1girl_solo"} for n in range(kwargs["n"])]}
        with patch("core.event_map.random_link.ensure_event_map_service", return_value=Service()):
            result = self.ok("random", "--pins", "reading, library", "--count", 2)
            self.ok("generate", "--random", "--pins", "reading, library", "--output", self.root / "pins.png")
        self.assertEqual(self.ok("inspect", self.root / "pins.png")["record"]["event_map_pins"], ["reading", "library"])
        self.assertEqual((result["matched_rows"], result["dataset"]["source"]), (9, "event_map"))
        for number, item in enumerate(result["items"]):
            self.assertIn("prefixmarker", item["prompt"])
            self.assertIn(f"book{number}", item["prompt"])

    def test_the_image_remembers_the_narrowing_conditions(self):
        from tools.test_agent_narrow import write_index
        index = self.root / "tiny" / "event_map.naiamap"
        write_index(index)
        with patch.dict(os.environ, {"NAIA_EVENT_MAP_INDEX": str(index)}):
            self.ok("generate", "--random", "--include", "*smile, *solo", "--exclude", "witch", "--output", self.root / "narrow.png")
        record = self.ok("inspect", self.root / "narrow.png")["record"]
        self.assertEqual((record["event_map_include"], record["event_map_exclude"]), (["*smile", "*solo"], ["witch"]))
        self.assertIn("smile", record["prompt"])

    def test_event_map_suggest_opens_the_dictionary_only_when_needed(self):
        class Service:
            def status(self):
                return {"state": "ready"}

            def close(self):
                pass

            def suggest(self, query, limit, kr_lookup=None):
                known = ["library"] if query == "library" else kr_lookup(query, limit) if kr_lookup else []
                return {"query": query, "items": [{"tag": name} for name in known]}
        with patch("core.event_map.random_link.ensure_event_map_service", return_value=Service()), \
                patch("core.agent_tags.prepare") as prepare, \
                patch("app.backend.server.event_map_routes._kr_lookup", return_value=lambda query, limit: ["book"]):
            self.assertEqual(self.ok("event-map", "suggest", "library")["items"], [{"tag": "library"}])
            prepare.assert_not_called()
            found = self.ok("event-map", "suggest", "library, 책, boook")["queries"]
        self.assertEqual([(row["query"], row["items"][0]["tag"]) for row in found],
                         [("library", "library"), ("책", "book"), ("boook", "book")])
        self.assertEqual(prepare.call_count, 2)

    def test_missing_event_map_asks_for_the_download(self):
        with patch.object(agent_profile, "_candidates", return_value=[self.data]):   # no other NAIA folder has it either
            error = self.fails("asset_setup_required", "event-map", "explore", "--pins", "reading")
        self.assertEqual(error["details"]["items"][0]["id"], "event_map")

    def test_json_requests_take_the_new_commands(self):
        for request in ({"command": "event-map", "action": "explore", "pins": []}, {"command": "random", "count": 0},
                        {"command": "random", "pins": ["a"], "query": "b"}):
            with patch("sys.stdin", io.StringIO(json.dumps(request))):
                self.fails("invalid_arguments", "run", "-")
        with patch("sys.stdin", io.StringIO(json.dumps({"command": "workflow", "action": "status", "mode": "COMFYUI"}))):
            self.assertEqual(self.ok("run", "-")["in_use"]["workflow"], "bypass")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    unittest.main()
