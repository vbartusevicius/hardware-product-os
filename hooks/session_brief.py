#!/usr/bin/env python3
"""SessionStart hook: inject the operating charter, the rule files to read, and a brief from product/*.yaml.

Claude Code does not load a plugin's AGENTS.md or rules/ folder, so this hook is how they reach a session.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parent.parent
RULES = (
    ("hardware/", "eda"),
    ("mechanical/ or any CAD", "cad"),
    ("firmware, DSP, FPGA or web UI code", "firmware"),
    ("product/ or docs/market/", "commercial"),
)


def _charter() -> list[str]:
    """Core laws and rule pointers. Devin loads both itself."""
    if os.environ.get("DEVIN_PROJECT_DIR"):
        return []
    text = (PLUGIN_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    m = re.search(r"^## Core Laws\n(.*?)(?=^## )", text, re.M | re.S)
    lines = ["", "Core laws:", m.group(1).strip()] if m else []
    lines += ["", f"${{CLAUDE_PLUGIN_ROOT}} is {PLUGIN_ROOT}. Before changing files, read the matching rules:"]
    lines += [f"  - {area}: {PLUGIN_ROOT}/rules/{name}-guardrails.md" for area, name in RULES]
    lines.append("To place or route a board, always use /hardware-product-os:route-board; direct routing is blocked.")
    lines.append("To check boards and parts, use /hardware-product-os:check (add `order` before any purchase).")
    return lines


def _emit(lines: list[str]) -> int:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "\n".join(lines)}}))
    return 0


def _project_dir() -> Path:
    for var in ("DEVIN_PROJECT_DIR", "CLAUDE_PROJECT_DIR"):
        val = os.environ.get(var)
        if val:
            return Path(val)
    return Path.cwd()


def _load_yaml(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text)
        return data if isinstance(data, dict) else {}
    except Exception:
        result: dict[str, object] = {}
        section_l0: str | None = None
        section_l1: str | None = None
        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip(" "))
            stripped = line.strip()
            if indent == 2 and stripped.startswith("- ") and section_l0:
                if not isinstance(result.get(section_l0), list):
                    result[section_l0] = []
                result[section_l0].append(stripped[2:].strip().strip("\"'"))
                continue
            m = re.match(r"^([A-Za-z0-9_]+):\s*(.*)$", stripped)
            if not m:
                continue
            key, val = m.group(1), m.group(2).strip().strip("\"'")
            if indent == 0:
                section_l1 = None
                if val == "":
                    section_l0 = key
                    result[key] = {}
                else:
                    section_l0 = None
                    result[key] = val
            elif indent == 2 and section_l0:
                parent = result.get(section_l0)
                if not isinstance(parent, dict):
                    parent = {}
                    result[section_l0] = parent
                if val == "":
                    section_l1 = key
                    parent[key] = {}
                else:
                    section_l1 = None
                    parent[key] = val
            elif indent == 4 and section_l0 and section_l1:
                parent = result.get(section_l0)
                if isinstance(parent, dict):
                    sub = parent.get(section_l1)
                    if isinstance(sub, dict):
                        sub[key] = val
        return result


def _fmt_economics(econ: dict) -> str:
    tiers = econ.get("tiers")
    if isinstance(tiers, dict):
        parts = []
        for label, key in (("5u", "qty_5"), ("50u", "qty_50"), ("500u", "qty_500")):
            tier = tiers.get(key)
            if isinstance(tier, dict) and "landed_cogs_eur" in tier:
                margin = tier.get("gross_margin_pct")
                m_str = f" ({margin}% GM)" if margin is not None else ""
                parts.append(f"{label}: EUR {tier['landed_cogs_eur']}{m_str}")
        if parts:
            target = econ.get("target_retail_ex_vat_eur")
            t_str = f" | Target ex-VAT: EUR {target}" if target is not None else ""
            return " | ".join(parts) + t_str
    return "see product/economics.yaml"


def main() -> int:
    try:
        sys.stdin.read()
    except Exception:
        pass

    root = _project_dir()
    state_path = root / "product" / "state.yaml"
    if not state_path.is_file():
        # Opened in a folder that holds several projects.
        inner = sorted(root.glob("*/product/state.yaml"))
        if not inner:
            return 0
        lines = [f"[Hardware Product OS] {len(inner)} hardware projects in this folder:"]
        lines += [f"  - {p.parent.parent.name}: {_load_yaml(p).get('stage', 'UNKNOWN')}" for p in inner]
        return _emit(lines + _charter())

    state = _load_yaml(state_path)
    econ_path = root / "product" / "economics.yaml"
    econ = _load_yaml(econ_path) if econ_path.is_file() else {}

    name = state.get("product_name", root.name)
    stage = state.get("stage", "UNKNOWN")
    priority = state.get("portfolio_priority", "?")
    units_built = state.get("physical_units_built", 0)
    units_sold = state.get("units_sold", 0)
    next_action = state.get("next_action", "Run /hardware-product-os:product-pulse")

    blockers = state.get("open_blockers", [])
    if isinstance(blockers, list):
        blocker_lines = [f"  - {b}" for b in blockers[:3]]
    else:
        blocker_lines = []

    lines = [
        f"[Hardware Product OS] {name} | Priority #{priority} | Stage: {stage}",
        f"Physical proof: {units_built} units built, {units_sold} sold.",
        f"Economics: {_fmt_economics(econ)}",
        f"Next highest-leverage action: {next_action}",
    ]
    if blocker_lines:
        lines.append("Top blockers:")
        lines.extend(blocker_lines)
    if str(units_built) == "0":
        lines.append(
            "Reminder: 0 physical units validated. Avoid digital-twin polish unless fixing a gate FAIL."
        )

    return _emit(lines + _charter())


if __name__ == "__main__":
    raise SystemExit(main())
