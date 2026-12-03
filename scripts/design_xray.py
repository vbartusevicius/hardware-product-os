#!/usr/bin/env python3
"""Quantitative hardware architecture X-ray for first-principles design challenges.

Inspects any hardware product repository (pure stdlib, zero sibling coupling) to
surface structural complexity taxes: board count, double-sided PCBA, JLCPCB
Extended feeder count, hand-fit part count, enclosure/harness sprawl, and
cost/labor concentration from product/economics.yaml.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
            return list(csv.DictReader(fh))
    except Exception:
        return []


def _parse_simple_yaml_numbers(path: Path) -> dict[str, object]:
    """Minimal stdlib YAML-subset extractor for product/economics.yaml & spec.yaml."""
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text)
        return data if isinstance(data, dict) else {}
    except ImportError:
        result: dict[str, object] = {}
        l0: str | None = None
        l1: str | None = None
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip(" "))
            stripped = line.strip()
            m = re.match(r"^([A-Za-z0-9_]+):\s*(.*)$", stripped)
            if not m:
                continue
            key, val = m.group(1), m.group(2).strip().strip("\"'")
            if indent == 0:
                l1 = None
                if val == "":
                    l0 = key
                    result[key] = {}
                else:
                    l0 = None
                    result[key] = val
            elif indent == 2 and l0:
                parent = result.setdefault(l0, {})
                if isinstance(parent, dict):
                    if val == "":
                        l1 = key
                        parent[key] = {}
                    else:
                        l1 = None
                        parent[key] = val
            elif indent == 4 and l0 and l1:
                parent = result.get(l0)
                if isinstance(parent, dict):
                    sub = parent.get(l1)
                    if isinstance(sub, dict):
                        sub[key] = val
        return result


def _as_float(val: object) -> float | None:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        m = re.match(r"^-?\d+(?:\.\d+)?", val.strip())
        if m:
            return float(m.group(0))
    return None


def _scan_pcb_artifacts(root: Path) -> dict[str, object]:
    releases = root / "hardware" / "releases"
    layout = root / "hardware" / "layout"
    pipeline = root / "hardware" / "pipeline"

    boards: set[str] = set()
    top_placements = 0
    bottom_placements = 0
    unique_lcsc: set[str] = set()
    extended_lcsc: set[str] = set()
    basic_lcsc: set[str] = set()
    hand_fit_rows = 0

    # Pick latest release variant dir if present (prefer v3 > v2 > v1)
    release_variant: Path | None = None
    if releases.is_dir():
        variants = sorted([p for p in releases.iterdir() if p.is_dir()], key=lambda p: p.name, reverse=True)
        if variants:
            release_variant = variants[0]

    search_base = release_variant if release_variant else (root / "hardware")
    if search_base.is_dir():
        for pcb in search_base.rglob("*.kicad_pcb"):
            if pcb.stem not in ("panel",) and not pcb.stem.endswith("_legacy"):
                boards.add(pcb.stem)

        # Prefer panel_cpl_jlc.csv if present to avoid double-counting board CPLs
        panel_cpl = list(search_base.glob("panel/*_cpl_jlc.csv"))
        cpl_files = panel_cpl if panel_cpl else [
            p for p in search_base.rglob("*_cpl_jlc.csv") if "panel" not in p.parts and "legacy" not in p.stem
        ]
        for cpl in cpl_files:
            for row in _read_csv_rows(cpl):
                layer = (row.get("Layer") or row.get("Side") or "").strip().lower()
                if layer in ("top", "f.cu", "front"):
                    top_placements += 1
                elif layer in ("bottom", "b.cu", "back"):
                    bottom_placements += 1

        panel_chk = list(search_base.glob("panel/*_assembly_check.csv"))
        chk_files = panel_chk if panel_chk else [
            p for p in search_base.rglob("*_assembly_check.csv") if "panel" not in p.parts and "legacy" not in p.stem
        ]
        for chk in chk_files:
            for row in _read_csv_rows(chk):
                lcsc = (row.get("LCSC") or row.get("LCSC Part #") or "").strip()
                lib = (row.get("Library") or row.get("Type") or row.get("Library Type") or "").strip().lower()
                if not lcsc:
                    continue
                unique_lcsc.add(lcsc)
                if "expand" in lib or "extend" in lib:
                    extended_lcsc.add(lcsc)
                elif "base" in lib or "basic" in lib:
                    basic_lcsc.add(lcsc)

        if not unique_lcsc:
            for bom in search_base.rglob("*_bom_jlc.csv"):
                if "legacy" in bom.stem:
                    continue
                for row in _read_csv_rows(bom):
                    lcsc = (row.get("LCSC Part #") or row.get("LCSC") or "").strip()
                    if lcsc:
                        unique_lcsc.add(lcsc)

        jlc_ref_path = root / "hardware" / "product" / "jlc_reference.json"
        if unique_lcsc and not (basic_lcsc or extended_lcsc) and jlc_ref_path.is_file():
            try:
                ref_data = json.loads(jlc_ref_path.read_text(encoding="utf-8"))
                parts_map = ref_data.get("parts") if isinstance(ref_data, dict) else ref_data
                if isinstance(parts_map, dict):
                    for lcsc in unique_lcsc:
                        rec = parts_map.get(lcsc)
                        if not isinstance(rec, dict):
                            continue
                        jlc_info = rec.get("record") or rec.get("jlc") or rec
                        if not isinstance(jlc_info, dict):
                            continue
                        lib = str(jlc_info.get("componentLibraryType") or "").strip().lower()
                        if "expand" in lib or "extend" in lib:
                            extended_lcsc.add(lcsc)
                        elif "base" in lib or "basic" in lib:
                            basic_lcsc.add(lcsc)
            except Exception:
                pass

        for hf in search_base.rglob("*_hand_fit.csv"):
            if "panel" in hf.parts or "legacy" in hf.stem:
                continue
            hand_fit_rows += len(_read_csv_rows(hf))
        if hand_fit_rows == 0:
            elsewhere = search_base / "order_elsewhere.csv"
            if elsewhere.is_file():
                hand_fit_rows = len(_read_csv_rows(elsewhere))

    if not boards and layout.is_dir():
        for pcb in layout.rglob("*.kicad_pcb"):
            boards.add(pcb.stem)
    if not boards and pipeline.is_dir():
        for py in (pipeline / "fls_pcb").glob("*.py") if (pipeline / "fls_pcb").is_dir() else []:
            if py.stem in ("carrier", "pocket_poe", "mimo_4x64"):
                boards.add(py.stem)

    return {
        "release_variant": release_variant.name if release_variant else None,
        "board_count": len(boards),
        "boards": sorted(boards),
        "smt_top_placements": top_placements,
        "smt_bottom_placements": bottom_placements,
        "double_sided_smt": bottom_placements > 0,
        "unique_lcsc_parts": len(unique_lcsc),
        "jlc_basic_parts": len(basic_lcsc),
        "jlc_extended_parts": len(extended_lcsc),
        "hand_fit_or_elsewhere_lines": hand_fit_rows,
    }


def _scan_mechanical(root: Path) -> dict[str, object]:
    stls: list[str] = []
    steps: list[str] = []
    for base in (root / "hardware" / "releases", root / "mechanical"):
        if not base.is_dir():
            continue
        for p in base.rglob("*.stl"):
            if "build" not in p.parts:
                stls.append(p.name)
        for p in base.rglob("*.step"):
            if "build" not in p.parts and "gateway_3d" not in p.parts:
                steps.append(p.name)

    spec = _parse_simple_yaml_numbers(root / "hardware" / "product" / "spec.yaml")
    enc = spec.get("enclosure") if isinstance(spec.get("enclosure"), dict) else {}
    return {
        "released_stl_count": len(set(stls)),
        "released_step_count": len(set(steps)),
        "enclosure_material": enc.get("material") if isinstance(enc, dict) else None,
        "enclosure_wall_mm": _as_float(enc.get("wall")) if isinstance(enc, dict) else None,
    }


def _scan_economics(root: Path) -> dict[str, object]:
    econ = _parse_simple_yaml_numbers(root / "product" / "economics.yaml")
    tiers = econ.get("tiers") if isinstance(econ.get("tiers"), dict) else {}
    summary: dict[str, object] = {
        "target_retail_ex_vat_eur": _as_float(econ.get("target_retail_ex_vat_eur")),
        "tiers": {},
    }
    for tier_key in ("qty_5", "qty_25", "qty_50", "qty_100", "qty_500"):
        tier = tiers.get(tier_key)
        if not isinstance(tier, dict):
            continue
        cogs = _as_float(tier.get("landed_cogs_eur"))
        gm = _as_float(tier.get("gross_margin_pct"))
        labor = _as_float(tier.get("assembly_and_test_labor_eur"))
        hand = _as_float(tier.get("hand_fit_parts_eur")) or _as_float(
            tier.get("hand_fit_and_offboard_electronics_eur")
        )
        encl = _as_float(tier.get("enclosure_eur")) or _as_float(
            tier.get("enclosure_mjf_and_ptfe_optics_eur")
        )
        entry: dict[str, object] = {"landed_cogs_eur": cogs, "gross_margin_pct": gm}
        if cogs and cogs > 0:
            if labor is not None:
                entry["labor_share_pct"] = round(100.0 * labor / cogs, 1)
            if hand is not None:
                entry["hand_fit_share_pct"] = round(100.0 * hand / cogs, 1)
            if encl is not None:
                entry["enclosure_share_pct"] = round(100.0 * encl / cogs, 1)
        summary["tiers"][tier_key] = entry
    return summary


def _derive_red_flags(pcb: dict[str, object], mech: dict[str, object], econ: dict[str, object]) -> list[str]:
    flags: list[str] = []
    if pcb.get("double_sided_smt"):
        flags.append(
            f"DOUBLE_SIDED_PCBA: {pcb['smt_top_placements']} top / {pcb['smt_bottom_placements']} bottom placements "
            "forces Standard double-sided PCBA setup + extra stencil (challenge single-sided consolidation)."
        )
    ext = int(pcb.get("jlc_extended_parts") or 0)
    if ext >= 15:
        flags.append(
            f"EXTENDED_FEEDER_TAX: {ext} unique JLCPCB Extended parts (~${ext * 3}/order in feeder fees)."
        )
    bc = int(pcb.get("board_count") or 0)
    if bc >= 2:
        flags.append(
            f"MULTI_BOARD_SPRAWL: {bc} boards ({', '.join(pcb.get('boards') or [])}) — challenge interconnect harnesses, "
            "stackups, and whether boards can merge into 1 PCB."
        )
    hf = int(pcb.get("hand_fit_or_elsewhere_lines") or 0)
    if hf >= 5:
        flags.append(
            f"HAND_FIT_TAX: {hf} hand-fit / external BOM lines driving manual assembly labor and sourcing risk."
        )
    stls = int(mech.get("released_stl_count") or 0)
    if stls >= 4:
        flags.append(
            f"MECHANICAL_PART_SPRAWL: {stls} released STLs — challenge part count, 3D-print creep/porosity, and OTS/CNC alternatives."
        )
    tiers = econ.get("tiers") if isinstance(econ.get("tiers"), dict) else {}
    for key in ("qty_50", "qty_100"):
        t = tiers.get(key)
        if isinstance(t, dict):
            gm = t.get("gross_margin_pct")
            if isinstance(gm, (int, float)) and gm < 55.0:
                flags.append(f"MARGIN_PRESSURE ({key}): GM {gm}% < 55% D2C target.")
            ls = t.get("labor_share_pct")
            if isinstance(ls, (int, float)) and ls >= 15.0:
                flags.append(f"LABOR_DOMINATED_COGS ({key}): assembly/test labor is {ls}% of landed COGS.")
            hs = t.get("hand_fit_share_pct")
            if isinstance(hs, (int, float)) and hs >= 25.0:
                flags.append(f"HAND_FIT_DOMINATED_COGS ({key}): hand-fit/off-board parts are {hs}% of landed COGS.")
    return flags


def analyze_repo(root: Path) -> dict[str, object]:
    state = _parse_simple_yaml_numbers(root / "product" / "state.yaml")
    pcb = _scan_pcb_artifacts(root)
    mech = _scan_mechanical(root)
    econ = _scan_economics(root)
    flags = _derive_red_flags(pcb, mech, econ)
    return {
        "repo": root.name,
        "product_name": state.get("product_name", root.name),
        "stage": state.get("stage", "UNKNOWN"),
        "physical_units_built": state.get("physical_units_built", 0),
        "pcb": pcb,
        "mechanical": mech,
        "economics": econ,
        "structural_red_flags": flags,
    }


def _render_markdown(data: dict[str, object]) -> str:
    pcb = data["pcb"]
    mech = data["mechanical"]
    econ = data["economics"]
    lines = [
        f"# Design X-Ray: {data['product_name']} (`{data['repo']}`)",
        f"- **Stage:** `{data['stage']}` | **Physical units built:** `{data['physical_units_built']}`",
        f"- **Boards ({pcb['board_count']}):** {', '.join(pcb['boards']) or 'none detected'} (release `{pcb['release_variant']}`)",
        f"- **PCBA:** top={pcb['smt_top_placements']}, bottom={pcb['smt_bottom_placements']} "
        f"({'DOUBLE-SIDED' if pcb['double_sided_smt'] else 'single-sided/unknown'}); "
        f"LCSC unique={pcb['unique_lcsc_parts']} (Basic={pcb['jlc_basic_parts']}, Extended={pcb['jlc_extended_parts']}); "
        f"hand-fit/external lines={pcb['hand_fit_or_elsewhere_lines']}",
        f"- **Mechanical:** released STLs={mech['released_stl_count']}, STEPs={mech['released_step_count']}, "
        f"material=`{mech['enclosure_material']}`, wall=`{mech['enclosure_wall_mm']} mm`",
    ]
    tiers = econ.get("tiers") or {}
    if tiers:
        t_parts = []
        for k, v in tiers.items():
            t_parts.append(f"{k}: EUR {v.get('landed_cogs_eur')} ({v.get('gross_margin_pct')}% GM)")
        lines.append(f"- **Economics (target ex-VAT EUR {econ.get('target_retail_ex_vat_eur')}):** " + " | ".join(t_parts))
    lines.append("\n## Structural Red Flags (Challenge Targets)")
    flags = data["structural_red_flags"]
    if flags:
        for f in flags:
            lines.append(f"- {f}")
    else:
        lines.append("- None triggered automatically (still audit physics, sealing, and ground-up alternatives).")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Extract quantitative hardware complexity & cost-trap X-ray.")
    parser.add_argument("repo_dir", nargs="?", default=".", help="Path to target hardware repository")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON instead of Markdown")
    args = parser.parse_args(argv)

    root = Path(args.repo_dir).resolve()
    if not root.is_dir():
        print(f"Directory not found: {root}", file=sys.stderr)
        return 2

    result = analyze_repo(root)
    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(_render_markdown(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
