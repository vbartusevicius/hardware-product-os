#!/usr/bin/env python3
"""PreToolUse hook: enforce Docker-first execution when a repo defines Docker tooling."""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

BLOCKED_HOST_BINS = {
    "pio",
    "platformio",
    "idf.py",
    "kicad-cli",
    "pcbnew",
    "fastroute",
    "freerouting",
    "ngspice",
    "skidl",
    "ruff",
    "clang-format",
    "clang-tidy",
    "cmake",
    "ninja",
    "pytest",
    "verilator",
    "yosys",
    "nextpnr-ecp5",
    "nextpnr-ice40",
    "ecppack",
    "icepack",
    "npm",
    "npx",
    "pnpm",
    "yarn",
    "pip",
    "pip3",
    "uv",
    "brew",
}

BLOCKED_PYTHON_MODULES = {
    "pytest",
    "pip",
    "ruff",
    "skidl",
    "platformio",
    "kinet2pcb",
    "cadquery",
}

DRUN = Path(__file__).resolve().parent.parent / "scripts" / "drun.py"
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")


def _project_dir() -> Path:
    for var in ("DEVIN_PROJECT_DIR", "CLAUDE_PROJECT_DIR"):
        val = os.environ.get(var)
        if val:
            return Path(val)
    return Path.cwd()


def _has_docker_tooling(root: Path) -> bool:
    if (root / "compose.yaml").is_file() or (root / "docker-compose.yml").is_file():
        return True
    return any(root.glob("Dockerfile*"))


def _repo_for(cwd: object) -> Path:
    """The Docker project the command runs in, also when the session was opened in a parent folder."""
    root = _project_dir()
    if _has_docker_tooling(root) or not isinstance(cwd, str) or not cwd:
        return root
    here = Path(cwd)
    for folder in (here, *here.parents):
        if folder == root:
            break
        if _has_docker_tooling(folder):
            return folder
    return root


def _compose_services_summary(root: Path) -> str:
    compose = root / "compose.yaml"
    if not compose.is_file():
        compose = root / "docker-compose.yml"
    if not compose.is_file():
        dockerfiles = sorted(p.name for p in root.glob("Dockerfile*"))
        return f"Dockerfiles: {', '.join(dockerfiles)}" if dockerfiles else "Docker"

    services: list[str] = []
    in_services = False
    current_svc: str | None = None
    profiles: dict[str, list[str]] = {}
    for raw in compose.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()
        if indent == 0:
            in_services = stripped == "services:"
            current_svc = None
            continue
        if not in_services:
            continue
        if indent == 2 and stripped.endswith(":"):
            current_svc = stripped[:-1]
            services.append(current_svc)
            profiles[current_svc] = []
        elif indent == 4 and current_svc and stripped.startswith("profiles:"):
            m = re.findall(r"['\"]([^'\"]+)['\"]", stripped)
            profiles[current_svc].extend(m)

    if not services:
        return compose.name
    formatted = []
    for svc in services:
        profs = profiles.get(svc)
        formatted.append(f"{svc} (--profile {profs[0]})" if profs else svc)
    return f"{compose.name} services: {', '.join(formatted)}"


def _split_shell_segments(command: str) -> list[str]:
    """Split shell command on unquoted control operators so quoted docker args stay intact."""
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            buf.append(ch)
            escaped = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double:
            two = command[i : i + 2]
            if two in ("&&", "||"):
                segments.append("".join(buf).strip())
                buf = []
                i += 2
                continue
            if ch in (";", "|", "\n"):
                segments.append("".join(buf).strip())
                buf = []
                i += 1
                continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return [s for s in segments if s]


def _check_command(command: str) -> str | None:
    """Return offending host tool name if command violates Docker-first, else None."""
    if re.search(r"(?:^|\s)HOST_OK=1(?:\s|$)", command):
        return None

    for seg in _split_shell_segments(command):
        try:
            tokens = shlex.split(seg)
        except ValueError:
            tokens = seg.split()
        if not tokens:
            continue

        idx = 0
        while idx < len(tokens) and ENV_ASSIGN_RE.match(tokens[idx]):
            idx += 1
        if idx >= len(tokens):
            continue

        if tokens[idx] in ("env", "time", "nice"):
            idx += 1
            while idx < len(tokens) and (tokens[idx].startswith("-") or ENV_ASSIGN_RE.match(tokens[idx])):
                idx += 1
        if idx >= len(tokens):
            continue

        exe = Path(tokens[idx]).name
        if exe == "docker":
            continue

        if exe in BLOCKED_HOST_BINS:
            return exe

        if exe in ("python", "python3") and idx + 2 < len(tokens) and tokens[idx + 1] == "-m":
            mod = tokens[idx + 2]
            if mod in BLOCKED_PYTHON_MODULES:
                return f"{exe} -m {mod}"

    return None


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        return 0
    try:
        payload = json.loads(raw)
    except Exception:
        return 0

    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return 0
    command = tool_input.get("command") or ""
    if not isinstance(command, str) or not command.strip():
        return 0

    root = _repo_for(payload.get("cwd"))
    if not _has_docker_tooling(root):
        return 0

    offender = _check_command(command)
    if not offender:
        return 0

    summary = _compose_services_summary(root)
    reason = (
        f"Blocked bare host execution of '{offender}': this repository is Docker-first ({summary}). "
        "Run via `docker compose ... run --rm -T <service> ...` or `python3 '" + str(DRUN) + "' <service> -- <cmd>`. "
        "If physical host hardware I/O (e.g., macOS USB flashing) is genuinely required, prefix with `HOST_OK=1`."
    )
    print(json.dumps({"decision": "block", "reason": reason}))
    print(reason, file=sys.stderr)  # Claude Code shows stderr when a hook exits 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
