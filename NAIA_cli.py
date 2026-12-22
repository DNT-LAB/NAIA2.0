"""Agent-friendly command line entrypoint; uses the existing headless services."""
from core.agent_link import main


if __name__ == "__main__":
    code = main()
    from core.agent_tags import exit_after
    exit_after(code)
    raise SystemExit(code)
