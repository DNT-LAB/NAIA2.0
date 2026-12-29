"""Make the portable's bundled Python usable for the CLI.

The portable ships a bare `resources/python`; the app installs the packages into `<user data>/runtime-env` when it first
starts and runs its backend from there. The CLI is started with the bare interpreter, so it adds that folder's packages to
the running process. It never installs anything. Standard library only: this runs before every other import.
"""
from __future__ import annotations

from functools import lru_cache
import importlib.util
import json
import os
from pathlib import Path
import site
import sys
import tempfile
import uuid

PROBES = ("cryptography", "numpy", "requests")


def _user_folders(root: Path) -> list[Path]:
    """Where the app that belongs to this program folder keeps its data; the same order as the desktop shell."""
    found = [Path(value) for value in [os.environ.get("NAIA_USER_DATA_DIR")] if value]
    if root.name.lower() == "naia-backend" and root.parent.name.lower() == "resources":
        found.append(root.parent.parent / "user-data")
    base = os.environ.get("APPDATA") or os.environ.get("XDG_DATA_HOME")
    found.append((Path(base) if base else Path.home() / ".local" / "share") / "NAIA")
    return found


def _packages(environment: Path) -> Path | None:
    """The package folder of a finished runtime environment for this Python version."""
    if not (environment / "naia-runtime-env.json").is_file():   # written last by the app
        return None
    try:
        lines = dict(line.split("=", 1) for line in (environment / "pyvenv.cfg").read_text(encoding="utf-8").splitlines() if "=" in line)
    except (OSError, ValueError):
        return None
    version = next((value.strip() for key, value in lines.items() if key.strip() in {"version", "version_info"}), "")
    if version.split(".")[:2] != [str(part) for part in sys.version_info[:2]]:
        return None
    folder = (environment / "Lib" / "site-packages" if os.name == "nt" else
              environment / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}" / "site-packages")
    return folder if folder.is_dir() else None


def _missing() -> list[str]:
    return [name for name in PROBES if importlib.util.find_spec(name) is None]


def prepare(root: Path) -> dict | None:
    """None when the CLI can run; otherwise the JSON error to print."""
    if not _missing():
        return None
    configured = os.environ.get("NAIA_RUNTIME_ENV_DIR")
    environments = [Path(configured)] if configured else [folder / "runtime-env" for folder in _user_folders(root)]
    for environment in environments:
        if packages := _packages(environment):
            site.addsitedir(str(packages))
            importlib.invalidate_caches()
            if not _missing():
                return None
    bundled = root.parent / "python" / ("python.exe" if os.name == "nt" else "bin/python")
    other = bundled.is_file() and Path(sys.executable).resolve() != bundled.resolve()
    need = {"id": "runtime_env", "kind": "server",
            "ask": "NAIA의 실행 환경이 아직 설치되지 않았습니다. NAIA 앱을 한 번 실행해 첫 설치를 마쳐 주시겠습니까?",
            "then": ["setup"]}
    return {"ok": False, "schema_version": 1, "error": {
        "code": "runtime_env_missing",
        "message": (f"This Python has no NAIA packages. Run the CLI with {bundled}" if other else
                    "The Python packages NAIA needs are not installed yet; the app installs them when it first starts."),
        "details": {"requires_user_input": not other, "missing_packages": _missing(), "python": sys.executable,
                    "searched": [str(path) for path in environments], "needs": [] if other else [need]}}}


@lru_cache(maxsize=1)
def limited() -> bool:
    """Whether this process runs with a restricted token: how the sandboxes of coding agents (Codex, and programs that start
    it) hold back their commands on Windows. Every process started from here is restricted too, also one that outlives the
    agent, so no resident server may be started: other conversations would find it and fail as well."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    kernel, security = ctypes.WinDLL("kernel32"), ctypes.WinDLL("advapi32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    security.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    security.IsTokenRestricted.argtypes = [wintypes.HANDLE]
    token = wintypes.HANDLE()
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
        return False
    try:
        return bool(security.IsTokenRestricted(token))
    finally:
        kernel.CloseHandle(token)


def _private_folders() -> bool:
    """Whether this Python gives a folder made by `tempfile` to its owner alone on Windows (since the fix of CVE-2024-4030)."""
    version = sys.version_info[:3]
    return version >= (3, 12, 4) or (3, 11, 10) <= version < (3, 12) or (3, 10, 15) <= version < (3, 11)


def shut_out() -> bool:
    """Whether a command cannot use a temporary folder of its own here. A restricted process may create a private folder, but
    neither write to it nor remove it, so that is not tried out: it would leave one behind every time."""
    if not limited():
        return False
    if _private_folders():
        return True
    folder = Path(tempfile.gettempdir()) / f"naia-cli-probe-{uuid.uuid4().hex[:12]}"
    try:
        folder.mkdir()
        folder.rmdir()
        return False
    except OSError:
        return True


LIMITED = "this agent runs its commands with restricted permissions (a sandbox)"


def limited_error() -> dict:
    """The JSON error for a command that cannot work under these restrictions."""
    return {"code": "limited_permissions",
            "message": ("The program you run in holds back your commands (a sandbox): NAIA cannot write its private working files, and "
                        "the network may be blocked too. NAIA and its settings are fine. Do not try other folders or change file "
                        "permissions. If your tool can ask the user to let a command run outside the sandbox, run the same command "
                        "that way. Otherwise ask the question in `needs`."),
            "details": {"requires_user_input": True, "needs": [{
                "id": "permissions", "kind": "permission",
                "ask": ("지금 이 에이전트는 권한이 제한된 상태라 NAIA를 쓸 수 없습니다. NAIA의 문제가 아니라 에이전트 프로그램의 권한 설정 때문입니다. "
                        "권한 제한을 풀어 주시거나, 제한이 없는 에이전트에서 다시 부탁해 주시겠습니까?"),
                "then": ["setup"]}]}}


def main(root: Path) -> int:
    problem = prepare(root)
    if problem is not None:
        sys.stdout.write(json.dumps(problem) + "\n")
        return 2
    from core.agent_link import main as run
    code = run()
    from core.agent_tags import exit_after
    exit_after(code)
    return code
