"""Rnd Res and Auto Res in the Agent CLI: the same sizes and the same order as the app's own one-press generation.

No provider, no network: requests are only built (--dry-run).
"""
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import agent_cli, agent_size

MAIN = {"model": "NAID5F", "width": 832, "height": 1216, "steps": 23}
OWN = ["1024 x 1024", "1216 x 832", "768 x 1344", "640 x 1536", "1536 x 640"]


class Sizes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="naia-cli-size-")
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.save = self.data / "save"
        env = patch.dict(os.environ, {"NAIA_USER_DATA_DIR": str(self.data), "NAIA_DISABLE_LEGACY_SAVE_FALLBACK": "1",
                                      "NAIA_CLI_NO_SERVER": "1", "NAIA_CLI_NO_BROWSER": "1", "NAIA_ELECTRON": "0",
                                      "NAIA_CLI_TEST_TOKEN": "not-a-real-token-123456"})
        env.start()
        self.addCleanup(env.stop)
        module = {"pre_prompt": "newest", "post_prompt": ""}
        self.write("presets/NAI/mine.json", {"api_mode": "NAI", "module_settings": module, "main_settings": MAIN})
        self.write("presets/last_used_preset.json", {"NAI": "mine"})
        self.write("PromptEngineeringModule_NAI.json", {"NAI": module})
        self.write("resolutions.json", {"NAI": OWN})
        self.switches()
        self.posts = self.data / "posts.parquet"
        self.shape(1500, 1000)

    def write(self, name, value):
        path = self.save / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def switches(self, **on):
        self.write("app_settings.json", {"remote_web": {
            "version": 2, "api_mode": "NAI", "remote_param_planes": {"NAI": {**MAIN, **on}},
            "prompt_planes": {"NAI": {"prompt": "", "negative_prompt": "lowres"}}}})

    def shape(self, *size):
        pd.DataFrame([{"id": at, "general": "1girl, solo, rain", "character": "", "copyright": "", "artist": "", "meta": "", "rating": "g",
                       **(dict(zip(("image_width", "image_height"), size)))} for at in (1, 2, 3)]).to_parquet(self.posts)

    def call(self, *words, source=None):
        out = io.StringIO()
        source = source or ("--random", "--parquet", str(self.posts), "--ratings", "g")
        with redirect_stdout(out):
            code = agent_cli.main(["--credential-env", "NAIA_CLI_TEST_TOKEN", "--user-data", str(self.data), "--mode", "NAI", "generate", *source, "--dry-run", *words])
        return code, json.loads(out.getvalue())

    def sizes(self, *words, source=None):
        code, body = self.call(*words, source=source)
        self.assertEqual(code, 0, body)
        data = body["result"]
        items = data.get("items") or [data]
        self.items = items
        return [(row["parameters"]["width"], row["parameters"]["height"]) for row in items]

    def test_both_off_is_the_presets_size(self):
        self.assertEqual(self.sizes(), [(832, 1216)])
        self.assertNotIn("size_from", self.items[0])

    def test_auto_res_takes_the_shape_of_the_post(self):
        self.switches(auto_fit_resolution=True)
        self.assertEqual(self.sizes(), [(1216, 832)])
        self.assertIn("Auto Res", self.items[0]["size_from"])

    def test_auto_res_without_a_size_says_so(self):
        self.shape()
        self.switches(auto_fit_resolution=True)
        self.assertEqual(self.sizes(), [(832, 1216)])
        self.assertIn("not known", self.items[0]["size_from"])

    def test_auto_res_takes_posts_with_a_size_first(self):
        from types import SimpleNamespace
        from core import agent_compose
        tags = ", ".join(f"tag{at}" for at in range(14))
        posts = [pd.DataFrame([{"id": at, "general": tags, "rating": "g", "image_width": at % 2 * 1000, "image_height": at % 2 * 1500}]) for at in range(6)]
        matches = SimpleNamespace(total=6, row=posts.__getitem__, pick=lambda _, count: list(range(count)))
        for sized, widths in ((True, ["1000"] * 3), (False, ["0", "1000", "0"])):
            args = SimpleNamespace(count=3, ratings="g", scene="", sized_posts=sized)
            with patch("core.agent_tags.prepare"), patch.object(agent_compose.agent_explore, "_tag_posts", return_value={}), \
                    patch.object(agent_compose, "_wishes", return_value=([], [], [])), \
                    patch.object(agent_compose.agent_explore, "match_archive", return_value=(matches, {}, None)):
                rows, *_ = agent_compose._from_archive(None, SimpleNamespace(project_root=ROOT), args, [])
            self.assertEqual([row["image_width"] for row in rows], widths)

    def test_rnd_res_draws_from_the_users_list_and_goes_first(self):
        self.switches(random_resolution=True, auto_fit_resolution=True)
        got = self.sizes("--count", "12", "--random-seed", "3")
        own = {tuple(int(part) for part in label.split(" x ")) for label in OWN}
        self.assertLessEqual(set(got), own)
        self.assertGreater(len(set(got)), 1)
        self.assertEqual(self.sizes("--count", "12", "--random-seed", "3"), got)

    def test_the_size_that_was_shown_is_the_one_that_is_made(self):
        from types import SimpleNamespace
        kept = {}
        session = SimpleNamespace(data=kept, get=lambda *_: None)
        def asked(*words):
            args = agent_cli.parser().parse_args(["--mode", "NAI", "generate", "--prompt", *words])
            args.sized_posts = False
            return args
        seed, key, _ = agent_cli.draw_seed(session, asked("a tree", "--dry-run"))
        import time
        kept["shown"] = {"key": key, "seed": seed, "time": time.time()}
        self.assertEqual(agent_cli.draw_seed(session, asked("a tree"))[0], seed)
        self.assertNotEqual(agent_cli.draw_seed(session, asked("a house"))[0], seed)

    def test_an_exact_prompt_has_a_random_size_too(self):
        self.switches(random_resolution=True)
        exact = ("--prompt", "a tree")
        self.assertIn(f"{self.sizes(source=exact)[0][0]} x", " ".join(OWN))
        self.assertIn("Rnd Res", self.items[0]["size_from"])

    def test_what_the_call_says_wins(self):
        self.switches(random_resolution=True)
        self.assertEqual(self.sizes("--width", "1024", "--height", "1024"), [(1024, 1024)])
        self.assertEqual(self.sizes("--size", "preset"), [(832, 1216)])
        self.assertEqual(self.sizes("--size", "post"), [(1216, 832)])
        self.assertNotEqual(self.call("--size", "random", "--width", "1024")[0], 0)

    def test_the_prompt_does_not_depend_on_the_switch(self):
        self.sizes("--random-seed", "4")
        plain = self.items[0]["prompt"]
        self.sizes("--random-seed", "4", "--size", "random")
        self.assertEqual(self.items[0]["prompt"], plain)

    def test_a_mix_of_artists_is_compared_on_one_size(self):
        self.switches(random_resolution=True)
        got, real = [], agent_cli.generate_one
        def spy(context, service, args, result, params, *more):
            got.append((params["width"], params["height"]))
            return real(context, service, args, result, params, *more)
        with patch.object(agent_cli, "generate_one", spy):
            code, body = self.call("--artists", "wlop", "--artists", "ask (askzy)", "--artists", "none", "--artists", "preset")
        self.assertEqual(code, 0, body)
        self.assertEqual(len(got), 4)
        self.assertEqual(len(set(got)), 1)
        self.assertIn("Rnd Res", body["result"]["size_from"])

    def test_setup_says_how_the_size_is_chosen(self):
        for switches, said in (({}, None), ({"auto_fit_resolution": True}, "Auto Res"), ({"random_resolution": True, "auto_fit_resolution": True}, "Rnd Res")):
            self.switches(**switches)
            out = io.StringIO()
            with redirect_stdout(out):
                agent_cli.main(["--credential-env", "NAIA_CLI_TEST_TOKEN", "--user-data", str(self.data), "--mode", "NAI", "setup"])
            body = json.loads(out.getvalue())
            self.assertEqual(body["result"]["settings"].get("size_from"), said, body)

    def test_random_and_generate_draw_the_same_and_a_width_changes_nothing(self):
        from types import SimpleNamespace
        source = SimpleNamespace(save_dir=self.save)
        for switches, sized in (({}, False), ({"auto_fit_resolution": True}, True), ({"random_resolution": True, "auto_fit_resolution": True}, False)):
            self.switches(**switches)
            for words in (("random",), ("generate",), ("generate", "--width", "1024")):
                args = agent_cli.parser().parse_args(["--mode", "NAI", *words, "--scene", "x"])
                agent_size.settle(source, args)
                self.assertEqual(args.sized_posts, sized, words)
                self.assertEqual(args.size_way == "", words != ("generate",))

    def test_the_same_sizes_as_in_the_app(self):
        from app.backend.server import generation_runner
        cases = [("NAI", {}), ("NAI", {"nai_resolution_preset_enabled": True, "nai_resolution_preset": "large"}),
                 ("COMFYUI", {"resolution_preset_enabled": True, "resolution_preset": "hd"}), ("COMFYUI", {}), ("WEBUI", {"resolution_preset_enabled": True})]
        args = agent_cli.parser().parse_args(["--user-data", str(self.data), "--mode", "NAI", "random"])
        with redirect_stdout(io.StringIO()), agent_cli.isolated_session(args, []) as (context, _):
            for mode, values in cases:
                context.set_api_mode(mode)
                context.remote_params.update({"random_resolution": True, "resolution_preset_enabled": False, "nai_resolution_preset_enabled": False, **values})
                with patch.object(generation_runner.random, "choice", side_effect=lambda labels: seen.append(tuple(labels)) or labels[0]):
                    seen = []
                    generation_runner._reroll_random_resolution(context, {"api_mode": mode})
                self.assertEqual(agent_size.labels(context, mode), seen[0], (mode, values))
            self.assertEqual(agent_size.labels(context, "NAI"), tuple(OWN))


if __name__ == "__main__":
    unittest.main()
