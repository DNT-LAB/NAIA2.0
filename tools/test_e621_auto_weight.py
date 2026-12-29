"""Offline checks for Prompt Engineering, e621 suggestions and Auto-Weight together."""
from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import random
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import danbooru_weight_reroll as reroll
from core import e621_boost_v2 as engine
from core.e621_boost_pack_format import ATTIRE_SCORE_FACTOR
from core.headless_prompt_boost_service import (
    _LEGACY_ATTIRE_NSFW, _has_ribbon_source, _ribbon_tag, get_headless_prompt_boost_service,
    is_color_or_pattern,
)
from core.prompt_context import PromptContext
from core.prompt_engineering_runtime import PromptEngineeringHeadlessPostHook
from core.prompt_processor import PromptProcessor


class CombinedBoostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack = engine.E621BoostV2(ROOT / "data")

    def setUp(self):
        self.app = SimpleNamespace(main_window=None, filter_data_manager=None, _pp_category_filter_cache={},
                                   current_api_mode="COMFYUI", publish=lambda *args: None)
        self.hook = PromptEngineeringHeadlessPostHook(self.app)
        self.svc = get_headless_prompt_boost_service(self.app)
        self.svc._e621_v2 = self.pack
        self.svc._refresh_e621_settings = self.svc._refresh_danbooru_settings = lambda: None
        self.svc._e621_settings = dict(engine="v2", max_e621=5, mode="confused", weight=.85)
        self.svc._danbooru_weight_settings = dict(
            design="new", step=.1, group_equal=True, assoc_on=True, shuffle_on=True,
            shuffle_on_generate=True, chaos_on=True, reroll_on_generate=True,
        )

    def run_hook(self, tags, *, auto=True, hide="", prefix="", wc=False, **options):
        self.app.session_p_eng_override = {
            "pre_prompt": prefix, "auto_hide": hide,
            "preprocessing_options": dict(options, e621_auto_boost=True, danbooru_auto_weight=auto),
        }
        ctx = PromptContext({"rating": "g"}, {"api_mode": self.app.current_api_mode, "wildcard_standalone": wc},
                            main_tags=list(tags))
        fixed = SimpleNamespace(Random=lambda seed=None: random.Random(17 if seed is None else seed))
        with redirect_stdout(StringIO()), patch.object(engine, "random", fixed), \
                patch("core.danbooru_weight_post.random", random.Random(13)):
            self.hook.execute_pipeline_hook(ctx)
            if wc:
                self.svc._execute_e621_after_wildcard(ctx)
            if auto:
                self.svc._execute_danbooru_weight_after_wildcard(ctx)
        info = ctx.metadata["e621_debug_info"]
        self.assertNotIn("error", info)
        self.assertNotIn("error", self.pack._debug)
        self.assertIs(info["results"], ctx.metadata["e621_boost_tags"])
        return ctx, info

    def test_only_surviving_original_tags_supply_evidence(self):
        self.app.filter_data_manager = SimpleNamespace(characteristic_list=["hair bow"], _meta_set=set())

        def vary(tags, *args):
            tags.remove("hair ribbon")
            tags.append("neck ribbon")

        tags = ["hair bow", "hair ribbon", "bowtie", "book", "open book", "hair ornament", "reading"]
        with patch.object(self.hook, "_vary_main_tags", side_effect=vary):
            _, info = self.run_hook(tags, prefix="solo", hide="bowtie",
                                    remove_character_features=True, tag_implication_compression=True)
        self.assertEqual(info["input_tags"], ["solo", "open book", "hair ornament", "reading"])
        self.assertFalse(any(_ribbon_tag(r["tag"]) for r in info["results"]))

    def test_only_explicit_positive_ribbons(self):
        for text in ("hair ornament", "teapot", "gift box", "cello", "rainbow", "elbow gloves",
                     "bow (weapon)", "holding bow (music)", r"holding bow \(weapon\)", "archery bow",
                     "amos' bow (genshin impact)", "violin bow", "no hair bow", "-1::hair bow ::",
                     "(hair ribbon:0)", "0::hair_ribbon, bowtie ::"):
            with self.subTest(text=text):
                self.assertFalse(_has_ribbon_source([text]))
                _, info = self.run_hook(["hair ornament", text], auto=False)
                self.assertFalse(any(_ribbon_tag(r["tag"]) for r in info["results"]))
        for tag in ("hair bow", "ribbon", "bowtie", "holding bow (ornament)", "(hair_ribbon:1.1)",
                    "1.2::neck ribbon ::"):
            self.assertTrue(_has_ribbon_source([tag]))
        self.assertFalse(_ribbon_tag("bow_(stringed_instrument)"))
        for wc in (False, True):
            _, info = self.run_hook(["hair ornament", "hair bow"], hide="hair bow", wc=wc)
            self.assertFalse(any(_ribbon_tag(r["tag"]) for r in info["results"]))
            _, info = self.run_hook(["hair ornament"], prefix="hair ribbon", wc=wc)
            self.assertTrue(any(_ribbon_tag(r["tag"]) for r in info["results"]))
        for mode in ("stable", "confused"):
            self.svc._e621_settings.update(mode=mode, max_e621=1)
            _, info = self.run_hook(["hair ornament", "reading", "book"])
            self.assertEqual([r["tag"] for r in info["results"]], ["reading book"])

    def test_attire_priority_is_per_source_and_applied_once(self):
        from core.event_map.attire import attire_classifier
        from data import e621_boost_static as legacy
        from tools import build_e621_boost_pack as builder

        exempt = builder.nsfw_targets()
        legacy_exceptions = {tag for src, targets in legacy._BOOST_MAP.items() if attire_classifier().is_attire(src)
                             for tag, _, cat in targets if cat in legacy._SAFE_CATEGORIES and tag in exempt}
        self.assertEqual(legacy_exceptions, _LEGACY_ATTIRE_NSFW)

        # Both sources point to the same targets. Only the ordinary
        # contribution from the accessory should change.
        sample = SimpleNamespace(meta={}, dan_tags=["hair ornament", "reading"],
                                 e_tags=["bow_ribbon", "capelet_only"],
                                 b=[[(0, 1.), (1, .75)], [(0, 1.), (1, .75)]])
        with patch.object(builder, "nsfw_targets", return_value=exempt):
            builder.apply_attire_priority(sample)
        self.assertEqual(sample.b, [[(1, .75), (0, ATTIRE_SCORE_FACTOR)], [(0, 1.), (1, .75)]])
        with self.assertRaises(ValueError):
            builder.apply_attire_priority(sample)
        self.run_hook(["hair ornament", "hair bow"])
        self.assertEqual(self.pack.meta["attire_score_factor"], ATTIRE_SCORE_FACTOR)

    def test_shuffle_grouping_and_reroll_keep_actual_boost_tail(self):
        tags = ["solo", "black nails", "striped shirt", "reading", "book", "holding flower", "red rose"]
        for mode in ("NAI", "COMFYUI", "WEBUI"):
            self.app.current_api_mode = mode
            for weight in (0, .85, 1.15):
                with self.subTest(mode=mode, weight=weight):
                    self.svc._e621_settings["weight"] = weight
                    _, plain = self.run_hook(tags, auto=False)
                    with patch.object(self.pack, "recommend", wraps=self.pack.recommend) as recommend:
                        ctx, info = self.run_hook(tags)
                    self.assertEqual(recommend.call_args.kwargs["present"], tags)
                    self.assertEqual(info["results"], plain["results"])
                    self.assertEqual(info["input_tags"], tags)
                    self.assertTrue(ctx.metadata["_danbooru_weight_final_records"])
                    report = ctx.metadata["danbooru_weight_report"]["tags"]
                    self.assertEqual([row["tag"] for row in report], tags)
                    expected = [r["tag"] for r in info["results"]]
                    self.assertIn("reading book", expected)
                    self.assertFalse(any(map(is_color_or_pattern, expected)))
                    if weight:
                        expected[0] = (f"{weight}::" if mode == "NAI" else "(") + expected[0]
                        expected[-1] += " ::" if mode == "NAI" else f":{weight})"
                    self.assertEqual(ctx.main_tags[-len(expected):], expected)
                    processor = PromptProcessor.__new__(PromptProcessor)
                    processor.app_context = self.app
                    ctx.metadata["prompt_run_id"] = "combined"
                    with redirect_stdout(StringIO()):
                        prompt = processor._step_final_format(ctx)
                    reroll.install_random_prompt(self.app, ctx, prompt)
                    for seed in (7, 42):
                        params = dict(input=self.app.prompt_text, api_mode=mode, prompt_run_id="combined")
                        self.assertTrue(reroll.reroll(self.app, params, random.Random(seed)))
                        self.assertTrue(params["input"].rstrip(" ,\n").endswith(", ".join(expected)))

    def test_legacy_and_missing_pack_filter_before_limits(self):
        rows = [("bow_ribbon", 5., "Effects", "hair ornament"), ("blue_shirt", 4., "Effects", "shirt"),
                ("apparel", 1., "Effects", "shirt"), ("activity", .9, "Effects", "reading"),
                ("exempt", .8, "NSFW", "shirt"), ("shorts_down", .75, "Actions", "shorts")]
        self.svc._e621_recommend = lambda *args, **kwargs: rows
        self.svc._e621_settings.update(engine="legacy", weight=0)
        _, info = self.run_hook(["hair ornament", "reading", "shirt"], auto=False)
        self.assertEqual([(r["tag"], r["score"]) for r in info["results"]],
                         [("activity", .9), ("exempt", .8), ("shorts_down", .75),
                          ("apparel", ATTIRE_SCORE_FACTOR)])
        self.svc._e621_settings.update(engine="v2", max_e621=1)
        self.svc._e621_v2 = engine.E621BoostV2(ROOT / "data" / "missing-weight-test.pack")
        ctx, info = self.run_hook(["hair ornament", "reading", "shirt"])
        self.assertEqual(info["engine"], "legacy_fallback")
        self.assertEqual(ctx.main_tags[-1], "activity")


if __name__ == "__main__":
    unittest.main()
