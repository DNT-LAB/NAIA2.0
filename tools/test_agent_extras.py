"""Agent CLI helper tools: e621, viewpoint, combos, artists, thumbs, library, and generate --character.

Runs in the existing tools/test_*.py CI discovery. Bundled dictionaries are used as they are, so no particular count or
order of their rows is expected here; downloaded packs are replaced by small ones made in the test.
"""
import base64
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image

from core import agent_cli as cli
from core import agent_link, agent_pictures, viewpoint


def picture(color, kind="PNG"):
    data = io.BytesIO()
    Image.new("RGB", (16, 24), color).save(data, kind)
    return data.getvalue()


class ViewpointFormula(unittest.TestCase):
    """core/viewpoint.py is a copy of the window's formula; the window is the source."""

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_same_tags_and_text_as_the_app(self):
        grid = [(rear, yaw, pitch, radius) for rear in (False, True) for yaw in (-90, -70, -46, -31, 0, 7, 15, 22.5, 45, 58, 67.5, 80, 90)
                for pitch in (-90, -71, -45, -29, -16, 0, 13, 19, 23, 45, 52, 60, 70, 85, 90) for radius in (2.4, 2.9, 3.3, 4, 5.1, 6, 7)]
        script = """
import * as V from './app/web/remote/js/features/viewpointWeights.mjs';
import * as G from './app/web/remote/js/features/viewpointGaze.mjs';
import {readFileSync} from 'node:fs';
const rows = JSON.parse(readFileSync(0, 'utf8')).map(([rear, yaw, pitch, radius]) => {
  const input = {hemisphere: rear ? 'rear' : 'front', yaw, pitch, radius}, tags = V.convertViewpoint(input).tags;
  return [tags.map(t => [t.tag, t.weight]), V.summarize(input), V.formatViewpointTags(tags, 'NAI'), V.formatViewpointTags(tags, 'WEBUI')];
});
const angles = [0, 45, 90, 100, 135, 180, -180, 190, -100, 540].map(a => V.azimuthToViewpoint(a)).map(v => [v.hemisphere === 'rear', v.yaw]);
process.stdout.write(JSON.stringify({version: V.VIEWPOINT_VERSION, rows, angles, extras: Object.fromEntries(V.VIEW_EXTRAS),
  gaze: G.GAZE_GROUPS.map(g => Object.fromEntries(g.items))}));
"""
        run = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps(grid).encode(), capture_output=True, cwd=ROOT, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
        app = json.loads(run.stdout)
        self.assertEqual(app["version"], viewpoint.VERSION)
        for point, (tags, summary, nai, webui) in zip(grid, app["rows"]):
            mine = viewpoint.convert(*point)
            self.assertEqual([list(row) for row in mine["tags"]], tags, point)
            self.assertEqual((mine["summary"], viewpoint.format_tags(mine["tags"], "NAI"), viewpoint.format_tags(mine["tags"], "WEBUI")),
                             (summary, nai, webui), point)
        for angle, (rear, yaw) in zip((0, 45, 90, 100, 135, 180, -180, 190, -100, 540), app["angles"]):
            mine = viewpoint.split_azimuth(angle)
            self.assertEqual((mine[0], abs(mine[1])), (rear, abs(yaw)), angle)
        self.assertEqual(app["extras"], viewpoint.EXTRAS)
        self.assertEqual(app["gaze"], list(viewpoint.GAZE.values()))


class Helpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="naia-cli-extras-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.data = cls.root / "user-data"
        (cls.data / "save").mkdir(parents=True)
        env = patch.dict(os.environ, {
            "NAIA_USER_DATA_DIR": str(cls.data), "NAIA_DISABLE_LEGACY_SAVE_FALLBACK": "1", "NAIA_ELECTRON": "0",
            "NAIA_CLI_TEST_TOKEN": "cli-secret-never-output-123456"})
        env.start()
        cls.addClassCleanup(env.stop)
        # Only the folder of this test: other NAIA folders on the PC must not take part.
        folders = patch("core.agent_profile.data_folders", side_effect=lambda source: [(Path(source.data_dir), "profile")])
        folders.start()
        cls.addClassCleanup(folders.stop)
        cls.library()
        cls.packs()

    @classmethod
    def library(cls):
        from utils import character_asset_storage as storage
        root = cls.data / "save" / "character_asset"
        cls.character, _ = storage.save_new_character(raw_bytes=picture("red"), root=root)
        cls.variation = storage.save_character_variation(cls.character, raw_bytes=picture("blue"), root=root).stem
        storage.write_character_meta(cls.character, {"display_name": "하나", "character_prompt": "girl, red hair", "character_uc": "hat",
                                                     "variation_names": {cls.variation: "여름"},
                                                     "variation_prompts": {cls.variation: {"character_prompt": "girl, swimsuit", "character_uc": ""}}}, root)
        (root / "images").mkdir(exist_ok=True)
        (root / "images" / "0123456789abcdef.png").write_bytes(picture("black"))   # old layout: the app would move this file
        save = cls.data / "save"
        for folder, name, body in (
                ("interactive_scene", "scenes", {"globals": {"slots": {"place": ["library"]}, "composition_tags": ["from above"], "free_text": "night"},
                                                 "chars": [{"fields": {"hair": ["blonde hair"]}, "neg": {"hair": ["hat"]}, "pos": "C3"}]}),
                ("interactive_snapshot", "snapshots", {"chars": [{"name": "A", "fields": {"hair": ["black hair"]}}]})):
            (save / folder).mkdir()
            (save / folder / "index.json").write_text(json.dumps({name: [
                {"id": "one", "created_at": 5, "thumb": "one.webp", "summary": "s", "char_count": 1},
                {"id": "../../secret", "created_at": 1, "thumb": "../../secret.webp"}]}), encoding="utf-8")
            (save / folder / "one.json").write_text(json.dumps(body), encoding="utf-8")
            (save / folder / "one.webp").write_bytes(picture("green", "WEBP"))
        (cls.data / "secret.json").write_text('{"chars": [{"name": "leaked"}]}', encoding="utf-8")
        (cls.data / "secret.webp").write_bytes(b"x")
        event = save / "v5_scenes" / "event"
        event.mkdir(parents=True)
        (event / "_event.json").write_text('{"order": ["cut 1"]}', encoding="utf-8")
        (event / "cut 1.json").write_text(json.dumps({"version": 99, "prompt": "2girls", "resolution": "832 x 1216", "characters": [
            {"prompt": "girl", "uc": "hat", "position": {"x": 0.2, "y": 0.4}}]}), encoding="utf-8")
        (event.parent / "flat.json").write_text('{"prompt": "old"}', encoding="utf-8")   # listing in the app would move this file
        for part in ("images", "metadata"):
            (save / "character_reference" / part).mkdir(parents=True)
        (save / "character_reference" / "images" / "abc.png").write_bytes(picture("white"))
        (save / "character_reference" / "metadata" / "abc.json").write_text('{"character_prompt": "girl, cape"}', encoding="utf-8")
        (save / "ref_vibe_library.json").write_text(json.dumps({"version": 2, "character_reference": {
            "items": {"abc": {"name": "Cape", "category": "c1", "group": "outfit"}}, "categories": [{"id": "c1", "name": "Mine"}]}}), encoding="utf-8")

    @classmethod
    def packs(cls):
        from core.artist_thumbnail_service import ArtistThumbnailService
        for mode, artists in {"NAID5-6333-165": {"painter one": "red", "shared": "red"}, "ANIMA-22000": {"shared": "blue"}}.items():
            relative = Path(ArtistThumbnailService.ARTIST_THUMB_MODES[mode]["path"]).relative_to("data")
            path = cls.data / "ui_assets" / "artist_thumb" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({name: base64.b64encode(picture(color, "JPEG")).decode() for name, color in artists.items()}), encoding="utf-8")

    def files(self):
        return {str(path.relative_to(self.data)): path.stat().st_mtime_ns for part in ("save", "data", "ui_assets")
                for path in (self.data / part).rglob("*") if path.is_file()}

    def call(self, *args):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = cli.main(["--mode", "NAI", *args] if args[0] not in {"run", "--mode"} else list(args))
        self.assertEqual(errors.getvalue(), "")
        return code, json.loads(output.getvalue())

    def ok(self, *args):
        code, body = self.call(*args)
        self.assertEqual(code, 0, body)
        return body["result"]

    def error(self, *args):
        code, body = self.call(*args)
        self.assertEqual(code, 2, body)
        return body["error"]

    # ---- text helpers ----
    def test_viewpoint_text_by_engine_and_gaze(self):
        self.assertIn("rear", self.ok("viewpoint")["view"])
        nai = self.ok("viewpoint", "--view", "rear", "--distance", "close")
        self.assertIn("-1.3::looking at viewer ::", nai["text"])
        self.assertNotIn("left_out", nai)
        comfy = self.ok("--mode", "COMFYUI", "viewpoint", "--view", "rear", "--distance", "close")
        self.assertNotIn("looking at viewer", comfy["text"])
        self.assertIn("looking at viewer", comfy["left_out"])
        turned = self.ok("viewpoint", "--view", "rear", "--gaze", "looking at viewer", "--extra", "dutch angle")
        self.assertTrue(turned["text"].endswith("dutch angle, looking at viewer"), turned["text"])
        self.assertEqual(turned["text"].count("looking"), 1)   # the camera's own gaze tags would contradict the asked one
        self.assertEqual(self.ok("viewpoint", "--azimuth", "180")["text"], self.ok("viewpoint", "--view", "rear")["text"])
        self.assertEqual(self.error("viewpoint", "--view", "rear", "--azimuth", "3")["code"], "invalid_arguments")
        self.assertEqual(self.error("viewpoint", "--gaze", "looking up", "--gaze", "looking down")["code"], "invalid_arguments")
        self.assertEqual(self.error("viewpoint", "--extra", "nonsense")["code"], "invalid_arguments")
        self.assertEqual(self.error("viewpoint", "--pitch", "nan")["code"], "invalid_arguments")

    def test_e621_search_show_and_mistakes(self):
        before = self.files()
        category = self.ok("e621")["categories"][0]["category"]
        first, second = self.ok("e621", "search", "tail", "--limit", "2"), self.ok("e621", "search", "tail", "--limit", "2", "--offset", "2")
        self.assertEqual(first["tags"][0]["tag"], "tail")
        self.assertEqual((first["next_offset"], len(second["tags"])), (2, 2))
        self.assertFalse({row["tag"] for row in first["tags"]} & {row["tag"] for row in second["tags"]})
        self.assertGreater(self.ok("e621", "search", "--category", category)["total"], 0)
        shown = self.ok("e621", "show", "fluffy tail", "--weight", "1.2")
        self.assertIn("1.2::fluffy tail ::", shown["prompt"])
        self.assertTrue(shown["broader"] or shown["narrower"] or shown["together"])
        self.assertEqual(self.error("e621", "show", "no such tag at all")["code"], "tag_not_found")
        self.assertEqual(self.error("e621", "show")["code"], "invalid_arguments")
        self.assertEqual(self.error("e621", "search")["code"], "invalid_arguments")
        self.assertEqual(self.error("e621", "search", "tail", "--category", "x")["code"], "category_not_found")
        self.assertEqual(self.files(), before)

    def test_artists_by_tag(self):
        found = self.ok("artists", "Watercolor_(medium), 1girl", "--limit", "2")
        self.assertEqual(found["query"], ["watercolor (medium)", "1girl"])
        self.assertEqual(len(found["artists"]), 2)
        self.assertTrue(all(row["with_tag"]["watercolor (medium)"] > 0 for row in found["artists"]))
        self.assertEqual(self.error("artists", "1girl, not a real tag zz")["details"]["tag"], "not a real tag zz")

    def test_combos_uses_the_installed_bank_and_never_downloads(self):
        class Service:
            groups = []

            def __init__(self, target, search_dirs=()):
                self.opened = list(self.groups)   # the real one also keeps what it found when it was opened

            def bank_groups(self):
                return self.opened

            def recommend(self, tags, group="", anchor=""):
                return {"error": "unknown person group: x"} if group == "x" else {
                    "group": "1girl_solo", "anchor": "library", "tags": [{"tag": "book", "p": 0.8, "lift": 60}],
                    "combos": [{"tags": ["book", "bookshelf"], "coverage": 0.5}]}

        from core import agent_extras
        with patch("core.tag_combo.service.ComboService", Service), patch.dict(agent_extras._combo, clear=True):
            missing = self.error("combos", "library")
            self.assertEqual((missing["code"], missing["details"]["asset"]), ("asset_setup_required", "tag_combo"))
            Service.groups = ["1girl_solo"]   # installed since: the earlier answer must not stick
            found = self.ok("combos", "1girl, library")
            self.assertEqual((found["tags"][0]["tag"], found["sets"][0]["tags"]), ("book", ["book", "bookshelf"]))
            self.assertEqual(self.error("combos", "library", "--persons", "x")["details"]["persons"], ["1girl_solo"])

    # ---- pictures ----
    def test_thumb_kinds_name_what_can_be_downloaded(self):
        kinds = {row["kind"]: row for row in self.ok("thumbs")["kinds"]}
        self.assertTrue(kinds["style"]["ready"] and kinds["artist"]["ready"])
        self.assertEqual((kinds["preset"]["ready"], kinds["preset"]["asset"]), (False, "preset_thumbs"))
        self.assertEqual(self.error("thumbs", "save", "--kind", "preset", "--item", "a", "--output", str(self.root / "p"))["code"], "asset_setup_required")
        self.assertEqual(self.error("thumbs", "search", "x")["code"], "invalid_arguments")

    def test_style_pictures_are_saved_beside_the_plain_one(self):
        before = self.files()
        item = self.ok("thumbs", "search", "--kind", "style", "--category", "effects", "--limit", "1")["items"][0]["item"]
        saved = self.ok("thumbs", "save", "--kind", "style", "--item", item, "--output", str(self.root / "style"))
        with Image.open(saved["items"][0]["file"]) as image:
            self.assertEqual(list(image.size), [saved["items"][0]["width"], saved["items"][0]["height"]])
        self.assertNotEqual(Path(saved["compare_with"][0]["file"]).read_bytes(), Path(saved["items"][0]["file"]).read_bytes())
        self.assertEqual(self.files(), before)

    def test_artist_pictures_come_from_the_pack_of_the_engine(self):
        before = self.files()
        self.assertEqual({row["item"] for row in self.ok("thumbs", "search", "--kind", "artist")["items"]}, {"painter one", "shared"})
        colors = {}
        for mode in ("NAI", "COMFYUI"):
            row = self.ok("--mode", mode, "thumbs", "save", "--kind", "artist", "--item", "artist:shared", "--output", str(self.root / mode))["items"][0]
            with Image.open(row["file"]) as image:
                colors[mode] = (row["category"], image.getpixel((8, 8))[0] > 200)
        self.assertEqual(colors, {"NAI": ("NAID5-6333-165", True), "COMFYUI": ("ANIMA-22000", False)})
        partly = self.ok("thumbs", "save", "--kind", "artist", "--item", "shared", "--item", "nobody", "--output", str(self.root / "NAI"))
        self.assertEqual(partly["missing"], ["nobody"])
        self.assertEqual(self.error("thumbs", "save", "--kind", "artist", "--item", "nobody", "--output", str(self.root / "none"))["code"], "thumbnail_not_found")
        self.assertFalse((self.root / "none").exists())
        self.assertEqual(self.files(), before)

    def test_character_search_gives_prompt_and_leaves_old_thumbnails_alone(self):
        with patch("core.character_viewer_service.CharacterViewerService._adopt_legacy_thumbs", side_effect=AssertionError("must not copy")):
            before = self.files()
            found = self.ok("thumbs", "search", "hatsune miku", "--kind", "character", "--limit", "1")["items"][0]
            self.assertEqual((found["item"], found["category"]), ("hatsune miku", "vocaloid"))
            self.assertIn("aqua hair", found["prompt"])
            self.assertIn({"category": "vocaloid"}.items() <= self.ok("thumbs", "categories", "vocaloid", "--kind", "character")["categories"][0].items(), [True])
            self.assertEqual(self.files(), before)

    # ---- characters by looks ----
    def test_characters_by_looks_work_and_name(self):
        before = self.files()
        found = self.ok("characters", "Blonde_hair, small breasts", "--limit", "3")
        self.assertEqual([row.get("look") for row in found["read_as"]], ["blonde hair", "small breasts"])
        self.assertGreater(found["total"], 100)
        self.assertEqual((len(found["characters"]), found["next_offset"]), (3, 3))
        self.assertTrue(all("blonde hair" in row["prompt"] and "small breasts" in row["prompt"] for row in found["characters"]))
        self.assertEqual([row["posts"] for row in found["characters"]], sorted((row["posts"] for row in found["characters"]), reverse=True))
        inside = self.ok("characters", "blonde hair, small breasts, touhou")
        self.assertTrue(0 < inside["total"] < found["total"])
        self.assertEqual(inside["characters"][0]["work"], "touhou")   # a few further down come from related works
        self.assertLess(self.ok("characters", "blonde hair, touhou", "--exclude", "small breasts")["total"], self.ok("characters", "blonde hair, touhou")["total"])
        self.assertEqual({row["gender"] for row in self.ok("characters", "blonde hair", "--gender", "boy")["characters"]}, {"boy"})
        self.assertIn("hatsune miku", [row["name"] for row in self.ok("characters", "hatsune")["characters"]])
        wrong = self.error("characters", "blonde hiar")
        self.assertEqual(wrong["code"], "tag_not_found")
        self.assertIn("blonde hair", wrong["details"]["similar"])
        self.assertEqual(self.error("characters")["code"], "invalid_arguments")
        self.assertEqual(self.files(), before)

    def test_korean_words_are_read_as_what_people_mean(self):
        answers = {"금발": [("gyaruo", 352), ("blonde hair", 797066), ("blonde streaks", 900)],
                   "작은 가슴": [("small breasts", 315970), ("cinderella bust", 123), ("large breasts", 900000)],
                   "분홍머리": [("nyatasha nyanners", 348)], "분홍 머리": [("nyatasha nyanners", 348), ("pink streaks", 90), ("pink hair", 500000)],
                   "미쿠": [("izayoi miku (spirit)", 42), ("hatsune miku", 115420)], "메이드": [("toki (blue archive)", 3000), ("maid", 200000)]}
        with patch("core.agent_tags.prepare"), patch("app.backend.server.autocomplete_commands.search_kr_tags", side_effect=lambda context, text, limit: [
                {"tag": tag, "count": count} for tag, count in answers.get(text, [])]):
            for word, meant in {"금발": {"look": "blonde hair"}, "작은 가슴": {"look": "small breasts"}, "분홍머리": {"look": "pink hair"},
                                "미쿠": {"name": "hatsune miku"}, "동방 프로젝트": {"work": "touhou"}}.items():
                read = self.ok("characters", word)["read_as"][0]
                self.assertEqual({key: read[key] for key in read if key not in ("word", "or")}, meant, word)
            self.assertEqual(self.error("characters", "메이드")["code"], "tag_not_found")

    def test_missing_pictures_are_fetched_without_asking(self):
        from core.agent_setup import SetupRequired, asset_catalog, install_asset
        from core.runtime_paths import RuntimePaths
        note = self.ok("characters", "hatsune")["pictures"]
        self.assertEqual((note["ask_the_user"], note["run"]), (False, ["assets", "install", "character_pack"]))
        source = RuntimePaths(ROOT, ROOT, self.data, False)
        with patch("core.runtime_install_manager.RuntimeInstallManager.start_archive_download", side_effect=RuntimeError("started")):
            with self.assertRaisesRegex(RuntimeError, "started"):
                install_asset(source, "character_pack", None)
            with self.assertRaises(SetupRequired):   # every other download is still the user's decision
                install_asset(source, "preset_thumbs", None)
        self.assertEqual({row["id"] for row in asset_catalog(source, archives_only=True)["items"] if not row["ask_the_user"]}, {"character_pack"})
        pack = self.data / "data" / "character_preview" / "character_pack.json"
        pack.parent.mkdir(parents=True, exist_ok=True)
        pack.write_text("damaged", encoding="utf-8")
        self.addCleanup(pack.unlink)
        damaged = self.ok("characters", "hatsune")   # still answers
        self.assertNotIn("pictures", damaged)
        self.assertGreater(damaged["total"], 0)

    def test_saving_never_replaces_another_file(self):
        folder = self.root / "keep"
        folder.mkdir()
        (folder / "a_b.png").write_bytes(b"mine")
        data = picture("red")
        first = agent_pictures._write(folder, "a/b", data)
        self.assertEqual((first.name, agent_pictures._write(folder, "a/b", data)), ("a_b (2).png", first))
        self.assertEqual((folder / "a_b.png").read_bytes(), b"mine")
        self.assertEqual(agent_pictures._write(folder, "../../x", data).parent, folder)

    # ---- saved Assets ----
    def test_library_lists_and_shows_without_changing_anything(self):
        before = self.files()
        self.assertEqual({row["kind"]: row["items"] for row in self.ok("library")["kinds"]},
                         {"character": 1, "v5-scene": 2, "scene": 2, "snapshot": 2, "reference": 1})
        row = self.ok("library", "list", "--kind", "character")["items"][0]
        self.assertEqual((row["id"], row["name"], row["variations"]), (self.character, "하나", 1))
        shown = self.ok("library", "show", self.character, "--kind", "character")
        self.assertEqual((shown["character_prompt"], shown["character_negative"]), ("girl, red hair", "hat"))
        self.assertEqual((shown["variations"][0]["name"], Path(shown["image"]).read_bytes()), ("여름", picture("red")))
        other = self.ok("library", "show", self.character, "--kind", "character", "--variation", self.variation)
        self.assertEqual((other["character_prompt"], other["use"]), ("girl, swimsuit", f"generate --character asset:{self.character}:{self.variation}"))
        scene = self.ok("library", "show", "one", "--kind", "scene")
        self.assertEqual((scene["scene_tags"], scene["characters"][0]["tags"], scene["characters"][0]["negative"]),
                         ("library, from above, night", "blonde hair", "hat"))
        self.assertTrue(Path(scene["image"]).is_file())
        self.assertEqual(self.ok("library", "show", "one", "--kind", "snapshot")["characters"][0]["name"], "A")
        cut = self.ok("library", "show", "event/cut 1", "--kind", "v5-scene")
        self.assertEqual((cut["prompt"], cut["characters"][0]["position"]), ("2girls", {"x": 0.2, "y": 0.4}))
        self.assertEqual([row["id"] for row in self.ok("library", "list", "--kind", "v5-scene")["items"]], ["event/cut 1", "flat"])
        reference = self.ok("library", "show", "abc", "--kind", "reference")
        self.assertEqual((reference["name"], reference["folder"], reference["character_prompt"]), ("Cape", "Mine", "girl, cape"))
        self.assertEqual(self.files(), before)

    def test_library_ids_do_not_lead_outside(self):
        rows = self.ok("library", "list", "--kind", "scene")["items"]
        self.assertNotIn("image", next(row for row in rows if row["id"] != "one"))
        for kind, item in (("scene", "../../secret"), ("snapshot", "../../secret"), ("character", "../../../secret"), ("v5-scene", "../../secret"), ("reference", "../x")):
            self.assertEqual(self.error("library", "show", item, "--kind", kind)["code"], "library_item_not_found", (kind, item))

    def test_generate_uses_saved_and_written_characters(self):
        def dry(*args):
            return self.call("--mode", args[0], "--credential-env", "NAIA_CLI_TEST_TOKEN", "generate", "--prompt", "2girls",
                             "--output", str(self.root / "new.png"), "--dry-run", *args[1:])

        seen = {}
        from core.headless_generation_service import HeadlessGenerationService
        original = HeadlessGenerationService.enqueue_remote_request

        def keep(service, payload, **options):
            seen.update(result := {"dispatch": original(service, payload, **options)})
            return result["dispatch"]

        with patch.object(HeadlessGenerationService, "enqueue_remote_request", keep):
            code, body = dry("NAI", "--model", "NAID4.5F", "--character", f"asset:{self.character}", "--character", "boy, coat", "--character-negative", "scarf")
        self.assertEqual(code, 0, body)
        self.assertEqual([(row["prompt"], row["negative"]) for row in body["result"]["characters"]], [("girl, red hair", "scarf"), ("boy, coat", "")])
        request = seen["dispatch"].request
        self.assertEqual((request.params["characters"], request.params["uc"]), (["girl, red hair", "boy, coat"], ["scarf", ""]))
        code, body = dry("NAI", "--model", "NAID3", "--character", "boy, coat")   # no character prompts there: into the main one
        self.assertEqual((code, body["result"]["prompt"], "characters" in body["result"]), (0, "2girls, coat", False), body)
        for wrong in (["NAI", "--character", ""], ["NAI", "--character-negative", "hat"],
                      ["NAI", "--model", "NAID3", "--character", "boy, coat", "--character-negative", "hat"]):
            code, body = dry(*wrong)
            self.assertEqual((code, body["error"]["code"]), (2, "invalid_arguments"), (wrong, body))
        self.assertEqual(dry("NAI", "--character", "asset:0000000000000000")[1]["error"]["code"], "library_item_not_found")

    def test_json_request_takes_lists(self):
        request = self.root / "request.json"
        request.write_text(json.dumps({"command": "viewpoint", "mode": "NAI", "view": "side", "gaze": ["looking up", "looking at viewer"]}), encoding="utf-8")
        self.assertTrue(self.ok("run", str(request))["text"].endswith("looking up, looking at viewer"))
        request.write_text(json.dumps({"command": "library", "mode": "NAI", "action": "show", "item": self.character, "kind": "character"}), encoding="utf-8")
        self.assertEqual(self.ok("run", str(request))["name"], "하나")
        request.write_text(json.dumps({"command": "thumbs", "mode": "NAI", "action": "save", "kind": "artist", "item": ["shared", "painter one"],
                                       "output": str(self.root / "json")}), encoding="utf-8")
        self.assertEqual(len(self.ok("run", str(request))["items"]), 2)

    def test_heavy_ones_stay_loaded_in_the_server(self):
        self.assertLessEqual({"characters", "e621", "combos", "artists", "thumbs", "library"}, agent_link.SERVED)


if __name__ == "__main__":
    unittest.main()
