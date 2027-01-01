#!/usr/bin/env python3
"""Multi-product hardware procurement packager, BOM consolidator, and EU landed-cost model.

Zero external dependencies (Python 3.9+ stdlib only).

Usage:
    python3 scripts/portfolio_procure.py --qty 5 --vat 0.21 --out /tmp/procure-pack \
        /path/to/repo1 /path/to/repo2 ...
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

LCSC_RE = re.compile(r"^C\d{4,}$")
FOOTPRINT_MISPARSE_RE = re.compile(r"^C(0402|0603|0805|1206|1210|1812|2010|2512)$")

# Post-July-2026 EU customs & Lithuania VAT defaults
DEFAULT_EU_VAT = 0.21
EU_LOW_VALUE_FLAT_DUTY_EUR = 3.00  # per tariff category for non-EU parcels <= EUR 150
EU_HANDLING_PER_LINE_EUR = 2.00  # since 2026-11-01, per customs line at any order value (EU 2026/2152)
TARIC_DUTY_RATES = {
    "pcb": 0.00,          # HS 8534 00 - Bare printed circuits
    "pcba": 0.00,         # HS 8543 / 8473 / 8537 - Electronic assemblies (ITA duty-free)
    "components": 0.00,   # HS 8541 / 8542 / 8532 / 8533 - Semiconductors & passives
    "3dp_plastic": 0.065, # HS 3926 90 - Articles of plastics (6.5% EU MFN duty)
    "cnc_steel": 0.027,   # HS 7326 90 - Articles of iron/steel (~2.7% EU MFN duty)
    "cnc_aluminum": 0.060,# HS 7616 99 - Articles of aluminum (6.0% EU MFN duty)
}


@dataclass
class BoardArtifact:
    project: str
    board: str
    gerber_zip: str
    odb_zip: str = ""
    bom_jlc: str = ""
    cpl_jlc: str = ""
    hand_fit_csv: str = ""
    dedup_bom_out: str = ""
    unique_lcsc_lines: int = 0
    total_placements: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class ProjectScan:
    name: str
    path: str
    active_variant: str
    stage: str
    boards: list[BoardArtifact] = field(default_factory=list)
    order_lcsc: str = ""
    order_elsewhere: str = ""
    assembly_parts: str = ""
    stl_files: list[str] = field(default_factory=list)
    step_files: list[str] = field(default_factory=list)
    missing_artifacts: list[str] = field(default_factory=list)
    lcsc_unique_parts: int = 0
    lcsc_total_pcs_per_unit: int = 0


def _read_yaml_scalar(path: Path, key: str) -> str:
    if not path.is_file():
        return ""
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*:\s*['\"]?([^'\"#\n]+?)['\"]?\s*(?:#.*)?$")
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = pattern.match(line)
        if m:
            return m.group(1).strip()
    return ""


def _parse_int(val: str, default: int = 1) -> int:
    m = re.search(r"\d+", (val or "").strip())
    return int(m.group(0)) if m else default


def _normalize_header(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (h or "").strip().lower()).strip("_")


def _pick_col(headers: list[str], candidates: Iterable[str]) -> int | None:
    norm = [_normalize_header(h) for h in headers]
    for cand in candidates:
        for i, h in enumerate(norm):
            if h == cand or cand in h:
                return i
    return None


def deduplicate_jlc_bom(bom_path: Path, out_path: Path) -> tuple[int, int, list[str]]:
    """Deduplicate JLCPCB BOM by LCSC Part # and flag footprint-misparse bugs (e.g. C1206)."""
    warnings: list[str] = []
    with bom_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        return 0, 0, [f"Empty BOM: {bom_path.name}"]

    hdr = rows[0]
    i_comment = _pick_col(hdr, ["comment", "value"])
    i_des = _pick_col(hdr, ["designator", "reference", "ref"])
    i_fp = _pick_col(hdr, ["footprint", "package"])
    i_lcsc = _pick_col(hdr, ["lcsc_part", "lcsc", "jlcpcb_part"])
    if i_des is None or i_lcsc is None:
        return 0, 0, [f"Unrecognized BOM columns in {bom_path.name}: {hdr}"]

    grouped: dict[str, dict[str, object]] = {}
    order: list[str] = []
    dup_count = 0
    total_placements = 0

    for r_idx, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        lcsc = row[i_lcsc].strip().upper() if i_lcsc < len(row) else ""
        des_raw = row[i_des].strip() if i_des < len(row) else ""
        comment = row[i_comment].strip() if (i_comment is not None and i_comment < len(row)) else ""
        fp = row[i_fp].strip() if (i_fp is not None and i_fp < len(row)) else ""
        refs = [x.strip() for x in re.split(r"[,\s]+", des_raw) if x.strip()]
        total_placements += max(len(refs), 1)

        if not lcsc:
            warnings.append(f"{bom_path.name}:L{r_idx} missing LCSC code ({des_raw} / {comment})")
            continue
        if FOOTPRINT_MISPARSE_RE.match(lcsc):
            warnings.append(
                f"{bom_path.name}:L{r_idx} SUSPECT LCSC '{lcsc}' matches passive footprint size ({des_raw}, fp='{fp}')"
            )
        elif not LCSC_RE.match(lcsc):
            warnings.append(f"{bom_path.name}:L{r_idx} invalid LCSC code '{lcsc}' ({des_raw})")
            continue

        if lcsc in grouped:
            dup_count += 1
            entry = grouped[lcsc]
            assert isinstance(entry["refs"], list)
            entry["refs"].extend(refs)
        else:
            order.append(lcsc)
            grouped[lcsc] = {"comment": comment, "fp": fp, "refs": list(refs)}

    if dup_count:
        warnings.append(f"{bom_path.name}: merged {dup_count} duplicate LCSC row(s) for JLCPCB uploader")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for lcsc in order:
            entry = grouped[lcsc]
            refs = entry["refs"]
            assert isinstance(refs, list)
            w.writerow([entry["comment"], ",".join(refs), entry["fp"], lcsc])

    return len(order), total_placements, warnings


def _read_lcsc_order_file(path: Path) -> list[tuple[str, int, str, str]]:
    """Return list of (lcsc, qty_per_unit, comment, mpn) from order_lcsc.csv or *_bom_jlc.csv."""
    items: list[tuple[str, int, str, str]] = []
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        return items

    hdr = rows[0]
    i_lcsc = _pick_col(hdr, ["lcsc_part", "lcsc", "jlcpcb_part"])
    i_qty = _pick_col(hdr, ["quantity", "qty", "order_qty"])
    i_des = _pick_col(hdr, ["designator", "reference", "ref"])
    i_comment = _pick_col(hdr, ["comment", "value", "description", "part"])
    i_mpn = _pick_col(hdr, ["mpn", "manufacturer_part", "mfr_part"])
    if i_lcsc is None:
        return items

    for row in rows[1:]:
        if not any(c.strip() for c in row) or i_lcsc >= len(row):
            continue
        lcsc = row[i_lcsc].strip().upper()
        if not LCSC_RE.match(lcsc) or FOOTPRINT_MISPARSE_RE.match(lcsc):
            continue
        if i_qty is not None and i_qty < len(row) and row[i_qty].strip():
            qty = _parse_int(row[i_qty], 1)
        elif i_des is not None and i_des < len(row) and row[i_des].strip():
            qty = len([x for x in re.split(r"[,\s]+", row[i_des].strip()) if x])
        else:
            qty = 1
        comment = row[i_comment].strip() if (i_comment is not None and i_comment < len(row)) else ""
        mpn = row[i_mpn].strip() if (i_mpn is not None and i_mpn < len(row)) else ""
        items.append((lcsc, qty, comment, mpn))
    return items


def _find_release_root(repo: Path, active_variant: str) -> Path:
    candidates: list[Path] = []
    if active_variant:
        candidates.append(repo / "hardware" / "releases" / active_variant)
        candidates.append(repo / "build" / "pcb" / active_variant)
    for rel_dir in (repo / "hardware" / "releases", repo / "build" / "pcb"):
        if rel_dir.is_dir():
            subs = sorted([p for p in rel_dir.iterdir() if p.is_dir()], reverse=True)
            candidates.extend(subs)
    for c in candidates:
        if c.is_dir() and (any(c.rglob("*_gerbers.zip")) or any(c.rglob("order_lcsc.csv"))):
            return c
    for c in candidates:
        if c.is_dir():
            return c
    return repo


def scan_project(repo: Path, out_dir: Path) -> ProjectScan:
    state_yaml = repo / "product" / "state.yaml"
    name = _read_yaml_scalar(state_yaml, "repo") or repo.name
    variant = _read_yaml_scalar(state_yaml, "active_variant")
    stage = _read_yaml_scalar(state_yaml, "stage") or "UNKNOWN"
    rel_root = _find_release_root(repo, variant)

    scan = ProjectScan(name=name, path=str(repo), active_variant=variant or rel_root.name, stage=stage)

    # Discover Gerber zips & matching BOM/CPL/ODB++
    gerbers = sorted(rel_root.rglob("*_gerbers.zip"))
    for gz in gerbers:
        if "carrier-128" in gz.parts or "dome_legacy" in gz.parts:
            continue
        bdir = gz.parent
        stem = gz.name.replace("_gerbers.zip", "")
        bom = bdir / f"{stem}_bom_jlc.csv"
        cpl = bdir / f"{stem}_cpl_jlc.csv"
        odb = bdir / f"{stem}_odb.zip"
        hf = bdir / f"{stem}_hand_fit.csv"
        ba = BoardArtifact(
            project=name,
            board=stem,
            gerber_zip=str(gz),
            odb_zip=str(odb) if odb.is_file() else "",
            bom_jlc=str(bom) if bom.is_file() else "",
            cpl_jlc=str(cpl) if cpl.is_file() else "",
            hand_fit_csv=str(hf) if hf.is_file() else "",
        )
        if bom.is_file():
            dedup_out = out_dir / "jlc_dedup_boms" / f"{name}_{stem}_bom_jlc_dedup.csv"
            u_lines, placements, warns = deduplicate_jlc_bom(bom, dedup_out)
            ba.dedup_bom_out = str(dedup_out)
            ba.unique_lcsc_lines = u_lines
            ba.total_placements = placements
            ba.warnings.extend(warns)
        else:
            ba.warnings.append(f"Missing {stem}_bom_jlc.csv")
        if not cpl.is_file():
            ba.warnings.append(f"Missing {stem}_cpl_jlc.csv")
        scan.boards.append(ba)

    # Order-level files
    for attr, fname in (
        ("order_lcsc", "order_lcsc.csv"),
        ("order_elsewhere", "order_elsewhere.csv"),
        ("assembly_parts", "assembly_parts.csv"),
    ):
        direct = rel_root / fname
        if direct.is_file():
            setattr(scan, attr, str(direct))
        else:
            found = sorted(rel_root.rglob(fname))
            if found:
                setattr(scan, attr, str(found[0]))
            else:
                scan.missing_artifacts.append(fname)

    # 3D print STLs & CNC STEPs
    stl_search_roots = [rel_root]
    mech_build = repo / "build" / "mechanical"
    if mech_build.is_dir():
        stl_search_roots.append(mech_build)
    stls: list[Path] = []
    steps: list[Path] = []
    for sr in stl_search_roots:
        stls.extend(p for p in sr.rglob("*.stl") if "128ch" not in p.parts and "mimo" not in str(p))
        steps.extend(p for p in sr.rglob("*.step") if "128ch" not in p.parts and "mimo" not in str(p))
    scan.stl_files = sorted({str(p) for p in stls})
    scan.step_files = sorted({str(p) for p in steps})
    if not scan.stl_files:
        scan.missing_artifacts.append("enclosure/*.stl")
    if not scan.boards:
        scan.missing_artifacts.append("*_gerbers.zip")

    return scan


def eu_landed_cost_eur(
    subtotal_eur: float,
    shipping_eur: float,
    *,
    category: str = "pcba",
    region: str = "CN_DDP",
    vat_rate: float = DEFAULT_EU_VAT,
    dhl_dap_brokerage_eur: float = 15.00,
    customs_lines: int = 1,
) -> dict[str, float]:
    """Compute EU/Lithuania landed cost for a private buyer under post-July-2026 customs rules.

    customs_lines is the number of tariff categories in the parcel, not the number of parts.

    Regions:
      - EU: Intra-EU (0% duty, 0 brokerage, VAT applied on goods + shipping)
      - CN_DDP: China Delivered Duty Paid / IOSS (0 brokerage; TARIC duty above EUR 150, EUR 3 per line up to it)
      - CN_DAP: China Delivered At Place (adds carrier customs brokerage fee)
    """
    cif = subtotal_eur + shipping_eur
    if region == "EU":
        duty = 0.0
        handling = 0.0
        brokerage = 0.0
    else:
        if subtotal_eur <= 150.0:
            duty = EU_LOW_VALUE_FLAT_DUTY_EUR * max(customs_lines, 1)
        else:
            duty = cif * TARIC_DUTY_RATES.get(category, 0.0)
        handling = EU_HANDLING_PER_LINE_EUR * max(customs_lines, 1)
        brokerage = dhl_dap_brokerage_eur if region == "CN_DAP" else 0.0

    vat_base = cif + duty + handling
    vat = vat_base * vat_rate
    total = vat_base + vat + brokerage
    return {
        "subtotal_eur": round(subtotal_eur, 2),
        "shipping_eur": round(shipping_eur, 2),
        "duty_eur": round(duty, 2),
        "handling_eur": round(handling, 2),
        "brokerage_eur": round(brokerage, 2),
        "vat_eur": round(vat, 2),
        "landed_total_eur": round(total, 2),
    }


def build_consolidated_boms(
    scans: list[ProjectScan],
    qty: int,
    passive_attrition_pct: float,
    out_dir: Path,
) -> dict[str, object]:
    """Merge per-project LCSC BOMs and external BOMs into combined vendor upload packs."""
    merged_lcsc: dict[str, dict[str, object]] = {}
    raw_lcsc_lines = 0

    for sc in scans:
        proj_lcsc: dict[str, int] = defaultdict(int)
        src_paths: list[Path] = []
        if sc.order_lcsc:
            src_paths.append(Path(sc.order_lcsc))
        else:
            # Prefer panel BOM if present, else individual boards
            panels = [b for b in sc.boards if "panel" in b.board and b.bom_jlc]
            chosen = panels if panels else [b for b in sc.boards if b.bom_jlc]
            src_paths.extend(Path(b.bom_jlc) for b in chosen)

        for sp in src_paths:
            for lcsc, q_unit, comment, mpn in _read_lcsc_order_file(sp):
                proj_lcsc[lcsc] += q_unit
                if lcsc not in merged_lcsc:
                    merged_lcsc[lcsc] = {
                        "qty_1u": 0,
                        "comment": comment,
                        "mpn": mpn,
                        "projects": set(),
                    }
                merged_lcsc[lcsc]["qty_1u"] = int(merged_lcsc[lcsc]["qty_1u"]) + q_unit
                if not merged_lcsc[lcsc]["mpn"] and mpn:
                    merged_lcsc[lcsc]["mpn"] = mpn
                if not merged_lcsc[lcsc]["comment"] and comment:
                    merged_lcsc[lcsc]["comment"] = comment
                projs = merged_lcsc[lcsc]["projects"]
                assert isinstance(projs, set)
                projs.add(sc.name)

        sc.lcsc_unique_parts = len(proj_lcsc)
        sc.lcsc_total_pcs_per_unit = sum(proj_lcsc.values())
        raw_lcsc_lines += len(proj_lcsc)

    lcsc_out = out_dir / f"lcsc_combined_qty{qty}.csv"
    tme_out = out_dir / f"tme_combined_qty{qty}.csv"
    lcsc_out.parent.mkdir(parents=True, exist_ok=True)

    shared_parts = 0
    total_pcs = 0
    with lcsc_out.open("w", encoding="utf-8", newline="") as fl, tme_out.open("w", encoding="utf-8", newline="") as ft:
        wl = csv.writer(fl)
        wt = csv.writer(ft)
        wl.writerow(["Quantity", "LCSC Part Number", "Manufacture Part Number", "Description", "Projects"])
        wt.writerow(["Symbol", "Quantity", "Comment"])
        for lcsc in sorted(merged_lcsc):
            e = merged_lcsc[lcsc]
            projs = sorted(e["projects"])  # type: ignore[arg-type]
            if len(projs) > 1:
                shared_parts += 1
            base_q = int(e["qty_1u"]) * qty
            # Add attrition buffer for high-count passives (>= 10 pcs)
            order_q = math.ceil(base_q * (1.0 + passive_attrition_pct)) if base_q >= 10 else base_q
            total_pcs += order_q
            wl.writerow([order_q, lcsc, e["mpn"], e["comment"], ";".join(projs)])
            if e["mpn"]:
                wt.writerow([e["mpn"], order_q, f"{lcsc} ({';'.join(projs)})"])

    # Consolidate external / hand-fit parts across projects
    ext_merged: dict[str, dict[str, object]] = {}
    for sc in scans:
        if not sc.order_elsewhere:
            continue
        with Path(sc.order_elsewhere).open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            rows = list(csv.reader(f))
        if not rows:
            continue
        hdr = rows[0]
        i_item = _pick_col(hdr, ["item", "description"])
        i_qty = _pick_col(hdr, ["quantity", "qty"])
        i_part = _pick_col(hdr, ["part", "mpn"])
        i_mouser = _pick_col(hdr, ["mouser"])
        i_dk = _pick_col(hdr, ["digi_key", "digikey"])
        i_tme = _pick_col(hdr, ["tme"])
        for r in rows[1:]:
            if not any(c.strip() for c in r):
                continue
            part = r[i_part].strip() if (i_part is not None and i_part < len(r)) else (r[i_item].strip() if i_item is not None and i_item < len(r) else "")
            if not part:
                continue
            q_u = _parse_int(r[i_qty], 1) if (i_qty is not None and i_qty < len(r)) else 1
            key = re.sub(r"\s+", " ", part.split("(")[0].strip().lower())
            if key not in ext_merged:
                ext_merged[key] = {
                    "part": part,
                    "qty_total": 0,
                    "mouser": r[i_mouser].strip() if (i_mouser is not None and i_mouser < len(r)) else "",
                    "digikey": r[i_dk].strip() if (i_dk is not None and i_dk < len(r)) else "",
                    "tme": r[i_tme].strip() if (i_tme is not None and i_tme < len(r)) else "",
                    "projects": set(),
                }
            ext_merged[key]["qty_total"] = int(ext_merged[key]["qty_total"]) + q_u * qty
            for col_name, idx in (("mouser", i_mouser), ("digikey", i_dk), ("tme", i_tme)):
                if not ext_merged[key][col_name] and idx is not None and idx < len(r) and r[idx].strip():
                    ext_merged[key][col_name] = r[idx].strip()
            projs = ext_merged[key]["projects"]
            assert isinstance(projs, set)
            projs.add(sc.name)

    ext_out = out_dir / f"external_consolidated_qty{qty}.csv"
    with ext_out.open("w", encoding="utf-8", newline="") as fe:
        we = csv.writer(fe)
        we.writerow(["Qty", "Part", "Mouser", "DigiKey", "TME", "Projects"])
        for k in sorted(ext_merged, key=lambda x: (-len(ext_merged[x]["projects"]), x)):  # type: ignore[arg-type]
            e = ext_merged[k]
            projs = sorted(e["projects"])  # type: ignore[arg-type]
            we.writerow([e["qty_total"], e["part"], e["mouser"], e["digikey"], e["tme"], ";".join(projs)])

    return {
        "raw_lcsc_lines_sum": raw_lcsc_lines,
        "unique_lcsc_lines": len(merged_lcsc),
        "dedup_lines_saved": raw_lcsc_lines - len(merged_lcsc),
        "shared_lcsc_parts": shared_parts,
        "total_lcsc_pieces": total_pcs,
        "lcsc_combined_csv": str(lcsc_out),
        "tme_combined_csv": str(tme_out),
        "external_unique_lines": len(ext_merged),
        "external_shared_lines": sum(1 for v in ext_merged.values() if len(v["projects"]) > 1),  # type: ignore[arg-type]
        "external_consolidated_csv": str(ext_out),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Multi-product hardware procurement packager & EU landed-cost model")
    ap.add_argument("repos", nargs="+", help="Paths to hardware product repositories")
    ap.add_argument("--qty", type=int, default=5, help="Build quantity per project (default: 5)")
    ap.add_argument("--vat", type=float, default=DEFAULT_EU_VAT, help="EU VAT rate as decimal (default: 0.21)")
    ap.add_argument("--attrition", type=float, default=0.10, help="Passive spare attrition fraction (default: 0.10)")
    ap.add_argument("--out", type=str, required=True, help="Output directory for consolidated upload packs & manifest")
    ap.add_argument("--json", action="store_true", help="Print full JSON manifest to stdout")
    args = ap.parse_args(argv)

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    scans: list[ProjectScan] = []
    for r in args.repos:
        rp = Path(r).resolve()
        if not rp.is_dir():
            print(f"ERROR: repository path not found: {rp}", file=sys.stderr)
            return 2
        scans.append(scan_project(rp, out_dir))

    consolidation = build_consolidated_boms(scans, args.qty, args.attrition, out_dir)
    manifest = {
        "qty_per_project": args.qty,
        "vat_rate": args.vat,
        "passive_attrition_pct": args.attrition,
        "consolidation": consolidation,
        "projects": [
            {
                "name": s.name,
                "variant": s.active_variant,
                "stage": s.stage,
                "boards": [
                    {
                        "board": b.board,
                        "gerber_zip": b.gerber_zip,
                        "odb_zip": b.odb_zip,
                        "dedup_bom_out": b.dedup_bom_out,
                        "cpl_jlc": b.cpl_jlc,
                        "unique_lcsc_lines": b.unique_lcsc_lines,
                        "total_placements": b.total_placements,
                        "warnings": b.warnings,
                    }
                    for b in s.boards
                ],
                "lcsc_unique_parts": s.lcsc_unique_parts,
                "lcsc_total_pcs_per_unit": s.lcsc_total_pcs_per_unit,
                "stl_count": len(s.stl_files),
                "step_count": len(s.step_files),
                "missing_artifacts": s.missing_artifacts,
            }
            for s in scans
        ],
    }

    manifest_path = out_dir / "procurement_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(manifest, indent=2))
    else:
        print(f"Portfolio Procurement Pack -> {out_dir}")
        print(
            f"LCSC merged: {consolidation['raw_lcsc_lines_sum']} -> {consolidation['unique_lcsc_lines']} unique SKUs "
            f"({consolidation['shared_lcsc_parts']} shared across repos, {consolidation['total_lcsc_pieces']} pcs @ qty {args.qty})"
        )
        print(
            f"External/hand-fit merged: {consolidation['external_unique_lines']} unique lines "
            f"({consolidation['external_shared_lines']} shared across repos)"
        )
        for s in scans:
            warns = sum(len(b.warnings) for b in s.boards)
            print(
                f"  - {s.name} [{s.active_variant}, {s.stage}]: {len(s.boards)} boards, "
                f"{s.lcsc_unique_parts} LCSC SKUs, {len(s.stl_files)} STLs, {len(s.step_files)} STEPs, "
                f"{warns} BOM warning(s), missing={s.missing_artifacts or 'none'}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
