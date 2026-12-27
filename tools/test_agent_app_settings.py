"""The app's settings that shape a prompt (conditional rules, chunks, protected tags, automatic weights) work in the Agent CLI too.

No provider, no network: prompts are made and requests are built, nothing is sent.
"""
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import agent_cli, agent_profile

RULES = "(rain):main+=rulemarker\n(rain):neg+=dryness\n(rain):char:1+=wet hair"
POST = {"general": "1girl, solo, umbrella, rain, skirt, jacket, smile", "character": "", "copyright": "", "artist": "", "meta": "",
        "rating": "g", "id": 1}
MAIN = {"model": "NAID5F", "width": 832, "height": 1216, "steps": 23}


class AppSettings(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="naia-cli-settings-")
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.save = self.data / "save"
        env = patch.dict(os.environ, {"NAIA_USER_DATA_DIR": str(self.data), "NAIA_DISABLE_LEGACY_SAVE_FALLBACK": "1",
                                      "NAIA_CLI_NO_SERVER": "1", "NAIA_ELECTRON": "0"})
        env.start()
        self.addCleanup(env.stop)
        module = {"pre_prompt": "newest, $moods:cozy", "post_prompt": "postmarker",
                  "preprocessing_options": {"remove_clothes": True, "danbooru_auto_weight": True}}
        self.write("presets/NAI/mine.json", {"api_mode": "NAI", "module_settings": module, "main_settings": MAIN})
        self.write("presets/last_used_preset.json", {"NAI": "mine"})
        self.write("PromptEngineeringModule_NAI.json", {"NAI": module})
        self.write("app_settings.json", {"remote_web": {
            "version": 2, "api_mode": "NAI", "remote_param_planes": {"NAI": MAIN},
            "prompt_planes": {"NAI": {"prompt": "", "negative_prompt": "lowres"}}}})
        self.rules(True)
        self.write("pp_category_filters.json", {"schema_version": 1, "categories": {
            "remove_clothes": {"exclude": ["skirt"], "include": [], "hide": ["umbrella"]}}})
        self.write("danbooru_auto_weight_user.json", {"magnitude": 7, "vibration_on": False, "chaos_on": False})
        self.write("e621_boost_user.json", {"weight": 0.5})
        self.write("instant_wildcard/moods.json", {"cozy": "chunkmarker"})

    def write(self, name, value):
        path = self.save / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def rules(self, enabled):
        self.write("PromptListModifierModule_NAI.json", {"NAI": {"enabled": enabled, "rules": RULES, "precedence_schema": 1}})

    def args(self, *words, people=("girl, hat",)):
        args = agent_cli.parser().parse_args(["--user-data", str(self.data), "--mode", "NAI", *words])
        args.ratings = "g"
        args.characters = [{"prompt": text, "negative": "", "position": {"x": .2 + .3 * at, "y": .5}} for at, text in enumerate(people)]
        return args

    def in_cli(self, args, work):
        with redirect_stdout(io.StringIO()), agent_cli.isolated_session(args, []) as (context, _):
            random.seed(5)
            return work(context)

    def composed(self, args):
        return self.in_cli(args, lambda context: agent_cli.compose_row(context, args, {**MAIN, **agent_cli.character_values(args.characters)}, dict(POST)))

    def request(self, args, result):
        from core.headless_generation_service import HeadlessGenerationService
        def work(context):
            made = result or agent_cli.compose_row(context, args, {**MAIN, **agent_cli.character_values(args.characters)}, dict(POST))
            service, kept = HeadlessGenerationService(context), []
            real = service.enqueue_remote_request
            service.enqueue_remote_request = lambda *a, **k: kept.append(real(*a, **k)) or kept[-1]
            context.secure_token_manager.save_token("nai_token", "not-a-real-token")
            out = agent_cli.generate_one(context, service, args, {**made, "preset": "mine"}, agent_cli.overrides(args), None, 0, {}, [])
            return out, kept[0].request
        return self.in_cli(args, work)

    def test_the_same_prompt_as_in_the_app(self):
        from core.headless_generation_service import HeadlessGenerationService
        from core.headless_random_prompt_service import HeadlessRandomPromptService
        from core.headless_token_store import InMemoryTokenManager
        from core.runtime_paths import resolve_runtime_paths
        from core.web_session_context import WebSessionContext
        before = {path: path.read_bytes() for path in self.save.rglob("*.json")}
        args = self.args("random", "--scene", "x")
        ours = self.composed(args)
        self.assertEqual(before, {path: path.read_bytes() for path in self.save.rglob("*.json")})
        with redirect_stdout(io.StringIO()):
            app = WebSessionContext(runtime_paths=resolve_runtime_paths(), token_manager=InMemoryTokenManager({}))
            app.set_api_mode("NAI")
            random.seed(5)
            result = HeadlessRandomPromptService(app).generate_from_source_row(dict(POST), active_ratings={"g"}, source="event_map", overrides={
                **MAIN, "characters": ["girl, hat"], "uc": [""], "auto_generate": False, "prompt_fixed": False, "wildcard_standalone": False})
            negative = HeadlessGenerationService(app).merge_conditional_negative(app.negative_prompt_text, result.prompt_run_id)
        self.assertEqual((ours["prompt"], ours["negative_prompt"]), (result.prompt, negative))
        for word in ("chunkmarker", "rulemarker", "skirt"):
            self.assertIn(word, ours["prompt"])
        for word in ("$moods", "umbrella", "jacket"):
            self.assertNotIn(word, ours["prompt"])
        self.assertEqual(ours["negative_prompt"], "lowres, dryness")

    def test_weights_use_the_users_values(self):
        from core import prompt_engineering_settings as settings
        got = self.in_cli(self.args("random", "--scene", "x"), lambda context: (
            settings.load_danbooru_weight_settings(save_root=context.runtime_paths.save_dir)["magnitude"],
            settings.load_e621_settings(save_root=context.runtime_paths.save_dir)["weight"]))
        self.assertEqual(got, (7, 0.5))

    def test_rules_reach_the_characters_that_are_sent(self):
        out, request = self.request(self.args("generate", "--scene", "x", "--dry-run"), None)
        self.assertEqual(request.params["characters"], ["girl, hat, wet hair"])
        self.assertEqual(out["characters"][0]["prompt"], "girl, hat, wet hair")
        self.assertEqual(out["negative_prompt"], "lowres, dryness")

    def test_a_switched_off_character_takes_its_place_along(self):
        args = self.args("generate", "--scene", "x", "--dry-run", people=("one", "two", "three"))
        slots = [{"prompt": row["prompt"], "uc": "", "active": row["prompt"] != "two"} for row in args.characters]
        from types import SimpleNamespace
        context = SimpleNamespace(current_prompt_context=SimpleNamespace(metadata={
            "conditional_character_overrides": {}, "_conditional_character_slots": slots}))
        rows = agent_cli.ruled_characters(context, args)["characters"]
        self.assertEqual([(row["prompt"], row["position"]["x"]) for row in rows], [("one", .2), ("three", .8)])

    def test_rules_that_are_off_do_nothing(self):
        self.rules(False)
        ours = self.composed(self.args("random", "--scene", "x"))
        self.assertNotIn("rulemarker", ours["prompt"])
        self.assertEqual(ours["negative_prompt"], "lowres")
        self.assertNotIn("characters", ours)

    def test_a_past_picture_is_not_changed_by_the_rules(self):
        plain = {"prompt": "rain, tree", "negative_prompt": "old"}
        args = self.args("generate", "--prompt", "rain, tree", "--dry-run", people=())
        self.assertEqual(self.request(args, plain)[1].params["negative_prompt"], "old, dryness")   # typed: as in the app
        args.like_values = {"model": "NAID5F"}
        self.assertEqual(self.request(args, plain)[1].params["negative_prompt"], "old")

    def test_a_later_folder_wins_and_chunks_stay_together(self):
        old = self.data / "old"
        for name in ("e621_boost_user.json", "PromptListModifierModule_WEBUI.json", "instant_wildcard/gone.json"):
            (old / name).parent.mkdir(parents=True, exist_ok=True)
            (old / name).write_text("{}", encoding="utf-8")
        places = {place.as_posix(): file for file, place in agent_profile.prompt_files([old, self.save])}
        self.assertEqual(places["e621_boost_user.json"].parent, self.save)
        self.assertEqual(places["PromptListModifierModule_WEBUI.json"].parent, old)
        self.assertNotIn("instant_wildcard/gone.json", places)
        self.assertIn("instant_wildcard/moods.json", places)


if __name__ == "__main__":
    unittest.main()
