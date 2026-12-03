#!/usr/bin/env python3
"""3D CAD mechanical & attachment-graph auditor (runs inside any repo's Docker cad container).

Checks every STEP part for:
  1. Valid geometry & exact single-solid count (FAIL on floating posts/tabs/ribs).
  2. Pairwise solid interference (FAIL if unintended overlap > vol_tol_mm3).
  3. Physical contact / attachment graph (FAIL/WARN on disconnected floating sub-parts).

Usage (inside a Docker cad container with cadquery installed):
    python3 cad_audit.py path/to/step_dir [--ignore-prefix exploded] [--contact-tol 0.25] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def check_svg_text_overlaps(svg_path: Path) -> list[dict[str, object]]:
    """Detect overlapping <text> labels in generated engineering SVG drawings."""
    root = ET.fromstring(svg_path.read_text(encoding="utf-8"))
    boxes: list[tuple[str, float, float, float, float]] = []
    for elem in root.iter():
        if not elem.tag.endswith("text"):
            continue
        txt = "".join(elem.itertext()).strip()
        if not txt:
            continue
        try:
            x = float(elem.attrib.get("x", "0"))
            y = float(elem.attrib.get("y", "0"))
        except ValueError:
            continue
        fs = 10.5
        cls = elem.attrib.get("class", "")
        if "t" == cls:
            fs = 16.0
        elif "font-size" in elem.attrib:
            m = re.match(r"[\d.]+", elem.attrib["font-size"])
            if m:
                fs = float(m.group(0))
        width = max(len(txt) * fs * 0.54, fs)
        height = fs * 1.05
        anchor = elem.attrib.get("text-anchor", "start")
        if anchor == "middle":
            x0, x1 = x - width / 2.0, x + width / 2.0
        elif anchor == "end":
            x0, x1 = x - width, x
        else:
            x0, x1 = x, x + width
        y0, y1 = y - height * 0.85, y + height * 0.15
        boxes.append((txt, x0, y0, x1, y1))

    overlaps: list[dict[str, object]] = []
    for i in range(len(boxes)):
        t1, ax0, ay0, ax1, ay1 = boxes[i]
        for j in range(i + 1, len(boxes)):
            t2, bx0, by0, bx1, by1 = boxes[j]
            ox = min(ax1, bx1) - max(ax0, bx0)
            oy = min(ay1, by1) - max(ay0, by0)
            if ox > 2.0 and oy > 2.0:
                overlaps.append({"a": t1, "b": t2, "overlap_px": [round(ox, 1), round(oy, 1)]})
    return overlaps


def _bbox_dict(shape) -> dict[str, float]:
    bb = shape.BoundingBox()
    return {
        "xmin": round(bb.xmin, 3),
        "xmax": round(bb.xmax, 3),
        "ymin": round(bb.ymin, 3),
        "ymax": round(bb.ymax, 3),
        "zmin": round(bb.zmin, 3),
        "zmax": round(bb.zmax, 3),
        "dx": round(bb.xmax - bb.xmin, 3),
        "dy": round(bb.ymax - bb.ymin, 3),
        "dz": round(bb.zmax - bb.zmin, 3),
    }


def _min_distance(shape_a, shape_b) -> float:
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    ext = BRepExtrema_DistShapeShape(shape_a.wrapped, shape_b.wrapped)
    ext.Perform()
    if not ext.IsDone():
        return -1.0
    return float(ext.Value())


def _intersect_volume(shape_a, shape_b) -> float:
    bb_a, bb_b = shape_a.BoundingBox(), shape_b.BoundingBox()
    if (
        bb_a.xmax < bb_b.xmin
        or bb_b.xmax < bb_a.xmin
        or bb_a.ymax < bb_b.ymin
        or bb_b.ymax < bb_a.ymin
        or bb_a.zmax < bb_b.zmin
        or bb_b.zmax < bb_a.zmin
    ):
        return 0.0
    try:
        inter = shape_a.intersect(shape_b)
        return float(inter.Volume())
    except Exception:
        return 0.0


def audit_steps(
    step_files: list[Path],
    *,
    contact_tol_mm: float = 0.25,
    overlap_tol_mm3: float = 0.05,
) -> dict[str, object]:
    import cadquery as cq

    parts_report: list[dict[str, object]] = []
    loaded: list[tuple[str, object]] = []
    findings: list[dict[str, str]] = []

    for path in step_files:
        name = path.stem
        wp = cq.importers.importStep(str(path))
        shape = wp.val()
        solids = shape.Solids()
        solid_count = len(solids)
        vol = round(float(shape.Volume()), 2)
        valid = bool(shape.isValid())
        bb = _bbox_dict(shape)

        status = "PASS"
        if not valid or solid_count != 1 or vol <= 0.0:
            status = "FAIL"
            findings.append(
                {
                    "severity": "FAIL",
                    "area": "single-solid",
                    "part": name,
                    "detail": (
                        f"{name} has solid_count={solid_count}, valid={valid}, volume={vol} mm^3 "
                        "(floating/disconnected features or invalid BRep)."
                    ),
                }
            )

        parts_report.append(
            {
                "name": name,
                "file": path.name,
                "valid": valid,
                "solid_count": solid_count,
                "volume_mm3": vol,
                "bbox_mm": bb,
                "status": status,
            }
        )
        loaded.append((name, shape))

    pairs: list[dict[str, object]] = []
    adj: dict[str, set[str]] = {name: set() for name, _ in loaded}

    for i in range(len(loaded)):
        name_a, shape_a = loaded[i]
        for j in range(i + 1, len(loaded)):
            name_b, shape_b = loaded[j]
            dist = _min_distance(shape_a, shape_b)
            overlap = _intersect_volume(shape_a, shape_b) if dist <= 0.01 else 0.0
            touching = dist >= 0.0 and dist <= contact_tol_mm
            if touching or overlap > 0.0:
                adj[name_a].add(name_b)
                adj[name_b].add(name_a)
            if overlap > overlap_tol_mm3:
                findings.append(
                    {
                        "severity": "FAIL",
                        "area": "interference",
                        "part": f"{name_a} x {name_b}",
                        "detail": f"Solid collision between {name_a} and {name_b}: {overlap:.3f} mm^3 overlap.",
                    }
                )
            pairs.append(
                {
                    "a": name_a,
                    "b": name_b,
                    "min_gap_mm": round(dist, 4),
                    "overlap_mm3": round(overlap, 4),
                    "in_contact": touching,
                }
            )

    # Connected components in the physical attachment graph
    visited: set[str] = set()
    components: list[list[str]] = []
    for name, _ in loaded:
        if name in visited:
            continue
        comp: list[str] = []
        stack = [name]
        visited.add(name)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nxt in sorted(adj[cur]):
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
        components.append(sorted(comp))

    if len(components) > 1:
        findings.append(
            {
                "severity": "RISK",
                "area": "attachment-graph",
                "part": "assembly",
                "detail": (
                    f"Parts form {len(components)} disconnected contact groups (contact_tol={contact_tol_mm} mm): "
                    f"{components}. Verify intentional potting/gasket/standoff gaps vs genuinely floating parts."
                ),
            }
        )

    verdict = "FAIL" if any(f["severity"] == "FAIL" for f in findings) else (
        "RISK" if findings else "PASS"
    )
    return {
        "verdict": verdict,
        "part_count": len(parts_report),
        "parts": parts_report,
        "pairs": pairs,
        "contact_groups": components,
        "findings": findings,
    }


def _render_md(report: dict[str, object]) -> str:
    lines = [
        f"# 3D CAD Mechanical Audit — Verdict: `{report['verdict']}`",
        "",
        "| Part | Solids | Valid | Volume (mm³) | BBox (dx × dy × dz mm) | Status |",
        "| --- | ---: | :---: | ---: | --- | :---: |",
    ]
    for p in report["parts"]:
        bb = p["bbox_mm"]
        lines.append(
            f"| `{p['name']}` | {p['solid_count']} | {p['valid']} | {p['volume_mm3']} | "
            f"{bb['dx']} × {bb['dy']} × {bb['dz']} | **{p['status']}** |"
        )
    if report["pairs"]:
        lines.extend(["", "## Pairwise Clearance & Interference", "| Pair | Min Gap (mm) | Overlap (mm³) | Contact |", "| --- | ---: | ---: | :---: |"])
        for pr in report["pairs"]:
            lines.append(
                f"| `{pr['a']}` × `{pr['b']}` | {pr['min_gap_mm']} | {pr['overlap_mm3']} | {pr['in_contact']} |"
            )
    lines.extend(["", f"## Contact / Attachment Groups: `{report['contact_groups']}`"])
    if report["findings"]:
        lines.append("\n## Findings")
        for f in report["findings"]:
            lines.append(f"- **[{f['severity']} | {f['area']}] `{f['part']}`:** {f['detail']}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Audit STEP parts (single-solid, interference, load paths) or SVG text overlaps.")
    parser.add_argument("target", help="STEP/SVG file or directory of STEP/SVG files")
    parser.add_argument("--check-svg", action="store_true", help="Audit SVG drawing(s) for overlapping <text> labels (pure stdlib)")
    parser.add_argument("--ignore-prefix", action="append", default=["exploded", "assembly"], help="Filename prefixes to skip")
    parser.add_argument("--contact-tol", type=float, default=0.25, help="Max gap (mm) considered physical contact")
    parser.add_argument("--overlap-tol", type=float, default=0.05, help="Max allowed solid overlap (mm^3)")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args(argv)

    target = Path(args.target).resolve()
    if args.check_svg:
        svgs = [target] if target.is_file() else sorted(target.glob("*.svg")) if target.is_dir() else []
        if not svgs:
            print(f"No SVG files found in {target}", file=sys.stderr)
            return 2
        svg_report = {}
        any_fail = False
        for svg in svgs:
            ov = check_svg_text_overlaps(svg)
            svg_report[svg.name] = {"overlaps": ov, "status": "FAIL" if ov else "PASS"}
            if ov:
                any_fail = True
        if args.as_json:
            print(json.dumps(svg_report, indent=2))
        else:
            for name, info in svg_report.items():
                print(f"{info['status']}: {name} ({len(info['overlaps'])} text overlaps)")
                for o in info["overlaps"]:
                    print(f"  OVERLAP {o['overlap_px']}: {o['a']!r} <-> {o['b']!r}")
        return 1 if any_fail else 0

    if target.is_file():
        files = [target]
    elif target.is_dir():
        files = sorted(
            p
            for p in target.glob("*.step")
            if not any(p.name.startswith(pref) for pref in args.ignore_prefix)
        )
    else:
        print(f"Path not found: {target}", file=sys.stderr)
        return 2

    if not files:
        print(f"No matching STEP files found in {target}", file=sys.stderr)
        return 2

    report = audit_steps(files, contact_tol_mm=args.contact_tol, overlap_tol_mm3=args.overlap_tol)
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(_render_md(report))
    return 1 if report["verdict"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
