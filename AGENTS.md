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

## Agent CLI (`NAIA_cli.py`)

- `NAIA_cli.py --help` and `capabilities overview` are the reference; every command prints one JSON object.
- **Profile (which NAIA folder).** Order: `--user-data` > `NAIA_USER_DATA_DIR`/`NAIA_PORTABLE` > saved choice (`profile use <path>`) > the `user-data` of the portable that contains the program > `%APPDATA%/NAIA`. Every result has a `profile` record. If nothing was selected and other profiles exist, dry-runs warn and a real `generate` stops with `profile_selection_required`. `profile` also shows the one tag archive that is read and the other copies on disk (never delete them without asking).
- **Settings.** Without `--preset` a request uses what the app last saved for that mode (parameters, negative prompt, ComfyUI workflow); `settings.differs_from_preset` shows where that differs from the current preset. `--preset X` puts that preset over it. Nothing is written back.
- **ComfyUI workflow.** `workflow status` shows the workflow and model really sent, and every stored place that names another model. `workflow models` lists the server's files. `workflow set-model <file>`, `use custom|bypass|default` and `load <file>` print a plan; `--apply` writes it with a backup in `save/cli_backups` and is refused while the app is open. `generate --workflow ...`/`--model ...` change one call only.
- **Prompt sources.** `search`/`random`/`generate --random` read the tag archive (matches are cached in `cache/agent_pool`); `event-map`, `--include` and `--pins` use the event map.
- **Narrowing down (what the app's Draft Mode does).** `event-map narrow --include "library, *solo" --exclude "hat" [--ratings gs] [--persons 1girl_solo]` returns the posts left, the split by rating and the tags those posts have, each with the count left if added; a word after `narrow` filters that list. A term matches part of a tag name (see `such_as`), `*name` only that tag; all terms must hold, there is no OR. Repeat it with more terms, then pass the same options to `random` or `generate --random`: included tags are kept by the prompt rules as in Draft Mode. It keeps no state and never touches the user's draft; do not drive the `/api/event-map/draft/*` routes of an open app, they change the user's prompt. `--pins "a, b"` is the exact-name form. Other prompt sources: `event-map suggest` and `tags` take English or Korean; ask for several words at once (`"도서관, 책, 안경"`), since the first Korean word loads the dictionary (about 5 s; about 15 s once after an update, then cached in `cache/agent_tags`). Ratings only through `--ratings`; `rating:e` in a query is an error. `no_matches` explains itself in `details`. The app's standing exclusion line is applied and reported (`--no-permanent-exclude`), but not to files given with `--parquet`.
- **Batches and records.** `--count N` makes N different prompts/images (`out-001.png`...); use it instead of N calls. Every PNG has a `naia_cli` text record (prompt, seed, model, workflow, source); read it with `inspect <image>`. A refused ComfyUI graph returns `provider_errors` with node and reason; `--log <file>` keeps the service output.
- Modules: `core/agent_profile.py`, `agent_workflow.py`, `agent_explore.py`, `agent_pool.py`, `agent_tags.py`, `agent_image.py`; tests `tools/test_agent_*.py`.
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
