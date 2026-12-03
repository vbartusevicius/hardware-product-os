#!/usr/bin/env python3
"""PostToolUse hook: offload oversized command outputs to build/logs/ to protect UI & context."""

from __future__ import annotations

import datetime
import json
import os
import sys
import tempfile
from pathlib import Path

MAX_CHARS = 8000


def _project_dir() -> Path:
    for var in ("DEVIN_PROJECT_DIR", "CLAUDE_PROJECT_DIR"):
        val = os.environ.get(var)
        if val:
            return Path(val)
    return Path.cwd()


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        return 0
    try:
        payload = json.loads(raw)
    except Exception:
        return 0

    resp = payload.get("tool_response") or {}
    if not isinstance(resp, dict):
        return 0

    output = resp.get("output") or ""
    if not isinstance(output, str) or len(output) <= MAX_CHARS:
        return 0

    root = _project_dir()
    log_dir = Path(tempfile.gettempdir()) / "hardware-product-os-logs" / root.name
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
        log_file = log_dir / f"tool-{ts}-{os.getpid()}.log"
        log_file.write_text(output, encoding="utf-8")
    except Exception:
        return 0

    note = (
        f"[Hardware Product OS] Command emitted {len(output):,} chars. "
        f"Full output archived to {log_file}. Keep response summaries <= 30 lines and avoid pasting raw EDA/CAD logs."
    )
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": note,
                }
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
