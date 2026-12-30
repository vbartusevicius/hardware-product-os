#!/usr/bin/env python3
"""Check what pads cannot show: which way connectors open, where sensor axes point, what runs under a
magnetic sensor, how wide the supply tracks really are, how far each chip is from its capacitor, and whether the documents name the right connector pins.

The facts about a part come from its record (`mating`, `axes`, `keep_clear`, see parts/README.md). All of them are
in the frame of JLC's footprint at rotation 0, Y down. `check_project.py` runs this on every released board.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

import decoupling_audit
import jlc_cpl_audit
from board_audit import FAIL, GROUND, NOT_CHECKED, SUPPLY, WARN, Finding, _pads, _some
from jlc_cpl_audit import FootprintInfo

NEAR_EDGE_MM = 10.0  # from the middle of the pads; further inside, a cable may leave towards either side
PLANNED_WIDTH = 0.3  # what the projects' layout.py uses when the plan states no power_track_width
NARROW = 0.7         # share of the planned width; routers narrow a supply track by one step (75 %) at tight spots
NARROW_MM = 10.0     # total length on one net
CONNECTOR = re.compile(r"^(J|P|CN|CON|USB)\d")
NUMBER = r"(-?[\d.]+)"
SEGMENT = re.compile(rf'\(segment\s+\(start {NUMBER} {NUMBER}\)\s+\(end {NUMBER} {NUMBER}\)\s+\(width {NUMBER}\).*?\(net (?:\d+|"([^"]*)")\)', re.S)
EDGE = re.compile(r"\(gr_(?:line|rect|arc|poly|circle)\b.*?\(layer \"?([\w.]+)\"?\)", re.S)
POINT = re.compile(rf"\((?:start|mid|end|xy) {NUMBER} {NUMBER}\)")
# Reviews and orders describe the state on their date, so old pin numbers are right there.
HISTORY = {"product", "releases", "build", "node_modules", ".git", ".pio", ".venv", "venv"}
PIN_NAME = r"(\d+)\s*=?\s*([`*+\-−]*[A-Za-z][^\s/,;|)]*)"
DOC_PINS = re.compile(rf"\b((?:J|P|CN)\d+)\b[\s`*:(]{{0,4}}pins?\s+({PIN_NAME}(?:\s*(?:/|,|;|and)\s*{PIN_NAME})*)")
DOC_PIN = re.compile(PIN_NAME)


class Placed(NamedTuple):
    fp: FootprintInfo
    rot: float
    part: dict


def _placed_parts(fps: dict[str, FootprintInfo], bom: Path, cpl: Path) -> dict[str, Placed]:
    """Every assembled part that has a verified record, with the rotation JLC will use."""
    rows, _ = jlc_cpl_audit._load_bom(bom)
    turns = jlc_cpl_audit._load_cpl(cpl)
    out = {}
    for ref, (_comment, _footprint, lcsc) in rows.items():
        part = jlc_cpl_audit.load_part(lcsc)
        if part and ref in fps and ref in turns:
            out[ref] = Placed(fps[ref], turns[ref][3], part)
    return out


def _on_board(direction: list[float], placed: Placed) -> tuple[float, float]:
    """A direction of JLC's footprint as it lies on the board (file coordinates, Y down)."""
    x, y = jlc_cpl_audit._rotate_ccw_ydown(direction[0], direction[1], placed.rot)
    return (-x if placed.fp.layer == "Bottom" else x), y


def _middle(fp: FootprintInfo) -> tuple[float, float]:
    x0, x1, y0, y1 = fp.pad_bbox_world() or (fp.x, fp.x, fp.y, fp.y)
    return (x0 + x1) / 2, (y0 + y1) / 2


def _outline(text: str) -> tuple[float, float, float, float] | None:
    points = [(float(x), float(y)) for m in EDGE.finditer(text) if m[1] == "Edge.Cuts" for x, y in POINT.findall(m[0])]
    if not points:
        return None
    xs, ys = zip(*points)
    return min(xs), max(xs), min(ys), max(ys)


def connector_directions(parts: dict[str, Placed], text: str) -> list[Finding]:
    """A connector at a board edge that opens to the side must open towards that edge, not into the board."""
    unknown, inward, inside = set(), set(), set()
    edges = _outline(text)
    for ref, placed in parts.items():
        if not CONNECTOR.match(ref):
            continue
        mating = placed.part.get("mating")
        if mating is None or (mating["side"] != "top" and edges is None):
            unknown.add(f"{ref} {placed.part['lcsc']}")
        elif mating["side"] != "top":
            x, y = _middle(placed.fp)
            dx, dy = _on_board(mating["side"], placed)
            x0, x1, y0, y1 = edges
            ahead, behind = (x1 - x, x - x0) if abs(dx) > abs(dy) else (y1 - y, y - y0)
            if (dx if abs(dx) > abs(dy) else dy) < 0:
                ahead, behind = behind, ahead
            if ahead > behind:
                (inward if behind < NEAR_EDGE_MM else inside).add(f"{ref} (edge {behind:.1f} mm behind it, {ahead:.1f} mm in front)")
    out = []
    if inward:
        out.append(Finding(FAIL, "connector_faces_inward", f"the wire or plug side faces into the board: {_some(inward)}"))
    if inside:
        out.append(Finding(WARN, "connector_direction", f"opens towards the far edge, confirm that the cable needs that: {_some(inside)}"))
    if unknown:
        out.append(Finding(NOT_CHECKED, "connector_direction", f"the part record does not say where the plug or wire enters (`mating`): {_some(unknown)}"))
    return out


def _axis(dx: float, dy: float) -> str:
    """Board axes: x to the right and y up as seen from the top side."""
    if abs(dx) > abs(dy):
        return "+x" if dx > 0 else "-x"
    return "+y" if dy < 0 else "-y"


def sensor_axes(parts: dict[str, Placed], board: str, wanted: dict[str, dict[str, str]]) -> list[Finding]:
    """The axes the firmware is written for (spec `sensor_axes`) are the ones the soldered chip has."""
    out = []
    for ref, placed in sorted(parts.items()):
        axes = placed.part.get("axes")
        if axes is None:
            continue
        up = (axes["z"] == "out") != (placed.fp.layer == "Bottom")
        real = {"x": _axis(*_on_board(axes["x"], placed)), "y": _axis(*_on_board(axes["y"], placed)), "z": "+z" if up else "-z"}
        shown = ", ".join(f"{k}: {v}" for k, v in real.items())
        stated = wanted.get(f"{board}.{ref}")
        if stated is None:
            out.append(Finding(NOT_CHECKED, "sensor_axes", f"spec.yaml has no `sensor_axes` entry for {board}.{ref}; the soldered chip has {shown}"))
        elif stated != real:
            out.append(Finding(FAIL, "sensor_axes", f"{ref} is soldered with {shown}, but the firmware expects " + ", ".join(f"{k}: {v}" for k, v in stated.items())))
    return out


def _distance(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    length = math.dist(a, b)
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / length**2))
    return math.dist(p, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))


class Track(NamedTuple):
    net: str
    start: tuple[float, float]
    end: tuple[float, float]
    width: float


def _tracks(text: str) -> list[Track]:
    names = dict(re.findall(r'\(net (\d+) "([^"]*)"\)', text))  # before KiCad 10 tracks carry only the number
    out = []
    for m in SEGMENT.finditer(text):
        net = m[6] if m[6] is not None else names.get(re.search(r"\(net (\d+)\)$", m[0])[1], "")
        out.append(Track(net, (float(m[1]), float(m[2])), (float(m[3]), float(m[4])), float(m[5])))
    return out


def supply_tracks(parts: dict[str, Placed], text: str) -> list[Finding]:
    """No supply track of another circuit near a magnetic sensor, on any layer."""
    watched = {ref: p for ref, p in parts.items() if "keep_clear" in p.part}
    if not watched:
        return []
    tracks = [t for t in _tracks(text) if SUPPLY.match(t.net)]
    found = set()
    for ref, placed in watched.items():
        limit = placed.part["keep_clear"]["supply_tracks_mm"]
        own = {pad.net for pad in placed.fp.pads}
        near: dict[str, float] = {}
        for net, a, b, _width in tracks:
            distance = _distance(_middle(placed.fp), a, b)
            if net not in own and distance < limit:
                near[net] = min(distance, near.get(net, limit))
        found |= {f"{net} passes {d:.1f} mm from the middle of {ref} (limit {limit} mm)" for net, d in near.items()}
    return [Finding(FAIL, "supply_track_at_sensor", _some(found))] if found else []


def supply_widths(text: str, plan: Path) -> list[Finding]:
    """Supply tracks keep the width of the layout plan. DRC only knows the fab's or project's minimum."""
    frame = plan.read_text(encoding="utf-8") if plan.is_file() else ""
    nets = re.search(r"^\s*power_nets:\s*\[([^\]]*)\]", frame, re.M)
    width = re.search(r"^\s*power_track_width:\s*([\d.]+)", frame, re.M)
    if not nets:
        return []
    planned = float(width[1]) if width else PLANNED_WIDTH
    supplies = {n.strip(" \"'\n") for n in nets[1].split(",")}
    limit = NARROW * planned
    narrow: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for net, a, b, w in _tracks(text):
        if net in supplies and w < limit:
            narrow[net].append((w, math.dist(a, b)))
    found = {f"{net}: {sum(d for _, d in v):.0f} mm down to {min(w for w, _ in v):.2f} mm wide (plan {planned} mm)"
             for net, v in narrow.items() if sum(d for _, d in v) > NARROW_MM}
    return [Finding(FAIL, "supply_track_narrow", _some(found))] if found else []


def spec_axes(repo: Path, variant: str) -> dict[str, dict[str, str]]:
    """`sensor_axes` of the project's spec: `crown.U6: { x: "-x", y: "+y", z: "+z" }`."""
    candidates = [repo / "hardware/circuits/variants" / variant / "spec.yaml", repo / "hardware/product/spec.yaml"]
    out: dict[str, dict[str, str]] = {}
    for spec in candidates:
        if not spec.is_file():
            continue
        block = re.search(r"^sensor_axes:[^\n]*\n((?:[ \t]+[^\n]*\n|[ \t]*#[^\n]*\n|\n)*)", spec.read_text(encoding="utf-8") + "\n", re.M)
        for name, body in re.findall(r"^\s+([\w-]+\.\w+):\s*\{([^}]*)\}", block[1] if block else "", re.M):
            out.setdefault(name, dict(re.findall(r"\b([xyz])\s*:\s*[\"']?([+-][xyz])", body)))
    return out


def audit(pcb: Path, bom: Path, cpl: Path, board: str, wanted_axes: dict[str, dict[str, str]], plan: Path) -> list[Finding]:
    text = pcb.read_text(encoding="utf-8")
    fps = jlc_cpl_audit.parse_kicad_pcb_footprints(pcb)
    parts = _placed_parts(fps, bom, cpl)
    return [*connector_directions(parts, text), *sensor_axes(parts, board, wanted_axes), *supply_tracks(parts, text),
            *supply_widths(text, plan), *decoupling_audit.distances(fps, {ref: p.part for ref, p in parts.items()}),
            *decoupling_audit.planned_distances(fps, plan.read_text(encoding="utf-8") if plan.is_file() else "")]


def _is_label_of(label: str, net: str) -> bool:
    """Whether a document's short name (`A+`, `+V`, `GND`, `SDA`) can stand for this net."""
    label = label.strip("`*\"'.:").replace("−", "-").replace("–", "-").upper()
    net = net.lstrip("/").upper()
    if label == net:
        return True
    if GROUND.match(label):
        return bool(GROUND.match(net))
    if label in {"+V", "V+", "VIN", "+VIN", "VCC"}:
        return bool(SUPPLY.match(net))
    word = label.rstrip("+-")
    return bool(word) and word in re.split(r"[^A-Z0-9]+", net)


def document_pins(repo: Path, boards: dict[str, Path]) -> dict[str, list[Finding]]:
    """`J1 pins 2 A+ / 1 B-` in a document must agree with a released board.

    Only a name that sits on another pin of that connector is a fault, so prose that this does not understand is ignored.
    """
    connectors: dict[str, list[tuple[str, dict[str, set[str]]]]] = defaultdict(list)
    for board, pcb in boards.items():
        for ref, fp in jlc_cpl_audit.parse_kicad_pcb_footprints(pcb).items():
            if CONNECTOR.match(ref):
                connectors[ref].append((board, _pads(fp)))
    wrong: dict[str, set[str]] = defaultdict(set)
    for doc in sorted(repo.rglob("*.md")):
        where = doc.relative_to(repo)
        if HISTORY & set(where.parts):
            continue
        for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
            for ref, body, *_ in DOC_PINS.findall(line):
                faults = {}
                for board, pads in connectors.get(ref, []):
                    named = DOC_PIN.findall(body)
                    faults[board] = [f"pin {pin} {label} (board: {'/'.join(sorted(pads.get(pin, {'no such pin'})))})"
                                     for pin, label in named
                                     if not any(_is_label_of(label, n) for n in pads.get(pin, ()))
                                     and any(_is_label_of(label, n) for p, nets in pads.items() if p != pin for n in nets)]
                    # Several boards may have a J1; the one that carries these names is meant.
                    if not faults[board]:
                        fits = any(_is_label_of(label, n) for pin, label in named for n in pads.get(pin, ()))
                        faults.pop(board)
                        if fits:
                            faults = {}
                            break
                if faults:
                    board = min(faults, key=lambda b: len(faults[b]))
                    wrong[board].add(f"{where}:{number} {ref} {', '.join(faults[board])}")
    return {board: [Finding(FAIL, "document_pins", _some(texts, 4))] for board, texts in wrong.items()}
