#!/usr/bin/env python3
"""Stop hook: catch accidental uncommitted generated junk or unverified .kicad_dru edits."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

JUNK_FILES = {
    "skidl_REPL.erc",
    "skidl_REPL.log",
    ".DS_Store",
}


def _project_dir() -> Path:
    for var in ("DEVIN_PROJECT_DIR", "CLAUDE_PROJECT_DIR"):
        val = os.environ.get(var)
        if val:
            return Path(val)
    return Path.cwd()


def main() -> int:
    raw = sys.stdin.read().strip()
    payload = {}
    if raw:
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {}

    if payload.get("stop_hook_active"):
        return 0

    root = _project_dir()
    if not (root / "product" / "state.yaml").is_file():
        return 0

    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except Exception:
        return 0

    if proc.returncode != 0 or not proc.stdout.strip():
        return 0

    modified_dru: list[str] = []
    untracked_junk: list[str] = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        status = line[:2]
        rel = line[3:].strip()
        base = Path(rel).name
        if status == "??" and base in JUNK_FILES:
            untracked_junk.append(rel)
        if rel.endswith(".kicad_dru"):
            modified_dru.append(rel)

    reasons: list[str] = []
    if modified_dru:
        reasons.append(
            f"Modified DRC rule file(s) ({', '.join(modified_dru)}): confirm DRC + test_drc_rules passed without weakening clearances."
        )
    if untracked_junk:
        reasons.append(
            f"Untracked generated junk present ({', '.join(untracked_junk)}): clean up or confirm ignored before finishing."
        )

    if reasons:
        print(json.dumps({"decision": "block", "reason": " ".join(reasons)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
