"""Agent CLI: large data shared between NAIA folders, and the portable's bare Python finding the app's packages."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from core import agent_cli as cli, agent_profile, agent_setup  # noqa: E402
from core.runtime_paths import RuntimePaths  # noqa: E402
from test_agent_narrow import write_index  # noqa: E402

real_candidates = agent_profile._candidates


class SharedData(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="naia-cli-shared-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.mine, self.other = self.root / "mine", self.root / "NAIA"
        (self.mine / "save").mkdir(parents=True)
        env = patch.dict(os.environ, {"APPDATA": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        for key in ("NAIA_USER_DATA_DIR", "NAIA_PORTABLE", "NAIA_EVENT_MAP_INDEX"):
            os.environ.pop(key, None)
        # Only folders of this test; the developer's own portable must not lend its data.
        here = patch.object(agent_profile, "_candidates", lambda project, env: [
            path for path in real_candidates(project, env) if path.is_relative_to(self.root.resolve())])
        here.start()
        self.addCleanup(here.stop)

    def app_folder(self, root):
        (root / "save").mkdir(parents=True)
        (root / "save" / "app_settings.json").write_text("{}", encoding="utf-8")
        write_index(root / "data" / "event_map" / "event_map.naiamap")

    def call(self, *args):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(io.StringIO()):
            code = cli.main(["--user-data", str(self.mine), *map(str, args)])
        return code, json.loads(output.getvalue())

    def test_event_map_is_read_from_another_folder_but_its_settings_are_not(self):
        self.app_folder(self.other)
        (self.other / "save" / "remote_web_filter_state.json").write_text('{"exclude_permanent": "smile"}', encoding="utf-8")
        before = {path: path.stat().st_mtime_ns for path in self.other.rglob("*") if path.is_file()}
        with patch("urllib.request.urlopen", side_effect=AssertionError("no download")):
            code, body = self.call("event-map", "narrow", "--include", "*solo", "--ratings", "gsqe")
        self.assertEqual((code, body["result"]["remaining"]), (0, 5), body)
        self.assertEqual(body["profile"]["user_data"], str(self.mine))
        self.assertEqual(self.call("random", "--include", "*solo")[0], 0)
        self.assertEqual(list((self.mine / "data").rglob("*.naiamap")), [], "nothing is copied")
        self.assertEqual({path: path.stat().st_mtime_ns for path in self.other.rglob("*") if path.is_file()}, before)
        code, body = self.call("assets", "install", "event_map", "--approve-download", "event_map")
        self.assertTrue(body["result"]["already_ready"], "a shared copy is not downloaded again")

    def test_own_copy_comes_first(self):
        self.app_folder(self.other)
        write_index(self.mine / "data" / "event_map" / "event_map.naiamap")
        code, body = self.call("event-map", "state")
        self.assertTrue(Path(body["result"]["path"]).is_relative_to(self.mine), body)

    def test_download_is_offered_last_and_a_named_portable_ends_it(self):
        elsewhere = self.root / "Games" / "NAIA-Portable"
        self.app_folder(elsewhere / "user-data")
        code, body = self.call("event-map", "state")
        self.assertEqual(body["error"]["code"], "asset_setup_required")
        need = body["error"]["details"]["needs"][0]
        self.assertIn("포터블이 다른 위치에 있으면", need["ask"])
        self.assertIn(str(self.mine / "data"), need["searched"])
        words = [str(elsewhere) if word.startswith("<") else word for word in need["if_the_user_names_a_folder"]]
        code, body = self.call(*words)
        self.assertEqual((code, body["result"]["data_folders"]), (0, [str(elsewhere / "user-data")]), body)
        self.assertEqual(self.call("event-map", "state")[0], 0)
        self.assertEqual(self.call("profile", "share", self.root / "nothing")[1]["error"]["code"], "profile_not_found")
        # Saving a profile choice keeps the shared folder.
        self.assertEqual(self.call("profile", "use", elsewhere)[1]["result"]["saved"], str(elsewhere / "user-data"))
        self.assertEqual(json.loads((self.root / "NAIA" / "config" / "agent_cli.json").read_text(encoding="utf-8"))["data_folders"],
                         [str(elsewhere / "user-data")])

    def test_tag_archive_order(self):
        def tags(folder, count):
            (folder / "data" / "tags").mkdir(parents=True, exist_ok=True)
            for number in range(count):
                (folder / "data" / "tags" / f"tags_{number:02}.parquet").touch()
        program = self.root / "program"
        paths = RuntimePaths(program, program, self.mine, False)
        tags(program, 2)
        self.assertEqual(agent_profile.tag_archive(paths)[2], "program_folder")
        tags(self.other, 3)
        self.assertEqual(agent_profile.tag_archive(paths)[::2], (self.other / "data" / "tags", "other_profile"))
        tags(program, 4)
        self.assertEqual(agent_profile.tag_archive(paths)[2], "program_folder", "the fuller copy")
        tags(self.mine, 1)
        self.assertEqual(agent_profile.tag_archive(paths)[2], "profile", "the profile's own always wins")

    def test_the_apps_own_paths_are_unchanged(self):
        self.app_folder(self.other)
        from types import SimpleNamespace
        from core.event_map.service import default_roots
        app = SimpleNamespace(runtime_paths=RuntimePaths(ROOT, ROOT, self.mine, False), repo_root=ROOT)
        self.assertEqual(default_roots(app), [(self.mine / "data").resolve(), ROOT / "data"])


class ClosedPort(unittest.TestCase):
    def test_a_closed_port_on_this_pc_is_reported_at_once(self):
        """Windows takes 2 s to refuse a connection, twice per check: `setup` waited 4 s for a WebUI that was not running."""
        from core import agent_connections, api_verification
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            closed = f"http://127.0.0.1:{free.getsockname()[1]}"
        with patch.object(api_verification, "verify_webui_url", side_effect=AssertionError("asked a closed port")) as asked:
            self.assertFalse(agent_connections._answers("WEBUI", closed))
            asked.assert_not_called()
        with socket.create_server(("127.0.0.1", 0)) as server, patch.object(api_verification, "verify_webui_url") as asked:
            asked.return_value.success = True
            self.assertTrue(agent_connections._answers("WEBUI", f"127.0.0.1:{server.getsockname()[1]}"))
        with patch.object(api_verification, "verify_webui_url") as asked:   # another computer: no shortcut
            asked.return_value.success = True
            self.assertTrue(agent_connections._answers("WEBUI", "http://192.0.2.1:7860"))


class PortablePython(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="naia-cli-portable-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.backend = self.root / "resources" / "naia-backend"
        (self.backend / "core").mkdir(parents=True)
        for name in ("core/agent_runtime.py", "NAIA_cli.py"):
            (self.backend / name).write_bytes((ROOT / name).read_bytes())
        (self.backend / "core" / "agent_link.py").write_text("def main():\n    import numpy\n    print(numpy.WHO)\n    return 0\n", encoding="utf-8")
        (self.backend / "core" / "agent_tags.py").write_text("def exit_after(code):\n    pass\n", encoding="utf-8")

    def environment(self, version=None, finished=True):
        folder = self.root / "user-data" / "runtime-env"
        site = folder / ("Lib/site-packages" if os.name == "nt" else f"lib/python{sys.version_info[0]}.{sys.version_info[1]}/site-packages")
        for name in ("numpy", "requests", "cryptography"):
            (site / name).mkdir(parents=True, exist_ok=True)
            (site / name / "__init__.py").write_text("WHO = 'app environment'\n", encoding="utf-8")
        (folder / "pyvenv.cfg").write_text(f"home = x\nversion = {version or '.'.join(map(str, sys.version_info[:3]))}\n", encoding="utf-8")
        if finished:
            (folder / "naia-runtime-env.json").write_text("{}", encoding="utf-8")

    def run_cli(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith(("NAIA_", "PYTHON"))}
        # -S: no installed packages, like the portable's Python.
        done = subprocess.run([sys.executable, "-S", str(self.backend / "NAIA_cli.py"), "auth"], capture_output=True, text=True,
                              env={**env, "APPDATA": str(self.root / "appdata")}, timeout=60)
        return done.returncode, done.stdout.strip(), done.stderr

    def test_packages_of_the_app_are_used(self):
        self.environment()
        self.assertEqual(self.run_cli()[:2], (0, "app environment"))
        self.assertEqual(list(self.backend.rglob("*.pyc")), [], "nothing is written into the program folder")

    def test_without_a_finished_environment_the_user_is_asked_to_start_the_app(self):
        for prepare in (lambda: None, lambda: self.environment(finished=False), lambda: self.environment(version="3.1.0")):
            prepare()
            code, output, errors = self.run_cli()
            error = json.loads(output)["error"]
            self.assertEqual((code, error["code"]), (2, "runtime_env_missing"), errors)
            self.assertIn("NAIA 앱을 한 번 실행", error["details"]["needs"][0]["ask"])


if __name__ == "__main__":
    unittest.main()
