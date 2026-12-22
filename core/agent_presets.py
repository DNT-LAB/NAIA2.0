"""The generation presets of one NAIA folder, read only: the list with the latest used first, and what one of them holds.

The app writes a preset's file whenever its settings are synchronised (a generation, a switch, closing the app), so the
file time says when it was last used. The list needs no file contents, only names and times.
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Any

from core.prompt_engineering_settings import (
    RANDOMIZED_PRESET, default_preprocessing_options, is_randomized_preset_name, is_user_preset_file, randomized_slot_label,
    randomized_slot_name)


def _read(file: Path) -> dict[str, Any]:
    """Plain read: the app's own reader renames and restores damaged files, which is not ours to do."""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _part(data: dict[str, Any], *keys: str) -> dict[str, Any]:
    for key in keys:
        data = data.get(key) if isinstance(data.get(key), dict) else {}
    return data


def names(source: Any, mode: str) -> list[dict[str, Any]]:
    """[{"name", "modified"}], the latest changed file first; then what has no file of its own (default, randomized)."""
    found = []
    for file in (source.save_dir / "presets" / mode).glob("*.json"):
        if is_user_preset_file(file):
            try:
                found.append((file.stat().st_mtime, file.stem))
            except OSError:
                pass   # renamed or deleted in the app just now
    rows = [{"name": name, "modified": datetime.fromtimestamp(changed).strftime("%Y-%m-%d %H:%M")}
            for changed, name in sorted(found, reverse=True)]
    pools, using = _read(source.save_dir / "presets" / "randomized_pool.json"), current(source, mode, [row["name"] for row in rows])
    extra = [] if any(row["name"] == "default" for row in rows) else ["default"]
    pool = pools.get(mode)
    if (pool.get("pool") if isinstance(pool, dict) else pool) or using == RANDOMIZED_PRESET:
        extra.append(RANDOMIZED_PRESET)
    extra += [randomized_slot_name(label) for label in _part(pools, "slots", mode)]
    return rows + [{"name": name, "modified": None} for name in extra]


def current(source: Any, mode: str, known: list[str]) -> str:
    """The preset the app was left with, as a CLI generation uses it (it does not read the app's snapshots)."""
    last = _read(source.save_dir / "presets" / "last_used_preset.json")
    randomized = str(_part(last, "randomized").get(mode) or "")
    slots = _part(_read(source.save_dir / "presets" / "randomized_pool.json"), "slots", mode)
    if randomized == RANDOMIZED_PRESET or randomized_slot_label(randomized) in slots:
        return randomized
    name = str(last.get(mode) or "")
    return name if name in known else "default"


def contents(source: Any, mode: str, name: str, *, as_in_app: bool) -> dict[str, Any]:
    """What the preset puts around a prompt. `as_in_app`: the negative the app shows now, which the user may have changed."""
    if is_randomized_preset_name(name):
        return {"name": name, "fixed": False}   # drawn anew for each prompt
    data = _read(source.save_dir / "presets" / mode / f"{name}.json")
    module, main = _part(data, "module_settings"), _part(data, "main_settings")
    base = _part(_read(source.save_dir / f"PromptEngineeringModule_{mode}.json"), mode)
    module = {**base, **module, "preprocessing_options": {
        **default_preprocessing_options(), **_part(base, "preprocessing_options"), **_part(module, "preprocessing_options")}}
    negative = main.get("negative", main.get("negative_prompt"))
    if as_in_app or negative is None:
        from core.agent_profile import app_settings
        shown = app_settings(source, mode)["negative_prompt"]
        negative = shown if shown is not None else negative
    return {"name": name, "fixed": True, "prefix": str(module.get("pre_prompt") or ""), "postfix": str(module.get("post_prompt") or ""),
            "negative": str(negative or ""), "auto_hide": str(module.get("auto_hide_prompt") or ""),
            "options": [key for key, on in module["preprocessing_options"].items() if on]}
