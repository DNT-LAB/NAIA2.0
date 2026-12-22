"""Agent-friendly command line entrypoint; uses the existing headless services."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
if ROOT.name.lower() == "naia-backend":
    sys.dont_write_bytecode = True   # a portable: an update replaces this folder and its Python as a whole

from core.agent_runtime import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main(ROOT))
