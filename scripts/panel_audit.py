#!/usr/bin/env python3
"""JLCPCB mouse-bite panelization auditor for KiCad PCB files.

Pure-stdlib text/S-expression parser (no pcbnew), intended for pre-spend gate
checks inside any container or CI job. It audits only facts that are explicit in
the panel file; tab width and rail width are therefore reported as NOT CHECKED.
"""

from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Hole:
    x: float
    y: float
    drill: float
    ref: str


@dataclass(frozen=True)
class Row:
    orientation: str
    position: float
    holes: tuple[Hole, ...]

    @property
    def min_edge_gap(self) -> float:
        gaps = []
        for a, b in zip(self.holes, self.holes[1:]):
            center = math.hypot(b.x - a.x, b.y - a.y)
            gaps.append(round(center - (a.drill + b.drill) / 2.0, 3))
        return min(gaps, default=0.0)


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
        elif ch in "()":
            tokens.append(ch)
            i += 1
        elif ch == '"':
            i += 1
            buf: list[str] = []
            while i < len(text):
                if text[i] == "\\" and i + 1 < len(text):
                    buf.append(text[i + 1])
                    i += 2
                elif text[i] == '"':
                    i += 1
                    break
                else:
                    buf.append(text[i])
                    i += 1
            tokens.append('"' + "".join(buf) + '"')
        else:
            j = i
            while j < len(text) and text[j] not in " \t\r\n()":
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def parse_list(tokens: list[str], index: int = 0) -> tuple[list[Any], int]:
    if tokens[index] != "(":
        raise ValueError("expected opening parenthesis")
    index += 1
    result: list[Any] = []
    while index < len(tokens) and tokens[index] != ")":
        if tokens[index] == "(":
            child, index = parse_list(tokens, index)
            result.append(child)
        else:
            token = tokens[index]
            result.append(token[1:-1] if token.startswith('"') and token.endswith('"') else token)
            index += 1
    return result, index + 1


def atom(node: list[Any], name: str) -> list[Any] | None:
    for child in node:
        if isinstance(child, list) and child and child[0] == name:
            return child
    return None


def atoms(node: list[Any], name: str) -> list[list[Any]]:
    return [child for child in node if isinstance(child, list) and child and child[0] == name]


def numbers(node: list[Any] | None, start: int = 1) -> tuple[float, ...]:
    if node is None:
        return ()
    out: list[float] = []
    for item in node[start:]:
        try:
            out.append(float(item))
        except (TypeError, ValueError):
            break
    return tuple(out)


def rotate(x: float, y: float, degrees: float) -> tuple[float, float]:
    # KiCad coordinates use Y down; this is the same transform pcbnew applies
    # to footprint-local pad positions for positive footprint rotation.
    radians = math.radians(degrees)
    c, s = math.cos(radians), math.sin(radians)
    return x * c + y * s, -x * s + y * c


def reference_of(footprint: list[Any]) -> str:
    for prop in atoms(footprint, "property"):
        if len(prop) > 2 and prop[1] == "Reference":
            return str(prop[2])
    return ""


def parse_board(path: Path) -> tuple[list[Hole], list[Hole], int, tuple[float, float] | None]:
    root, end = parse_list(tokenize(path.read_text(encoding="utf-8")))
    if end == 0 or not root or root[0] != "kicad_pcb":
        raise ValueError(f"{path} is not a KiCad PCB S-expression file")

    holes: list[Hole] = []
    tooling: list[Hole] = []
    fiducials = 0
    edge_points: list[tuple[float, float]] = []

    for child in root[1:]:
        if not isinstance(child, list) or not child:
            continue
        kind = child[0]
        if kind == "footprint":
            lib_id = str(child[1]) if len(child) > 1 else ""
            ref = reference_of(child)
            if "fiducial" in lib_id.lower() or ref.upper().startswith("FID"):
                fiducials += 1
            at = atom(child, "at")
            pos = numbers(at)
            fx = pos[0] if len(pos) > 0 else 0.0
            fy = pos[1] if len(pos) > 1 else 0.0
            frot = pos[2] if len(pos) > 2 else 0.0
            for pad in atoms(child, "pad"):
                if len(pad) < 3 or pad[2] != "np_thru_hole":
                    continue
                pad_at = numbers(atom(pad, "at"))
                drill_node = atom(pad, "drill")
                drill_vals = numbers(drill_node)
                if not drill_vals:
                    continue
                drill = drill_vals[0]
                lx = pad_at[0] if len(pad_at) > 0 else 0.0
                ly = pad_at[1] if len(pad_at) > 1 else 0.0
                rx, ry = rotate(lx, ly, frot)
                hole = Hole(fx + rx, fy + ry, drill, ref or lib_id)
                if 1.8 <= drill <= 2.2:
                    tooling.append(hole)
                if 0.4 <= drill <= 0.9:
                    holes.append(hole)
        elif kind in {"gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly"}:
            layer = atom(child, "layer")
            if not layer or len(layer) < 2 or layer[1] != "Edge.Cuts":
                continue
            for endpoint in ("start", "end", "mid"):
                xy = numbers(atom(child, endpoint))
                if len(xy) >= 2:
                    edge_points.append((xy[0], xy[1]))
            pts = atom(child, "pts")
            if pts:
                for xy_node in atoms(pts, "xy"):
                    xy = numbers(xy_node, 0)
                    if len(xy) >= 2:
                        edge_points.append((xy[0], xy[1]))

    outline = None
    if edge_points:
        xs = [p[0] for p in edge_points]
        ys = [p[1] for p in edge_points]
        outline = (max(xs) - min(xs), max(ys) - min(ys))
    return holes, tooling, fiducials, outline


def cluster_rows(holes: list[Hole]) -> list[Row]:
    """Group holes into contiguous rows, splitting separate tabs on one line.

    Panel generators often place several independent mouse-bite tabs on the
    same X/Y line.  Treating that whole line as one row hides the real defect
    (for example, two 4-hole tabs becoming an apparent 8-hole row).  Rows are
    therefore segmented on large axial gaps.  Two-hole cross intersections of
    longer perpendicular rows are perforation-grid artifacts, not rows.
    """
    candidates: list[Row] = []
    candidate_indices: list[set[int]] = []
    for orientation in ("horizontal", "vertical"):
        line_axis = 1 if orientation == "horizontal" else 0
        run_axis = 0 if orientation == "horizontal" else 1
        ordered = sorted(
            enumerate(holes),
            key=lambda item: (
                item[1].y if line_axis == 1 else item[1].x,
                item[1].x if run_axis == 0 else item[1].y,
            ),
        )
        clusters: list[list[tuple[int, Hole]]] = []
        for index, hole in ordered:
            key = hole.y if line_axis == 1 else hole.x
            if clusters and abs(key - (clusters[-1][-1][1].y if line_axis == 1 else clusters[-1][-1][1].x)) <= 0.15:
                clusters[-1].append((index, hole))
            else:
                clusters.append([(index, hole)])
        for cluster in clusters:
            if len(cluster) < 2:
                continue
            cluster.sort(key=lambda item: item[1].x if run_axis == 0 else item[1].y)
            axial = [item[1].x if run_axis == 0 else item[1].y for item in cluster]
            pitches = [b - a for a, b in zip(axial, axial[1:]) if b - a > 0.01]
            base_pitch = min(pitches, default=1.0)
            segments: list[list[tuple[int, Hole]]] = [[cluster[0]]]
            for item in cluster[1:]:
                previous = segments[-1][-1][1]
                hole = item[1]
                spacing = abs((hole.x if run_axis == 0 else hole.y) - (previous.x if run_axis == 0 else previous.y))
                max_pitch = max(1.35 * base_pitch, 2.0 * max(previous.drill, hole.drill))
                if spacing > max_pitch:
                    segments.append([item])
                else:
                    segments[-1].append(item)
            for segment in segments:
                if len(segment) < 2:
                    continue
                indices = {item[0] for item in segment}
                position = sum(item[1].y if orientation == "horizontal" else item[1].x for item in segment) / len(segment)
                candidates.append(Row(orientation, position, tuple(item[1] for item in segment)))
                candidate_indices.append(indices)

    strong_indices: set[int] = set()
    for row, indices in zip(candidates, candidate_indices):
        if len(row.holes) >= 3:
            strong_indices.update(indices)

    rows: list[Row] = []
    seen: set[tuple[int, ...]] = set()
    for row, indices in zip(candidates, candidate_indices):
        key = tuple(sorted(indices))
        if key in seen:
            continue
        seen.add(key)
        if len(row.holes) < 3 and indices.issubset(strong_indices):
            continue
        rows.append(row)
    return rows


def _spin(points, x: float, y: float, rot: float) -> list[tuple[float, float]]:
    return [(x + rx, y + ry) for rx, ry in (rotate(px, py, rot) for px, py in points)]


def _box(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _to_segment(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _to_polygon(p, points) -> float:
    """Distance from a point to a filled polygon; 0 inside it."""
    inside, best = False, math.inf
    for a, b in zip(points, points[1:] + points[:1]):
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
        # The exact distance matters only close by.
        if min(a[0], b[0]) - 3 < p[0] < max(a[0], b[0]) + 3 and min(a[1], b[1]) - 3 < p[1] < max(a[1], b[1]) + 3:
            best = min(best, _to_segment(p, a, b))
    return 0.0 if inside else best


COPPER_GAP_MM, PART_GAP_MM = 0.3, 1.0


def hole_clearance(path: Path, holes: list[Hole], assembled: set[str] | None = None) -> list[str]:
    """Break-off holes too close to copper or to a part; breaking the panel would crack them.

    `assembled`: only these parts count, because hand-fitted ones are added after breaking.
    """
    root, _ = parse_list(tokenize(path.read_text(encoding="utf-8")))
    # A part with copper pads and small plain holes is a connector with pegs, not a break-off row.
    fitted = {reference_of(c) or str(c[1]) for c in root[1:] if isinstance(c, list) and c and c[0] == "footprint"
              and any(pad[2] != "np_thru_hole" for pad in atoms(c, "pad"))}
    holes = [h for h in holes if h.ref not in fitted]
    breakers = {h.ref for h in holes}
    copper: list[tuple[str, list[tuple[float, float]], float]] = []  # name, outline, extra radius
    parts: list[tuple[str, list[tuple[float, float]]]] = []
    for child in root[1:]:
        if not isinstance(child, list) or not child:
            continue
        kind = child[0]
        if kind == "footprint":
            ref = reference_of(child)
            if (ref or str(child[1])) in breakers:
                continue
            fx, fy, rot = (*numbers(atom(child, "at")), 0.0, 0.0, 0.0)[:3]
            pads, yard = [], []
            for pad in atoms(child, "pad"):
                size = numbers(atom(pad, "size"))
                if pad[2] == "np_thru_hole" or len(size) < 2:
                    continue
                px, py, turn = (*numbers(atom(pad, "at")), 0.0, 0.0)[:3]
                # KiCad stores the pad's angle in the board's frame, its position in the footprint's.
                corners = _spin(_box(-size[0] / 2, -size[1] / 2, size[0] / 2, size[1] / 2), *_spin([(px, py)], fx, fy, rot)[0], turn)
                pads += corners
                copper.append((f"pad {ref}.{pad[1]}", corners, 0.0))
            for shape in child:
                if isinstance(shape, list) and shape and str(shape[0]).startswith("fp_") and "CrtYd" in str(atom(shape, "layer")):
                    points = [numbers(atom(shape, k)) for k in ("start", "mid", "end") if atom(shape, k)]
                    if shape[0] == "fp_circle":
                        (cx, cy), (ex, ey) = (numbers(atom(shape, k))[:2] for k in ("center", "end"))
                        r = math.hypot(ex - cx, ey - cy)
                        points = [(cx - r, cy - r), (cx + r, cy + r)]
                    points += [numbers(xy) for xy in atoms(atom(shape, "pts") or [], "xy")]
                    yard += [p[:2] for p in points]
            if yard:
                xs, ys = zip(*yard)
                parts.append((ref, _spin(_box(min(xs), min(ys), max(xs), max(ys)), fx, fy, rot)))
            elif pads:
                xs, ys = zip(*pads)
                parts.append((ref, _box(min(xs) - 0.3, min(ys) - 0.3, max(xs) + 0.3, max(ys) + 0.3)))
        elif kind in ("segment", "arc", "via"):
            points = [numbers(atom(child, k))[:2] for k in ("at", "start", "mid", "end") if atom(child, k)]
            width = (*numbers(atom(child, "size" if kind == "via" else "width")), 0.0)[0]
            copper.append((kind if kind == "via" else "track", points, width / 2))
        elif kind == "zone":
            for filled in atoms(child, "filled_polygon"):
                copper.append(("copper area", [numbers(xy)[:2] for xy in atoms(atom(filled, "pts") or [], "xy")], 0.0))

    def near(p, points, radius: float, reach: float) -> bool:
        xs, ys = [q[0] for q in points], [q[1] for q in points]
        reach += radius
        return min(xs) - reach < p[0] < max(xs) + reach and min(ys) - reach < p[1] < max(ys) + reach

    def distance(p, points, radius: float) -> float:
        if len(points) < 4:  # a via or a track
            return min(_to_segment(p, a, b) for a, b in zip(points, points[1:] or points)) - radius
        return _to_polygon(p, points) - radius

    found: dict[tuple[str, str], float] = {}
    for hole in holes:
        p, half = (hole.x, hole.y), hole.drill / 2
        for name, points, radius in copper:
            if points and near(p, points, radius, half + COPPER_GAP_MM):
                gap = distance(p, points, radius) - half
                if gap < COPPER_GAP_MM - 1e-3:
                    key = ("copper", f"{name} near ({hole.x:.1f}, {hole.y:.1f})")
                    found[key] = min(gap, found.get(key, gap))
        for ref, points in parts:
            if (assembled is None or ref in assembled) and near(p, points, 0.0, half + PART_GAP_MM):
                gap = _to_polygon(p, points) - half
                if gap < PART_GAP_MM - 1e-3:
                    found["part", ref] = min(gap, found.get(("part", ref), gap))
    return [f"{what}: {max(gap, 0):.2f} mm from a break-off hole (at least {COPPER_GAP_MM if kind == 'copper' else PART_GAP_MM} mm)"
            for (kind, what), gap in sorted(found.items(), key=lambda i: i[1])]


def audit(path: Path, assembled: set[str] | None = None) -> tuple[str, list[str], bool]:
    holes, tooling, fiducials, outline = parse_board(path)
    lines = [f"PANEL_AUDIT {path}"]
    if not holes:
        lines.append("STATUS NOT APPLICABLE: no NPTH holes of 0.4-0.9 mm found")
        lines.append("Tab width: NOT CHECKED (not derivable reliably from .kicad_pcb alone)")
        lines.append("Rail width: NOT CHECKED (not derivable reliably from .kicad_pcb alone)")
        return "NOT APPLICABLE", lines, False

    rows = cluster_rows(holes)
    failed = False
    warned = False
    lines.append(f"Mouse-bite holes: {len(holes)} candidate NPTH holes in {len(rows)} row(s)")
    if not rows:
        failed = True
        lines.append("FAIL: no collinear mouse-bite row containing at least 2 holes found")
    for number, row in enumerate(rows, 1):
        gap = row.min_edge_gap
        problems: list[str] = []
        if len(row.holes) < 5:
            problems.append(f"{len(row.holes)} holes < 5")
        if gap < 0.3:
            problems.append(f"edge gap {gap:.2f} mm < 0.30 mm")
        severity = "FAIL" if problems else "PASS"
        if problems:
            failed = True
        elif gap < 0.35:
            severity = "WARN"
            warned = True
            problems.append(f"edge gap {gap:.2f} mm < 0.35 mm warning threshold")
        axis = "y" if row.orientation == "horizontal" else "x"
        lines.append(
            f"Row {number}: {row.orientation} at {axis}={row.position:.2f} mm, "
            f"{len(row.holes)} holes, min edge gap {gap:.2f} mm - {severity}"
            + (f" ({'; '.join(problems)})" if problems else "")
        )

    close = hole_clearance(path, holes, assembled)
    failed = failed or bool(close)
    lines += [f"Hole clearance: {c} - FAIL" for c in close[:8]] + ([f"Hole clearance: {len(close) - 8} more - FAIL"] if len(close) > 8 else [])
    if not close:
        lines.append(f"Hole clearance: {COPPER_GAP_MM} mm to copper, {PART_GAP_MM} mm to assembled parts - PASS")

    if fiducials < 3:
        warned = True
        lines.append(f"Fiducials: {fiducials} - WARN (fewer than 3)")
    else:
        lines.append(f"Fiducials: {fiducials} - PASS")
    if tooling:
        lines.append(f"Tooling holes near 2.0 mm: {len(tooling)} - PASS")
    else:
        warned = True
        lines.append("Tooling holes near 2.0 mm: 0 - WARN")
    if outline is None:
        warned = True
        lines.append("Panel outline: UNKNOWN - WARN (no Edge.Cuts geometry parsed)")
    else:
        width, height = outline
        status = "PASS" if width >= 70.0 and height >= 70.0 else "WARN"
        if status == "WARN":
            warned = True
        lines.append(f"Panel outline: {width:.2f} x {height:.2f} mm - {status} (JLCPCB minimum 70 x 70 mm)")
    lines.append("Tab width: NOT CHECKED (not derivable reliably from .kicad_pcb alone)")
    lines.append("Rail width: NOT CHECKED (not derivable reliably from .kicad_pcb alone)")
    status = "FAIL" if failed else "WARN" if warned else "PASS"
    lines.insert(1, f"STATUS {status}")
    return status, lines, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit KiCad mouse-bite panels against JLCPCB geometry rules")
    parser.add_argument("pcb", type=Path)
    args = parser.parse_args(argv)
    try:
        _status, lines, failed = audit(args.pcb)
    except (OSError, ValueError) as exc:
        print(f"PANEL_AUDIT ERROR: {exc}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
