#!/usr/bin/env python3
"""Place and route one board in the only correct order.

    netlist -> schematic rules -> KiCadRoutingTools places the board many times
            -> each promising placement is checked and routed with fastroute, the best is kept
            -> record -> silkscreen -> final DRC

Usage:
    python3 route_board.py <project> <board> [--variant v2] [--replace | --record] [--place-only]

- No stored layout: every part is placed, then the board is routed.
- Stored layout: positions are kept, only new parts are placed (by the project's own placer), then it is routed again.
- `--replace`: place every unlocked part again. The old layout is saved in hardware/build/.
- A plan without a `keepouts` list is placed by the project's own placer, because KiCadRoutingTools
  would fill the reserved areas that only that placer knows.
- `--record`: change nothing; check the stored placement and record it.

Every step must pass before the next one starts. Tools run in the project's `eda` container,
KiCadRoutingTools in the shared image PLACER_IMAGE.
Exit codes: 0 done, 1 a step failed, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import board_audit  # noqa: E402
import decoupling_audit  # noqa: E402
import drun  # noqa: E402
import placement_record  # noqa: E402
import schematic_erc_audit  # noqa: E402
from jlc_cpl_audit import parse_kicad_pcb_footprints  # noqa: E402

LAYOUT_PY = placement_record.LAYOUT_PY
# Has `place-board`: https://github.com/vbartusevicius/hardware-toolchains
PLACER_IMAGE = os.environ.get("PLACER_IMAGE", "valentas/hardware-eda:2026.12.30.1224@sha256:4659d09a0cff742e2020000f26d06af6802268174bd23a348efa43c7e33a22be")
PLACEMENTS, TRIALS = 12, 6
FINISH = ("python3 -c 'import sys; sys.path.insert(0, \"hardware/scripts\"); import layout, pcbnew; "
          "path = str(layout.stored_board_path(\"{board}\")); board = pcbnew.LoadBoard(path); "
          "plan = layout.load_plan(\"{board}\"); {step}; board.Save(path)'")


class StepFailed(Exception):
    pass


class Effort(NamedTuple):
    placements: int
    trials: int  # how many of them are routed; 0 keeps the best one unrouted


def eda(project: Path, variant: str, command: str) -> None:
    """Run one command in the project's eda container; its output goes straight to the terminal."""
    compose = drun.find_compose(project)
    command = f"HARDWARE_VARIANT={variant} {command}"
    docker = drun.build_docker_cmd(compose, drun.parse_compose(compose), "eda", [command])
    print(f"  $ {command}", flush=True)
    if subprocess.run(docker, cwd=project, check=False).returncode:
        raise StepFailed(f"command failed: {command}")


def place_board(project: Path, *args: object) -> None:
    """Run `place-board` of the shared image on the project."""
    command = "place-board " + " ".join(str(a.relative_to(project)) if isinstance(a, Path) else str(a) for a in args)
    print(f"  $ {command}", flush=True)
    user = ["--user", f"{os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []
    if subprocess.run(["docker", "run", "--rm", *user, "-v", f"{project}:/work", PLACER_IMAGE, command], check=False).returncode:
        raise StepFailed(f"command failed: {command}")


def copper(pcb: Path) -> tuple[int, float]:
    """Number of vias and track length in mm."""
    text = pcb.read_text(encoding="utf-8")
    ends = re.findall(r"\(segment\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\)", text)
    length = sum(math.dist((float(a), float(b)), (float(c), float(d))) for a, b, c, d in ends)
    return len(re.findall(r"\(via\s", text)), round(length, 1)


def placement_problems(pcb: Path, netlist_refs: set[str]) -> list[str]:
    """Faults that make routing pointless. Overlaps are left to KiCad's DRC."""
    parts = parse_kicad_pcb_footprints(pcb)
    problems = []
    if missing := sorted(netlist_refs - set(parts)):
        problems.append(f"in the netlist but not on the board: {', '.join(missing)}")
    spots: dict[tuple, list[str]] = {}
    for ref in sorted(netlist_refs & set(parts)):
        fp = parts[ref]
        spots.setdefault((fp.layer, round(fp.x, 2), round(fp.y, 2)), []).append(ref)
    problems += [f"stacked on one spot: {', '.join(refs)}" for refs in spots.values() if len(refs) > 1]
    return problems


def drc(project: Path, variant: str, pcb: Path, build: Path, name: str) -> dict:
    report = build / f"{name}.json"
    shared = report.relative_to(project)
    # Deleted in the container: after a delete on the host, Docker's file sharing can lose the new file.
    eda(project, variant, f"rm -f {shared} && kicad-cli pcb drc --format json --severity-error "
        f"--output {shared} {pcb.relative_to(project)} >/dev/null")
    return json.loads(report.read_text(encoding="utf-8"))


def describe(violations: list[dict]) -> str:
    lines = [f"{v['type']}: " + " / ".join(i.get("description", "") for i in v.get("items", [])) for v in violations[:10]]
    return "\n    ".join(lines + ([f"... and {len(violations) - 10} more"] if len(violations) > 10 else []))


def check_placement(project: Path, variant: str, pcb: Path, build: Path, refs: set[str]) -> list[str]:
    problems = placement_problems(pcb, refs)
    report = drc(project, variant, pcb, build, "placement_drc")
    overlaps = [v for v in report["violations"] if v["type"] == "courtyards_overlap"]
    if overlaps:
        problems.append(f"parts overlap:\n    {describe(overlaps)}")
    parts = parse_kicad_pcb_footprints(pcb)
    net = build / f"{pcb.stem}.net"
    plan = placement_record.plan_path(project, variant, pcb.stem)
    found = [*(board_audit.netlist_parity(parts, net) if net.is_file() else []), *board_audit.two_pin_parts(parts),
             *board_audit.upside_down(parts),
             *decoupling_audit.planned_distances(parts, plan.read_text(encoding="utf-8") if plan.is_file() else "")]
    for f in found:
        if f.severity != board_audit.FAIL:
            print(f"  {f.severity} {f.check}: {f.detail}")
    return problems + [f"{f.check}: {f.detail}" for f in found if f.severity == board_audit.FAIL and f.check != "parts_missing"]


def best_of_many(project: Path, variant: str, board: str, pcb: Path, build: Path, refs: set[str], recipe: dict,
                 effort: Effort) -> tuple[str, bool]:
    """Replace the placement of a complete board by the best of many. Returns the basis and whether it is routed."""
    out = build / "placer"
    place_board(project, pcb, out, "--plan", placement_record.plan_path(project, variant, board),
                "--parts", build / "parts.json", "--seeds", effort.placements, "--keep", max(effort.trials, 1))
    names = json.loads((out / "candidates.json").read_text(encoding="utf-8"))["candidates"]
    layout = f"python3 {LAYOUT_PY} {board}"
    results = []
    for name in names:
        place_board(project, "apply", out / name, pcb)
        try:
            if recipe["finish"]:
                eda(project, variant, FINISH.format(board=board, step=recipe["finish"]))
            eda(project, variant, f"{layout} sync")
            if problems := check_placement(project, variant, pcb, build, refs):
                raise StepFailed("; ".join(problems))
            if not effort.trials:
                return f"KiCadRoutingTools placed all parts, {name} by lowest cost", False
            try:
                eda(project, variant, f"{layout} route {recipe['trial']}")
            except StepFailed:
                pass  # an unfinished route also exits with an error; the DRC below decides
            report = drc(project, variant, pcb, build, "trial_drc")
        except StepFailed as exc:
            print(f"  {name}: not usable: {exc}")
            continue
        faults = len(report["violations"]) + len(report["unconnected_items"])
        before = json.loads((build / "placement_drc.json").read_text(encoding="utf-8"))["unconnected_items"]
        if before and len(report["unconnected_items"]) >= len(before):
            print(f"  {name}: not usable: the router connected nothing")
            continue
        vias, length = copper(pcb)
        kept = out / f"routed_{name}"
        shutil.copy2(pcb, kept)
        results.append((faults, vias, length, kept))
        print(f"  {name}: {len(report['unconnected_items'])} unrouted, {len(report['violations'])} DRC errors, "
              f"{vias} vias, {length:.0f} mm", flush=True)
    if not results:
        raise StepFailed("none of the placements could be used")
    faults, vias, length, kept = min(results)
    shutil.copy2(kept, pcb)
    print(f"  kept {kept.name.removeprefix('routed_')}")
    return (f"KiCadRoutingTools placed all parts, best of {len(results)} routed placements", not faults)


def place(project: Path, variant: str, board: str, pcb: Path, build: Path, refs: set[str], recipe: dict, replace: bool,
          effort: Effort) -> tuple[str, bool]:
    """Place the parts that need it and store the board. Returns the basis for the record and whether it is routed."""
    layout = f"python3 {LAYOUT_PY} {board}"
    if pcb.is_file() and not replace:
        new = sorted(refs - set(parse_kicad_pcb_footprints(pcb)))
        if new and recipe["parts"] is None:
            again = "Place them in the stored layout first" if recipe["full"] is None else "Use --replace to place the whole board again"
            raise StepFailed(f"this project cannot place single parts; new: {', '.join(new)}. {again}")
        if new and recipe["parts"]:
            eda(project, variant, f"{layout} {recipe['parts'].format(refs=' '.join(new))}")
        eda(project, variant, f"{layout} sync")
        return (f"kept, the project's placer placed {', '.join(new)}" if new else "kept"), False

    # The placer may also rewrite the positions in the board's plan, so both can be put back.
    plan = placement_record.plan_path(project, variant, board)
    many = placement_record.lists_reserved_areas(plan)
    if not many:
        print(f"  {plan.name} has no `keepouts` list, so the project's own placer is used. To use KiCadRoutingTools, "
              "list every reserved area there: posts, clips, antennas, labels")
    backup = build / "before_replace"
    saved = [f for f in (pcb, plan) if f.is_file()]
    backup.mkdir(parents=True, exist_ok=True)
    for f in saved:
        shutil.copy2(f, backup / f.name)
    try:
        # KiCadRoutingTools starts from a complete board. A stored one is enough, unless it misses parts.
        if not many or not pcb.is_file() or refs - set(parse_kicad_pcb_footprints(pcb)):
            pcb.unlink(missing_ok=True)
            for command in recipe["full"]:
                eda(project, variant, f"{layout} {command}")
        eda(project, variant, f"{layout} sync")
        result = "the project's placer placed all parts", False
        if many:
            result = best_of_many(project, variant, board, pcb, build, refs, recipe, effort)
    except BaseException:
        for f in saved:
            shutil.copy2(backup / f.name, f)
        raise
    if pcb in saved:
        print(f"  old layout saved in {backup.relative_to(project)}")
    return result


def run(project: Path, board: str, variant: str, *, replace: bool, record_only: bool, place_only: bool,
        placements: int = PLACEMENTS) -> None:
    recipe = placement_record.recipe(project)
    if recipe is None:
        raise ValueError(f"{project.name} has no {LAYOUT_PY}; use its own board build script")
    pcb = placement_record.layout_path(project, variant, board)
    if recipe["full"] is None and (replace or not pcb.is_file()):
        raise ValueError(f"{project.name} has no known placer, so only a stored placement can be recorded or routed")
    build = project / "hardware" / "build" / variant / board
    net = build / f"{board}.net"
    if record_only and not pcb.is_file():
        raise ValueError(f"no stored layout: {pcb.relative_to(project)}")

    print("1. Netlist", flush=True)
    eda(project, variant, "python3 hardware/scripts/gen_circuits.py >/dev/null")
    if not net.is_file():
        raise ValueError(f"gen_circuits.py made no {net.relative_to(project)}; is '{board}' a board of variant '{variant}'?")

    print("2. Schematic rules", flush=True)
    findings = schematic_erc_audit.audit_netlist(net)
    for f in findings:
        print(f"  {f.severity} {f.subject} ({f.code}): {f.detail}")
    if any(f.severity == "FAIL" for f in findings) and not record_only:
        raise StepFailed("fix the schematic before placing parts")
    # Power symbols and flags (#PWR1, #FLG1) are never on the board.
    refs = {r for r in schematic_erc_audit.parse_kicad_netlist(net)[0] if not r.startswith("#")}

    basis, routed = "kept", False
    if not record_only:
        print("3. Placement", flush=True)
        basis, routed = place(project, variant, board, pcb, build, refs, recipe, replace,
                              Effort(placements, 0 if place_only else TRIALS))

    print("4. Placement check", flush=True)
    if problems := check_placement(project, variant, pcb, build, refs):
        placement_record.record_path(pcb).unlink(missing_ok=True)
        raise StepFailed("placement is not ready to route\n  - " + "\n  - ".join(problems))
    print(f"  {len(refs)} parts, {basis}; recorded in {placement_record.write(pcb, basis).relative_to(project)}")
    if record_only or place_only:
        return

    print("5. Routing", flush=True)
    if routed:
        print("  already routed while the placements were compared")
    else:
        eda(project, variant, f"python3 {LAYOUT_PY} {board} route")
    eda(project, variant, f"python3 {LAYOUT_PY} {board} tidy-silk")

    print("6. Final check", flush=True)
    report = drc(project, variant, pcb, build, "final_drc")
    if report["violations"] or report["unconnected_items"]:
        raise StepFailed(f"{len(report['violations'])} DRC errors, {len(report['unconnected_items'])} unrouted\n    "
                         + describe(report["violations"] + report["unconnected_items"]))
    if why := placement_record.problem(pcb, pcb):
        raise StepFailed(f"routing changed the placement: {why}")
    print("  0 DRC errors, 0 unrouted")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Place, check and route one board")
    ap.add_argument("project", type=Path)
    ap.add_argument("board")
    ap.add_argument("--variant", help="default: active_variant in product/state.yaml")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--replace", action="store_true", help="place every unlocked part again")
    mode.add_argument("--record", action="store_true", help="only check and record the stored placement")
    ap.add_argument("--place-only", action="store_true", help="stop before routing")
    ap.add_argument("--placements", type=int, default=PLACEMENTS,
                    help=f"how many placements to try (default {PLACEMENTS}); more when few keep the plan's distances")
    args = ap.parse_args(argv)
    project = args.project.resolve()
    variant = args.variant or placement_record.active_variant(project)
    try:
        if not variant:
            raise ValueError("no active_variant in product/state.yaml; give --variant")
        run(project, args.board, variant, replace=args.replace, record_only=args.record, place_only=args.place_only,
            placements=args.placements)
    except StepFailed as exc:
        print(f"STOPPED: {exc}", file=sys.stderr)
        return 1
    except (ValueError, OSError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
