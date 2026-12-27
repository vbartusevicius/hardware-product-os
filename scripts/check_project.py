#!/usr/bin/env python3
"""Check every released board of one or more hardware projects with one command.

Finds the release packs itself and runs the JLCPCB part/placement audit, the
schematic ERC and the panel audit on each board. Reads only; changes nothing.

Usage:
    python3 check_project.py [project ...] [--all-variants] [--json]

A folder that is not a project but holds projects (`*/product/state.yaml`) is
expanded to all of them. Exit codes: 0 PASS, 1 FAIL, 2 usage error, 3 NOT CHECKED.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import jlc_cpl_audit  # noqa: E402
import panel_audit  # noqa: E402
import schematic_erc_audit  # noqa: E402
import validate_product_repo  # noqa: E402

PASS, FAIL, NOT_CHECKED, NA = "PASS", "FAIL", "NOT CHECKED", "-"
SKIP_DIRS = {".git", "node_modules", ".pio", ".venv", "venv", "__pycache__"}
BOM_RE = re.compile(r"^(?P<stem>.+)_bom_jlc\.csv$")


def _walk(root: Path) -> list[Path]:
    files: list[Path] = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        files += [Path(folder) / n for n in sorted(names)]
    return files


def _worst(results: list[str]) -> str:
    for verdict in (FAIL, NOT_CHECKED, PASS):
        if verdict in results:
            return verdict
    return NOT_CHECKED


def _active_variant(repo: Path) -> str:
    state = repo / "product" / "state.yaml"
    if state.is_file():
        m = re.search(r"^active_variant:\s*[\"']?([^\"'#\s]+)", state.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1)
    return ""


def _release_pcb(bom: Path, stem: str) -> Path | None:
    for folder in (bom.parent, bom.parent.parent):
        exact = folder / f"{stem}.kicad_pcb"
        if exact.is_file():
            return exact
    for folder in (bom.parent, bom.parent.parent):
        found = sorted(folder.glob("*.kicad_pcb"))
        if len(found) == 1:
            return found[0]
    return None


def _check_jlc(pcb: Path | None, bom: Path, stem: str) -> dict:
    cpl = bom.with_name(f"{stem}_cpl_jlc.csv")
    if pcb is None or not cpl.is_file():
        missing = ".kicad_pcb" if pcb is None else cpl.name
        return {"verdict": NOT_CHECKED, "notes": [f"release has no matching {missing}"], "unverified": []}
    r = jlc_cpl_audit.audit_jlc_release(pcb, bom, cpl)
    notes = [f"{f['ref']} ({f['check']}): {f['detail']}" for f in r["findings"] if f["severity"] == FAIL]
    return {
        "verdict": r["verdict"] if r["verdict"] in (PASS, FAIL) else NOT_CHECKED,
        "coverage": f"{r['checked_parts']}/{r['total_parts']}",
        "notes": notes,
        "unverified": r["not_checked"],
    }


def _check_erc(nets: list[Path], stem: str, variant: str, bom: Path) -> dict:
    named = [n for n in nets if n.stem == stem]
    same = [n for n in named if variant and variant in n.parts]
    candidates = same or ([] if variant and any(re.fullmatch(r"v\d+", p) for n in named for p in n.parts) else named)
    if not candidates:
        return {"verdict": NOT_CHECKED, "notes": [f"no {stem}.net found, so the schematic rules did not run"]}
    net = max(candidates, key=lambda p: p.stat().st_mtime)
    comps, _ = schematic_erc_audit.parse_kicad_netlist(net)
    parts, _ = jlc_cpl_audit._load_bom(bom)
    absent = sorted(set(parts) - set(comps))
    if absent:
        return {"verdict": NOT_CHECKED, "notes": [f"{net.name} does not match the released BOM (missing {', '.join(absent[:5])}); rebuild it"]}
    findings = schematic_erc_audit.audit_netlist(net)
    levels = {f.severity for f in findings}
    verdict = FAIL if FAIL in levels else NOT_CHECKED if NOT_CHECKED in levels else PASS
    return {"verdict": verdict, "notes": [f"{f.subject} ({f.code}): {f.detail}" for f in findings]}


def _check_panel(pcb: Path | None) -> dict:
    if pcb is None:
        return {"verdict": NOT_CHECKED, "notes": ["release has no matching .kicad_pcb"]}
    status, lines, _ = panel_audit.audit(pcb)
    if status == "NOT APPLICABLE":
        return {"verdict": NOT_CHECKED, "notes": ["no mouse-bite holes found; a V-cut panel needs a manual check"]}
    notes = [ln for ln in lines if "FAIL" in ln or "WARN" in ln]
    return {"verdict": FAIL if status == FAIL else PASS, "notes": [n for n in notes if not n.startswith("STATUS")]}


def _guard(check, *args) -> dict:
    """An audit that cannot read its input has not checked anything."""
    try:
        return check(*args)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        return {"verdict": NOT_CHECKED, "notes": [f"could not be read: {type(exc).__name__}: {exc}"]}


def check_project(repo: Path, all_variants: bool = False) -> dict:
    files = _walk(repo)
    rel = {f: f.relative_to(repo).as_posix() for f in files}
    boms = [f for f in files if BOM_RE.match(f.name)]
    released = [f for f in boms if rel[f].startswith("hardware/releases/")]
    boms = released or boms

    variant = _active_variant(repo)
    skipped: list[str] = []
    if variant and not all_variants and any(variant in f.parts for f in boms):
        skipped = [rel[f.parent] if f.parent in rel else f.parent.relative_to(repo).as_posix() for f in boms if variant not in f.parts]
        boms = [f for f in boms if variant in f.parts]

    nets = [f for f in files if f.suffix == ".net"]
    boards = []
    for bom in boms:
        stem = BOM_RE.match(bom.name)["stem"]
        folder = bom.parent.relative_to(repo).as_posix()
        board_variant = next((p for p in bom.relative_to(repo).parts if re.fullmatch(r"v\d+", p)), "")
        pcb = _release_pcb(bom, stem)
        is_panel = "panel" in stem.lower() or bom.parent.name.lower() == "panel"
        jlc = _guard(_check_jlc, pcb, bom, stem)
        # A panel repeats boards that have their own schematic check.
        erc = {"verdict": NA, "notes": []} if is_panel else _guard(_check_erc, nets, stem, board_variant, bom)
        panel = _guard(_check_panel, pcb) if is_panel else {"verdict": NA, "notes": []}
        boards.append({
            "board": stem, "release": folder, "parts": jlc, "schematic": erc, "panel": panel,
            "verdict": _worst([c["verdict"] for c in (jlc, erc, panel)]),
        })

    seen = {b["board"] for b in boards}
    unreleased = sorted({
        f.stem for f in files
        if f.suffix == ".kicad_pcb" and f.stem not in seen
        and (rel[f].startswith("hardware/layout/") or (rel[f].startswith("build/pcb/") and f.parent.name == f.stem))
        and not (variant and not all_variants and re.search(r"/v\d+/", rel[f]) and variant not in f.parts)
    })

    step_dirs = sorted({f.parent.relative_to(repo).as_posix() for f in files if f.suffix.lower() == ".step"})
    step_dirs = [d for d in step_dirs if d.startswith(("hardware/releases/", "build/mechanical/", "mechanical/build"))
                 and (d.split("/")[-1] not in seen)]
    if any(d.startswith("hardware/releases/") for d in step_dirs):
        step_dirs = [d for d in step_dirs if d.startswith("hardware/releases/")]
    if variant and not all_variants and any(variant in d.split("/") for d in step_dirs):
        step_dirs = [d for d in step_dirs if variant in d.split("/")]

    verdicts = [b["verdict"] for b in boards] + ([NOT_CHECKED] if unreleased else [])
    return {
        "project": repo.name, "path": str(repo), "variant": variant, "verdict": _worst(verdicts), "boards": boards,
        "boards_without_release": unreleased, "skipped_variants": skipped, "step_dirs_not_run": step_dirs,
        "ledger_errors": [e.split(": ", 1)[-1] for e in validate_product_repo.validate_repo(repo)],
    }


def expand(paths: list[Path]) -> list[Path]:
    repos: list[Path] = []
    for path in paths:
        if not path.is_dir():
            raise ValueError(f"not a folder: {path}")
        inner = [] if (path / "product" / "state.yaml").is_file() else sorted(path.glob("*/product/state.yaml"))
        repos += [p.parent.parent for p in inner] or [path]
    return repos


def _short(text: str, limit: int = 220) -> str:
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ... (--json shows all)"


def render(result: dict) -> str:
    out = [f"## {result['project']}: {result['verdict']}", ""]
    if result["boards"]:
        out += ["| Board | Parts & placement | Schematic rules | Panel | Result |", "| --- | --- | --- | --- | --- |"]
        for b in result["boards"]:
            cov = b["parts"].get("coverage")
            out.append(f"| {b['board']} | {b['parts']['verdict']}{f' ({cov})' if cov else ''} | {b['schematic']['verdict']} "
                       f"| {b['panel']['verdict']} | **{b['verdict']}** |")
        out.append("")
    else:
        out += ["No release pack (`*_bom_jlc.csv`) found, so no board was checked.", ""]

    unverified: dict[str, str] = {}
    for b in result["boards"]:
        for area in ("parts", "schematic", "panel"):
            out += [f"- {b['board']} [{area} {b[area]['verdict']}] {_short(n)}" for n in b[area]["notes"]]
        for u in b["parts"].get("unverified", []):
            out.append(f"- {b['board']} [part NOT CHECKED] {','.join(u['refs'])} {u['lcsc'] or '(no LCSC number)'} {u['comment']}: "
                       f"no reference for {', '.join(u['missing'])}")
            if u["lcsc"]:
                unverified[u["lcsc"]] = u["comment"]
    if unverified:
        out.append(f"- Verify these parts once in the library (`parts/README.md`): {', '.join(sorted(unverified))}")
    if result["boards_without_release"]:
        out.append(f"- Boards without a release pack, NOT CHECKED: {', '.join(result['boards_without_release'])}")
    if result["skipped_variants"]:
        out.append(f"- Older variants skipped (use --all-variants): {', '.join(sorted(result['skipped_variants']))}")
    if result["step_dirs_not_run"]:
        out.append(f"- 3D parts not run here (needs the project's CAD container): {', '.join(result['step_dirs_not_run'])}")
    for err in result["ledger_errors"]:
        out.append(f"- product/*.yaml: {err}")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check every released board of one or more hardware projects")
    ap.add_argument("projects", nargs="*", type=Path, default=[Path(".")], help="project folders, or a folder holding projects")
    ap.add_argument("--all-variants", action="store_true", help="also check releases other than active_variant")
    ap.add_argument("--json", action="store_true", dest="as_json")
    args = ap.parse_args(argv)
    try:
        repos = expand([p.resolve() for p in args.projects])
    except ValueError as exc:
        print(f"CHECK ERROR: {exc}", file=sys.stderr)
        return 2

    results = [check_project(r, args.all_variants) for r in repos]
    if args.as_json:
        print(json.dumps(results, indent=2))
    else:
        if len(results) > 1:
            print("| Project | Result | Boards PASS / FAIL / NOT CHECKED |\n| --- | --- | --- |")
            for r in results:
                v = [b["verdict"] for b in r["boards"]]
                print(f"| {r['project']} | **{r['verdict']}** | {v.count(PASS)} / {v.count(FAIL)} / {v.count(NOT_CHECKED) + len(r['boards_without_release'])} |")
            print()
        print("\n".join(render(r) for r in results))
        print("PASS covers part pads, rotation, placement and the listed schematic rules. "
              "It does not prove that every net reaches the right pin, or that ratings are sufficient.")
    return {PASS: 0, FAIL: 1}.get(_worst([r["verdict"] for r in results]), 3)


if __name__ == "__main__":
    raise SystemExit(main())
