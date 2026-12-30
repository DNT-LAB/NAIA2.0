"""Rows and panels of a comic page (core.agent_comic), without a prompt or an image."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from core import agent_comic, agent_compose, agent_guides, agent_mcp, agent_places  # noqa: E402
from core.agent_places import PlaceError  # noqa: E402


def page(*entries, scene="", rows=None):
    args, people = SimpleNamespace(scene=scene, rows=rows), [{"gender": "girl", **agent_places.read(text)} for text in entries]
    agent_comic.lay_out(args, people)
    return args, people


def spots(people):
    return [(row["place"]["x"], row["place"]["y"]) for row in people]


class Rows(unittest.TestCase):
    PAGE = ("a @ panel 1", "b @ panel 2 left", "c @ panel 2 right", "a @ panel 3")

    def test_unlike_rows_are_written_into_the_prompt(self):
        for scene, rows in (("rain", "1 2 1"), ("4koma, rain", None), ("rain", "1, 2, 1"), ("rain", [1, 2, 1])):
            args, people = page(*self.PAGE, scene=scene, rows=rows)
            self.assertEqual(args.layout, "4koma, comic, the top row is one wide panel, the middle row is split into two panels side by side, the bottom row is one wide panel")
            self.assertEqual((args.scene, spots(people)), ("rain", [(None, .167), (.3, .5), (.7, .5), (None, .833)]))
        self.assertEqual(page("a @ panel 1", "b @ panel 2", scene="comic")[0].layout, "2koma, comic", "equal rows need no words")
        said = "3koma, the top row is split into two panels, the bottom row is one wide panel"
        self.assertEqual(page("a @ panel 1 left", "b @ panel 1 right", "a @ panel 2", scene=said)[0].layout, "3koma, comic", "not twice")

    def test_a_pair_or_two_panels_is_asked(self):
        for scene in ("", "comic", "2koma"):
            with self.assertRaises(PlaceError) as caught:
                page(*self.PAGE, scene=scene)
            self.assertEqual((caught.exception.code, caught.exception.details["rows"]), ("rows_needed", {"one wide panel": "1 1 1", "two panels": "1 2 1"}))
        pairs = ("a @ panel 1 left", "b @ panel 1 right", "c @ panel 2 left", "d @ panel 2 right")
        with self.assertRaises(PlaceError):
            page(*pairs, scene="3koma")   # which of the two rows?
        self.assertEqual(page(*pairs, scene="4koma")[0].layout.count("split"), 2)
        self.assertNotIn("split", page(*pairs, scene="2koma")[0].layout)
        args, people = page(*self.PAGE, rows="1 1 1")
        self.assertNotIn("half", people[1]["place"])
        self.assertEqual(page("a @ panel 1", "b @ panel 2 left", '"Hi" @ panel 2 right')[0].layout, "2koma, comic", "a voice makes no second panel")

    def test_the_number_is_the_row(self):
        with self.assertRaises(PlaceError) as caught:
            page("a @ panel 1", "b @ panel 2 left", "a @ panel 3", "object, phone @ panel 4 right", rows="1 2 1")
        self.assertEqual(caught.exception.details["places"], ["panel 1", "panel 2 left", "panel 2 right", "panel 3"])
        for entries, rows in ((("a @ panel 1", "b @ panel 2"), "1 2"), (("a @ panel 1 center",), "2"), (("a @ panel 1",), "0"), (("a @ panel 1",), "many"), (("a @ left",), "1 1")):
            with self.assertRaises(PlaceError, msg=(entries, rows)):
                page(*entries, rows=rows)

    def test_everything_stays_in_its_panel(self):
        _, people = page("a @ panel 1 far left", "b @ panel 1 far right", "c @ panel 2 top", "d @ panel 2 bottom right", rows="2 1")
        self.assertEqual(spots(people), [(.1, .25), (.9, .25), (None, .625), (.7, .875)])
        _, people = page("a @ panel 1 left", "b @ panel 1 center", "c @ panel 1 right", rows="3")
        for (x, _), row in zip(spots(people), people):
            self.assertTrue(row["place"]["half"][0] <= x <= row["place"]["half"][1])

    def test_a_voice_from_outside(self):
        _, people = page("a @ panel 1", '"Hi" @ panel 1', "b @ panel 2 right", '"Ho" @ panel 2')
        self.assertEqual(people[1]["prompt"], agent_comic.OUTSIDE)
        self.assertEqual([people[1]["place"]["x"], people[3]["place"]["x"]], [.9, .1], "not on somebody")
        self.assertEqual(agent_places.read('"Hi" @ top left')["prompt"], "object, speech bubble", "one picture: it may be hers")

    def test_no_comic_stays_as_it_is(self):
        args, _ = page("a @ left", scene="library, comic")
        self.assertEqual((args.scene, hasattr(args, "layout")), ("library, comic", False))
        args, people = page("a @ 0.2, 0.3", "b @ 0.7, 0.8", scene="2koma, rain")
        self.assertEqual((args.layout, args.scene, spots(people)), ("2koma, comic", "rain", [(.2, .3), (.7, .8)]))

    def test_two_quotes_are_one_line(self):
        self.assertEqual(agent_places.read('girl, "One.", smile, "Two." @ left'), {**agent_places.read('girl, smile, "One. Two." @ left')})


class Again(unittest.TestCase):
    def test_what_somebody_has_and_what_they_do(self):
        first = {"gender": "girl", "prompt": "girl, red hair in a bun, tired dark eyes, navy suit, lanyard, wearing a red scarf, holding a black bag, sitting, smile, hand on hat"}
        kept = agent_compose.same_person(first, ["standing"], "", 1)["prompt"]
        self.assertEqual(kept, "girl, red hair in a bun, navy suit, lanyard, wearing a red scarf, standing")


class Words(unittest.TestCase):
    def test_tags_with_hyphens(self):
        known = {"back-to-back", "one-piece swimsuit", "smile"}
        read = agent_compose.read_words(None, None, "back to back, one piece swimsuit, smile, holding a very big smile", known.__contains__)
        self.assertEqual([row["tag"] for row in read], ["back-to-back", "one-piece swimsuit", "smile", ""])


class Guide(unittest.TestCase):
    def test_the_example_is_right(self):
        text = agent_guides.guide("comic")["text"]
        example = json.loads(re.search(r'\{"rows".*?\]\}', re.sub(r"\n\s*", " ", agent_comic.GUIDES["comic"]), re.DOTALL)[0])
        args, people = page(*example["characters"], scene=example["scene"], rows=example["rows"])
        self.assertIn("middle row is split", args.layout)
        self.assertEqual([row["place"]["named"] for row in people], ["panel 1", "panel 2 left", "panel 2 right", "panel 3"])
        self.assertLess(len(text), 5000, "a small model reads it whole")
        with self.assertRaises(PlaceError):
            agent_guides.guide("poem")

    def test_people_get_a_distance(self):
        """What the guide calls 5, 10 or 15 to 20 cells apart is that far in the picture, and nobody shares a cell."""
        lines = {found[1].strip(): found[2] for found in re.finditer(r"(?m)^    (\S.*?)\s{2,}(.*)$", agent_guides.guide("places")["text"])}
        for start, low, high in (("hugging", .2, .2), ("talking", .4, .4), ("facing off", .6, .9), ("three", .4, .9), ("four", .4, .9)):
            groups = [re.findall(r"\bgrid [A-Y][0-9]+\b", part) for part in next(text for name, text in lines.items() if name.startswith(start)).split(";")]
            for cells in groups:
                points = [agent_places.place(cell) for cell in cells]
                near = min(((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2) ** .5 for at, a in enumerate(points) for b in points[at + 1:])
                self.assertTrue(low - .001 <= near <= high + .001, (start, cells, near))
        self.assertIn("2+ PEOPLE", agent_mcp.TOOLS["generate"][1]["characters"]["description"])

    def test_the_tools_lead_to_it(self):
        self.assertIn('["guide", "comic"]', agent_mcp.TOOLS["generate"][1]["characters"]["description"])
        self.assertEqual(agent_mcp.command("more", {"words": ["guide", "comic"]}, Path(".")), ["guide", "comic"])
        self.assertIn("--rows=1 2 1", agent_mcp.command("generate", {"characters": ["rumia @ panel 1"], "rows": "1 2 1"}, Path(".")))


if __name__ == "__main__":
    unittest.main()
