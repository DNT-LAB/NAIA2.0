"""Discover, describe and invoke NAIA capabilities as JSON.

Start with capabilities overview/search/describe/audit. call and batch invoke
registered transports on a live backend, using that backend's state and credentials.
Convenience commands (all others) own a separate serverless session that starts from the
settings the app last saved; they do not define the full feature boundary.

The user only chats; these commands are yours. Never write a command, an option, a tool name or an id such as r6 in an answer, and do not
explain how the CLI works unless they ask about the CLI. Say what you found in their language, name tags and prompt text when that helps, and
offer to do the next step yourself ("Shall I draw the second scene?").

Which command for which question:
  what does this character look like, who has blonde hair, girls of Blue Archive   characters "maiden (nikke)" | "blonde hair, small breasts"
                                                                                   (show its `picture` file in the chat)
  any, random ones of them (again = others)                                        characters "small breasts" --random --limit 8
  let me look through all of them and choose                                       characters "..." --page
  draw it with this picture as character, style or outfit reference (캐릭터        generate --scene "..." --reference "C:/a.png" (or "NAME, style, 0.6")
  레퍼런스, Precise Reference; NovelAI V4.5 and V5); what the user saved for that    library list --kind reference
  which characters did I choose there                                              characters --picked
  open the remote (리모컨 띄워줘), the small window beside the chat                remote
  draw it with what I picked (고른 걸로 그려줘)                                    generate --picked (what was it: picked)
  look up scene, pose or tag questions before answering (Draft, dictionary, E621) draft "비, 우산, 까치발로 서기" (the user's own words)
  more of it, narrower; draw it                                                    draft "밤" --from r1; generate --scene "" --from r1 (or r1.2)
  what is the tag for this (Korean or English) word                                tags "도서관, 책"
  how many posts have these tags                                                   search "tag, tag"
  ideas for an outfit, pose, expression, background                                preset-sets search <word> --kind outfit
  draw something / draw this character                                             generate --scene "library, reading" --character "shiroko (blue archive)"
  the user described the picture (who does what, where, clothes, light)            generate --no-post --scene "rain, night, neon lights, ..." (in English)
  two or more people in one picture: each with a place (25x25, guide places)      generate --scene "talking" --character "A @ grid H13" --character "B @ grid R13"
                                                                                   (random --scene ...: only the prompt)
  is everything ready to generate                                                  setup
For a scene question, start with draft in the user's words. Read intent. For unresolved terms, ask only if ambiguous,
then call draft --from ID --resolve '[{"ko":"original span","en":"English meaning"}]'. Use exact_posts for all conditions.
Use --depth 1..5 for ranked Draft steps. Each shows the exact post count after adding a tag and lift vs the whole index.
Use --from r6.2 to select the first two additions. A random scene picks a path before its source post. Check in_prompt
and preset_additions separately. --leave-out removes suggested details on this call. Preserve the preset.
For common companions and weapon tags of one named character use characters NAME --deep. This reads the full matching archive.
For an image use --scene in short English phrases with the actions and objects intact. NAIA places the characters and adds the preset.
When the user has described the picture (who does what, where, clothes, light), add --no-post: nothing is borrowed. --prompt sends exactly your words, without the preset's artists and quality tags: only for a prompt the user dictated.
explore turns the user's words into tags, counts the posts that have them, and lists tags to add and usual scenes. A part without a tag is
said back: give it as a short English phrase, it is written into the prompt. Never conclude from one empty search that no tag exists.
Korean slang and idioms work offline. Keep the action with the comparison ("개같이 엎드려"). Use hints to interpret the request,
never paste a dictionary explanation into the prompt. Kiwi is optional for unusual spellings and short words in context.
`options` shows and changes how --scene works, for this session. When a name fits several characters the answer is `character_unclear`
with a numbered picture: show it, ask the user, and repeat the command with the number. --dry-run shows a prompt; the same command without
it makes that one.
Use --cases for separate searches, prompts or images in one call. --people is per image. --count counts images or prompts.
A preset named with --scene or --cases stays selected for this session after success. Add --preset-once for a one-off.

Start a task with `setup`: it says which image engine (NovelAI, WebUI, ComfyUI) would be used and lists everything
missing, each with a question for the user (`ask`) and the command to run on their answer (`then`). When several engines
are set up and the user did not name one, ask them; `connections use <engine> [--preset NAME]` remembers the answer. Any setup error has
the same `needs` list and `resume`, the stopped command. While something is undecided `setup` also opens a page in the user's
browser where they can choose by clicking; `setup --wait` returns as soon as they did. `setup --page` opens it at any time:
run it when the user asks to open "the web" or "the page". Start NAIA itself only if they explicitly ask for the NAIA program or
the NAIA web app.

Every result names the NAIA folder it used (`profile`). See `profile` and `workflow status`
first when a model, preset or workflow is not the expected one. Typical flow:
  setup -> draft "the user's words" -> generate --scene "" --from r1 --character NAME
By hand: search "tag, tag", or event-map narrow --include "tag, *tag" --exclude "tag"; then generate --random with the same conditions.
An explore, search or narrow result has a short name (r1); --from r1 continues it. `page` gives the user an address that shows this
session's images. Commands run in a resident server that starts by itself; if a call is cut off, look at `jobs` and
`session` before repeating it. Several conversations at once: give each its own --session NAME.
Images carry their prompt, seed and model; read them back with `inspect <image>`.

preset-sets is the read-only browser for the web UI's /의상 · /자세 · /표정 · /배경 popup: ready-made tag sets
(outfit, pose, two-person, expression, background). Typical flow:
  preset-sets kinds -> categories --kind K -> seeds --kind K --category C
  -> sets --kind K --seed S -> use a set's "text" in a prompt
  (or: search <tag or Korean name>, text --id <set id>, random --kind K [word] [--seed S] [--count N]).
It never generates, spends Anlas or writes user data. `presets` is a different thing:
saved generation settings.

Helper tools, all read-only: e621 (what an e621 tag means and a test prompt), viewpoint (camera and gaze as prompt tags),
combos (tags that go with yours), artists (who draws these tags), thumbs (the app's sample pictures of style tags, artists,
characters and presets; save writes them as files so that you can look at them), library (what the user saved in Assets:
characters, scenes, looks, reference pictures). `assets` is only about downloads.

Questions about characters ("who has blonde hair", "girls of Blue Archive"): `characters "blonde hair, small breasts"`. It searches the
app's character data. `search` and `tags` count posts and find tag names; they do not answer such questions.
"""
from __future__ import annotations

import argparse
from collections import deque
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
import hashlib
import io
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import sys
import tempfile
import time
from typing import Any
import uuid

# Set by core.agent_server only: resources that outlive a command, and the job being run.
RESIDENT: Any = None
JOB: Any = None


class CliError(ValueError):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code, self.details = code, details


# Tag-set kinds of the preset catalog, in the web UI's tab order: kind -> (UI label, meaning).
PRESET_SET_KINDS = {
    "outfit": ("의상", "Outfit: clothing tags that are worn together"),
    "event": ("자세", "Pose/action of one character"),
    "link": ("2인", "Interaction between two characters"),
    "expression": ("표정", "Facial expression"),
    "scene": ("배경", "Background/scene"),
}
EVENT_MAP_ACTIONS = ("state", "suggest", "narrow", "explore", "sample", "browse", "tree", "describe")
EVENT_MAP_NEEDS = {"suggest": "query", "describe": "query", "explore": "pins", "browse": "group"}
PRESET_SET_ACTIONS = ("kinds", "categories", "seeds", "sets", "search", "text", "random")
_PRESET_SET_NEEDS = {"categories": ("kind",), "seeds": ("kind",), "sets": ("kind", "seed"),
                     "search": ("query",), "text": ("id",), "random": ("kind",)}


PROVIDER_FAILURES = {"batch_incomplete", "provider_rejected_workflow"}


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise CliError("invalid_arguments", message)


def parser() -> argparse.ArgumentParser:
    p = JsonParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--user-data", help="Existing NAIA user-data directory (default: see `profile`)")
    p.add_argument("--credentials-file", help="Existing secure_tokens.json; contents are never printed")
    p.add_argument("--mode", choices=["NAI", "WEBUI", "COMFYUI"],
                   help="Image engine for this command (default: the session's choice, see `connections`)")
    p.add_argument("--session", help="Name of the conversation whose engine choice, results and images are used "
                                     "(default: NAIA_CLI_SESSION, or \"default\")")
    p.add_argument("--credential-env", help="Read a credential from this environment variable, without saving it")
    p.add_argument("--log", help="Append service diagnostics (secrets removed) to this .log or .txt file")
    commands = p.add_subparsers(dest="command", required=True)
    profile = commands.add_parser("profile", help="Show which NAIA folder is used and why; save or clear the choice")
    profile.add_argument("action", choices=["status", "use", "clear", "share"], nargs="?", default="status")
    profile.add_argument("path", nargs="?", default="", help="use: the NAIA folder to work in from now on. share: a NAIA folder "
                         "elsewhere whose tag archive and event map may be read, so they are not downloaded again")
    p.add_argument("--no-server", action="store_true", help="Run in this process instead of the resident CLI server")
    p.add_argument("--no-wait", action="store_true", help="Return a job id at once; `jobs <id>` has the answer")
    jobs = commands.add_parser("jobs", help="Commands the CLI server ran or is running; with an id, its full answer")
    jobs.add_argument("job", nargs="?", default="")
    jobs.add_argument("--cancel", action="store_true", help="Stop before the next image. The image being made is finished and kept")
    server = commands.add_parser("server", help="The resident CLI server (starts by itself, ends after 30 idle minutes)")
    server.add_argument("action", choices=["status", "stop"], nargs="?", default="status")
    page = commands.add_parser("page", help="Address of a page on this PC that shows this session's images")
    page.add_argument("--open", action="store_true", help="Also open it in the user's browser")
    commands.add_parser("serve", help="(internal) run as the resident server")
    guide = commands.add_parser("guide", help="Read before the first of its kind: comic (several panels, speech bubbles), places (who stands where), "
                                                "reference (draw after a picture: person, style or clothes), inpaint (change a part), style (artist samples, the user's own look), novelai (what it can do, official links), extend (own tools of the user)")
    guide.add_argument("topic", nargs="?", default="comic", help="comic, places, reference, inpaint, style, novelai or extend")
    mcp = commands.add_parser("mcp", help="The same as a few permanent tools for an agent (MCP over stdio)")
    mcp.add_argument("--config", action="store_true", help="Print the entry for the agent's MCP configuration instead of starting")
    connections = commands.add_parser("connections", help="Which engines (NAI, WEBUI, ComfyUI) are set up, which was used last, "
                                                          "what answers now, and the question to ask; `use` remembers the answer")
    connections.add_argument("action", choices=["status", "use"], nargs="?", default="status")
    connections.add_argument("engine", choices=["", "NAI", "WEBUI", "COMFYUI"], nargs="?", default="")
    connections.add_argument("--model", help="use: also remember this model for the engine")
    connections.add_argument("--preset", help="use: also remember this preset for the engine, with its own model, size and sampling")
    connections.add_argument("--app-preset", action="store_true", help="use: follow the app's current preset again")
    setup = commands.add_parser("setup", help="Everything the engine still needs, in one answer, with the questions for the user, and a "
                                              "page where they can answer by clicking (it opens by itself while something is undecided). Installs nothing")
    setup.add_argument("--wait", action="store_true", help="Wait up to 90 seconds until the user answered on the page or in the app")
    setup.add_argument("--page", action="store_true", help="Open the page now, also if nothing is undecided or it is open already")
    setup.add_argument("--no-open", action="store_true", help="Only return the page's address, do not open the browser")
    for option, kind in (("--every-model", {"action": "store_true"}), ("--app-preset", {"action": "store_true"}), ("--preset", {})):
        setup.add_argument(option, help=argparse.SUPPRESS, **kind)   # the setup page's previews
    for sub in (connections, setup):
        sub.add_argument("--check", action="store_true", help="Also contact NovelAI and addresses on other computers")
    session = commands.add_parser("session", help="What this conversation keeps: engine, results (r1..), images (g1..)")
    session.add_argument("action", choices=["show", "clear"], nargs="?", default="show")
    options = commands.add_parser("options", help="How --scene makes prompts in this session: where they come from, where characters go, "
                                                  "whose looks are taken out")
    options.add_argument("action", choices=["show", "set", "reset"], nargs="?", default="show")
    options.add_argument("name", nargs="?", default="")
    options.add_argument("value", nargs="?", default="")
    workflow = commands.add_parser("workflow", help="ComfyUI: show the workflow and model really used, list server models, change them")
    workflow.add_argument("action", choices=["status", "models", "use", "load", "set-model"], nargs="?", default="status")
    workflow.add_argument("target", nargs="?", default="", help="use: custom|bypass|default; load: file; set-model: model file name; models: filter")
    workflow.add_argument("--apply", action="store_true", help="Write the change to the user's profile; without it only the plan is shown")
    workflow.add_argument("--keep-preset", action="store_true", help="set-model: leave the current preset's model as it is")
    workflow.add_argument("--force", action="store_true", help="set-model: accept a name the server does not list")
    search = commands.add_parser("search", help="Count and sample posts of the tag archive; no prompt is made. Which characters have some looks: characters")
    explore = commands.add_parser("explore", aliases=["draft"], help="Draft Mode: look up words, posts, tags to add and usual scenes before answering")
    explore.add_argument("--research", action="store_true", help="Also check the tag dictionary and E621. draft enables this by default")
    explore.add_argument("--resolve", help="With --from, JSON list of {ko, en} pairs. Only use literal:true for a user-confirmed free phrase")
    explore.add_argument("query", nargs="?", default="", help="The user's own words, untranslated, one thing per comma: \"비, 우산, 까치발\"; "
                         "an English phrase for what no tag says. With --from: what to add")
    explore.add_argument("--limit", type=int, default=8, help="Tags to add that are shown")
    event_map = commands.add_parser("event-map", help="Tags that really occur together: find, explore and sample")
    event_map.add_argument("action", choices=EVENT_MAP_ACTIONS, nargs="?", default="state")
    event_map.add_argument("query", nargs="?", default="", help="narrow: show only remaining tags with this word; suggest: word, or several with commas (English or Korean); describe: tag")
    for name, text in (("group", "browse/narrow: group id from state"), ("subcategory", "browse: subcategory id"),
                       ("d1", "tree: branch"), ("d2", "tree: group"), ("d3", "tree: section")):
        event_map.add_argument("--" + name, default="", help=text)
    event_map.add_argument("--sort", choices=["mix", "lift", "posts"], help="explore (default lift), narrow (default mix)")
    inspect_image = commands.add_parser("inspect", help="Read prompt, seed, model and workflow from an image file")
    inspect_image.add_argument("image")
    image = commands.add_parser("image", help="The user's own past pictures: opens those that fit their words in their browser, where they can also make "
                                              "one again. Returns only how many; what is in them stays with the user")
    image.add_argument("words", nargs="?", default="", help="The user's own words, untranslated: \"어제 만든 미쿠 그림\", \"3번 다시 만들어줘\"")
    image.add_argument("--change", help="To change a part of one (see `guide inpaint`; larger or neater needs only the words): what shall be there, as English tags. The user paints the place and starts it")
    image.add_argument("--picture", help="With --change: g1 (an image of this session) or a file the user gave, instead of the one the words mean")
    image.add_argument("--no-open", action="store_true", help="Only give the page's address, open no browser")
    wildcards = commands.add_parser("wildcards", help="List wildcards, or the lines of one")
    wildcards.add_argument("name", nargs="?", default="")
    wildcards.add_argument("--query", default="", help="Part of a wildcard name")
    for sub in (search, event_map, wildcards):
        sub.add_argument("--limit", type=int, default=3 if sub is search else 20)
        if sub is not search:
            sub.add_argument("--offset", type=int, default=0)
    capabilities = commands.add_parser("capabilities", help="Discover, describe and audit the full registered/source capability catalog")
    capabilities.add_argument("action", choices=["overview", "list", "search", "describe", "audit"], nargs="?", default="overview")
    capabilities.add_argument("query", nargs="?", default="", help="Search terms or capability ID")
    capabilities.add_argument("--kind", default="", choices=["", "http", "websocket", "module", "service", "python", "frontend", "shell"])
    capabilities.add_argument("--offset", type=int, default=0)
    capabilities.add_argument("--limit", type=int, default=30)
    capability_target = capabilities.add_mutually_exclusive_group()
    capability_target.add_argument("--server", help="Inspect the actual live backend; omitted means source-only discovery")
    capability_target.add_argument("--standalone", action="store_true", help="Inspect a private command-scoped runtime using existing local data")
    capabilities.add_argument("--timeout", type=float, default=60)
    capabilities.add_argument("--details", action="store_true", help="Include full audit gaps and file coverage")
    capabilities.add_argument("--output", help="Write full discovery JSON to a new file")
    call = commands.add_parser("call", help="Invoke a discovered HTTP/WebSocket/module capability on a live backend")
    call.add_argument("capability", help="ID returned by capabilities; e.g. http:GET:/api/thumb/state")
    batch = commands.add_parser("batch", help="Invoke a JSON array of discovered operations in one connected session")
    for sub in (call, batch):
        target = sub.add_mutually_exclusive_group()
        target.add_argument("--server", default="http://127.0.0.1:7243")
        target.add_argument("--standalone", action="store_true", help="Run existing routes in a private CLI session; no running web server required")
        sub.add_argument("--input", default="{}" if sub is call else "-", help="JSON, @file.json or - for stdin")
        sub.add_argument("--timeout", type=float, default=60)
        sub.add_argument("--observe", type=float, default=0, help="Observe WebSocket events after dispatch, in seconds (0..300)")
    call.add_argument("--output", help="Save an HTTP response (including binary images) to a new file")
    run = commands.add_parser("run", help="Read a JSON request object from a file or stdin (-)")
    run.add_argument("request", help="JSON file path, or - for stdin")
    commands.add_parser("auth", help="Report credential availability; does not call a provider")
    commands.add_parser("models", help="Offline model catalog, differences, constraints and exact selection keys")
    assets = commands.add_parser("assets", help="Inspect required downloads; install only after item-specific user approval")
    assets.add_argument("action", choices=["list", "install"], nargs="?", default="list")
    assets.add_argument("item", nargs="?", default="")
    assets.add_argument("--approve-download", help="Exact asset ID approved by the user; never infer consent from the original task")
    presets = commands.add_parser("presets", help="List presets (saved generation settings), or inspect one with --name")
    presets.add_argument("--name")
    preset_sets = commands.add_parser(
        "preset-sets", help="Browse ready-made tag sets (outfit/pose/two-person/expression/background) and get "
                            "prompt text for one; read-only. Not the generation settings of `presets`")
    preset_sets.add_argument("action", choices=PRESET_SET_ACTIONS, nargs="?", default="kinds")
    preset_sets.add_argument("query", nargs="?", default="", help="search, random: English tag or Korean name")
    preset_sets.add_argument("--kind", choices=list(PRESET_SET_KINDS), help="Required except for kinds/search/text")
    preset_sets.add_argument("--category", default="", help="Category name exactly as returned by categories")
    preset_sets.add_argument("--subcategory", default="", help="Subcategory name exactly as returned by categories")
    preset_sets.add_argument("--seed", default="", help="Seed tag naming a group of sets (from seeds/search); not an image seed")
    preset_sets.add_argument("--pool", default="", help="Pool returned with a seed; empty = the normal merged pools")
    preset_sets.add_argument("--id", default="", help="Set id (from sets/search) for text")
    preset_sets.add_argument("--include-separate", action="store_true",
                             help="search/seeds/random: also use the separately listed pools (rows whose pool is not empty)")
    preset_sets.add_argument("--random-seed", type=int, help="random: make the pick repeatable")
    preset_sets.add_argument("--count", type=int, default=1, help="random: that many different sets")
    preset_sets.add_argument("--limit", type=int, default=50)
    preset_sets.add_argument("--offset", type=int, default=0)
    tags = commands.add_parser("tags", help="Search the existing English/Korean tag index")
    tags.add_argument("query")
    tags.add_argument("--limit", type=int, default=20)
    from core import agent_characters, agent_extras, agent_look, agent_pictures, agent_remote, agent_style
    agent_characters.add_command(commands)
    agent_look.add_command(commands)
    agent_extras.add_commands(commands)
    agent_pictures.add_commands(commands)
    agent_style.add_command(commands)
    agent_remote.add_command(commands)
    composing = []
    for name in ("random", "generate"):
        sub = commands.add_parser(name, help="Compose Draft prompts or use an explicit archive query" if name == "random" else "Generate and save one image")
        sub.add_argument("--preset", help="Omit to use the preset chosen for this session, or else the app's current preset and settings")
        keeping = sub.add_mutually_exclusive_group()
        keeping.add_argument("--remember-preset", action="store_true", help="Keep --preset for this session and engine after success (default with --scene and --cases)")
        keeping.add_argument("--preset-once", action="store_true", help="Apply --preset only to this call, including a scene or a batch")
        sub.add_argument("--query", default="", help="Existing search syntax: comma AND, {a|b} OR, *exact; not ratings")
        sub.add_argument("--count", type=int, default=1, help="Number of different prompts/images (random: 1..100, generate: 1..50)")
        sub.add_argument("--negative", help="Override the preset negative, including an empty string")
        sub.add_argument("--model", help="NAI: namespaced ID such as nai:NAID5F; run models for valid choices")
        sub.add_argument("--width", type=int)
        sub.add_argument("--height", type=int)
        sub.add_argument("--steps", type=int)
        sub.add_argument("--cfg", type=float)
        sub.add_argument("--seed", type=int, help="Image generation seed")
        sub.add_argument("--character", action="append", default=[], help="A character: just the name as in `characters`, or its number in the last "
                         "list; its looks are added from the character data. Or a description \"girl, black hair, red eyes\", or asset:ID[:VARIATION] "
                         "for one saved in Assets (see library). One per character. 25x25: grid A1 to grid Y25. Side by side "
                         "(\"rumia @ grid H13\", \"flandre scarlet @ grid R13\"). Last image: \"C1 @ nudge left\". See `guide places`")
        sub.add_argument("--rows", help="Comic (see `guide comic`): panels in each row from the top, \"1 2 1\", with --character \"... @ panel 2 left\"")
        if name == "generate":
            sub.add_argument("--reference", action="append", default=[], help="NovelAI V4.5 and V5: draw it after this picture (Character Reference). "
                             "\"PICTURE[, AS][, same outfit][, STRENGTH][, fidelity N]\": PICTURE = a file, a name or number from library list --kind "
                             "reference, g1 (an image of this session) or asset:ID; AS = character (default; with the clothes, \"character, clothes off\" when they change), style, outfit (V5), "
                             "character+style. Read `guide reference` for which one the user means. "
                             "Strength 0-1, on V5 up to 5 (default 1). Repeatable; each costs 5 Anlas per image, also when the image is free")
        sub.add_argument("--picked", action="store_true", help="With what the user handed over in the remote (\"고른 걸로 그려줘\"); --scene adds what they say "
                         "besides. `picked` shows it")
        source = sub.add_mutually_exclusive_group()
        source.add_argument("--scene", help="What the user wants to see, without the characters' looks: \"library, reading\" (English or Korean; "
                            "empty: anything). The prompt is made from a real post with these tags. The normal way to make an image")
        sub.add_argument("--no-post", action="store_true", help="With --scene, for this call: only these tags, the characters and the preset. For a picture "
                         "the user has described (who does what, where, clothes, light). Otherwise a random post fills in what they did not say; a scene of five or more things borrows nothing anyway")
        sub.add_argument("--leave-out", default="", metavar="TAGS", help="With --scene: tags of the random post to drop because they have nothing to do with "
                         "the wish (made_from.from_the_post lists them). Relations, chibi, comic and other manners of drawing go by themselves")
        if name == "generate":
            source.add_argument("--random", action="store_true", help="Compose as for random, then generate. Use --query or --parquet for the archive")
            source.add_argument("--plan", help="Reuse a checked multi-scene preview of this session once, without retyping the cases")
            source.add_argument("--prompt", help="Exactly this prompt, without the preset's own tags; for a prompt the user dictated")
            source.add_argument("--like", metavar="FILE", help="NovelAI: with the prompt and all settings written in this NovelAI picture, and a new seed")
            source.add_argument("--again", action="store_true", help="With --artists: the picture of the last samples once more, same post and seed")
            sub.add_argument("--artists", action="append", default=[], help="NovelAI: a sample with these artists instead of the preset's, \"wlop:0.85, ask (askzy):0.5\" "
                             "(also: none, preset). Repeat it, up to 12, to get one image per mix, all of the same picture, for the user to compare. Read `guide style` first")
            sub.add_argument("--size", choices=("app", "random", "post", "preset"), default="app",
                             help="Without --width/--height. app (default): as the user's Rnd Res and Auto Res switches in the app say; random: one of "
                                  "the user's sizes by chance (Rnd Res); post: the shape of the source post (Auto Res); preset: the preset's size")
            sub.add_argument("--same-seed", action="store_true", help="--like: also with its seed")
            sub.add_argument("--fix", action="store_true", help=argparse.SUPPRESS)   # --like, from the page where a part was painted
            sub.add_argument("--output", help="New PNG path; existing files are never overwritten. Omit it unless the user named a place: "
                             "the image then goes into the cli_images folder of the NAIA folder")
            sub.add_argument("--workflow", default="current",
                             help="ComfyUI: current, custom, bypass, default, or a workflow file; for this call only")
            sub.add_argument("--character-negative", action="append", default=[], help="NAI: negative prompt of the character in the same place")
            sub.add_argument("--dry-run", action="store_true", help="Show the request and its cost only. The same command without it then makes "
                             "exactly the shown prompts")
        composing.append(sub)
    search.add_argument("query", nargs="?", default="", help="Existing search syntax: comma AND, {a|b} OR, *exact; not ratings")
    for sub in (*composing, explore):
        sub.add_argument("--depth", type=int, choices=range(1, 6), help="Draft: number of successive tag choices. Each reports exact support and lift")
        sub.add_argument("--people", type=int, choices=range(1, 6), help="People in one picture, regardless of gender. For a specific cast give characters or count tags instead")
        example = '[{"scene":"rain","people":2},{"scene":"sun"}]' if sub is explore else '[{"scene":"rain","count":2},{"scene":"sun"}]'
        sub.add_argument("--cases", help=f"Independent scenes as one JSON array, e.g. {example}. Shared options apply to each")
    for sub in (*composing, search, event_map, explore):
        everything = sub is search
        sub.add_argument("--exclude", default="", help="Terms or tags to leave out")
        sub.add_argument("--ratings", help="Allowed ratings, e.g. g or gsqe (default: "
                                           f"{'gsqe' if everything else 'g'}). The only way to filter by rating")
        if not everything:
            sub.add_argument("--from", dest="from_result", default="", metavar="RESULT",
                             help="Continue a result of this session (r1, from explore, search or event-map narrow; r1.2: the second scene of "
                                  "explore): its conditions, plus any given here")
        sub.add_argument("--random-seed", type=int, help="Seed Python/NumPy prompt sampling separately from image seed")
        sub.add_argument("--no-permanent-exclude", action="store_true",
                         help="Do not apply the app's standing exclusion line (reported as permanent_exclude; never applied to --parquet)")
        if sub not in (event_map, explore):
            sub.add_argument("--parquet", action="append", default=[], help="Input parquet file or folder instead of the archive; repeatable")
        if sub is not search:
            sub.add_argument("--include", default="", help="Event map, as in the app's Draft Mode: comma list of words that must be "
                             "part of a tag name on the post, or *name for exactly that tag. --exclude then works the same way")
            sub.add_argument("--pins", default="", help="Event map: comma list of exact tag names that must all be on the post")
            sub.add_argument("--persons", default="", help="Event map: person groups such as 1girl_solo (see event-map state)")
    return p


# Commands whose positional words come after the options in a JSON request.
_POSITIONALS = {"tags": ("query",), "explore": ("query",), "search": ("query",), "event-map": ("action", "query"), "profile": ("action", "path"),
                "workflow": ("action", "target"), "connections": ("action", "engine"), "setup": (), "session": ("action",), "options": ("action", "name", "value"), "jobs": ("job",),
                "server": ("action",), "page": (), "guide": ("topic",), "look": ("image",), "inspect": ("image",), "image": ("words",), "wildcards": ("name",), "picked": (), "remote": ("action", "query"),
                "e621": ("action", "query"), "viewpoint": (), "combos": ("query",), "artists": ("query",), "characters": ("query",),
                "thumbs": ("action", "query"), "library": ("action", "item"), "save": ("what", "name")}
# Options that may be given several times; a JSON request writes them as a list.
_REPEATED = {"parquet", "extra", "gaze", "item", "character", "character_negative", "reference", "artists"}
_DEFAULT_ACTIONS = {"event-map": "state", "profile": "status", "workflow": "status", "connections": "status", "session": "show", "options": "show", "server": "status",
                    "e621": "categories", "thumbs": "kinds", "library": "kinds", "remote": "open"}
_FLAGS = {"random", "dry_run", "details", "standalone", "include_separate", "apply", "keep_preset", "force", "no_permanent_exclude", "check", "cancel", "open", "wait", "page", "no_open", "app_preset", "picked", "same_seed", "again", "replace", "research", "remember_preset", "preset_once", "deep"}


def parse_args(argv=None):
    args = _parse(argv)
    if args.command == "draft":
        args.command, args.research = "explore", True
    if (args.command in ("random", "generate") and args.from_result and args.scene is None
            and (args.people or args.depth) and not getattr(args, "prompt", None)):
        args.scene = ""
    # The bare prompt-only draw and its generation must choose the same source.
    if ((args.command == "random" or args.command == "generate" and args.random)
            and args.scene is None and not any((args.query, args.parquet, args.include, args.pins, args.persons,
                                                args.from_result, args.cases, args.picked, args.no_post, args.leave_out, args.character))):
        args.scene = ""
    if args.command in ("random", "generate") and args.preset and not args.preset_once and (args.scene is not None or args.cases):
        args.remember_preset = True
    args.engine_from = "argument" if args.mode else None   # settled in respond(), where the session is known
    if hasattr(args, "ratings"):
        args.ratings_given = args.ratings is not None
        args.ratings = args.ratings if args.ratings_given else ("gsqe" if args.command == "search" else "g")
    return args


def _parse(argv):
    args = parser().parse_args(argv)
    args.from_request = False
    if args.command != "run":
        return args
    try:
        raw = sys.stdin.read() if args.request == "-" else Path(args.request).read_text(encoding="utf-8-sig")
        request = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise CliError("invalid_request", "Cannot read JSON request") from exc
    if not isinstance(request, dict) or request.get("command") not in {"auth", "models", "assets", "presets", "preset-sets", "tags", "random", "generate", "capabilities", "call", "batch", "draft", *_POSITIONALS}:
        raise CliError("invalid_request", "Request must be an object with a supported command")
    tokens = []
    request = dict(request)
    command = request.pop("command")
    if command == "draft":
        command, request["research"] = "explore", True
    for key in ("user_data", "credentials_file", "credential_env", "mode", "session", "log"):
        value = request.pop(key, getattr(args, key))
        if value is not None:
            tokens.extend(["--" + key.replace("_", "-"), str(value)])
    tokens.append(command)
    if command == "capabilities":
        tokens.extend([str(request.pop("action", "overview")), str(request.pop("query", ""))])
    elif command == "assets":
        tokens.extend([str(request.pop("action", "list")), str(request.pop("item", ""))])
    elif command == "call":
        tokens.append(str(request.pop("capability", "")))
    elif command == "preset-sets":
        tokens.extend([str(request.pop("action", "kinds")), str(request.pop("query", ""))])
    words = [str(request.pop(key, _DEFAULT_ACTIONS.get(command, "") if key == "action" else ""))
             for key in _POSITIONALS.get(command, ())]
    if "from" in request and command in {"random", "generate", "event-map", "explore", "save"}:
        tokens.append("--from=" + str(request.pop("from")))
    for key, value in request.items():
        if (key in {"cases", "resolve"} and isinstance(value, list)) or (key == "input" and command in {"call", "batch"} and isinstance(value, (dict, list))):
            value = json.dumps(value, ensure_ascii=False)
        if key in _FLAGS:
            if not isinstance(value, bool):
                raise CliError("invalid_request", f"{key} must be a JSON boolean")
            if value:
                tokens.append("--" + key.replace("_", "-"))
            continue
        if isinstance(value, list) and key in {"include", "pins", "persons", "exclude"} and all(isinstance(item, str) for item in value):
            value = ", ".join(value)
        values = value if isinstance(value, list) and key in _REPEATED else [value]
        for item in values:
            if key == "reference" and isinstance(item, dict):
                item = json.dumps(item, ensure_ascii=False)
            if isinstance(item, (dict, list, bool)) or item is None:
                raise CliError("invalid_request", f"Invalid value for {key}")
            # Equals keeps a prompt starting with '-' from being parsed as a flag.
            tokens.append("--" + key.replace("_", "-") + "=" + str(item))
    if words:
        tokens.extend(["--", *words])
    given, args = args, parser().parse_args(tokens)
    args.from_request, args.no_server, args.no_wait = True, given.no_server, given.no_wait
    return args


def check_log(args):
    """--log appends, so it must never be able to reach a settings, preset or image file."""
    if args.log and Path(args.log).suffix.lower() not in {".log", ".txt"}:
        args.log, given = None, args.log
        raise CliError("invalid_arguments", f"--log needs a .log or .txt file: {given}")


def validate(args):
    check_log(args)
    if args.command == "characters":
        if not args.deep and (args.parquet or args.ratings_given):
            raise CliError("invalid_arguments", "Use --deep with character ratings or parquet files")
        if args.deep and (not args.query.strip() or args.picked or args.page or args.random or args.offset or not args.ratings
                          or set(args.ratings) - set("gsqe")):
            raise CliError("invalid_arguments", "Character research needs one name and ratings g, s, q or e")
    if getattr(args, "plan", None) is not None:
        defaults = parse_args(["generate"])
        allowed = {"plan", "mode", "session", "user_data", "credentials_file", "credential_env", "engine_from", "log",
                   "output", "from_request", "dry_run", "no_server", "no_wait"}
        if not args.plan or any(getattr(args, name) != value for name, value in vars(defaults).items() if name not in allowed):
            raise CliError("invalid_arguments", "Use --plan with the preview id alone, without new scene or settings")
        return
    if getattr(args, "preset_once", False) and not args.preset:
        raise CliError("invalid_arguments", "--preset-once needs --preset")
    if getattr(args, "remember_preset", False) and not args.preset:
        raise CliError("invalid_arguments", "--remember-preset needs --preset")
    if getattr(args, "cases", None) is not None:
        from core.agent_cases import expand
        args.series = expand(args)
        for child in args.series:
            validate(child)
        return
    if getattr(args, "people", None) and args.command in {"random", "generate"} and args.scene is None:
        raise CliError("invalid_arguments", "--people goes with --scene")
    if getattr(args, "depth", None) and args.command in {"random", "generate"} and (
            args.no_post or args.picked or args.scene is None and not args.from_result):
        raise CliError("invalid_arguments", "--depth needs a Draft scene or a Draft result")
    if args.command == "tags" and not 1 <= args.limit <= 100:
        raise CliError("invalid_arguments", "--limit must be between 1 and 100")
    if args.command == "preset-sets":
        missing = [name for name in _PRESET_SET_NEEDS.get(args.action, ())
                   if not str(getattr(args, name) or "").strip()]
        if missing:
            raise CliError("invalid_arguments", f"preset-sets {args.action} requires "
                           + ", ".join("a query" if name == "query" else "--" + name for name in missing))
        if not 1 <= args.limit <= 500 or args.offset < 0:
            raise CliError("invalid_arguments", "--limit must be between 1 and 500 and --offset must not be negative")
        if not 1 <= args.count <= 20 or args.query.strip() and args.action == "random" and args.seed:
            raise CliError("invalid_arguments", "random takes --count between 1 and 20, and a word or --seed, not both")
    if args.command == "jobs" and args.cancel and not args.job:
        raise CliError("invalid_arguments", "jobs --cancel needs a job id")
    if args.command == "connections" and (args.action == "use") != bool(args.engine):
        raise CliError("invalid_arguments", "connections use needs NAI, WEBUI or COMFYUI")
    if args.command == "event-map":
        if args.from_result and args.action != "narrow":
            raise CliError("invalid_arguments", "--from is for event-map narrow, random and generate --random")
        need = EVENT_MAP_NEEDS.get(args.action)
        if need and not str(getattr(args, need)).strip():
            raise CliError("invalid_arguments", f"event-map {args.action} requires " + ("a word" if need == "query" else "--" + need))
        if args.action == "narrow" and (args.pins or args.limit > 200):
            raise CliError("invalid_arguments", "event-map narrow takes --include, not --pins, and --limit up to 200")
        if args.action != "narrow" and args.include:
            raise CliError("invalid_arguments", f"--include is for event-map narrow; event-map {args.action} takes --pins")
    if args.command == "explore":
        if args.resolve is not None and (not args.from_result or not args.resolve):
            raise CliError("invalid_arguments", "--resolve needs an earlier Draft result and its unresolved terms")
        if not args.query.strip() and not args.include.strip() and not args.from_result and not args.people:
            raise CliError("invalid_arguments", "explore needs the user's words, or --from a result")
        if args.pins:
            raise CliError("invalid_arguments", "explore takes words or --include, not --pins")
    if args.command in {"search", "event-map", "wildcards", "explore"} and (not 0 <= args.limit <= 500 or getattr(args, "offset", 0) < 0):
        raise CliError("invalid_arguments", "--limit must be between 0 and 500 and --offset must not be negative")
    if args.command not in {"random", "generate", "search", "event-map", "explore"}:
        return
    if not args.ratings or set(args.ratings) - set("gsqe"):
        raise CliError("invalid_arguments", "--ratings must contain only g, s, q, e")
    if args.command in {"search", "event-map", "explore"}:
        return
    if args.picked:
        if other := [key for key in ("prompt", "random", "like", "again") if getattr(args, key, None) not in (None, False)]:
            raise CliError("invalid_arguments", f"--picked goes with --scene, not with --{other[0]}")
        args.scene = args.scene or ""
    if args.command == "generate" and args.scene is None and args.prompt is None and not (args.random or args.like or args.again):
        raise CliError("invalid_arguments", "generate needs one of --scene --random --prompt --like --again --picked")
    if args.scene is not None:
        if given := [key for key in ("parquet", "query", "include", "pins") if getattr(args, key)]:
            raise CliError("invalid_arguments", f"--scene finds its posts itself; leave out --{given[0]} (--from continues a result of explore)")
    elif args.no_post or args.leave_out:
        raise CliError("invalid_arguments", "--no-post and --leave-out go with --scene")
    elif args.character and args.command == "random":
        raise CliError("invalid_arguments", "random takes --character together with --scene")
    most = 50 if args.command == "generate" else 100
    if not 1 <= args.count <= most:
        raise CliError("invalid_arguments", f"--count must be between 1 and {most}")
    if (args.include or args.pins or args.persons) and (args.query or args.parquet):
        raise CliError("invalid_arguments",
                       "--include/--pins/--persons use the event map; --query/--parquet use the tag archive. Choose one")
    if args.include and args.pins:
        raise CliError("invalid_arguments", "Write exact tags as *name in --include instead of using --pins with it")
    if args.cfg is not None and (not math.isfinite(args.cfg) or args.cfg < 0):
        raise CliError("invalid_arguments", "--cfg must be a finite non-negative number")
    for key in ("width", "height", "steps"):
        value = getattr(args, key)
        if value is not None and value <= 0:
            raise CliError("invalid_arguments", f"--{key} must be positive")
    if args.command == "generate":
        if args.size != "app" and (args.width or args.height):
            raise CliError("invalid_arguments", "Use --size or --width/--height, not both")
        if args.same_seed and not args.like:
            raise CliError("invalid_arguments", "--same-seed is for --like")
        if args.like and (given := [key for key in ("query", "exclude", "include", "pins", "persons", "from_result", "parquet", "character", "reference", "preset", "model",
                                                    "negative", "width", "height", "steps", "cfg", "seed") if getattr(args, key) not in (None, "", [])]):
            raise CliError("invalid_arguments", f"--like takes everything from the picture; leave out --{given[0].removesuffix('_result')}")
        if args.prompt is not None and not args.prompt.strip():
            raise CliError("invalid_arguments", "--prompt must not be empty")
        if args.prompt is not None and (args.parquet or args.query or args.exclude or args.include or args.pins or args.persons or args.from_result):
            raise CliError("invalid_arguments", "Parquet/search options require --random")
        if args.artists:
            if args.prompt is not None or args.like or args.count != 1:
                raise CliError("invalid_arguments", "--artists makes one image per mix of the same --scene; leave out --prompt, --like and --count")
            if len(args.artists) > 12:
                raise CliError("invalid_arguments", "At most 12 mixes at once; 4 to 6 are easier to compare")
            args.count = len(args.artists)
        elif args.again:
            raise CliError("invalid_arguments", "--again needs --artists")
        if not args.output:
            args.output = str(new_output(args))
        target = Path(args.output).expanduser().resolve()
        if target.suffix.lower() != ".png":
            raise CliError("invalid_arguments", "--output must be a .png path")
        if any(path.exists() for path in output_paths(args)):
            raise CliError("output_exists", "Output already exists; choose a new path")


def check_permissions():
    from core import agent_runtime
    if agent_runtime.shut_out():
        raise CliError(**agent_runtime.limited_error())


@contextmanager
def isolated_session(args, secrets: list[str]):
    from core import agent_profile
    from core.runtime_paths import RuntimePaths
    from core.secure_token_manager import SecureTokenManager
    from core.headless_token_store import InMemoryTokenManager

    resident = getattr(args, "case_resident", RESIDENT)
    source, selected_by = agent_profile.resolve(args)
    if args.user_data and source.user_root.exists() and not source.user_root.is_dir():
        raise CliError("missing_data", "--user-data must be a directory")
    credential_path = (Path(args.credentials_file).expanduser().resolve() if args.credentials_file
                       else source.config_dir / "secure_tokens.json")
    if args.credentials_file and not credential_path.is_file():
        raise CliError("missing_credentials", "--credentials-file does not exist")
    # No blank token file is created by a read-only auth check.
    token_store = SecureTokenManager(credential_path) if credential_path.is_file() else InMemoryTokenManager()
    values = {key: token_store.get_token(key) for key in ("nai_token", "webui_url", "comfyui_url")}
    if args.credential_env:
        value = os.environ.get(args.credential_env, "")
        if not value:
            raise CliError("missing_credentials", "Credential environment variable is empty or missing")
        values[{"NAI": "nai_token", "WEBUI": "webui_url", "COMFYUI": "comfyui_url"}[args.mode]] = value
    secrets.extend(value for value in values.values() if value)

    @dataclass(frozen=True)
    class SessionPaths(RuntimePaths):
        shared_data_dirs = tuple(folder for folder, whose in agent_profile.data_folders(source) if whose == "other_profile")
        borrowed_data = True   # a CLI command never writes the bundled dictionaries into the user's folder

        def writable_dir(self, name):
            # Large shared dictionaries, wildcards and rebuildable caches stay in
            # their normal locations. All settings/results use the private root.
            if name in {"data", "wildcards", "cache", "ui_assets"}:
                return source.writable_dir(name)
            return super().writable_dir(name)

    check_permissions()
    with tempfile.TemporaryDirectory(prefix="naia-cli-") as temporary:
        root = Path(temporary)
        paths = SessionPaths(source.project_root, source.resource_root, root, source.portable)
        # Mirror preset JSON only, not thumbnails, images or web-session state.
        roots = [source.project_root / "save", source.save_dir]
        # Another program folder's presets do not belong to a profile that was chosen by path.
        if selected_by != "default" or os.environ.get("NAIA_DISABLE_LEGACY_SAVE_FALLBACK") == "1" or os.environ.get("NAIA_ELECTRON") == "1":
            roots = [source.save_dir]
        for save_root in roots:
            files = list((save_root / "presets").rglob("*.json")) if (save_root / "presets").is_dir() else []
            files += list(save_root.glob("PromptEngineeringModule_*.json"))
            files += [save_root / name for name in ("nai_models.json", "comfyui_workflow_slots.json")
                      if (save_root / name).is_file()]
            for file in files:
                dest = paths.save_dir / file.relative_to(save_root)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, dest)
        for file, place in agent_profile.prompt_files(roots):
            (paths.save_dir / place).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, paths.save_dir / place)
        agent_profile.mirror_settings(source, paths, args.mode)
        env_keys = {"NAIA_USER_DATA_DIR": str(root), "NAIA_DISABLE_LEGACY_SAVE_FALLBACK": "1"}
        before = {key: os.environ.get(key) for key in env_keys}
        os.environ.update(env_keys)
        context = None
        try:
            from core.web_session_context import WebSessionContext
            context = WebSessionContext(runtime_paths=paths, token_manager=InMemoryTokenManager(values))
            context.agent_source_paths = source
            if resident is not None:
                resident.lend(context)
            # Read installed previews from persistent storage; panel preferences
            # remain private even though images live alongside them in Web mode.
            from core.artist_thumbnail_service import ArtistThumbnailService
            context.artist_thumbnail_service = ArtistThumbnailService(
                source.project_root, mode_getter=context.get_api_mode,
                mode_data_root=source.ui_assets_dir / "artist_thumb",
                state_root=root / "artist_thumb", wildcards_root=root / "artist-wildcards")
            context.set_api_mode(args.mode)
            # Explicit standalone invocation always uses the external COMFYUI URL.
            if args.mode == "COMFYUI":
                context.remote_params["comfyui_engine"] = "external"
            yield context, source
        finally:
            if resident is not None and context is not None:
                resident.take_back(context)
                forget_session(context, root)
            elif getattr(context, "event_map_service", None) is not None:
                context.event_map_service.close()   # the index is a mapped file; do not hold it past this call
            for key, value in before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def forget_session(context, root):
    """Things a finished process would have dropped: open connections and cached copies of the private presets."""
    from core import prompt_engineering_settings as presets
    comfy = getattr(getattr(context, "api_service", None), "comfyui_service", None)
    if getattr(comfy, "_http", None) is not None:
        comfy._http.close()
    with presets._preset_data_cache_lock:
        for path in [path for path in presets._preset_data_cache if path.is_relative_to(root)]:
            del presets._preset_data_cache[path]


def select_preset(context, name):
    from core.prompt_engineering_settings import get_prompt_engineering_store
    store = get_prompt_engineering_store(context)
    selected = name or store.state().get("current_preset", "default")
    if selected not in store.preset_options():
        import difflib
        names = [name for name in store.preset_options() if not name.startswith("*")]
        raise CliError("preset_not_found", f"Unknown preset: {selected}", {"similar": list(dict.fromkeys(
            [name for name in names if selected.casefold() in name.casefold()][:5] + difflib.get_close_matches(selected, names, 5, 0.5))), "all": "presets"})
    response = context._prompt_engineering_service().set_param("preset", selected)
    messages = response if isinstance(response, list) else [response]
    for message in messages:
        if isinstance(message, dict) and message.get("level") == "error":
            raise CliError("preset_failed", str(message.get("message") or "Preset selection failed"))
    return selected


def overrides(args):
    values = {key: getattr(args, key) for key in ("model", "width", "height", "steps", "seed")
              if getattr(args, key) is not None}
    if args.cfg is not None:
        values["cfg_scale"] = args.cfg
    if args.negative is not None:
        values["negative_prompt"] = args.negative
    if rows := getattr(args, "characters", None):
        values.update(character_values(rows))
    return {**values, **getattr(args, "like_values", {})}


def draw_rows(context, source, args):
    """Pick --count source posts from the event map (--include/--pins/--persons) or the tag archive."""
    from core import agent_explore
    if args.include or getattr(args, "event_map_rows", False):
        rows, info = agent_explore.draw_narrowed_rows(context, source, args, args.count)
        return rows, {"dataset": info, "matched_rows": info["observed_posts"]}
    if args.pins or args.persons:
        rows, info = agent_explore.draw_event_rows(context, source, args, args.count)
        return rows, {"dataset": info, "matched_rows": info["observed_posts"]}
    matches, dataset, _ = agent_explore.match_archive(source, args)
    if not matches.total:
        raise CliError("no_matches", "No parquet rows match the query and ratings",
                       agent_explore.explain_empty(source, args, dataset))
    rows = [matches.row(position) for position in matches.pick(random.Random(random.getrandbits(64)), args.count)]
    return rows, {"dataset": dataset, "matched_rows": matches.total}


def compose_row(context, args, params, row):
    """Run one source post through the app's prompt pipeline (preset, filters, wildcards)."""
    from app.backend.server.search_runtime import normalize_custom_parquet_frame
    from core.headless_random_prompt_service import HeadlessRandomPromptService
    from core.search_result_model import SearchResultModel
    service = HeadlessRandomPromptService(context)
    options = {**params, "auto_generate": False, "prompt_fixed": False, "wildcard_standalone": False,
               "auto_fit_resolution": getattr(args, "size_way", "") == "post"}
    if isinstance(row, dict):
        result = service.generate_from_source_row(row, active_ratings=set(args.ratings), overrides=options, source="event_map")
    else:
        frame = normalize_custom_parquet_frame(row)
        context.search_results = SearchResultModel(frame)
        context.search_results_snapshot = frame.copy()
        result = service.generate(active_ratings=set(args.ratings), overrides=options)
    if not result.success:
        raise CliError("composition_failed", result.error)
    picked = context.current_source_row
    row_id = picked.get("id") if picked is not None and not isinstance(row, dict) else None
    negative = context.negative_prompt_text
    if args.command == "random":   # generate gets this from the prompt run
        from core.headless_generation_service import HeadlessGenerationService
        negative = HeadlessGenerationService(context).merge_conditional_negative(negative, result.prompt_run_id)
    metadata = getattr(context.current_prompt_context, "metadata", None) or {}
    boost = metadata.get("_e621_appended_tags") if args.scene is not None else None
    return {"prompt": result.prompt, "negative_prompt": negative, "prompt_run_id": result.prompt_run_id,
            **({"preset_additions": {"e621": list(boost)}} if boost else {}),
            "source_id": str(row_id) if row_id is not None else None, **({"detected": size} if (size := result.detected_resolution) else {}),
            **ruled_characters(context, args)}


def ruled_characters(context, args):
    """The user's conditional rules may write into the character prompts (char:1+=...) or switch one off: {characters: the rows to send}."""
    rows = getattr(args, "characters", None)
    metadata = getattr(context.current_prompt_context, "metadata", None) or {}
    if not rows or "conditional_character_overrides" not in metadata:
        return {}
    from core.character_settings import character_text_is_blank
    slots = metadata["_conditional_character_slots"]
    changed = [{**row, "prompt": slot["prompt"], "negative": slot["uc"]} for row, slot in zip(rows, slots)
               if slot["active"] and not character_text_is_blank(slot["prompt"])]
    return {"characters": changed, "rules_note": "The user's conditional rules in the app changed the character prompts: these are sent, not those in `cast`"
            } if changed != rows else {}


def character_values(rows):
    return {"characters": [row["prompt"] for row in rows], "uc": [row["negative"] for row in rows],
            "character_positions": [row["position"] for row in rows if "position" in row]}


def preset_summary(store, name, current):
    from core.prompt_engineering_settings import is_randomized_preset_name
    data = store.read_preset_data(name, store.mode()) or {}
    main = data.get("main_settings") or {}
    module = data.get("module_settings") or {}
    randomized = is_randomized_preset_name(name)
    model = main.get("model") or None
    size = (f"{main['width']} x {main['height']}" if main.get("width") and main.get("height")
            else main.get("resolution") or None)
    prefix = None if randomized else bool(str(module.get("pre_prompt") or "").strip())
    postfix = None if randomized else bool(str(module.get("post_prompt") or "").strip())
    def label(value):
        return "dynamic" if value is None else "yes" if value else "no"
    return {"name": name, "is_current": name == current, "model": model, "size": size,
            "has_prefix": prefix, "has_postfix": postfix,
            "summary": f"{'*' if name == current else '-'} {name}: model={model or 'inherited'}, size={size or 'inherited'}, prefix={label(prefix)}, postfix={label(postfix)}"}


def set_prompt_text(row):
    """Prompt text for one preset set: its tags, then the tags that go with it (add), without repeats.

    Same rule as the web /의상 · /자세 · /표정 · /배경 popup (setPromptText in app/web/remote/js/features/presetMiniPopup.mjs).
    """
    out = []
    for raw in [*(row.get("tags") or ()), *(row.get("add") or ())]:
        tag = str(raw or "").strip()
        if tag and tag not in out:
            out.append(tag)
    return ", ".join(out)


def preset_sets(context, args):
    """Read-only view of the preset bench catalog (same data as GET /api/presets/catalog|sets|search)."""
    from core.agent_characters import by_chance
    from core.preset_bench_service import APART_GROUPS, SEARCH_LIMIT, PresetBenchService, apart_pool

    separate = {pool for pool, _ in APART_GROUPS}
    # An absent thumbnail path: this command never opens, indexes or marks the installed image pack.
    service = PresetBenchService(None, thumbs_path=Path(context.runtime_paths.user_root) / "preset-thumbs-not-used.json")
    cache = {}

    def names():
        # Korean tag dictionary (the one `tags` searches). Missing dictionary = English only, not an error.
        if "names" not in cache:
            try:
                from app.backend.server.autocomplete_commands import _ensure_kr_raw
                raw = _ensure_kr_raw(context)
            except Exception:
                raw = None
            cache["names"] = raw if isinstance(raw, dict) else {}
        return cache["names"]

    def summary(row):
        return {"id": row["id"], "kind": row["kind"], "seed": row["seed"], "pool": row["pool"],
                "separate_pool": apart_pool(row), "adult": bool(row["adult"]),
                "tags": list(row["tags"]), "add": list(row["add"]), "text": set_prompt_text(row)}

    def drawn(rows, candidates):
        found = [summary(row) for row in rows]
        return {**(found[0] if args.count == 1 else {"sets": found}), "candidates": candidates}

    def total(seeds):
        return sum(seed["sets"] for seed in seeds)

    def groups(translate=False, separate_too=False):
        found = service.catalog(args.kind, args.pool, names() if translate else None)["groups"]
        if args.category:
            found = [group for group in found if group["slot"] == args.category]
        elif not separate_too:
            found = [group for group in found if not group.get("pool")]
        rows = [(group, sub, seed) for group in found for sub in group["subs"]
                if not args.subcategory or sub["name"] == args.subcategory for seed in sub["seeds"]]
        if not rows and (args.category or args.subcategory):
            raise CliError("preset_category_not_found",
                           f"No such category/subcategory; run preset-sets categories --kind {args.kind}")
        return rows

    try:
        if args.action == "kinds":
            kinds = []
            for kind, (label, about) in PRESET_SET_KINDS.items():
                found = service.catalog(kind, "")["groups"]
                kinds.append({"kind": kind, "label": label, "about": about, "categories": len(found),
                              "seeds": sum(len(group["seeds"]) for group in found),
                              "sets": sum(total(group["seeds"]) for group in found)})
            return {"kinds": kinds, "read_only": True,
                    "next": "preset-sets categories --kind <kind>; then seeds, sets. A set's text goes into a prompt as is."}
        if args.action == "categories":
            found = service.catalog(args.kind, args.pool)["groups"]
            return {"kind": args.kind, "pool": args.pool, "categories": [
                {"category": group["slot"], "pool": group.get("pool", ""), "separate": bool(group.get("pool")),
                 "seeds": len(group["seeds"]), "sets": total(group["seeds"]),
                 "subcategories": [{"name": sub["name"], "seeds": len(sub["seeds"]), "sets": total(sub["seeds"])}
                                   for sub in group["subs"]]} for group in found],
                "note": "separate = listed apart from the normal pools; pass its pool with --pool when asking for sets."}
        if args.action == "seeds":
            rows = groups(translate=True, separate_too=args.include_separate)
            page = rows[args.offset:args.offset + args.limit]
            return {"kind": args.kind, "total": len(rows), "offset": args.offset, "limit": args.limit,
                    "next_offset": args.offset + args.limit if args.offset + args.limit < len(rows) else None,
                    "seeds": [{"seed": seed["seed"], "ko": seed["ko"], "sets": seed["sets"], "posts": seed["posts"],
                               "category": group["slot"], "subcategory": sub["name"],
                               "pool": group.get("pool") or args.pool} for group, sub, seed in page]}
        if args.action == "sets":
            rows = service.sets(args.kind, args.pool, args.seed)["sets"]
            if not rows:
                raise CliError("preset_seed_not_found", "No sets for that kind/pool/seed; take seed and pool from seeds or search")
            return {"kind": args.kind, "pool": args.pool, "seed": args.seed, "sets": [summary(row) for row in rows]}
        if args.action == "search":
            # --category / --subcategory 를 주면 그 분류의 시드만(따로 뺀 분류면 그 풀이 곧 허락이다 · Codex 리뷰 11-20).
            allowed = None
            if args.category or args.subcategory:
                if not args.kind:
                    raise CliError("invalid_arguments", "search --category needs --kind")
                picked = [group for group in service.catalog(args.kind, "")["groups"]
                          if not args.category or group["slot"] == args.category]
                allowed = {(group.get("pool") or "", seed["seed"]) for group in picked for sub in group["subs"]
                           if not args.subcategory or sub["name"] == args.subcategory for seed in sub["seeds"]}
                if not allowed:
                    raise CliError("preset_category_not_found",
                                   f"No such category/subcategory; run preset-sets categories --kind {args.kind}")
            hits = service.search(args.query, args.kind, names())
            found = {}
            for hit in hits:
                pool = hit["pool"] if hit["pool"] in separate else ""
                if allowed is not None:
                    if (pool, hit["seed"]) not in allowed:
                        continue
                    pool_ok = True
                else:
                    pool_ok = False
                if args.pool in separate and pool != args.pool:
                    continue  # 별도 풀을 직접 말했으면 그 풀만
                if pool and not args.include_separate and pool != args.pool and not pool_ok:
                    continue
                item = found.setdefault((hit["kind"], pool, hit["seed"]), {
                    "kind": hit["kind"], "pool": pool, "seed": hit["seed"], "ko": hit["ko"],
                    "matched": [], "matched_sets": 0, "set_ids": []})
                item["matched_sets"] += 1
                if hit["matched"] not in item["matched"]:
                    item["matched"].append(hit["matched"])
                if len(item["set_ids"]) < 5:
                    item["set_ids"].append(hit["set_id"])
            rows = list(found.values())
            return {"query": args.query, "kind": args.kind, "total": len(rows), "offset": args.offset, "limit": args.limit,
                    "seeds": rows[args.offset:args.offset + args.limit],
                    # The service ranks, then keeps the best SEARCH_LIMIT sets: counts are lower bounds when truncated.
                    "truncated": len(hits) >= SEARCH_LIMIT,
                    "note": "Best match first. set_ids = first matching sets; use text --id, or sets --kind --seed --pool for all. "
                            "truncated = more sets matched than were ranked; narrow the query or pass --kind."}
        if args.action == "text":
            return summary(service.set_info(args.id))
        # random: every candidate set has the same chance.
        picker = random.Random(args.random_seed)
        if word := by_chance(args.query)[0].strip():   # among the sets that search finds, without the pools it leaves out
            ids = list(dict.fromkeys(hit["set_id"] for hit in service.search(word, args.kind, names())
                                     if hit["pool"] == args.pool or not args.pool and (hit["pool"] not in separate or args.include_separate)))
            if not ids:
                raise CliError("preset_set_not_found", f"No sets for \"{word}\"; try another word, or random without one")
            return drawn([service.set_info(name) for name in picker.sample(ids, min(args.count, len(ids)))], len(ids))
        if args.seed:
            rows = service.sets(args.kind, args.pool, args.seed)["sets"]
            if not rows:
                raise CliError("preset_seed_not_found", "No sets for that kind/pool/seed; take seed and pool from seeds or search")
            count = len(rows)
        else:
            # A seed can appear in more than one browse category. Count its pool once.
            sizes = {(group.get("pool") or args.pool, seed["seed"]): seed["sets"]
                     for group, _, seed in groups(separate_too=args.include_separate)}
            count = sum(sizes.values())
            if not count:
                raise CliError("preset_seed_not_found", "No sets to choose from")
            # Sample set slots without replacement. Materialise only selected seeds and
            # draw without replacement within each, keeping every set equally likely.
            picks = picker.sample(list(sizes), counts=list(sizes.values()), k=min(args.count, count))
            rows, available = [], {}
            for key in picks:
                if key not in available:
                    available[key] = list(service.sets(args.kind, *key)["sets"])
                choices = available[key]
                rows.append(choices.pop(picker.randrange(len(choices))))
            return drawn(rows, count)
        return drawn(picker.sample(rows, min(args.count, len(rows))), count)
    except CliError:
        raise
    except KeyError as exc:
        raise CliError("preset_set_not_found", "Unknown preset set id; take ids from sets or search") from exc
    except ValueError as exc:
        raise CliError("invalid_arguments", str(exc)) from exc


def generation_cost(context, params, mode):
    if mode != "NAI":
        return {"applicable": False, "reason": "Anlas applies only to NAI"}
    from core.nai_anlas_cost import estimate_anlas_cost
    from core.nai_free_usage import is_free_generation
    from core.agent_references import ANLAS
    references = ANLAS * len(params.get("director_reference_images") or [])   # charged on top, also when the image is free
    return {"applicable": True, "unit": "Anlas", "estimated": True,
            "anlas": estimate_anlas_cost(context, params) + references,
            "anlas_if_paid": estimate_anlas_cost(context, params, ignore_free=True) + references,
            **({"anlas_for_references": references} if references else {}),
            "meets_free_conditions": is_free_generation(context, params),
            "account_access_verified": False, "quota_verified": False,
            "note": "Local estimate only. Zero requires eligible Opus access and available free usage; otherwise anlas_if_paid applies. Actual provider billing may differ."}


def use_chosen_preset(args, store, name):
    """The preset the user chose for this session, as if --preset had been given."""
    if name and name not in store.preset_options():
        raise CliError("preset_not_found", f"The preset chosen for this session no longer exists: {name}",
                       {"then": ["connections", "use", args.mode, "--app-preset"], "or": ["connections", "use", args.mode, "--preset", "<name>"]})
    args.preset = name


def app_or_preset_settings(context, source, args, store):
    """Settle the settings of one request, in the app's order.

    --preset given: that preset over the app's settings, as when it is picked in the app.
    Otherwise: what the app shows now (the user may have changed values after picking the preset).
    """
    from core.agent_profile import app_settings
    selected = select_preset(context, args.preset)
    saved = (store.read_preset_data(selected, store.mode()) or {}).get("main_settings") or {}
    app = app_settings(source, args.mode)
    if args.preset or not app["parameters"]:
        return selected, saved, {"from": "preset"}
    context.remote_params.update(app["parameters"])
    if app["negative_prompt"] is not None:
        context.negative_prompt_text = app["negative_prompt"]
    if args.mode == "WEBUI":
        from core.headless_remote_ui_state_service import _restore_webui_hiresfix_assist_state
        _restore_webui_hiresfix_assist_state(context, {"WEBUI": app["parameters"]})
    record = {"from": "app"}
    changed = {key: {"app": app["parameters"][key], "preset": saved[key]}
               for key in ("model", "width", "height", "steps", "cfg_scale", "sampler", "scheduler")
               if key in saved and key in app["parameters"] and saved[key] != app["parameters"][key]}
    if changed:
        record["differs_from_preset"] = changed
    return selected, saved, record


def workflow_command(context, source, args, store):
    from core import agent_workflow as workflow
    if args.mode != "COMFYUI":
        raise CliError("invalid_arguments", "workflow commands are for --mode COMFYUI")
    url = context.secure_token_manager.get_token("comfyui_url") or ""
    if args.action == "models":
        names = workflow.server_models(url)
        if names is None:
            raise CliError("provider_unavailable", "The ComfyUI server did not answer; start it or check its address")
        wanted = args.target.lower()
        names = [name for name in names if wanted in name.lower()]
        return {"total": len(names), "models": names, "use": "Pass the exact file name to --model or `workflow set-model`"}
    name = store.state()["current_preset"]
    preset = (name, store.read_preset_data(name, store.mode()) or {})
    if args.action == "status":
        return workflow.status(context, preset)
    if not args.target:
        raise CliError("invalid_arguments", f"workflow {args.action} needs a value")
    before = workflow.pipeline(context.remote_params, context)
    model, new_preset, extra = None, None, {}
    if args.action == "set-model":
        model = args.target
        names = workflow.server_models(url)
        if names is None:
            extra["warning"] = "The ComfyUI server did not answer, so the file name was not checked"
        elif model not in names and not args.force:
            import difflib
            raise CliError("model_not_found", "The ComfyUI server does not have this model file (--force skips this check)",
                           {"model": model, "similar": difflib.get_close_matches(model, names, 8, 0.4)})
        writable = not args.keep_preset and (source.save_dir / "presets" / "COMFYUI" / f"{name}.json").is_file()
        changes, data = workflow.set_model(context, model, preset if writable else None)
        new_preset = (name, data) if data is not None else None
        extra["changes"] = changes
    else:
        if args.action == "use" and args.target not in ("custom", "bypass", "default"):
            raise CliError("invalid_arguments", "workflow use takes custom, bypass or default; use `workflow load <file>` for a file")
        workflow.select(context, args.target if args.action == "use" else str(Path(args.target).expanduser().resolve()))
    result = {"before": before, "after": workflow.pipeline(context.remote_params, context), **extra, "applied": bool(args.apply)}
    if args.apply:
        result.update(workflow.commit(context, source, model=model, preset=new_preset))
    else:
        result["note"] = "Nothing was written. Add --apply to save this in the user's profile (a backup is made)."
    return result


def pick_seed(context, args, index):
    """A concrete image seed, so the result can be made again. A seed fixed in the app is respected."""
    base = args.seed
    if base is None or base < 0:
        fixed = context.remote_params.get("seed")
        if not (context._coerce_bool(context.remote_params.get("seed_fixed")) and str(fixed).isdigit()):
            return random.SystemRandom().randrange(2**32)
        base = int(fixed)
    return base + index


def is_nai_model(context, name):
    from core.nai_model_contract import normalize_nai_model_key
    try:
        return bool(name) and context._nai_model_registry().has_key(normalize_nai_model_key(name))
    except Exception:
        return False


def new_output(args):
    from core import agent_profile
    folder = agent_profile.resolve(args)[0].user_root / "cli_images"
    return folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}.png"


# What decides which posts are drawn and what the prompt is made of them.
_DRAWN_BY = ("mode", "preset", "scene", "depth", "character", "character_negative", "query", "exclude", "include", "pins", "persons", "parquet", "ratings",
             "no_permanent_exclude", "phrases", "count", "model", "reference", "rows", "sized_posts", "prompt",
             "no_post", "people", "picked_people", "picked_post", "picked_tags", "picked_artists")
PREVIEW_HOURS = 6


def draw_seed(session, args):
    """(seed of the draw, key, whether it repeats a shown prompt). An agent looks at --dry-run (or random) first and then generates:
    the image has to be of the prompt that was shown. Once it is made, the same command draws anew."""
    from core.agent_compose import options
    asked = {**{name: getattr(args, name, None) or None for name in _DRAWN_BY}, "options": options(session)}
    key = hashlib.sha256(json.dumps(asked, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]
    # The same request but for words of the scene and the places of the people.
    rest = {**asked, "scene": None, "character": [re.sub(r"\s@.*$", "", text, flags=re.DOTALL) for text in args.character or []]}
    args.draw_rest = hashlib.sha256(json.dumps(rest, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]
    shown = (session.data.get("shown") or {}) if session is not None else {}
    if session is not None and args.scene is not None:
        args.draft_recent = session.data.get("draft_recent", [])
    if args.command == "generate" and 0 <= time.time() - shown.get("time", 0) < PREVIEW_HOURS * 3600:
        same = shown.get("key") == key
        before, now = ({term.strip().lower() for term in (text or "").split(",") if term.strip()} for text in (shown.get("scene"), args.scene))
        touched_up = not same and shown.get("rest") == args.draw_rest and len(before & now) * 2 >= max(1, len(before))
        if touched_up or same and (not args.dry_run or args.leave_out):   # the very same preview again asks for another post
            args.shown_posts = shown.get("posts")
            args.draft_recent = shown.get("draft_recent", [])
            return shown["seed"], key, same
    return random.SystemRandom().randrange(2**32), key, False


def output_paths(args):
    target = Path(args.output).expanduser().resolve()
    if args.count == 1:
        return [target]
    return [target.with_name(f"{target.stem}-{number:03d}{target.suffix}") for number in range(1, args.count + 1)]


def provider_errors(service):
    """What the ComfyUI server said about a graph it refused (node, input, reason)."""
    comfy = getattr(getattr(service.context, "api_service", None), "comfyui_service", None)
    return list(getattr(comfy, "queue_errors", None) or [])


def save_image(service, request, target, record, secrets, finish=None):
    """Execute one request and save its PNG with the text record. Returns (stored result, byte count). `finish`: a last change of the PNG."""
    from core.agent_image import KEY, stamp
    from core.result_image_payload_service import history_item_png_payload, image_media_type_for_bytes
    target.parent.mkdir(parents=True, exist_ok=True)
    # Reserve before any paid call, and never truncate an existing image.
    output = target.open("xb")
    reservation = os.fstat(output.fileno())
    try:
        with output:
            stored = service.execute_request(request)
            png, _ = history_item_png_payload(stored.item)
            changed = {}
            if finish:
                try:
                    png = finish(png)
                except Exception as exc:   # it may have been paid for: keep what came
                    changed = {"not_put_back": f"{type(exc).__name__}: {exc}"}
            executed = stored.item.generation_params
            for key, name in (("prompt", "input"), ("negative_prompt", "negative_prompt")):
                record[key] = executed.get(name, record[key])
            try:
                png = stamp(png, redact(record, secrets))
                metadata = {"embedded": True, "text_key": KEY}
            except (ValueError, TypeError) as exc:   # the image is worth more than its label
                metadata = {"embedded": False, "reason": str(exc)}
            metadata.update(changed)
            raw = getattr(stored.item, "raw_bytes", None)
            if raw:
                metadata["provider_format"] = image_media_type_for_bytes(raw)
            output.write(png)
    except BaseException:
        # Only remove the empty reservation created by this invocation. A partial
        # image is retained for recovery if disk writing failed after generation.
        try:
            current = target.stat()
            if (current.st_size == 0 and current.st_ino == reservation.st_ino
                    and current.st_dev == reservation.st_dev):
                target.unlink()
        except OSError:
            pass
        raise
    return stored, len(png), metadata


def execute(context, source, args, secrets=(), session=None):
    if args.command == "preset-sets":
        return preset_sets(context, args)
    from core import agent_explore, agent_workflow
    from core.prompt_engineering_settings import get_prompt_engineering_store
    if args.command == "characters":
        from core import agent_characters
        return agent_characters.find(context, source, args, session)
    if args.command == "remote":
        from core import agent_remote
        return agent_remote.answer(context, source, args)
    if args.command == "search":
        return remember(session, args, "archive", agent_explore.search(source, args), "total")
    if args.command == "explore":
        from core import agent_scenes
        from core.agent_setup import SetupRequired
        try:
            result = agent_scenes.explore(context, source, args, session)
        except (SetupRequired, agent_explore.ExploreError) as exc:
            if args.research and args.query:
                exc.details.update(agent_scenes.evidence(context, source, args, []))
            raise
        name = result["result"]
        if result.get("intent", {}).get("unresolved"):
            return {**result, "next": {"resolve": ["draft", "--from", name, "--resolve", "[{\"ko\":\"original span\",\"en\":\"English meaning\"}]"],
                                        "note": "Ask about invented or ambiguous terms before interpreting. No full count or generation yet."},
                    "to_user": TO_USER}
        return {**result, "next": {"narrow further": f"draft \"more words\" --from {name}",
                                   "draw": f"generate --scene \"\" --from {name} --character NAME",
                                   "only the prompt": f"random --scene \"\" --from {name}"}, "to_user": TO_USER}
    if args.command == "event-map":
        result = agent_explore.event_map(context, source, args)
        return remember(session, args, "event_map", result, "remaining") if args.action == "narrow" else result
    if args.command == "wildcards":
        return agent_explore.wildcards(context, args)
    if args.command == "image":
        from core import agent_album
        return agent_album.ask(context, source, args, session)
    store = get_prompt_engineering_store(context)
    if args.command == "save":
        from core.agent_style import save_preset
        return save_preset(context, source, args, session, store, select_preset)
    if args.command == "workflow":
        return workflow_command(context, source, args, store)
    if args.command == "auth":
        return {"providers": {mode: {"configured": bool(context.secure_token_manager.get_token(key))}
                              for mode, key in (("NAI", "nai_token"), ("WEBUI", "webui_url"), ("COMFYUI", "comfyui_url"))},
                "user_data": str(source.user_root)}
    if args.command == "presets":
        current = store.state()["current_preset"]
        if args.name:
            selected = select_preset(context, args.name)
            return {"mode": args.mode, "preset": selected, "current_preset": current,
                    **preset_summary(store, selected, current), "data": store.read_preset_data(selected, store.mode())}
        from core import agent_connections, agent_presets
        changed = {row["name"]: row["modified"] for row in agent_presets.names(source, args.mode)}
        order = {name: place for place, name in enumerate(changed)}
        names = sorted(store.preset_options(), key=lambda name: order.get(name, len(order)))
        return {"mode": args.mode, "current_preset": current, "presets": names, "order": "last used in the app first",
                "chosen_for_this_session": agent_connections.picked(session, args.mode)[0] if session is not None else None,
                "items": [{**preset_summary(store, name, current), "modified": changed.get(name)} for name in names],
                "selection_help": "Omit --preset to use the user's current preset; only override settings you have a reason to change. "
                                  f"To keep one for this session: connections use {args.mode} --preset NAME"}
    if args.command == "tags":
        from core import agent_tags
        agent_tags.prepare(context, source)
        words = agent_tags.words(args.query)
        rows = [agent_tags.lookup(context, word, args.limit) for word in (words if len(words) > 1 else [args.query])]
        if not getattr(context, "kr_tags_raw", None):
            from core.agent_setup import SetupRequired, asset_catalog
            raise SetupRequired("asset_setup_required", "Bundled tag dictionaries are unavailable. Inspect the catalog and restore missing bundle files; preview packs do not replace dictionaries.",
                                {"requires_user_input": True, "catalog": asset_catalog(source),
                                 "request": {"command": "tags", "query": args.query}, "submitted": False})
        for row in rows:
            if not row["tags"]:
                row.update(near_tags(context, row["query"]))
        return {"queries": rows} if len(words) > 1 else rows[0]
    from core import agent_size
    chosen_model = None
    if session is not None and not getattr(args, "like", None):
        from core import agent_connections
        chosen_preset, chosen_model = agent_connections.picked(session, args.mode)
        if not args.preset:
            use_chosen_preset(args, store, chosen_preset)
        elif args.preset != chosen_preset:
            chosen_model = None
    drawn = None
    agent_size.settle(source, args)
    if args.random_seed is None and (args.command == "random" or args.random or args.scene is not None or args.size_way == "random"):
        said_scene = args.scene   # the names in it are taken out later
        args.random_seed, *drawn = draw_seed(session, args)
    if args.random_seed is not None:
        import numpy as np
        random.seed(args.random_seed)
        np.random.seed(args.random_seed % (2**32))
    selected, saved, settings = app_or_preset_settings(context, source, args, store)
    if picked := getattr(args, "picked_as", None):
        from core import agent_remote
        agent_remote.put_artists(store, selected, args)
    samples = None
    if getattr(args, "artists", None):
        from core import agent_style
        samples = agent_style.Samples(args, store, selected)
    if chosen_model and not args.model:
        args.model = chosen_model
    if args.command == "generate" and args.workflow != "current" and args.mode != "COMFYUI":
        raise CliError("invalid_arguments", "--workflow is for --mode COMFYUI")
    if args.command == "generate" and args.mode == "NAI":
        from core.agent_setup import SetupRequired, model_catalog, nai_model_need, resolve_model
        # A generated default preset is not a user's model choice. The app's own
        # settings, existing saved presets and explicit --preset/--model remain authoritative.
        persisted = any((base / "presets" / args.mode / (selected + ".json")).is_file()
                        for base in (source.save_dir,))
        from core.agent_profile import app_settings
        chosen = (args.model or (saved.get("model") if args.preset else None)
                  or app_settings(source, args.mode)["parameters"].get("model")
                  or (saved.get("model") if persisted else None))
        if not chosen:
            raise SetupRequired("model_selection_required", "Choose a model before generating in a fresh environment.",
                                {"requires_user_input": True, "needs": [*missing_credential(context, "NAI").get("needs", []), nai_model_need(source)], "catalog": model_catalog(source)})
        args.model = resolve_model(source, chosen)
    pictures = getattr(args, "pictures", None) or []
    if pictures:
        from core import agent_references
        references = agent_references.attach(context, source, pictures, args.model)
    from core import agent_compose
    chosen_options = agent_compose.options(session)
    agent_compose.read_people(args, "scene")
    people = agent_compose.cast(context, source, args, session) if args.character or args.scene is not None else []
    model = args.model or context.remote_params.get("model")
    apart = args.mode == "NAI" and chosen_options["characters_in"] == "auto" and str(model or "") != "NAID3"
    warnings = []
    from core import agent_comic, agent_places
    if args.character:
        agent_comic.lay_out(args, people)
    if people:
        warnings += agent_places.arrange(context, people, model, apart=apart)
    args.characters = [{key: row[key] for key in ("prompt", "negative", "name", "asset", "position") if key in row} for row in people] if apart else []
    if people and not apart and any(row["negative"] for row in people):
        raise CliError("invalid_arguments", "--character-negative needs separate character prompts, which this engine, model or option does not have")
    moves = agent_places.moved(context, source, args, session) if getattr(args, "moves", None) else []
    params = overrides(args)
    if people and args.mode != "NAI":
        params["_skip_character_late_binding"] = True   # these people are in the prompt already; the app's own character slots stay out
    pipeline = None
    if args.command == "generate" and args.mode == "COMFYUI":
        agent_workflow.select(context, args.workflow if args.workflow in agent_workflow.CHOICES
                              else str(Path(args.workflow).expanduser().resolve()))
        patched = agent_workflow.patch_request(context.remote_params, params)
        pipeline = agent_workflow.pipeline({**context.remote_params, **params, **patched}, context)
        if pipeline["model_from"] == "parameters" and (not pipeline["model"] or is_nai_model(context, pipeline["model"])):
            message = ((f"{pipeline['model']} is a NovelAI model, not a ComfyUI model file. " if pipeline["model"] else "")
                       + "No ComfyUI model is set in this profile; pass --model <file> (list: workflow models)")
            if not args.dry_run:
                raise CliError("model_mode_mismatch", message, comfy_needs(context))
            warnings.append(message)
        params.update(patched)
        unused = agent_workflow.unused_preset_values(pipeline, saved) if args.preset else []
        if unused:
            warnings.append(f"The preset's {', '.join(unused)} not used: the user's workflow sets them itself (see `workflow`). "
                            "--workflow default uses them, for that call.")
    composed = args.command == "random" or args.random or args.scene is not None
    if samples:
        args.seed, args.count = pick_seed(context, args, 0), 1   # one post and one seed for all of them
    if args.scene is not None:
        rows, info = agent_compose.rows(context, source, args, people, chosen_options, apart=apart)
    else:
        rows, info = draw_rows(context, source, args) if composed else ([None] * args.count, {})
        if people and not apart and not composed:
            args.prompt = ", ".join([args.prompt, *(agent_compose.in_main(row) for row in people)])
    if samples:
        rows, args.count = rows * len(samples.mixes), len(samples.mixes)
    base = {"mode": args.mode, "preset": selected, "settings": settings}
    if picked:
        base["picked"] = picked
    if people:
        base["cast"] = [{**{key: row[key] for key in ("name", "work", "asset", "from", "taken_for", "same_as", "changed", "at", "grid", "prompt") if row.get(key)},
                         "in": "its own character prompt, sent beside `prompt`" if apart else "the main prompt"} for row in people]
    if pictures:
        args.references = agent_references.record(references)
        base.update(references=references, references_cost=agent_references.price(references, args.count))
    if moves:
        base.update(moved=moves, moved_note="The last image again: same prompt and seed, only the place is new. Everything else in this call was left out")
    elif args.command == "generate" and args.prompt is not None:
        base["prompt_note"] = "Sent exactly as given, without the preset's artists and quality tags. --scene makes a prompt that has them."
    items = []
    service = None
    group = {"group": uuid.uuid4().hex[:12], "title": describe_request(args) if args.command == "generate" else ""}
    if args.command == "generate":
        from core.headless_generation_service import HeadlessGenerationService
        service = HeadlessGenerationService(context)
        if not args.dry_run and not context.headless_generation_execute_enabled:
            raise CliError("generation_disabled", "Generation execution is disabled by the environment")
    for index, row in enumerate(rows):
        try:
            if JOB is not None:
                if not getattr(args, "preflight", False):
                    JOB.progress = (getattr(args, "case_offset", 0) + index, getattr(args, "case_total", len(rows)))
                if JOB.stop.is_set():
                    raise CliError("cancelled", "Cancelled as requested")
            if samples:
                row = samples.turn(index, row)
            depths = row.get("_depths") if isinstance(row, dict) else None
            if depths is not None:
                row = {key: value for key, value in row.items() if key != "_depths"}
            result = compose_row(context, args, params, row) if composed else {
                "prompt": args.prompt, "negative_prompt": (
                    args.negative if args.negative is not None else context.negative_prompt_text)}
            if depths is not None:
                tags = {agent_compose._plain(tag) for tag in agent_compose._split(result["prompt"])}
                result["depths"] = [{**step, "in_prompt": agent_compose._plain(step["chosen"]) in tags} for step in depths]
            detected = result.pop("detected", None)
            if service is not None:
                size, told = agent_size.pick(context, args, 0 if samples else index, detected)
                result.update(generate_one(context, service, args, {**result, **base}, {**params, **size}, pipeline, index, info, secrets))
                if not (pipeline or {}).get("fixed_by_workflow", {}).get("width"):
                    result.update(told)
                if not args.dry_run and session is not None:
                    result.update(keep_image(session, args, {**result, **base}, {**group, **({"style": samples.about(index)} if samples else {})}))
        except Exception as exc:
            failure = {"provider_errors": provider_errors(service)} if service is not None and provider_errors(service) else {}
            if not items:
                if failure:
                    raise CliError("provider_rejected_workflow", str(exc), failure) from exc
                raise
            raise CliError("batch_incomplete", f"Item {index + 1} of {len(rows)} failed; the earlier ones are done: {exc}",
                           {**base, **info, "items": items, "failed_item": index + 1, "error": str(exc),
                            "error_code": getattr(exc, "code", type(exc).__name__), **failure}) from exc
        items.append(result)
    if not samples and len(items) > 1 and any("depths" in item for item in items):
        first_prompt = {}
        for number, item in enumerate(items, 1):
            if prompt := item.get("prompt"):
                first = first_prompt.setdefault(prompt, number)
                if first != number:
                    item["same_prompt_as"] = first
    if warnings:
        base["warnings"] = warnings
    if drawn and session is not None:
        made = args.command == "generate" and not args.dry_run
        def remember_draw(data):
            # Only the leading optional choice rotates. Explicit seeds and multi-case plans
            # never consult this history. A preview reuses its original shortlist.
            if first_steps := items[0].get("depths"):
                lead = first_steps[0]["chosen"]
                data["draft_recent"] = list(dict.fromkeys([lead, *data.get("draft_recent", [])]))[:4]
            if made:
                data.pop("shown", None)
            else:
                data["shown"] = {"key": drawn[0], "seed": args.random_seed, "time": time.time(), "scene": said_scene,
                                 "rest": args.draw_rest, "draft_recent": getattr(args, "draft_recent", []),
                                 **({"posts": posts} if (posts := getattr(args, "drawn_posts", None)) and args.count <= 10 else {})}
        session.update(remember_draw)
        if made and drawn[1]:
            base["prompt_as_shown"] = True
        elif args.command == "generate" and not made:
            base["next"] = "The same call without dry-run makes exactly this prompt"
            if came := (info.get("made_from") or {}).get("from_the_post"):   # first in the answer: small models do not read to the end
                info = {"check_first": {"from_a_random_post": came, "do": "Go through these tags: which things, poses or relations do not belong to what the user "
                                        "asked for (alcohol in a library)? If any, this same call with them in --leave-out (leave_out), still the same post. Did "
                                        "the user describe the whole picture? Then --no-post (no_post) instead"}, **info}
            base["to_user"] = TO_USER
    if args.command == "generate":
        base.update(executed=not args.dry_run, **({"workflow": pipeline} if pipeline else {}))
        if args.dry_run:
            base["cost"] = batch_cost([item.pop("cost") for item in items])
    files = [Path(item["output"]).as_posix() for item in items if item.get("output") and args.command == "generate" and not args.dry_run]
    if files:
        base["show"] = {"markdown": "\n".join(f"![image {number}](<{file}>)" for number, file in enumerate(files, 1)),
                        "note": "Put these lines into your answer as they are: the user sees the pictures. The path as text only if they ask, "
                                "or if your chat shows no pictures",
                        "unseen": UNSEEN}
        base["to_user"] = TO_USER
    if samples:
        base.update(samples.record())
        if args.dry_run:
            base["samples"] = [{"number": number, "artists": samples.names(number - 1), "prompt": item["prompt"]} for number, item in enumerate(items, 1)]
        else:
            agent_style.keep_round(session, args, base, items)
            base.update(samples.finish(source, session, args, items))
            base["show"] = base.get("picture") or base["show"]
            base.pop("picture", None)
        first = items[0]
        return {**info, **base, "count": len(items), "prompt": first["prompt"], "negative_prompt": first["negative_prompt"], "parameters": first.get("parameters"),
                **({"size_from": first["size_from"]} if "size_from" in first else {})}
    if args.count == 1:
        first = {"not_made_yet": "This is only a preview, there is no image. To make it: the same call without dry-run"} if args.command == "generate" and args.dry_run else {}
        return {**first, **({"check_first": info.pop("check_first")} if "check_first" in info else {}), **items[0], **info, **base}
    return {**info, **base, "count": len(items), "items": items}


# Models describe what they asked for as if it were in the picture.
UNSEEN = ("You have NOT seen this image, and things that were asked for are often missing. Do not write that it shows them. Write only that it is made, and ask the "
          "user whether it is as they wanted. (If you can see pictures you may look at it first and then name what is missing.)")
# An agent that reads commands all day shows them to the user, who only chats.
TO_USER = ("Answer in the user's language and in plain words; tags and prompt text may be named. No commands, options, tool names or ids such as r6: "
           "call the scenes 1, 2, 3, and offer the next step yourself")


def near_tags(context, word):
    """For a word that is no tag: tags with one of its words, so that nobody concludes that there is nothing."""
    from core.agent_scenes import stems
    from app.backend.server.autocomplete_commands import search_kr_tags
    found = {}
    for part in stems(word)[:4]:
        rows = [row for row in search_kr_tags(context, part, limit=40) if part in row["tag"] and row.get("cat") != "character"]
        found.update({row["tag"]: row for row in sorted(rows, key=lambda row: -int(row.get("count") or 0))[:8]})
    note = "No tag has this name" + (". `near` = tags with one of its words" if found else "")
    return {**({"near": list(found)} if found else {}), "note": note + ". Look it up in the user's own words, or use explore"}


def remember(session, args, kind, result, total):
    """Give a result a short name, so that the next command can continue it with --from."""
    if session is None or not result[total]:
        return result
    from core.agent_session import keep_result
    identifier = keep_result(session, args, kind, result[total])
    return {"result": identifier, **result, "continue": f"random --from {identifier}" + (
        f" | event-map narrow --from {identifier} --include ..." if kind == "event_map" else "")}


def batch_cost(costs):
    if len(costs) == 1 or not costs[0]["applicable"]:
        return costs[0]
    return {**costs[0], "images": len(costs), "anlas_each": [cost["anlas"] for cost in costs],
            "anlas": sum(cost["anlas"] for cost in costs), "anlas_if_paid": sum(cost["anlas_if_paid"] for cost in costs)}


def comfy_needs(context):
    from core.agent_setup import comfy_model_need
    if missing := missing_credential(context, "COMFYUI"):
        return missing
    names = agent_models(context)
    return {"requires_user_input": True, "needs": [comfy_model_need(names)]} if names else {}


def agent_models(context):
    from core.agent_workflow import server_models
    return server_models(context.secure_token_manager.get_token("comfyui_url")) or []


def missing_credential(context, mode):
    from core.agent_setup import credential_need
    key = {"NAI": "nai_token", "WEBUI": "webui_url", "COMFYUI": "comfyui_url"}[mode]
    if context.secure_token_manager.get_token(key):
        return {}
    return {"requires_user_input": True, "needs": [credential_need(mode)]}


def describe_request(args):
    """One line for the image page: what this command asked for."""
    if getattr(args, "moves", None):
        return " · ".join(["자리 옮기기", *(row["prompt"] for row in args.moves)])[:80]
    if getattr(args, "scene", None) is not None:
        return " · ".join(["장면", *(row["name"] for row in getattr(args, "characters", None) or [] if row.get("name")), args.scene]).rstrip(" ·")[:80]
    if not getattr(args, "random", False):
        text = " ".join(args.prompt.split())
        return text[:80] + ("..." if len(text) > 80 else "")
    parts = [("검색", args.query), ("포함", args.include), ("태그", args.pins), ("인원", args.persons), ("제외", args.exclude)]
    return "랜덤 프롬프트" + "".join(f" · {name}: {value}" for name, value in parts if value)


def keep_image(session, args, result, group):
    """Note a saved image in the session. The image exists by now, so a failure here must not look like a failed generation."""
    try:
        stat = os.stat(result["output"])
        params = result["parameters"]
        return {"image": session.add("images", {
            **group, "file": result["output"], "stamp": [stat.st_size, stat.st_mtime_ns], "mode": args.mode,
            "model": params.get("model"), "seed": params.get("seed"), "width": result["width"], "height": result["height"],
            "settings": {key: params[key] for key in ("steps", "cfg_scale", "sampler", "scheduler", "cfg_rescale") if params.get(key) is not None},
            "preset": result["preset"], "prompt": result["prompt"], "negative_prompt": result["negative_prompt"]})}
    except Exception as exc:
        return {"image": None, "session_note": f"The image is saved but not listed in the session: {exc}"}


def generate_one(context, service, args, result, params, pipeline, index, info, secrets):
    seed = args.image_seeds[index] if getattr(args, "image_seeds", None) else pick_seed(context, args, 0 if getattr(args, "artists", None) else index)
    rows = result.get("characters", getattr(args, "characters", None))
    if "characters" in result:
        params = {**params, **character_values(rows)}
    if getattr(args, "like_values", None):   # what the picture says, not what the app's rules would add to it
        context.session_cond_override = {"enabled": False}
    dispatch = service.enqueue_remote_request({"prompt": result["prompt"],
        "negative_prompt": result["negative_prompt"], "prompt_run_id": result.get("prompt_run_id", ""),
        "overrides": {**params, "seed": seed, **({"_comfyui_bypass_seed": seed} if pipeline else {})}}, enqueue=False)
    if not dispatch.ok:
        raise CliError("generation_blocked", dispatch.blocked_reason, missing_credential(context, args.mode))

    if getattr(args, "characters", None) and dispatch.request.params.get("model") == "NAID3":
        raise CliError("invalid_arguments", "NAID3 has no separate character prompts; put the character's tags into the prompt")

    def effective(values):
        # A Bypass or locked graph fixes these itself; report what is really used.
        if pipeline:
            values = {**values, **pipeline.get("fixed_by_workflow", {}), "model": pipeline["model"]}
        return values

    request = dispatch.request
    out = {"request_id": dispatch.request_id, "parameters": effective(dispatch.websocket_payload()["params"]),
           "negative_prompt": request.params.get("negative_prompt", "")}
    if rows:
        out["characters"] = rows
    if getattr(args, "checked", None):
        from core.agent_cases import signature
        if args.checked[index] != signature({**out, "prompt": result["prompt"]}, result["preset"]):
            raise CliError("preview_changed", "The case changed after validation. Check its preview before retrying")
    if args.dry_run:
        return {**out, "cost": generation_cost(context, request.params, args.mode)}
    target = output_paths(args)[index]
    record = {"schema": 1, "mode": args.mode, "preset": result["preset"], "prompt": request.params.get("input", ""),
              "negative_prompt": out["negative_prompt"], "request_id": dispatch.request_id,
              **{key: out["parameters"].get(key) for key in ("model", "seed", "width", "height", "steps", "cfg_scale", "sampler", "scheduler")}}
    if fixing := getattr(args, "fixing", None):
        record["changed_part"] = fixing["record"]
    if refined := getattr(args, "refined", None):
        record["refined"] = refined
    if pipeline:
        record["workflow"] = pipeline["workflow"]
    if rows:
        record["characters"] = rows
    if rows := getattr(args, "references", None):
        record["references"] = rows
    for key, value in (("source_id", result.get("source_id")), ("event_map_pins", (info.get("dataset") or {}).get("pins")),
                       ("event_map_include", (info.get("dataset") or {}).get("include")),
                       ("event_map_exclude", (info.get("dataset") or {}).get("exclude")),
                       ("random_seed", args.random_seed), ("scene", args.scene), ("made_from", info.get("made_from"))):
        if value is not None:
            record[key] = value
    stored, size, metadata = save_image(service, request, target, record, secrets, *([fixing["finish"]] if fixing else []))
    executed = stored.item.generation_params
    if getattr(args, "references", None):
        sent = executed.get("_executed_reference_slots") or []
        if len(sent) != len(args.references) or any(row.get("blocked") for row in sent):
            out["references_problem"] = "The image was made, but not all reference pictures were sent with it"
    out["parameters"] = effective({key: executed.get(key, value) for key, value in out["parameters"].items()})
    return {**out, "prompt": executed.get("input", result["prompt"]),
            "negative_prompt": executed.get("negative_prompt", out["negative_prompt"]), "output": str(target), "bytes": size,
            "width": stored.item.image.width, "height": stored.item.image.height, "metadata": metadata}


def redact(value, secrets):
    if isinstance(value, dict):
        return {key: redact(item, secrets) for key, item in value.items()
                if str(key).lower() not in {"credential", "token", "nai_token", "authorization", "_key"}}
    if isinstance(value, (list, tuple)):
        return [redact(item, secrets) for item in value]
    if isinstance(value, str):
        from core.agent_protocol import mask_url_credentials
        for secret in sorted((s for s in secrets if isinstance(s, str) and len(s) >= 4), key=len, reverse=True):
            value = value.replace(secret, "[REDACTED]")
        value = mask_url_credentials(value)
    return value


class Diagnostics(io.TextIOBase):
    """Service prints: kept out of the JSON protocol, but the last lines go with an error (and to --log)."""

    def __init__(self):
        self.lines = deque(maxlen=400)

    def writable(self):
        return True

    def write(self, text):
        self.lines.extend(line.rstrip() for line in str(text).splitlines() if line.strip())
        return len(text)

    def tail(self, secrets, count=15):
        # Remove secrets before shortening: half a token would no longer be recognised.
        return [line[:600] for line in redact(list(self.lines)[-count:], secrets)]


def write_log(path, lines):
    try:
        with open(Path(path).expanduser(), "a", encoding="utf-8") as file:
            file.write("".join(line + "\n" for line in lines))
    except OSError:
        pass   # a missing log must not turn a finished generation into an error


RAW = {"capabilities", "call", "batch"}


def uses_profile(args):
    if args.command in RAW:
        return bool(getattr(args, "standalone", False))
    return args.command not in {"inspect", "profile", "mcp"}


def session_command(session, args):
    from core.agent_compose import options
    if args.action == "clear":
        def clear(data):
            for key in ("engine", "models", "presets", "options", "listed", "listed_references", "shown", "case_preview", "draft_recent", "drawn"):
                data.pop(key, None)
            data.update(results=[], images=[])
        session.update(clear)
    return {"session": session.name, "engine": session.data.get("engine"), "models": session.data.get("models") or {},
            "presets": session.data.get("presets") or {}, "options": options(session), "results": session.data["results"], "images": session.data["images"]}


def setup_command(source, args, session):
    from core import agent_connections, agent_profile, agent_setup
    lately = agent_connections.used_lately(session)
    # "ready" has to be true. NovelAI is asked only when nobody will look at the settings: they go on from the last use.
    contact = args.mode if args.mode != "NAI" or lately and args.engine_from != "argument" else None
    evidence = agent_connections.evidence(source, check=args.check, server=contact)
    needs = []
    if agent_profile.describe(args).get("other_profiles"):
        needs.append(agent_setup.profile_need(agent_profile.folders(args)))
    if args.engine_from in {"default", "app_last_used"} and sum(row["configured"] for row in evidence["engines"]) != 1:
        needs.append(agent_setup.engine_need(evidence))
    if needs:
        code = "engine_choice_required" if needs[0]["id"] == "engine" else "profile_selection_required"
        raise agent_setup.SetupRequired(code, "The user has to choose first. Ask every question in `needs`, then run `then` in this order.",
                                        {"requires_user_input": True, "needs": needs, "evidence": evidence})
    from core.agent_workflow import guide
    chosen, model = agent_connections.picked(session, args.mode, args)
    settings, pipeline, saved_model = request_settings(args, chosen, model)
    rules = guide(pipeline) if pipeline else []
    from core.agent_compose import options
    found = agent_setup.overview(source, args.mode, evidence, workflow=pipeline, session_model=model or saved_model,
                                 most_models=100000 if args.every_model else 40)
    using = " · ".join([f"폴더 {agent_profile.label_of(source.user_root, source.project_root, os.environ)}",
                        f"엔진 {agent_connections.ENGINES[args.mode]}", f"프리셋 {settings.get('preset') or '없음'}"])
    resumed = lately and found["ready"]
    return {"summary": ("이전 설정을 이어서 사용합니다: " if resumed else "") + using, **({"resumed": session.data["saved"]} if resumed else {}), **found,
            "engine_from": args.engine_from, "settings": settings, "workflow": pipeline, "options": options(session),
            "to_generate": "generate --scene \"what the user wants to see\" --character \"name\". Use --cases for different scenes. Use draft to look up tags first",
            **({"workflow_guide": rules} if rules else {}), "presets": agent_setup.recent_presets(source, args.mode, chosen)}


def request_settings(args, chosen, model):
    """(what a generation without further options would use, the ComfyUI pipeline or None, the model a chosen preset brings)."""
    from core import agent_workflow
    from core.prompt_engineering_settings import get_prompt_engineering_store
    with isolated_session(args, []) as (context, source):
        store = get_prompt_engineering_store(context)
        use_chosen_preset(args, store, chosen)
        preset, saved, origin = app_or_preset_settings(context, source, args, store)
        if model and args.mode == "NAI":
            from core.agent_setup import resolve_model
            model = resolve_model(source, model)   # stored as nai:<key>
        params, pipeline = {"model": model} if model else {}, None
        if args.mode == "COMFYUI":
            agent_workflow.select(context, "current")
            params.update(agent_workflow.patch_request(context.remote_params, params))
            pipeline = agent_workflow.pipeline({**context.remote_params, **params}, context)
        # The app's own request builder fills in what was never saved, as for a real generation; nothing is queued.
        from core.headless_generation_service import HeadlessGenerationService
        params = HeadlessGenerationService(context)._normalized_params({"prompt": "", "overrides": params}, args.mode, "")
        if pipeline:
            params.update({**pipeline.get("fixed_by_workflow", {}), "model": pipeline["model"]})
        if args.mode != "NAI" and is_nai_model(context, params.get("model")):
            params["model"] = None   # the default of a profile that was never set up for this engine
            if pipeline:
                pipeline["model"] = None
        settings = {"preset": preset, "from": origin["from"],
                    **{key: params.get(key) for key in ("model", "width", "height", "steps", "cfg_scale", "sampler", "scheduler")}}
        from core.agent_size import in_app
        if (sized := in_app(source, args.mode)) != "preset":
            settings["size_from"] = {"random": "Rnd Res", "post": "Auto Res"}[sized]
        if args.mode == "NAI":
            cost = generation_cost(context, params, "NAI")
            settings.update(anlas=cost["anlas"], anlas_if_paid=cost["anlas_if_paid"])
        return settings, pipeline, saved.get("model") if chosen else None


def dispatch(args, secrets, record):
    """Run one parsed command. `record` is the profile record that goes with the answer."""
    from core import agent_profile
    if args.command == "profile":
        if args.action in {"use", "share"} and not args.path:
            raise CliError("invalid_arguments", f"profile {args.action} needs a folder")
        return (agent_profile.status(args) if args.action == "status"
                else agent_profile.share_data(args.path) if args.action == "share"
                else agent_profile.save_choice(args.path if args.action == "use" else None))
    if args.command == "guide":
        from core.agent_guides import guide
        return guide(args.topic)
    if args.command == "mcp":
        from core.agent_mcp import config
        return config(args)
    if args.command == "inspect":
        from core.agent_image import inspect
        if not Path(args.image).expanduser().is_file():
            raise CliError("missing_data", "Image file does not exist")
        return inspect(args.image)
    if args.command in RAW:
        args.mode = args.mode or "NAI"
        from core.agent_client import run_discovery_command
        return run_discovery_command(args, Path(__file__).resolve().parents[1], secrets)

    if args.command in {"jobs", "server", "page", "serve"}:
        raise CliError("invalid_arguments", f"{args.command} is answered by NAIA_cli.py itself")
    if args.command in {"setup", "generate"}:   # before any other question: its answer would not help
        check_permissions()

    from core import agent_connections
    from core.agent_session import Session, apply_result, name_of
    source, _ = agent_profile.resolve(args)
    session = Session(source, name_of(args))
    if getattr(args, "plan", None):
        from core.agent_cases import restore
        restore(args, session)
    if getattr(args, "series", None):
        from core.agent_cases import run
        return run(args, source, session, secrets, record)
    if args.command == "session":
        return session_command(session, args)
    if args.command == "look":
        from core.agent_look import look
        return look(source, session, args)
    if args.command == "picked":
        from core.agent_remote import picked_command
        return picked_command(source)
    if getattr(args, "picked", False) and args.command in {"random", "generate"}:
        from core.agent_remote import use
        args.picked_as = use(source, session, args)
    if args.command == "options":
        from core.agent_compose import options_command
        return options_command(session, args)
    if args.command == "connections":
        if args.action == "use":
            return agent_connections.choose(args, source, session)
        return {"session": session.name, "chosen": session.data.get("engine"), **agent_connections.evidence(source, check=args.check)}
    if args.command == "save":
        from core import agent_style
        if args.what != "preset":
            return agent_style.save(args, source, session)
        args.mode = agent_style._picture(session, args.picture, made_here=True)["image"]["mode"]
        with isolated_session(args, secrets) as (context, source):
            return execute(context, source, args, secrets, session)
    if getattr(args, "artists", None):
        from core import agent_style
        if args.again:
            agent_style.again(args, session)
            if args.size != "app":
                args.width = args.height = None
        args.asked = agent_style.remember(args)
    if getattr(args, "like", None):
        from core.agent_album import repeat
        repeat(source, args)
        session = None   # nothing of this conversation's settings belongs into it, and the session is read by the agent
        if getattr(args, "enlarging", None):
            from core.agent_enlarge import upscale
            with isolated_session(args, secrets) as (context, source):
                return upscale(context, source, args)
    elif args.command == "generate" and args.character:
        from core import agent_places
        if agent_places.again(args.character):
            agent_places.move(source, args, session)
    args.mode, args.engine_from = agent_connections.settle(args, source, session)
    record.update(engine=args.mode, engine_from=args.engine_from)
    app_mode = record.get("app_mode")
    if (args.engine_from in {"only_configured", "default", "model"} and app_mode not in (None, args.mode)
            and args.command in {"presets", "random", "generate"}):
        record["mode_note"] = (f"The app is in {app_mode} mode; this call used {args.mode}. "
                               f"Pass --mode {app_mode} for the app's own settings")
    if args.command in {"models", "assets"}:
        from core.agent_setup import model_catalog, asset_catalog, install_asset
        if args.command == "models":
            return model_catalog(source, args.mode)
        return asset_catalog(source) if args.action == "list" else install_asset(source, args.item, args.approve_download)
    if args.command == "setup":
        return setup_command(source, args, session)
    from core import agent_extras, agent_pictures
    for helpers in (agent_extras, agent_pictures):
        if args.command in helpers.COMMANDS:
            result = helpers.run(args, source)
            if args.command == "library" and args.kind == "reference" and args.action == "list":
                from core.agent_references import shown
                result.update(shown(source, session, result["items"], args.offset + 1))
            return result
    if getattr(args, "character", None) or getattr(args, "character_negative", None):
        args.characters = agent_pictures.prompt_characters(args, source)
    if getattr(args, "reference", None):
        from core import agent_references
        args.pictures = agent_references.prepare(source, session, args)
    if getattr(args, "from_result", ""):
        apply_result(session, args)
    remember = getattr(args, "remember_preset", False) and session is not None and not getattr(args, "moves", None)
    if remember:
        before = agent_connections.picked(session, args.mode)
    with isolated_session(args, secrets) as (context, source):
        result = execute(context, source, args, secrets, session)
    if remember:
        agent_connections.remember_preset(session, args.mode, result, before)
    return result


def stopped_command(argv, args):
    """What to run again after the user answered: the same words (a JSON request keeps its file or stdin form)."""
    return {"argv": list(argv), **({"note": "Send the same JSON request again"} if args.from_request else {})}


def respond(argv):
    """(payload, exit code) for one command. Never raises; everything services print stays out of the payload."""
    secrets: list[str] = []
    args, record = None, {}
    diagnostics = Diagnostics()
    from core.agent_client import AgentCallError
    try:
        args = parse_args(argv)
        validate(args)
        # Legacy services print diagnostics, including provider errors. Keep them
        # out of both the JSON protocol and stderr; only return sanitized errors.
        with redirect_stdout(diagnostics), redirect_stderr(diagnostics):
            from core import agent_profile
            if uses_profile(args):
                record.update(agent_profile.describe(args))
                if args.command == "generate" and not args.dry_run and record.get("other_profiles"):
                    raise CliError("profile_selection_required", record["warning"] + " Nothing was generated.",
                                   {"requires_user_input": True, **record})
            result = dispatch(args, secrets, record)
        payload, code = {"ok": True, "schema_version": 1, "result": result}, 0
    except AgentCallError as exc:
        payload, code = {"ok": False, "schema_version": 1, "error": {
            "code": exc.code, "message": str(exc), "details": exc.details}}, 2
    except KeyboardInterrupt:
        payload, code = {"ok": False, "schema_version": 1, "error": {"code": "interrupted", "message": "Interrupted; inspect the operation state before retrying. Work may already have started."}}, 130
    except Exception as exc:
        # Every error class of the agent modules carries a stable code; anything else is a service failure.
        known = isinstance(exc, ValueError) and type(exc).__module__.startswith("core.agent_") and hasattr(exc, "code")
        error = {"code": exc.code if known else "execution_failed", "message": str(exc)}
        if isinstance(exc, PermissionError):
            from core import agent_runtime
            if agent_runtime.limited():   # a folder of the user that the agent's sandbox does not let us write to
                known, exc = True, CliError(**agent_runtime.limited_error())
                error = {"code": exc.code, "message": str(exc)}
        if known and getattr(exc, "details", None):
            error["details"] = exc.details
        if not known:
            error["type"] = type(exc).__name__
        if not known or exc.code in PROVIDER_FAILURES:
            error["log_tail"] = diagnostics.tail(secrets)
        payload, code = {"ok": False, "schema_version": 1, "error": error}, 2 if known and exc.code not in PROVIDER_FAILURES else 1
    if args is not None and args.command not in RAW and isinstance((payload.get("error") or {}).get("details"), dict) and payload["error"]["details"].get("needs"):
        payload["error"]["details"]["resume"] = stopped_command(argv, args)
    if record:
        payload["profile"] = record
    if args is not None and args.log:
        write_log(args.log, redact(list(diagnostics.lines), secrets))
    payload = redact(payload, secrets)
    try:
        json.dumps(payload, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        payload, code = {"ok": False, "schema_version": 1, "error": {
            "code": "serialization_failed", "message": "Service result is not valid JSON"}}, 1
    return payload, code


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    payload, code = respond(sys.argv[1:] if argv is None else [str(item) for item in argv])
    print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    return code
