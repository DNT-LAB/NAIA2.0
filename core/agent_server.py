"""Resident server for the Agent CLI: a warm process that runs one command at a time and shows the images it made.

Every command still gets its own private session (core.agent_cli.isolated_session), so nothing one command changes reaches
the next. Only read-only, slow-to-open things stay loaded: the event map and the tag dictionary. It listens on this PC
only. Two separate keys: the control key (state file, for the CLI) and one per session for the image page.
It ends after 30 idle minutes, never while a command runs, and at once when an app update is about to replace its files.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
import gc
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import queue
import random
import re
import secrets as tokens
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

FOLDER = "agent_server"
IDLE_EXIT = 30 * 60
IDLE_MAP = 5 * 60        # the event map is a mapped file; the app may want to replace it
IDLE_TAGS = 10 * 60      # the tag dictionary takes about 0.9 GB of memory
KEEP_JOBS = 50
MAX_BODY = 8 * 1024 * 1024
_JOB_ID = re.compile(r"[0-9a-f]{8,32}")


def fingerprint(root: Path) -> str:
    """Program folder, interpreter and code. A server running other code must not answer."""
    digest = hashlib.sha256(f"{os.path.normcase(str(root))}|{os.path.normcase(sys.executable)}".encode())

    def include(path: str) -> None:
        # Replacements can preserve both timestamp and byte count. Hash the actual
        # Python payload. Do not include caches, mutable assets or user settings.
        digest.update(os.fsencode(path) + b"\0")
        with open(path, "rb", buffering=0) as source:
            digest.update(hashlib.sha256(source.read()).digest())

    # Keep in sync with backend_runtime. The distribution does not need a copy of
    # the development release manifest to run the CLI.
    for name in ("NAIA_cli.py", "NAIA_web_headless.py", "app/__init__.py", "app/web/__init__.py", "app/web/assets.py"):
        if (root / name).is_file():
            include(os.path.join(root, name))
    for top in ("core", "app/backend", "interfaces", "utils", "lora_training"):
        for folder, names, files in os.walk(root / top):
            names[:] = sorted(name for name in names if name != "__pycache__")
            for name in sorted(files):
                if name.endswith(".py"):
                    include(os.path.join(folder, name))
    return digest.hexdigest()


def update_starting(root: Path, *, within: float = 180) -> bool:
    """True while the portable app is about to replace this program folder.

    The app writes <user data>/.updates/apply.json just before it stops its own processes and swaps the files; a python.exe
    running from that folder would make the swap give up.
    """
    if root.name.lower() != "naia-backend" or root.parent.name.lower() != "resources":
        return False
    # Match the desktop's runtimeDataRoot() for this installation only. A different
    # installation can have a fresh apply.json in the roaming profile at the same time.
    portable = root.parent.parent / "user-data"
    if override := os.environ.get("NAIA_USER_DATA_DIR"):
        folder = Path(override).absolute()
    elif portable.exists() or os.environ.get("NAIA_PORTABLE"):
        folder = portable
    else:
        base = os.environ.get("APPDATA") or os.environ.get("XDG_DATA_HOME")
        folder = (Path(base) if base else Path.home() / ".local" / "share") / "NAIA"
    try:
        return -5 < time.time() - (folder / ".updates" / "apply.json").stat().st_mtime < within
    except OSError:
        return False


class Resident:
    """Slow-to-open, read-only resources, lent to one command's session at a time."""

    def __init__(self) -> None:
        self.settle = False
        self._map: Any = None
        self._map_file: tuple[Any, ...] | None = None
        self._map_used = 0.0
        self._tags: dict[str, Any] | None = None
        self._tags_used = 0.0

    @staticmethod
    def _sign(service: Any) -> tuple[Any, ...] | None:
        path = getattr(service, "_path", None)
        try:
            stat = Path(path).stat()
            return str(path), stat.st_size, stat.st_mtime_ns, stat.st_ino
        except (OSError, TypeError):
            return None

    def lend(self, context: Any) -> None:
        if self._map is not None:
            if self._sign(self._map) != self._map_file:
                self.drop_map()
            else:
                self._map.permanent_source = None   # bound again to this command's own exclusion line
                context.event_map_service = self._map
        if self._tags is not None:
            from app.backend.server.autocomplete_commands import _tag_data_roots
            from core.tag_index_disk_cache import fingerprint as tag_key
            if tag_key(context.repo_root, _tag_data_roots(context)) != self._tags["_tag_cache_fingerprint"]:
                self._tags = None
                return
            for name, value in self._tags.items():
                setattr(context, name, value)
            context.autocomplete_state.kr_tags_loaded = True

    def take_back(self, context: Any) -> None:
        service = getattr(context, "event_map_service", None)
        if service is not None:
            service.permanent_source = None
            context.event_map_service = None
            sign = self._sign(service)
            if sign is None:
                service.close()
                self._map = None if service is self._map else self._map
            else:
                self._map, self._map_file, self._map_used = service, sign, time.monotonic()
        # Lent as one bundle: the name index checks that it was built from the same records.
        bundle = {name: getattr(context, name, None)
                  for name in ("_tag_cache_fingerprint", "kr_tags_raw", "tag_search_index", "named_entity_index")}
        if all(value is not None for value in bundle.values()):
            loaded = self._tags is None or self._tags["kr_tags_raw"] is not bundle["kr_tags_raw"]
            self._tags, self._tags_used = bundle, time.monotonic()
            if loaded:
                self.settle = True

    def rest(self) -> None:
        """After the answer went out: take the freshly loaded dictionary out of the garbage collector's rounds."""
        if self.settle:
            self.settle = False
            gc.collect()
            gc.freeze()

    def drop_map(self) -> None:
        service, self._map, self._map_file = self._map, None, None
        if service is not None:
            service.close()

    def drop_idle(self) -> None:
        if self._map is not None and time.monotonic() - self._map_used > IDLE_MAP:
            self.drop_map()
        if self._tags is not None and time.monotonic() - self._tags_used > IDLE_TAGS:
            self._tags = None


@contextmanager
def as_caller(request: dict[str, Any]):
    """The caller's folder, NAIA settings and stdin; a fresh random state so that one --random-seed does not reach the next command."""
    import numpy as np
    keys = {key for key in os.environ if key.startswith("NAIA_")} | set(request["env"])
    before, folder, stdin = {key: os.environ.get(key) for key in keys}, os.getcwd(), sys.stdin
    try:
        for key in keys:
            value = request["env"].get(key)
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, str(value))
        os.chdir(request["cwd"])
        sys.stdin = io.StringIO(request.get("stdin") or "")
        random.seed()
        np.random.seed(None)
        yield
    finally:
        sys.stdin = stdin
        os.chdir(folder)
        for key, value in before.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)


class Job:
    def __init__(self, request: dict[str, Any]):
        self.id, self.request = request["id"], request
        self.command, self.session = str(request.get("command") or ""), str(request.get("session") or "default")
        self.state, self.payload, self.code = "queued", None, None
        self.created, self.finished = time.time(), None
        self.progress: tuple[int, int] | None = None
        self.stop, self.done = threading.Event(), threading.Event()

    def view(self, *, result: bool = False) -> dict[str, Any]:
        row = {"id": self.id, "command": self.command, "session": self.session, "state": self.state,
               "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.created)),
               "seconds": round((self.finished or time.time()) - self.created, 1)}
        if self.progress:
            row["progress"] = {"done": self.progress[0], "of": self.progress[1]}
        if self.stop.is_set():
            row["cancel_requested"] = True
        if result:
            row.update(payload=self.payload, code=self.code)
        return row


class Server:
    def __init__(self, folder: Path, root: Path, source: Any):
        self.folder, self.root, self.source = folder, root, source
        self.key, self.fingerprint = tokens.token_urlsafe(32), fingerprint(root)
        self.jobs: OrderedDict[str, Job] = OrderedDict()
        self.queue: queue.Queue[Job | None] = queue.Queue()
        self.guard = threading.Lock()
        self.setups: dict[str, Any] = {}   # session -> core.agent_setup_page.Setup
        self.grids: dict[str, Any] = {}    # session -> core.agent_character_page.Grid
        self.albums: dict[str, Any] = {}   # session -> core.agent_album_page.Board
        self.samples: dict[str, Any] = {}  # session -> core.agent_sample_page.Samples
        self.packs: dict[str, Any] = {}    # NAIA folder -> core.agent_character_page.Pack, a download for the page
        self.resident = Resident()
        self.used = time.monotonic()
        self.stopping = threading.Event()
        self.http = _Listener(("127.0.0.1", 0), _Handler)
        self.http.owner = self
        self.port = self.http.server_address[1]

    # -- life ------------------------------------------------------------------
    def run(self) -> None:
        state = self.folder / "server.json"
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
        threading.Thread(target=self._watch, daemon=True).start()
        temporary = state.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"pid": os.getpid(), "port": self.port, "key": self.key,
                                         "fingerprint": self.fingerprint}), encoding="utf-8")
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        os.replace(temporary, state)
        try:
            self._work()
        finally:
            try:   # only our own record: a newer server may have written its own
                if json.loads(state.read_text(encoding="utf-8")).get("key") == self.key:
                    state.unlink()
            except (OSError, ValueError):
                pass
            self.resident.drop_map()
            time.sleep(0.5)   # let waiting callers read their last answers
            self.http.shutdown()

    def busy(self) -> bool:
        from core.agent_character_page import downloading
        with self.guard:
            working = any(job.state != "done" for job in self.jobs.values())
        return working or downloading(self)

    def stop(self) -> None:
        with self.guard:   # everything accepted before this is in the queue ahead of the end mark
            self.stopping.set()
            self.queue.put(None)

    def _watch(self) -> None:
        while not self.stopping.wait(1):
            if update_starting(self.root) or (not self.busy() and time.monotonic() - self.used > IDLE_EXIT):
                self.stop()

    def _work(self) -> None:
        from core import agent_cli
        agent_cli.RESIDENT = self.resident
        while True:
            try:
                job = self.queue.get(timeout=30)
            except queue.Empty:
                self.resident.drop_idle()
                continue
            if job is None:
                return
            if job.stop.is_set() or self.stopping.is_set():
                self._finish(job, self._pressed(job, _error("cancelled", "The command was cancelled before it started; nothing was done")), 2)
                continue
            job.state = "running"
            agent_cli.JOB = job
            try:
                with as_caller(job.request):
                    payload, code = agent_cli.respond(job.request["argv"])
            except BaseException as exc:   # the caller's folder is gone, for example
                payload, code = _error("execution_failed", f"{type(exc).__name__}: {exc}"), 1
            finally:
                agent_cli.JOB = None
            payload = self._pressed(job, payload)
            if job.command == "image" and "board" not in job.request and payload.get("ok"):
                payload, code = self._show_album(job, payload)
            if job.command == "generate" and payload.get("ok") and payload["result"].get("executed"):
                payload["result"]["page"] = self.page_url(job.session)
            if job.command == "characters" and payload.get("ok"):
                payload, code = self._show_characters(job, payload, code)
            self._finish(job, payload, code)
            self.resident.rest()

    def _pressed(self, job: Job, payload: dict[str, Any]) -> dict[str, Any]:
        """A generation that the user started on the page of their past pictures: the page gets it, the job only the number."""
        if "board" not in job.request:
            return payload
        from core import agent_album_page
        return agent_album_page.made(job, payload)

    def _show_album(self, job: Job, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
        from core import agent_album_page
        try:
            return agent_album_page.show(self, job, payload)
        except Exception as exc:   # without its message, which may name a file
            return _error("execution_failed", f"The page of pictures could not be made ({type(exc).__name__})"), 1

    def _show_characters(self, job: Job, payload: dict[str, Any], code: int) -> tuple[dict[str, Any], int]:
        from core import agent_character_page
        plan = payload["result"].pop("grid", None)
        if plan is None:
            if isinstance(payload["result"].get("pictures"), dict):   # missing: this server gets them, not the agent
                payload["result"]["pictures"] = agent_character_page.fetch(self, payload["profile"]["user_data"])
            return payload, code
        try:
            payload["result"] = {"page": agent_character_page.show(self, job.session, plan), **payload["result"]}
        except (OSError, ValueError) as exc:   # the list itself is answered
            payload["result"]["page"] = {"address": None, "note": f"The page could not be made ({type(exc).__name__}); tell the user the list instead"}
        return payload, code

    def _finish(self, job: Job, payload: dict[str, Any], code: int) -> None:
        job.payload, job.code, job.finished, job.state = payload, code, time.time(), "done"
        job.request = {"id": job.id}
        self.used = time.monotonic()
        job.done.set()
        with self.guard:
            finished = [key for key, item in self.jobs.items() if item.state == "done"]
            for key in finished[:-KEEP_JOBS]:
                del self.jobs[key]

    def submit(self, request: dict[str, Any]) -> Job | None:
        """The job for this request; the same id twice is one job. None if the server is ending."""
        with self.guard:
            if request["id"] in self.jobs:
                return self.jobs[request["id"]]
            if self.stopping.is_set():
                return None
            job = self.jobs[request["id"]] = Job(request)
            self.used = time.monotonic()
            self.queue.put(job)
            return job

    # -- image page --------------------------------------------------------------
    def view_key(self, session: str) -> str:
        return hmac.new(self.key.encode(), b"page:" + session.encode(), hashlib.sha256).hexdigest()

    def page_url(self, session: str) -> str:
        return f"http://127.0.0.1:{self.port}/#{session}:{self.view_key(session)}"

    def setup_key(self, session: str) -> str:
        return hmac.new(self.key.encode(), b"setup:" + session.encode(), hashlib.sha256).hexdigest()

    def setup_url(self, session: str) -> str:
        return f"http://127.0.0.1:{self.port}/setup#{session}:{self.setup_key(session)}"

    def page_key(self, page: str, session: str) -> str:
        return hmac.new(self.key.encode(), f"{page}:{session}".encode(), hashlib.sha256).hexdigest()

    def page_key_url(self, page: str, session: str) -> str:
        return f"http://127.0.0.1:{self.port}/{page}#{session}:{self.page_key(page, session)}"

    def session(self, name: str) -> Any:
        from core.agent_session import Session, name_of
        name_of(SimpleNamespace(session=name))   # a name is part of a file name
        return Session(self.source, name)


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "schema_version": 1, "error": {"code": code, "message": message}}


class _Listener(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False   # on Windows this would let another program share the port
    owner: Server

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass   # a caller that went away


class _Handler(BaseHTTPRequestHandler):
    server: _Listener
    server_version, sys_version = "NAIA", ""
    timeout = 30

    def log_message(self, *args: Any) -> None:
        pass

    def _send(self, status: int, body: bytes | dict[str, Any], kind: str = "application/json; charset=utf-8") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        for name, value in {
            "Content-Type": kind, "Content-Length": str(len(data)), "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Cross-Origin-Resource-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src blob:; connect-src 'self'; "
                                       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        }.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _body(self) -> dict[str, Any]:
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 <= size <= MAX_BODY:
            raise ValueError("body size")
        data = json.loads(self.rfile.read(size) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("body")
        return data

    def _handle(self) -> None:
        owner = self.server.owner
        path = self.path.split("?", 1)[0]
        if self.headers.get("Host") != f"127.0.0.1:{owner.port}":   # another site's name pointing at this PC
            return self._send(403, {"error": "host"})
        if path.startswith("/control/"):
            given = self.headers.get("X-NAIA-Agent") or ""
            # The CLI never sends Origin; a web page always does on these requests.
            if self.headers.get("Origin") or not hmac.compare_digest(given.encode(), owner.key.encode()):
                return self._send(403, {"error": "key"})
            return self._control(owner, path[len("/control/"):])
        from core import agent_album_page, agent_character_page, agent_page, agent_sample_page, agent_setup_page
        files = {**agent_page.FILES, **agent_setup_page.FILES, **agent_character_page.FILES, **agent_album_page.FILES, **agent_sample_page.FILES}
        if self.command == "GET" and path in files:
            kind, body = files[path]
            return self._send(200, body.encode("utf-8"), kind)
        if path.startswith(("/page/", "/setup-page/", "/character-page/", "/album-page/", "/sample-page/")):
            session, _, given = (self.headers.get("X-NAIA-Page") or "").partition(":")
            origin, setup = self.headers.get("Origin"), path.startswith("/setup-page/")
            characters = path.startswith("/character-page/")
            album, samples = path.startswith("/album-page/"), path.startswith("/sample-page/")
            wanted = (owner.setup_key(session) if setup else owner.page_key("characters", session) if characters else
                      owner.page_key("album", session) if album else owner.page_key("samples", session) if samples else owner.view_key(session))
            if origin not in (None, f"http://127.0.0.1:{owner.port}") or not hmac.compare_digest(given.encode(), wanted.encode()):
                return self._send(403, {"error": "key"})
            if setup:
                return self._send(*agent_setup_page.answer(owner, session, self.command, path[len("/setup-page/"):], self._body))
            if characters:
                return self._send(*agent_character_page.answer(owner, session, self.command, path[len("/character-page/"):], self._body))
            if album:
                return self._send(*agent_album_page.answer(owner, session, self.command, path[len("/album-page/"):], self._body))
            if samples:
                return self._send(*agent_sample_page.answer(owner, session, self.command, path[len("/sample-page/"):], self._body))
            status, body, kind = agent_page.answer(owner, session, self.command, path[len("/page/"):])
            return self._send(status, body, kind)
        self._send(404, {"error": "not found"})

    def _control(self, owner: Server, path: str) -> None:
        what = (self.command, *path.split("/"))
        if what == ("GET", "health"):
            return self._send(200, {"pid": os.getpid(), "fingerprint": owner.fingerprint, "busy": owner.busy(),
                                    "stopping": owner.stopping.is_set(), "idle_seconds": round(time.monotonic() - owner.used)})
        if what == ("GET", "jobs"):
            with owner.guard:
                return self._send(200, {"jobs": [job.view() for job in owner.jobs.values()]})
        if what == ("POST", "run"):
            request = self._body()
            if not _JOB_ID.fullmatch(str(request.get("id"))) or not isinstance(request.get("argv"), list):
                return self._send(400, {"error": "request"})
            job = owner.submit(request)
            if job is None:
                return self._send(503, {"error": "stopping"})
            return self._send(202, job.view())
        if what == ("POST", "page"):
            owner.used = time.monotonic()
            return self._send(200, {"page": owner.page_url(str(self._body().get("session") or "default"))})
        if what == ("POST", "samples"):
            from core import agent_sample_page
            return self._send(*agent_sample_page.control(owner, self._body()))
        if what in {("POST", "setup"), ("POST", "setup", "wait")}:
            from core import agent_setup_page
            return self._send(*agent_setup_page.control(owner, what[1:], self._body()))
        if what == ("POST", "stop"):
            busy = owner.busy()
            if not busy:
                owner.stop()
            return self._send(200, {"stopping": not busy, "busy": busy})
        if len(what) >= 3 and what[1] == "jobs":
            with owner.guard:
                job = owner.jobs.get(what[2])
            if job is None:
                return self._send(404, {"error": "job"})
            if what[0] == "POST" and what[3:] == ("cancel",):
                job.stop.set()
                return self._send(200, job.view())
            if what[0] == "GET" and what[3:] == ("wait",):   # one long poll; the client asks again
                job.done.wait(20)
            return self._send(200, job.view(result=True))
        self._send(404, {"error": "not found"})

    def do_GET(self) -> None:
        try:
            self._handle()
        except (ValueError, OSError) as exc:
            try:
                self._send(400, {"error": type(exc).__name__})
            except OSError:
                pass

    do_POST = do_GET


def serve(args: Any) -> int:
    """`NAIA_cli.py serve`, started by core.agent_link."""
    from core import agent_profile
    source, _ = agent_profile.resolve(args)
    root = Path(__file__).resolve().parents[1]
    folder = source.cache_dir / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    Server(folder, root, source).run()
    return 0


def reveal(path: Path) -> None:
    """Show a file in the system's file manager."""
    if os.name == "nt":
        subprocess.Popen(f'explorer.exe /select,"{path}"')   # explorer wants the quotes after the comma
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])
