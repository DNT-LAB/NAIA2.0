"""Make the portable's bundled Python usable for the CLI.

The portable ships a bare `resources/python`; the app installs the packages into `<user data>/runtime-env` when it first
starts and runs its backend from there. The CLI is started with the bare interpreter, so it adds that folder's packages to
the running process. It never installs anything. Standard library only: this runs before every other import.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import site
import sys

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
