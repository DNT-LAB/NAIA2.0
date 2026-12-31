"""Stage an Electron release resource skeleton for NAIA.

This does not build Electron or package Python. It prepares the resource layout
that Electron can consume:

```
<target>/
  resources/
    naia-backend/
      NAIA_web_headless.py
      app/backend/...
      app/web/remote/...
      core/...
      interfaces/...
      utils/...
  user-data/
  README_RELEASE.txt
  AGENTS.md, CLAUDE.md, .mcp.json
```
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import shutil

try:
    from tools.stage_release_assets import collect_release_files
    from tools.write_release_metadata import write_release_metadata
except ModuleNotFoundError:  # pragma: no cover - used when executed as a script.
    from stage_release_assets import collect_release_files
    from write_release_metadata import write_release_metadata


BACKEND_RESOURCE_DIR = Path("resources") / "naia-backend"


@dataclass(frozen=True)
class ElectronStageResult:
    source_root: str
    target_root: str
    backend_root: str
    files: list[str]
    copied: bool


def _is_backend_resource_file(relative: Path) -> bool:
    posix = relative.as_posix()
    return not posix.startswith("app/electron/")


def collect_electron_backend_files(source_root: str | Path) -> list[Path]:
    return [
        relative
        for relative in collect_release_files(source_root)
        if _is_backend_resource_file(relative)
    ]


# 사용자가 Codex · Claude 같은 AI 에이전트에게 NAIA 를 맡길 때 에이전트가 읽는 안내(2026-11-06 사용자 지시).
# 에이전트가 읽으므로 영어로 쓴다. 상세는 `NAIA_cli.py --help` 와 `capabilities` 가 스스로 알려 준다.
AGENT_CLI_README = [
    "Using NAIA from an AI agent (Codex, Claude, other CLI agents)",
    "",
    "NAIA ships a command-line tool for agents. Run it with the bundled Python, from this folder:",
    "  resources\\python\\python.exe resources\\naia-backend\\NAIA_cli.py --help",
    "Start NAIA.exe once before the first use: it installs the Python packages the tool needs (error runtime_env_missing).",
    "Every command prints one JSON object on stdout ({\"ok\": ..., \"result\" or \"error\": ...}).",
    "",
    "1. The user means the NAIA window (its screen, selection or live settings), or you already work in it together: talk to",
    "   the running app. That it is open is no reason by itself. Read its state before you change it.",
    "     NAIA_cli.py capabilities overview --server http://127.0.0.1:7243",
    "     NAIA_cli.py capabilities search \"character reference\" --server http://127.0.0.1:7243",
    "     NAIA_cli.py capabilities describe <id> --server http://127.0.0.1:7243",
    "     NAIA_cli.py call <id> --server http://127.0.0.1:7243 --input @request.json",
    "   http://127.0.0.1:7243 is the default address; use the address the NAIA window shows if it differs.",
    "2. Everything else (the default), NAIA open or closed: the CLI uses this folder's user-data and the settings the app last",
    "   saved. Every result names the folder it used (\"profile\"); --user-data <folder> selects another one.",
    "     NAIA_cli.py setup                                      (which engine, what is missing, what to ask the user)",
    "     NAIA_cli.py setup --page                               (opens that page in the browser at any time)",
    "     NAIA_cli.py setup --wait                               (after setup: waits for the user's answer on the page it opened)",
    "     NAIA_cli.py connections use COMFYUI                    (remember the user's answer: NAI, WEBUI or COMFYUI)",
    "     NAIA_cli.py profile",
    "     NAIA_cli.py presets",
    "     NAIA_cli.py --mode COMFYUI workflow status            (workflow and model really sent; set-model changes them)",
    "     NAIA_cli.py search \"library, reading\"                (tag archive; ratings only with --ratings)",
    "     NAIA_cli.py event-map suggest \"library, reading\"     (find tag names; Korean words work too)",
    "     NAIA_cli.py draft \"rain, umbrella\" --depth 3             (intent, exact conditional counts, lift and optional tags)",
    "     NAIA_cli.py characters \"tenko shibuki\" --deep           (frequent companions and weapons, general posts by default)",
    "     NAIA_cli.py generate --scene \"\" --from r1                (draws from that result; r1.2 = its second scene)",
    "     NAIA_cli.py event-map narrow --include \"library, *solo\" --exclude \"hat\"   (posts and tags that are left)",
    "     NAIA_cli.py generate --random --query \"library\" --count 4 --output out.png --dry-run",
    "     NAIA_cli.py generate --random --include \"library, *solo\" --exclude \"hat\" --output out.png --dry-run",
    "     NAIA_cli.py page                                       (address of a page that shows the images made)",
    "     NAIA_cli.py inspect out.png                            (prompt, seed and model of a saved image)",
    "     NAIA_cli.py capabilities overview --standalone",
    "3. Ready-made tag sets (outfit, pose, two-person, expression, background; the web mini preset popup). Read-only,",
    "   works with NAIA closed:",
    "     NAIA_cli.py preset-sets kinds",
    "     NAIA_cli.py preset-sets search \"school uniform\" --kind outfit",
    "     NAIA_cli.py preset-sets sets --kind outfit --seed <seed>     (each set has a ready \"text\")",
    "     NAIA_cli.py preset-sets random --kind expression",
    "   An image: say what the user wants, not a tag list from memory. NAIA takes a real post and the character data:",
    "     NAIA_cli.py generate --scene \"library, reading\" --character \"shiroko (blue archive)\"",
    "     NAIA_cli.py options                                       (how --scene works in this session; options set NAME VALUE)",
    "4. Helper tools. Read-only, work with NAIA closed:",
    "     NAIA_cli.py characters \"blonde hair, small breasts\"      (every question about characters: looks, work or name)",
    "        its answer has `picture`: a file with numbered thumbnails. Show it in the chat when the user would like to see them",
    "     NAIA_cli.py characters \"blue archive\" --page               (all of them in the browser; characters --picked = the choice)",
    "     NAIA_cli.py mcp --config                                  (agent tools. Claude Code: .mcp.json is included, approve it once.",
    "                                                               Other agents: register what this prints for this folder)",
    "     NAIA_cli.py e621 search tail / e621 show \"fluffy tail\"   (meaning, related tags, test prompt)",
    "     NAIA_cli.py viewpoint --view rear --height above          (camera and gaze as prompt tags; no options = the choices)",
    "     NAIA_cli.py combos \"1girl, library\"                      (tags that go with these)",
    "     NAIA_cli.py artists \"watercolor (medium)\"                (who draws these tags)",
    "     NAIA_cli.py thumbs search wlop --kind artist              (then thumbs save --kind artist --item wlop --output folder)",
    "     NAIA_cli.py library list --kind character                 (what the user saved in Assets; library show <id> --kind character)",
    "     NAIA_cli.py generate --prompt \"1girl\" --character asset:<id> --output out.png --dry-run      (NAI)",
    "",
    "LoRA training (setting it up on this PC or an SSH server, or running it): read and follow",
    "  resources\\naia-backend\\lora_training\\GUIDE.txt",
    "",
    "Rules for agents:",
    "- Use the user's current preset. Do not pass --preset/--model/size/steps unless the user asks for them.",
    "- If the user asks to open \"the web\" or \"the page\", run setup --page. Start NAIA itself only if they explicitly ask for the",
    "  NAIA program or the NAIA web app.",
    "- Another preset for this session: connections use COMFYUI --preset NAME (--app-preset follows the app again).",
    "- If setup returns workflow_guide, the user's own ComfyUI graph is in use: read it before changing a preset or a setting.",
    "- Run generate with --dry-run first: it shows the preset, final parameters, workflow and the Anlas cost.",
    "- If the user did not say which engine to use, run setup and ask; do not guess. Errors with \"needs\" say what to ask.",
    "  Ask the user before any generation that costs Anlas.",
    "- dispatch_complete means the command was accepted, not that an image is finished. Never blindly retry",
    "  a generation after a timeout; check the result first (jobs, session).",
    "- Large data (tag archive, event map) is read from any NAIA folder on this PC. Before downloading it, ask the user",
    "  whether another NAIA folder exists: profile share <folder>.",
    "- set_prompt changes only the fields you send (prompt and/or negative_prompt).",
    "- Never print or paste tokens. auth reports only whether a provider is configured.",
    "- NAIA does not filter content. The calling agent's own policy applies.",
    "",
]


# 에이전트가 폴더를 열면 저절로 읽는 안내(2026-12-26 사용자 지시). README_RELEASE.txt 는 스스로 찾아 읽지 않아서,
# 안내를 못 받은 에이전트가 폴더 전체를 뒤졌다. Codex 등은 AGENTS.md 를, Claude 는 CLAUDE.md 만 읽는다.
# 매 대화에 실리므로 짧게 둔다. "도움말을 보라" 로는 부족했다 - 자주 하는 부탁은 명령을 그대로 적는다.
AGENT_GUIDE = """# NAIA: guide for AI agents

This is the folder of the NAIA image app (`NAIA.exe`). For anything from NAIA use the NAIA MCP tools if you have them, otherwise
the command line below. Do not search the files: they are many gigabytes.

| The user asks | Run |
|---|---|
| "NAIA 셋업해 줘", is it ready | `resources/python/python.exe resources/naia-backend/NAIA_cli.py setup` |
| how a character looks, who looks like this | `... NAIA_cli.py characters "하츠네 미쿠"` |
| scenes, poses, tags | `... NAIA_cli.py draft "비, 우산"` (the user's own words) |
| a prompt without an image | `... NAIA_cli.py random --scene "rain, umbrella" --people 2` (MCP `random_prompt`) |
| an image | `... NAIA_cli.py generate --scene "library, reading" --character "NAME"` |
| an image described in detail | the same with `--no-post`: nothing from a random post |
| two or more people | the same, each with a place: `--character "NAME @ grid H13" --character "NAME @ grid R13"` (`guide places`) |
| "리모컨 띄워줘" | `... NAIA_cli.py remote` |
| "고른 걸로 그려줘" (picked in the remote) | `... NAIA_cli.py generate --picked` |
| "지금 켜 둔 NAIA 봐줘", "화면의 프롬프트 고쳐줘" (the open app) | `... NAIA_cli.py capabilities overview --server http://127.0.0.1:7243`, then `capabilities search WORD` and `call ID` with the same `--server` |
| "NAIA 서버 꺼 줘" | `... NAIA_cli.py server stop` (never kill a process) |

`...` is the same beginning as in the first row. More: `... NAIA_cli.py --help`, then `README_RELEASE.txt`.

- MCP: Claude Code offers the tools from `.mcp.json` in this folder; the user approves them once. Another program: show what
  `... NAIA_cli.py mcp --config` prints and, after a yes, register it for this folder only, never globally. New tools need a new conversation.
- Never make up a prompt or tags. `draft` only looks up; the prompt itself comes from `random` or `generate`. Show it as returned.
- `intent.unresolved` lists words that were not understood: continue with `--from` and `--resolve`, ask if the meaning is unclear.
- Several scenes or casts: one call with `--cases`. `--people` is per picture, `--count` is pictures.
- `setup`: if `needs` is empty, say `summary` in one line, otherwise ask its questions.
- `runtime_env_missing`: ask the user to start `NAIA.exe` once. `limited_permissions`: run outside your sandbox if the user allows it.
- Generate only when asked for an image. If it would cost Anlas, ask first (`--dry-run` shows it).
- Answer in the user's language, without commands, options or result ids. If an answer names a picture file, show it.
- Control the open app only when the user means it, and change only what they asked. Start `NAIA.exe` only if they ask for the app.
- `user-data` holds settings, tokens and images: do not read through it, edit it or print a token.
- LoRA training: follow `resources/naia-backend/lora_training/GUIDE.txt`.
"""
# Claude Code 는 폴더의 .mcp.json 을 스스로 읽고 사용자에게 한 번 승인을 받는다. 폴더를 옮겨도 되게 절대 경로를 쓰지 않는다.
AGENT_MCP = {"mcpServers": {"naia": {
    "command": "${CLAUDE_PROJECT_DIR:-.}/resources/python/python.exe",
    "args": ["-X", "utf8", "${CLAUDE_PROJECT_DIR:-.}/resources/naia-backend/NAIA_cli.py", "mcp"]}}}
AGENT_GUIDE_FILES = {"AGENTS.md": AGENT_GUIDE, "CLAUDE.md": "@AGENTS.md\n", ".mcp.json": json.dumps(AGENT_MCP, indent=2) + "\n"}


def _write_agent_guide(target: Path) -> None:
    for name, text in AGENT_GUIDE_FILES.items():
        (target / name).write_text(text, encoding="utf-8", newline="\n")


def _write_release_readme(target: Path) -> None:
    (target / "README_RELEASE.txt").write_text(
        "\n".join(
            [
                "NAIA Headless Electron release skeleton",
                "",
                "This folder is staged for Electron packaging.",
                "The backend resources live under resources/naia-backend.",
                "Writable runtime data belongs in user-data for portable mode or %APPDATA%/NAIA for installed mode.",
                "",
                "External runtime dependencies:",
                "- NovelAI account/token for NovelAI generation.",
                "- WebUI endpoint for WEBUI generation.",
                "- ComfyUI endpoint for COMFYUI generation.",
                "- Optional downloadable tag, preset, thumbnail, and model-support data.",
                "",
                "Validation artifacts:",
                "- RELEASE_MANIFEST.json lists staged files, sizes, and SHA-256 hashes.",
                "- CHECKSUMS.sha256 contains release payload checksums.",
                "",
                *AGENT_CLI_README,
            ]
        ),
        encoding="utf-8",
    )


def stage_electron_release(
    source_root: str | Path,
    target_root: str | Path,
    *,
    copy: bool = False,
) -> ElectronStageResult:
    source = Path(source_root).resolve()
    target = Path(target_root).resolve()
    backend_target = target / BACKEND_RESOURCE_DIR
    files = collect_electron_backend_files(source)

    if copy:
        if target.exists() and any(target.iterdir()):
            raise RuntimeError(f"Target directory is not empty: {target}")
        backend_target.mkdir(parents=True, exist_ok=True)
        (target / "user-data").mkdir(parents=True, exist_ok=True)
        _write_release_readme(target)
        _write_agent_guide(target)
        for relative in files:
            source_file = source / relative
            destination = backend_target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, destination)
        write_release_metadata(target)

    return ElectronStageResult(
        source_root=str(source),
        target_root=str(target),
        backend_root=str(backend_target),
        files=[relative.as_posix() for relative in files],
        copied=copy,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage NAIA Electron backend resources.")
    parser.add_argument("--source", default=".", help="Source checkout root.")
    parser.add_argument("--target", required=True, help="Target release skeleton directory.")
    parser.add_argument("--copy", action="store_true", help="Copy backend resources into the target skeleton.")
    args = parser.parse_args(argv)

    result = stage_electron_release(args.source, args.target, copy=args.copy)
    print(json.dumps(result.__dict__, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
