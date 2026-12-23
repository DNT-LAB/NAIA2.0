# Codex workspace guidance

## Project Docs

- Additional planning and handoff material can live under `docs/`.
- Markdown documents are intentionally ignored by the default git flow for distributable builds, so treat `docs/` materials as local reference unless the user explicitly asks to include them.
- For preset-axis, composer, or desktop/web parity work, check `docs/` for supporting contracts before changing UI/API behavior.

## App Packaging

- For Electron/App build work, check `release_package/` first.
- `release_package/` is a gitignored local packaging workspace for reusable packaging code snapshots, build manifests, and release validation references.
- Do not assume files under `release_package/` are tracked. If a packaging change must become part of the source contract, mirror it back to the tracked source paths under `app/electron/`, `tools/`, `tests/`, or `release_assets/`.
- Keep normal git-clone web execution separate from Electron packaging. Electron/App release work should not make npm installation mandatory for users who only run the headless web session.
- Treat `PROJECT_LAYOUT_POLICY.md` as the source of truth for runtime/layout ownership. The default product path is Python Headless Web; Electron is an optional shell only.
- Keep canonical Remote Web source changes under `app/web/remote`. Do not recreate `ui/remote_web`; it is an old source path kept only as a documented legacy/fallback reference.
- For layout/runtime boundary work, run `python tools/check_project_layout_policy.py` before finishing.
- For refactor-plan driven work, keep `python tools/check_refactor_plan_execution_contract.py` passing so gate setup, implementation, modification, deletion, verification, post-work evaluation, and commit handling stay explicit.

## Remote Web UI

- UI-related work should use Chrome for inspection and validation.
- For remote-web tasks, first check whether `http://127.0.0.1:7243/` is reachable.
- Chrome DevTools Protocol is the default browser validation path for local Remote Web UI work.
- CDP outline:
  - Launch Chrome with a temporary profile and a debug port, for example `--headless=new --remote-debugging-port=9334 --user-data-dir=%TEMP%\codex-naia-cdp --no-first-run --no-default-browser-check --disable-sync --window-size=1100,900 http://127.0.0.1:7243/`.
  - Query `http://127.0.0.1:<port>/json/list` to find the page target and connect to `webSocketDebuggerUrl`.
  - Use DevTools methods such as `Runtime.evaluate`, `Page.reload`, and `Page.captureScreenshot` to open popups, simulate hover/focus/click states, inspect computed styles, and save screenshots.
  - Prefer temporary profiles and close the launched browser process after validation.
- If the remote server is not running, start it from the repository root with the launcher for the current OS.
  Windows, macOS, and Linux are all supported clone-user platforms; the launchers create `venv/` with Python 3.10 - 3.12 and install `requirements-headless.txt`.

```bat
:: Windows
call venv\Scripts\activate.bat
python NAIA_web_headless.py
:: or: run_NAIA_web.bat
```

```bash
# macOS / Linux
source venv/bin/activate
python NAIA_web_headless.py
# or: ./run_NAIA_web.command (macOS), ./run_NAIA_web.sh (Linux)
```

- The opt-in Electron shell launchers are `run_NAIA_electron.bat` / `run_NAIA_electron.command` / `run_NAIA_electron.sh`.
  On headless Linux, run them under `xvfb-run` and pass `--no-sandbox` when running as root.
- When adding or changing a launcher, keep all six `run_NAIA_*` launchers (`.bat`/`.command`/`.sh`) behaviorally aligned.

## LoRA training setup (`lora_training/`)

- When the user asks to set up or run LoRA training (this PC, an SSH server or a rented GPU), read `lora_training/GUIDE.txt` first and follow it. `trainer.py` there does the check, install, training and the server NAIA connects to; versions and training values are pinned, so do not improvise them.
- Ask before downloading models or using the GPU, and never print the connection key.

## Agent CLI (`NAIA_cli.py`)

- `NAIA_cli.py --help` and `capabilities overview` are the reference; every command prints one JSON object.
- **The user only chats.** Commands, options, tool names, result ids (`r6`) and file paths are yours, not theirs: never put them into an answer or explain them, unless the user asks about the CLI itself. Say in their language what you found, name tags and prompt text when that helps, call scenes 1, 2, 3, show the picture, and offer to do the next step yourself. Answers carry a `to_user` line as a reminder.
- **Start with `setup`.** It names the image engine that would be used (NovelAI, WebUI, ComfyUI) and lists everything missing at once: `needs` has a Korean question (`ask`) and the command for each answer (`then`). `connections` shows which engines are set up, which one the app used last and whether addresses on this PC answer now (`--check` also contacts NovelAI and other computers). If several engines are set up and the user named none, `generate` stops with `engine_choice_required`: ask, then `connections use <ENGINE> [--model X]` remembers the answer for this session without changing the app. Setup errors carry the same `needs` and `resume` (the stopped command). `needs` may start with the NAIA folder (`profile`): run each `then` in the given order. Never take a token in chat and never install anything the user did not approve.
- **Setup page.** While something is undecided, `setup` also opens a page in the user's browser (`page.address`; once, not again while it is open) with the NAIA folders, the engines, the settings that would really be used and where the large data is read from. Tell the user it is there, ask the questions in chat as well, and run `setup --wait`: it returns with the finished setup as soon as they press the button or the answer was given in chat, or with `waiting: true` after 90 seconds (run it again). The button does what the chat answers do: the folder is remembered (`profile use`), the engine and model only for this session. If everything is settled by an earlier choice, the page still opens on the first `setup` of a conversation, so that the user sees what will be used. When the user asks you to open "the web" or "the page", run `setup --page`. Start NAIA itself (`NAIA.exe`, `NAIA_web_headless.py`) only if they explicitly ask for the NAIA program or the NAIA web app. `--no-open` or `NAIA_CLI_NO_BROWSER=1` only returns the address. `settings` in the result holds the same values for you.
- **Resident server and sessions.** The first command starts a server on this PC only (127.0.0.1, private key); later ones reuse the loaded event map and tag dictionary. It ends after 30 idle minutes, never during a command, and when the portable is about to update itself. If it cannot be used the command runs in its own process and says so in `server`; `--no-server` or `NAIA_CLI_NO_SERVER=1` forces that. A cut-off call may have finished: look at `jobs [id]` and `session` before repeating it (`server_lost` is never retried by the CLI). `--no-wait` returns a job id at once, `jobs <id> --cancel` stops before the next image. A session (`--session NAME` or `NAIA_CLI_SESSION`) keeps the engine, results (`r1`: pass `--from r1` to `event-map narrow`, `random` or `generate --random`) and images (`g1`); it is a file under `cache/agent_session` without credentials. `page` gives the user an address that shows the session's images.
- **Profile (which NAIA folder).** Order: `--user-data` > `NAIA_USER_DATA_DIR`/`NAIA_PORTABLE` > saved choice (`profile use <path>`) > the `user-data` of the portable that contains the program > `%APPDATA%/NAIA`. Every result has a `profile` record. If nothing was selected and other profiles exist, dry-runs warn and a real `generate` stops with `profile_selection_required`. `profile` also shows the one tag archive that is read and the other copies on disk (never delete them without asking).
- **Large data is shared.** The tag archive and event map are read from the profile first, then from other NAIA folders on this PC (folders named with `profile share <path>`, saved profiles, the portable next to the program, `%APPDATA%/NAIA`), then from the program folder (`shared_data_order` in `profile`; `assets` shows `available_at`). Nothing is copied or merged, and settings, presets and tokens never come from another folder. A download is offered only when no folder has the data; ask first whether the user has a NAIA portable elsewhere (`profile share <folder>`).
- **Portable.** `resources/python/python.exe resources/naia-backend/NAIA_cli.py ...`. That Python has no packages; `core/agent_runtime.py` adds the ones the app installed in `user-data/runtime-env`. Before the app's first start the CLI answers `runtime_env_missing`: the user must start NAIA once.
- **Presets.** `presets` lists them, last used in the app first; `setup` names the latest five. If the user wants another one for this work: `connections use <engine> --preset NAME` keeps it for the session (with its own model, size and sampling), `--app-preset` follows the app again. The setup page offers the same choice with the preset's prefix, postfix, negative and filters.
- **The user's own ComfyUI graph.** When a Bypass or custom workflow is in use, `setup` returns `workflow_guide` (`workflow status`: `guide`). Read it before you change a preset or pass `--model`, `--steps` or `--cfg`: on a Bypass graph a preset changes only the prompt parts, the negative prompt and the size.
- **Settings.** Without `--preset` (and without a preset chosen for the session) a request uses what the app last saved for that mode (parameters, negative prompt, ComfyUI workflow); `settings.differs_from_preset` shows where that differs from the current preset. `--preset X` puts that preset over it. Nothing is written back.
- **ComfyUI workflow.** `workflow status` shows the workflow and model really sent, and every stored place that names another model. `workflow models` lists the server's files. `workflow set-model <file>`, `use custom|bypass|default` and `load <file>` print a plan; `--apply` writes it with a backup in `save/cli_backups` and is refused while the app is open. `generate --workflow ...`/`--model ...` change one call only.
- **Prompt sources.** `search`/`random`/`generate --random` read the tag archive (matches are cached in `cache/agent_pool`); `event-map`, `--include` and `--pins` use the event map.
- **From words to posts: `explore`.** `explore "비, 우산, 까치발로 서기"` takes the user's own words (Korean as it is). `read` says which tag each one became, other tags it can mean (`or`) and the posts left; a word that would leave fewer than 12 posts is written into the prompt instead of narrowing further; a part without a tag (`no_tag`, `only_part`) should be given as a short English phrase, with `near` as hints. `add` = tags these posts also have, `scenes` = their usual scenes (event compression). Go on with `explore "more" --from r6`, `random|generate --scene "" --from r6` (these posts) or `--from r6.2` (the second scene), with `--character` as usual. Use it before `tags`, `search` or `event-map` for any "how do I put this into a prompt". Code: `core/agent_scenes.py`.
- **Narrowing down (what the app's Draft Mode does).** `event-map narrow --include "library, *solo" --exclude "hat" [--ratings gs] [--persons 1girl_solo]` returns the posts left, the split by rating and the tags those posts have, each with the count left if added; a word after `narrow` filters that list. A term matches part of a tag name (see `such_as`), `*name` only that tag; all terms must hold, there is no OR. Repeat it with more terms, then pass the same options to `random` or `generate --random`: included tags are kept by the prompt rules as in Draft Mode. It never touches the user's draft; do not drive the `/api/event-map/draft/*` routes of an open app, they change the user's prompt. `--pins "a, b"` is the exact-name form. Other prompt sources: `event-map suggest` and `tags` take English or Korean; ask for several words at once (`"도서관, 책, 안경"`), since loading the dictionary takes about 5 s (about 15 s once after an update; the server then keeps it for ten idle minutes). Ratings only through `--ratings`; `rating:e` in a query is an error. `no_matches` explains itself in `details`. The app's standing exclusion line is applied and reported (`--no-permanent-exclude`), but not to files given with `--parquet`.
- **Making an image.** `generate --scene "library, reading" --character "shiroko (blue archive)"` is the normal way: only what the user asked for, and names (or the number in the last `characters` list; `"rumia, black hair"` changes a look; `"girl, NAME, silver hair, green eyes"` is a character of the user's own). NAIA draws a real post with these tags, takes the looks of the person on it out, gives each character a prompt of its own and adds the preset. Do not write a tag list from memory. A name that fits several characters is answered with `character_unclear` and a numbered picture: show it in the chat, ask the user, repeat the command with the number. Without `--output` the image goes into `cli_images` of the NAIA folder. After `--dry-run` the same command without it makes the shown prompt. `--prompt` sends exactly the given words without the preset's tags: only for a prompt the user dictated. `random --scene ...` returns the prompt only. `options` shows how this works in the session; `options set prompt_from event-map|archive|written`, `characters_in main`, `strip_looks always|preset` change it when the user wants that. Code: `core/agent_compose.py`.
- **Batches and records.** `--count N` makes N different prompts/images (`out-001.png`...); use it instead of N calls. Every PNG has a `naia_cli` text record (prompt, seed, model, workflow, source); read it with `inspect <image>`. A refused ComfyUI graph returns `provider_errors` with node and reason; `--log <file>` keeps the service output.
- **Permanent tools (MCP).** `NAIA_cli.py mcp` serves nine task-shaped tools over stdio (`character`, `explore`, `tags`, `tag_sets`, `random_prompt`, `generate`, `job`, `setup`, `more`) for agents that do not remember commands; every call goes to the resident server, `more` runs read-only commands only, and a long generation answers with a job id. `mcp --config` prints the client entry; in Pi it needs `"exposure": "direct"`, or the model never sees the tools. The CLI never writes an agent's configuration: show it and ask.
- **Questions about characters** ("what does Maiden (NIKKE) look like", "who has blonde hair and small breasts", "girls of Blue Archive"): `characters "maiden (nikke)"` or `characters "blonde hair, small breasts"` searches the app's character data by looks, work or name (English or Korean, all words must hold, `--exclude`, `--gender`). Check `read_as` when you passed Korean words. Do not answer them from the samples of `search`: those are posts. If the answer has `pictures.run`, run that download yourself; the character thumbnail pack needs no approval, every other download does. One name also returns `about`: looks, usual clothes and outfits with the share of pictures that show them. `search` adds the same answer (before its samples) when its words name a character or are only looks. The answer begins with `picture`: one image file with numbered thumbnails of the first 12 (`number` in each row). Decide whether the user would like to see it; if so show it **in the chat**, with your tool that sends or presents files or by putting `picture.markdown` into the answer, and take "number 3" as an answer. The best-known characters come first; for "random" or "any" add `--random` (a real draw from all that fit, others at every call; never pick an `--offset` yourself). If you cannot show pictures, or they want to look through many, add `--page`: it opens all of them in the user's browser, where they can choose some, and `characters --picked` returns the choice. The server downloads a missing pack by itself.
- **Helper tools (read-only, no engine needed).** `e621 search <word> | show <tag>` is the E621 research module: meaning, broader/narrower tags and a test prompt. `viewpoint --view rear --height above --distance close --gaze "looking back"` gives the text of the viewpoint window (구도 / 시점 제어) in the syntax of the engine; without options it lists the choices. `combos "tag, tag"` suggests tags that go with yours, `artists "tag, tag"` who draws them.
- **Pictures.** `thumbs` reads the app's thumbnails: `thumbs search <word> --kind style|artist|character`, then `thumbs save --kind K --item NAME --output FOLDER` writes image files to look at (existing files are never overwritten; style tags come with the same prompt without the tag). Preset pictures take a set id from `preset-sets`. A character's search row has the `prompt` the app would write.
- **Saved Assets.** `library list --kind character|v5-scene|scene|snapshot|reference` and `library show ID --kind K` read what the user saved: prompts and the path of the picture. These are the user's files; never change them. `assets` is only about downloads. NAI: `generate --character asset:ID[:VARIATION]` or `--character "girl, red hair"` (repeatable, with `--character-negative`) gives each character its own prompt; other engines have none, so put the tags into the prompt.
- Modules: `core/agent_profile.py`, `agent_workflow.py`, `agent_explore.py`, `agent_scenes.py` (`explore`), `agent_pool.py`, `agent_tags.py`, `agent_image.py`, `agent_connections.py`, `agent_presets.py`, `agent_session.py`, `agent_runtime.py` (packages of the portable), `agent_link.py` (client), `agent_server.py`, `agent_page.py`, `agent_setup_page.py`, `agent_characters.py`, `agent_character_page.py` (the grid), `agent_sheet.py` (thumbnails as one file), `agent_mcp.py` (the permanent tools), `agent_extras.py` (e621, viewpoint, combos, artists), `agent_pictures.py` (thumbs, library), `viewpoint.py` (copy of the formula in `viewpointWeights.mjs`; change both, a test compares them); tests `tools/test_agent_*.py`.
- Preset sets (the web mini preset popup `/의상` `/자세` `/표정` `/배경`: outfit `의상`, pose `자세` = `event`, two-person `2인` = `link`, expression `표정`, background `배경` = `scene`) are read-only through `preset-sets`. It does not generate, spend Anlas or write user data. `presets` is something else: saved generation settings.

```bash
python NAIA_cli.py preset-sets kinds                                   # kinds with counts
python NAIA_cli.py preset-sets categories --kind outfit               # categories > subcategories
python NAIA_cli.py preset-sets seeds --kind outfit --category <name>  # seed tags (groups of sets), Korean names
python NAIA_cli.py preset-sets sets --kind outfit --seed blazer       # sets: id, tags, add, text
python NAIA_cli.py preset-sets search 교복 --kind outfit               # by English tag or Korean name
python NAIA_cli.py preset-sets text --id <set id>                     # prompt text of one set
python NAIA_cli.py preset-sets random --kind expression [--seed <seed> | --category <name>] [--random-seed 7]
```

- A set's `text` (its `tags`, then its `add` tags, comma separated) is what the popup inserts; put it into a prompt as is.
- Rows with a non-empty `pool` belong to a separately listed pool. `search`, `seeds` and `random` skip them unless `--include-separate`, `--category <that category>` or `--pool <pool>` is given; pass the pool back with `--pool` when asking for `sets`.
- The same data is served to a running app by `GET /api/presets/catalog`, `/api/presets/sets` and `/api/presets/search` (`call http:GET:/api/presets/...`).

## CI

- `.github/workflows/ci.yml` runs on pushes to `future02`/`main` and on every PR: launcher syntax/line-ending checks, Electron main contract tests (Windows/macOS/Linux), remote-checkout-safe layout gates plus `tools/test_*.py` (Windows/Linux), and a Linux headless web smoke through `run_NAIA_web.sh`.
- Keep CI green. When adding a tracked test or a gate that works in a fresh remote checkout, add it to the workflow too.
- Gates that depend on local-only roots (`refactor_plans/`, `tests/`) are intentionally excluded from CI; run them locally.
