"""generate/random --scene: the agent names a scene and characters, NAIA writes the prompt (core.agent_compose).

A tiny real event map, the bundled character data, no archive and no engine."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import test_agent_narrow as tiny  # noqa: E402
from core import agent_compose, agent_mcp  # noqa: E402

NAMES = ["1girl", "solo", "1boy", "2girls", "library", "book", "reading", "swimsuit", "dress", "black hair", "hair ornament", "holding hat",
         "large breasts", "smile", "beach", "umbrella", "rain", "glasses", "alternate costume", "open mouth"]
PARTS = ["g_1girl_solo", "g_2girls", "e_1girl_solo"]


def post(part, *names):
    return part, sorted(NAMES.index(name) for name in names)


POSTS = [post(0, "1girl", "solo", "library", "book", "reading", "black hair", "hair ornament", "holding hat", "large breasts", "smile", "glasses",
              "alternate costume", "open mouth"),
         post(0, "1girl", "solo", "beach", "dress", "smile"), post(1, "2girls", "library", "black hair", "smile"),
         post(2, "1girl", "solo", "umbrella", "rain"), post(0, "1girl", "solo", "rain", "smile")]


class Scene(tiny.Narrow):
    def setUp(self):
        for name, value in (("NAMES", NAMES), ("PARTS", PARTS), ("POSTS", POSTS)):
            change = patch.object(tiny, name, value)
            change.start()
            self.addCleanup(change.stop)
        super().setUp()
        for change in (patch.object(agent_compose, "ENOUGH", 1), patch.dict(os.environ, {"NAIA_CLI_NO_BROWSER": "1"}),
                       # only this profile's data, not that of another NAIA folder on the PC
                       patch("core.agent_profile.data_folders", side_effect=lambda source, *rest, **more: [(source.data_dir, "profile")])):
            change.start()
            self.addCleanup(change.stop)

    def body(self, result):
        """The part of the prompt that comes from the post."""
        text = result["prompt"].split("#랜덤프롬프트")[-1].split("\n\n")[0]
        return [tag.strip() for tag in text.split(",") if tag.strip()]

    def scene(self, scene, *people, more=(), command=("random",)):
        words = [word for name in people for word in ("--character", name)]
        return self.ok("--mode", "NAI", *command, "--scene", scene, *words, *more)

    def test_a_named_character_gets_its_looks_and_the_post_loses_its_own(self):
        result = self.scene("library, reading", "Flandre Scarlet")
        person = result["cast"][0]
        self.assertEqual((person["name"], person["in"]), ("flandre scarlet", "its own character prompt, sent beside `prompt`"))
        self.assertIn("blonde hair", person["prompt"])
        tags = self.body(result)
        for foreign in ("black hair", "hair ornament", "holding hat", "large breasts", "glasses", "alternate costume"):
            self.assertNotIn(foreign, tags)
        for kept in ("library", "reading", "smile", "open mouth", "solo"):
            self.assertIn(kept, tags)
        self.assertIn("black hair", result["made_from"]["looks_taken_out"])
        self.assertNotIn("flandre scarlet", result["prompt"])

    def test_without_a_character_the_person_of_the_post_stays(self):
        self.assertIn("black hair", self.body(self.scene("library, reading")))
        self.assertIn("black hair", self.body(self.scene("library, reading", "girl")), "\"girl\" names nobody")

    def test_a_named_character_wins_over_looks_protected_in_the_app(self):
        rows = {"remove_character_features": {"exclude": ["Black_Hair"], "include": [], "hide": []}}
        with patch("core.prompt_engineering_settings.load_category_filter_overrides", return_value=rows):
            result = self.scene("library, reading", "Flandre Scarlet")
        self.assertNotIn("black hair", self.body(result))
        self.assertIn("black hair", result["made_from"]["looks_taken_out"])

    def test_the_colours_of_the_clothes_go_with_the_looks(self):
        for tag in ("red bow", "white gloves", "blue dress", "black thighhighs"):
            self.assertTrue(agent_compose.is_worn_colour(tag), tag)
        for tag in ("dress", "gloves", "collared shirt", "armored dress", "striped shirt", "blue sky", "white background", "red flower", "greyscale"):
            self.assertFalse(agent_compose.is_worn_colour(tag), tag)
        names, body = [*NAMES, "blue dress", "blue sky"], ("1girl", "solo", "beach", "dress", "smile", "blue dress", "blue sky")
        with patch.object(tiny, "NAMES", names), patch.object(tiny, "POSTS", [(0, sorted(map(names.index, body)))]):
            super().setUp()
            named, nobody = self.body(self.scene("beach", "rumia")), self.body(self.scene("beach"))
            wished = self.body(self.scene("beach, blue dress", "rumia"))
        self.assertNotIn("blue dress", named)
        for tag in ("dress", "blue sky"):
            self.assertIn(tag, named)
        self.assertIn("blue dress", nobody)
        self.assertIn("blue dress", wished)

    def test_a_look_the_user_asked_for_is_kept(self):
        result = self.scene("library, glasses", "rumia")
        self.assertIn("glasses", self.body(result))
        self.assertNotIn("glasses", result["made_from"]["looks_taken_out"])

    def test_names_in_the_scene_become_characters(self):
        result = self.scene("flandre scarlet, rumia, library, touhou")
        self.assertEqual([row["name"] for row in result["cast"]], ["flandre scarlet", "rumia"])
        self.assertIn("2girls", result["made_from"]["posts_have"])
        self.assertNotIn("rumia", result["prompt"])

    def test_draft_people_are_hard_conditions_even_when_rare(self):
        with patch.object(agent_compose, "ENOUGH", 12):
            made = self.scene("library", "rumia", "flandre scarlet", more=("--count", "3"))
        self.assertEqual((made["made_from"]["persons"], made["matched_rows"]), (["2girls"], 1))
        for row in made["items"]:
            self.assertIn("2girls", row["prompt"])
            self.assertNotIn("solo", row["prompt"])
        named = self.scene("library", "girl, black hair", "boy, brown hair")
        self.assertEqual(named["made_from"]["source"], "as written")
        self.assertIn("1boy", named["prompt"])
        self.assertIn("1girl", named["prompt"])

    def test_comparing_searches_keeps_draft_people_and_full_counts(self):
        cases = [{"scene": "library", "people": 1}, "library, 두 사람", "library, reading, 두 사람"]
        found = self.ok("explore", "--cases", json.dumps(cases))["cases"]
        self.assertEqual([row["exact_posts"] for row in found], [1, 1, 0])
        self.assertEqual([row["persons"] for row in found], [["1girl_solo"], ["2girls"], ["2girls"]])
        self.assertEqual(found[-1]["not_counted"], ["reading"])
        self.assertEqual(found[-1]["posts"], 1)
        self.fails("people_conflict", "random", "--scene", "", "--from", found[0]["result"], "--people", 2)
        self.assertEqual(self.ok("random", "--scene", "", "--from", found[1]["result"])["made_from"]["persons"], ["2girls"])
        self.fails("people_conflict", "explore", "--from", found[0]["result"], "--persons", "2girls")
        self.fails("people_conflict", "random", "--scene", "1girl, 1boy", "--no-post", "--people", 1)
        self.assertIn("two people", self.ok("random", "--scene", "", "--from", found[1]["result"], "--no-post")["prompt"])
        self.assertIsNone(self.ok("explore", "library, an entirely invented description")["exact_posts"])

    def test_counted_draft_filters_three_to_five_across_search_and_draw(self):
        data = self.data.parent / "groups"
        names = ["1girl", "solo", "1boy", "library", "2girls", "3girls", "4girls", "5girls", "multiple girls", "multiple boys"]
        posts = [(0, [0, 1, 3]), (1, [2, 3, 4, 8]), (2, [3, 5, 8]), (2, [3, 6, 8]), (2, [3, 7, 8]),
                 (2, [3, 5, 8, 9]), (3, [3, 5, 8])]
        with patch.object(tiny, "NAMES", names), patch.object(tiny, "POSTS", posts), patch.object(
                tiny, "PARTS", ["g_1girl_solo", "g_1boy_multiple_girls", "g_multiple_girls", "s_multiple_girls"]):
            tiny.write_index(data / "data" / "event_map" / "event_map.naiamap")
        self.data = data
        three = self.ok("explore", "library, 세 사람")
        self.assertEqual((three["people"], three["posts"], three["posts_by_rating"]["s"]), (3, 2, 1))
        self.assertEqual(self.ok("explore", "library", "--people", 4)["posts"], 1)
        self.assertEqual(self.ok("explore", "library", "--people", 5)["posts"], 1)
        self.assertEqual(self.ok("explore", "1boy", "--from", three["result"])["posts"], 1)
        drawn = self.ok("random", "--from", three["result"], "--count", 2)
        self.assertEqual(drawn["made_from"]["people"], 3)
        self.assertEqual(sum("3girls" in row["prompt"] for row in drawn["items"]), 1)
        self.assertEqual(sum("2girls" in row["prompt"] and "1boy" in row["prompt"] for row in drawn["items"]), 1)

    def test_draft_alias_keeps_the_setup_page_value(self):
        self.assertEqual(self.ok("options", "set", "prompt_from", "draft")["options"]["prompt_from"], "event-map")
        self.assertEqual(self.scene("library")["made_from"]["method"], "draft")
        self.assertEqual(self.ok("explore", "library, 한 사람")["persons"], ["1girl_solo"])
        rows = self.ok("explore", "library", "--cases", '[{"persons":1},{"persons":["2girls"]}]')["cases"]
        self.assertEqual([r["persons"] for r in rows], [["1girl_solo"], ["2girls"]])

    def test_mcp_preset_survives_next_prompt_but_not_a_one_off_or_failure(self):
        directory = self.data / "save" / "presets" / "NAI"
        directory.mkdir(parents=True)
        for name in ("ink", "wash"):
            (directory / (name + ".json")).write_text(json.dumps({"api_mode": "NAI", "main_settings": {"model": "NAID5F"},
                "module_settings": {"pre_prompt": name + ", "}}), encoding="utf-8")

        def words(tool="random_prompt", **given):
            return ["--mode", "NAI", *agent_mcp.command(tool, {"scene": "library", **given}, self.data)]

        with patch.dict(os.environ, {"NAIA_CLI_TEST_TOKEN": "mock-only"}):
            preview = self.ok("--credential-env", "NAIA_CLI_TEST_TOKEN", *words("generate", dry_run=True, preset="ink"))
        self.assertTrue(preview["preset_remembered"])
        self.assertEqual(self.ok(*words(preset="wash", preset_once=True))["preset"], "wash")
        self.fails("preset_not_found", *words(preset="missing"))
        self.assertEqual(self.ok("session")["presets"], {"NAI": "ink"})
        again = self.ok(*words(count=2))
        self.assertEqual(again["preset"], "ink")
        self.assertTrue(all("ink," in row["prompt"] for row in again["items"]))
        self.assertEqual(self.ok("--session", "other", *words())["preset"], "default")
        self.ok("connections", "use", "NAI", "--app-preset")
        self.assertEqual(self.ok(*words())["preset"], "default")
        self.assertFalse((directory.parent / "last_used_preset.json").exists())

    def test_cli_scene_preset_is_kept_unless_explicitly_temporary(self):
        self.ok("random", "--scene", "library", "--preset", "default", "--preset-once")
        self.assertEqual(self.ok("session")["presets"], {})
        self.ok("random", "--scene", "library", "--preset", "default")
        self.assertEqual(self.ok("session")["presets"], {"NAI": "default"})
        from core import agent_connections, agent_session
        from types import SimpleNamespace
        session = agent_session.Session(SimpleNamespace(cache_dir=self.data / "cache"), "default")
        self.assertIsNone(agent_connections.take_over(SimpleNamespace(mode=None), None, session))
        before = agent_connections.picked(session, "NAI")
        session.choose(presets={"NAI": "other"})
        answer = {"preset": "older"}
        agent_connections.remember_preset(session, "NAI", answer, before)
        self.assertFalse(answer["preset_remembered"])
        self.assertEqual(session.data["presets"], {"NAI": "other"})

    def test_missing_or_changed_plan_never_sends_a_request(self):
        with patch("requests.Session.post", side_effect=AssertionError("No generation allowed")) as send, patch.dict(
                os.environ, {"NAIA_CLI_TEST_TOKEN": "mock-only", "NAIA_HEADLESS_GENERATION_EXECUTE": "1"}):
            base = ("--mode", "NAI", "--credential-env", "NAIA_CLI_TEST_TOKEN", "generate")
            preview = self.ok(*base, "--model", "nai:NAID5F", "--cases", '["library","rain"]', "--dry-run")
            self.fails("plan_unavailable", "--session", "other", *base, "--plan", preview["plan"])
            same = self.ok(*base, "--plan", preview["plan"], "--dry-run")
            self.assertEqual([c["parameters"]["seed"] for c in preview["cases"]], [c["parameters"]["seed"] for c in same["cases"]])
            self.fails("plan_unavailable", *base, "--plan", preview["plan"])
            self.ok("options", "set", "prompt_from", "written")
            self.fails("preview_changed", *base, "--plan", same["plan"])
            self.ok("session", "clear")
            self.fails("plan_unavailable", *base, "--plan", same["plan"])
        send.assert_not_called()

    def test_cases_report_completed_files_without_resubmitting(self):
        from core import agent_cases, agent_cli
        from types import SimpleNamespace
        args = agent_cli.parse_args(["--mode", "NAI", "generate", "--cases", '["library","rain","street"]',
                                     "--output", str(self.data / "out.png")])
        agent_cli.validate(args)
        sent = []

        def submit(child, *_):
            if not child.dry_run:
                sent.append(child.scene)
                if len(sent) == 2:
                    raise agent_cli.CliError("provider_failed", "failed here")
            return {"preset": "default", "parameters": {"seed": 1}, "output": child.output}

        with patch.object(agent_cli, "dispatch", submit), self.assertRaises(agent_cli.CliError) as error:
            agent_cases.run(args, None, SimpleNamespace(data={}), [], {})
        self.assertEqual(sent, ["library", "rain"])
        self.assertEqual(error.exception.code, "batch_incomplete")
        self.assertEqual(error.exception.details["failed_case"], 2)
        self.assertEqual(error.exception.details["completed"], [{"case": 1, "outputs": [str(self.data / "out-case01.png")]}])

    def test_cases_reject_unsafe_or_conflicting_inputs(self):
        for case in ({"scene": "book", "command": "generate"}, {"scene": "book", "output": "x.png"},
                     {"scene": "book", "dry_run": False}, {"count": True}, {"scene": "x", "people": 6},
                     {"characters": ["C1 @ nudge left"]}, {"scene": "x", "count": 101}):
            self.fails("invalid_arguments", "random", "--cases", json.dumps([case]))
        self.fails("invalid_arguments", "random", "--count", "2", "--cases", '["rain","book"]')

    def test_new_korean_scene_phrases(self):
        from types import SimpleNamespace
        args = SimpleNamespace(scene="도서관에서 나란히 독서하는 두 사람", people=None)
        agent_compose.read_people(args, "scene")
        self.assertEqual((args.scene, args.people), ("도서관에서 나란히 독서하는", 2))
        for phrase in ("남녀 두 명", "남녀 둘", "남녀 한 쌍", "남녀 한 명씩"):
            args = SimpleNamespace(scene=phrase, people=None)
            agent_compose.read_people(args, "scene")
            self.assertEqual(args.scene, "1girl, 1boy")
        for phrase, number in (("셋이서", 3), ("여자 한 명과 남자 한 명", 2)):
            args = SimpleNamespace(scene=phrase, people=None)
            agent_compose.read_people(args, "scene")
            self.assertEqual(args.people, number)
        args = SimpleNamespace(scene='korean text: "두 사람"', people=None)
        agent_compose.read_people(args, "scene")
        self.assertIsNone(args.people)
        with patch.object(agent_compose, "_korean_tags", side_effect=lambda c, s, word, knows: ["red umbrella"] if word == "빨간 우산" else []):
            rows = agent_compose.read_words(None, None, "빗속 빨간 우산", lambda tag: tag in ("rain", "red umbrella"))
            self.assertEqual([r["tag"] for r in rows], ["rain", "red umbrella"])

    def test_a_wish_no_post_has_is_still_in_the_prompt(self):
        result = self.scene("beach, swimsuit, reading book, polar bear")
        self.assertEqual(result["made_from"]["posts_have"], ["beach"])
        tags = self.body(result)
        for wish in ("beach", "swimsuit", "reading book", "polar bear"):
            self.assertIn(wish, tags)
        self.assertNotIn("dress", tags, "not a dress and a swimsuit")

    def test_said_words_come_before_words_inside_a_phrase(self):
        context = source = None
        args = type("A", (), {"scene": "reading book, swimsuit"})
        with patch("core.agent_characters._korean", side_effect=AssertionError):
            search, write, lost = agent_compose._wishes(context, source, args, lambda tag: tag in NAMES)
        self.assertEqual((search, write, lost), (["swimsuit", "reading", "book"], ["reading book"], []))

    def test_the_rating_is_named_when_it_is_what_keeps_a_wish_away(self):
        self.assertIn("umbrella", self.scene("umbrella")["made_from"]["ratings_note"])
        self.assertNotIn("ratings_note", self.scene("umbrella", more=("--ratings", "e"))["made_from"])

    def test_an_own_character_is_not_taken_for_a_known_one(self):
        person = self.scene("library", "Sera, girl, silver hair, green eyes")["cast"][0]
        self.assertNotIn("name", person)
        self.assertEqual(person["prompt"], "girl, Sera, silver hair, green eyes")
        self.assertNotIn("name", self.scene("library", "girl, shiroko, red hair")["cast"][0], "described from the start")
        person = self.scene("library", "shiroko, red hair")["cast"][0]
        self.assertEqual((person["name"], person["taken_for"]), ("shiroko (blue archive)", "shiroko -> shiroko (blue archive)"))

    def test_a_changed_look_replaces_the_usual_one(self):
        person = self.scene("library", "rumia, black hair")["cast"][0]
        self.assertIn("black hair", person["prompt"])
        self.assertNotIn("blonde hair", person["prompt"])
        self.assertEqual(person["changed"], ["blonde hair -> black hair"])

    def test_an_unknown_name_is_an_error_with_near_names(self):
        code, body = self.call("--mode", "NAI", "random", "--scene", "library", "--character", "shirokoo")
        self.assertEqual((code != 0, body["error"]["code"]), (True, "character_not_found"))
        self.assertIn("shiroko (blue archive)", body["error"]["details"]["similar"])

    def test_a_name_of_several_characters_is_asked_with_numbers(self):
        code, body = self.call("--mode", "NAI", "random", "--scene", "library", "--character", "rumia", "--character", "asuna, red hair", "--character", "alice")
        details = body["error"]["details"]
        self.assertEqual((code, body["error"]["code"], details["requires_user_input"]), (2, "character_unclear", True), body)
        self.assertEqual(details["characters_then"], ["rumia", "NUMBER, red hair", "NUMBER"])
        rows = details["characters"]
        self.assertEqual([row["number"] for row in rows], list(range(1, len(rows) + 1)), "one list for both names")
        self.assertEqual({row["for"] for row in rows}, {"asuna", "alice"})
        self.assertTrue(Path(details["picture"]["file"]).is_file())
        self.assertIn("IN THE CHAT", details["picture"]["note"])
        sao, alice = (next(row for row in rows if row["name"] == name) for name in ("asuna (sao)", "alice margatroid"))
        cast = self.scene("library", "rumia", f"{sao['number']}, red hair", str(alice["number"]))["cast"]
        self.assertEqual([row["name"] for row in cast], ["rumia", "asuna (sao)", "alice margatroid"])
        self.assertIn("red hair", cast[1]["prompt"])

    def test_a_clear_or_full_name_is_not_asked(self):
        for text, name in (("miku", "hatsune miku"), ("shiroko", "shiroko (blue archive)"), ("alice (nikke)", "alice (nikke)"), ("kizuna akari", "kizuna akari"), ("asuna, blue archive", "asuna (blue archive)")):
            self.assertEqual(self.scene("library", text)["cast"][0]["name"], name)

    def test_the_shown_prompt_is_the_one_that_is_made(self):
        from core import agent_cli
        tiny_posts = [post(0, "1girl", "solo", "library", extra) for extra in NAMES if extra not in ("1girl", "solo", "1boy", "2girls", "library")]
        (self.data / "data" / "event_map" / "event_map.naiamap").unlink()
        (self.data / "data" / "event_map").rmdir()
        with patch.object(tiny, "POSTS", tiny_posts):
            tiny.write_index(self.data / "data" / "event_map" / "event_map.naiamap")
        made = []

        def fake(context, service, args, result, *rest):
            made.append(result["prompt"])
            return {"output": str(self.data / "made.png")} if not args.dry_run else {"cost": {"applicable": False}}
        ask = ("--mode", "NAI", "generate", "--scene", "library", "--model", "nai:NAID5F", "--count", "3")
        with patch.object(agent_cli, "generate_one", fake), patch.object(agent_cli, "keep_image", lambda *_: {}):
            self.assertIn("without dry-run", self.ok(*ask, "--dry-run")["next"])
            self.ok(*ask, "--dry-run")
            self.assertNotIn("prompt_as_shown", self.ok(*ask, "--exclude", "rain"))   # another request
            self.ok(*ask, "--dry-run")
            self.assertTrue(self.ok(*ask, "--output", self.data / "x.png", "--width", "832")["prompt_as_shown"])
            done = self.ok(*ask)
            self.assertNotIn("prompt_as_shown", done, "then a new draw")
            self.assertEqual(done["show"]["markdown"].count((self.data / "made.png").as_posix()), 3)
            self.assertNotIn("next", done, "nothing is left to do")
        runs = [made[at:at + 3] for at in range(0, len(made), 3)]
        self.assertEqual(runs[3], runs[4], "the last one shown")
        self.assertEqual(len({tuple(run) for run in (runs[0], runs[1], runs[3], runs[5])}), 4, "otherwise every call draws anew")

    def test_without_output_the_image_goes_into_the_profile(self):
        from core import agent_cli
        places = []

        def fake(context, service, args, *rest):
            places.extend(agent_cli.output_paths(args))
            return {}
        with patch.object(agent_cli, "generate_one", fake), patch.object(agent_cli, "keep_image", lambda *_: {}):
            for _ in range(2):
                self.ok("--mode", "NAI", "generate", "--prompt", "robot", "--model", "nai:NAID5F")
        self.assertEqual({path.parent for path in places}, {(self.data / "cli_images").resolve()})
        self.assertEqual(len(set(places)), 2)

    def test_the_number_of_the_last_list(self):
        listed = self.ok("characters", "blonde hair, short hair, 1girl", "--limit", "3")["characters"]
        self.assertTrue(all(row["gender"] == "girl" for row in listed))
        self.ok("characters", "blonde hair, short hair", "--gender", "girl", "--limit", "3", "--offset", "3")
        for text, wish in (("3", ""), ("#3", ""), ("3번", ""), ("3, black hair", "black hair")):
            person = self.scene("library", text)["cast"][0]
            self.assertEqual(person["name"], listed[2]["name"], text)
            self.assertIn(wish, person["prompt"])
        self.assertEqual(self.call("--mode", "NAI", "random", "--scene", "", "--character", "99")[1]["error"]["code"], "character_not_found")

    def test_the_options_of_the_session(self):
        self.assertEqual(self.ok("options")["options"], {"prompt_from": "auto", "characters_in": "auto", "strip_looks": "auto"})
        self.ok("options", "set", "characters_in", "main")
        result = self.scene("library", "rumia")
        self.assertEqual(result["cast"][0]["in"], "the main prompt")
        self.assertIn("rumia", self.body(result))
        self.assertNotIn("girl", self.body(result))
        self.ok("options", "set", "strip_looks", "preset")
        self.assertIn("black hair", self.body(self.scene("library", "rumia")))
        self.ok("options", "set", "prompt_from", "written")
        result = self.scene("library, polar bear", "rumia")
        self.assertEqual(result["made_from"]["source"], "as written")
        self.assertNotIn("smile", self.body(result))
        self.assertEqual(self.call("options", "set", "strip_looks", "sometimes")[1]["error"]["code"], "invalid_arguments")
        self.assertEqual(self.ok("options", "reset")["options"]["characters_in"], "auto")

    def test_a_described_picture_borrows_nothing(self):
        result = self.scene("library, reading, sitting by the window", "rumia", more=("--no-post",))
        self.assertEqual(result["made_from"]["source"], "as written")
        body = self.body(result)
        for tag in ("library", "reading", "sitting by the window"):
            self.assertIn(tag, body)
        self.assertNotIn("smile", body)
        self.assertNotIn("book", body)
        self.assertEqual(self.ok("options")["options"]["prompt_from"], "auto", "this call only")
        self.assertIn("smile", self.body(self.scene("library, reading", "rumia")))
        found = self.ok("explore", "library, reading")["result"]
        body = self.body(self.scene("night", "rumia", more=("--no-post", "--from", found)))
        self.assertLessEqual({"library", "reading", "night"}, set(body), "what explore found stays, its posts do not")
        self.assertNotIn("smile", body)
        self.assertEqual(self.call("generate", "--prompt", "1girl", "--no-post")[1]["error"]["code"], "invalid_arguments")

    def test_relations_and_manners_of_drawing_of_the_post_go(self):
        rows = [{"general": ", ".join(["2girls", "library", "smile", "sheath", "chibi only", "mother and daughter"]), "draft_protected": ["library"],
                 "draft_extra": "", "rating": "g", "event_map_combo": True}]
        for scene, more, stays, goes in (
                ("library", (), {"smile", "sheath"}, {"chibi only", "mother and daughter"}),
                ("library", ("--leave-out", "sheath"), {"smile"}, {"chibi only", "mother and daughter", "sheath"}),
                ("library, chibi", (), {"smile", "chibi only"}, {"mother and daughter"})):
            drawn = ([dict(rows[0])], {"source": "event map", "posts": 1}, ["chibi"] if "chibi" in scene else [])
            with patch.object(agent_compose, "_from_event_map", return_value=drawn):
                made = self.scene(scene, "rumia", "flandre scarlet", more=more)["made_from"]
            self.assertLessEqual(goes, set(made["not_asked_taken_out"]), scene)
            self.assertLessEqual(stays, set(made["from_the_post"]), scene)
            self.assertFalse(goes & set(made["from_the_post"]))

    def test_what_is_beside_the_wish(self):
        for tag in ("chibi only", "mini person", "parent and child", "wife and wife", "step-siblings", "4koma", "white border", "english text", "graphite (medium)",
                    "height difference", "multiple views", "father-in-law and son-in-law", "hetero"):
            self.assertTrue(agent_compose.is_beside(tag, {"library"}), tag)
        for tag in ("son goku", "child", "holding hands", "hug", "text focus lamp", "book", "sisters of battle", "teacher", "black and white dress", "snowman",
                    "cover image of a dream", "back-to-back", "bed cover", "family crest", "looking at another"):
            self.assertFalse(agent_compose.is_beside(tag, {"library"}), tag)
        self.assertFalse(agent_compose.is_beside("mother and daughter", {"mother"}), "asked for")

    def test_nobody_is_lost_when_several_are_named(self):
        for tag in ("solo focus", "female pov", "pov", "reflection focus", "head out of frame"):
            self.assertTrue(agent_compose.is_beside(tag, {"library"}, together=True), tag)
            self.assertFalse(agent_compose.is_beside(tag, {"library"}), "one person may be seen like that")
        self.assertFalse(agent_compose.is_beside("pov", {"pov"}, together=True), "asked for")
        post_ = {"general": "2girls, library, smile, solo focus, female pov", "draft_protected": ["library"], "draft_extra": "", "rating": "g", "event_map_combo": True}
        for people, gone in ((("rumia", "flandre scarlet"), True), (("rumia",), False), (("rumia", "object, cup"), False)):
            with patch.object(agent_compose, "_from_event_map", return_value=([dict(post_)], {"source": "event map", "posts": 1}, [])):
                made = self.scene("library", *people)["made_from"]
            self.assertEqual("solo focus" not in made["from_the_post"], gone, people)

    def test_a_scene_of_many_wishes_borrows_nothing(self):
        many = "library, reading, night, candle light, sitting by the window"
        made = self.scene(many, "rumia")["made_from"]
        self.assertEqual((made["source"], "why" in made), ("as written", True))
        self.assertEqual(self.scene("library, reading, night, sitting", "rumia")["made_from"]["source"], "event map")
        self.assertEqual(self.scene("1girl, solo, library, reading, night, sitting")["made_from"]["source"], "event map", "the head count is no wish")
        self.assertEqual(self.scene(many, "rumia", more=("--leave-out", "smile"))["made_from"]["source"], "event map", "who leaves out wants a post")
        self.ok("options", "set", "prompt_from", "event-map")
        self.assertEqual(self.scene(many, "rumia")["made_from"]["source"], "event map", "the user's own choice")

    def test_a_verb_is_no_thing_of_the_same_sound(self):
        for word, tag in (("노는", "playing"), ("놀고", "playing"), ("자는", "sleeping"), ("우는", "crying")):
            self.assertEqual(agent_compose._verb(word), (True, tag))
        for word in ("개는", "새는", "고양이는", "보고", "사고", "노", "자", "는", ""):
            self.assertFalse(agent_compose._verb(word)[0], word)
        found = []
        with patch.object(agent_compose, "_korean_tags", side_effect=lambda context, source, word, *rest, **more: found.append(word) or {"노": ["oar"], "해변": ["beach"], "사기": ["scam"]}.get(word, [])):
            read = lambda text: agent_compose._korean_parts(None, None, text, lambda tag: True)
            self.assertEqual(read("해변에서 노는"), ["beach", "playing"])
            found.clear()
            self.assertEqual(read("해변에서 사는"), ["beach"])
            self.assertFalse([word for word in found if "사기" in word], "사기 is a scam, not living somewhere")

    def test_what_is_not_done_is_no_tag(self):
        meant = {"바다": ["ocean"], "보지": ["pussy"], "자지": ["penis"], "모자": ["hat"], "비": ["rain"], "고양이": ["cat"], "아래에서": ["from below"], "바지": ["pants"], "치마": ["skirt"], "돼지 마스크": ["pig mask"]}
        with patch.object(agent_compose, "_korean_tags", side_effect=lambda context, source, word, *rest, **more: meant.get(word, [])):
            for text, tags, unread in (("바다를 보지 않는", [], ["바다를", "보지", "않는"]), ("자지 못하는 소녀", ["1girl"], ["자지", "못하는"]), ("카메라를 보지 마", [], None),
                                       ("비 오는 밤 모자를 쓰지 않은 소녀", ["rain", "1girl"], ["밤", "모자를", "쓰지", "않은"]), ("바지 말고 치마", ["skirt"], ["바지", "말고"]),
                                       ("비 오는 바다", ["rain", "ocean"], []), ("귀여운 고양이", ["cat"], []), ("바다 아래에서", ["ocean"], ["아래에서"]), ("하얀 돼지 마스크", ["pig mask"], ["하얀"])):
                left = []
                self.assertEqual(agent_compose._korean_parts(None, None, text, lambda tag: True, left), tags, text)
                if unread is not None:
                    self.assertEqual(left, unread, text)

    def test_a_wish_read_in_parts_is_understood_when_nothing_is_left(self):
        from types import SimpleNamespace
        with patch.object(agent_compose, "_korean_tags", side_effect=lambda context, source, word, *rest, **more: {"해변": ["beach"]}.get(word, [])):
            read = lambda scene: agent_compose._wishes(SimpleNamespace(kr_tags_raw={}), None, SimpleNamespace(scene=scene, ratings="g"), lambda tag: True)
            tags, write, lost = read("해변에서 노는")
            self.assertEqual((tags, write, lost), (["beach", "playing"], [], []))
            self.assertEqual([row["said"] for row in read("해변에서 어슬렁거리는")[2]], ["해변에서 어슬렁거리는"])

    def test_korean_words_written_in_the_picture_stay_as_they_are(self):
        said = 'korean, handwritten text: "안녕, 잘 지내?"'
        for scene in (f"library, speech bubble, {said}", f"{said}, library, speech bubble"):
            for more in ((), ("--no-post",)):
                self.assertIn('handwritten text: "안녕, 잘 지내?"', self.scene(scene, more=more)["prompt"])
        self.ok("options", "set", "prompt_from", "written")
        self.assertIn('handwritten text: "안녕, 잘 지내?"', self.scene(f"library, {said}")["prompt"])
        self.assertEqual(agent_compose._terms('5" heels, library, 도서관'), ['5" heels', "library", "도서관"], "an open mark holds nothing together")
        self.assertEqual(agent_compose._terms('text: 안녕, "비 오는, 거리"'), ["text: 안녕", '"비 오는', '거리"'], "a quoted wish is still a wish")

    def test_an_opinion_and_a_rare_name_are_not_the_tag(self):
        from types import SimpleNamespace
        words = {"thumb sucking": {"keywords_kr": "<엄지빨기>, 귀여운"}, "x3": {"keywords_kr": "<표정>", "description": "귀여운 고양이 입 모양"},
                 "drinking fountain": {"keywords_kr": "<행위>, 물 마시기"}, "drinking": {"keywords_kr": "<마시기>"}}
        with patch("core.agent_characters._korean", return_value=[[("thumb sucking", 550), ("x3", 9000), ("drinking fountain", 249), ("drinking", 21043)]]):
            read = lambda word: agent_compose._korean_tags(SimpleNamespace(kr_tags_raw=words), None, word, lambda tag: True)
            self.assertEqual([read("귀여운"), read("귀여운 고양이"), read("물 마시기"), read("마시기")], [[], [], [], ["drinking"]])

    def test_drinking_is_no_marshmallow(self):
        from types import SimpleNamespace
        words = {"marshmallow": {"keywords_kr": "<마시멜로>", "description": "설탕, 물, 젤라틴 등으로 만든 과자."}, "drinking water": {"keywords_kr": "<음수>", "description": "물을 마시는 행위."}}
        with patch("core.agent_characters._korean", return_value=[[("marshmallow", 1274), ("drinking water", 900)]]):
            found = agent_compose._korean_tags(SimpleNamespace(kr_tags_raw=words), None, "물 마시는", lambda tag: True)
        self.assertEqual(found, ["drinking water"])

    def test_a_touched_up_scene_keeps_the_post_of_the_preview(self):
        from core.secure_token_manager import SecureTokenManager
        (self.data / "config").mkdir(exist_ok=True)
        SecureTokenManager(self.data / "config" / "secure_tokens.json").save_token("nai_token", "pst-test-not-real")
        def call(scene, *more, who=("rumia",)):
            return self.scene(scene, *who, more=("--model", "nai:NAID5F", "--output", self.data.parent / "new.png", "--dry-run", *more), command=("generate",))["made_from"]

        def drawn(which, have):
            row = {"general": ", ".join(which), "draft_protected": list(have), "draft_extra": "", "rating": "g", "event_map_combo": True}
            return patch.object(agent_compose, "_from_event_map", return_value=([row], {"source": "event map", "posts": 3, "posts_have": list(have)}, []))
        first, other = ["1girl", "library", "book", "smile"], ["1girl", "library", "tree", "reading"]
        with drawn(first, ["library"]):
            self.assertNotIn("same_post", call("library"))
        with drawn(other, ["library"]):
            made = call("library, by the big window", who=("rumia @ B3",))
            self.assertEqual((made["same_post"], made["from_the_post"]), ("as in the preview", ["book", "smile"]))
            self.assertEqual(call("library, by the big window", "--leave-out", "smile", who=("rumia @ B3",))["from_the_post"], ["book"], "and again")
        with drawn(other, ["library", "reading"]):
            self.assertNotIn("same_post", call("library, by the big window, reading"), "the post of the preview does not have it")
        with drawn(first, ["beach"]):
            self.assertNotIn("same_post", call("beach"), "something else")
        with drawn(other, ["library"]):
            call("library, night")
            self.assertNotIn("same_post", call("library, night", who=("flandre scarlet",)), "somebody else")

    def test_leaving_out_keeps_the_post_that_was_shown(self):
        from core.secure_token_manager import SecureTokenManager
        (self.data / "config").mkdir(exist_ok=True)
        SecureTokenManager(self.data / "config" / "secure_tokens.json").save_token("nai_token", "pst-test-not-real")
        call = lambda *more: self.scene("library", more=("--model", "nai:NAID5F", "--output", self.data.parent / "new.png", "--dry-run", *more), command=("generate",))
        first = call()
        self.assertEqual(list(first)[:2], ["not_made_yet", "check_first"], "small models do not read to the end")
        self.assertEqual(first["check_first"]["from_a_random_post"], first["made_from"]["from_the_post"])
        self.assertNotIn("check_first", call("--no-post"))
        first = call()
        gone = first["made_from"]["from_the_post"][0]
        second = call("--leave-out", gone)
        self.assertEqual(second["made_from"]["from_the_post"], first["made_from"]["from_the_post"][1:])

    def test_words_that_are_no_tag_are_reported(self):
        body = self.call("--mode", "NAI", "random", "--scene", "우주정거장뭐시기")[1]
        self.assertEqual(body["error"]["code"], "words_not_understood")
        self.assertEqual(self.call("random", "--scene", "x", "--include", "y")[1]["error"]["code"], "invalid_arguments")

    def test_generate_sends_the_characters(self):
        from core.secure_token_manager import SecureTokenManager
        (self.data / "config").mkdir(exist_ok=True)
        SecureTokenManager(self.data / "config" / "secure_tokens.json").save_token("nai_token", "pst-test-not-real")
        out = self.data.parent / "new.png"
        given = self.scene("library", "rumia", more=("--model", "nai:NAID5F", "--output", out, "--dry-run"), command=("generate",))
        self.assertEqual(given["characters"][0]["name"], "rumia")
        old = self.scene("library", "rumia", more=("--model", "nai:NAID3", "--output", out, "--dry-run"), command=("generate",))
        self.assertEqual(old["cast"][0]["in"], "the main prompt", "NAID3 has no character prompts")
        exact = self.ok("--mode", "NAI", "generate", "--prompt", "1girl, robot", "--model", "nai:NAID5F", "--output", out, "--dry-run")
        self.assertEqual(exact["prompt"], "1girl, robot")
        self.assertIn("--scene", exact["prompt_note"])


for _name in [name for name in dir(tiny.Narrow) if name.startswith("test_")]:
    setattr(Scene, _name, None)


class Tool(unittest.TestCase):
    def words(self, **given):
        return agent_mcp.command("generate", {"output": "x.png", **given}, Path())

    def test_generate_takes_a_scene_and_names(self):
        words = self.words(scene="library", characters=["rumia", "3"])
        self.assertIn("--scene=library", words)
        self.assertEqual([word for word in words if word.startswith("--character=")], ["--character=rumia", "--character=3"])
        self.assertIn("--scene=", self.words(characters="rumia"), "a name alone is enough")
        self.assertLessEqual({"--no-post", "--leave-out=sheath, arms up"}, set(self.words(scene="library", no_post=True, leave_out=["sheath", "arms up"])))
        self.assertNotIn("--no-post", self.words(scene="library", no_post=False))
        self.assertIn("--prompt=a robot", self.words(exact_prompt="a robot"))
        for given in ({}, {"scene": "x", "exact_prompt": "y"}):
            with self.assertRaises(agent_mcp.Refused):
                self.words(**given)

    def test_mcp_cases_limits_and_preview(self):
        for inputs in ({"cases": [{"scene": "rain", "count": 11}]}, {"plan": "abc", "scene": "new"}, {"dry_run": "false", "scene": "book"}):
            with self.assertRaises(agent_mcp.Refused):
                self.words(**inputs)
        self.assertIn("--plan=abc", self.words(plan="abc"))
        self.assertIn("--preset-once", self.words(scene="test", preset="ink", preset_once=True))
        long = {"cases": [{"case": n, "prompt": "words " * 3000} for n in range(10)], "plan": "abc"}
        text = agent_mcp.written(long)
        self.assertEqual(len(json.loads(text)["cases"]), 10)
        self.assertEqual(json.loads(text)["plan"], "abc")

    def test_explore_sends_a_prompt_request_on_to_random_prompt(self):
        """Haiku read the tags of explore and put its own prompt together (2026-12-30)."""
        after = agent_mcp.tidy("explore", {"ok": True, "result": {"result": "r1", "intent": {"unresolved": []}}})["next"]
        self.assertIn('call random_prompt with from "r1"', after)
        self.assertIn("Never put one together", after)
        unclear = agent_mcp.tidy("explore", {"ok": True, "result": {"result": "r1", "intent": {"unresolved": ["x"]}}})["next"]
        self.assertNotIn("random_prompt", unclear)

    def test_the_description_asks_for_wishes_not_for_a_prompt(self):
        about, takes = agent_mcp.TOOLS["generate"][:2]
        self.assertNotIn("prompt", takes)
        self.assertIn("Do not write a prompt or looks yourself", about)
        self.assertLess(len(json.dumps(agent_mcp.listing())), 14_000)


if __name__ == "__main__":
    unittest.main()
