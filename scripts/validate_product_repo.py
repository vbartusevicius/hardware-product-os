#!/usr/bin/env python3
"""Validate that one or more target product repos contain valid product/*.yaml ledgers."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SESSION_BRIEF = PLUGIN_ROOT / "hooks" / "session_brief.py"


def validate_repo(repo_dir: Path) -> list[str]:
    errors: list[str] = []
    state = repo_dir / "product" / "state.yaml"
    econ = repo_dir / "product" / "economics.yaml"
    if not state.is_file():
        errors.append(f"{repo_dir}: missing product/state.yaml")
    if not econ.is_file():
        errors.append(f"{repo_dir}: missing product/economics.yaml")
    if errors:
        return errors

    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(repo_dir))
    proc = subprocess.run(
        [sys.executable, str(SESSION_BRIEF)],
        input=json.dumps({"source": "startup"}),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        errors.append(f"{repo_dir}: session_brief.py failed: {proc.stderr}")
        return errors

    try:
        ctx = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
    except Exception as exc:
        errors.append(f"{repo_dir}: invalid session_brief JSON output: {exc}")
        return errors

    for marker in ("[Hardware Product OS]", "Stage:", "Economics:", "EUR", "% GM)", "Top blockers:"):
        if marker not in ctx:
            errors.append(f"{repo_dir}: session brief missing '{marker}'")
    return errors


def main(argv: list[str]) -> int:
    if not argv:
        print("Usage: validate_product_repo.py <repo-dir> [<repo-dir> ...]", file=sys.stderr)
        return 2

    all_errors: list[str] = []
    for arg in argv:
        repo_dir = Path(arg).resolve()
        errs = validate_repo(repo_dir)
        if errs:
            all_errors.extend(errs)
        else:
            print(f"OK: {repo_dir.name}")

    if all_errors:
        for err in all_errors:
            print(f"FAIL: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
