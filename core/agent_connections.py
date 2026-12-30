"""Which image engine (NAI, WEBUI, ComfyUI) this profile can use, and which one to use for a request.

The user often does not say which engine they mean. `connections` shows what the profile knows - stored addresses, the
app's last mode, when each one last worked, what answers now - with a question an agent can ask as it stands.
Credentials are never returned: a token is only "configured", and the address of another computer is not shown.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import socket
import time
from typing import Any
from urllib.parse import urlsplit

from core import agent_profile

ENGINES = {"NAI": "NovelAI", "WEBUI": "Stable Diffusion WebUI", "COMFYUI": "ComfyUI"}
KEYS = {"NAI": "nai_token", "WEBUI": "webui_url", "COMFYUI": "comfyui_url"}
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def credentials(source: Any) -> dict[str, str]:
    """Stored values by engine. Read only: no token file is created."""
    file = source.config_dir / "secure_tokens.json"
    if not file.is_file():
        return {mode: "" for mode in KEYS}
    from core.secure_token_manager import SecureTokenManager
    store = SecureTokenManager(file)
    return {mode: str(store.get_token(key) or "").strip() for mode, key in KEYS.items()}


def _place(url: str) -> dict[str, Any]:
    try:
        parts = urlsplit(url if "://" in url else "http://" + url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return {"on_this_pc": False}
    if host in _LOOPBACK:
        return {"on_this_pc": True, "address": f"{host}:{port}" if port else host}
    return {"on_this_pc": False}


def _verified(source: Any) -> dict[str, str]:
    try:
        data = json.loads((source.config_dir / "NAIA_api_timestamps.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {mode: str(data.get(key + "_last_verified") or "") for mode, key in KEYS.items()} if isinstance(data, dict) else {}


def _listening(url: str) -> bool:
    """Is the port of an address on this PC open? Windows needs 2 s per attempt to report a closed one; an open one takes 1 ms."""
    parts = urlsplit(url if "://" in url else "http://" + url)
    try:
        socket.create_connection((parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)), timeout=0.4).close()
        return True
    except OSError:
        return False


def _answers(mode: str, value: str) -> bool:
    from core import api_verification
    if mode != "NAI" and _place(value)["on_this_pc"] and not _listening(value):
        return False
    check = {"NAI": api_verification.verify_nai_token, "WEBUI": api_verification.verify_webui_url,
             "COMFYUI": api_verification.verify_comfyui_url}[mode]
    try:
        return bool(check(value).success)
    except Exception:
        return False


def _last_mode(source: Any) -> str | None:
    mode = str(agent_profile.app_state(source).get("api_mode") or "").upper()
    return mode if mode in ENGINES else None


def evidence(source: Any, *, check: bool = False, probe: bool = True, server: str | None = None) -> dict[str, Any]:
    """What is known about each engine. Contacts addresses on this PC, and other hosts and NovelAI only with `check`.

    `server`: contacted wherever it is, because it is about to be used.
    """
    stored, verified, last = credentials(source), _verified(source), _last_mode(source)
    rows: list[dict[str, Any]] = []
    for mode, label in ENGINES.items():
        row: dict[str, Any] = {"mode": mode, "label": label, "configured": bool(stored[mode])}
        if row["configured"]:
            if mode != "NAI":
                row.update(_place(stored[mode]))
            row["last_verified"] = verified.get(mode) or None
            row["answers_now"] = None
        rows.append(row)
    ask = [row for row in rows if row["configured"] and probe and (
        check or row.get("on_this_pc") or row["mode"] == server)]
    if ask:
        with ThreadPoolExecutor(len(ask)) as pool:
            for row, found in zip(ask, pool.map(lambda item: _answers(item["mode"], stored[item["mode"]]), ask)):
                row["answers_now"] = found
    result: dict[str, Any] = {"engines": rows, "last_used": None}
    if last:
        file = source.save_dir / "app_settings.json"
        saved = datetime.fromtimestamp(file.stat().st_mtime).strftime("%Y-%m-%d %H:%M") if file.is_file() else None
        result["last_used"] = {"mode": last, "settings_saved": saved}
    result["suggested"] = _suggest(rows, last)
    result["question"] = _question(rows, last, result["suggested"])
    if any(row["configured"] and row["answers_now"] is None for row in rows):
        result["not_checked"] = "answers_now null = not contacted; `connections --check` also asks NovelAI and other computers"
    return result


def _suggest(rows: list[dict[str, Any]], last: str | None) -> str | None:
    usable = [row["mode"] for row in rows if row["configured"] and row["answers_now"] is not False]
    if last in usable:
        return last
    return usable[0] if len(usable) == 1 else None


def _question(rows: list[dict[str, Any]], last: str | None, suggested: str | None) -> str:
    names = [row["label"] for row in rows if row["configured"]]
    if not names:
        return "연결된 엔진이 없습니다. NovelAI, Stable Diffusion WebUI, ComfyUI 중 무엇을 쓰시겠습니까?"
    facts = []
    if last:
        facts.append(f"NAIA에서 마지막으로 쓰신 엔진은 {ENGINES[last]}입니다.")
    facts += [f"{row['label']}는 지금 {'연결됩니다' if row['answers_now'] else '응답하지 않습니다'}."
              for row in rows if row["configured"] and row["answers_now"] is not None]
    if len(names) == 1:
        return " ".join([*facts, f"{names[0]}로 진행할까요?"])
    first = [ENGINES[suggested]] if suggested else []
    return " ".join([*facts, "이번에는 무엇으로 만들까요? (" + ", ".join(dict.fromkeys(first + names)) + ")"])


def picked(session: Any, mode: str, args: Any = None) -> tuple[str | None, str | None]:
    """(preset, model) chosen for this engine; None = as in the app. With --preset or --app-preset in `args`: as if that were chosen.

    A model belongs to the preset it was chosen for: another preset brings its own.
    """
    preset, model = ((session.data.get(key) or {}).get(mode) for key in ("presets", "models"))
    if args is not None and (args.preset or args.app_preset):
        wanted = None if args.app_preset else args.preset
        return wanted, model if wanted == preset else None
    return preset, model


def remember_preset(session: Any, mode: str, result: dict[str, Any], before: tuple) -> None:
    """After a successful request, remember only this engine's preset. A newer user choice wins."""
    def change(data: dict[str, Any]) -> bool:
        presets, models = data.setdefault("presets", {}), data.setdefault("models", {})
        if (presets.get(mode), models.get(mode)) != before:
            return False
        if presets.get(mode) != result["preset"]:
            models.pop(mode, None)
        presets[mode] = result["preset"]
        return True

    try:
        result["preset_remembered"] = session.update(change)
    except (OSError, ValueError):
        # A failure to write session settings must never invite a second paid generation.
        result["preset_remembered"] = False
    if not result["preset_remembered"]:
        result.setdefault("warnings", []).append("Preset used for this request only. Check the current session before continuing.")


def choose(args: Any, source: Any, session: Any) -> dict[str, Any]:
    """`connections use <engine> [--preset P] [--model X]`: remember the user's answer for this session. The app is not changed."""
    if args.preset:
        from core import agent_presets
        from core.agent_session import SessionError
        import difflib
        known = [row["name"] for row in agent_presets.names(source, args.engine)]
        if args.preset not in known:
            raise SessionError("preset_not_found", f"{args.engine} has no preset {args.preset}",
                               {"similar": difflib.get_close_matches(args.preset, known, 8, 0.4), "latest": known[:8]})
    preset, model = picked(session, args.engine, args)
    presets, models = ({key: value for key, value in (session.data.get(name) or {}).items() if key != args.engine}
                       for name in ("presets", "models"))
    if preset:
        presets[args.engine] = preset
    if model:
        models[args.engine] = model
    if args.model:
        model = args.model
        if args.engine == "NAI":
            from core.agent_setup import resolve_model
            model = "nai:" + resolve_model(source, model)
        models[args.engine] = model
    chosen = session.choose(engine=args.engine, models=models, presets=presets)
    return {"session": session.name, **chosen,
            "note": "Used by later commands of this session that do not pass --mode, --preset or --model. The app's settings are unchanged."}


LATELY = 24 * 60 * 60   # seconds a session's settings are taken up again without asking


def _age(data: Any) -> float:
    try:
        return time.time() - time.mktime(time.strptime(data["saved"], "%Y-%m-%d %H:%M:%S"))
    except (KeyError, TypeError, ValueError, OverflowError):
        return float("inf")


def used_lately(session: Any) -> bool:
    """Age of the last session save, not proof of a successful generation. Setup checks readiness separately."""
    return 0 <= _age(session.data) < LATELY


def take_over(args: Any, source: Any, session: Any) -> str | None:
    """A session without an engine of its own starts with what the last one of this folder used; when that was, or None."""
    if args.mode or session.data.get("engine") in ENGINES or session.data.get("presets"):
        return None
    from core.agent_session import Session
    others = [Session(source, file.stem) for file in session.file.parent.glob("*.json") if file != session.file]
    others = [row for row in others if row.data.get("engine") in ENGINES and used_lately(row)]
    if not others:
        return None
    last = min(others, key=lambda row: _age(row.data)).data
    def copy(data: dict[str, Any]) -> str:
        for key in ("engine", "models", "presets", "options"):
            if last.get(key) is None:
                data.pop(key, None)
            else:
                data[key] = last[key]
        return last["saved"]

    return session.update(copy, inherited_at=last["saved"])


def undecided(args: Any, source: Any, session: Any) -> list[str]:
    """What only the user can settle before a generation: which NAIA folder, which engine. Contacts nothing."""
    open_questions = ["profile"] if agent_profile.describe(args).get("other_profiles") else []
    if not args.mode and session.data.get("engine") not in ENGINES and sum(map(bool, credentials(source).values())) != 1:
        open_questions.append("engine")
    return open_questions


def settle(args: Any, source: Any, session: Any) -> tuple[str, str]:
    """(mode, where it came from) for one command: --mode, then the session's choice, then what cannot be wrong.

    A generation never falls back to a guess when several engines are set up: they cost and look different.
    """
    if args.mode:
        return args.mode, "argument"
    if args.command == "workflow":
        return "COMFYUI", "command"
    if session.data.get("engine") in ENGINES:
        return session.data["engine"], "session"
    last = _last_mode(source)
    if args.command != "generate":
        return last or "NAI", "app_last_used" if last else "default"
    if str(args.model or "").lower().startswith(("nai:", "nai-diffusion")):
        return "NAI", "model"
    if args.credential_env or args.credentials_file:   # the caller brought one engine's credential, so it is not "several"
        return "NAI", "default"
    ready = [mode for mode, value in credentials(source).items() if value]
    if len(ready) == 1:
        return ready[0], "only_configured"
    from core.agent_setup import engine_needed
    raise engine_needed(evidence(source))
