#!/usr/bin/env python3
"""Proof that a board was placed and checked before it was routed.

`route_board.py` writes `<board>.placement.json` next to the stored layout. It
holds a fingerprint of every part position and pad net, so it stops matching as
soon as a part moves or the circuit changes. The routing hook and
`check_project.py` read it.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jlc_cpl_audit import parse_kicad_pcb_footprints  # noqa: E402

LAYOUT_PY = "hardware/scripts/layout.py"

# How each project fills an empty board, recognised by the file name of its own placer.
#   full   commands that place a board that has no stored layout
#   parts  command that places only {refs} on a stored layout; None: not supported
#   finish Python that turns two-pin parts whose wires cross; `board` and `plan` are given.
#          None: the project has no such step that works on its own
#   trial  arguments of `layout.py <board> route` for one short attempt
# `layout.py <board> sync` runs after either and stores the result.
RECIPES = {
    "hardware/scripts/placer.py": {"full": [], "parts": "", "trial": "60",  # sync itself calls the placer
                                    "finish": "import placer; placer.uncross_and_align_passives(board, plan)"},
    "hardware/scripts/resolve_overlaps.py": {
        "full": ["autoplace --write --all"], "parts": "autoplace --write {refs}", "trial": "1", "finish": None},
    "hardware/scripts/place_cpsat.py": {"full": ["autoplace"], "parts": None, "trial": "60 1", "finish": None},
    # Only KiCadRoutingTools places here, starting from a stored board that holds every part.
    "hardware/scripts/routing.py": {"full": [], "parts": None, "trial": "150", "finish": None},
}
# A project with layout.py but no placer: its stored placement can be checked, recorded and routed, not made.
NO_PLACER = {"full": None, "parts": None, "trial": None, "finish": None}


def recipe(project: Path) -> dict | None:
    """The placer commands of a project, or None if it does not use the shared layout.py flow."""
    if not (project / LAYOUT_PY).is_file():
        return None
    return next((r for placer, r in RECIPES.items() if (project / placer).is_file()), NO_PLACER)


def active_variant(project: Path) -> str:
    state = project / "product" / "state.yaml"
    m = state.is_file() and re.search(r"^active_variant:\s*[\"']?([^\"'#\s]+)", state.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else ""


def plan_path(project: Path, variant: str, board: str) -> Path:
    return project / "hardware/circuits/variants" / variant / f"layout_{board}.yaml"


def lists_reserved_areas(plan: Path) -> bool:
    """True if the plan has `keepouts:` or `placement: keepouts:`. Without it the placer would fill reserved areas."""
    if not plan.is_file():
        return False
    section = ""
    for line in plan.read_text(encoding="utf-8").splitlines():
        if m := re.match(r"( *)([\w-]+):", line):
            if not m.group(1):
                section = m.group(2)
            if m.group(2) == "keepouts" and (not m.group(1) or section == "placement"):
                return True
    return False


def layout_path(project: Path, variant: str, board: str) -> Path:
    return project / "hardware" / "layout" / variant / board / f"{board}.kicad_pcb"


def record_path(pcb: Path) -> Path:
    return pcb.with_suffix(".placement.json")


def fingerprint(pcb: Path) -> str:
    rows = []
    for ref, fp in parse_kicad_pcb_footprints(pcb).items():
        pads = sorted((p.number, p.net) for p in fp.pads)
        rows.append([ref, fp.layer, round(fp.x, 3), round(fp.y, 3), round(fp.rot % 360, 2) % 360, pads])
    if not rows:
        raise ValueError(f"no parts in {pcb.name}")
    return hashlib.sha256(json.dumps(sorted(rows)).encode()).hexdigest()


def write(pcb: Path, basis: str) -> Path:
    out = record_path(pcb)
    out.write_text(json.dumps({"basis": basis, "fingerprint": fingerprint(pcb)}, indent=2) + "\n", encoding="utf-8")
    return out


def problem(pcb: Path, layout: Path) -> str | None:
    """Why `pcb` is not proven to be the placement recorded for `layout`; None if it is."""
    path = record_path(layout)
    if not path.is_file():
        return "no placement record"
    try:
        recorded = json.loads(path.read_text(encoding="utf-8"))["fingerprint"]
    except (ValueError, KeyError, TypeError):
        return "unreadable placement record"
    return None if recorded == fingerprint(pcb) else "a part moved or the circuit changed after the placement was recorded"
