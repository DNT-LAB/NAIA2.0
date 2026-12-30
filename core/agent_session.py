"""What one CLI conversation keeps between commands: chosen engine, preset and model, results (r1..) and images (g1..).

A small JSON file per session name, so it works with or without the resident server and survives a restart. A result is
kept as its conditions, not as posts: it is evaluated again when used. No credentials are ever written here.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Callable, Iterator

FOLDER = "agent_session"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
_KEEP = {"results": 50, "images": 500}
# What a result remembers, by kind; the same names as the command options.
CONDITIONS = {"archive": ("query", "exclude", "ratings", "parquet", "no_permanent_exclude"),
              "event_map": ("include", "exclude", "ratings", "persons", "people", "no_permanent_exclude")}


class SessionError(ValueError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.details = code, details or {}


def name_of(args: Any) -> str:
    name = getattr(args, "session", None) or os.environ.get("NAIA_CLI_SESSION") or "default"
    if not _NAME.fullmatch(name):
        raise SessionError("invalid_arguments", "--session takes up to 40 letters, digits, - or _")
    return name


@contextmanager
def _locked(file: Path) -> Iterator[None]:
    """One writer at a time, across processes. A lock left by a killed process is taken over."""
    lock = file.with_suffix(".lock")
    deadline = time.monotonic() + 5
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError):
            try:
                if time.time() - lock.stat().st_mtime > 10:
                    lock.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise SessionError("session_busy", "Another command is writing this session; run the command again")
            time.sleep(0.02)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


class Session:
    def __init__(self, source: Any, name: str):
        self.name = name
        self.file = source.cache_dir / FOLDER / f"{name}.json"
        self.data = self._read()

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        data = data if isinstance(data, dict) else {}
        return {**data, "results": list(data.get("results") or []), "images": list(data.get("images") or [])}

    def update(self, change: Callable[[dict[str, Any]], Any], *, inherited_at: str | None = None) -> Any:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with _locked(self.file):
            data = self._read()
            if inherited_at is not None and data != self.data:
                # A concurrent user choice takes precedence over automatic inheritance.
                self.data = data
                return None
            answer = change(data)
            for key, count in _KEEP.items():
                data[key] = data[key][-count:]
            # A copy keeps the original reuse window, including when the engine is unavailable.
            data["saved"] = inherited_at or time.strftime("%Y-%m-%d %H:%M:%S")
            temporary = self.file.with_suffix(f".{os.getpid()}.tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(temporary, self.file)
            self.data = data
        return answer

    def choose(self, **values: Any) -> dict[str, Any]:
        def change(data: dict[str, Any]) -> None:
            for key, value in values.items():
                data.pop(key, None) if value is None else data.__setitem__(key, value)
        self.update(change)
        return {key: self.data.get(key) for key in ("engine", "models", "presets")}

    def add(self, group: str, row: dict[str, Any]) -> str:
        """Store one row under the next free id; ids are not used twice in a session."""
        letter = {"results": "r", "images": "g"}[group]

        def change(data: dict[str, Any]) -> str:
            number = int(data.get("last_" + group) or 0) + 1
            data["last_" + group] = number
            data[group].append({"id": f"{letter}{number}", "time": time.strftime("%Y-%m-%d %H:%M:%S"), **row})
            return f"{letter}{number}"
        return self.update(change)

    def get(self, group: str, identifier: str) -> dict[str, Any]:
        for row in reversed(self.data[group]):
            if row.get("id") == identifier:
                return row
        raise SessionError("result_not_found", f"This session has no {identifier}",
                           {"session": self.name, "known": [row.get("id") for row in self.data[group][-20:]]})


def keep_result(session: Session, args: Any, kind: str, total: int) -> str:
    wanted = {key: getattr(args, key, None) for key in CONDITIONS[kind]}
    if wanted.get("parquet"):
        wanted["parquet"] = [str(Path(item).expanduser().resolve()) for item in wanted["parquet"]]
    wanted = {key: value for key, value in wanted.items() if value}
    phrases = list(getattr(args, "phrases", None) or [])   # narrowed further, still the same wish
    for row in reversed(session.data["results"]):
        if not row.get("unresolved") and row.get("kind") == kind and row.get("conditions") == wanted and row.get("total") == total and (row.get("phrases") or []) == phrases:
            return row["id"]   # asked again, nothing changed
    return session.add("results", {"kind": kind, "conditions": wanted, "total": total, **({"phrases": phrases} if phrases else {})})


def apply_result(session: Session, args: Any) -> None:
    """--from r1: put the stored conditions under the options of this command. More terms narrow it further."""
    name, _, number = args.from_result.partition(".")   # r6.2: the second scene that `explore` showed for r6
    row = session.get("results", name)
    scenes = row.get("scenes") or []
    if number and not (number.isdecimal() and 0 < int(number) <= len(scenes)):
        raise SessionError("result_not_found", f"{name} has no scene {number}", {"scenes": [f"{name}.{at}" for at in range(1, len(scenes) + 1)]})
    kind, stored = row["kind"], row["conditions"]
    if row.get("unresolved"):
        from core.agent_intent import require_ready
        if args.command != "explore" or number:
            require_ready(row["unresolved"], name)
        args.unresolved = list(row["unresolved"])
    if kind != "event_map" and (args.command in {"event-map", "explore"} or getattr(args, "scene", None) is not None):
        raise SessionError("invalid_arguments", f"{row['id']} is a tag archive search; this continues results of explore or event-map narrow")
    foreign = [key for key in ("query", "parquet", "include", "persons", "pins") if key not in CONDITIONS[kind]]
    if used := [key for key in foreign if getattr(args, key, None) and not (key == "query" and args.command in {"event-map", "explore"})]:
        raise SessionError("invalid_arguments", f"--{used[0]} does not go with {row['id']}, which is a "
                           + ("tag archive search" if kind == "archive" else "event map result"))
    if stored.get("people"):
        if getattr(args, "people", None) and args.people != stored["people"]:
            raise SessionError("people_conflict", "People per image changed. Start a new Draft search")
        args.people = stored["people"]
    for key in ("query", "include", "exclude", "persons"):
        if key in stored:
            more = getattr(args, key, "") or ""
            if key == "persons" and more:   # person groups within a filter are alternatives
                from core.agent_explore import split_list
                common = [name for name in split_list(stored[key]) if name in split_list(more)]
                if not common:
                    raise SessionError("people_conflict", "The new people filter does not overlap the previous search")
                args.persons = ", ".join(common)
            elif key != "query" or args.command != "explore":
                setattr(args, key, stored[key] + (", " + more if more else ""))
    if number:
        args.include = ", ".join([args.include, *("*" + tag for tag in scenes[int(number) - 1])]).strip(", ")
    args.kept_exclude = stored.get("exclude") or ""   # already as it was meant
    if "phrases" in row and args.command in {"random", "generate"} and args.scene is None and getattr(args, "prompt", None) is None:
        args.scene = ""   # a result of explore is drawn the same way by every command, so that the prompt shown is the one made
    args.phrases = list(row.get("phrases") or [])   # of the user's words, what no tag says
    if stored.get("parquet"):
        if args.parquet:
            raise SessionError("invalid_arguments", f"{row['id']} already names its parquet files")
        args.parquet = list(stored["parquet"])
    if not args.ratings_given and stored.get("ratings"):
        args.ratings = stored["ratings"]
    args.no_permanent_exclude = args.no_permanent_exclude or bool(stored.get("no_permanent_exclude"))
    args.event_map_rows = kind == "event_map"
