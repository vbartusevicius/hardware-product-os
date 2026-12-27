#!/usr/bin/env python3
"""PreToolUse hook: block manual edits to generated hardware/firmware artifacts."""

from __future__ import annotations

import json
import sys
from pathlib import PurePosixPath

BLOCKED_BASENAMES = {
    "WebAssets.h",
    "WebAssets.hpp",
    "BuildVersion.h",
    "compile_commands.json",
}

BLOCKED_SEGMENTS = {
    "hardware/build",
    "mechanical/build",
    "knxprod/build",
    ".pio",
}

BLOCKED_RELEASE_EXTS = {
    ".zip",
    ".csv",
    ".gbr",
    ".drl",
    ".glb",
    ".step",
    ".stl",
    ".kicad_pcb",
    ".json",
    ".svg",
    ".png",
    ".pdf",
}


def _extract_path(payload: dict) -> str:
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return ""
    for key in ("file_path", "path", "target_file"):
        val = tool_input.get(key)
        if isinstance(val, str) and val:
            return val.replace("\\", "/")
    return ""


def _check_path(path_str: str) -> tuple[str | None, str | None]:
    """Return (block_reason, warn_context)."""
    p = PurePosixPath(path_str)
    name = p.name

    if name in BLOCKED_BASENAMES:
        return (
            f"Blocked edit to generated file '{name}'. Edit the source file and regenerate via the build script.",
            None,
        )

    if name.endswith(".kicad_pcb"):
        return (
            f"Blocked direct text edit to '{name}'. Modify SKiDL/layout_*.yaml/scripts and run layout.py or the PCB pipeline instead.",
            None,
        )

    for seg in BLOCKED_SEGMENTS:
        if f"/{seg}/" in f"/{path_str}" or path_str.startswith(f"{seg}/"):
            return (
                f"Blocked edit inside generated build directory '{seg}/'. Edit source files and rebuild.",
                None,
            )

    if "/hardware/releases/" in f"/{path_str}" or path_str.startswith("hardware/releases/"):
        if p.suffix.lower() in BLOCKED_RELEASE_EXTS:
            return (
                f"Blocked manual edit to frozen release artifact '{name}'. Regenerate via hardware/scripts/release.py.",
                None,
            )

    if name.endswith(".kicad_dru"):
        return (
            None,
            "Guardrail warning: editing a .kicad_dru rule file. Never weaken DRC clearances or courtyard rules; one invalid rule causes KiCad to silently ignore the entire .kicad_dru file. Re-run DRC + test_drc_rules.",
        )

    return None, None


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        return 0
    try:
        payload = json.loads(raw)
    except Exception:
        return 0

    path_str = _extract_path(payload)
    if not path_str:
        return 0

    block_reason, warn_context = _check_path(path_str)
    if block_reason:
        print(json.dumps({"decision": "block", "reason": block_reason}))
        print(block_reason, file=sys.stderr)  # Claude Code shows stderr when a hook exits 2
        return 2

    if warn_context:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "additionalContext": warn_context,
                    }
                }
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
