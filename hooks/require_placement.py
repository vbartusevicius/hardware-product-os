#!/usr/bin/env python3
"""PreToolUse hook: a board cannot be routed before its placement was made and checked by route_board.py."""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "hooks"), str(ROOT / "scripts")]

import placement_record  # noqa: E402
from enforce_docker_first import _split_shell_segments  # noqa: E402

ROUTE_BOARD = ROOT / "scripts" / "route_board.py"
# These only show or store text, so a routing command inside them does not run.
TEXT_TOOLS = {"grep", "rg", "echo", "printf", "cat", "sed", "awk", "head", "tail", "less", "ls", "find", "git"}
LAYOUT_RE = re.compile(r"\blayout\.py[\"']?\s+([\w-]+)\s+(?:route|import-ses)\b")
FASTROUTE_RE = re.compile(r"\bfastroute\b[^;&|]*?\s-de[=\s]+[\"']?(?:[^\s\"']*/)?([\w-]+)\.dsn")
FRESH_RE = re.compile(r"\bhardware/scripts/build\.py\b[^;&|]*\s--fresh\b")


def _project(command: str, cwd: Path) -> Path | None:
    """The project a command works on: a folder it names (cd, -C, -v), else the current folder."""
    named = [m.strip("\"'").split(":")[0] for m in re.findall(r"(?:\bcd|\s-C|\s-v|--project-dir|--project-directory)[=\s]+(\S+)", command)]
    for start in [cwd / os.path.expandvars(os.path.expanduser(n.rstrip(";"))) for n in named] + [cwd]:
        for folder in (start, *start.parents):
            if placement_record.recipe(folder):
                return folder
    return None


def check(command: str, cwd: Path) -> str | None:
    """Return why the command must not run, or None."""
    boards: list[str] = []
    fresh = False
    for segment in _split_shell_segments(command):
        try:
            words = shlex.split(segment)
        except ValueError:
            words = segment.split()
        if words and Path(words[0]).name in TEXT_TOOLS:
            continue
        boards += LAYOUT_RE.findall(segment)
        boards += FASTROUTE_RE.findall(segment)
        fresh = fresh or bool(FRESH_RE.search(segment))
    if not boards and not fresh:
        return None
    project = _project(command, cwd)
    if project is None:
        return None

    m = re.search(r"\bHARDWARE_VARIANT=[\"']?([\w.-]+)", command)
    variant = m.group(1) if m else placement_record.active_variant(project)
    how = f"Run: python3 '{ROUTE_BOARD}' '{project}' <board> --variant {variant or '<variant>'}"
    if fresh:
        return ("Blocked `build.py --fresh`: it can route a new board without running the placer. "
                f"{how} --replace (see /hardware-product-os:route-board).")
    for board in boards:
        layout = placement_record.layout_path(project, variant, board)
        try:
            why = placement_record.problem(layout, layout) if layout.is_file() else "the board has not been placed yet"
        except (OSError, ValueError) as exc:
            why = f"the board could not be read ({exc})"
        if why:
            return f"Blocked routing of '{board}': {why}. {how} (see /hardware-product-os:route-board)."
    return None


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
        command = payload["tool_input"]["command"]
    except (ValueError, KeyError, TypeError):
        return 0
    if not isinstance(command, str):
        return 0
    cwd = payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.environ.get("DEVIN_PROJECT_DIR") or os.getcwd()
    reason = check(command, Path(cwd))
    if not reason:
        return 0
    print(json.dumps({"decision": "block", "reason": reason}))
    print(reason, file=sys.stderr)  # Claude Code shows stderr when a hook exits 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
