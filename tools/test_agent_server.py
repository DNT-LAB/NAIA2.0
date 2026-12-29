"""Agent CLI: engine choice, setup messages, sessions, the resident server and its image page. Fake ComfyUI only."""
from __future__ import annotations

import http.client
import io
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from core import agent_cli, agent_connections, agent_link, agent_server  # noqa: E402
from core.secure_token_manager import SecureTokenManager  # noqa: E402
from test_agent_workspace import Workspace as _Workspace  # noqa: E402


class Profile(_Workspace):
    """The fixture of test_agent_workspace (a ComfyUI profile and a fake server) without its tests."""

    def setUp(self):
        super().setUp()
        (self.data / "config").mkdir(exist_ok=True)
        self.tokens = SecureTokenManager(self.data / "config" / "secure_tokens.json")
        self.tokens.save_token("comfyui_url", self.comfy.url)

    def call(self, *args, session=None):
        payload, code = agent_cli.respond(["--user-data", str(self.data), *(["--session", session] if session else []), *map(str, args)])
        return code, payload


for _name in [name for name in dir(_Workspace) if name.startswith("test_")]:
    setattr(Profile, _name, None)
del _Workspace


class EngineAndSetup(Profile):
    def two_engines(self):
        self.tokens.save_token("webui_url", "http://192.0.2.1:7860")

    def test_generate_asks_when_several_engines_are_set_up(self):
        self.two_engines()
        target = self.root / "a.png"
        with patch.object(agent_connections, "_answers", return_value=True) as asked:
            code, body = self.call("generate", "--prompt", "robot", "--output", target, "--dry-run")
        self.assertEqual((code, body["error"]["code"]), (2, "engine_choice_required"))
        self.assertEqual([call.args[0] for call in asked.call_args_list], ["COMFYUI"], "only addresses on this PC are contacted")
        need = body["error"]["details"]["needs"][0]
        self.assertEqual([row["value"] for row in need["options"]], ["COMFYUI", "WEBUI"], "the app's last engine comes first")
        self.assertIn("ComfyUI", need["ask"])
        self.assertEqual(body["error"]["details"]["resume"]["argv"][-6:],
                         ["generate", "--prompt", "robot", "--output", str(target), "--dry-run"])
        self.assertEqual(self.comfy.graphs, [])
        # The answer, exactly as `then` gives it, then the stopped command again.
        self.assertEqual(self.call(*need["options"][0]["then"])[0], 0)
        code, body = self.call("generate", "--prompt", "robot", "--output", target, "--dry-run")
        self.assertEqual((code, body["profile"]["engine_from"]), (0, "session"), body)
        code, body = self.call("generate", "--prompt", "robot", "--output", target, "--dry-run", session="other")
        self.assertEqual(body["error"]["code"], "engine_choice_required", "one conversation's answer is not another's")

    def test_one_engine_needs_no_question_and_json_requests_follow_the_same_rule(self):
        code, body = self.call("generate", "--prompt", "robot", "--output", self.root / "a.png", "--dry-run")
        self.assertEqual((code, body["profile"]["engine"], body["profile"]["engine_from"]), (0, "COMFYUI", "only_configured"), body)
        self.two_engines()
        request = json.dumps({"command": "generate", "prompt": "robot", "output": str(self.root / "a.png"), "dry_run": True})
        with patch("sys.stdin", io.StringIO(request)), patch.object(agent_connections, "_answers", return_value=False):
            code, body = self.call("run", "-")
        self.assertEqual(body["error"]["code"], "engine_choice_required")
        self.assertIn("note", body["error"]["details"]["resume"])

    def test_connections_shows_only_local_addresses_and_no_credentials(self):
        self.two_engines()
        self.tokens.save_token("nai_token", "pst-secret-value-123")
        with patch.object(agent_connections, "_answers", return_value=True) as asked:
            code, body = self.call("connections")
            text = json.dumps(body)
            self.assertEqual(asked.call_count, 1)
            self.assertNotIn("pst-secret-value-123", text)
            self.assertNotIn("192.0.2.1", text)
            self.assertIn(self.comfy.url.split("//")[1], text)
            self.assertEqual(body["result"]["last_used"]["mode"], "COMFYUI")
            self.call("connections", "--check")
            self.assertEqual(asked.call_count, 4)

    def test_setup_lists_everything_at_once_and_writes_no_dictionaries(self):
        fresh = self.root / "fresh"
        fresh.mkdir()
        payload, code = agent_cli.respond(["--user-data", str(fresh), "--mode", "NAI", "setup"])
        self.assertEqual(code, 0, payload)
        result = payload["result"]
        self.assertEqual([need["id"] for need in result["needs"]], ["nai_token", "nai_model"])
        self.assertFalse(result["ready"])
        for need in [*result["needs"], *result["optional"]]:
            self.assertTrue(need["ask"].rstrip().endswith(("?", ".")) or ":" in need["ask"], need)
            self.assertTrue(need.get("then") or all(option["then"] for option in need["options"]))
        agent_cli.respond(["--user-data", str(fresh), "--mode", "NAI", "presets"])
        self.assertEqual([path for path in fresh.rglob("*.json") if "taglist" in path.parts], [])
        with patch.object(agent_connections, "_answers", return_value=True):
            code, body = self.call("setup")
        self.assertEqual((code, body["result"]["ready"], body["result"]["engine"]), (0, True, "COMFYUI"), body)

    def test_result_is_continued_with_its_own_ratings(self):
        import pandas as pd
        file = self.root / "rows.parquet"
        pd.DataFrame([{"id": 1, "general": "scenery, tree", "rating": "e"}, {"id": 2, "general": "scenery, cloud", "rating": "g"},
                      {"id": 3, "general": "tree", "rating": "g"}]).to_parquet(file)
        code, body = self.call("search", "scenery", "--parquet", file)
        self.assertEqual((code, body["result"]["result"], body["result"]["total"]), (0, "r1", 2), body)
        self.assertEqual(self.call("search", "scenery", "--parquet", file)[1]["result"]["result"], "r1", "the same search keeps its name")
        code, body = self.call("random", "--from", "r1")
        self.assertEqual((code, body["result"]["matched_rows"]), (0, 2), "search counted all ratings, so the draw uses them too")
        code, body = self.call("random", "--from", "r1", "--query", "tree")
        self.assertEqual((body["result"]["matched_rows"], str(body["result"]["source_id"])), (1, "1"))
        self.assertEqual(self.call("random", "--from", "r1", "--ratings", "g")[1]["result"]["matched_rows"], 1)
        self.assertEqual(self.call("random", "--from", "r9")[1]["error"]["code"], "result_not_found")
        self.assertEqual(self.call("random", "--from", "r1", "--include", "tree")[1]["error"]["code"], "invalid_arguments")


class Resident(Profile):
    """A server in this process: the same code as `serve`, but the test can look inside."""

    def setUp(self):
        super().setUp()
        from core import agent_profile
        self.source = agent_profile.resolve(SimpleNamespace(user_data=str(self.data)))[0]
        self.folder = self.source.cache_dir / agent_server.FOLDER
        self.folder.mkdir(parents=True)
        self.server = agent_server.Server(self.folder, ROOT, self.source)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        self.addCleanup(self.end)
        for _ in range(200):
            if agent_link.Link.read(self.folder):
                break
            time.sleep(0.02)
        spawn = patch.object(agent_link, "_spawn", side_effect=AssertionError("must use the running server"))
        self.spawn = spawn.start()
        self.addCleanup(spawn.stop)

    def end(self):
        self.server.stop()
        self.thread.join(20)
        self.server.http.server_close()
        agent_cli.RESIDENT = agent_cli.JOB = None

    def cli(self, *args):
        output = io.StringIO()
        with patch.object(agent_link, "print", lambda text: output.write(text), create=True):
            code = agent_link.main(["--user-data", str(self.data), *map(str, args)])
        return code, json.loads(output.getvalue())

    def ask(self, path, method="GET", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        try:
            connection.request(method, path, headers=headers or {})
            answer = connection.getresponse()
            return answer.status, answer.read()
        finally:
            connection.close()

    def test_generation_is_listed_and_shown_on_the_page(self):
        target = self.root / "out.png"
        code, body = self.cli("generate", "--prompt", "robot", "--count", "2", "--output", target)
        self.assertEqual(code, 0, body)
        result = body["result"]
        self.assertEqual([item["image"] for item in result["items"]], ["g1", "g2"])
        key = result["page"].split("#")[1]
        state = json.loads(self.ask("/page/state", headers={"X-NAIA-Page": key})[1])
        self.assertEqual([[row["id"] for row in group["images"]] for group in state["groups"]], [["g1", "g2"]])
        self.assertNotIn(str(target.parent), json.dumps(state["groups"]))
        status, data = self.ask("/page/image/g1", headers={"X-NAIA-Page": key})
        self.assertEqual((status, data), (200, (self.root / "out-001.png").read_bytes()))
        self.assertEqual(self.ask("/page/thumb/g1", headers={"X-NAIA-Page": key})[0], 200)
        with patch.object(agent_server, "reveal") as reveal:
            self.assertEqual(self.ask("/page/open/g2", "POST", {"X-NAIA-Page": key})[0], 200)
            self.assertEqual(reveal.call_args.args[0], self.root / "out-002.png")
        (self.root / "out-001.png").write_bytes(b"another file")
        self.assertEqual(self.ask("/page/image/g1", headers={"X-NAIA-Page": key})[0], 404, "a replaced file is not served")
        self.assertEqual(self.ask("/page/image/..%2f..%2fconfig", headers={"X-NAIA-Page": key})[0], 404)

    def test_page_and_control_keys_are_separate(self):
        key = self.server.page_url("default").split("#")[1]
        good = {"X-NAIA-Page": key}
        self.assertEqual(self.ask("/page/state", headers=good)[0], 200)
        for headers in ({}, {"X-NAIA-Page": "default:" + "0" * 64}, {"X-NAIA-Page": "other:" + key.split(":")[1]},
                        {**good, "Origin": "http://evil.example"}, {**good, "Host": "evil.example"}):
            self.assertEqual(self.ask("/page/state", headers=headers)[0], 403, headers)
        control = {"X-NAIA-Agent": self.server.key}
        self.assertEqual(self.ask("/control/health", headers=control)[0], 200)
        for headers in ({}, good, {"X-NAIA-Agent": key}, {**control, "Origin": f"http://127.0.0.1:{self.server.port}"},
                        {**control, "Host": "localhost"}):
            self.assertEqual(self.ask("/control/health", headers=headers)[0], 403, headers)
        for path in ("/", "/page.js", "/page.css"):
            status, body = self.ask(path)
            self.assertEqual(status, 200)
            self.assertNotIn(self.server.key.encode(), body)

    def test_same_job_sent_twice_generates_once_and_a_lost_caller_keeps_the_answer(self):
        target = self.root / "once.png"
        args = agent_cli.parse_args(["--user-data", str(self.data), "generate", "--prompt", "robot", "--output", str(target)])
        request = agent_link._request(args, ["--user-data", str(self.data), "generate", "--prompt", "robot", "--output", str(target)], None)
        link = agent_link.Link.read(self.folder)
        for _ in range(2):   # the caller is gone after this: nobody waits
            self.assertEqual(link.ask("POST", "run", request)[0], 202)
        for _ in range(300):
            if not self.server.busy():
                break
            time.sleep(0.05)
        self.assertEqual(len(self.comfy.graphs), 1)
        code, body = self.cli("jobs", request["id"])
        self.assertEqual((code, body["result"]["state"], body["result"]["payload"]["result"]["output"]), (0, "done", str(target)))

    def test_connection_lost_after_sending_is_never_run_again(self):
        original = agent_link.Link.ask

        def ask(link, method, path, *args, **kwargs):
            answer = original(link, method, path, *args, **kwargs)
            if path == "run":
                raise ConnectionResetError("gone")
            return answer
        with patch.object(agent_link.Link, "ask", ask), patch.object(agent_cli, "respond", wraps=agent_cli.respond) as runs:
            code, body = self.cli("generate", "--prompt", "robot", "--output", self.root / "lost.png")
            self.assertEqual((code, body["error"]["code"]), (1, "server_lost"))
            for _ in range(300):
                if not self.server.busy():
                    break
                time.sleep(0.05)
            self.assertEqual(runs.call_count, 1, "only the server ran it")
        self.assertEqual(len(self.comfy.graphs), 1)
        self.assertEqual(self.cli("jobs", body["error"]["details"]["job"])[1]["result"]["code"], 0)

    def test_no_wait_and_cancel_between_images(self):
        started, release = threading.Event(), threading.Event()
        original = agent_cli.save_image

        def slow(*args):
            started.set()
            release.wait(20)
            return original(*args)
        with patch.object(agent_cli, "save_image", slow):
            code, body = self.cli("--no-wait", "generate", "--prompt", "robot", "--count", "3", "--output", self.root / "many.png")
            job = body["result"]["job"]
            self.assertTrue(started.wait(20))
            key = self.server.page_url("default").split("#")[1]
            state = json.loads(self.ask("/page/state", headers={"X-NAIA-Page": key})[1])
            self.assertEqual((state["jobs"][0]["state"], state["jobs"][0]["progress"]), ("running", {"done": 0, "of": 3}))
            refused = self.cli("server", "stop")[1]["result"]
            self.assertEqual((refused["stopping"], refused["busy"]), (False, True))
            self.assertIn("Never end its process by force", refused["note"])
            self.assertTrue(self.cli("jobs", job, "--cancel")[1]["result"]["cancel_requested"])
            release.set()
            self.server.jobs[job].done.wait(20)
        error = self.cli("jobs", job)[1]["result"]["payload"]["error"]
        self.assertEqual((error["code"], error["details"]["error_code"], len(error["details"]["items"])), ("batch_incomplete", "cancelled", 1))
        self.assertEqual(len(self.comfy.graphs), 1)

    def test_commands_do_not_leak_into_each_other(self):
        from core import prompt_engineering_settings as presets
        presets._preset_data_cache.clear()   # other tests of this file ran without a server
        before, folder = dict(os.environ), os.getcwd()
        file = self.root / "rows.parquet"
        import pandas as pd
        pd.DataFrame([{"id": number, "general": f"tag{number}", "rating": "g"} for number in range(500)]).to_parquet(file)
        draws = []
        for seed in (["--random-seed", "5"], [], ["--random-seed", "5"], []):
            code, body = self.cli("random", "--parquet", file, "--count", "3", *seed)
            self.assertEqual(code, 0, body)
            draws.append([item["source_id"] for item in body["result"]["items"]])
        self.assertEqual(draws[0], draws[2])
        self.assertNotEqual(draws[1], draws[3], "a seeded command must not fix the next draw")
        self.assertEqual((dict(os.environ), os.getcwd()), (before, folder))
        self.assertEqual([path for path in presets._preset_data_cache if not path.is_relative_to(self.root)], [])

    def test_older_code_is_replaced_and_credentials_stay_in_the_caller(self):
        code, body = self.cli("--credential-env", "FAKE_COMFY", "--mode", "COMFYUI", "auth")
        self.assertEqual((code, body["server"]["used"]), (0, False))
        self.assertEqual(self.cli("--no-server", "auth")[1]["server"]["used"], False)
        self.assertNotIn("server", self.cli("auth")[1])
        with patch.object(agent_server, "fingerprint", return_value="newer"):
            with self.assertRaises(AssertionError):   # it would start a new server, which this test forbids
                self.cli("auth")
        self.assertEqual(self.spawn.call_count, 1)
        self.assertTrue(self.server.stopping.is_set())

    def test_ends_for_an_update_and_when_idle_but_not_while_busy(self):
        root = self.root / "portable" / "resources" / "naia-backend"
        root.mkdir(parents=True)
        marker = self.root / "portable" / "user-data" / ".updates" / "apply.json"
        self.assertFalse(agent_server.update_starting(root))
        marker.parent.mkdir(parents=True)
        marker.write_text("{}", encoding="utf-8")
        self.assertTrue(agent_server.update_starting(root))
        os.utime(marker, (time.time() - 3600,) * 2)
        self.assertFalse(agent_server.update_starting(root), "the marker of a finished update")
        self.assertFalse(agent_server.update_starting(ROOT))
        self.server.jobs["busy"] = job = agent_server.Job({"id": "busy"})
        with patch.object(agent_server, "IDLE_EXIT", -1):
            time.sleep(1.5)
            self.assertFalse(self.server.stopping.is_set())
            job.state = "done"
            self.assertTrue(self.server.stopping.wait(5))
        self.thread.join(20)
        self.assertFalse((self.folder / "server.json").exists())


class CodeChanges(unittest.TestCase):
    def test_backend_runtime_python_files_and_not_user_data(self):
        # Portable ships the Python runtime listed here. The application does not need
        # the release manifest at run time, so keep the cross-check in the test.
        manifest = json.loads((ROOT / "release_assets/manifests/release_include_exclude_draft.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            before = agent_server.fingerprint(root)
            for spec in manifest["include"]["backend_runtime"]:
                if spec.endswith("/**"):
                    path = root / spec[:-3] / "nested" / "module.py"
                elif spec.endswith(".py"):
                    path = root / spec
                else:
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("version = 1", encoding="utf-8")
                after = agent_server.fingerprint(root)
                with self.subTest(spec=spec):
                    self.assertNotEqual(before, after)
                before = after
            for name in ("core/__pycache__/ignored.py", "core/config.json", "data/cache.py", "app/web/remote/index.html"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("not executable backend code", encoding="utf-8")
            self.assertEqual(before, agent_server.fingerprint(root))

    def test_replacing_entrypoint_rotates_successor_even_with_identical_timestamps(self):
        from core import agent_mcp
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = root / "NAIA_cli.py"
            def write(version):
                script.write_text("import json, sys\nfor line in sys.stdin:\n"
                                  "    print(json.dumps({'id':json.loads(line)['id'], 'result':" + repr(version) + "}), flush=True)\n",
                                  encoding="utf-8")
                os.utime(script, (1700000000, 1700000000))
            write("A")
            replies = queue.Queue()
            out = SimpleNamespace(write=lambda data: replies.put(json.loads(data)), flush=lambda: None)
            with patch.object(agent_link, "ROOT", root):
                hand = agent_mcp.Handover(agent_mcp.Protocol(SimpleNamespace(base=[]), out))
                first = None
                try:
                    self.assertFalse(hand.take({"id": 1, "method": "tools/list"}))
                    for i, version in enumerate(("B", "C"), 2):
                        write(version)
                        self.assertTrue(hand.take({"id": i, "method": "tools/list"}))
                        self.assertEqual(replies.get(timeout=10), {"id": i, "result": version})
                        if first is None:
                            first = hand.successors[-1]
                        else:
                            self.assertIsNot(first, hand.successors[-1])
                            self.assertTrue(first.retired)
                            self.assertEqual(first.process.wait(10), 0)
                finally:
                    hand.end()
                    for row in hand.successors:
                        row.process.wait(10)
                        row.relay.join(5)
                        row.process.stdout.close()

    def test_portable_update_uses_the_desktop_data_override(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            program = home / "portable" / "resources" / "naia-backend"
            program.mkdir(parents=True)
            marker = home / "custom" / ".updates" / "apply.json"
            marker.parent.mkdir(parents=True)
            with patch.dict(os.environ, {"NAIA_USER_DATA_DIR": str(home / "custom"), "APPDATA": str(home / "roaming"),
                                         "NAIA_PORTABLE": ""}):
                other = home / "roaming" / "NAIA" / ".updates" / "apply.json"
                other.parent.mkdir(parents=True)
                other.write_text("{}", encoding="utf-8")
                self.assertFalse(agent_server.update_starting(program))
                marker.write_text("{}", encoding="utf-8")
                self.assertTrue(agent_server.update_starting(program))
                self.assertFalse(agent_server.update_starting(home / "source"))
                os.utime(marker, (time.time() - 600,) * 2)
                self.assertFalse(agent_server.update_starting(program))
                os.environ.pop("NAIA_USER_DATA_DIR")
                self.assertTrue(agent_server.update_starting(program), "no portable data folder, use AppData")
                os.environ["NAIA_PORTABLE"] = "1"
                self.assertFalse(agent_server.update_starting(program), "forced portable ignores the roaming marker")
                os.environ.pop("NAIA_PORTABLE")
                local = home / "portable" / "user-data" / ".updates" / "apply.json"
                local.parent.mkdir(parents=True)
                self.assertFalse(agent_server.update_starting(program), "local data folder takes precedence")
                local.write_text("{}", encoding="utf-8")
                self.assertTrue(agent_server.update_starting(program))


class Detached(Profile):
    """The real thing: NAIA_cli.py as an agent runs it."""

    def cli(self, *args, **options):
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        env.pop("NAIA_CLI_NO_SERVER", None)
        # Captured pipes: this returns only when no process holds them, so an inherited handle would hang here.
        done = subprocess.run([sys.executable, str(ROOT / "NAIA_cli.py"), "--user-data", str(self.data), *map(str, args)],
                              capture_output=True, timeout=60, env=env, **options)
        return json.loads(done.stdout.decode("utf-8"))

    def test_starts_once_answers_and_stops(self):
        def stop():
            self.cli("server", "stop")
            time.sleep(1.5)   # its log file is in the folder that is removed next
        self.addCleanup(stop)
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(self.cli("auth"))) for _ in range(4)]
        [thread.start() for thread in threads]
        [thread.join() for thread in threads]
        self.assertEqual([("server" in body, body["ok"]) for body in answers], [(False, True)] * 4, answers)
        pid = self.cli("server")["result"]["pid"]
        body = self.cli("generate", "--prompt", "robot", "--output", "here.png", cwd=self.root)
        self.assertEqual(body["result"]["output"], str((self.root / "here.png").resolve()), "a relative path is the caller's")
        self.assertEqual(self.cli("server")["result"]["pid"], pid)
        self.assertEqual(self.cli("server", "stop")["result"]["stopping"], True)
        for _ in range(100):
            if not self.cli("server")["result"]["running"]:
                break
        self.assertEqual(self.cli("session")["result"]["images"][0]["id"], "g1", "the session outlives the server")


def run_limited(words, env):
    """Run the real CLI the way a coding agent's sandbox does on Windows: with a write-restricted token. (exit code, answer)."""
    import ctypes as c
    from ctypes import wintypes as w
    import msvcrt
    kernel, security = c.WinDLL("kernel32", use_last_error=True), c.WinDLL("advapi32", use_last_error=True)

    class Sid(c.Structure):
        _fields_ = [("sid", c.c_void_p), ("attributes", w.DWORD)]

    class Startup(c.Structure):
        _fields_ = [("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
                    *((name, w.DWORD) for name in ("x", "y", "cx", "cy", "columns", "rows", "fill", "flags")),
                    ("show", w.WORD), ("size2", w.WORD), ("reserved2", c.c_void_p), ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE)]

    class Started(c.Structure):
        _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel.GetExitCodeProcess.argtypes = [w.HANDLE, c.POINTER(w.DWORD)]
    kernel.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    security.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)]
    security.GetTokenInformation.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)]
    security.SetTokenInformation.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    security.ConvertStringSidToSidW.argtypes = [w.LPCWSTR, c.POINTER(c.c_void_p)]
    security.CreateRestrictedToken.argtypes = [w.HANDLE, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, c.c_void_p, w.DWORD, c.c_void_p, c.POINTER(w.HANDLE)]
    security.CreateProcessAsUserW.argtypes = [w.HANDLE, w.LPCWSTR, w.LPWSTR, c.c_void_p, c.c_void_p, w.BOOL, w.DWORD, c.c_void_p, w.LPCWSTR,
                                              c.c_void_p, c.c_void_p]

    def sure(done):
        if not done:
            raise c.WinError(c.get_last_error())
    own, everyone, token = w.HANDLE(), c.c_void_p(), w.HANDLE()
    sure(security.OpenProcessToken(kernel.GetCurrentProcess(), 0x000F01FF, c.byref(own)))
    sure(security.ConvertStringSidToSidW("S-1-1-0", c.byref(everyone)))
    logon, size = c.create_string_buffer(256), w.DWORD()   # TOKEN_GROUPS with one row; without it no program can start on this desktop
    sure(security.GetTokenInformation(own, 28, logon, len(logon), c.byref(size)))
    session = Sid.from_buffer(logon, c.sizeof(c.c_void_p)).sid
    sure(security.CreateRestrictedToken(own, 0x8 | 0x1, 0, None, 0, None, 2, (Sid * 2)(Sid(everyone.value, 0), Sid(session, 0)), c.byref(token)))
    sure(security.SetTokenInformation(token, 6, c.byref(c.c_void_p()), c.sizeof(c.c_void_p)))   # else it is shut out of its own pipes and locks
    block = c.create_unicode_buffer("".join(f"{key}={value}\0" for key, value in sorted(env.items(), key=lambda row: row[0].upper())) + "\0")
    line = c.create_unicode_buffer(subprocess.list2cmdline([sys.executable, "-X", "utf8", str(ROOT / "NAIA_cli.py"), *words]))
    with tempfile.TemporaryFile() as out, open(os.devnull, "r+b") as nothing:
        for file in (out, nothing):
            os.set_handle_inheritable(msvcrt.get_osfhandle(file.fileno()), True)
        none = msvcrt.get_osfhandle(nothing.fileno())
        startup = Startup(cb=c.sizeof(Startup), flags=0x100, stdin=none, stdout=msvcrt.get_osfhandle(out.fileno()), stderr=none)
        started, code = Started(), w.DWORD()
        sure(security.CreateProcessAsUserW(token, None, line, None, None, True, 0x08000000 | 0x400, block, str(ROOT), c.byref(startup), c.byref(started)))
        if kernel.WaitForSingleObject(started.process, 60000):
            kernel.TerminateProcess(started.process, 1)
            raise AssertionError("The CLI did not end")
        kernel.GetExitCodeProcess(started.process, c.byref(code))
        for handle in (started.process, started.thread, token, own):
            kernel.CloseHandle(handle)
        out.seek(0)
        text = out.read().decode("utf-8")
    if not text.strip():
        raise AssertionError(f"The CLI printed nothing (exit code {code.value:#x})")
    return code.value, json.loads(text.strip().splitlines()[-1])


class LimitedPermissions(Profile):
    """An agent whose sandbox holds back its commands (2026-12-29: Codex inside another program)."""

    def env(self, **more):
        return {**{key: value for key, value in os.environ.items() if not key.startswith("NAIA_")}, "NAIA_CLI_NO_BROWSER": "1", **more}

    @unittest.skipUnless(os.name == "nt" and agent_link.agent_runtime._private_folders(), "restricted tokens are a Windows matter")
    def test_a_really_restricted_process_says_so_and_leaves_nothing_behind(self):
        temporary = Path(tempfile.gettempdir()) / f"naia-limited-{os.getpid()}-{time.monotonic_ns()}"
        temporary.mkdir()   # not private, unlike the folders of tempfile
        self.addCleanup(shutil.rmtree, temporary, ignore_errors=True)
        code, body = run_limited(["--user-data", str(self.data), "setup"], self.env(TEMP=str(temporary), TMP=str(temporary)))
        self.assertEqual((code, body["error"]["code"]), (2, "limited_permissions"), body)
        need = body["error"]["details"]["needs"][0]
        self.assertIn("권한", need["ask"])
        self.assertEqual(body["error"]["details"]["resume"]["argv"][-1], "setup")
        self.assertIn("sandbox", body["server"]["reason"])
        folder = self.data / "cache" / agent_server.FOLDER
        self.assertFalse((folder / "server.json").exists() or (folder / "starting.lock").exists(), "no server that others would find")
        self.assertEqual(list(temporary.iterdir()), [])

    def test_no_server_is_started_or_stopped_but_one_that_runs_is_used(self):
        args = SimpleNamespace(user_data=str(self.data), mode=None, session="default", command="page", open=False, action="open", wait=False)
        running = agent_link.Link(self.data, {"port": 1, "pid": 1, "key": "k", "fingerprint": "f"})
        good = {"fingerprint": agent_server.fingerprint(agent_link.ROOT), "busy": False}
        with patch.dict(os.environ, NAIA_CLI_NO_BROWSER="1"), \
                patch.object(agent_link.agent_runtime, "limited", return_value=True), patch.object(agent_link, "_spawn") as spawn, \
                patch.object(agent_link.Link, "ask") as ask, patch.object(agent_link.Link, "read") as read:
            read.return_value = None
            self.assertEqual(agent_link.local(args)[0]["error"]["code"], "limited_permissions")
            self.assertEqual(agent_link.remote(args)[0]["error"]["code"], "limited_permissions")
            read.return_value = running
            with patch.object(agent_link.Link, "health", return_value={**good, "fingerprint": "older"}), self.assertRaises(agent_link.LinkError):
                agent_link.connect(args)
            ask.assert_not_called()   # it could not be replaced from here
            with patch.object(agent_link.Link, "health", return_value=good):
                self.assertIs(agent_link.connect(args), running)
            spawn.assert_not_called()

    def test_a_folder_that_must_not_be_written_is_the_same_problem(self):
        for limited, code in ((True, "limited_permissions"), (False, "execution_failed")):
            with patch("core.agent_runtime.limited", return_value=limited), patch.object(agent_cli, "dispatch", side_effect=PermissionError(13, "no")):
                self.assertEqual(self.call("characters", "miku")[1]["error"]["code"], code)

    def test_the_restriction_comes_before_the_question_for_an_engine(self):
        self.tokens.save_token("webui_url", "http://192.0.2.1:7860")
        with patch("core.agent_runtime.shut_out", return_value=True):
            for words in (["setup"], ["generate", "--prompt", "robot", "--output", self.root / "a.png"]):
                self.assertEqual(self.call(*words)[1]["error"]["code"], "limited_permissions")

    def test_a_restriction_that_leaves_private_folders_usable_stops_nothing(self):
        with patch("core.agent_runtime.limited", return_value=True), patch("core.agent_runtime._private_folders", return_value=False):
            code, body = self.call("generate", "--prompt", "robot", "--output", self.root / "a.png", "--dry-run")
        self.assertEqual(code, 0, body)


if __name__ == "__main__":
    unittest.main()
