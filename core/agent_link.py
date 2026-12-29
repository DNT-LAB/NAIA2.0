"""The CLI side of the resident server: find or start it, hand over one command, wait for its answer.

Whatever goes wrong before a command was handed over, the command runs in this process as it did without a server. After
that it is never sent or run a second time: a generation may already cost something.
"""
from __future__ import annotations

import http.client
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable
import uuid

from core import agent_runtime

# Commands that gain from a warm process. Everything else answers at once, or drives another server.
SERVED = {"search", "event-map", "explore", "tags", "wildcards", "random", "generate", "presets", "preset-sets", "workflow", "auth", "setup",
          "characters", "image", "look", "e621", "combos", "artists", "thumbs", "library", "save", "remote"}
LOCAL = {"jobs", "server", "page"}   # and `remote open`
ROOT = Path(__file__).resolve().parents[1]
_ENV = ("APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME", "HOME", "USERPROFILE")


class LinkError(Exception):
    """The server cannot be used; `sent` says whether a command may have reached it."""

    def __init__(self, reason: str, sent: bool = False):
        super().__init__(reason)
        self.reason, self.sent = reason, sent


class Link:
    def __init__(self, folder: Path, state: dict[str, Any]):
        self.folder, self.state = folder, state

    @classmethod
    def read(cls, folder: Path) -> "Link | None":
        try:
            state = json.loads((folder / "server.json").read_text(encoding="utf-8"))
            return cls(folder, {"port": int(state["port"]), "pid": int(state["pid"]), "key": str(state["key"]),
                                "fingerprint": str(state["fingerprint"])})
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def ask(self, method: str, path: str, body: dict[str, Any] | None = None, *, timeout: float = 5) -> tuple[int, dict[str, Any]]:
        # http.client: no proxy, no redirect, so the key reaches nothing but this port.
        connection = http.client.HTTPConnection("127.0.0.1", self.state["port"], timeout=timeout)
        try:
            connection.request(method, "/control/" + path, None if body is None else json.dumps(body).encode("utf-8"),
                               {"X-NAIA-Agent": self.state["key"], "Content-Type": "application/json"})
            answer = connection.getresponse()
            return answer.status, json.loads(answer.read() or b"{}")
        finally:
            connection.close()

    def health(self) -> dict[str, Any] | None:
        try:
            status, body = self.ask("GET", "health", timeout=3)
        except (OSError, ValueError, http.client.HTTPException):
            return None
        return body if status == 200 and not body.get("stopping") else None


def folder_of(args: Any) -> Path:
    from core import agent_profile
    from core.agent_server import FOLDER
    return agent_profile.resolve(args)[0].cache_dir / FOLDER


def _spawn(folder: Path, args: Any) -> subprocess.Popen:
    from core import agent_profile
    root = str(agent_profile.resolve(args)[0].user_root)
    return detached([sys.executable, "-X", "utf8", str(ROOT / "NAIA_cli.py"), "--user-data", root, "serve"], folder, folder / "server.log")


def detached(command: list[str], folder: Path, log_file: Path) -> subprocess.Popen:
    """A process that outlives this one, without a console window."""
    options: dict[str, Any] = {"stdin": subprocess.DEVNULL, "close_fds": True, "cwd": str(folder)}
    with log_file.open("wb") as log:
        options.update(stdout=log, stderr=log)
        if os.name != "nt":
            return subprocess.Popen(command, start_new_session=True, **options)
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:   # agents often run commands inside a job that is killed as a whole
            return subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
        except OSError:
            return subprocess.Popen(command, creationflags=flags, **options)


def _start(folder: Path, args: Any) -> Link:
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / "starting.lock"
    deadline = time.monotonic() + 25
    mine = False
    child = None
    try:
        while time.monotonic() < deadline:
            link = Link.read(folder)
            if link and link.health():
                return link
            if not mine:
                try:
                    os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                    mine = True
                    child = _spawn(folder, args)
                except (FileExistsError, PermissionError):
                    try:
                        if time.time() - lock.stat().st_mtime > 30:   # its owner was killed while starting
                            lock.unlink(missing_ok=True)
                    except OSError:
                        pass
            elif child is not None and child.poll() is not None:
                raise LinkError(f"The server ended while starting (exit code {child.returncode}); see {folder / 'server.log'}")
            time.sleep(0.05)
        raise LinkError("The server did not start in time")
    except OSError as exc:
        raise LinkError(f"The server could not be started: {exc}") from exc
    finally:
        if mine:
            lock.unlink(missing_ok=True)


def connect(args: Any, *, start: bool = True) -> Link:
    """A running server with this code, starting one if needed. Raises LinkError."""
    from core.agent_server import fingerprint, update_starting
    folder = folder_of(args)
    if update_starting(ROOT):
        raise LinkError("NAIA is being updated")
    link = Link.read(folder)
    health = link.health() if link else None
    if link and health and health["fingerprint"] == fingerprint(ROOT):
        return link
    if start and agent_runtime.limited():   # neither start one nor stop one that this process could not replace
        raise LinkError(agent_runtime.LIMITED)
    if link and health:
        if health["busy"]:
            raise LinkError("A server with older code is still working")
        try:
            link.ask("POST", "stop", {})
        except (OSError, ValueError, http.client.HTTPException):
            pass
        for _ in range(100):
            if not link.health():
                break
            time.sleep(0.05)
        try:   # its record would be found again before the new one is written
            if (Link.read(folder) or link).state["key"] == link.state["key"]:
                (folder / "server.json").unlink(missing_ok=True)
        except OSError:
            pass
    if not start:
        raise LinkError("No server is running")
    return _start(folder, args)


def _limited() -> tuple[dict[str, Any], int]:
    return {"ok": False, "schema_version": 1, "error": agent_runtime.limited_error()}, 2


def _request(args: Any, argv: list[str], stdin: str | None) -> dict[str, Any]:
    from core.agent_session import name_of
    return {"id": uuid.uuid4().hex[:16], "argv": argv, "cwd": os.getcwd(), "stdin": stdin, "command": args.command,
            "session": name_of(args),
            "env": {key: value for key, value in os.environ.items() if key.startswith("NAIA_") or key in _ENV}}


def _lost(job: str, why: str) -> tuple[dict[str, Any], int]:
    return {"ok": False, "schema_version": 1, "error": {
        "code": "server_lost", "message": f"The connection to the CLI server was lost ({why}). The command may have finished; do not repeat it.",
        "details": {"job": job, "next": [["jobs", job], ["session"]]}}}, 1


def run(args: Any, argv: list[str], stdin: str | None, started: Callable[[str], None] | None = None) -> tuple[dict[str, Any], int]:
    """Hand the command over and wait. LinkError only when it certainly did not reach the server."""
    link = connect(args)
    request = _request(args, argv, stdin)
    try:
        status, body = link.ask("POST", "run", request, timeout=15)
    except ConnectionRefusedError as exc:
        raise LinkError("The server had just ended") from exc
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return _lost(request["id"], type(exc).__name__)
    if status != 202:
        raise LinkError(f"The server refused the command ({body.get('error')})")
    if started:
        started(request["id"])
    if args.no_wait:
        return {"ok": True, "schema_version": 1, "result": {"job": request["id"], "state": body["state"],
                "next": f"jobs {request['id']}"}}, 0
    failures = 0
    while True:
        try:
            status, body = link.ask("GET", f"jobs/{request['id']}/wait", timeout=40)
            failures = 0
        except (OSError, ValueError, http.client.HTTPException) as exc:
            failures += 1
            if failures > 3:
                return _lost(request["id"], type(exc).__name__)
            time.sleep(0.3)
            continue
        if status != 200:
            return _lost(request["id"], "unknown job")
        if body["state"] == "done":
            return body["payload"], body["code"]


def open_browser(url: str) -> bool:
    if os.environ.get("NAIA_CLI_NO_BROWSER") == "1":
        return False
    if os.name != "nt" and sys.platform != "darwin" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False   # a text browser would take over the terminal
    import webbrowser
    try:
        return bool(webbrowser.open(url))
    except (OSError, webbrowser.Error):
        return False


def setup(args: Any, argv: list[str], stdin: str | None, patience: float = 90) -> tuple[dict[str, Any], int]:
    """`setup` plus its page. It opens before the answer is worked out, so the user can look at it at once.

    A session that worked within a day goes on without it, unless its settings cannot be used now (a server that is off).
    """
    from core import agent_connections, agent_profile
    from core.agent_session import Session, name_of
    if agent_runtime.limited():
        connect(args)   # without a server that is there already, nothing below may write

    def still_open() -> list[str]:
        source, _ = agent_profile.resolve(args)
        return agent_connections.undecided(args, source, Session(source, name_of(args)))

    def choice() -> list[Any]:
        source, _ = agent_profile.resolve(args)
        data = Session(source, name_of(args)).data
        return [str(source.user_root), *(data.get(key) for key in ("engine", "presets", "models"))]
    session, source = name_of(args), agent_profile.resolve(args)[0]
    taken = agent_connections.take_over(args, source, Session(source, session))
    undecided, before = still_open(), choice()
    lately = agent_connections.used_lately(Session(source, session))
    link = connect(args)
    # Only a folder the caller named is final; otherwise the page offers the others too.
    request = {"session": session, "user_data": str(agent_profile.resolve(args)[0].user_root) if args.user_data else None,
               "env": {key: value for key, value in os.environ.items() if key.startswith("NAIA_") or key in _ENV}}
    body = {"page": None, "open_now": False}
    try:
        # A waiting call keeps the question that is already open: its answer may be there.
        if args.wait and not args.page:
            status, body = link.ask("POST", "setup/wait", {"session": session, "seconds": 0})
        asked = args.wait and not args.page and status == 200
        if not asked:
            status, body = link.ask("POST", "setup", request)
            if status != 200:
                raise LinkError(f"The server refused the setup page ({body.get('error')})")
        opened = False
        # A choice from an earlier conversation counts, but the user gets to see it once.
        wanted = undecided or (body.get("first") and not lately and not args.wait)
        if not asked and not args.no_open and (args.page or (wanted and not body["open_now"])):
            opened = open_browser(body["page"])
        # Chosen but not usable (a server that is off): the user may be picking something else on the open page.
        changing = not undecided and (args.page or body["open_now"])

        def pending() -> bool:
            return choice() == before if changing else bool(still_open())
        if args.wait and (undecided or changing):
            end = time.monotonic() + patience
            while time.monotonic() < end and pending():
                status, reply = link.ask("POST", "setup/wait", {"session": session, "seconds": min(3, end - time.monotonic())}, timeout=30)
                if status != 200 or reply["answered"]:
                    break
            else:
                if pending():
                    return {"ok": True, "schema_version": 1, "result": {
                        "waiting": True, "undecided": undecided, "page": body["page"], "next": ["setup", "--wait"],
                        "note": "The user has not answered yet. Run `next` again, or ask in chat and run `then` for the answer."}}, 0
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise LinkError(type(exc).__name__) from exc
    payload, code = run(args, argv, stdin)   # after a choice this may be the server of another NAIA folder
    fine = payload["ok"] and not payload["result"].get("needs")
    if not fine and not args.wait and not args.no_open and not opened and not body["open_now"]:
        opened = open_browser(body["page"])
    if taken and fine and "resumed" in payload["result"]:
        payload["result"]["resumed"] = taken
    if not args.wait and isinstance(payload.get("result") or payload.get("error"), dict):
        page = {"address": body["page"], "opened": opened or body["open_now"], "show": ["setup", "--page"]}
        if fine and lately and not page["opened"]:
            note = ("Not opened, on purpose: the settings of the last use go on. Tell the user `summary` in one short line and go on with what they "
                    "asked. Only if they want to see or change the settings:")
        elif fine:
            note = ("Settled by an earlier choice (`engine_from`, `presets`). Tell the user what will be used and that they can change it "
                    "on this page.")
        else:
            page["next"] = ["setup", "--wait"]
            note = ("The user can answer on this page or in chat. Tell them the page is there, ask the questions, and run `next`: it "
                    "returns as soon as they press the button.")
        page["note"] = note + (" `show` opens it in their browser. If they ask to open \"the web\" or \"the page\", run `show`. Start NAIA "
                               "itself only if they explicitly ask for the NAIA program or the NAIA web app.")
        (payload["result"] if payload["ok"] else payload["error"].setdefault("details", {}))["page"] = page
    return payload, code


def picked(args: Any, patience: float = 90) -> tuple[dict[str, Any], int]:
    """`characters --picked`: read from the session file, so it needs no server."""
    from core import agent_profile, agent_remote
    from core.agent_session import Session, name_of
    source, _ = agent_profile.resolve(args)
    end = time.monotonic() + patience
    while True:
        data = Session(source, name_of(args)).data
        found = data.get("picked")
        if not found and (given := agent_remote.kept(source).get("characters")) and given["at"] >= float(data.get("picking") or 0):
            found = {"characters": given["value"], "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(given["at"]))}   # chosen in the remote
        if found:
            return {"ok": True, "schema_version": 1, "result": {"picked": found["characters"], "time": found["time"],
                    "note": "The characters the user chose. prompt = the tags that draw the character; put it into the prompt of generate."}}, 0
        if time.monotonic() > end:
            return {"ok": True, "schema_version": 1, "result": {
                "waiting": True, "next": ["characters", "--picked"],
                "note": "The user has not handed over a choice. Ask them to choose on the page and press its blue button; no page yet: characters \"...\" --page"}}, 0
        time.sleep(0.3)


def show_page(args: Any, payload: dict[str, Any]) -> None:
    """`characters --page` and `image`: open the page, unless it is open and shows the new question by itself."""
    page = (payload.get("result") or {}).get("page") if payload.get("ok") else None
    if isinstance(page, dict) and page.get("address"):
        page["opened"] = page.pop("open_now") or (not args.no_open and open_browser(page["address"]))
        if not page["opened"]:
            page["note"] = "Not opened by itself: give the user this address first (it works on this PC only). " + page["note"]


def local(args: Any) -> tuple[dict[str, Any], int]:
    """jobs, server and page: questions about the server itself."""
    from core.agent_session import name_of

    def answer(result: dict[str, Any]) -> tuple[dict[str, Any], int]:
        return {"ok": True, "schema_version": 1, "result": result}, 0

    def problem(code: str, message: str) -> tuple[dict[str, Any], int]:
        return {"ok": False, "schema_version": 1, "error": {"code": code, "message": message}}, 2
    try:
        if args.command == "page":
            url = connect(args).ask("POST", "page", {"session": name_of(args)})[1]["page"]
            if args.open:
                open_browser(url)
            return answer({"page": url, "session": name_of(args),
                           "note": "Give this address to the user. It opens only on this PC and only while the server runs."})
        link = Link.read(folder_of(args))
        health = link.health() if link else None
        if args.command == "server":
            if health is None:
                return answer({"running": False, "note": "Starts by itself with the next command that uses it."})
            if args.action == "stop":
                body = link.ask("POST", "stop", {})[1]
                return answer({**body, "note": "Not stopped: it is working, an image may be in the making. Tell the user, and stop it when that has ended "
                                               "(see jobs). Never end its process by force." if body["busy"] else
                               "Stopped. Tell the user that it starts again by itself the next time you use NAIA. The NAIA app is something else and "
                               "was not touched."})
            return answer({"running": True, "pid": health["pid"], "busy": health["busy"], "idle_seconds": health["idle_seconds"],
                           "ends": "after 30 idle minutes"})
        if health is None:
            return problem("server_not_running", "No CLI server is running, so there are no jobs. Images already made are listed by `session`")
        if not args.job:
            return answer(link.ask("GET", "jobs")[1])
        status, body = link.ask(*(("POST", f"jobs/{args.job}/cancel", {}) if args.cancel else ("GET", f"jobs/{args.job}")))
        return answer(body) if status == 200 else problem("job_not_found", "The server does not know this job; `session` lists the images made")
    except LinkError as exc:
        return _limited() if exc.reason == agent_runtime.LIMITED else problem("server_unavailable", exc.reason)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return problem("server_unavailable", type(exc).__name__)


def remote(args: Any) -> tuple[dict[str, Any], int]:
    """`remote`: the small window. It is a process of its own and asks the server like any other caller."""
    from core import agent_profile, agent_remote
    from core.agent_session import name_of
    if agent_runtime.limited():   # the window would outlive the agent with the same restrictions
        return _limited()
    try:
        return {"ok": True, "schema_version": 1, "result": agent_remote.open_window(agent_profile.resolve(args)[0], name_of(args))}, 0
    except ValueError as exc:
        if not hasattr(exc, "code"):
            raise
        return {"ok": False, "schema_version": 1, "error": {"code": exc.code, "message": str(exc)}}, 2


def release_files(args: Any) -> tuple[dict[str, Any], int] | None:
    link = Link.read(folder_of(args))
    try:
        if link is None or link.health() is None or not link.ask("POST", "stop", {})[1]["busy"]:
            for _ in range(100):
                if link is None or link.health() is None:
                    break
                time.sleep(0.05)
            return None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return {"ok": False, "schema_version": 1, "error": {
        "code": "server_busy", "message": "A command is still running; install the data after it ends (see `jobs`)"}}, 2


def understand(argv: list[str]) -> tuple[Any, str | None, Exception | None]:
    """(parsed command, or None with its problem; the text a JSON request came with)."""
    from core import agent_cli
    stdin = args = problem = None
    try:
        args = agent_cli.parser().parse_args(argv)
        if args.command == "run" and args.request == "-":
            stdin = sys.stdin.read()
            sys.stdin = io.StringIO(stdin)
        args = agent_cli.parse_args(argv)
        agent_cli.validate(args)
    except SystemExit:
        raise   # --help
    except Exception as exc:
        args, problem = None, exc
    if stdin is not None:
        sys.stdin = io.StringIO(stdin)   # read again if the command runs here
    return args, stdin, problem


def outcome_of(args: Any, argv: list[str], stdin: str | None, *, started: Callable[[str], None] | None = None,
               patience: float = 90) -> tuple[tuple[dict[str, Any], int] | None, str | None]:
    """The answer, or None when the command has to run in a process of its own, and why the server was not used."""
    if args.command in LOCAL:
        return local(args), None
    if args.command == "characters" and args.picked:
        return picked(args, patience), None
    if args.command == "remote" and args.action in {"open", "window"}:
        return remote(args), None
    if args.command in SERVED:
        if args.no_server or os.environ.get("NAIA_CLI_NO_SERVER") == "1":
            return None, "turned off for this call"
        if args.credential_env or args.credentials_file:
            return None, "a credential given on the command line stays in this process"
        try:
            if args.command == "setup":
                return setup(args, argv, stdin, patience), None
            outcome = run(args, argv, stdin, started)
            if args.command == "characters" and args.page or args.command == "image":
                show_page(args, outcome[0])
            return outcome, None
        except LinkError as exc:
            return None, exc.reason
        except ValueError as exc:   # a bad --session or a profile folder that is gone, noticed before anything was sent
            if not hasattr(exc, "code"):
                raise
            return None, None
        except PermissionError:   # before anything was sent: run() answers for everything after that
            if not agent_runtime.limited():
                raise
            return _limited(), None
        except KeyboardInterrupt:
            return _lost("", "interrupted"), None
    if args.command == "assets" and args.action == "install":
        return release_files(args), None   # the server may hold the file that is about to be replaced
    return None, None


def main(argv: list[str] | None = None) -> int:
    from core import agent_cli
    argv = [str(item) for item in (sys.argv[1:] if argv is None else argv)]
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args, stdin, _ = understand(argv)   # respond() turns a mistake into the usual JSON error
    if args is not None and args.command == "serve":
        from core.agent_server import serve
        return serve(args)
    if args is not None and args.command == "remote" and args.action == "window":
        from core.agent_remote_window import main as show_window
        return show_window(args)
    if args is not None and args.command == "mcp" and not args.config:
        from core.agent_mcp import serve as serve_tools
        return serve_tools(args)
    outcome, why = outcome_of(args, argv, stdin) if args is not None else (None, None)
    if outcome is None:
        payload, code = agent_cli.respond(argv)
        if why:
            payload["server"] = {"used": False, "reason": why}
    else:
        payload, code = outcome
    print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    return code
