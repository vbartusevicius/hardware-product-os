#!/usr/bin/env python3
"""Check every released board of one or more hardware projects with one command.

Finds the release packs itself and runs the JLCPCB part/placement audit, the
schematic ERC, the board audit (netlist, stored layout, DRC report, links between
boards) and the panel audit on each board. Reads only; changes nothing.

Usage:
    python3 check_project.py [project ...] [--live] [--all-variants] [--json]

A folder that is not a project but holds projects (`*/product/state.yaml`) is
expanded to all of them. Exit codes: 0 PASS, 1 FAIL, 2 usage error, 3 NOT CHECKED.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import board_audit  # noqa: E402
import fitting_audit  # noqa: E402
import jlc_cpl_audit  # noqa: E402
import panel_audit  # noqa: E402
import placement_record  # noqa: E402
import route_board  # noqa: E402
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


def _release_pcb(bom: Path, stem: str) -> Path | None:
    for folder in (bom.parent, bom.parent.parent):
        # Some build scripts keep the unrouted board under the plain name next to the routed one.
        for name in (f"{stem}-routed", stem):
            if (exact := folder / f"{name}.kicad_pcb").is_file():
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


def _find_netlist(nets: list[Path], stem: str, variant: str, bom: Path) -> tuple[Path | None, str]:
    """The newest netlist of this board, or the reason why there is none to use."""
    named = [n for n in nets if n.stem == stem]
    same = [n for n in named if variant and variant in n.parts]
    candidates = same or ([] if variant and any(re.fullmatch(r"v\d+", p) for n in named for p in n.parts) else named)
    if not candidates:
        return None, f"no {stem}.net found, so the schematic rules did not run"
    net = max(candidates, key=lambda p: p.stat().st_mtime)
    comps, _ = schematic_erc_audit.parse_kicad_netlist(net)
    parts, _ = jlc_cpl_audit._load_bom(bom)
    absent = sorted(set(parts) - set(comps))
    if absent:
        return None, f"{net.name} does not match the released BOM (missing {', '.join(absent[:5])}); rebuild it"
    return net, ""


def _check_erc(nets: list[Path], stem: str, variant: str, bom: Path) -> dict:
    net, why = _find_netlist(nets, stem, variant, bom)
    if net is None:
        return {"verdict": NOT_CHECKED, "notes": [why]}
    findings = schematic_erc_audit.audit_netlist(net)
    levels = {f.severity for f in findings}
    verdict = FAIL if FAIL in levels else NOT_CHECKED if NOT_CHECKED in levels else PASS
    return {"verdict": verdict, "notes": [f"{f.subject} ({f.code}): {f.detail}" for f in findings]}


def _board_result(findings: list[board_audit.Finding]) -> dict:
    levels = {f.severity for f in findings}
    verdict = FAIL if FAIL in levels else NOT_CHECKED if NOT_CHECKED in levels else PASS
    return {"verdict": verdict, "notes": [f"{'' if f.severity == verdict else f.severity + ' '}{f.check}: {f.detail}" for f in findings]}


def _check_board(pcb: Path | None, bom: Path, stem: str, nets: list[Path], variant: str, layout: Path, report: dict | None) -> dict:
    if pcb is None:
        return {"verdict": NOT_CHECKED, "notes": ["release has no matching .kicad_pcb"]}
    return _board_result(board_audit.audit(pcb, bom, stem, _find_netlist(nets, stem, variant, bom)[0], layout, report))


def _check_panel_board(pcb: Path | None, bom: Path, stem: str, boards: dict[str, tuple[Path, Path]], report: dict | None) -> dict:
    if pcb is None:
        return {"verdict": NOT_CHECKED, "notes": ["release has no matching .kicad_pcb"]}
    return _board_result([*board_audit.panel_matches_boards(pcb, bom.with_name(f"{stem}_cpl_jlc.csv"), boards),
                          *board_audit.drc(pcb, report)])


def _check_fitting(pcb: Path | None, bom: Path, stem: str, axes: dict[str, dict[str, str]], plan: Path, documents: list[board_audit.Finding]) -> dict:
    cpl = bom.with_name(f"{stem}_cpl_jlc.csv")
    if pcb is None or not cpl.is_file():
        return {"verdict": NOT_CHECKED, "notes": ["release has no matching .kicad_pcb or CPL"]}
    return _board_result([*fitting_audit.audit(pcb, bom, cpl, stem, axes, plan), *documents])


def _check_panel(pcb: Path | None, bom: Path, stem: str) -> dict:
    if pcb is None:
        return {"verdict": NOT_CHECKED, "notes": ["release has no matching .kicad_pcb"]}
    status, lines, _ = panel_audit.audit(pcb, set(jlc_cpl_audit._load_cpl(bom.with_name(f"{stem}_cpl_jlc.csv"))))
    if status == "NOT APPLICABLE":
        return {"verdict": NOT_CHECKED, "notes": ["no mouse-bite holes found; a V-cut panel needs a manual check"]}
    notes = [ln for ln in lines if "FAIL" in ln or "WARN" in ln]
    return {"verdict": FAIL if status == FAIL else PASS, "notes": [n for n in notes if not n.startswith("STATUS")]}


def _check_placement(repo: Path, pcb: Path | None, stem: str, variant: str) -> dict:
    """The released board must be the placement that route_board.py checked before routing."""
    if pcb is None:
        return {"verdict": NOT_CHECKED, "notes": ["release has no matching .kicad_pcb"]}
    why = placement_record.problem(pcb, placement_record.layout_path(repo, variant, stem))
    if why is None:
        return {"verdict": PASS, "notes": []}
    return {"verdict": NOT_CHECKED, "notes": [f"{why}; run /hardware-product-os:route-board (`--record` checks an existing placement)"]}


def _guard(check, *args) -> dict:
    """An audit that cannot read its input has not checked anything."""
    try:
        return check(*args)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        return {"verdict": NOT_CHECKED, "notes": [f"could not be read: {type(exc).__name__}: {exc}"]}


def _variant_of(repo: Path, path: Path) -> str:
    return next((p for p in path.relative_to(repo).parts if re.fullmatch(r"v\d+", p)), "")


def _is_panel(bom: Path, stem: str) -> bool:
    return "panel" in stem.lower() or bom.parent.name.lower() == "panel"


def _run_live(repo: Path, variant: str, boards: list[tuple[Path | None, Path]], image: str) -> dict[Path, dict]:
    """KiCad's DRC and the 3D measurement of every board, three boards at a time."""
    def one(item: tuple[Path | None, Path]) -> dict:
        pcb, bom = item
        stem = BOM_RE.match(bom.name)["stem"]
        plan = placement_record.plan_path(repo, _variant_of(repo, bom) or variant, stem)
        jobs = {"drc": lambda: board_audit.run_drc(pcb, image)}
        if not _is_panel(bom, stem):
            jobs["models"] = lambda: board_audit.run_3d(repo, pcb, plan, image)
        result: dict = {}
        for name, job in jobs.items():
            try:
                result[name] = job()
            except (OSError, ValueError) as exc:
                result[f"{name}_error"] = str(exc)
        return result

    boards = [b for b in boards if b[0] is not None]
    with ThreadPoolExecutor(3) as pool:
        return dict(zip((pcb for pcb, _ in boards), pool.map(one, boards)))


def _guard_links(repo: Path, variant: str, pcbs: dict[str, Path]) -> dict[str, dict]:
    try:
        found = board_audit.board_links(pcbs, board_audit.spec_links(repo, variant))
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        return {b: {"verdict": NOT_CHECKED, "notes": [f"links between boards could not be read: {exc}"]} for b in pcbs}
    return {b: _board_result(f) for b, f in found.items()}


def _guard_documents(repo: Path, pcbs: dict[str, Path]) -> dict[str, list[board_audit.Finding]]:
    try:
        return fitting_audit.document_pins(repo, pcbs)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        return {b: [board_audit.Finding(NOT_CHECKED, "document_pins", f"documents could not be read: {exc}")] for b in pcbs}


def check_project(repo: Path, all_variants: bool = False, image: str | None = None) -> dict:
    files = _walk(repo)
    rel = {f: f.relative_to(repo).as_posix() for f in files}
    boms = [f for f in files if BOM_RE.match(f.name)]
    released = [f for f in boms if rel[f].startswith("hardware/releases/")]
    boms = released or boms

    variant = placement_record.active_variant(repo)
    skipped: list[str] = []
    if variant and not all_variants and any(variant in f.parts for f in boms):
        skipped = [rel[f.parent] if f.parent in rel else f.parent.relative_to(repo).as_posix() for f in boms if variant not in f.parts]
        boms = [f for f in boms if variant in f.parts]

    nets = [f for f in files if f.suffix == ".net"]
    has_recipe = placement_record.recipe(repo) is not None
    boards = []
    # Boards of one release pack (same variant) belong together: links and panels compare them.
    packs: dict[str, dict[str, tuple[Path, Path]]] = {}
    for bom in boms:
        stem = BOM_RE.match(bom.name)["stem"]
        pcb = _release_pcb(bom, stem)
        if pcb is not None and not _is_panel(bom, stem):
            packs.setdefault(_variant_of(repo, bom), {})[stem] = (pcb, bom.with_name(f"{stem}_cpl_jlc.csv"))
    live = _run_live(repo, variant, [(_release_pcb(b, BOM_RE.match(b.name)["stem"]), b) for b in boms], image) if image else {}
    links = {v: _guard_links(repo, v or variant, {n: p for n, (p, _) in pack.items()}) for v, pack in packs.items()}
    # Documents describe the active variant, not older ones.
    documents = {v: _guard_documents(repo, {n: p for n, (p, _) in pack.items()}) for v, pack in packs.items() if v in ("", variant)}
    for bom in boms:
        stem = BOM_RE.match(bom.name)["stem"]
        folder = bom.parent.relative_to(repo).as_posix()
        board_variant = _variant_of(repo, bom)
        pcb = _release_pcb(bom, stem)
        is_panel = _is_panel(bom, stem)
        jlc = _guard(_check_jlc, pcb, bom, stem)
        # A panel repeats boards that have their own schematic check.
        erc = {"verdict": NA, "notes": []} if is_panel else _guard(_check_erc, nets, stem, board_variant, bom)
        fresh = live.get(pcb, {})
        report = fresh.get("drc")
        if is_panel:
            board = _guard(_check_panel_board, pcb, bom, stem, packs.get(board_variant, {}), report)
        else:
            layout = placement_record.layout_path(repo, board_variant or variant, stem)
            board = _guard(_check_board, pcb, bom, stem, nets, board_variant, layout, report)
            linked = links.get(board_variant, {}).get(stem)
            if linked:
                board = {"verdict": _worst([board["verdict"], linked["verdict"]]), "notes": board["notes"] + linked["notes"]}
        if "drc_error" in fresh:
            board = {"verdict": _worst([board["verdict"], NOT_CHECKED]), "notes": [*board["notes"], fresh["drc_error"]]}
        if is_panel or not image:
            models = {"verdict": NA, "notes": []}
        elif "models" in fresh:
            models = _guard(lambda: _board_result(board_audit.judge_3d(fresh["models"])))
        else:
            models = {"verdict": NOT_CHECKED, "notes": [fresh.get("models_error", "release has no matching .kicad_pcb")]}
        fitting = {"verdict": NA, "notes": []} if is_panel else _guard(
            _check_fitting, pcb, bom, stem, fitting_audit.spec_axes(repo, board_variant or variant),
            placement_record.plan_path(repo, board_variant or variant, stem), documents.get(board_variant, {}).get(stem, []))
        panel = _guard(_check_panel, pcb, bom, stem) if is_panel else {"verdict": NA, "notes": []}
        # Projects with their own board build script have no record to compare.
        placed = {"verdict": NA, "notes": []} if is_panel or not has_recipe else _guard(
            _check_placement, repo, pcb, stem, board_variant or variant)
        boards.append({
            "board": stem, "release": folder, "parts": jlc, "schematic": erc, "design": board, "fitting": fitting, "models": models, "placement": placed, "panel": panel,
            "verdict": _worst([c["verdict"] for c in (jlc, erc, board, fitting, models, placed, panel)]),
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
        out += ["| Board | Parts & rotation | Schematic rules | Board = design | Directions, supply & documents | 3D & heights | Placed before routing | Panel | Result |", "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for b in result["boards"]:
            cov = b["parts"].get("coverage")
            out.append(f"| {b['board']} | {b['parts']['verdict']}{f' ({cov})' if cov else ''} | {b['schematic']['verdict']} "
                       f"| {b['design']['verdict']} | {b['fitting']['verdict']} | {b['models']['verdict']} | {b['placement']['verdict']} | {b['panel']['verdict']} | **{b['verdict']}** |")
        out.append("")
    else:
        out += ["No release pack (`*_bom_jlc.csv`) found, so no board was checked.", ""]

    unverified: dict[str, str] = {}
    for b in result["boards"]:
        for area in ("parts", "schematic", "design", "fitting", "models", "placement", "panel"):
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
    ap.add_argument("--live", action="store_true", help="run KiCad in the shared image: DRC now instead of the stored report, 3D models and part heights")
    ap.add_argument("--json", action="store_true", dest="as_json")
    args = ap.parse_args(argv)
    try:
        repos = expand([p.resolve() for p in args.projects])
    except ValueError as exc:
        print(f"CHECK ERROR: {exc}", file=sys.stderr)
        return 2

    results = [check_project(r, args.all_variants, route_board.PLACER_IMAGE if args.live else None) for r in repos]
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
        print("PASS covers part pads, rotation, placement, connector and sensor directions, supply track widths, distances from chips to their capacitors and coils, connector pins named in documents, the listed schematic rules, and that the board, its netlist, "
              "panel and links agree. " + ("" if args.live else "DRC results are the stored reports, and 3D models and part heights were not checked; --live does both. ")
              + "It does not prove that the netlist itself uses the right pins, or that ratings are sufficient.")
    return {PASS: 0, FAIL: 1}.get(_worst([r["verdict"] for r in results]), 3)


if __name__ == "__main__":
    raise SystemExit(main())
